// node tests/v6-reference.cjs [--fixture-dir DIRECTORY] [--rate HZ]
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {parseArgs} = require('node:util');

const revision = 'b732a75a0e8a0427f6913deee0f112f5b81ad114';
const root = path.resolve(__dirname, '..');
const app = execFileSync('git', ['show', revision + ':audio_lab.html'], {cwd: root, encoding: 'utf8'});
const appSha256 = createHash('sha256').update(app).digest('hex');
assert.equal(appSha256, '52aeb5f0d21cbee8003aa0a583f7318b7609cff2f66001d881bcfa5e867d16b9');
const source = app.match(/<script id="pitch-engine">([\s\S]*?)<\/script>/)[1];
const engine = Function(source + '\nreturn { createPitchAnalyzer, createTracker, windowSize };')();
const rates = [22050, 32000, 44100, 48000, 96000, 192000];
const frequencies = [55, 82.41, 110, 128.52, 220, 240.21, 440, 880, 1490];
const durations = [55, 85, 115, 180];
const seed = 125052;
const hopMs = 50;

function noiseGenerator(state) {
  return () => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return 2 * (state >>> 0) / 2 ** 32 - 1;
  };
}

function makeScene() {
  const segments = [];
  let timeMs = 0;
  function add(kind, durationMs, hz = null, harmonic = null, event = null) {
    segments.push({kind, startMs: timeMs, endMs: timeMs + durationMs, hz, harmonic, event});
    timeMs += durationMs;
  }
  add('silence', 700);
  for (const hz of frequencies) add('steady', 900, hz);
  add('silence', 600);
  add('whiteNoise', 900);
  add('silence', 600);
  for (const harmonic of [2, 3, 5]) {
    for (const hz of [82.41, 110, 128.52, 220, 240.21, 440]) add('harmonic', 650, hz, harmonic);
  }
  add('silence', 600);
  add('transitionLead', 700, 220);
  add('transition', 700, 330);
  add('transition', 700, 196);
  add('silence', 600);
  for (const durationMs of durations) {
    for (const offset of [0, 12, 24, 36]) {
      add('pulseLead', 450 + offset, 220);
      add('short', durationMs, 392, null, 'isolated');
      add('pulseLead', 450, 220);
      add('ornament', durationMs, 330, null, 'return');
      add('pulseLead', 450, 220);
    }
  }
  add('silence', 700);
  return segments;
}

function synthesize(sr, segments) {
  const pcm = new Float32Array(Math.round(segments.at(-1).endMs * sr / 1000));
  const random = noiseGenerator(seed);
  for (const [index, segment] of segments.entries()) {
    const {kind, startMs, endMs, hz, harmonic} = segment;
    const start = Math.round(startMs * sr / 1000);
    const finish = Math.round(endMs * sr / 1000);
    const rampSamples = Math.round(sr * .004);
    const phase = (index % 7) * .79;
    for (let sample = start; sample < finish; sample++) {
      const envelope = Math.min(1, (sample - start) / rampSamples, (finish - sample - 1) / rampSamples);
      if (kind === 'whiteNoise') {
        pcm[sample] = .055 * random() * envelope;
      } else if (hz !== null) {
        const angle = 2 * Math.PI * hz * (sample - start) / sr;
        pcm[sample] = envelope * (harmonic
          ? .055 * Math.sin(angle + phase) + .28 * Math.sin(harmonic * angle - phase)
          : .26 * Math.sin(angle + phase));
      }
    }
  }
  return pcm;
}

