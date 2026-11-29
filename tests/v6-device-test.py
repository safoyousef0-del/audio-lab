"""Exercise the V6 permission lifecycle with injected delays and Chromium fake input."""
import argparse
import base64
from hashlib import sha256
import json
import runpy
import shutil
import ssl
import subprocess
import tempfile
from threading import Thread
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright


def check_startup(browser, url):
    page = browser.new_page(permissions=["microphone"])
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("""
        const resumeAudio = AudioContext.prototype.resume;
        AudioContext.prototype.resume = function() {
          const request = resumeAudio.call(this);
          return new Promise((resolve, reject) => {
            window.finishResume = () => request.then(resolve, reject);
          });
        };
        const getMic = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        navigator.mediaDevices.getUserMedia = (...args) => new Promise((resolve, reject) => {
          window.finishMic = async () => {
            try {
              const acquired = await getMic(...args);
              window.testTrack = acquired.getAudioTracks()[0];
              resolve(acquired);
            } catch (error) { reject(error); }
          };
        });
    """)
    try:
        page.goto(url)
        page.click("#start")
        page.wait_for_function("typeof finishResume === 'function'")
        page.click("#clear")
        checks = {
            "requestedBeforeResume": page.evaluate("typeof finishMic === 'function'"),
            "clearPreservesPermissionStatus": "طلب الإذن" in page.locator("#micStatus").inner_text(),
        }
        page.evaluate("finishResume()")
        page.wait_for_function("typeof finishMic === 'function'")
        page.evaluate("finishMic()")
        page.wait_for_function("session.timeline.size >= 2")
        page.click("#stop")
        checks["stopReleasesTrack"] = page.evaluate("testTrack.readyState === 'ended'")

        page.evaluate("delete window.finishMic")
        page.click("#start")
        page.wait_for_function("typeof finishResume === 'function'")
        page.evaluate("finishResume()")
        page.wait_for_function("typeof finishMic === 'function'")
        page.click("#stop")
        page.evaluate("finishMic()")
        page.wait_for_function("testTrack.readyState === 'ended'")
        checks["latePermissionReleasesTrack"] = page.locator("#start").is_enabled()

        page.evaluate("delete window.finishMic")
        page.click("#start")
        page.wait_for_function("typeof finishMic === 'function'")
        page.evaluate("finishMic()")
        page.wait_for_function("stream?.getAudioTracks()[0] === testTrack")
        page.click("#stop")
        page.evaluate("finishResume()")
        checks["stopBeforeResumeReleasesTrack"] = page.evaluate("testTrack.readyState === 'ended'")
        checks["abortedResumeCannotStartCapture"] = page.locator("#start").is_enabled()

        page.evaluate("delete window.finishMic")
        page.click("#start")
        page.wait_for_function("typeof finishMic === 'function'")
        page.evaluate("finishMic()")
        page.wait_for_function("stream?.getAudioTracks()[0] === testTrack")
        page.evaluate("testTrack.stop(); testTrack.dispatchEvent(new Event('ended'))")
        page.evaluate("finishResume()")
        checks["endedBeforeResumeClearsPendingStart"] = page.locator("#start").is_enabled()
        checks["noUncaughtErrors"] = not errors
        return checks
    finally:
        page.close()


def check_https(playwright, executable, directory):
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    public = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"])
    pin = base64.b64encode(sha256(public).digest()).decode()
    root = Path(__file__).resolve().parents[1]
    server_module = runpy.run_path(str(root / "tools" / "serve-device-test.py"))
    server = server_module["serve"]((root / "audio_lab.html").read_bytes(), cert, key, port=0)
    Thread(target=server.serve_forever, daemon=True).start()
    origin = f"https://localhost:{server.server_port}"
    try:
        trust = ssl.create_default_context(cafile=str(cert))
        with urlopen(Request(origin, method="HEAD"), context=trust) as response:
            assert response.headers["Content-Security-Policy"].startswith("default-src 'none';")
            assert response.headers["Permissions-Policy"] == "microphone=(self), camera=(), geolocation=()"
        for path in ("/.git/config", "/tests/run-v6.sh"):
            try:
                with urlopen(origin + path, context=trust):
                    raise AssertionError(f"Unexpectedly served {path}")
            except HTTPError as error:
                assert error.code == 404
        with playwright.chromium.launch(executable_path=executable, args=[
            "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            "--ignore-certificate-errors-spki-list=" + pin,
        ]) as browser:
            page = browser.new_page(permissions=["microphone"], accept_downloads=True)
            errors, external = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
            page.on("request", lambda request: external.append(request.url) if not request.url.startswith(origin + "/") else None)
            page.goto(origin + "/audio_lab.html")
            assert page.evaluate("isSecureContext")
            page.click("#demo")
            assert abs(float(page.locator("#hz").inner_text().split()[0]) - 440) < 0.1
            page.click("#start")
            expect(page.locator("#traceRows tr")).to_have_count(5)
            page.click("#stop")
            payload = export_session(page)
            assert len(payload["timeline"]) >= 5
            with page.expect_download() as csv_data:
                page.click("#saveCsv")
            assert csv_data.value.path().read_text(encoding="utf-8-sig").startswith("timeMs,segment,f,")
            assert not errors and not external, (errors, external)
        return {"trustedTLSClient": True, "browserCertificatePin": True, "blockedPrivatePaths": 2,
                "secureCaptureAndExport": True, "nonLocalRequests": len(external)}
    finally:
        server.shutdown()
        server.server_close()


def export_session(page):
    with page.expect_download() as download:
        page.click("#save")
    return json.loads(download.value.path().read_text())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    args = parser.parse_args()
    helpers = runpy.run_path(str(Path(__file__).with_name("browser-v5.py")))
    server = helpers["served_pages"]()
    try:
        with sync_playwright() as playwright, tempfile.TemporaryDirectory() as tmp:
            with playwright.chromium.launch(executable_path=args.chromium, args=[
                "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            ]) as browser:
                report = check_startup(browser, f"http://127.0.0.1:{server.server_port}/v5")
                assert all(report.values()), report
            print(json.dumps({"startup": report, "https": check_https(playwright, args.chromium, Path(tmp))}))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
