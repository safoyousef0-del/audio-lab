// Usage: AUDIO_LAB_BASELINE=9ad5bc3 node research/maqam-coverage.cjs CAIRO_DIRECTORY
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const {next} = require('../tests/final-v5.cjs');
const {binaryTrack, score, trackRows} = require('../tests/maqam-cairo-v5.cjs');

const html = fs.readFileSync(path.join(__dirname, '../audio_lab.html'), 'utf8');
const engineSource = html.match(/<script id="melody-engine">([\s\S]*?)<\/script>/)[1];
const experiments = {
  reference: engineSource,
  omitCadenceGate: replace(
    'if (tonicVisits.length < 2 || !pitches.slice(-3).some(c => circular(c, 0) <= 28) || !ascends || !descends) {',
    'if (false) {'
  ),
  rankBothUpperVariants: replace(
    'maqamProfiles.map(profile => fitVariant(profile, profile)).sort((a, b) => b.fit - a.fit);',
    'maqamProfiles.map(profile => [profile, profile.alternate].filter(Boolean).map(variant => fitVariant(profile, variant))'
    + '.sort((a, b) => b.fit - a.fit)[0]).sort((a, b) => b.fit - a.fit);'
  )
};

function replace(original, replacement) {
  assert.equal(engineSource.split(original).length, 2);
  return engineSource.replace(original, replacement);
}

const directory = process.argv[2];
assert.ok(directory, 'Supply a Cairo audit directory.');
const manifest = JSON.parse(fs.readFileSync(path.join(directory, 'manifest.json'), 'utf8'));
const modes = ['rast', 'bayati', 'hijaz', 'nahawand'];
const results = {};
for (const [key, source] of Object.entries(experiments)) {
  const engine = {...next, createPhrase: Function(source + '\nreturn createPhrase;')()};
  const byMode = {}, unrecognizedMs = {};
  for (const track of manifest.tracks) {
    const rows = trackRows(engine, binaryTrack(directory, track), manifest.periodMs);
    const result = score(engine, track, rows);
    const expected = track.mode.trim().toLowerCase();
    const mode = byMode[expected] ??= {tracks: 0, correct: 0, wrong: 0, abstained: 0, proposedMs: 0, changes: 0};
    mode.tracks++;
    if (result.top === null) mode.abstained++;
    else if (result.top === expected) mode.correct++;
    else mode.wrong++;
    mode.changes += result.changes;
    mode.proposedMs += Object.values(result.durationsMs).reduce((a, b) => a + b, 0);
    for (const [reason, ms] of Object.entries(result.unknownReasonsMs)) {
      unrecognizedMs[reason] = (unrecognizedMs[reason] || 0) + ms;
    }
  }
  const groups = {};
  for (const [label, row] of Object.entries(byMode)) {
    const group = groups[modes.includes(label) ? 'supported' : 'outOfScope'] ??=
      Object.fromEntries(Object.keys(row).map(metric => [metric, 0]));
    for (const [metric, value] of Object.entries(row)) group[metric] += value;
  }
  results[key] = {byMode, groups, unrecognizedMs};
}
console.log(JSON.stringify({
  scope: 'Historical diagnostic; supplied annotated tonic quantized to UI; recording-level labels and derived pitch.',
  metadataSha256: manifest.metadataSha256,
  manifestSha256: createHash('sha256').update(fs.readFileSync(path.join(directory, 'manifest.json'))).digest('hex'),
  tracks: manifest.tracks.length, periodMs: manifest.periodMs, results
}, null, 2));
