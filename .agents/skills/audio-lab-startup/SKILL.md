---
name: audio-lab-startup
description: Start Audio Lab locally or run its self-contained checks, browser checks, and recording audits.
---

Start in the repository root. Inspect the current branch and working tree. The application entry point is `audio_lab.html`.

- Serve the page with `python3 -m http.server 8765 --bind 127.0.0.1`. Open `http://127.0.0.1:8765/audio_lab.html` to exercise the microphone. The browser needs a secure origin and microphone permission.
- Run `bash tests/run-v6.sh self` for the synthetic regression suites. This uses Node and reads only checked-in files.
- Run `bash tests/run-v6.sh browser --timing` with Python Playwright and Chromium installed. The test uses generated WAV fixtures and a local server. Use `--endurance 45` to add a real-time synthetic capture and an accelerated retention and export check.
- Run `bash tests/run-v6.sh device` for delayed permission, cancellation, and HTTPS checks. This needs Chromium, Python Playwright, and OpenSSL. It uses virtual capture.
- Run `python3 tests/browser-firefox.py` with Firefox and GeckoDriver for the separate virtual capture and export check. Use `--firefox` and `--geckodriver` for nonstandard binary paths.
- For a physical device, use the private HTTPS instructions and worksheet in [the user guide](../../../reports/V6-user-guide.md). The server only serves the application. Use a certificate the device trusts.
- Run recording audits explicitly as described in `reports/V6-final-audit.md`. Prepare the pinned datasets in a separate local directory. Keep newly selected evaluation inputs separate from the files used for diagnosis or tuning.
- Report the exit status, baseline commit, corpus scope, and whether the browser used simulated or physical audio hardware. On GitHub, use the draft for the requested version. V6 is reviewed against develop/v5.

Review `PROJECT_STATUS.md` and `HANDOFF.md` when resuming development. Freeze the application commit and the input manifest before final evaluation.
