// AUDIO_LAB_BASELINE=3bf171c node tests/maqam-beta-v5.cjs CAIRO_DIR RECITATION_CONTOURS_DIR
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const {old, next} = require('./final-v5.cjs');
const {score, trackRows, binaryTrack, summarize} = require('./maqam-cairo-v5.cjs');
const [cairo, recitations] = process.argv.slice(2);
const midi = hz => 69 + 12 * Math.log2(hz / 440);
const pitchClass = hz => ((Math.round(midi(hz) * 2) % 24) + 24) % 24;

// Experimental inference from repeated stable arrivals before pauses, without using maqam labels.
function suggestTonic(contour, periodMs) {
  const pause = Math.ceil(280 / periodMs), stable = Math.ceil(125 / periodMs);
  const votes = new Array(24).fill(0);
  for (let i = stable; i + pause <= contour.length; i++) {
    if (contour[i] || !contour[i - 1]) continue;
    let j = i;
    while (j < contour.length && !contour[j]) j++;
    if (j - i < pause) continue;
    const candidates = Array.from(contour.subarray(i - stable, i), hz => hz > 0 ? pitchClass(hz) : null);
    if (candidates[0] !== null && candidates.every(id => id === candidates[0])) votes[candidates[0]]++;
    i = j;
  }
  const top = Math.max(...votes), sorted = [...votes].sort((a, b) => b - a);
  if (top < 3 || top - sorted[1] < 2 || top < .6 * votes.reduce((a, b) => a + b, 0)) return null;
  return votes.indexOf(top);
}
const manifest = JSON.parse(fs.readFileSync(path.join(cairo, 'manifest.json'), 'utf8'));
const tonics = manifest.tracks.map(track => {
  const candidate = suggestTonic(binaryTrack(cairo, track), manifest.periodMs);
  const reference = pitchClass(track.tonicHz);
  return {id: track.id, candidate, reference, match: candidate !== null && candidate === reference};
});
const sets = {Bayat: 'bayati', Hijaz: 'hijaz', Nahawand: 'nahawand', Rast: 'rast'};
const periodMs = 1000 * 256 / 22050;
const clips = [];
for (const [name, mode] of Object.entries(sets)) {
  for (const number of [10, 17, 25, 30, 38]) {
    const id = name + '_' + number;
    const bytes = fs.readFileSync(path.join(recitations, id + '.f32le'));
    const contour = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
    const candidate = suggestTonic(contour, periodMs);
    const predictions = {};
    if (candidate !== null) {
      const tonicHz = 440 * 2 ** ((60 + candidate / 2 - 69) / 12);
      for (const [key, engine] of Object.entries({old, next})) {
        predictions[key] = score(engine, {id, mode, tonicHz}, trackRows(engine, contour, periodMs));
      }
    }
    clips.push({id, mode, candidate, predictions, sha256: createHash('sha256').update(bytes).digest('hex')});
  }
}
console.log(JSON.stringify({cairoTonicStudy: {tracks: tonics.length, proposed: tonics.filter(t => t.candidate !== null).length,
  exactQuarterToneClass: tonics.filter(t => t.match).length, tones: tonics},
  recitations: {tracks: clips.length, unannotatedTonic: true, proposedTonic: clips.filter(c => c.candidate !== null).length,
    old: summarize(clips.flatMap(c => c.predictions.old ?? [])), next: summarize(clips.flatMap(c => c.predictions.next ?? [])), clips}}, null, 2));
