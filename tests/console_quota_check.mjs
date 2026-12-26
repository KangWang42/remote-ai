/* Quota rollover, rounding and fallback order, using the console's own implementation. */
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import esbuild from '../web-app/node_modules/esbuild/lib/main.js';

const bundle = await esbuild.build({
  entryPoints: [fileURLToPath(new URL('../web-app/src/runtime/quota.ts', import.meta.url))],
  bundle: true, format: 'esm', write: false, platform: 'neutral',
});
const { summarizeToolQuota, pickHealthyPeerTool, remainingLabel } = await import(
  'data:text/javascript;base64,' + Buffer.from(bundle.outputFiles[0].text).toString('base64')
);
const now = 1_800_000_000_000;
const limit = (used, resets = now / 1000 + 600) => ({ name: 'five_hour', used, resets });
const entry = (...windows) => ({ tool: 'codex', at: now - 900_000, windows });
for (const used of [99.5, 99.99]) {
  const q = summarizeToolQuota(entry(limit(used)), now);
  assert.equal(q.level, 'critical');
  assert.equal(remainingLabel(q.remaining), '不足 1%');
}
assert.equal(summarizeToolQuota(entry(limit(100)), now).level, 'exhausted');
for (const reset of [now, now / 1000, now - 1]) {
  const old = limit(100, reset);
  const q = summarizeToolQuota(entry(old), now);
  assert.equal(q.awaitingReset, true);
  assert.equal(q.hasWindows, false);
  assert.match(q.shortReset, /采集/);
  assert.equal(summarizeToolQuota(entry(old, limit(24)), now).remaining, 76);
}
assert.equal(summarizeToolQuota(entry(limit(24, now - 990_000)), now).remaining, 76);
const choose = (quotas, tools = ['claude', 'agy', 'codex']) => pickHealthyPeerTool('claude', {
  tools, features: ['chat', 'chat-agy'], quotas,
}, now)?.tool;
for (const used of [30, 60, 85]) assert.equal(choose([entry(limit(used))]), 'codex');
for (const used of [99.5, 99.6, 100]) assert.equal(choose([entry(limit(used))]), 'agy');
assert.equal(choose([entry(limit(99.4))]), 'codex');
for (const [mode, state, expected] of [['auto', 'ready', 'codex'], ['auto', 'signed_out'], ['manual', 'ready'], ['off', 'ready']]) {
  const candidate = pickHealthyPeerTool('claude', {
    tools: ['claude', 'codex'], features: ['chat'], tool_policy: { codex: { mode, state } },
    quotas: [{ ...entry(), why: '登录 Codex 后可查看限额或计费信息' }],
  }, now);
  assert.equal(candidate?.tool, expected);
}
assert.equal(choose([{ ...entry(), billing: { type: 'api', balance: 12 } }]), 'codex');
assert.equal(choose([{ ...entry(), billing: { type: 'api', balance: 0 } }], ['codex']), undefined);
assert.equal(choose([{ ...entry(), why: '暂时无法读取账号限额' }], ['codex']), 'codex');
for (const why of ['尚未登录', '登录 Codex 后可查看限额或计费信息', '工具不可用', '未安装']) {
  assert.equal(choose([{ ...entry(), why }], ['claude', 'codex']), undefined);
}
console.log('quota rounding, reset boundaries, mixed windows and fallback eligibility passed');
