// Reuse the frozen V6 regression sets and add stimulus-to-analysis timing.
const assert = require('node:assert/strict');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {isDeepStrictEqual} = require('node:util');
const {baseline, frozenPage, variants, adaptiveVariants, variant} = require('./v6-latency-variants.cjs');

process.env.AUDIO_LAB_BASELINE = baseline;
const {loadEngine, observations, fifthCases, pitchStats, shortCases, shortStats, realStats, v6Files}
  = require('../tests/final-v5.cjs');
const html = frozenPage();
const adaptive = process.argv.includes('--adaptive');
const arms = adaptive ? adaptiveVariants : variants;
const engines = Object.fromEntries(arms.map(arm => [arm, loadEngine(variant(html, arm))]));
const stableTracker = engines.fast.createTracker;
engines.fast.createTracker = interval => {
  const tracker = stableTracker(interval);
  return {...tracker, push: (pitch, _stable, ...rest) => tracker.push(pitch, false, ...rest)};
};
const windowCases = fifthCases(0xcad13a72, true);
const sr = 48000;
const cents = (a, b) => 1200 * Math.abs(Math.log2(a / b));

function measure(eng, audio, rate, exact) {
  const n = eng.windowSize(rate);
  const hop = Math.round(eng.hop * rate / 1000);
  const analyze = eng.createPitchAnalyzer();
  const tracker = eng.createTracker(eng.hop);
  const decision = {};
  const ref = exact ? engines.baseline.createPitchAnalyzer() : null;
  const refDecision = {};
  const out = [];
  for (let end = n; end <= audio.length; end += hop) {
    const buf = audio.subarray(end - n, end);
    const p = analyze(buf, rate, decision);
    if (exact) {
      const expected = ref(buf, rate, refDecision);
      if (!isDeepStrictEqual(p, expected) || !isDeepStrictEqual(decision, refDecision)) {
        throw new Error('Ordered kernel changed the analyzer result');
      }
    }
    const centerMs = (end - n / 2) * 1000 / rate;
    const reading = tracker.push(p, true, centerMs, decision.tailRejected, buf, rate);
    out.push({centerMs, endMs: end * 1000 / rate, frequency: reading.display?.f ?? null});
  }
  return out;
}

const phrases = {
  onsetLow: [0, 82.41, 0, 360],
  onsetMiddle: [0, 220, 0, 360],
  octaveJump: [220, 440, 220, 360],
  fifthJump: [220, 330, 220, 360],
  close42: [220, 220 * 2 ** (42 / 1200), 220, 300],
  close50: [220, 220 * 2 ** (50 / 1200), 220, 300],
  ornament55: [220, 330, 220, 55],
  ornament90: [220, 330, 220, 90],
  ornament115: [220, 330, 220, 115],
};
function summary(values) {
  const sorted = values.slice().sort((a, b) => a - b);
  const at = q => sorted[Math.ceil(q * sorted.length) - 1] ?? null;
  return {p50: at(.5), p95: at(.95)};
}
function samples([prev, target, next, duration], phaseIndex) {
  const onset = 364 + (phaseIndex * 17) % 50;
  const offset = onset + duration;
  let phase = phaseIndex * .31;
  let noiseSeed = (0x6a71820a + phaseIndex) >>> 0;
  const audio = Float32Array.from({length: Math.round((offset + 260) * sr / 1000)}, (_, i) => {
    const t = i * 1000 / sr;
    const f = t < onset ? prev : t < offset ? target : next;
    phase += 2 * Math.PI * f / sr;
    const env = f === 0 ? 0 : Math.min(1, Math.max(0, prev === 0 ? (t - onset) / 5 : 1), next === 0 ? (offset - t + 5) / 5 : 1);
    noiseSeed = (Math.imul(noiseSeed, 1664525) + 1013904223) >>> 0;
    return env * (.16 * Math.sin(phase) + .045 * Math.sin(2 * phase + .3)) + .006 * (noiseSeed / 2 ** 31 - 1);
  });
  return {audio, onset, offset, target};
}

const trials = Object.fromEntries(Object.entries(phrases).map(([type, event]) =>
  [type, Array.from({length: 24}, (_, i) => samples(event, i))]));
function stimulus(eng, exact) {
  return Object.fromEntries(Object.entries(trials).map(([type, cases]) => {
    const delays = [];
    let beforeEnd = 0;
    for (const {audio, onset, offset, target} of cases) {
      const row = measure(eng, audio, sr, exact).find(row => row.centerMs >= onset && row.centerMs < offset
        && row.frequency !== null && cents(row.frequency, target) <= 15);
      if (!row) continue;
      delays.push(row.endMs - onset);
      beforeEnd += Number(row.endMs < offset);
    }
    return [type, {trials: cases.length, centerHits: delays.length, beforeNoteEnded: beforeEnd, onsetToWindowEndMs: summary(delays)}];
  }));
}

