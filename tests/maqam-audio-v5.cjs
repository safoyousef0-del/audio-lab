// Exploratory waveform replay for three Maqam-478 Nahawand clips with an inferred tonic.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {old, next} = require('./final-v5.cjs');
const {audioRows, score} = require('./maqam-cairo-v5.cjs');
const directory = process.argv[2];
assert.ok(directory, 'Supply a directory populated by fetch-v5-audit.py nahawand.');
const period = 256 / 22050;

function within50(rows, contour) {
  let compared = 0, matched = 0;
  for (const row of rows) {
    const ref = contour[Math.round(row.t / period)];
    if (!row.raw || !ref) continue;
    compared++;
    if (Math.abs(1200 * Math.log2(row.raw.f / ref)) <= 50) matched++;
  }
  return {compared, matched, fraction: matched / Math.max(1, compared)};
}
function inferTonic(contour) {
  const count = Math.round(.5 / period);
  const voiced = [...contour].filter(f => f > 0);
  if (voiced.length < count * 2) return null;
  const recent = voiced.slice(-count * 2);
  function majority(slice) {
    const histogram = new Array(24).fill(0);
    for (const f of slice) {
      const index = Math.round(2 * (69 + 12 * Math.log2(f / 440)));
      histogram[((index % 24) + 24) % 24]++;
    }
    const max = Math.max(...histogram);
    return max >= .55 * count ? histogram.indexOf(max) : null;
  }
  const first = majority(recent.slice(0, count)), second = majority(recent.slice(count));
  if (first === null || first !== second) return null;
  return 440 * 2 ** ((60 + first / 2 - 69) / 12);
}
const clips = [51, 54, 55].map(id => {
  const prefix = path.join(directory, 'Nahawand_' + id);
  const audio = prefix + '.wav', pitch = fs.readFileSync(prefix + '.f32le');
  return {id, audio, contour: new Float32Array(pitch.buffer, pitch.byteOffset, pitch.byteLength / 4),
    audioSha256: createHash('sha256').update(fs.readFileSync(audio)).digest('hex'),
    contourSha256: createHash('sha256').update(pitch).digest('hex')};
});
const details = [];
for (const track of clips) {
  const initial = audioRows(old, track.audio);
  const contour = track.contour, identity = within50(initial, contour);
  const cross = clips.filter(c => c.id !== track.id).map(c => within50(initial, c.contour).fraction);
  const strongestOther = Math.max(...cross);
  const lastTime = initial.at(-1)?.t ?? 0;
  const identitySupported = Math.abs(lastTime - contour.length * period) < .2 &&
    identity.compared >= 100 && identity.fraction >= .80 && identity.fraction - strongestOther >= .25;
  const tonicHz = identitySupported ? inferTonic(contour) : null;
  const key = {id: track.id, mode: 'nahawand', region: null, tonicHz};
  const previous = tonicHz === null ? null : score(old, key, initial);
  const current = tonicHz === null ? null : score(next, key, audioRows(next, track.audio));
  details.push({id: track.id, ...identity, strongestOther, identitySupported, tonicHz,
    audioSha256: track.audioSha256, contourSha256: track.contourSha256, previous, current});
}
console.log(JSON.stringify({tonicManuallyAnnotated: false, details}, null, 2));
