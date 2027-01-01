/* What the console says of the project a goal belongs to, by the rules of the computer (TaskProjects, tests/LeadCheck.cs).

    node tests/console_projects_check.mjs
*/
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import esbuild from '../web-app/node_modules/esbuild/lib/main.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const bundled = await esbuild.build({
  entryPoints: [path.join(root, 'web-app/src/runtime/types.ts')], bundle: true, format: 'esm', write: false, platform: 'neutral',
});
const { autoProjectLabel, findProjects, projectFields } = await import('data:text/javascript;base64,' + Buffer.from(bundled.outputFiles[0].text).toString('base64'));

const projects = ['07-GPT反代', '05-探针', '03-反代网页'];      // the wrong one first
const labels = {
  '': '自动选项目',
  '探针线上观影': '自动 · 05-探针',
  '在探针项目里继续在线观影的改进': '自动 · 05-探针',
  'GPT反代 的本地测试': '自动 · 07-GPT反代',
  '07-gpt反代 线上部署': '自动 · 07-GPT反代',
  'GPT反代 参照 探针': '需要选择 · 07-GPT反代、05-探针',
  '反代页面打不开': '需要选择 · 07-GPT反代、03-反代网页',
  '反代和探针都看一下': '需要选择 · 3 个可能的项目',
  '在线观影': '由电脑匹配项目',
  '部署线上 Emby 并换域名': '由电脑匹配项目',
  '新建一个记账网站项目': '自动 · 新建项目',
  '新建项目管理页面': '由电脑匹配项目',
};
for (const [goal, label] of Object.entries(labels)) assert.equal(autoProjectLabel(goal, projects), label, goal);
for (const goal of ['在线观影的反代线路', '在线观影的反代线路和 Emby 服务器']) {
  assert.equal(autoProjectLabel(goal, projects.slice(0, 2)), '由电脑匹配项目');
}

const found = (text, names) => findProjects(text, names).dirs;
assert.deepEqual(found('APP-server 和 app-SERVER 服务端', ['app', 'app-server', '服务', '服务端']).sort(), ['app-server', '服务端'].sort());
assert.deepEqual(found('go shopping', ['shop', '论文']), []);
assert.deepEqual(found('C++ (旧版) 改一下', ['C++ (旧版)', '论文']), ['C++ (旧版)']);
assert.deepEqual(found('更新项目', ['01-项目', '论文']), []);
assert.deepEqual(found('在线观影', ['05-探针']), ['05-探针']);

// chosen by hand: sent as before
assert.deepEqual(projectFields(['05-探针']), { dir: '05-探针' });
assert.deepEqual(projectFields(['05-探针', '07-GPT反代']), { dir: '05-探针', dirs: ['05-探针', '07-GPT反代'] });
assert.deepEqual(projectFields([], true), { auto_dir: true });
console.log('console projects: names, aliases, several candidates, open goals and chosen projects ok');
