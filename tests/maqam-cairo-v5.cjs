// node tests/maqam-cairo-v5.cjs CAIRO_DIRECTORY [AUDIO_DIRECTORY]
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {old, next, observations} = require('./final-v5.cjs');

const supported = new Set(['rast', 'bayati', 'hijaz', 'nahawand']);
const midi = hz => 69 + 12 * Math.log2(hz / 440);
function binaryTrack(directory, track) {
  const bytes = fs.readFileSync(path.join(directory, track.id + '.f32le'));
  assert.equal(createHash('sha256').update(bytes).digest('hex'), track.contourSha256);
  assert.equal(bytes.byteLength, track.frames * 4);
  return new Float32Array(bytes.buffer, bytes.byteOffset, track.frames);
}
function trackRows(engine, contour, periodMs) {
  const tracker = engine.createTracker(engine.hop);
  const rows = [];
  for (let t = 0; t < contour.length * periodMs - periodMs / 2; t += engine.hop) {
    const f = contour[Math.round(t / periodMs)];
    const p = f >= 54.5 && f <= 1507.5 ? {f, quality: 1} : null;
    rows.push({t: t / 1000, display: tracker.push(p, true, t).display});
  }
  return rows;
}
function audioRows(engine, file) {
  const sr = 44100;
  const bytes = execFileSync('ffmpeg', ['-v', 'error', '-i', file, '-ac', '1', '-ar', String(sr),
    '-f', 'f32le', 'pipe:1'], {maxBuffer: 160 * 1024 * 1024});
  return observations(engine, new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4), sr);
}
function score(engine, track, rows) {
  const phrase = engine.createPhrase();
  const tonic = ((Math.round(midi(track.tonicHz) * 2) / 2) % 12 + 12) % 12;
  const durations = {}, reasons = {};
  let changes = 0;
  for (const {t, display} of rows) {
    if (!Number.isFinite(t)) continue;
    const out = phrase.push(display ? {midi: midi(display.f), quality: display.quality, shortWindow: display.shortWindow} : null, t * 1000, tonic);
    if (out.maqamChange) changes++;
    const {id, reason} = phrase.assessment;
    const counts = id ? durations : reasons;
    const key = id || reason;
    counts[key] = (counts[key] || 0) + engine.hop;
  }
  const sorted = Object.keys(durations).sort((a, b) => durations[b] - durations[a]);
  const top = sorted[0] && durations[sorted[0]] > (durations[sorted[1]] ?? 0) ? sorted[0] : null;
  return {id: track.id, mode: track.mode, region: track.region, tonicHz: track.tonicHz, tonicClass: tonic,
    top, durationsMs: durations, unknownReasonsMs: reasons, changes};
}
function summarize(tracks) {
  const modes = {};
  for (const t of tracks) {
    const bucket = modes[t.mode] ??= {tracks: 0, topMatches: 0, topDisagrees: 0, noUniqueTop: 0, withProposal: 0,
      matchingTimeMs: 0, allProposedTimeMs: 0, assessedTimeMs: 0};
    bucket.tracks++;
    if (Object.keys(t.durationsMs).length) bucket.withProposal++;
    if (t.top === null) bucket.noUniqueTop++;
    else if (t.top === t.mode) bucket.topMatches++;
    else bucket.topDisagrees++;
    const sum = values => Object.values(values).reduce((a, b) => a + b, 0);
    bucket.allProposedTimeMs += sum(t.durationsMs);
    bucket.matchingTimeMs += t.durationsMs[t.mode] ?? 0;
    bucket.assessedTimeMs += sum(t.durationsMs) + sum(t.unknownReasonsMs);
  }
  return modes;
}
function main() {
  const directory = process.argv[2];
  assert.ok(directory, 'Supply the directory created by fetch-v5-audit.py cairo.');
  const audioDir = process.argv[3];
  const manifest = JSON.parse(fs.readFileSync(path.join(directory, 'manifest.json'), 'utf8'));
  const result = {audioAvailable: 0, included: manifest.tracks.length, supportedLabels: [...supported],
    periodMs: manifest.periodMs, source: manifest.source, metadataSha256: manifest.metadataSha256, versions: {}};
  for (const [key, engine] of Object.entries({old, next})) {
    const derived = [], audio = [];
    for (const track of manifest.tracks) {
      derived.push(score(engine, track, trackRows(engine, binaryTrack(directory, track), manifest.periodMs)));
      const file = audioDir && path.join(audioDir, track.id + '.wav');
      if (file && fs.existsSync(file)) audio.push(score(engine, track, audioRows(engine, file)));
    }
    result.audioAvailable = audio.length;
    result.versions[key] = {derived: {modes: summarize(derived), tracks: derived},
      audio: {modes: summarize(audio), tracks: audio}};
  }
  console.log(JSON.stringify(result, null, 2));
}

module.exports = {audioRows, binaryTrack, score, trackRows, summarize};
if (require.main === module) main();