function measure(sr, scene) {
  const pcm = synthesize(sr, scene);
  const windowSamples = engine.windowSize(sr);
  const windowMs = 1000 * windowSamples / sr;
  const track = engine.createTracker(hopMs);
  const analyze = engine.createPitchAnalyzer();
  const decision = {};
  const frames = [];
  const costs = [];
  for (let endMs = hopMs; endMs * sr / 1000 < pcm.length; endMs += hopMs) {
    const end = Math.round(endMs * sr / 1000);
    if (end < windowSamples) continue;
    const centerMs = endMs - windowMs / 2;
    const start = performance.now();
    const raw = analyze(pcm.subarray(end - windowSamples, end), sr, decision);
    const display = track.push(raw, true, centerMs, decision.tailRejected).display;
    costs.push(performance.now() - start);
    frames.push({centerMs, endMs, raw: raw?.f ?? null, quality: raw?.quality ?? null,
      shortWindow: raw?.shortWindow ?? false, tailRejected: decision.tailRejected, display: display?.f ?? null});
  }
  const digits = (f, hz) => 1200 * Math.log2(f / hz);
  const matches = (f, hz, tolerance) => f !== null && Math.abs(digits(f, hz)) <= tolerance;
  const totals = () => ({checked: 0, correct: 0, missing: 0, octave: 0, otherHarmonicRatio: 0, other: 0});
  function outcomes(values, expected) {
    const result = totals();
    for (const f of values) {
      result.checked++;
      if (f === null) result.missing++;
      else if (matches(f, expected, 15)) result.correct++;
      else if ([expected / 2, expected * 2].some(candidate => matches(f, candidate, 35))) result.octave++;
      else if ([3, 4, 5].some(h => matches(f, expected * h, 35) || matches(f, expected / h, 35))) {
        result.otherHarmonicRatio++;
      } else result.other++;
    }
    return result;
  }
  const result = {
    sampleRate: sr, windowSamples, windowMs, hopMs, frames: frames.length,
    steady: {raw: totals(), display: totals()}, harmonic: {raw: totals(), display: totals()},
    unvoiced: {}, transitions: [], short: {}, ornaments: {}, nonmatchingSegments: [], missedLongShortNotes: [],
  };
  const merge = (target, row) => {
    for (const key of Object.keys(row)) target[key] += row[key];
  };
  for (const segment of scene) {
    const {kind, hz, harmonic, startMs, endMs} = segment;
    const interior = frames.filter(f => f.centerMs >= startMs + Math.max(175, windowMs / 2)
      && f.centerMs <= endMs - windowMs / 2 - 5);
    if (kind === 'steady' || kind === 'harmonic') {
      for (const lane of ['raw', 'display']) {
        const row = outcomes(interior.map(f => f[lane]), hz);
        assert.ok(row.checked > 0);
        merge(result[kind][lane], row);
        if (row.correct < row.checked) {
          result.nonmatchingSegments.push({kind, hz, harmonic, lane, ...row});
        }
      }
    } else if (kind === 'silence' || kind === 'whiteNoise') {
      const totals = result.unvoiced[kind] ??= {checked: 0, rawFlagged: 0, displayed: 0};
      totals.checked += interior.length;
      totals.rawFlagged += interior.filter(frame => frame.raw !== null).length;
      totals.displayed += interior.filter(frame => frame.display !== null).length;
    } else if (kind === 'transition') {
      const first = frames.find(f => f.centerMs >= startMs && f.endMs < endMs && matches(f.display, hz, 20));
      result.transitions.push({toHz: hz, analysisArrivalMs: first ? first.endMs - startMs : null});
    } else if (kind === 'short' || kind === 'ornament') {
      const target = kind === 'short' ? result.short : result.ornaments;
      const row = target[endMs - startMs] ??= {events: 0, eligible: 0, raw: 0, displayed: 0};
      const notes = frames.filter(f => f.centerMs >= startMs && f.centerMs < endMs);
      row.events++;
      if (notes.length) {
        row.eligible++;
        row.raw += Number(notes.some(f => matches(f.raw, hz, 20)));
        const shown = notes.some(f => matches(f.display, hz, 20));
        row.displayed += Number(shown);
        if (!shown && kind === 'short' && endMs - startMs >= 115) {
          const context = frames.filter(f => f.centerMs >= startMs - hopMs && f.centerMs < endMs + hopMs);
          result.missedLongShortNotes.push({startMs, endMs, hz, context});
        }
      }
    }
  }
  costs.sort((a, b) => a - b);
  result.localAnalysisAndTrackerP95Ms = costs[Math.ceil(costs.length * .95) - 1];
  result.gates = {
    steady: Object.values(result.steady).every(s => s.correct / s.checked >= .95 && !s.octave && !s.otherHarmonicRatio),
    harmonic: Object.values(result.harmonic).every(s => s.correct / s.checked >= .9),
    unvoiced: Object.values(result.unvoiced).every(s => !s.rawFlagged && !s.displayed),
    transitions: result.transitions.every(r => r.analysisArrivalMs !== null && r.analysisArrivalMs <= 150),
    short115And180: [115, 180].every(ms => result.short[ms].displayed / result.short[ms].eligible >= .9),
  };
  return result;
}

function writeFixture(directory, scene) {
  fs.mkdirSync(directory, {recursive: true});
  const sr = 48000, pcm = synthesize(sr, scene), file = Buffer.alloc(44 + 2 * pcm.length);
  file.write('RIFF', 0); file.writeUInt32LE(file.length - 8, 4); file.write('WAVEfmt ', 8);
  file.writeUInt32LE(16, 16); file.writeUInt16LE(1, 20); file.writeUInt16LE(1, 22);
  file.writeUInt32LE(sr, 24); file.writeUInt32LE(sr * 2, 28);
  file.writeUInt16LE(2, 32); file.writeUInt16LE(16, 34); file.write('data', 36);
  file.writeUInt32LE(pcm.length * 2, 40);
  for (let i = 0; i < pcm.length; i++) file.writeInt16LE(Math.round(pcm[i] * 32767), 44 + 2 * i);
  const wavName = 'audio-lab-v6-reference.wav';
  const manifest = {wavName, encoding: 'mono PCM 16-bit', sampleRateHz: sr,
    sha256: createHash('sha256').update(file).digest('hex'), timeline: scene};
  fs.writeFileSync(path.join(directory, wavName), file);
  fs.writeFileSync(path.join(directory, 'audio-lab-v6-reference-cues.json'), JSON.stringify(manifest, null, 2) + '\n');
  return {wavName, sampleRateHz: sr, sha256: manifest.sha256, durationMs: scene.at(-1).endMs};
}

const {values: options} = parseArgs({options: {'fixture-dir': {type: 'string'}, rate: {type: 'string'}}});
const selected = options.rate === undefined ? rates : [Number(options.rate)];
assert.ok(selected.every(rate => rates.includes(rate)), 'Choose a sample rate from the reference matrix.');
const scene = makeScene();
const matrix = selected.map(sr => measure(sr, scene));
const acousticFixture = options['fixture-dir'] ? writeFixture(options['fixture-dir'], scene) : null;
console.log(JSON.stringify({revision, appSha256, seed, runtime: process.version, acousticFixture,
  scope: 'Direct sampled signal into frozen production pitch analyzer and stable tracker; no hardware or browser timing.',
  matrix}, null, 2));
