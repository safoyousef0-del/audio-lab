const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../audio_lab.html'), 'utf8');
function script(id) {
  const start = html.indexOf('<script id="' + id + '">');
  return html.slice(html.indexOf('>', start) + 1, html.indexOf('</script>', start));
}
const {yin, livePitch, windowSize, createTracker, describePitch, noteName, noteFrequency,
  createPhrase, createSession, createTimeline, assessMaqam, createPitchAnalyzer} = Function(script('pitch-engine') + script('melody-engine') +
  '\nreturn {yin, livePitch, windowSize, createTracker, describePitch, noteName, noteFrequency, createPhrase, createSession, createTimeline, assessMaqam, createPitchAnalyzer};')();
const p = (f, quality = .98) => ({f, quality});
const config = {referenceHz: 440, divisions: 24, targetMidi: null, stability: 'stable', tonic: 0};
const tuningError = (f, target) => Math.abs(1200 * Math.log2(f / target));
test('unseen phases and dominant third harmonic resolve to their weak fundamental', () => {
  for (const sr of [32000, 44100, 48000, 88200, 96000, 192000]) {
    for (const f of [83.5, 126.3, 207.65, 316.6, 488.2]) {
      for (const phase of [.13, 1.7]) {
        const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => {
          const x = phase + 2 * Math.PI * f * i / sr;
          return .054 * Math.sin(x) + .028 * Math.sin(2 * x + .4) + .24 * Math.sin(3 * x + .77);
        });
        const observed = livePitch(buf, sr, yin);
        assert.ok(observed && tuningError(observed.f, f) < 12, JSON.stringify({sr, f, phase, observed}));
      }
    }
  }
});
test('invalid input and near-Nyquist tones stay unvoiced after decimation', () => {
  for (const sr of [32000, 44100, 48000, 96000, 192000]) {
    for (const f of [35, 1700, 2000, 3020, sr / 2 - 330]) {
      const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => .2 * Math.sin(2 * Math.PI * f * i / sr));
      assert.equal(livePitch(buf, sr, yin), null, 'sr=' + sr + ', f=' + f);
    }
    const invalid = new Float32Array(windowSize(sr)); invalid[invalid.length - 1] = NaN;
    assert.equal(livePitch(invalid, sr, yin), null);
  }
  assert.equal(livePitch(null, 48000, yin), null);
  assert.equal(yin(new Float32Array(2), 44100), null);
});
test('range rejects weak plateaus and transient octave errors in stable and raw modes', () => {
  for (const stable of [true, false]) {
    const t = createTracker(), push = (f, q) => t.push(p(f, q), stable);
    for (const f of [220, 220, 221]) push(f);
    for (let i = 0; i < 12; i++) assert.equal(push(82, .88).range, null);
    for (let i = 0; i < 4; i++) assert.equal(push(440).range, null);
    assert.equal(push(220).range, null);
    assert.equal(push(220).range, null);
    assert.equal(push(220).range, 220);
    for (let i = 0; i < 4; i++) assert.equal(push(110).range, null);
    assert.equal(push(110).range, 110);
  }
});
test('range and initial display reacquire across a dropped callback or silence', () => {
  const t = createTracker(), sample = time => t.push(p(220), true, time);
  sample(0); sample(85);
  assert.equal(sample(400).display, null);
  assert.equal(sample(485).range, null);
  assert.equal(sample(570).range, 220);
  t.push(null, true, 655);
  assert.equal(sample(740).range, null);
  assert.equal(t.push(p(5000), false).display, null);
  assert.equal(t.push(p(100, Infinity), false).display, null);
});
test('half steps, quarter tones, target cents, octaves and reference share the same tuning', () => {
  for (const ref of [432, 440, 442]) {
    assert.equal(noteFrequency(69, ref), ref);
    assert.equal(noteFrequency(81, ref), 2 * ref);
    const f = noteFrequency(69.5, ref);
    const d = describePitch(p(f), {...config, referenceHz: ref, targetMidi: 69});
    assert.equal(d.note, 'A4 +¼'); assert.ok(Math.abs(d.cents - 50) < 1e-8);
    assert.ok(Math.abs(d.noteCents) < 1e-8);
    const twelve = describePitch(p(noteFrequency(69.45, ref)), {...config, referenceHz: ref, divisions: 12});
    assert.equal(twelve.note, 'A4'); assert.ok(Math.abs(twelve.cents - 45) < 1e-8);
  }
  assert.equal(noteName(71.5), 'B4 +¼'); assert.equal(noteName(72), 'C5');
});
test('session snapshots settings, time gaps and missing pitch, clears atomically, bounds memory', () => {
  const s = createSession(4);
  s.begin(800, 0);
  const first = s.record(840, p(220), 220, config);
  s.record(925, null, null, config, 'reference');
  const later = s.record(1300, p(221), 221, config);
  assert.equal(first.timeMs, 40); assert.notEqual(first.segment, later.segment);
  assert.equal(s.timeline.at(1).f, null); assert.equal(s.timeline.at(1).reason, 'reference');
  const next = s.record(1385, p(220), null, {...config, referenceHz: 432});
  assert.notEqual(later.segment, next.segment);
  assert.equal(first.referenceHz, 440); assert.equal(next.referenceHz, 432);
  s.record(1470, null, null, config); assert.equal(s.timeline.dropped, 1);
  assert.deepEqual(s.timeline.toArray().map(x => x.timeMs), [125, 500, 585, 670]);
  assert.deepEqual(s.observed, {min: 220, max: 221, count: 2});
  s.clear(); assert.deepEqual(s.observed, {min: null, max: null, count: 0});
  assert.equal(s.timeline.size, 0); assert.equal(s.timeline.dropped, 0);
  assert.equal(s.record(3000, p(330), null, config).timeMs, 0);
  const ring = createTimeline(3);
  for (let i = 0; i < 20; i++) ring.push(i);
  assert.deepEqual(ring.toArray(), [17, 18, 19]); assert.equal(ring.at(-1), null);
});
const degrees = {rast: [0, 2, 3.5, 5, 7, 9], bayati: [0, 1.5, 3, 5, 7, 8],
  hijaz: [0, 1, 4, 5, 7, 8], nahawand: [0, 2, 3, 5, 7, 8]};
