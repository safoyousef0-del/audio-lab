const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../audio_lab.html'), 'utf8');
const script = id => html.match(new RegExp('<script id="' + id + '">([\\s\\S]*?)<\\/script>'))[1];
const {windowSize, livePitch, yin, createTracker, assessMaqam} = Function(script('pitch-engine') + script('melody-engine') +
  '\nreturn {windowSize, livePitch, yin, createTracker, assessMaqam};')();

test('full-rate evidence restores weak fundamentals lost by decimation', () => {
  let seed = 52091;
  const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32;
  const sr = 32000, n = windowSize(sr);
  for (let i = 0; i <= 98; i++) {
    const f = 60 * (1350 / 60) ** random(), h = [3, 4, 5][i % 3];
    const a = .027 + .026 * random(), phase = 6 * random(), upper = 6 * random();
    const frames = Float32Array.from({length: n}, (_, step) => {
      const x = f * step * 2 * Math.PI / sr;
      return (.4 + .6 * step / n) * (a * Math.sin(x + phase) + .24 * Math.sin(h * x + upper)) + .025 * (2 * random() - 1);
    });
    if (i !== 63 && i !== 98) continue;
    const p = livePitch(frames, sr, yin);
    assert.ok(p && Math.abs(1200 * Math.log2(p.f / f)) < 2);
  }
});

test('irregular callbacks cannot shorten range confirmation', () => {
  const tracker = createTracker(50), p = {f: 220, quality: .99};
  for (const time of [0, 25, 50, 75, 100, 150]) assert.equal(tracker.push(p, true, time).range, null);
  assert.equal(tracker.push(p, true, 250).range, 220);
});

test('ordered evidence exposes interval, cadence, and pivot with no calibrated probability', () => {
  const events = [0, 2, 3.5, 5, 7, 9, 7, 5, 3.5, 2, 0].map((note, i) => ({midi: 60 + note, t: i * 200}));
  const result = assessMaqam(events, 0);
  assert.equal(result.id, 'rast');
  assert.equal(result.calibratedConfidence, null);
  assert.deepEqual(result.evidence.cadence, {timeMs: 2000, approachCents: -200});
  assert.equal(result.evidence.pivot.visits, 2);
  assert.ok(result.evidence.alternatives.some(row => row.id === 'rast'));
  const reversed = assessMaqam(events.slice(0, 7), 0);
  assert.equal(reversed.status, 'unknown');
  assert.equal(reversed.evidence.tonicVisits, 1);
});
