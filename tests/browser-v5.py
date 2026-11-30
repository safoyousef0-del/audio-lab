"""Run with Python Playwright and Chromium on PATH. No hardware capture or internet."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "1d7a34f1bdcc8d112d049e0b28a8867afdc6b212"
PREVIOUS_V5 = os.environ.get("AUDIO_LAB_BROWSER_BASELINE", "3bf171c")
OBSERVE = """
const originalInterval = window.setInterval;
window.callbacks = [];
window.setInterval = function(fn, delay, ...args) {
  if (delay !== 85 && delay !== 50) return originalInterval(fn, delay, ...args);
  return originalInterval(function() {
    const t = performance.now(); fn(...args);
    window.callbacks.push({start: t, work: performance.now()-t});
  }, delay);
};
const makeGain = AudioContext.prototype.createGain;
AudioContext.prototype.createGain = function(...args) {
  const gain = makeGain.apply(this, args);
  window.referenceTap = this.createAnalyser();
  window.referenceTap.fftSize = 8192; gain.connect(window.referenceTap);
  window.tapRate = this.sampleRate;
  return gain;
};
"""


def served_pages():
    current = (ROOT / "audio_lab.html").read_bytes()
    baseline = subprocess.check_output(["git", "show", BASE + ":audio_lab.html"], cwd=ROOT)
    previous = subprocess.check_output(["git", "show", PREVIOUS_V5 + ":audio_lab.html"], cwd=ROOT)
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = {"/v5": current, "/v5previous": previous, "/v41": baseline}.get(self.path)
            if data is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def synthetic_mic(filename):
    with wave.open(str(filename), "wb") as output:
        sr = 44100
        output.setparams((1, 2, sr, 0, "NONE", ""))
        second = b"".join(struct.pack("<h", round(7000 * math.sin(2 * math.pi * 220 * i / sr))) for i in range(sr))
        output.writeframes(second * 8)


def short_note_workflow(pw, executable, capture_file, origin, errors):
    # Repeated bursts cover varied offsets between microphone start and timer callbacks.
    sr = 44100
    phrases = ((.55, 220.), (.13, 330.), (.28, 0.), (.12, 550.), (.36, 0.))
    source = bytearray()
    for duration, frequency in phrases:
        n = round(sr * duration)
        for i in range(n):
            envelope = min(1, i / (sr * .008), (n - i) / (sr * .008))
            source.extend(struct.pack("<h", round(7000 * envelope * math.sin(2 * math.pi * frequency * i / sr))))
    with wave.open(str(capture_file), "wb") as output:
        output.setparams((1, 2, sr, 0, "NONE", ""))
        output.writeframes(source * 7)
    with pw.chromium.launch(executable_path=executable,
            args=["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                  "--use-file-for-fake-audio-capture=" + str(capture_file)]) as browser:
        page = browser.new_page(permissions=["microphone"])
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(origin + "/v5")
        page.click("#start")
        page.wait_for_function("""() => {
          const hz = session.timeline.toArray().map(frame => frame.f ?? 0);
          return hz.some(f => Math.abs(f - 330) < 2) && hz.some(f => Math.abs(f - 550) < 3);
        }""", timeout=10000)
        page.click("#stop")
        frames = export(page)["timeline"]
        assert any(frame["reason"] == "unvoiced" for frame in frames)
        return {str(hz): sum(frame["f"] is not None and abs(frame["f"] - hz) < 3 for frame in frames)
                for hz in (330, 550)}


def export(page):
    with page.expect_download() as event:
        page.locator("#save").click()
    download = event.value
    assert download.suggested_filename == "audio-session.json"
    return json.loads(download.path().read_text())


def clear_session(page):
    page.click("#clear")
    confirm = page.locator("#clearDialog[open] #confirmClear")
    if confirm.is_visible():
        confirm.click()


def layout(browser, origin, errors):
    measured = []
    for width in [320, 390, 768, 1280]:
        mobile = width <= 390
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=mobile,
                                device_scale_factor=2 if mobile else 1, has_touch=mobile)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(origin + "/v5")
        for mode in ("auto", "desktop", "mobile"):
            page.select_option("#viewMode", mode)
            actual = page.evaluate("""() => ({
              width: document.documentElement.scrollWidth,
              cols: getComputedStyle(document.querySelector('.layout')).gridTemplateColumns.split(' ').length,
              controlsFit: [...document.querySelectorAll('button,select,canvas,table,input')].every(el => {
                const r = el.getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth+1;
              })})""")
            expected = 1 if mode == "mobile" else (2 if width >= (651 if mode == "desktop" else 900) else 1)
            assert actual == {"width": width, "cols": expected, "controlsFit": True}, (width, mode, actual)
        page.reload()
        expect(page.locator("#viewMode")).to_have_value("mobile")
        page.close()
        measured.append(width)
    return measured


def capture_workflow(browser, origin, errors, mobile=False):
    page = browser.new_page(viewport={"width": 390 if mobile else 1280, "height": 850},
                            has_touch=mobile, is_mobile=mobile, permissions=["microphone"])
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script(OBSERVE)
    page.goto(origin + "/v5")
    page.click("#demo")
    expect(page.locator("#note")).to_have_text("A4")
    assert export(page)["timeline"] == []
    page.select_option("#ref", "432")
    page.select_option("#tuning", "24")
    page.select_option("#target", "69.5")
    page.select_option("#practice", "target")
    page.select_option("#tonic", "0")
    page.click("#start")
    expect(page.locator("#micStatus")).to_have_text("الميكروفون يعمل")
    page.wait_for_function("session.observed.count >= 3")
    page.evaluate("() => ctx.suspend()")
    page.wait_for_function("session.timeline.at(session.timeline.size-1)?.reason === 'suspended'")
    page.evaluate("() => ctx.resume()")
    page.wait_for_function("session.last !== null")
    page.click("#playRef")
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "true")
    # Measure the Web Audio gain output via a real analyser, before the device DAC.
    page.wait_for_function("""() => {
      if (!window.referenceTap) return false;
      const data = new Float32Array(referenceTap.fftSize); referenceTap.getFloatTimeDomainData(data);
      const crossings = [];
      for (let i=1;i<data.length;i++) if (data[i-1] <= 0 && data[i] > 0.00002) crossings.push(i);
      if (crossings.length < 35) return false;
      window.measuredHz = (crossings.length-1)*tapRate/(crossings.at(-1)-crossings[0]); return true;
    }""")
    hz = page.evaluate("measuredHz")
    assert abs(hz - 432 * 2 ** (.5 / 12)) < 1.0, hz
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "false")
    page.wait_for_function("session.timeline.at(session.timeline.size-1)?.f > 0")
    page.click("#stop")
    first = export(page)
    assert first["version"] == 5 and first["source"] == "microphone"
    assert first["performance"]["intervalMs"] == 50
    assert first["timelineCapacity"] >= 12000 * 85 / 50
    assert 215 < first["observed"]["min"] <= first["observed"]["max"] < 225
    frames = first["timeline"]
    assert any(f["reason"] == "suspended" and f["f"] is None for f in frames)
    assert any(f["reason"] == "reference" for f in frames)
    assert all(f["f"] is None and f["note"] is None and f["cents"] is None for f in frames if f["reason"] == "reference")
    assert all(f["referenceHz"] == 432 and f["targetMidi"] == 69.5 for f in frames)
    assert all(a["timeMs"] < b["timeMs"] for a, b in zip(frames, frames[1:]))
    valid = [f for f in frames if f["f"]]
    assert all(abs(f["noteCents"]) <= 25.001 and f["cents"] < -1100 for f in valid)
    assert first["maqam"]["id"] is None
    page.locator("#cursor").focus()
    page.keyboard.press("Home")
    expect(page.locator("#follow")).to_be_enabled()
    page.click("#follow")
    expect(page.locator("#follow")).to_be_disabled()
    page.select_option("#ref", "442")
    page.click("#start")
    page.wait_for_function("session.last !== null")
    page.click("#stop")
    again = export(page)
    assert again["timeline"][:len(frames)] == frames
    assert again["timeline"][-1]["referenceHz"] == 442
    assert again["timeline"][-1]["segment"] != frames[-1]["segment"]
    clear_session(page)
    cleared = export(page)
    assert cleared["timeline"] == [] and cleared["last"] is None and cleared["observed"]["count"] == 0
    expect(page.locator("#min")).to_have_text("—")
    page.close()
    return {"referenceHzMeasured": hz, "maskedFrames": sum(f["reason"] == "reference" for f in frames),
            "capturedFrames": len(frames)}


def lifecycle(browser, origin, errors):
    page = browser.new_page(permissions=["microphone"])
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("""const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = (...args) => new Promise((resolve, reject) => {
        window.finishRequest = async () => {
          try { const mic = await original(...args); window.delayedTrack = mic.getAudioTracks()[0]; resolve(mic); }
          catch (e) { reject(e); }
        };
      });""")
    page.goto(origin + "/v5")
    page.click("#start")
    page.wait_for_function("typeof window.finishRequest === 'function'")
    page.click("#stop")
    page.evaluate("finishRequest()")
    page.wait_for_function("window.delayedTrack?.readyState === 'ended'")
    expect(page.locator("#start")).to_be_enabled()
    assert export(page)["timeline"] == []
    page.evaluate("() => { navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('denied', 'NotAllowedError')); }")
    page.click("#start")
    expect(page.locator("#error")).to_contain_text("إذن الميكروفون")
    expect(page.locator("#start")).to_be_enabled()
    page.click("#playRef")
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "true")
    page.click("#playRef")
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "false")
    page.close()


def timing(browser, origin, errors, rounds=2):
    versions = ("v41", "v5previous", "v5")
    values = {version: {"work": [], "interval": [], "workPerSecond": []} for version in versions}
    for r in range(rounds):
        for version in (versions if r % 2 == 0 else reversed(versions)):
            page = browser.new_page(viewport={"width": 1280, "height": 800}, permissions=["microphone"])
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(OBSERVE)
            page.goto(origin + "/" + version)
            page.click("#start")
            page.wait_for_function("window.callbacks.length >= 8 && callbacks.at(-1).start - callbacks[0].start > 4500",
                                   timeout=15000)
            data = page.evaluate("window.callbacks.filter(x => x.start - callbacks[0].start >= 500)")
            page.click("#stop")
            page.close()
            values[version]["work"].extend(x["work"] for x in data)
            intervals = [b["start"] - a["start"] for a, b in zip(data, data[1:])]
            values[version]["interval"].extend(intervals)
            values[version]["workPerSecond"].append(sum(x["work"] for x in data[:-1]) * 1000 / sum(intervals))
    def stats(data):
        ordered = sorted(data)
        return {"n": len(data), "medianMs": ordered[math.ceil(len(data) * .5) - 1],
                "p95Ms": ordered[math.ceil(len(data) * .95) - 1], "meanMs": sum(data) / len(data)}
    return {key: {metric: stats(data) for metric, data in metrics.items()} for key, metrics in values.items()}


def endurance(browser, origin, errors, seconds):
    results = {}
    for version in ("v5previous", "v5"):
        page = browser.new_page(permissions=["microphone"])
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(origin + "/" + version)
        cdp = page.context.new_cdp_session(page)
        cdp.send("Performance.enable")
        page.click("#start")
        page.wait_for_function("session.timeline.size >= 20")
        cdp.send("HeapProfiler.collectGarbage")
        first = cdp.send("Runtime.getHeapUsage")["usedSize"]
        snapshot = lambda: {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
        start = snapshot()
        page.wait_for_timeout(seconds * 1000)
        finish = snapshot()
        page.click("#stop")
        cdp.send("HeapProfiler.collectGarbage")
        gain = cdp.send("Runtime.getHeapUsage")["usedSize"] - first
        live = export(page)
        assert live["performance"]["frames"] >= seconds * 16
        assert sum(217 < (frame["f"] or 0) < 223 for frame in live["timeline"]) >= seconds * 15
        assert live["timelineDropped"] == 0
        results[version] = {"liveSecondsRequested": seconds, "capturedFrames": len(live["timeline"]),
                            "rendererTaskSeconds": finish["TaskDuration"] - start["TaskDuration"],
                            "heapGrowthBytesAfterGC": gain, "performance": live["performance"]}
        clear_session(page)
        page.evaluate("""() => {
          const config = settings();
          session.begin(0, config.tonic);
          for (let i = 0; i < 48000; i++) {
            session.record(i * 50, i % 19 ? {f: 220, quality: .98} : null, null, config);
          }
          renderTimeline();
        }""")
        capacity = page.evaluate("session.timeline.size")
        expect(page.locator("#cursor")).to_be_enabled()
        page.locator("#cursor").press("Home")
        assert page.locator("#cursor").input_value() == str(48000 - capacity)
        retained = export(page)
        assert len(retained["timeline"]) == retained["timelineCapacity"] == 20400
        assert retained["timelineDropped"] == 48000 - capacity
        assert retained["timeline"][0]["timeMs"] == (48000 - capacity) * 50
        assert retained["timeline"][-1]["timeMs"] == 47999 * 50
        assert all(a["timeMs"] < b["timeMs"] for a, b in zip(retained["timeline"], retained["timeline"][1:]))
        clear_session(page)
        assert export(page)["timeline"] == []
        results[version]["accelerated"] = {"submitted": 48000, "retained": capacity,
                                           "dropped": retained["timelineDropped"], "JSONRoundTrip": True}
        page.close()
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timing", action="store_true")
    parser.add_argument("--endurance", type=int, default=0)
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    args = parser.parse_args()
    errors = []
    server = served_pages()
    try:
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            wav = Path(tmp) / "tone.wav"
            synthetic_mic(wav)
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                      "--use-file-for-fake-audio-capture=" + str(wav)])
            origin = "http://127.0.0.1:" + str(server.server_port)
            result = {"chromium": browser.version, "viewportsPx": layout(browser, origin, errors),
                      "desktop": capture_workflow(browser, origin, errors),
                      "mobileEmulation": capture_workflow(browser, origin, errors, mobile=True)}
            lifecycle(browser, origin, errors)
            result["shortNoteCaptureFrames"] = short_note_workflow(pw, args.chromium, Path(tmp) / "short.wav", origin, errors)
            result["lifecycle"] = "passed"
            if args.timing:
                result["browserTiming"] = timing(browser, origin, errors)
            if args.endurance:
                result["endurance"] = endurance(browser, origin, errors, args.endurance)
            browser.close()
            assert not errors, errors
            result["uncaughtPageErrors"] = errors
            print(json.dumps(result, indent=2))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
