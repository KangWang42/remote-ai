"""Regression checks for console search banner, combobox a11y, parallel board accuracy,
queue vs send semantics, quota/reset visibility, long-output navigation, and diagnostics."""
import functools
import http.server
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from readme_pictures import Browser


class QuietStatic(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


FIXTURE = r"""
window.__ux = { termCalls: 0, errors: [] };
addEventListener('error', e => __ux.errors.push(e.message));
addEventListener('unhandledrejection', e => __ux.errors.push(String(e.reason)));

const now = Date.now();
const projects = Array.from({length: 10}, (_, i) => `proj-${String(i + 1).padStart(2, '0')}`);
const terminals = [
  {
    id: 'a'.repeat(30) + '01', tool: 'claude', dir: 'proj-01', folder: 'E:/Work/proj-01',
    title: '价签插件：权限审批测试', state: 'running', phase: 'confirm', status: 'confirm', form: 'chat',
    session: '00000000-0000-4000-8000-000000000001', seq: 10, created: now - 60000, phase_at: now - 10000,
    ask: '允许执行 npm test 吗？', said: '准备运行测试',
  },
  {
    id: 'a'.repeat(30) + '02', tool: 'codex', dir: 'proj-02', folder: 'E:/Work/proj-02',
    title: '并行构建：运行中任务', state: 'running', phase: 'busy', status: 'busy', form: 'chat',
    session: '00000000-0000-4000-8000-000000000002', seq: 12, created: now - 50000, phase_at: now - 8000,
    said: '正在分析渲染耗时…',
  },
  {
    id: 'a'.repeat(30) + '03', tool: 'agy', dir: 'proj-03', folder: 'E:/Work/proj-03',
    title: '文档检查：已打开空闲', state: 'running', phase: 'idle', status: 'idle', form: 'chat',
    session: '00000000-0000-4000-8000-000000000003', seq: 8, created: now - 40000, phase_at: now - 5000,
    said: '等待下一条消息',
  },
];
const sessions = [
  {
    id: '10000000-0000-4000-8000-000000000001', title: '数据分析周报汇总', tool: 'claude',
    dir: 'proj-01', folder: 'E:/Work/proj-01', last: '包含多节长输出', updated: now - 90000, live: false,
  },
];
const longMd = '# 总体结论\n' + '核心摘要内容。'.repeat(70) + '\n\n## 第一节 性能数据\n' + '详细指标说明。'.repeat(75) + '\n\n## 第二节 优化建议\n' + '分批实施方案。'.repeat(75);
const longMessages = [
  { id: 'u1', role: 'user', text: '第一轮：请输出完整性能分析' },
  { id: 'a1', role: 'assistant', text: longMd },
  { id: 'u2', role: 'user', text: '第二轮：给出优先级排序' },
  { id: 'a2', role: 'assistant', text: '已按最高收益排定 4 个批次。' },
  { id: 'u3', role: 'user', text: '第三轮：补齐验证脚本' },
  { id: 'a3', role: 'assistant', text: longMd },
];
const chatChunks = [
  { seq: 1, data: JSON.stringify({ t: 'item', id: 'u1', kind: 'user', text: '检查进度' }) + '\n' },
  { seq: 2, data: JSON.stringify({ t: 'item', id: 'a1', kind: 'text', text: '正在执行分析' }) + '\n' },
  { seq: 3, data: JSON.stringify({ t: 'state', state: 'busy', at: now - 8000 }) + '\n' },
];
const quotas = [
  { tool: 'claude', at: now, windows: [{ name: 'five_hour', used: 95.0, resets: Math.floor((now + 35 * 60000) / 1000) }] },
  { tool: 'codex', at: now, windows: [], billing: { type: 'api', balance: '12.5', unit: 'USD' } },
  { tool: 'agy', at: now, windows: [], why: '未登录账号' },
];

const origFetch = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), p = url.pathname;
  if (!p.startsWith('/api/')) return origFetch(input, init);
  if (p === '/api/session') return Response.json({ signed_in: true, version: '2.4.4' });
  if (p === '/api/terminal' && url.searchParams.has('terminal')) {
    __ux.termCalls++;
    const after = Number(url.searchParams.get('after') || 0);
    if (after > 0) {
      return new Promise((resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('abort', 'AbortError')), { once: true });
      });
    }
    return Response.json({ chunks: chatChunks, after: 3, first_seq: 1, terminal: { state: 'running' } });
  }
  if (p === '/api/terminal') {
    if (url.searchParams.has('rev')) {
      return new Promise((resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('abort', 'AbortError')), { once: true });
      });
    }
    return Response.json({
      rev: 1,
      device: {
        online: true, enabled: true, version: '2.4.4', environment_id: 'ux-check',
        workspaces: projects,
        projects: projects.map(n => ({ name: n, path: `E:/Work/${n}` })),
        tools: ['claude', 'codex', 'agy', 'shell'],
        features: ['chat', 'chat-agy', 'chat-params', 'chat-model', 'handover', 'reopen', 'teams', 'teams-models', 'work', 'chains'],
        quotas, team_cards: [],
      },
      terminals, sessions,
    });
  }
  if (p === '/api/conversation') return Response.json({ messages: longMessages, stamp: 's1' });
  if (p === '/api/work') return Response.json({ schedules: [], chains: [], models: {} });
  return Response.json({});
};
"""


def main():
    chrome = sys.argv[1]
    handler = functools.partial(QuietStatic, directory=str(ROOT / "web"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/console/"
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            b = Browser(chrome, tmp)
            try:
                b.ask("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
                b.open(url, "!!document.querySelector('.home-quota-strip')", "home quota strip",
                       width=1440, height=900, deviceScaleFactor=1, mobile=False)

                # 1. Quota strip with reset countdown, API billing & why + sidebar/home open count consistency
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('重置')"), "missing quota reset"
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('API 余额 12.5 USD')"), "missing API billing display"
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('额度未知')"), "failed quota reading must be unknown"
                assert not b.value("document.querySelector('.home-quota-strip').innerText.includes('未登录账号')")
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('Codex')"), "missing peer suggestion"
                assert b.value("""(() => {
                  const s = Array.from(document.querySelectorAll('.side-filters .filter-pill')).find(e => e.textContent.startsWith('已打开'))?.querySelector('.pill-n')?.textContent;
                  const h = Array.from(document.querySelectorAll('.home-kpi-strip .kpi-cell')).find(e => e.textContent.includes('已打开'))?.querySelector('.kpi-val')?.textContent;
                  return s === '1' && h === '1';
                })()"""), "sidebar/home open counts diverged"

                # 2. Search autocomplete=off + active filter banner + one-click reset
                assert b.value("document.querySelector('.side-search').getAttribute('autocomplete') === 'off'")
                b.value("""(() => {
                  const i = document.querySelector('.side-search');
                  i.focus(); i.value = '数据分析'; i.dispatchEvent(new Event('input', {bubbles:true}));
                })()""")
                b.until("!!document.querySelector('.side-filter-banner')", "search filter banner")
                assert b.value("document.querySelector('.side-filter-banner').innerText.includes('数据分析')")
                b.value("document.querySelector('.sfb-reset').click()")
                b.until("!document.querySelector('.side-filter-banner') && document.querySelector('.side-search').value === ''", "banner reset")

                # 3. Board confirm accuracy (no stale busy override) + pending queue clarity + dedupe
                b.value("Array.from(document.querySelectorAll('.nav-item')).find(e => e.textContent.includes('并行看板')).click()")
                b.until("document.querySelectorAll('.board-tile').length === 3", "3 board tiles")
                assert b.value("document.querySelector('.board-tile.is-alert .hc-status')?.textContent.trim() === '等你确认'")
                assert b.value("!!document.querySelector('.board-tile.is-alert .board-ask')"), "confirm card missing on board"
                assert b.value("!document.querySelector('.board-tile.is-alert .board-reply')"), "confirm tile should hide disabled reply input"
                assert b.value("document.querySelector('.board-tile.is-busy .board-reply button[type=submit]')?.textContent.trim() === '发送'")
                b.value("""(async () => {
                  const tile = document.querySelector('.board-tile.is-busy');
                  const inp = tile.querySelector('.board-reply input');
                  inp.focus(); inp.value = '补充一项验证'; inp.dispatchEvent(new Event('input', {bubbles:true}));
                  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                  tile.querySelector('.board-reply .queue-btn').click();
                })()""")
                b.until("document.querySelector('.board-pending-strip')?.innerText.includes('待发 1 条')", "board pending strip")

                # 4. SelectPopover combobox a11y + search filter
                b.value("document.querySelector('.new-btn').click()")
                b.until("!!document.querySelector('.new-page')", "new thread")
                assert b.value("""(() => {
                  const trs = Array.from(document.querySelectorAll('.cselect-trigger'));
                  return trs.length >= 2 &&
                    trs[0].getAttribute('role') === 'combobox' &&
                    trs[0].getAttribute('aria-label') === '项目：proj-01' &&
                    trs[1].getAttribute('aria-label') === 'AI 工具：Claude Code';
                })()"""), "SelectPopover combobox a11y mismatch"
                b.value("document.querySelector('.cselect-trigger').click()")
                b.until("!!document.querySelector('.cselect-search')", "SelectPopover search box")
                b.value("""(() => {
                  const s = document.querySelector('.cselect-search');
                  s.value = 'proj-08'; s.dispatchEvent(new Event('input', {bubbles:true}));
                })()""")
                b.until("document.querySelectorAll('.cselect-item').length === 1", "SelectPopover filtered to 1")
                b.value("document.querySelector('.cselect-item').click()")
                assert b.value("document.querySelector('.cselect-trigger').getAttribute('data-selected-value') === 'proj-08'")

                # 5. Long output TOC & turn stepper
                b.value("Array.from(document.querySelectorAll('.th-row')).find(e => e.textContent.includes('数据分析')).click()")
                b.until("document.querySelectorAll('.msg-toc').length >= 1", "long message TOC")
                b.value("(() => { const tl = document.querySelector('.timeline'); tl.scrollTop = 10; tl.dispatchEvent(new Event('scroll')); })()")
                b.until("!!document.querySelector('.tl-turn-stepper')", "turn stepper")

                # 6. Settings diagnostics, quota reset & API billing
                b.value("document.querySelector('.foot-btn').click()")
                b.until("document.querySelectorAll('.diag-cell').length === 4 && document.querySelectorAll('.quota-reset').length >= 1 && document.querySelectorAll('.quota-extra').length >= 2", "settings diag, reset & billing")

                # 7. Mobile 390px & 320px zero horizontal overflow
                for w in (390, 320):
                    b.ask("Emulation.setDeviceMetricsOverride", width=w, height=844, deviceScaleFactor=2, mobile=True)
                    b.value("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                    assert not b.value("document.documentElement.scrollWidth > window.innerWidth"), f"overflow at {w}px"

                errs = b.value("__ux.errors")
                assert not errs, f"console errors: {errs}"
                print("console_ux_check: all 7 UX, a11y, quota, board, queue, long-output & mobile assertions passed")
            finally:
                b.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
