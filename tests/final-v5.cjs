// node tests/final-v5.cjs --development | --holdout | --confirmation | --beta | --beta-final | --v6 [--mir1k DIRECTORY]
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {performance} = require('node:perf_hooks');
const previous = process.env.AUDIO_LAB_BASELINE || 'f95491a';
const root = path.resolve(__dirname, '..');

function loadEngine(html) {
  const start = html.indexOf('function yin(');
  const end = html.indexOf('const tracker=createTracker(', start);
  const hop = Number(html.match(/const (?:ANALYSIS_)?INTERVAL_MS = (\d+);/)?.[1] ?? 85);
  const dsp = Function(html.slice(start, end) + '\nreturn {yin, livePitch, createTracker, windowSize, createPitchAnalyzer: typeof createPitchAnalyzer === \'function\' ? createPitchAnalyzer : null};')();
  const melody = html.match(/<script id="melody-engine">([\s\S]*?)<\/script>/);
  const phrase = melody ? Function(melody[1] + '\nreturn {createPhrase};')() : {};
  return {...dsp, ...phrase, hop};
}
const old = loadEngine(execFileSync('git', ['show', previous + ':audio_lab.html'], {cwd: root, encoding: 'utf8'}));
const next = loadEngine(fs.readFileSync(path.join(root, 'audio_lab.html'), 'utf8'));
const absCents = (f, target) => Math.abs(1200 * Math.log2(f / target));
function rng(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 2 ** 32;
  };
}
function fifthCases(seed, evaluation) {
  const random = rng(seed);
  const cases = [];
  for (const sr of evaluation ? [22050, 32000, 44100, 48000, 96000] : [22050, 44100, 48000]) {
    const n = old.windowSize(sr);
    for (let i = 0; i < (evaluation ? 56 : 18); i++) {
      const f = 57 * (1450 / 57) ** random();
      const a = 2 * Math.PI * random(), b = 2 * Math.PI * random();
      const fundamental = .035 + .062 * random(), noise = .014 + .025 * random();
      const tilt = .25 + .5 * random();
      const buf = Float32Array.from({length: n}, (_, j) => {
        const x = 2 * Math.PI * f * j / sr;
        return (.32 + tilt * j / n) * (fundamental * Math.sin(x + a) + .24 * Math.sin(5 * x + b))
          + noise * (2 * random() - 1);
      });
      cases.push({sr, f, buf});
    }
  }
  return cases;
}
function pitchStats(engine, cases) {
  const summary = {total: cases.length, within15: 0, missed: 0, over100: 0, failures: []};
  for (const {sr, f, buf} of cases) {
    const p = engine.livePitch(buf, sr, engine.yin);
    const err = p ? absCents(p.f, f) : null;
    if (err !== null && err <= 15) { summary.within15++; continue; }
    if (err === null) summary.missed++;
    if (err > 100) summary.over100++;
    summary.failures.push({sr, expectedHz: f, gotHz: p?.f ?? null, errorCents: err});
  }
  return summary;
}
function shortCases(seed, evaluation) {
  const random = rng(seed), notes = [], sr = 48000;
  const durations = evaluation ? [55, 70, 90, 115, 145, 180] : [60, 80, 100, 130, 160];
  let t = .25;
  for (const duration of durations) {
    for (let i = 0; i < 24; i++) {
      const hz = (i % 4 === 0 ? 95 : 174) * (i % 4 === 0 ? 1.7 : 4.3) ** random();
      const length = duration / 1000;
      const before = i % 2 ? hz / (i % 6 === 1 ? 2 : (1.24 + .32 * random())) : null;
      const gap = .18 + .12 * random();
      if (before) notes.push({start: t, end: t + gap, f: before});
      t += gap;
      notes.push({start: t, end: t + length, f: hz, duration});
      t += length + .12 + .12 * random();
    }
  }
  const audio = new Float32Array(Math.ceil((t + .3) * sr));
  for (const n of notes) {
    const first = Math.round(n.start * sr), last = Math.round(n.end * sr);
    const phase = 2 * Math.PI * random();
    for (let i = first; i < last; i++) {
      const x = 2 * Math.PI * n.f * (i - first) / sr + phase;
      const env = Math.min(1, (i - first) / (.006 * sr), (last - i) / (.008 * sr));
      audio[i] = env * (.19 * Math.sin(x) + .05 * Math.sin(2 * x + .5) + .02 * Math.sin(3 * x));
    }
  }
  return {audio, notes, sr, durations};
}
function observations(engine, audio, sr, interval = engine.hop) {
  const size = engine.windowSize(sr), hop = Math.round(interval * sr / 1000);
  const tracker = engine.createTracker(interval);
  const rows = [];
  const decision = {};
  const analyze = engine.createPitchAnalyzer?.() ?? (buf => engine.livePitch(buf, sr, engine.yin));
  for (let i = 0; i + size <= audio.length; i += hop) {
    const t = (i + size / 2) / sr;
    const window = audio.subarray(i, i + size);
    const raw = analyze(window, sr, decision);
    const reading = tracker.push(raw, true, t * 1000, decision.tailRejected, window, sr);
    rows.push({t, raw, display: reading.display, range: reading.range});
  }
  return rows;
}
function shortStats(engine, {audio, notes, sr, durations}) {
  const rows = observations(engine, audio, sr);
  const byDuration = Object.fromEntries(durations.map(d => [d, {eligible: 0, within15: 0}]));
  let idx = 0, falseEvents = 0, voicedOutsideNote = false;
  for (const row of rows) {
    while (idx < notes.length && notes[idx].end <= row.t) idx++;
    const note = notes[idx];
    const active = note && note.start <= row.t;
    if (active && note.duration && row.display && absCents(row.display.f, note.f) <= 15) note.hit = true;
    // Restrict genuinely empty readings to positions at least half a window from an onset or release.
    const margin = engine.windowSize(sr) / (2 * sr);
    const empty = !active && (!note || note.start - row.t > margin) && (idx === 0 || row.t - notes[idx - 1].end > margin);
    if (empty && row.display && !voicedOutsideNote) falseEvents++;
    voicedOutsideNote = Boolean(empty && row.display);
  }
  for (const n of notes.filter(n => n.duration)) {
    byDuration[n.duration].eligible++;
    if (n.hit) byDuration[n.duration].within15++;
    delete n.hit;
  }
  return {byDuration, falseEvents};
}

