"""Built console, synthetic device and receipts. Pass Chrome and an output folder."""
import functools
import http.server
import json
import sys
import tempfile
import threading
from pathlib import Path

from console_followup_check import Browser, QuietStatic, ROOT, SCRIPT


DEVICE = SCRIPT + r"""
const original = fetch, scenario = location.search.slice(1);
window.sent = [];
window.reads = 0;
window.fetch = async (input, init) => {
  const u = new URL(input, location.href), op = init?.body && JSON.parse(init.body);
  if (op?.action === 'team_models') return Response.json({tools:{codex:[
    {id:'normal', label:'Normal', is_default:true, efforts:['low','high']},
    {id:'mini', label:'Mini', efforts:['low']},
  ]}});
  if (op?.action === 'git_status') {
    const files = (++reads === 1 ? ['a','b'] : ['a','b','c']).map(path => ({path, status:'M'}));
    return Response.json({is_repo:true, branch:'main', files});
  }
  if (u.pathname !== '/api/terminal') return original(input, init);
  if (init?.method === 'POST') {
    sent.push(op);
    if (window.rejectStart) return Response.json({error:'spawn codex ENOENT'}, {status:400});
    return Response.json({state:'done', terminal:op.dir === 'proj-02' ? '8'.repeat(32) : target.id});
  }
  if (u.searchParams.has('terminal')) return original(input, init);
  if (scenario === 'late' && window.pendingDevice && u.searchParams.has('rev')) {
    await new Promise(r => window.releaseDevice = r);
    const snapshot = pendingDevice;
    window.pendingDevice = null;
    return Response.json(snapshot);
  }
  const data = await (await original(input, init)).json();
  data.device.features.push('worktree', 'claude-team', 'codex-team');
  data.device.max_mode = scenario === 'late' ? 'read' : 'edit';
  if (scenario === 'late') {
    window.pendingDevice = {...data, rev:2};
    return Response.json({...data, device:{...data.device, tools:[], workspaces:[], features:[]}, terminals:[], sessions:[]});
  }
  return Response.json(data);
};
"""


def check(browser, origin, out):
    value, until = browser.value, browser.until

    def open_case(case):
        browser.open(origin + '/console/?' + case, "!!document.querySelector('.new-btn')", 'console',
                     width=1280, height=800, deviceScaleFactor=1, mobile=False)

    def press(selector, text='', index=0):
        node = f"[...document.querySelectorAll({json.dumps(selector)})].filter(e => e.innerText.includes({json.dumps(text)}))[{index}]"
        until(f'!!({node}) && !({node}).disabled', selector + text)
        value(f'({node}).click()')

    def fill(selector, text):
        value(f"(e=>{{e.value={json.dumps(text)};e.dispatchEvent(new Event('input',{{bubbles:true}}))}})(document.querySelector('{selector}'))")

    def new_form(team=False):
        press('.team-btn' if team else '.new-btn')
        until("!!document.querySelector('.quick-dispatch')", 'quick composer')
        press('.dispatch-more')
        until("!!document.querySelector('.new-page')", 'new form')

    open_case('late')
    new_form()
    until("!!window.releaseDevice", 'second device response pending')
    assert value("document.querySelector('.new-foot .primary').disabled && document.body.innerText.includes('未检测到 AI 工具')")
    value('releaseDevice()')
    until("!!document.querySelector('.new-box textarea')", 'default tool after discovery')
    assert value("[...document.querySelectorAll('.new-opts .seg button')].map(b=>b.disabled)") == [True, True, False]
    assert value("document.querySelector('.new-opts .on').innerText") == '只读'
    new_form(team=True)
    until("document.querySelectorAll('.team-row .chip.on').length===2", 'leader and member')
    browser.picture(out / 'late-team.png')

    open_case('form')
    new_form()
    assert value("document.querySelector('.new-opts .on').innerText") == '自动改文件'
    for index, name in [(0, 'proj-03'), (1, 'Codex'), (3, 'high'), (2, 'Mini')]:
        press('.new-page .cselect-trigger', index=index)
        press('.cselect-item', name)
    press('.new-opts button', '只读')
    press('.new-opts label.check')
    fill('.new-branch', 'test/branch')
    fill('.new-box textarea', '核对结算金额')
    value('window.rejectStart = true')
    press('.new-foot .primary')
    until("document.querySelector('.new-page .bad')?.innerText.includes('找不到 Codex')", 'installation error')
    assert not value("document.body.innerText.includes('ENOENT')")
    press('.new-back')
    new_form()
    until("document.querySelector('.new-opts')?.innerText.includes('Mini')", 'model restored')
    browser.picture(out / 'restored.png')
    value('window.rejectStart = false')
    press('.new-foot .primary')
    until("sent.length===2 && !document.querySelector('.new-page')", 'created')
    for op in value('sent'):
        assert [op[k] for k in ('dir','tool','model','mode','worktree','branch','text')] == [
            'proj-03', 'codex', 'mini', 'read', True, 'test/branch', '核对结算金额'], op
        assert 'effort' not in op, op
    new_form()
    for name in ('created', 'cancelled'):
        assert value("[document.querySelector('.new-box textarea').value, document.querySelector('.check input').checked]") == ['', False]
        browser.picture(out / (name + '.png'))
        if name == 'created':
            fill('.new-box textarea', '取消此草稿')
            press('.new-foot .quiet')
            new_form()

    open_case('changes')
    press('.th-row', '并行构建')
    press('.fc-row input')
    value("emit({t:'state',state:'idle',at:Date.now()})")
    until("document.querySelectorAll('.fc-row input').length===3", 'refreshed after turn')
    assert value("[...document.querySelectorAll('.fc-row input')].map(e=>e.checked)") == [False, True, True]
    browser.picture(out / 'changes.png')
    press('.insp-head button,[role=tab]', '旁白')
    for i in range(3):
        if i == 2:
            press('.th-row', '文档检查')
            until("document.querySelector('.insp-project').textContent==='proj-03'", 'new project')
        fill('.side-chat-form textarea', f'问题 {i}')
        press('.side-chat-form button')
        until(f"sent.length==={i+1} && !document.querySelector('.side-chat-form textarea').value", 'answer')
    assert value('sent.map(o=>[o.action,o.tool,o.dir,o.terminal,o.mode])') == [
        ['start','codex','proj-02',None,'read'], ['say',None,None,'8' * 32,None], ['start','agy','proj-03',None,'read']]
    print('device discovery, permissions, draft lifecycle, model change, changes and side chat passed')


def run_browser(script, test):
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(QuietStatic, directory=str(ROOT / 'web'))
    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = Browser(sys.argv[1], tmp)
        try:
            browser.ask('Page.addScriptToEvaluateOnNewDocument', source=script)
            test(browser, f'http://127.0.0.1:{server.server_port}', out)
        finally:
            browser.close()
            server.shutdown()


if __name__ == '__main__':
    run_browser(DEVICE, check)