function exactOnReal(directory) {
  let compared = 0;
  for (const file of v6Files) {
    const pcm = execFileSync('ffmpeg', ['-v', 'error', '-i', path.join(directory, file + '.wav'), '-af', 'pan=mono|c0=c1',
      '-ar', '44100', '-f', 'f32le', 'pipe:1'], {maxBuffer: 16 * 1024 * 1024});
    const audio = new Float32Array(pcm.buffer, pcm.byteOffset, pcm.byteLength / 4);
    compared += measure(engines.ordered4, audio, 44100, true).length;
    assert.deepEqual(observations(engines.baseline, audio, 44100), observations(engines.ordered4, audio, 44100));
  }
  return compared;
}

function compareToStable(stable, candidate) {
  const failures = [];
  function minimum(name, actual, expected) { if (actual < expected - 1e-8) failures.push({name, actual, expected, bound: 'min'}); }
  function maximum(name, actual, expected) { if (actual > expected + 1e-8) failures.push({name, actual, expected, bound: 'max'}); }
  minimum('fifth.within15', candidate.fifth.within15, stable.fifth.within15);
  for (const metric of ['missed', 'over100']) maximum('fifth.' + metric, candidate.fifth[metric], stable.fifth[metric]);
  for (const [duration, ref] of Object.entries(stable.short.byDuration)) {
    minimum('short.' + duration, candidate.short.byDuration[duration].within15, ref.within15);
  }
  maximum('short.falseEvents', candidate.short.falseEvents, stable.short.falseEvents);
  for (const cohort of ['mir1k', 'mir1kWithSyntheticNoise']) {
    for (const metric of ['shownWithin15', 'shownWithin50']) minimum(cohort + '.' + metric, candidate[cohort][metric], stable[cohort][metric]);
    for (const metric of ['shownFalseVoiced', 'shownOctaveErrors']) maximum(cohort + '.' + metric, candidate[cohort][metric], stable[cohort][metric]);
  }
  for (const [event, ref] of Object.entries(stable.stimuli)) {
    const row = candidate.stimuli[event];
    minimum(event + '.centerHits', row.centerHits, ref.centerHits);
    minimum(event + '.beforeNoteEnded', row.beforeNoteEnded, ref.beforeNoteEnded);
    for (const metric of ['p50', 'p95']) {
      if (row.onsetToWindowEndMs[metric] !== null && ref.onsetToWindowEndMs[metric] !== null) {
        maximum(event + '.' + metric, row.onsetToWindowEndMs[metric], ref.onsetToWindowEndMs[metric]);
      }
    }
  }
  const onset = candidate.stimuli.onsetMiddle.onsetToWindowEndMs.p50;
  if (onset !== null) minimum('onsetMiddle.savingMs', stable.stimuli.onsetMiddle.onsetToWindowEndMs.p50 - onset, 25);
  return {passes: failures.length === 0, failures};
}

function main() {
  const directory = process.argv[2];
  if (!directory) throw new Error('Pass the pinned MIR-1K directory');
  const results = {};
  for (const [name, engine] of Object.entries(engines)) {
    const fifth = pitchStats(engine, windowCases.map(test => {
      const size = engine.windowSize(test.sr);
      const i = (test.buf.length - size) >> 1;
      return {...test, buf: test.buf.subarray(i, i + size)};
    }));
    delete fifth.failures;
    results[name] = {
      windowSamplesAt48k: engine.windowSize(sr), hopMs: engine.hop, fifth,
      short: shortStats(engine, shortCases(0x7bd6e426, true)),
      mir1k: realStats(engine, directory, v6Files).totals,
      mir1kWithSyntheticNoise: realStats(engine, directory, v6Files, true).totals,
      stimuli: stimulus(engine, name === 'ordered4'),
    };
  }
  if (adaptive) {
    const checks = Object.fromEntries(Object.entries(results).slice(1).map(([name, arm]) => [name, compareToStable(results.baseline, arm)]));
    console.log(JSON.stringify({arms: results, stableGates: checks}, null, 2));
  } else {
    assert.deepEqual(results.baseline, results.ordered4);
    console.log(JSON.stringify({comparedRealAnalyzerFrames: exactOnReal(directory), arms: results}, null, 2));
  }
}

main();