function timedPitch(engine, cases) {
  for (const c of cases) engine.livePitch(c.buf, c.sr, engine.yin);
  const times = [];
  for (let pass = 0; pass < 5; pass++) {
    for (const c of cases) {
      const t = performance.now();
      engine.livePitch(c.buf, c.sr, engine.yin);
      times.push(performance.now() - t);
    }
  }
  times.sort((a, b) => a - b);
  return {calls: times.length, medianMs: times[Math.ceil(times.length * .5) - 1],
    p95Ms: times[Math.ceil(times.length * .95) - 1]};
}

const mirFiles = ['Ani_1_01', 'Kenshin_1_01', 'abjones_1_01', 'amy_10_01', 'annar_1_01',
  'ariel_1_01', 'bobon_1_01', 'bug_1_07', 'davidson_1_01', 'fdps_1_01', 'geniusturtle_1_01',
  'heycat_1_01', 'jmzen_1_01', 'khair_1_01', 'leon_1_01', 'stool_1_01', 'tammy_1_01', 'titon_1_01',
  'yifen_1_01'];
const confirmationFiles = ['Ani_2_05', 'Kenshin_1_04', 'abjones_5_05', 'amy_6_08', 'annar_2_07',
  'ariel_4_04', 'bobon_2_08', 'bug_2_03', 'davidson_5_04', 'fdps_2_02', 'geniusturtle_2_07',
  'heycat_4_02', 'jmzen_4_04', 'khair_5_01', 'leon_3_02', 'stool_2_01', 'tammy_1_04', 'titon_1_02',
  'yifen_1_03'];
const betaFiles = ['Ani_3_03', 'Kenshin_5_06', 'abjones_4_01', 'amy_3_07', 'annar_5_07',
  'ariel_2_05', 'bobon_3_02', 'bug_5_03', 'davidson_3_11', 'fdps_4_02', 'geniusturtle_7_04',
  'heycat_3_05', 'jmzen_2_12', 'khair_2_06', 'leon_2_10', 'stool_4_01', 'tammy_1_05', 'titon_2_09',
  'yifen_3_01'];
const betaFinalFiles = ['Ani_5_06', 'Kenshin_2_02', 'abjones_2_04', 'amy_1_05', 'annar_3_05',
  'ariel_5_02', 'bobon_4_06', 'bug_3_04', 'davidson_4_04', 'fdps_3_05', 'geniusturtle_6_03',
  'heycat_5_03', 'jmzen_3_02', 'khair_6_01', 'leon_9_02', 'stool_3_08', 'tammy_1_07', 'titon_4_09',
  'yifen_2_11'];
