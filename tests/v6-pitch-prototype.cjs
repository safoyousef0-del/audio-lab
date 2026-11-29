// Small NSDF benchmark, for architecture diagnosis only.
const { performance } = require('node:perf_hooks');
const { old } = require('./final-v5.cjs');

function nsdfPitch(frame, sr) {
  const mean = frame.reduce((sum, x) => sum + x, 0) / frame.length;
  const centered = Float64Array.from(frame, x => x - mean);
  const hi = Math.ceil(sr / 54.5), lo = Math.floor(sr / 1507.5);
  const nsdf = new Float64Array(hi + 2);
  for (let lag = lo - 1; lag < nsdf.length; lag++) {
    let xy = 0, energy = 0;
    for (let i = 0; i + lag < centered.length; i++) {
      const a = centered[i], b = centered[i + lag];
      xy += a * b;
      energy += a * a + b * b;
    }
    nsdf[lag] = energy ? 2 * xy / energy : 0;
  }
  const peaks = [];
  for (let i = lo; i <= hi; i++) {
    if (nsdf[i] >= .85 && nsdf[i] >= nsdf[i - 1] && nsdf[i] > nsdf[i + 1]) peaks.push(i);
  }
  const best = Math.max(0, ...peaks.map(i => nsdf[i]));
  const lag = peaks.find(i => nsdf[i] >= .93 * best);
  if (!lag) return null;
  const den = nsdf[lag - 1] - 2 * nsdf[lag] + nsdf[lag + 1];
  return sr / (lag + (den ? .5 * (nsdf[lag - 1] - nsdf[lag + 1]) / den : 0));
}
const sr = 48000, frames = [];
let seed = 434763;
const random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32) * 2 - 1;
for (const kind of ['tone', 'noisy', 'second', 'fifth', 'unvoiced']) {
  for (let j = 0; j < 18; j++) {
    const hz = 62 * 15 ** (j / 17), phase = random() * Math.PI;
    const frame = Float32Array.from({length: old.windowSize(sr)}, (_, i) => {
      const x = (i / sr) * hz * 2 * Math.PI + phase;
      if (kind === 'unvoiced') return .1 * random();
      if (kind === 'second') return .047 * Math.sin(x) + .23 * Math.sin(2 * x + .1);
      if (kind === 'fifth') return .046 * Math.sin(x) + .22 * Math.sin(5 * x + .1);
      return .18 * Math.sin(x) + (kind === 'noisy' ? .08 * random() : 0);
    });
    frames.push({kind, hz, frame});
  }
}
const methods = {v5: frame => old.livePitch(frame, sr, old.yin)?.f ?? null, nsdf: frame => nsdfPitch(frame, sr)};
const results = {};
for (const [name, track] of Object.entries(methods)) {
  const byKind = {}, durations = [];
  for (let run = 0; run <= 5; run++) {
    for (const {kind, hz, frame} of frames) {
      const t = performance.now();
      const f = track(frame);
      if (run) durations.push(performance.now() - t);
      else {
        const row = byKind[kind] ??= {total: 0, pass: 0};
        row.total++;
        if (kind === 'unvoiced' ? f === null : f && Math.abs(1200 * Math.log2(f / hz)) <= 15) row.pass++;
      }
    }
  }
  durations.sort((a, b) => a - b);
  results[name] = {byKind, warmCalls: durations.length, p95Ms: durations[Math.ceil(.95 * durations.length) - 1]};
}
console.log(JSON.stringify({node: process.version, sr, results}, null, 2));
