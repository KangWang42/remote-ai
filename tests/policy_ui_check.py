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
window.snapshots = 0;
window.saves = {};
const scenario = new URLSearchParams(location.search).get('case');
if (scenario === 'off') {
  terminals[1].tool = 'agy';
  terminals[1].status = terminals[1].phase = 'idle';
  policy.claude.mode = policy.codex.mode = 'off';
}
window.review = {id:'f'.repeat(32), mode:'review', state:'paused', dir:'proj-01', goal:'审查',
  tools:['claude','codex'], members:{}, log:[], awaited:[], round:1, rounds:1};
const base = fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), op = init?.body && JSON.parse(init.body);
  if (url.pathname === '/api/terminal/stream') {
    const heartbeat = {terminal:terminals[1], chunks:[], after:3, device:{online:true, enabled:true}};
    return new Response(new ReadableStream({start(controller) {
      controller.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(heartbeat) + '\n\n'));
    }}), {headers:{'Content-Type':'text/event-stream'}});
  }
  if (op?.action === 'teams') return Response.json({teams: scenario==='swap' ? [review] : []});
  if (op?.action === 'team_models') {
    requests.push(op);
    return Response.json({models:op.tool ? {[op.tool]:[{id:'test',label:'测试模型'}]} : {codex:[]}});
  }
  if (url.pathname === '/api/computer' && op?.action === 'settings_change') {
    requests.push(op);
    if (window.hold) return new Promise(resolve => {
      const name = op.name.slice(5);
      saves[name] = ok => resolve(Response.json(ok ? {tool_policy:{[name]:{mode:op.value}}} : {}));
    });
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
    snapshots++;
    if (scenario==='off') {
      data.device.tools=['opencode'];
      data.device.features=data.device.features.filter(f=>f!=='chat-agy');
    }
    if (scenario==='swap' || scenario==='roster') {
      data.device.tools=['claude','opencode','codex'];
      data.device.features.push('teams-v2','teams-roster','claude-team','codex-team','opencode-team');
    }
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

    regressions(browser, origin)
    console()
    until("document.querySelector('.home-quota-strip')?.innerText.includes('建议改用 Codex')", 'visible quota fallback')
    assert value("document.querySelector('.home-quota-strip').innerText.includes('不足 1%')"), 'fallback quota rounded up'
    value("document.querySelector('.foot-btn').click()")
    until("document.querySelectorAll('.settings-tool-policy select').length===5", 'policy settings')
    shot('console-settings', '.settings-tool-policy')
    select = '''document.querySelector('select[aria-label="OpenCode使用方式"]')'''
    value(f"(e=>{{e.value='auto';e.dispatchEvent(new Event('change',{{bubbles:true}}))}})({select})")
    until("policy.opencode.mode==='auto'", 'computer endpoint')
    until("snapshots>1", 'successful change refreshes the snapshot')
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


def regressions(browser, origin):
    value, until = browser.value, browser.until
    failures = []

    def expect(code, label):
        if not value(code):
            failures.append(label)

    browser.open(origin+'/console/', "!!document.querySelector('.foot-btn')", 'console')
    value("document.querySelector('.foot-btn').click()")
    until("document.querySelectorAll('.settings-tool-policy select').length===5", 'settings')
    value("""window.hold=true;window.picks=()=>document.querySelectorAll('.settings-tool-policy select');
          for (let i of [0,1]) {let el=picks()[i];el.value='manual';el.dispatchEvent(new Event('change',{bubbles:true}))}""")
    until("saves.claude && !!saves.codex", 'two independent pending changes')
    expect("picks()[0].disabled && picks()[1].disabled && !picks()[2].disabled", 'only pending tools disabled')
    value("window.before=snapshots;RemoteAiConsoleRefresh()")
    until("snapshots>before", 'stale snapshot')
    time.sleep(.25)
    expect("picks()[0].value==='manual' && picks()[1].value==='manual'", 'pending modes survive stale snapshot')
    value("window.before=snapshots;saves.claude(true)")
    time.sleep(.4)
    expect("snapshots>before && !picks()[0].disabled", 'refresh after success')
    value("saves.codex(false)")
    until("document.body.innerText.includes('设置未保存')", 'save failure')
    expect("picks()[0].value==='manual' && picks()[1].value==='auto' && !picks()[1].disabled", 'rollback only failed save')
    value("policy.claude.mode='manual';window.before=snapshots;RemoteAiConsoleRefresh()")
    until('snapshots>before', 'acknowledging snapshot')
    time.sleep(.25)
    value("policy.claude.mode='off';RemoteAiConsoleRefresh()")
    until("picks()[0].value==='off'", 'new external value')

    browser.open(origin+'/console/?case=off', "!!document.querySelector('.th-row')", 'disabled source')
    value("[...document.querySelectorAll('.th-row')].find(e=>e.innerText.includes('并行构建')).click()")
    until("!!document.querySelector('.composer')", 'opened existing chat')
    expect("!!document.querySelector('.tool-switch-btn')", 'disabled chat retains switch')
    value("document.querySelector('.tool-switch-btn')?.click()")
    time.sleep(.4)
    expect("!!document.querySelector('.tsp-row[data-model=test]')", 'console fallback reads manual models')
    browser.open(origin+'/chat/?case=off&id='+'a'*30+'02', "!!document.querySelector('#params-btn:not([hidden])')", 'phone chat')
    value("document.querySelector('#params-btn').click()")
    until("!!document.querySelector('dialog[open] .rs-row')", 'phone switch')
    time.sleep(.4)
    expect("document.querySelector('dialog[open]').innerText.includes('测试模型')", 'phone fallback reads manual models')
    expect("!!document.querySelector('dialog[open] .rs-label button.rs-chip')", 'styled refresh beside title')
    browser.open(origin+'/?tab=me', "!!window.RemoteCliPage?.data", 'settings page')
    value("RemoteCliPage.go('me',true)")
    until("!!document.querySelector('.policy-row + .policy-row')", 'rows')
    expect("(e=>getComputedStyle(e,'::before').left===getComputedStyle(e).paddingLeft)(document.querySelector('.policy-row + .policy-row'))", 'divider aligned with text')

    browser.open(origin+'/?tab=together&do=team&case=roster', "!!document.querySelector('#new-more')", 'new task')
    value("document.querySelector('#new-more').click()")
    until("!!document.querySelector('#add-team')", 'more choices')
    value("document.querySelector('#add-team').click()")
    until("!!document.querySelector('#team-goal')", 'team form')
    for label in ('分工协作', '指定成员'):
        value(f"[...document.querySelectorAll('dialog[open] button')].find(e=>e.innerText.trim()==='{label}').click()")
    for _ in range(2):
        value("document.querySelector('#team-roster-add').click()")
    time.sleep(.4)
    expect("requests.some(r=>r.tool==='opencode')", 'read manual model for added member')
    browser.open(origin+'/?tab=together&case=swap', "!!window.RemoteCliPage?.data", 'team detail')
    value('RemoteTeams.show(review)')
    until("!!document.querySelector('#team-menu')", 'team menu')
    value("document.querySelector('#team-menu').click();document.querySelector('#team-swap').click()")
    until("!!document.querySelector('#team-swap-model')", 'swap tool')
    time.sleep(.4)
    expect("document.querySelector('#team-swap-model').innerText.includes('测试模型')", 'read preselected manual swap models')
    assert not failures, failures


if __name__ == '__main__':
    run_browser(SCRIPT, check)
