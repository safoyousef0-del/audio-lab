// Offline test of a dwell + cadence rule on the ORD-CC32 published contour and tonic.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {binaryTrack} = require('./maqam-cairo-v5.cjs');
const directory = process.argv[2];
assert.ok(directory, 'Supply the directory created by fetch-v5-audit.py cairo.');
const manifest = JSON.parse(fs.readFileSync(path.join(directory, 'manifest.json'), 'utf8'));
const pc = f => ((Math.round(2 * (69 + 12 * Math.log2(f / 440))) % 24) + 24) % 24;
function estimateTonic(contour, periodMs) {
  const dwell = new Array(24).fill(0), endings = new Array(24).fill(0);
  const zones = Array.from({length: 24}, () => new Set());
  const stand = Math.ceil(180 / periodMs), rest = Math.ceil(250 / periodMs);
  let start = 0, previous = null;
  for (let i = 0; i <= contour.length; i++) {
    const current = contour[i] > 0 ? pc(contour[i]) : null;
    if (current === previous) continue;
    if (previous !== null && i - start >= stand) {
      dwell[previous] += Math.min(i - start, Math.ceil(800 / periodMs));
      if (current === null && i + rest <= contour.length && contour.subarray(i, i + rest).every(hz => !hz)) {
        endings[previous]++;
        zones[previous].add(Math.floor(3 * i / contour.length));
      }
    }
    start = i;
    previous = current;
  }
  const dwellMax = Math.max(...dwell), ranked = [...endings.keys()].sort((a, b) => endings[b] - endings[a]);
  const [winner, runner] = ranked;
  return endings[winner] >= 3 && endings[winner] - endings[runner] >= 2
    && dwell[winner] >= .75 * dwellMax && zones[winner].size >= 2 ? winner : null;
}
const tracks = manifest.tracks.map(track => {
  const candidate = estimateTonic(binaryTrack(directory, track), manifest.periodMs);
  const reference = pc(track.tonicHz);
  const difference = candidate === null ? null : Math.abs(candidate - reference);
  return {id: track.id, mode: track.mode, candidate, reference,
    errorCents: difference === null ? null : 50 * Math.min(difference, 24 - difference)};
});
const proposed = tracks.filter(row => row.candidate !== null);
const exact = proposed.filter(row => row.errorCents === 0).length;
const withinQuarterTone = proposed.filter(row => row.errorCents <= 50).length;
console.log(JSON.stringify({tracks, coverage: proposed.length / tracks.length, proposed: proposed.length,
  exact, withinQuarterTone, eligibleForLiveUse: proposed.length / tracks.length >= .2
    && withinQuarterTone / proposed.length >= .9}, null, 2));