const v6Files = [
  'Ani_4_07',
  'Kenshin_3_03',
  'abjones_3_01',
  'amy_4_07',
  'annar_4_01',
  'ariel_3_03',
  'bobon_5_12',
  'bug_4_03',
  'davidson_2_08',
  'fdps_5_05',
  'geniusturtle_4_07',
  'heycat_2_02',
  'jmzen_5_06',
  'khair_4_04',
  'leon_5_10',
  'stool_5_05',
  'tammy_1_03',
  'titon_5_06',
  'yifen_4_08'
];
function realStats(engine, dir, files, noisy = false) {
  const totals = {voiced: 0, unvoiced: 0, rawWithin15: 0, rawWithin50: 0, rawFalseVoiced: 0,
    shownWithin15: 0, shownWithin50: 0, shownFalseVoiced: 0, rawOctaveErrors: 0, shownOctaveErrors: 0, rawAbstentions: 0, shownAbstentions: 0};
  const tracks = {}, errors = {raw: [], shown: []};
  for (const stem of files) {
    const sr = 44100;
    const bytes = execFileSync('ffmpeg', ['-v', 'error', '-i', path.join(dir, stem + '.wav'), '-af', 'pan=mono|c0=c1',
      '-ar', String(sr), '-f', 'f32le', 'pipe:1'], {maxBuffer: 32 * 1024 * 1024});
    const audio = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
    if (noisy) {
      // Fixed pseudo-random interference at 12 dB measured over the entire clip.
      const random = rng([...stem].reduce((seed, c) => Math.imul(31, seed) + c.charCodeAt(0), 0x6792));
      const power = audio.reduce((sum, v) => sum + v * v, 0) / audio.length;
      const amplitude = Math.sqrt(3 * power / 10 ** 1.2);
      for (let i = 0; i < audio.length; i++) audio[i] += amplitude * (2 * random() - 1);
    }
    const label = fs.readFileSync(path.join(dir, stem + '.pv'), 'utf8').trim().split(/\s+/).map(Number);
    const raw = observations(engine, audio, sr, 85), native = observations(engine, audio, sr);
    const perTrack = Object.fromEntries(Object.keys(totals).map(key => [key, 0]));
    let i = 0;
    for (const frame of raw) {
      const semitone = label[Math.round((frame.t - .02) / .02)];
      if (!Number.isFinite(semitone) || !native.length) continue;
      while (i + 1 < native.length && Math.abs(native[i + 1].t - frame.t) < Math.abs(native[i].t - frame.t)) i++;
      const shown = native[i].display;
      if (!semitone) {
        perTrack.unvoiced++;
        if (frame.raw) perTrack.rawFalseVoiced++;
        if (shown) perTrack.shownFalseVoiced++;
        continue;
      }
      perTrack.voiced++;
      const ref = 440 * 2 ** ((semitone - 69) / 12);
      for (const [key, p] of [['raw', frame.raw], ['shown', shown]]) {
        if (!p) { perTrack[key + 'Abstentions']++; continue; }
        const err = absCents(p.f, ref);
        errors[key].push(err);
        if (err <= 15) perTrack[key + 'Within15']++;
        if (err <= 50) perTrack[key + 'Within50']++;
        if (err >= 600 && Math.abs(err - Math.round(err / 1200) * 1200) <= 50) perTrack[key + 'OctaveErrors']++;
      }
    }
    for (const key of Object.keys(totals)) totals[key] += perTrack[key];
    tracks[stem] = perTrack;
  }
  const cents = Object.fromEntries(Object.entries(errors).map(([key, data]) => {
    const sorted = data.slice().sort((a, b) => a - b);
    return [key, {frames: data.length, mean: sorted.length ? sorted.reduce((sum, e) => sum + e, 0) / sorted.length : null,
      median: sorted[Math.ceil(sorted.length / 2) - 1] ?? null, p95: sorted[Math.ceil(sorted.length * .95) - 1] ?? null}];
  }));
  return {totals, tracks, cents};
}

function main() {
  const groups = {
    '--development': {fifth: 0x237a1f80, notes: 0xb7e59f81},
    '--holdout': {fifth: 0x89bd6813, notes: 0x4eeacf63},
    '--confirmation': {fifth: 0x69e5cda1, notes: 0xca38e6fd},
    '--beta': {fifth: 0x27fc9e31, notes: 0xe184b506},
    '--beta-final': {fifth: 0x22d861b1, notes: 0xe11a961f},
    '--v6': {fifth: 0xcad13a72, notes: 0x7bd6e426}
  };
  const groupsRequested = Object.keys(groups).filter(group => process.argv.includes(group));
  assert.equal(groupsRequested.length, 1, 'Select one dataset before running.');
  const dataset = groupsRequested[0], seeds = groups[dataset];
  const independent = dataset !== '--development';
  const cases = fifthCases(seeds.fifth, independent);
  const timeline = shortCases(seeds.notes, independent);
  const folder = process.argv.indexOf('--mir1k');
  const result = {previous, dataset: dataset.slice(2), seeds, versions: {}};
  const engines = {old, next};
  if (process.argv.includes('--include-v41')) {
    engines.v41 = loadEngine(execFileSync('git', ['show', '1d7a34f:audio_lab.html'], {cwd: root, encoding: 'utf8'}));
  }
  for (const [key, engine] of Object.entries(engines)) {
    const resultForVersion = {hopMs: engine.hop, fifth: pitchStats(engine, cases), shortNotes: shortStats(engine, timeline),
      stressTiming: timedPitch(engine, cases)};
    if (independent && folder >= 0) {
      const cohort = {'--beta-final': betaFinalFiles, '--beta': betaFiles, '--confirmation': confirmationFiles, '--v6': v6Files};
      const files = cohort[dataset] ?? mirFiles;
      resultForVersion.mir1k = realStats(engine, process.argv[folder + 1], files);
      if (process.argv.includes('--noisy')) resultForVersion.mir1kNoisy12dB = realStats(engine, process.argv[folder + 1], files, true);
    }
    result.versions[key] = resultForVersion;
  }
  console.log(JSON.stringify(result, null, 2));
}
module.exports = {loadEngine, observations, mirFiles, confirmationFiles, betaFiles, v6Files,
  fifthCases, pitchStats, shortCases, shortStats, realStats, old, next};
if (require.main === module) main();
