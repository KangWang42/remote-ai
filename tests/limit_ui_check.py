"""User-visible recovery states, actions and capability gating, using only synthetic device data."""
import time
from console_new_check import run_browser
from policy_ui_check import SCRIPT as POLICY

SCRIPT = POLICY.replace("chunks:[], after:3", "chunks:chatChunks, after:3").replace(
    "device:{online:true, enabled:true}", "device:{online:true, enabled:true,tool_policy:livePolicy}") + r"""
const trial = new URLSearchParams(location.search).get('case') || 'paused';
const livePolicy = trial==='policy' ? {...policy,codex:{mode:'off',state:'ready'}} : policy;
const paused = terminals[1];
const reset = new Date(); reset.setDate(reset.getDate()+1); reset.setHours(14,30,0,0);
Object.assign(paused,{tool:'claude',title:'结算页金额校验',status:'idle',phase:'idle',outcome:'failed',empty:false,
  said:'已修复金额计算，剩余测试待运行。',limit:{tool:'claude',state:trial,run:'c'.repeat(32),resets:reset.getTime()/1000,
  target:'codex',suggest:'codex',remaining:82,auto:false,error:trial==='failed'?'启动失败':''}});
if(trial==='unknown') Object.assign(paused.limit, {state:'paused',suggest:'',resets:0});
if(trial==='offline'||trial==='policy') paused.limit.state='paused';
if(trial==='team') Object.assign(paused,{team:'f'.repeat(24),limit:{...paused.limit,state:'paused'}});
chatChunks[0].data=JSON.stringify({t:'item',kind:'user',id:'u1',text:'修复结算页的金额计算，补上测试。'})+'\n';
chatChunks[1].data=JSON.stringify({t:'item',kind:'text',id:'a1',text:paused.said})+'\n';
chatChunks[2].data=JSON.stringify({t:'state',state:'idle',at:now})+'\n';
const originalPolicyFetch=fetch;
window.fetch=async(input,init)=>{
 const u=new URL(input,location.href),op=init?.body&&JSON.parse(init.body);
 if(op?.action==='limit'||op?.action==='stop'){requests.push(op);return Response.json({state:'done',error:''})}
 if(op?.name==='limit_auto'||op?.name==='auto_approve'){requests.push(op);return Response.json({[op.name]:op.value})}
 const res=await originalPolicyFetch(input,init);
 if(u.pathname!=='/api/terminal'||u.searchParams.has('terminal')) return res;
 const data=await res.json();
 if(trial==='offline') data.device.online=false;
 if(trial!=='legacy') data.device.features.push('limit-handover','auto-approve');
 data.device.limit_auto=false;
 data.device.quotas=[{tool:'claude',windows:[{name:'five_hour',used:100,resets:paused.limit.resets}]},{tool:'codex',windows:[{name:'five_hour',used:18,resets:paused.limit.resets}]}];
 return Response.json(data);
};
"""


