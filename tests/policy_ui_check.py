"""Exercise both front ends against local synthetic device snapshots and receipts."""
import time
from console_new_check import run_browser
from console_ux_check import FIXTURE

SCRIPT = FIXTURE + r"""
window.policy = {
  claude: {state:'ready',mode:'auto'}, codex: {state:'ready',mode:'auto'},
  opencode: {state:'signed_out',mode:'manual'}, agy: {state:'ready',mode:'off'},
  pi: {state:'missing',mode:'manual'}
};
window.requests = [];
const base = fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), op = init?.body && JSON.parse(init.body);
  if (url.pathname === '/api/terminal/stream') {
    const heartbeat = {terminal:terminals[1], chunks:[], after:3, device:{online:true, enabled:true}};
    return new Response(new ReadableStream({start(controller) {
      controller.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(heartbeat) + '\n\n'));
    }}), {headers:{'Content-Type':'text/event-stream'}});
  }
  if (op?.action === 'team_models') {
    requests.push(op);
    return Response.json({models:op.tool ? {[op.tool]:[{id:'test',label:'测试模型'}]} : {codex:[]}});
  }
  if (url.pathname === '/api/computer' && op?.action === 'settings_change') {
    requests.push(op);
    if (window.oldRelay) return Response.json({});
    policy[op.name.slice(5)].mode=op.value;
    return Response.json({tool_policy:policy});
  }
  const res = await base(input, init);
  if (url.pathname !== '/api/terminal') return res;
  const data = await res.json();
  if (url.searchParams.has('terminal')) {
    data.terminal = terminals[1];
    data.device = {online:true, enabled:true};
  } else {
    data.device.tools.push('opencode');
    data.device.features.push('chat-opencode','tool-policy');
    data.device.tool_policy=policy;
    const now = Date.now();
    data.device.quotas = [
      {tool:'claude', at:now, windows:[{name:'five_hour', used:100, resets:now/1000+600}]},
      {tool:'codex', at:now, windows:[{name:'weekly', used:99.4, resets:now/1000+600}]},
      {
      tool:'opencode', at:now-120000, windows:[
        {name:'five_hour', used:100, resets:Math.floor(now/1000)-60},
        {name:'weekly', used:99.99, resets:Math.floor(now/1000)+600},
      ],
    }];
  }
  return Response.json(data);
};
"""


