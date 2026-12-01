"""Chromium regressions, export, and synthetic Web Audio input-to-DOM latency."""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import statistics
import tempfile

from playwright.sync_api import expect, sync_playwright

os.environ.setdefault("AUDIO_LAB_BROWSER_BASELINE", "c4c16aa")
helpers = runpy.run_path(str(Path(__file__).with_name("browser-v5.py")))

# Feed the production microphone input with a generated MediaStream. The two timestamps
# bound the AudioContext-to-DOM path. Physical device and screen latency are outside it.
STIMULUS = """
const StandardAudioContext = window.AudioContext;
window.AudioContext = class extends StandardAudioContext {
  constructor(...args) { super(...args); window.measureContext = this; }
};
navigator.mediaDevices.getUserMedia = async function() {
  const audio = window.measureContext;
  const dest = audio.createMediaStreamDestination();
  const oscillator = audio.createOscillator(), gain = audio.createGain();
  oscillator.frequency.value = 220;
  gain.gain.value = .15;
  oscillator.connect(gain).connect(dest); oscillator.start();
  window.playStimulus = async function(hz, delay) {
    const contextTime = audio.currentTime;
    const wallTime = performance.now();
    oscillator.frequency.setValueAtTime(hz, contextTime + delay / 1000);
    return await new Promise((resolve, reject) => {
      const display = document.getElementById('hz');
      const observer = new MutationObserver(() => {
        if (Math.abs(Number.parseFloat(display.textContent) - hz) <= 3) {
          observer.disconnect(); clearTimeout(timeout); resolve(performance.now() - wallTime - delay);
        }
      });
      observer.observe(display, {characterData: true, subtree: true, childList: true});
      const timeout = setTimeout(() => { observer.disconnect(); reject(Error('Unobserved pitch step')); }, 2500);
    });
  };
  return dest.stream;
};
"""


def latency(browser, origin, errors):
    results = {}
    for route, version in (("/v41", "v41"), ("/v5previous", "v5"), ("/v5", "v6")):
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(STIMULUS)
        page.goto(origin + route)
        page.click("#start")
        page.wait_for_function("Math.abs(Number.parseFloat(document.querySelector('#hz').textContent) - 220) < 3")
        delays = []
        for i in range(12):
            delays.append(page.evaluate("([f, delay]) => playStimulus(f, delay)", [330 if i % 2 == 0 else 220, 90 + (i * 17) % 60]))
        page.click("#stop")
        page.close()
        assert min(delays) >= 0
        results[version] = {"trials": delays, "medianMs": statistics.median(delays), "maxMs": max(delays)}
    return results


def evidence_export(browser, origin, errors):
    external = []
    page = browser.new_page(accept_downloads=True)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: external.append(r.url) if not r.url.startswith(origin + "/") else None)
    page.goto(origin + "/v5")
    expect(page.locator(".eyebrow")).to_contain_text("V6")
    page.select_option("#referenceDuration", ".4")
    page.click("#playRef")
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#playRef")).to_have_attribute("aria-pressed", "false", timeout=2500)
    page.select_option("#tonic", "0")
    page.evaluate("""() => {
      const config = settings();
      let t = 0;
      for (const offset of [0,2,3.5,5,7,9,7,5,3.5,2,0,2,0]) {
        const f = noteFrequency(60 + offset, config.referenceHz);
        for (let i = 0; i < 4; i++) { session.record(t, {f, quality: .99}, null, config); t += 50; }
      }
      session.record(t, null, null, config, 'unvoiced');
      renderAnalysis();
    }""")
    page.click("#maqamEvidence summary")
    expect(page.locator("#phraseEvidence")).to_contain_text("زيارات القرار")
    expect(page.locator("#modalAlternatives")).to_contain_text("راست")
    payload = helpers["export"](page)
    assert payload["version"] == 5 and payload["engineVersion"] == 6
    assert payload["maqam"]["calibratedConfidence"] is None
    assert payload["maqam"]["evidence"]["cadence"]["timeMs"] is not None
    with page.expect_download() as info:
        page.click("#saveCsv")
    download = info.value
    assert download.suggested_filename == "audio-session.csv"
    table = list(csv.DictReader(io.StringIO(download.path().read_text(encoding="utf-8-sig"))))
    assert len(table) == len(payload["timeline"]) == 53
    assert table[-1]["reason"] == "unvoiced" and table[-1]["f"] == ""
    assert table[0]["note"] == payload["timeline"][0]["note"]
    assert not external, external
    page.close()
    return {"csvRows": len(table), "jsonEngineVersion": payload["engineVersion"], "nonLocalRequests": external}


