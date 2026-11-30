// Offline research adapter: float32 LE mono PCM on stdin, framed pitch in JSON on stdout.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const sr = Number(process.argv[2]), periodMs = Number(process.argv[3]);
assert.ok([22050, 32000, 44100, 48000, 96000, 192000].includes(sr));
assert.ok([10, 50].includes(periodMs));
const revision = 'b732a75a0e8a0427f6913deee0f112f5b81ad114';
const html = execFileSync('git', ['show', revision + ':audio_lab.html'], {cwd: path.resolve(__dirname, '..'), encoding: 'utf8'});
assert.equal(createHash('sha256').update(html).digest('hex'), '52aeb5f0d21cbee8003aa0a583f7318b7609cff2f66001d881bcfa5e867d16b9');
const code = html.match(/<script id="pitch-engine">([\s\S]*?)<\/script>/)[1];
const {createPitchAnalyzer, windowSize} = Function(code + '\nreturn {createPitchAnalyzer, windowSize};')();
const bytes = fs.readFileSync(0);
assert.equal(bytes.length % 4, 0);
const source = new Float32Array(bytes.length / 4);
for (let i = 0; i < source.length; i++) source[i] = bytes.readFloatLE(i * 4);
const size = windowSize(sr), half = size / 2, padding = new Float32Array(size);
const analyze = createPitchAnalyzer(), values = [];
for (let ms = 0; ms < source.length * 1000 / sr; ms += periodMs) {
  const start = Math.round(ms * sr / 1000) - half;
  let frame = source.subarray(Math.max(0, start), Math.min(source.length, start + size));
  if (frame.length !== size) {
    padding.fill(0);
    padding.set(frame, Math.max(0, -start));
    frame = padding;
  }
  values.push(analyze(frame, sr)?.f ?? null);
}
console.log(JSON.stringify({revision, sampleRate: sr, periodMs, values}));
