// The models the pages recommend (web/team-defaults.js) from what a computer lists.
//     node tests/team_defaults_check.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const kept = new Map();
const window = {};
vm.runInNewContext(fs.readFileSync(new URL('../web/team-defaults.js', import.meta.url), 'utf8'), {
  window, localStorage: { getItem: key => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, value), removeItem: key => kept.delete(key) }
});
const defaults = window.RemoteTeamDefaults;
const listed = raw => defaults.normalizeModels(raw);
const sonnet = { id: 'sonnet', label: 'Sonnet 5.6', is_default: true }, haiku = { id: 'haiku', label: 'Haiku 4.5' };

// an older computer marks the tool's own default; the newest Opus it lists comes first, whatever its version
const old = listed({ claude: [sonnet, { id: 'opus[1m]', label: 'Opus 5.6 (1M)' }, { id: 'claude-opus-5-6', label: 'Opus 5.6' }, { id: 'claude-opus-5-5', label: 'Opus 5.5' }, haiku] });
assert.equal(defaults.resolveModel('claude', old), 'claude-opus-5-6');
// the computer marks what it begins Claude Code with
const marked = listed({ claude: [{ id: 'claude-opus-5-5', label: 'Opus 5.5' }, { id: 'opus', label: 'Opus 5.6', is_default: true }, { id: 'sonnet', label: 'Sonnet 5.6' }] });
assert.equal(defaults.resolveModel('claude', marked), 'opus');
assert.equal(defaults.resolveModel('claude', listed({ claude: [sonnet, haiku] })), '', 'no Opus: left to the computer');
// what was chosen in the settings is kept
defaults.setModelPref('claude', 'sonnet');
assert.equal(defaults.resolveModel('claude', marked), 'sonnet');
defaults.resetPrefs();
// the other tools' recommendations are their own
const others = listed({ codex: [{ id: 'gpt-6.2-sol', label: 'GPT-6.2 Sol', is_default: true }, { id: 'gpt-6.2-astra', label: 'GPT-6.2 Astra' }], agy: [{ id: 'gemini-4-neon', label: 'Gemini 4 Neon' }] });
assert.equal(defaults.resolveModel('codex', others), 'gpt-6.2-astra');
assert.equal(defaults.resolveModel('agy', others), 'gemini-4-neon');
console.log('team defaults: Opus for Claude Code by the computer\'s mark or the newest listed, a saved choice kept, other tools unchanged');