def check(browser, origin, out):
    value, until = browser.value, browser.until
    failures = []
    for phone in (False, True):
        name = 'phone' if phone else 'console'
        for case in ('policy' if phone else 'offline', 'paused', 'waiting', 'switching', 'failed', 'unknown', 'legacy', 'team'):
            if phone:
                browser.open(origin + '/chat/?id=' + 'a'*30 + '02&case=' + case,
                             "!!document.querySelector('#params-btn:not([hidden])')", name)
            else:
                browser.open(origin + '/console/?case=' + case, "!!document.querySelector('.th-row')", name,
                             width=1280, height=844, deviceScaleFactor=1, mobile=False)
                value("[...document.querySelectorAll('.th-row')].find(e=>e.innerText.includes('结算页金额')).click()")
                until("!!document.querySelector('.tool-switch-btn')", 'open chat')
            if case in ('legacy', 'team'):
                time.sleep(.25)
                assert not value("document.querySelector('[data-limit]')?.offsetWidth")
                continue
            until("!!document.querySelector('[data-limit]')?.offsetWidth", name + ' quota bar ' + case)
            text = value("document.querySelector('[data-limit]').innerText")
            print(name, case, text.replace('\n', ' '), flush=True)
            assert 'undefined' not in text and 'limit_' not in text
            if case in ('offline', 'policy'):
                until("document.body.innerText.includes('已修复金额计算')", 'received current snapshot')
                if case == 'policy' and value("!!document.querySelector('[data-choice=switch]')"):
                    failures.append('phone offers disabled tool')
                if case == 'offline' and value("!!document.querySelector('[data-limit] button:enabled')"):
                    failures.append('console actions enabled offline')
                continue
            if case == 'unknown':
                assert '重置时间未知' in text and '重置后继续' not in text and '交给 Codex' not in text
                continue
            assert {'paused': '交给 Codex', 'waiting': '14:30 自动继续', 'switching': '正在交给 Codex',
                    'failed': '已回到 Claude'}[case] in text
            until("document.body.innerText.includes('已修复金额计算')", 'rendered messages')
            for width in (390, 1280):
                browser.ask('Emulation.setDeviceMetricsOverride', width=width, height=844, mobile=width < 600, deviceScaleFactor=1)
                time.sleep(.24)
                assert value('document.documentElement.scrollWidth===innerWidth') and not value('__ux.errors')
                assert value("[...document.querySelectorAll('[data-limit], [data-limit] button')].every(e=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth+1&&r.top>=0&&r.bottom<=innerHeight})")
                if not phone and width == 1280 and case == 'paused':
                    print(value("[...document.querySelectorAll('[data-limit], [data-limit]>*')].map(b=>[b.offsetWidth,b.offsetTop,b.offsetHeight])"))
                    assert value("(()=>{const r=document.createRange();r.selectNodeContents(document.querySelector('[data-limit] strong'));return r.getClientRects().length===1})()"), 'title split'
                    assert value("new Set([...document.querySelectorAll('[data-limit] button')].map(b=>b.offsetTop)).size===1"), 'wrapped actions'
                browser.picture(out / f'{name}-{case}-{width}.png')
            if case == 'switching':
                assert value("document.querySelectorAll('[data-limit] button').length===1")
                value("document.querySelector('[data-choice=stop]').click()")
                until("requests.some(o=>o.action==='stop'&&o.run==='c'.repeat(32)&&o.terminal==='a'.repeat(30)+'02')", 'stop transfer')
                continue
            if case == 'failed':
                value("document.querySelector('[data-choice=other]').click()")
                tab = '.rs-agent-tab' if phone else '.tsp-tool-tab'
                until(f'''!!document.querySelector('{tab}[data-tool="codex"]')''', 'existing switch panel')
                value(f'''document.querySelector('{tab}[data-tool="codex"]').click()''')
                until("[...document.querySelectorAll('button')].some(b=>b.offsetWidth && b.innerText.includes('工具默认'))", 'default model')
                value("[...document.querySelectorAll('button')].find(b=>b.offsetWidth && b.innerText.includes('工具默认')).click()")
            else:
                if case == 'paused':
                    value("document.querySelector('[data-choice=wait]').click()")
                    until("requests.some(o=>o.action==='limit'&&o.choice==='wait') && !document.querySelector('[data-choice=switch]').disabled", 'wait until reset')
                    value('requests.length=0')
                choice = 'cancel' if case == 'waiting' else 'switch'
                value(f"document.querySelector('[data-choice={choice}]').click()")
            until("requests.some(o=>o.action==='limit')", 'limit command')
            op = value("requests.find(o=>o.action==='limit')")
            assert op['choice'] == ('cancel' if case == 'waiting' else 'switch') and op['run'] == 'c'*32, op
            assert 'mode' not in op and op['terminal'] == 'a'*30 + '02'
        if phone:
            browser.open(origin+'/', '!!window.RemoteCliPage?.data', 'phone')
            value("RemoteCliPage.go('me',true)")
            select = "document.querySelector('[aria-label=额度用尽自动转交] button:last-child').click()"
        else:
            value("document.querySelector('.foot-btn').click()")
            select = "document.querySelector('[aria-label=额度用尽自动转交]').click()"
        until("!!document.querySelector('[aria-label=额度用尽自动转交]')", 'auto setting')
        value("document.querySelector('[aria-label=额度用尽自动转交]').scrollIntoView({block:'center'})")
        time.sleep(.25)
        browser.picture(out / f'{name}-setting.png')
        value(select)
        until("requests.some(o=>o.name==='limit_auto'&&o.value===true)", 'turn on')
        value(select.replace('额度用尽自动转交', '权限确认自动同意'))
        until("requests.some(o=>o.name==='auto_approve'&&o.value===true)", 'permission requests answered by themselves')
        assert not value('__ux.errors')
    assert not failures, failures


if __name__ == '__main__':
    run_browser(SCRIPT, check)
