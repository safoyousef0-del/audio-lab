"""Firefox ESR smoke test on loopback with WebDriver and a virtual microphone."""
import argparse
import contextlib
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen


def wait_for(predicate, description):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if result := predicate():
            return result
        sleep(.05)
    raise AssertionError(description)


def browser_smoke(driver, binary, origin, downloads):
    def request(method, path, body=None):
        raw = json.dumps(body).encode() if body is not None else None
        with urlopen(Request(driver + path, raw, {"Content-Type": "application/json"}, method=method), timeout=20) as response:
            return json.load(response)["value"]

    def ready():
        try:
            return request("GET", "/status")["ready"]
        except (URLError, ConnectionResetError):
            return False

    wait_for(ready, "WebDriver did not start")
    prefs = {"media.navigator.streams.fake": True, "media.getusermedia.fake": True,
             "media.cubeb.force_mock_context": True, "browser.download.folderList": 2,
             "browser.download.dir": str(downloads), "browser.download.useDownloadDir": True,
             "browser.helperApps.neverAsk.saveToDisk": "application/json,text/csv"}
    options = {"args": ["-headless"], "prefs": prefs}
    if binary:
        options["binary"] = binary

    @contextlib.contextmanager
    def session(browser_prefs):
        reply = request("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "moz:firefoxOptions": {**options, "prefs": {**prefs, **browser_prefs}}
        }}})
        path = "/session/" + reply["sessionId"]

        def command(method, suffix, body=None):
            return request(method, path + suffix, body)

        try:
            command("POST", "/url", {"url": origin})
            yield command, reply["capabilities"]["browserVersion"]
        finally:
            request("DELETE", path)

    def click(command, element):
        found = command("POST", "/element", {"using": "css selector", "value": "#" + element})
        element_id = found["element-6066-11e4-a52e-4f735466cecf"]
        command("POST", "/element/" + element_id + "/click", {})

    def evaluate(command, script):
        return command("POST", "/execute/sync", {"script": script, "args": []})

    with session({"media.navigator.permission.disabled": True, "media.navigator.permission.fake": True}) as (command, version):
        click(command, "demo")
        assert evaluate(command, "return Math.abs(parseFloat(document.querySelector('#hz').textContent)-440) < .1")
        click(command, "start")
        try:
            wait_for(lambda: evaluate(command, "return document.querySelectorAll('#traceRows tr').length === 5"),
                     "No virtual capture frames")
        except AssertionError as error:
            state = evaluate(command, "return ['micStatus','error','env'].map(id => document.getElementById(id).textContent)")
            raise AssertionError(f"{error}: {state}") from error
        assert evaluate(command, "return isSecureContext && !document.querySelector('#stop').disabled")
        assert evaluate(command, """
          // Read the stream in the page realm, outside WebDriver's isolated script scope.
          const probe = document.createElement('script');
          probe.textContent = `{
            const track = stream.getAudioTracks()[0];
            const before = session.timeline.size;
            Object.defineProperty(document, 'hidden', {configurable: true, value: true});
            try { document.dispatchEvent(new Event('visibilitychange')); }
            finally { delete document.hidden; }
            document.documentElement.dataset.hiddenReleased = String(
              track.readyState === 'ended' && stream === null && session.timeline.size === before
            );
          }`;
          document.head.append(probe);
          probe.remove();
          const released = document.documentElement.dataset.hiddenReleased;
          delete document.documentElement.dataset.hiddenReleased;
          return released === 'true';
        """)
        click(command, "start")
        wait_for(lambda: evaluate(command, "return document.querySelector('#micStatus').textContent === 'الميكروفون يعمل'"),
                 "Did not restart capture after simulated tab hiding")
        click(command, "playRef")
        assert evaluate(command, "return document.querySelector('#playRef').getAttribute('aria-pressed') === 'true'")
        wait_for(lambda: evaluate(command, "return document.querySelector('#traceRows').textContent.includes('نوتة مرجعية')"),
                 "No frame excluded during reference playback")
        click(command, "stop")
        assert evaluate(command, "return document.querySelector('#stop').disabled && !document.querySelector('#start').disabled")
        click(command, "save")
        click(command, "saveCsv")
        json_path, csv_path = (downloads / name for name in ("audio-session.json", "audio-session.csv"))
        wait_for(lambda: all(p.is_file() and p.stat().st_size > 0 for p in (json_path, csv_path)), "Downloads missing")
        payload = json.loads(json_path.read_text())
        assert payload["engineVersion"] == 6 and len(payload["timeline"]) >= 5
        assert any(row["reason"] == "reference" for row in payload["timeline"])
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            assert len(list(csv.DictReader(handle))) == len(payload["timeline"])

    with session({"media.getusermedia.microphone.deny": True}) as (command, _):
        click(command, "start")
        wait_for(lambda: evaluate(command, "return document.querySelector('#error').textContent.includes('إذن الميكروفون')"),
                 "Permission denial was not reported")
        assert evaluate(command, "return document.querySelector('#stop').disabled && !document.querySelector('#start').disabled")
    return {"firefox": version, "source": "virtual microphone", "permissionDenied": True,
            "stopRestoresControls": True, "hiddenReleasesTrack": True,
            "referenceExcluded": True, "exportedRows": len(payload["timeline"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geckodriver", default=shutil.which("geckodriver"), required=not shutil.which("geckodriver"))
    parser.add_argument("--firefox")
    args = parser.parse_args()
    page = (Path(__file__).resolve().parents[1] / "audio_lab.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *_):
            pass

    with socket.socket() as free_port:
        free_port.bind(("127.0.0.1", 0))
        port = free_port.getsockname()[1]
    with (tempfile.TemporaryDirectory() as temporary, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
          subprocess.Popen([args.geckodriver, "--host", "127.0.0.1", "--port", str(port)],
                           stdout=subprocess.DEVNULL) as driver):
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            result = browser_smoke(f"http://127.0.0.1:{port}", args.firefox,
                                   f"http://127.0.0.1:{server.server_port}", Path(temporary))
            print(json.dumps(result))
        finally:
            server.shutdown()
            driver.terminate()


if __name__ == "__main__":
    main()
