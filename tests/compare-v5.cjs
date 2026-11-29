// node tests/compare-v5.cjs [--baseline-only] [--real DIRECTORY]
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { performance } = require('node:perf_hooks');
const root = path.resolve(__dirname, '..');
const baseline = '1d7a34f1bdcc8d112d049e0b28a8867afdc6b212';

function loadEngine(html) {
  const start = html.indexOf('function yin(');
  const end = html.indexOf('const tracker=createTracker()', start);
  if (start < 0 || end < 0) throw Error('Pitch engine boundary missing');
  return Function(html.slice(start, end) + '\nreturn {yin, livePitch, createTracker, windowSize};')();
}
const before = loadEngine(execFileSync('git', ['show', baseline + ':audio_lab.html'], {cwd: root, encoding: 'utf8'}));
const engines = {v41: before};
if (!process.argv.includes('--baseline-only')) engines.v5 = loadEngine(fs.readFileSync(path.join(root, 'audio_lab.html'), 'utf8'));

const cents = (f, target) => 1200 * Math.log2(f / target);
function quantile(data, p) {
  const sorted = data.slice().sort((a, b) => a - b);
  return sorted.length ? sorted[Math.ceil(sorted.length * p) - 1] : null;
}
let seed = 0x51da6e3;
function noise() {
  seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
  return seed / 2 ** 31 - 1;
}
const fixtures = [];
for (const sr of [32000, 44100, 48000, 96000]) {
  const size = before.windowSize(sr);
  for (const midi of [33, 38.5, 45, 50.5, 57, 63.5, 69, 76.5, 83, 88.5]) {
    const f = 440 * 2 ** ((midi - 69) / 12);
    for (const kind of ['steady', 'second', 'third', 'breathy', 'vibrato', 'slide']) {
      let phase = noise() * Math.PI;
      const buf = Float32Array.from({length: size}, (_, i) => {
        const t = (i - (size - 1) / 2) / sr;
        const offset = kind === 'vibrato' ? 26 * Math.sin(2 * Math.PI * 5 * t) : kind === 'slide' ? 360 * t : 0;
        phase += 2 * Math.PI * f * 2 ** (offset / 1200) / sr;
        if (kind === 'third') return .056 * Math.sin(phase) + .025 * Math.sin(2 * phase) + .26 * Math.sin(3 * phase + .2) + .01 * noise();
        if (kind === 'second') return .045 * Math.sin(phase) + .26 * Math.sin(2 * phase) + .02 * noise();
        if (kind === 'breathy') return .18 * Math.sin(phase) + .095 * noise();
        return .2 * Math.sin(phase);
      });
      fixtures.push({kind, sr, f, buf});
    }
  }
  for (const kind of ['silence', 'dc', 'noise', '40Hz', '1800Hz', '5000Hz', 'ultrasonic']) {
    const f = { '40Hz': 40, '1800Hz': 1800, '5000Hz': 5000, ultrasonic: sr / 2 - 440 }[kind];
    const buf = Float32Array.from({length: size}, (_, i) => f ? .25 * Math.sin(2 * Math.PI * f * i / sr) : kind === 'noise' ? .18 * noise() : kind === 'dc' ? .15 : 0);
    fixtures.push({kind, sr, f: null, buf});
  }
}

function estimate(engine, c) { return engine.livePitch(c.buf, c.sr, engine.yin); }
function score(engine, cases) {
  const errors = [];
  let voiced = 0, falseVoiced = 0;
  for (const c of cases) {
    const p = estimate(engine, c);
    if (c.f === null) { if (p) falseVoiced++; continue; }
    voiced++;
    if (p) errors.push(Math.abs(cents(p.f, c.f)));
  }
  return {voiced, detected: errors.length, within15: errors.filter(e => e <= 15).length,
    over100: errors.filter(e => e > 100).length, medianAbsCents: quantile(errors, .5),
    p95AbsCents: quantile(errors, .95), unvoiced: cases.length - voiced, falseVoiced};
}
function stepResponse(engine) {
  const sr = 48000, hop = Math.round(.085 * sr), size = engine.windowSize(sr);
  const change = 6 * hop;
  const buffer = Float32Array.from({length: 12 * hop}, (_, i) =>
    .2 * Math.sin(2 * Math.PI * (i < change ? 220 * i : 220 * change + 330 * (i - change)) / sr));
  const tracker = engine.createTracker();
  let first220 = null, first330 = null;
  for (let end = hop; end <= buffer.length; end += hop) {
    const frame = new Float32Array(size);
    const slice = buffer.subarray(Math.max(0, end - size), end);
    frame.set(slice, size - slice.length);
    const p = tracker.push(estimate(engine, {sr, buf: frame}), true, end * 1000 / sr).display;
    if (!p) continue;
    if (first220 === null && end <= change && Math.abs(cents(p.f, 220)) < 15) first220 = end * 1000 / sr;
    if (first330 === null && end > change && Math.abs(cents(p.f, 330)) < 15) first330 = (end - change) * 1000 / sr;
  }
  return {initialDisplayMs: first220, changedDisplayMs: first330};
}
function timing() {
  const samples = Object.fromEntries(Object.keys(engines).map(key => [key, []]));
  for (const engine of Object.values(engines)) for (const c of fixtures) estimate(engine, c);
  for (let pass = 0; pass < 5; pass++) {
    const pairs = Object.entries(engines);
    if (pass % 2) pairs.reverse();
    for (const [key, engine] of pairs) {
      for (const c of fixtures) {
        const t = performance.now();
        estimate(engine, c);
        samples[key].push(performance.now() - t);
      }
    }
  }
  return Object.fromEntries(Object.entries(samples).map(([k, v]) =>
    [k, {calls: v.length, medianMs: quantile(v, .5), p95Ms: quantile(v, .95), over85ms: v.filter(t => t > 85).length}]));
}
const result = {baseline, node: process.version, cpu: os.cpus()[0].model, platform: process.platform, seed: '0x51da6e3', intervalMs: 85, synthetic: {}};
for (const [key, engine] of Object.entries(engines)) {
  const byKind = {};
  for (const kind of new Set(fixtures.filter(c => c.f !== null).map(c => c.kind))) byKind[kind] = score(engine, fixtures.filter(c => c.kind === kind));
  result.synthetic[key] = {total: score(engine, fixtures), byKind, response: stepResponse(engine)};
}
result.timing = timing();
const realDir = process.argv.indexOf('--real');
if (realDir >= 0) {
  const directory = process.argv[realDir + 1];
  const {piano, vocals} = require('./real-v5.cjs');
  result.real = {};
  for (const [key, engine] of Object.entries(engines)) result.real[key] = {piano: piano(engine, directory), vocals: vocals(engine, directory)};
}
console.log(JSON.stringify(result, null, 2));
