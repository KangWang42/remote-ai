import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
await import('../web/ui/work-state.js');
const work = globalThis.RemoteWork;
const cases = JSON.parse(readFileSync(new URL('./work_state_cases.json', import.meta.url), 'utf8'));
for (const kind of ['team', 'robot', 'chat', 'title', 'said']) for (const [given, want] of cases[kind]) assert.equal(work[kind](given), want, `${kind} ${JSON.stringify(given)}`);
for (const [a, b, want] of cases.same) assert.equal(work.sameGoal(a, b), want, `same ${a} / ${b}`);
for (const [status, at, days, now, want] of cases.aged || []) assert.equal(work.aged(status, at, days, now), want, `aged ${status}`);
for (const [status, at, seen, now, want] of cases.fresh) assert.equal(work.fresh(status, at, seen, now), want, `fresh ${status} ${at} ${seen} ${now}`);
const films = { title: '影院选服排序与断流恢复', goal: '目前在线观影存在以下的问题，不同服差异很大，增加一个CF线路' };
const items = [{ title: '观影线路优化', goal: '优化观影线路，切换时不断流并写好回滚' }, films, { title: '论文表格核对' }];
const about = (text, list = items) => { const found = work.about(text, list); return found && [found.kind, found.items[0].title]; };
assert.deepEqual(about('优化观影线路，切换时不断流，写好回滚'), ['same', '观影线路优化']);
assert.deepEqual(about('观影线路优化完成后，把首页广告位清掉'), ['like', '观影线路优化']);   // new work that names an old one
assert.deepEqual(about('把刚才观影那个协作的 CF 线路默认开启', [films, items[2]]), ['follow', films.title]);
assert.deepEqual(about('接着核对论文表格'), ['follow', '论文表格核对']);
assert.equal(work.about('继续', items).items.length, 3);
assert.equal(about('继续', []), null);
assert.equal(about('给中转站加一个签到功能'), null);
assert.equal(work.about('刚才那个，顺便把切换提示改短', items).items.length, 3);   // points back without naming it: asked which
assert.equal(work.about('继续，把超时改成 5 秒', items).kind, 'follow');
assert.equal(about('写一个工具，比上次的版本导出更快'), null);
assert.equal(work.asked('TEAM: WAIT\n是否切换？'), '是否切换？');
assert.equal(work.shelved({ archived: true, status: 'waiting' }), false);
assert.equal(work.counts([{ status: 'waiting', archived: true }]).waiting, 1);
assert.deepEqual(work.counts([{ status: 'waiting' }, { status: 'done', archived: true }, { status: 'running' }, { status: null }]),
  { waiting: 1, running: 1, paused: 0, failed: 0, done: 0, scheduled: 0, archived: 1 });
console.log('work state: all cases passed');