def reading_mode_preference(browser, origin, errors):
    for mobile, width in ((False, 1280), (True, 390)):
        with browser.new_context(is_mobile=mobile, has_touch=mobile, viewport={"width": width, "height": 844},
                                 permissions=["microphone"], accept_downloads=True) as context:
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/v5")
            mode = page.locator("#stability")
            expect(mode).to_have_value("stable")
            expect(mode).to_have_accessible_description(re.compile("المستقر.*اللحظي.*المتصفح"))
            mode.select_option("fast")
            page.reload()
            expect(mode).to_have_value("fast")
            page.click("#start")
            page.wait_for_function("session.last !== null && session.timeline.at(session.timeline.size - 1)?.stability === 'fast'")
            mode.select_option("stable")
            page.wait_for_function("session.last !== null && session.timeline.at(session.timeline.size - 1)?.stability === 'stable'")
            page.click("#stop")
            exported = helpers["export"](page)
            assert exported["stability"] == "stable"
            assert {row["stability"] for row in exported["timeline"] if row["f"] is not None} == {"fast", "stable"}
            page.reload()
            expect(mode).to_have_value("stable")

    with browser.new_context() as context:
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""Object.defineProperty(window, 'localStorage', {get() {
          throw new DOMException('Storage blocked for this test', 'SecurityError');
        }});""")
        page.goto(origin + "/v5")
        page.select_option("#stability", "fast")
        expect(page.locator("#stability")).to_have_value("fast")
        page.reload()
        expect(page.locator("#stability")).to_have_value("stable")
    return {"desktopAndMobileReload": True, "liveSwitchExported": True, "blockedStorageFallback": True}


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--chromium", default=shutil.which("chromium"))
    cli.add_argument("--timing", action="store_true")
    cli.add_argument("--endurance", type=int, default=0)
    args = cli.parse_args()
    server = helpers["served_pages"]()
    origin = f"http://127.0.0.1:{server.server_port}"
    errors = []
    try:
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            wav = Path(tmp) / "tone.wav"
            helpers["synthetic_mic"](wav)
            with pw.chromium.launch(executable_path=args.chromium, args=[
                "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                "--use-file-for-fake-audio-capture=" + str(wav),
            ]) as browser:
                result = {"chromium": browser.version, "readingModePreference": reading_mode_preference(browser, origin, errors),
                          "viewportsPx": helpers["layout"](browser, origin, errors),
                          "desktop": helpers["capture_workflow"](browser, origin, errors),
                          "mobileEmulation": helpers["capture_workflow"](browser, origin, errors, mobile=True),
                          "evidenceAndExport": evidence_export(browser, origin, errors),
                          "syntheticAudioToDOM": latency(browser, origin, errors)}
                helpers["lifecycle"](browser, origin, errors)
                result["shortNoteCaptureFrames"] = helpers["short_note_workflow"](pw, args.chromium, Path(tmp) / "short.wav", origin, errors)
                if args.timing:
                    result["browserTiming"] = helpers["timing"](browser, origin, errors)
                if args.endurance:
                    result["endurance"] = helpers["endurance"](browser, origin, errors, args.endurance)
            assert not errors, errors
            print(json.dumps(result, indent=2))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