const order = [0, 1, 2, 3, 4, 5, 4, 3, 2, 1, 0, 1, 0];
function feed(phrase, offsets, tonic, t = 0, quality = .98) {
  const edges = [], changes = [];
  for (const [i, interval] of offsets.entries()) {
    for (let k = 0; k < 3; k++) {
      t += 85;
      const out = phrase.push({midi: 60 + (tonic ?? 0) + interval + .07 * Math.sin(i + k), quality}, t, tonic);
      if (out.transition) edges.push(out.transition);
      if (out.maqamChange) changes.push(out.maqamChange);
    }
  }
  return {t, edges, changes, result: phrase.assessment};
}
test('four template phrases require independent notes, cadence and a selected tonic; transpose by quarters', () => {
  for (const [id, scale] of Object.entries(degrees)) {
    for (const tonic of [0, 2, 3.5]) {
      const phrase = createPhrase();
      const {result, edges} = feed(phrase, order.map(i => scale[i]), tonic);
      assert.equal(result.id, id); assert.ok(result.confidence >= 75 && result.confidence <= 100);
      assert.ok(edges.length >= 10); assert.ok(Math.abs(edges[0].cents - 100 * scale[1]) <= 12);
    }
  }
});
test('abstains for sparse, common, out-of-model, ascending-only, detuned and uncertain phrases', () => {
  const inputs = [[0, 0, 0, 0], [0, 5, 7, 5, 0, 5, 0], [0, 2, 3.5, 5, 7, 9, 10.5, 12],
    order.map(i => [0, 1, 3, 5, 7, 8][i]), order.map(i => [0, 2, 4, 5, 7, 9][i]),
    order.map(i => [0, 1.75, 3, 5, 7, 8][i])];
  for (const seq of inputs) assert.equal(feed(createPhrase(), seq, 0).result.id, null, JSON.stringify(seq));
  assert.equal(feed(createPhrase(), order.map(i => degrees.rast[i]), null).result.id, null);
  assert.equal(feed(createPhrase(), order.map(i => degrees.rast[i]), 0, 0, .88).result.id, null);
  const melody = order.map(i => ({midi: 60.44 + degrees.rast[i]}));
  assert.equal(assessMaqam(melody, 0).id, null);
});
test('transitions require a held new pitch and cannot cross a rest or interrupted session', () => {
  const a = createPhrase();
  a.push({midi: 60, quality: 1}, 0, 0); a.push({midi: 60, quality: 1}, 85, 0);
  assert.equal(a.push({midi: 60.5, quality: .98}, 170, 0).transition, undefined);
  const e = a.push({midi: 60.5, quality: .98}, 255, 0).transition;
  assert.equal(e.cents, 50); assert.equal(e.timeMs, 170);
  a.push(null, 340, 0);
  a.push({midi: 64, quality: 1}, 425, 0);
  assert.equal(a.push({midi: 64, quality: 1}, 510, 0).transition, undefined);
  a.reset(0); assert.equal(a.assessment.id, null);
});
test('a sustained change of model yields one timestamped event; silence expires the result', () => {
  const a = createPhrase();
  const first = feed(a, order.map(i => degrees.bayati[i]), 0);
  assert.equal(first.result.id, 'bayati');
  const second = feed(a, [...order, ...order].map(i => degrees.hijaz[i]), 0, first.t);
  assert.equal(second.result.id, 'hijaz'); assert.equal(second.changes.length, 1);
  assert.equal(second.changes[0].from, 'bayati'); assert.equal(second.changes[0].to, 'hijaz');
  a.push(null, second.t + 1200, 0); assert.equal(a.assessment.id, null);
});
test('isolated out-of-band partials cannot validate subharmonics; missing fundamentals with two harmonics can', () => {
  for (const sr of [32000, 44100, 48000, 96000]) {
    for (const f of [2820, 3899, 4231, 6555, 10124, 12448, 13859]) {
      const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => .32 * Math.cos(2 * Math.PI * f * i / sr + .21));
      assert.equal(livePitch(buf, sr, yin), null, JSON.stringify({sr, f}));
    }
    for (const f of [110, 220, 390]) {
      const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => {
        const phase = 2 * Math.PI * f * i / sr;
        return .16 * Math.sin(2 * phase) + .14 * Math.sin(3 * phase);
      });
      const got = livePitch(buf, sr, yin);
      assert.ok(got && tuningError(got.f, f) < 10);
    }
  }
});
test('microphone analysis path preserves a quarter-tone phrase even on a 12-note display', () => {
  const sr = 44100, session = createSession(), tracker = createTracker(), config12 = {...config, divisions: 12, tonic: 2};
  let t = 0;
  for (const i of order) {
    const frequency = noteFrequency(62 + degrees.bayati[i], config12.referenceHz);
    for (let count = 0; count < 4; count++) {
      const buf = Float32Array.from({length: windowSize(sr)}, (_, j) => .22 * Math.sin(2 * Math.PI * frequency * j / sr + count));
      const raw = livePitch(buf, sr, yin), tracked = tracker.push(raw, true, t);
      session.record(t, tracked.display, tracked.range, config12); t += 85;
    }
  }
  assert.equal(session.phrase.assessment.id, 'bayati');
  assert.ok(session.timeline.toArray().some(f => f.maqamAssessment?.id === 'bayati'));
  assert.ok(session.timeline.toArray().some(f => f.transition?.cents >= 146 && f.transition.cents <= 154));
  assert.ok(session.timeline.toArray().filter(f => f.note).every(f => !f.note.includes('¼')));
});
test('undersampled harmonic basins can be refined at the preceding sample rate', () => {
  const sr = 44100;
  for (const f of [987.7666, 1357.1455]) {
    const b = Float32Array.from({length: windowSize(sr)}, (_, i) => {
      const x = .35 + 2 * Math.PI * f * i / sr;
      return .056 * Math.sin(x) + .025 * Math.sin(2 * x) + .26 * Math.sin(3 * x + .2);
    });
    const result = livePitch(b, sr, yin);
    assert.ok(result && tuningError(result.f, f) < 5);
  }
});
test('a verified weak fundamental can coexist with a dominant fifth partial', () => {
  for (const sr of [32000, 44100, 48000, 96000]) {
    for (const f of [95.3, 147.2, 251.4, 363.7]) {
      const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => {
        const x = 2 * Math.PI * f * i / sr;
        return .06 * Math.sin(x + .3) + .25 * Math.sin(5 * x + 1.1);
      });
      const estimate = livePitch(buf, sr, yin);
      assert.ok(estimate && tuningError(estimate.f, f) <= 15, JSON.stringify({f, sr, estimate}));
    }
  }
});
test('the quicker cadence preserves the time needed to expand the range', () => {
  const tracker = createTracker(50);
  let time = 0;
  const push = f => tracker.push(p(f), true, (time += 50));
  for (let i = 0; i < 4; i++) assert.equal(push(220).range, null);
  assert.equal(push(220).range, 220);
  for (let i = 0; i < 7; i++) assert.equal(push(440).range, null);
  assert.equal(push(440).range, 440);
});
test('fractional lag recovery resolves strong fifths at low sample rate', () => {
  const sr = 22050;
  for (const f of [94.067, 814.981, 885.299, 1059.869]) {
    const buf = Float32Array.from({length: windowSize(sr)}, (_, i) => {
      const x = 2 * Math.PI * f * i / sr;
      return (.5 + .5 * i / windowSize(sr)) * (.049 * Math.sin(x + .8) + .25 * Math.sin(5 * x + 1.31));
    });
    const supported = livePitch(buf, sr, yin);
    assert.ok(supported && tuningError(supported.f, f) <= 15, JSON.stringify({sr, f, supported}));
  }
});
test('dense pitch samples do not shorten the evidence required for a maqam note event', () => {
  const phrase = createPhrase();
  for (const t of [0, 50, 100]) phrase.push({midi: 60, quality: 1}, t, 0);
  for (const t of [150, 200]) assert.equal(phrase.push({midi: 62, quality: 1}, t, 0).transition, undefined);
  const {transition} = phrase.push({midi: 62, quality: 1}, 250, 0);
  assert.equal(transition.cents, 200);
  assert.equal(transition.timeMs, 150);
});