def check(browser, origin, out):
    value, until = browser.value, browser.until

    def shot(page, selector):
        for w in [1280, 390, 320, 430, 1440]:
            browser.ask('Emulation.setDeviceMetricsOverride', width=w, height=844, mobile=w < 600, deviceScaleFactor=1)
            value(f"document.querySelector('{selector}').scrollIntoView({{block:'center',behavior:'instant'}})")
            time.sleep(.22)
            widths = value('[innerWidth,document.documentElement.clientWidth,document.documentElement.scrollWidth,document.body.scrollWidth]')
            print(page, widths, value('__ux.errors'), flush=True)
            assert widths == [w]*4 and not value('__ux.errors')
            assert not value("document.body.innerText.includes('undefined')")
            if w in (1280, 390):
                browser.picture(out / f'{page}-{w}.png')

    def console():
        browser.open(origin + '/console/', "!!document.querySelector('.th-row')", 'console',
                     width=1280, height=844, deviceScaleFactor=1, mobile=False)

    console()
    until("document.querySelector('.home-quota-strip')?.innerText.includes('建议改用 Codex')", 'visible quota fallback')
    assert value("document.querySelector('.home-quota-strip').innerText.includes('建议改用 Codex（剩余不足 1%）')"), 'fallback quota rounded up'
    value("document.querySelector('.foot-btn').click()")
    until("document.querySelectorAll('.settings-tool-policy select').length===5", 'policy settings')
    shot('console-settings', '.settings-tool-policy')
    select = '''document.querySelector('select[aria-label="OpenCode使用方式"]')'''
    value(f"(e=>{{e.value='auto';e.dispatchEvent(new Event('change',{{bubbles:true}}))}})({select})")
    until("policy.opencode.mode==='auto'", 'computer endpoint')
    value("policy.opencode.mode='off'; RemoteAiConsoleRefresh()")
    until(f"{select}.value==='off'", 'other client wins')
    value(f"oldRelay=true;(e=>{{e.value='auto';e.dispatchEvent(new Event('change',{{bubbles:true}}))}})({select})")
    until(f"{select}.value==='off' && document.body.innerText.includes('设置未保存')", 'old relay rollback')
    console()
    value("document.querySelector('.new-btn').click()")
    until("document.querySelectorAll('.new-page .cselect-trigger').length >= 2", 'new conversation')
    value("document.querySelectorAll('.new-page .cselect-trigger')[1].click()")
    until("document.querySelectorAll('.cselect-item').length===3", 'off hidden in new conversation')
    assert not value("requests.some(o=>o.tool)")
    value("[...document.querySelectorAll('.cselect-item')].find(b=>b.innerText.includes('OpenCode · 未登录 · 仅手动')).click()")
    until("requests.some(o=>o.tool==='opencode')", 'new manual catalog')
    value("[...document.querySelectorAll('.new-field .seg button')].find(b=>b.innerText.includes('多个')).click()")
    until("!!document.querySelector('.team-row .chip')", 'console team')
    assert value("[...document.querySelectorAll('.team-row .chip')].some(b=>b.innerText.includes('OpenCode · 未登录 · 仅手动') && !b.classList.contains('on'))")
    assert not value("[...document.querySelectorAll('.team-row .chip.on')].some(b=>b.innerText.includes('OpenCode'))")
    browser.open(origin+'/?project=proj-01', "!!document.querySelector('#launch button')", 'project')
    assert value("document.querySelector('#launch').innerText.includes('OpenCode · 未登录 · 仅手动') && !document.querySelector('#launch').innerText.includes('Antigravity')")
    browser.open(origin+'/?tab=tasks&new=1', "!!document.querySelector('#sheet-form .tools button')", 'phone new')
    assert not value("requests.some(o=>o.tool)")
    value("document.querySelector('.begin-params-toggle').click()")
    value("[...document.querySelectorAll('#sheet-form .tools button')].find(b=>b.innerText.includes('OpenCode · 未登录 · 仅手动')).click()")
    until("document.querySelector('.begin-params').innerText.includes('测试模型')", 'phone manual catalog')
    value("[...document.querySelectorAll('.begin-chip')].find(b=>b.innerText==='刷新模型').click()")
    until("requests.some(o=>o.tool==='opencode' && o.refresh)", 'phone new refresh')
    assert not value('__ux.errors')
    browser.open(origin+'/?tab=together&do=team', "!!document.querySelector('#team-goal')", 'phone team')
    assert not value("requests.some(o=>o.tool)")
    assert value("""[...document.querySelectorAll('dialog[open] .rs-chip')].some(b=>
                  b.innerText.includes('OpenCode · 未登录 · 仅手动 · 剩 <1%'))"""), 'team quota after reset'
    value("[...document.querySelectorAll('dialog[open] .rs-chip')].find(b=>b.innerText.includes('OpenCode · 未登录 · 仅手动') && b.getAttribute('aria-pressed')!=='true').click()")
    until("requests.some(o=>o.tool==='opencode')", 'phone team manual catalog')
    assert not value('__ux.errors')
    print('console and phone creation, team choices and project tools passed', flush=True)
    for name, tab in [('console', '.tsp-tool-tab'), ('phone', '.rs-agent-tab')]:
        if name == 'console':
            console()
            value("[...document.querySelectorAll('.th-row')].find(e=>e.innerText.includes('并行构建')).click()")
            until("!!document.querySelector('.tool-switch-btn')", 'switch')
            value("document.querySelector('.tool-switch-btn').click()")
        else:
            browser.open(origin + '/chat/?id=' + 'a'*30 + '02', "!!document.querySelector('#params-btn:not([hidden])')", name)
            value("document.querySelector('#params-btn').click()")
        until(f"document.querySelectorAll('{tab}').length===3", 'off hidden')
        if name == 'phone':
            assert value(f"""document.querySelector('{tab}[data-tool="opencode"]').innerText.includes('剩 <1%')""")
        assert not value("requests.some(o=>o.tool)")
        value(f'''document.querySelector('{tab}[data-tool="opencode"]').click()''')
        until("document.body.innerText.includes('测试模型') && document.body.innerText.includes('未登录') && document.body.innerText.includes('仅手动')", 'manual catalog')
        assert value("requests.filter(o=>o.tool==='opencode').length") == 1
        value("[...document.querySelectorAll('button')].find(b=>['刷新','刷新模型'].includes(b.innerText.trim()) && b.offsetWidth).click()")
        until("requests.some(o=>o.tool==='opencode' && o.refresh)", 'forced manual refresh')
        shot(name + '-switch', tab + '[data-tool="opencode"]')
    browser.open(origin+'/', '!!window.RemoteCliPage?.data', 'phone')
    value("RemoteCliPage.go('me',true)")
    until("document.querySelectorAll('.policy-row').length===5", 'phone settings')
    shot('phone-settings', '.policy-row:nth-child(3)')
    value("document.querySelector('.policy-row:nth-child(3) button').click()")
    until("policy.opencode.mode==='auto'", 'phone saved')


if __name__ == '__main__':
    run_browser(SCRIPT, check)
