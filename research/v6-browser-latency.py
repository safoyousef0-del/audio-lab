"""Measure scheduled Web Audio changes to DOM under two Linux CPU profiles."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
from statistics import median
from threading import Thread

from playwright.sync_api import sync_playwright

ARMS = ["baseline", "ordered4", "short-window", "hop25", "fast"]
ADAPTIVE_ARMS = ["baseline", "fast", "adaptive-quality", "adaptive-agreement"]
STIMULUS = """
const RealAudioContext = window.AudioContext;
window.AudioContext = class extends RealAudioContext {
  constructor() { super({sampleRate: 48000}); window.testContext = this; }
};
navigator.mediaDevices.getUserMedia = async () => {
  const audio = window.testContext;
  const sink = audio.createMediaStreamDestination();
  const oscillator = audio.createOscillator();
  const gain = audio.createGain();
  oscillator.frequency.value = 220;
  gain.gain.value = .15;
  oscillator.connect(gain).connect(sink);
  oscillator.start();
  window.changePitch = async (f, delay) => {
    const match = () => {
      const value = Number.parseFloat(document.getElementById('hz').textContent);
      return f === 0 ? !Number.isFinite(value) : Math.abs(1200 * Math.log2(value / f)) <= 15;
    };
    if (match()) return {already: true};
    return new Promise(resolve => {
      const observer = new MutationObserver(() => {
        if (!match()) return;
        observer.disconnect();
        clearTimeout(timeout);
        const domMs = performance.now() - cueWall;
        requestAnimationFrame(() => resolve({domMs, nextAnimationFrameMs: performance.now() - cueWall}));
      });
      observer.observe(document.getElementById('hz'), {childList: true, subtree: true});
      const timeout = setTimeout(() => { observer.disconnect(); resolve({missed: true}); }, 1500);
      const cueWall = performance.now() + delay;
      const cueAudio = audio.currentTime + delay / 1000;
      if (f > 0) oscillator.frequency.setValueAtTime(f, cueAudio);
      gain.gain.setValueAtTime(f ? .15 : 0, cueAudio);
    });
  };
  return sink.stream;
};
"""

HOT_LOOP = """
sources => {
  const build = src => new Function(src + '\\nreturn {windowSize, createPitchAnalyzer};')();
  const engines = sources ? sources.map(build) : [{windowSize,createPitchAnalyzer}];
  const n = engines[0].windowSize(48000);
  let seed = 0x50d2f38b;
  const arrays = Array.from({length:24}, (_, i) => Float32Array.from({length:n}, (_, j) => {
    seed = (Math.imul(seed,1664525) + 1013904223) >>> 0;
    const random = (seed / 2**31 - 1) * .06;
    const phase = 2*Math.PI*(70 + 11*i)*j/48000;
    if (i%3 === 0) return random;
    if (i%3 === 1) return .04*Math.sin(phase) + .22*Math.sin(5*phase) + random*.25;
    return .16*Math.sin(phase) + .05*Math.sin(2*phase) + random*.42;
  }));
  const analyzers = engines.map(engine => engine.createPitchAnalyzer());
  for (let i=0; i<6; i++) {
    for (const pcm of arrays) for (const analyze of analyzers) analyze(pcm,48000);
  }
  const times = analyzers.map(() => []);
  for (let i=0; i<(sources ? 4 : 1); i++) {
    const order = analyzers.length === 2 && i % 2 ? [1,0] : analyzers.map((_,j) => j);
    for (const index of order) {
      for (let loop=0; loop<12; loop++) {
        for (const pcm of arrays) {
          const began = performance.now();
          analyzers[index](pcm,48000);
          times[index].push(performance.now()-began);
        }
      }
    }
  }
  return times.map(items => {
    const p=items.sort((a,b)=>a-b);
    return {n:p.length, medianMs:p[Math.ceil(.5*p.length)-1], p95Ms:p[Math.ceil(.95*p.length)-1]};
  });
}
"""


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def timing(browser, origin, arm, throttle):
    phone_layout = throttle > 1
    viewport = {"width": 390, "height": 844} if phone_layout else {"width": 1280, "height": 800}
    page = browser.new_page(is_mobile=phone_layout, has_touch=phone_layout, viewport=viewport)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    if throttle > 1:
        page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": throttle})
    page.add_init_script(STIMULUS)
    try:
        page.goto(f"{origin}/{arm}.html")
        page.select_option("#tuning", "24")
        page.click("#start")
        page.wait_for_function("Math.abs(Number.parseFloat(document.getElementById('hz').textContent) - 220) < 3")
        rows = []
        for i in range(4):
            for kind, start, target in (("fifth", 220, 330), ("onset", 0, 220), ("octave", 220, 440)):
                setup = page.evaluate("([f,d]) => changePitch(f,d)", [start, 90])
                if setup.get("missed"):
                    raise AssertionError((arm, throttle, "setup", kind))
                candidate = page.evaluate("([f,d]) => changePitch(f,d)", [target, 85 + (i * 17) % 50])
                rows.append({"kind": kind, **candidate})
        performance = page.evaluate("({ ...perfSummary(), intervalMedianMs: percentile(perf.gaps, .5) })")
        page.click("#stop")
        cpu, = page.evaluate(HOT_LOOP)
        assert not errors and all(not row.get("already") for row in rows), (errors, rows)
        return {"trials": rows, "renderToDomMedianMs": median(r["domMs"] for r in rows if "domMs" in r),
                "callback": performance, "isolatedDsp": cpu}
    finally:
        page.context.close()


def paired_kernel(browser, origin, pages):
    arms = ("baseline", "ordered4")
    sources = [re.search(r'<script id="pitch-engine">(.*?)</script>',
                         (pages / f"{arm}.html").read_text(), re.DOTALL)[1] for arm in arms]
    results = {}
    for throttle in (1, 6):
        page = browser.new_page()
        try:
            if throttle > 1:
                page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": throttle})
            page.goto(origin + "/baseline.html")
            results[str(throttle)] = dict(zip(arms, page.evaluate(HOT_LOOP, sources), strict=True))
        finally:
            page.context.close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", type=Path)
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--kernel-only", action="store_true")
    mode.add_argument("--adaptive", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=args.pages))
    Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as pw, pw.chromium.launch(executable_path=args.chromium, args=["--no-sandbox"]) as browser:
            if args.kernel_only:
                result = {"pairedKernel": paired_kernel(browser, origin, args.pages)}
            else:
                arms = ADAPTIVE_ARMS if args.adaptive else ARMS
                result = {"profiles": {str(throttle): {arm: timing(browser, origin, arm, throttle) for arm in order}
                                       for throttle, order in ((1, arms), (6, arms[::-1]))}}
            print(json.dumps({"browser": browser.version, "synthetic": True, **result}, indent=2))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