test('the capture analyzer drops periodic sound confined to the window tail', () => {
  const sr = 48000, n = windowSize(sr), analyze = createPitchAnalyzer();
  const frame = Float32Array.from({length: n}, (_, i) => i < n / 2 - 500 ? .2 * Math.sin(2 * Math.PI * 220 * i / sr) : 0);
  assert.equal(analyze(frame, sr), null);
  for (const f of [110, 880, 195, 442]) {
    for (let i = 0; i < n; i++) frame[i] = .2 * Math.sin(2 * Math.PI * f * i / sr);
    const p = analyze(frame, sr);
    assert.ok(p && tuningError(p.f, f) <= 15);
    const legacy = livePitch(frame, sr, yin);
    assert.deepEqual(p, legacy);
  }
  frame[0] = NaN;
  assert.equal(analyze(frame, sr), null);
});
test('maqam match scores are exported with uncalibrated confidence and explicit jins evidence', () => {
  const phrase = createPhrase();
  const {result} = feed(phrase, order.map(i => degrees.rast[i]), 0);
  assert.equal(result.id, 'rast');
  assert.equal(result.matchScore, result.confidence);
  assert.equal(result.calibratedConfidence, null);
  assert.deepEqual(result.ajnas, {lower: 'راست', upper: null, pivotCents: 700});
  assert.equal(result.cadentialApproach, true);
});

test('a rejected window stays empty without delaying the return of an established note', () => {
  const tracker = createTracker(50);
  tracker.push(p(220), true, 0);
  assert.ok(tracker.push(p(220), true, 50).display);
  assert.deepEqual(tracker.push(null, true, 100, true), {display: null, range: null});
  assert.ok(tracker.push(p(220), true, 150).display);
  tracker.push(null, true, 200, true);
  tracker.push(null, true, 250, true);
  assert.equal(tracker.push(p(220), true, 300).display, null);
});
