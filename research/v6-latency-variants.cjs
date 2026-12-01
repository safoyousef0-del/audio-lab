// Generate isolated research pages without modifying the shipped HTML.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const baseline = '7e5193257c15070ab6d2ce2a8ef73c084183937f';
function frozenPage() {
  return execFileSync('git', ['show', `${baseline}:audio_lab.html`], {
    cwd: path.resolve(__dirname, '..'), encoding: 'utf8',
  });
}
const variants = ['baseline', 'ordered4', 'short-window', 'hop25', 'fast'];
const adaptiveVariants = ['baseline', 'fast', 'adaptive-quality', 'adaptive-agreement'];
function replace(source, anchor, replacement) {
  assert.equal(source.split(anchor).length, 2, 'Frozen source marker absent or ambiguous');
  return source.replace(anchor, replacement);
}
function onsetAgreement(pcm, sampleRate, frequency) {
  if (!pcm || !Number.isFinite(sampleRate) || sampleRate <= 0) return false;
  const lag = Math.round(sampleRate / frequency);
  const half = Math.floor(pcm.length / 2);
  if (lag < 1 || 2 * lag > half) return false;
  const pairs = half - lag;
  for (const offset of [0, half]) {
    let sumA = 0, sumB = 0, energyA = 0, energyB = 0, cross = 0;
    for (let i = offset; i < offset + pairs; i++) {
      const a = pcm[i], b = pcm[i + lag];
      sumA += a;
      sumB += b;
      energyA += a * a;
      energyB += b * b;
      cross += a * b;
    }
    const varA = energyA - sumA ** 2 / pairs;
    const varB = energyB - sumB ** 2 / pairs;
    if (!(varA > 0 && varB > 0 && (cross - sumA * sumB / pairs) / Math.sqrt(varA * varB) >= .95)) return false;
  }
  return true;
}

function adaptiveOnset(html, requireAgreement) {
  const confirm = '      if (pending.length < 2) return {display: null, range};';
  const evidence = 'accepted === null && !p.shortWindow && p.quality >= .98';
  const corroborate = requireAgreement ? ' && onsetAgreement(pcm, sampleRate, p.f)' : '';
  html = replace(html, confirm, `      if (pending.length < 2 && !(${evidence}${corroborate})) return {display: null, range};`);
  if (!requireAgreement) return html;
  html = replace(html, 'function createTracker(intervalMs = 85) {', `${onsetAgreement}\nfunction createTracker(intervalMs = 85) {`);
  html = replace(html, 'function push(p, stable = true, timeMs = null, tailRejected = false) {',
    'function push(p, stable = true, timeMs = null, tailRejected = false, pcm = null, sampleRate = null) {');
  return replace(html, 'centerTime, !excluded && pitchDecision.tailRejected);',
    'centerTime, !excluded && pitchDecision.tailRejected, buf, sr);');
}

function variant(html, arm) {
  assert(variants.includes(arm) || adaptiveVariants.includes(arm));
  if (arm === 'adaptive-quality' || arm === 'adaptive-agreement') return adaptiveOnset(html, arm === 'adaptive-agreement');
  if (arm === 'ordered4') {
    return replace(html, 'for (let i = start; i < end; i++) cross += samples[i] * samples[i + lag];', `let i = start, j = start + lag;
    for (; i + 3 < end; i += 4, j += 4) {
      cross += samples[i] * samples[j];
      cross += samples[i + 1] * samples[j + 1];
      cross += samples[i + 2] * samples[j + 2];
      cross += samples[i + 3] * samples[j + 3];
    }
    for (; i < end; i++, j++) cross += samples[i] * samples[j];`);
  }
  if (arm === 'short-window') {
    return replace(html, 'return Math.max(2048, Math.min(16384, 2 ** Math.round(Math.log2(sr * .08))));',
      'return Math.max(2048, Math.min(16384, 2 ** Math.round(Math.log2(sr * .08)))) / 2;');
  }
  if (arm === 'hop25') {
    html = replace(html, 'const ANALYSIS_INTERVAL_MS = 50;', 'const ANALYSIS_INTERVAL_MS = 25;');
    html = replace(html, 'let accepted, pending, recent, rangeHistory, rangeAnchor, lastTime;',
      'let accepted, pending, pendingSince, recent, rangeHistory, rangeAnchor, lastTime;');
    return replace(html, '      pending.push(p.f);\n      if (pending.length < 2)',
      '      if (!pending.length) pendingSince = timeMs;\n      pending.push(p.f);\n' +
      '      if (pending.length < 3 || (timeMs !== null && timeMs - pendingSince < 50 - 1e-8))');
  }
  if (arm === 'fast') return replace(html, '<option value="fast">', '<option value="fast" selected>');
  return html;
}
if (require.main === module) {
  const directory = process.argv[2];
  if (!directory) throw new Error('Pass a directory for the research pages');
  fs.mkdirSync(directory, {recursive: true});
  const html = frozenPage();
  const arms = process.argv.includes('--adaptive') ? adaptiveVariants : variants;
  for (const arm of arms) fs.writeFileSync(path.join(directory, arm + '.html'), variant(html, arm));
}
module.exports = {baseline, frozenPage, variants, adaptiveVariants, variant};
