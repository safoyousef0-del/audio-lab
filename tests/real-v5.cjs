// Optional real-recording check. Fetch only with an explicit directory argument.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFileSync } = require('node:child_process');
const pianoRoot = 'https://raw.githubusercontent.com/Tonejs/audio/efd8296360f9526e379bfbe5c1698ff54d6a1d34/salamander/';
const voiceRoot = 'https://raw.githubusercontent.com/mir-dataset-loaders/mirdata/96d298b5ec4b7c5dadcd498a3b50a0204b8c3a85/tests/resources/mir_datasets/vocadito/';
const notes = {A2: 45, C3: 48, A3: 57, C4: 60, A4: 69, C5: 72, A5: 81};
function fetchFixtures(directory) {
  fs.mkdirSync(directory, {recursive: true});
  const files = [...Object.keys(notes).map(note => pianoRoot + note + '.mp3'),
    voiceRoot + 'Audio/vocadito_1.wav', voiceRoot + 'Annotations/F0/vocadito_1_f0.csv'];
  for (const url of files) {
    const target = path.join(directory, path.basename(url));
    execFileSync('curl', ['--fail', '--silent', '--show-error', '--location', '--max-time', '45', '--output', target, url]);
  }
  for (const [file, expected] of [['vocadito_1.wav', '4df70945fd1765eae8c70d252f06c13a'], ['vocadito_1_f0.csv', 'cfd6617c82cc2fc8911cdac767b8d046']]) {
    if (crypto.createHash('md5').update(fs.readFileSync(path.join(directory, file))).digest('hex') !== expected) throw Error('Dataset checksum mismatch: ' + file);
  }
}
const sr = 44100;
function decode(file) {
  const pcm = execFileSync('ffmpeg', ['-v', 'error', '-i', file, '-ac', '1', '-ar', String(sr), '-f', 'f32le', 'pipe:1'], {maxBuffer: 32 * 1024 * 1024});
  return new Float32Array(pcm.buffer, pcm.byteOffset, pcm.byteLength / 4);
}
function frames(engine, pcm, visit) {
  const size = engine.windowSize(sr), hop = Math.round(.085 * sr);
  const tracker = engine.createTracker();
  for (let i = 0; i + size <= pcm.length; i += hop) {
    const raw = engine.livePitch(pcm.subarray(i, i + size), sr, engine.yin);
    const time = (i + size / 2) / sr;
    const displayed = tracker.push(raw, true, time * 1000).display;
    visit(time, raw, displayed);
  }
}
function piano(engine, dir) {
  const result = {keys: Object.keys(notes), windows: 0, detected: 0, within50OfNominal: 0};
  for (const [note, midi] of Object.entries(notes)) {
    const pcm = decode(path.join(dir, note + '.mp3'));
    const nominal = 440 * 2 ** ((midi - 69) / 12);
    frames(engine, pcm.subarray(0, sr * 2), (t, p) => {
      if (t < .15 || t > 1.85) return;
      result.windows++;
      if (p) {
        result.detected++;
        if (Math.abs(1200 * Math.log2(p.f / nominal)) <= 50) result.within50OfNominal++;
      }
    });
  }
  return result;
}
function vocals(engine, dir) {
  const pcm = decode(path.join(dir, 'vocadito_1.wav'));
  const ref = fs.readFileSync(path.join(dir, 'vocadito_1_f0.csv'), 'utf8').trim().split(/\r?\n/).map(row => row.split(',').map(Number));
  const make = () => ({voiced: 0, unvoiced: 0, falseVoiced: 0, detectedVoiced: 0, within15: 0, within50: 0, errors: []});
  const results = {raw: make(), displayed: make()};
  let index = 0;
  frames(engine, pcm, (t, raw, display) => {
    while (index + 1 < ref.length && Math.abs(ref[index + 1][0] - t) <= Math.abs(ref[index][0] - t)) index++;
    if (Math.abs(ref[index][0] - t) > .004) return;
    const hz = ref[index][1];
    for (const [key, p] of [['raw', raw], ['displayed', display]]) {
      const counts = results[key];
      if (hz <= 0) { counts.unvoiced++; if (p) counts.falseVoiced++; continue; }
      counts.voiced++;
      if (!p) continue;
      counts.detectedVoiced++;
      const error = Math.abs(1200 * Math.log2(p.f / hz));
      if (error <= 15) counts.within15++;
      if (error <= 50) counts.within50++;
      counts.errors.push(error);
    }
  });
  for (const counts of Object.values(results)) {
    const sorted = counts.errors.sort((a, b) => a - b);
    counts.medianAbsCents = sorted[Math.ceil(.5 * sorted.length) - 1] ?? null;
    counts.p95AbsCents = sorted[Math.ceil(.95 * sorted.length) - 1] ?? null;
    delete counts.errors;
  }
  return results;
}
module.exports = {piano, vocals};
if (require.main === module) {
  if (process.argv[2] !== '--fetch' || !process.argv[3]) throw Error('Use node tests/real-v5.cjs --fetch DIRECTORY');
  fetchFixtures(process.argv[3]);
}
