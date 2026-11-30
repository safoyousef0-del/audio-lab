"""Compare the V6 operational regressions with the frozen field baseline."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "b732a75a0e8a0427f6913deee0f112f5b81ad114"


def scenarios(browser, url):
    requests, errors = [], []
    with browser.new_context(
        viewport={"width": 320, "height": 740}, is_mobile=True,
        has_touch=True, permissions=["microphone"], accept_downloads=True
    ) as context:
        page = context.new_page()
        page.on("request", lambda req: requests.append(req.url))
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.add_init_script("""
            const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (...args) => {
              const stream = await capture(...args);
              window.testTrack = stream.getAudioTracks()[0];
              return stream;
            };
        """)
        page.goto(url)
        page.click("#start")
        page.wait_for_function("session.timeline.size >= 6")
        page.evaluate("""() => {
          Object.defineProperty(document, "hidden", {configurable:true, value:true});
          document.dispatchEvent(new Event("visibilitychange"));
          delete document.hidden;
        }""")
        released = page.evaluate("testTrack.readyState === 'ended'")
        retained = page.evaluate("session.timeline.size")
        if released:
            page.wait_for_timeout(150)
            assert page.evaluate("session.timeline.size") == retained
            assert "مغادرة التبويب" in page.locator("#error").inner_text()
        else:
            page.click("#stop")
        assert retained >= 6
        with page.expect_download() as exported:
            page.click("#save")
        snapshot = json.loads(exported.value.path().read_text())
        dialog = page.locator("#clearDialog")
        page.click("#clear")
        confirms = dialog.is_visible()
        if confirms:
            expect(page.locator("#cancelClear")).to_be_focused()
            page.keyboard.press("Escape")
            expect(dialog).not_to_be_visible()
            expect(page.locator("#clear")).to_be_focused()
            assert page.evaluate("session.timeline.size") == len(snapshot["timeline"])
            page.click("#clear")
            page.click("#confirmClear")
        assert page.evaluate("session.timeline.size") == 0
        assert not errors and requests == [url], (errors, requests)
        assert "audio" not in snapshot and "deviceId" not in json.dumps(snapshot)
        assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
        heights = {sel: round(page.locator(sel).bounding_box()["height"])
                   for sel in ("#cursor", "#maqamEvidence summary")}
        page.set_viewport_size({"width": 740, "height": 360})
        start_bottom = page.evaluate("""() => {
          window.scrollTo({top: 0, behavior: 'instant'});
          return Math.round(document.getElementById('start').getBoundingClientRect().bottom);
        }""")
        return {"hiddenTrackReleased": released, "clearProtected": confirms,
                "touchHeightPx": heights, "landscapeStartButtonBottomPx": start_bottom,
                "nonLocalRequests": 0}


def proxy_backend():
    module = runpy.run_path(str(ROOT / "tools/serve-device-test.py"))
    page = (ROOT / "audio_lab.html").read_bytes()
    server = module["serve"](page, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(origin + "/audio_lab.html?field=android", timeout=5) as response:
            body = response.read()
            assert body == page
            assert response.headers["Cache-Control"] == "no-store"
            assert "default-src 'none';" in response.headers["Content-Security-Policy"]
            assert response.headers["Permissions-Policy"] == "microphone=(self), camera=(), geolocation=()"
        with urlopen(Request(origin + "/", method="HEAD"), timeout=5) as response:
            assert response.read() == b"" and int(response.headers["Content-Length"]) == len(page)
        blocked = ["/.git/config", "/reports/v6-results.json", "/%2e%2e/audio_lab.html"]
        for path in blocked:
            try:
                with urlopen(origin + path, timeout=5):
                    raise AssertionError(f"Served an unintended path {path}")
            except HTTPError as error:
                assert error.code == 404
        return {"pageSha256": sha256(body).hexdigest(), "blockedPaths": len(blocked),
                "accessScope": "loopback HTTP backend"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    args = parser.parse_args()
    os.environ["AUDIO_LAB_BROWSER_BASELINE"] = BASELINE
    helper = runpy.run_path(str(ROOT / "tests/browser-v5.py"))
    server = helper["served_pages"]()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as pw, pw.chromium.launch(executable_path=args.chromium, args=[
            "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"
        ]) as browser:
            baseline = scenarios(browser, origin + "/v5previous")
            candidate = scenarios(browser, origin + "/v5")
            assert not baseline["hiddenTrackReleased"] and not baseline["clearProtected"], baseline
            assert candidate["hiddenTrackReleased"] and candidate["clearProtected"], candidate
            assert min(candidate["touchHeightPx"].values()) >= 44
            assert candidate["landscapeStartButtonBottomPx"] <= 360 < baseline["landscapeStartButtonBottomPx"]
            version = browser.version
        print(json.dumps({"browser": version, "baseline": baseline, "candidate": candidate,
                          "proxyBackend": proxy_backend()}, indent=2))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
