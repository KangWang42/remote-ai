import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from '../web-app/node_modules/esbuild/lib/main.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');

async function loadTs(relPath) {
  const out = await build({
    entryPoints: [path.join(root, relPath)],
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
  });
  const code = out.outputFiles[0].text;
  const dataUrl = 'data:text/javascript;base64,' + Buffer.from(code, 'utf8').toString('base64');
  return import(dataUrl);
}

const helpers = await loadTs('web-app/src/runtime/composerHelpers.ts');
const parser = await loadTs('web-app/src/runtime/chatParser.ts');

// 1. appendReturnedDraftText
assert.equal(helpers.appendReturnedDraftText('', 'hello'), 'hello');
assert.equal(helpers.appendReturnedDraftText('first', 'second'), 'first\n\nsecond');
assert.equal(helpers.appendReturnedDraftText('first\n\nsecond', 'second'), 'first\n\nsecond');
assert.equal(helpers.appendReturnedDraftText('/compact', 'real prompt'), 'real prompt');
assert.equal(helpers.appendReturnedDraftText('/clear  ', 'real prompt'), 'real prompt');
assert.equal(helpers.appendReturnedDraftText('keep me', '   '), 'keep me');

// 2. deriveComposerAutocomplete: `/` slash commands & `@` project files
const files = ['README.md', 'src/App.tsx', 'src/components/Composer.tsx', 'src/runtime/chatParser.ts'];
const slash = helpers.deriveComposerAutocomplete('/rev', 4, files);
assert.equal(slash.mode, 'slash');
assert.equal(slash.items[0].key, 'review');

const slashDismissed = helpers.deriveComposerAutocomplete('/rev', 4, files, '/:0');
assert.equal(slashDismissed.mode, 'none');

const mention = helpers.deriveComposerAutocomplete('check @comp', 11, files);
assert.equal(mention.mode, 'mention');
assert.equal(mention.triggerStart, 6);
assert.equal(mention.items[0].key, 'src/components/Composer.tsx');

const applied = helpers.applyAutocompleteChoice('check @comp please', 11, mention.triggerStart, mention.items[0]);
assert.equal(applied.text, 'check @src/components/Composer.tsx  please');

// 3. approvalDetailPreview (surrogate-safe & 4-line clamp)
assert.equal(helpers.approvalDetailPreview('a\nb\nc\nd'), 'a\nb\nc\nd');
const clamped = helpers.approvalDetailPreview('1\n2\n3\n4\n5');
assert.equal(clamped, '1\n2\n3\n4…');

// 4. formatDiffComments
const formatted = helpers.formatDiffComments([
  { id: '1', filePath: 'src/App.tsx', lineNumber: 42, body: 'Handle "null"\nproperly' },
  { id: '2', filePath: 'src/App.tsx', lineNumber: 0, body: 'Split helper' },
]);
assert.equal(
  formatted,
  'File: src/App.tsx\nLine: 42\nUser comment: "Handle \\"null\\"\\nproperly"\n\nFile: src/App.tsx\nScope: file\nUser comment: "Split helper"',
);

// 5. buildConversationOutline (skips code fences, extracts reply prose)
const outline = helpers.buildConversationOutline([
  { id: 'u1', role: 'user', text: 'First question about   routing' },
  { id: 't1', role: 'tool', text: 'grep', title: 'Grep' },
  { id: 'a1', role: 'assistant', text: '```ts\nconst x = 1;\n```\n\n**Done:** updated the router cleanly.' },
  { id: 'u2', role: 'user', text: 'Second question' },
  { id: 'a2', role: 'assistant', text: '# Summary\nAll checks pass.' },
]);
assert.equal(outline.length, 2);
assert.equal(outline[0].index, 0);
assert.equal(outline[0].preview, 'First question about routing');
assert.equal(outline[0].reply, 'Done: updated the router cleanly.');
assert.equal(outline[1].index, 3);
assert.equal(outline[1].reply, 'Summary All checks pass.');

// 6. ChatTimelineReducer parses ask risk/preview/command and turn failure_kind
const reducer = new parser.ChatTimelineReducer();
const msgs = reducer.append([
  {
    seq: 1,
    data:
      JSON.stringify({
        t: 'ask',
        id: 'ask1',
        kind: 'command',
        title: '运行命令',
        text: 'rm -rf dist',
        risk: 'high',
        risk_reason: '包含强制递归删除命令',
        command: 'rm -rf dist',
        preview: 'rm -rf dist…',
        options: [
          { id: 'allow', label: '允许' },
          { id: 'deny', label: '拒绝' },
        ],
      }) +
      '\n' +
      JSON.stringify({ t: 'turn', end: 'failed', error: '登录凭据已失效', failure_kind: 'auth', at: 1000 }) +
      '\n',
  },
]);
assert.equal(msgs.length, 2);
assert.equal(msgs[0].role, 'ask');
assert.equal(msgs[0].risk, 'high');
assert.equal(msgs[0].riskReason, '包含强制递归删除命令');
assert.equal(msgs[0].preview, 'rm -rf dist…');
assert.equal(msgs[1].role, 'error');
assert.equal(msgs[1].failureKind, 'auth');

// 7. ChatTimelineReducer tracks working_mode (monitoring background tasks) on state events
reducer.append([
  { seq: 2, data: JSON.stringify({ t: 'state', state: 'busy', working_mode: 'monitoring', at: 2000 }) + '\n' },
]);
assert.equal(reducer.phase.state, 'busy');
assert.equal(reducer.phase.workingMode, 'monitoring');
reducer.append([
  { seq: 3, data: JSON.stringify({ t: 'state', state: 'idle', at: 3000 }) + '\n' },
]);
assert.equal(reducer.phase.state, 'idle');
assert.equal(reducer.phase.workingMode, undefined);

console.log('ALL COMPOSER HELPERS & TIMELINE CHECKS PASSED');
