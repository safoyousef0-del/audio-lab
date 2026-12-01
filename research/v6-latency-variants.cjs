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
function replace(source, anchor, replacement) {
  assert.equal(source.split(anchor).length, 2, 'Frozen source marker absent or ambiguous');
  return source.replace(anchor, replacement);
}
function variant(html, arm) {
  assert(variants.includes(arm));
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
  for (const arm of variants) fs.writeFileSync(path.join(directory, arm + '.html'), variant(html, arm));
}
module.exports = {baseline, frozenPage, variants, variant};
