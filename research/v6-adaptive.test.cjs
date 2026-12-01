const assert = require('node:assert/strict');
const {test} = require('node:test');
const {loadEngine} = require('../tests/final-v5.cjs');
const {frozenPage, variant} = require('./v6-latency-variants.cjs');

const sr = 48000;
const full = Float32Array.from({length: 4096}, (_, i) => .2 * Math.sin(2 * Math.PI * 220 * i / sr));
const oneHalf = full.slice();
oneHalf.fill(0, 0, oneHalf.length / 2);
const note = {f: 220, quality: .99};

function tracker(arm) {
  return loadEngine(variant(frozenPage(), arm)).createTracker(50);
}

for (const arm of ['adaptive-quality', 'adaptive-agreement']) {
  test(arm + ' accelerates a clean onset and still confirms an octave jump', () => {
    const t = tracker(arm);
    assert.equal(t.push(note, true, 0, false, full, sr).display.f, 220);
    assert.equal(t.push({...note, f: 440}, true, 50, false, full, sr).display, null);
    assert.equal(t.push({...note, f: 440}, true, 100, false, full, sr).display.f, 440);
  });

  test(arm + ' requires a second frame for a weak or short-window onset', () => {
    for (const candidate of [{...note, quality: .97}, {...note, shortWindow: true}]) {
      const t = tracker(arm);
      assert.equal(t.push(candidate, true, 0, false, full, sr).display, null);
      assert.equal(t.push(candidate, true, 50, false, full, sr).display.f, 220);
    }
  });

  test(arm + ' keeps the range confirmation timeline', () => {
    const t = tracker(arm), stable = tracker('baseline');
    for (let i = 0; i < 12; i++) {
      const p = i < 6 ? note : {...note, f: 440};
      assert.equal(t.push(p, true, i * 50, false, full, sr).range,
        stable.push(p, true, i * 50, false, full, sr).range);
    }
  });
}

test('agreement requires periodic evidence on both sides of the frame', () => {
  const t = tracker('adaptive-agreement');
  assert.equal(t.push(note, true, 0, false, oneHalf, sr).display, null);
  assert.equal(t.push(note, true, 50, false, full, sr).display.f, 220);
});
