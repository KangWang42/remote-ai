"""Exercise large histories, keyboard navigation and compact layouts against the built console."""
import functools
import http.server
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from readme_pictures import Browser


class Static(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


# Only the computer's network boundary is simulated. Keep these fixtures deterministic
# across midnight and let the app build its own ordering, search index and virtual rows.
FIXTURE = r"""
if (location.search === '?upgrade') localStorage.setItem('rcli-skin', 'night');
window.$ = s => document.querySelector(s);
window.$$ = s => Array.from(document.querySelectorAll(s));
window.enterText = (s, value) => {
  const input = $(s);
  input.focus();
  input.value = value;
  input.dispatchEvent(new Event('input', {bubbles: true}));
};
window.key = (key, opts = {}) => document.activeElement.dispatchEvent(
  new KeyboardEvent('keydown', {key, bubbles:true, cancelable:true, ...opts}));
window.hit = (s, opts = {}) => $(s).dispatchEvent(
  new MouseEvent('click', {bubbles:true, cancelable:true, ...opts}));
window.settled = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))));
window.inside = (selector, container) => {
  const box = $(selector)?.getBoundingClientRect(), area = $(container)?.getBoundingClientRect();
  return !!box && !!area && box.height > 0 && box.top >= area.top-1 && box.bottom <= area.bottom+1;
};
window.errors = [];
addEventListener('error', e => errors.push(e.message));
addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
window.mock = {login:0, revision:0, reads:0, fails:true, online:true, features:['chat','work','chains']};
const projects = Array.from({length:20}, (_, i) => `project-${i}`);
const start = new Date().setHours(0,0,0,0);
const sessions = Array.from({length:5000}, (_, i) => ({
  id:`id${i}`, title:`检索任务 ${i} · 消息同步与性能验证` + (i === 0 ? '长标题'.repeat(20) : ''),
  tool:i%2?'claude':'codex', dir:projects[i%20], folder:`C:/Work/${projects[i%20]}`,
  last:`第 ${i} 段模拟消息 Preview-${i}`, updated:i === 0 ? start-86400000 : start+5000-i, pinned:i===0
}));
const messages = Array.from({length:3000}, (_, i) => ({
  id:`m${i}`, role:['user','tool','assistant'][i%3],
  text:`记录 #${i}# ` + (i%3===2 ? '这是带有 **重点** 的多行回答。\n\n'.repeat(1+i%7) : '检验上下文'),
  detail:`步骤 ${i}`, result:`输出 #${i}#`
}));
const original = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), path = url.pathname;
  if (!path.startsWith('/api/')) return original(input, init);
  const action = init?.body ? JSON.parse(init.body).action : '';
  if (path === '/api/session') return Response.json({signed_in:false});
  if (path === '/api/login') {
    mock.login++;
    return new Promise(resolve => {mock.unlock = () => resolve(Response.json({ok:true}))});
  }
  if (path === '/api/terminal') {
    if (url.searchParams.has('rev')) return new Promise((resolve, reject) => {
      init.signal.addEventListener('abort', () => reject(new DOMException('cancel','AbortError')), {once:true});
    });
    return Response.json({rev:++mock.revision, device:{online:mock.online, enabled:true, tools:['claude','codex'],
      workspaces:projects, features:mock.features, environment_id:mock.env || 'test'}, terminals:[], sessions});
  }
  if (path === '/api/work' && action === 'schedules') {
    if (mock.hold) return new Promise(resolve => {
      mock.release = () => resolve(Response.json({schedules:[]}));
    });
    if (mock.fails) return Response.json({error:'网络中断'}, {status:503});
    return Response.json({schedules:[{id:'demo',session:'id0',title:'每小时检查',tool:'codex',
      on:true,kind:'every',minutes:60,text:'运行自动检查',next:Date.now()+600000}]});
  }
  if (path === '/api/work' && action === 'chains') return Response.json({chains:[]});
  if (path === '/api/git' && action === 'git_branches') {
    const current = 'feature/'+'long-branch-'.repeat(10);
    return Response.json({current, branches:[{name:current, current:true, head:'main'}, {name:'main'}]});
  }
  if (path === '/api/conversation') {
    mock.reads++;
    return Response.json({messages});
  }
  return Response.json({});
};
"""


def exercise(browser, output):
    run, wait = browser.value, browser.until

    def verify(condition):
        assert run(condition), (condition, run("[errors, document.activeElement?.className, document.body.innerText.slice(0,400)]"))

    def capture(name):
        run("settled()")
        verify("document.documentElement.scrollWidth <= innerWidth")
        if output:
            browser.picture(output / (name + ".png"))

    def resize(width, height):
        browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 720)
        run("settled()")

    def tap(selector):
        point = run(f"""(() => {{
            const target = $({selector!r}), box = target.getBoundingClientRect();
            const x = box.left + box.width/2, y = box.top + box.height/2;
            return target.contains(document.elementFromPoint(x,y)) && {{x,y}};
        }})()""")
        assert point, f"unreachable touch target {selector}"
        browser.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
        browser.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        run("settled()")

    run("enterText('.login input','test'); settled()")
    run("$('.login').requestSubmit(); $('.login').requestSubmit(); settled()")
    verify("mock.login === 1 && $('.login button').disabled && $('.login input').readOnly")
    run("mock.unlock()")
    wait("!!$('.home-error')", "the failed schedule must not hide the other tasks")
    verify("$$('.hub-name').length===2 && $$('.kpi-val')[3].textContent==='4999'")
    run("mock.fails=false; $('.home-error button').click()")
    wait("!$('.home-error') && $$('.hub-num')[0]?.textContent==='1'", "retry updates only the current view")
    capture("overview")
    verify("!$('link[href*=\"themes/pixel.css\"]')")
    run("$('.side-foot button').click(); settled()")
    run("$('.skin[data-choice=pixel]').click(); settled()")
    wait("getComputedStyle($('.nav-item'),'::before').backgroundImage.includes('station-icons')", "pixel navigation")
    verify("localStorage.getItem('rcli-skin')==='pixel' && $('.skin.on').dataset.choice==='pixel'")
    run("document.fonts.ready.then(()=>true)")
    capture("pixel-settings")
    run("$('.dlg-head button').click(); settled()")
    for width in (320, 390, 430, 1440):
        resize(width, 900 if width == 1440 else 844)
        if width < 500:
            run("$('.side-nav button').click(); settled()")
        verify("$('.home-inner').getBoundingClientRect().width > 0")
        verify(f"innerWidth==={width} && document.documentElement.clientWidth===innerWidth")
        verify("$('.home-inner').scrollWidth <= $('.home-inner').clientWidth")
        verify("$('.home-kpi-strip').scrollWidth <= $('.home-kpi-strip').clientWidth")
        capture(f"pixel-overview-{width}")
    verify("document.fonts.check('18px Valley') && getComputedStyle($('.home h1')).fontFamily.includes('Valley')")
    run("$('.hub-name').click()")
    wait("$('.auto-card')?.innerText.includes('每小时检查')", "loaded schedule")
    run("mock.online=false; RemoteAiConsoleRefresh()")
    wait("!!$('.home-offline')", "offline state")
    verify("$('.auto-card').innerText.includes('待同步') && $$('.auto-card-acts button:disabled').length===3")
    run("mock.online=true; mock.fails=true; RemoteAiConsoleRefresh()")
    wait("!!$('.home-error')", "failed reconnect")
    verify("$('.home-error').innerText.includes('上次') && !!$('.auto-card')")
    run("mock.hold=true; $('.home-error button').click()")
    wait("!!mock.release", "pending request")
    run("mock.hold=false; mock.fails=false; mock.features=['chat','chains']; RemoteAiConsoleRefresh()")
    wait("!document.body.innerText.includes('定时任务') && !$('.auto-card')", "removed feature")
    run("mock.features.push('work'); RemoteAiConsoleRefresh()")
    wait("$$('.hub-name').length===2 || $$('.task-tab').length===3", "work restored")
    run("$$('.hub-name,.task-tab').find(b=>b.textContent==='定时任务').click()")
    wait("!!$('.auto-card')", "updated schedule")
    run("mock.release(); settled()")
    verify("!!$('.auto-card') && !$('.home-error')")
    run("$('.task-tab').click(); settled()")
    print("Login, pinned dates, partial failure, retry, recovery and stale responses passed", flush=True)

    run("enterText('.side-search','检索任务'); settled()")
    verify("$('.side-results').innerText.includes('5000') && $$('.search-scroll .th-row').length < 30")
    run("key('Enter',{isComposing:true}); key('ArrowDown'); settled()")
    verify("!!$('.home') && document.activeElement.closest('[data-index]')?.dataset.index==='0'")
    run("hit('[data-index=\"0\"] .th-row',{ctrlKey:true}); settled()")
    verify("$('.side-batch-head').innerText.includes('已选 1 项')")
    run("key('End'); settled()")
    wait("document.activeElement.closest('[data-index]')?.dataset.index==='4999'", "jump to final search result")
    verify("inside('[data-index=\"4999\"] .th-row','.search-scroll')")
    run("hit('[data-index=\"4999\"] .th-row',{shiftKey:true}); settled()")
    verify("$('.side-batch-head').innerText.includes('5000') && $('.batch-pick-pill').innerText==='取消全选'")
    capture("select-all")
    run("key('Escape'); settled()")
    verify("document.activeElement === $('.side-search') && !!$('.side-batch')")
    run("$('.side-batch-head button').click(); $('.search-scroll').scrollTop=150000; settled()")
    wait("!!$('[data-index=\"2500\"]')", "virtual list tracks a pointer scroll")
    run("enterText('.side-search','project-19 CLAUDE Preview-4999'); settled()")
    verify("$$('.search-scroll .th-row').length===1 && $('.search-scroll').innerText.includes('4999')")
    run("enterText('.side-search','not-a-match'); settled()")
    verify("!!$('.side-empty') && !$('.search-scroll .th-row')")
    run("key('Escape'); key('k',{ctrlKey:true,isComposing:true}); settled()")
    verify("!$('.palette') && !!$('.proj')")
    run("key('k',{ctrlKey:true}); settled()")
    verify("document.activeElement === $('.palette input')")
    run("enterText('.palette input','检索任务'); settled()")
    run("key('PageDown'); settled()")
    verify("$$('.palette [role=option]').length===30 && $('.palette input').getAttribute('aria-activedescendant')==='command-8'")
    run("key('Tab'); key('Enter',{isComposing:true}); settled()")
    verify("document.activeElement === $('.palette input')")
    run("key('Escape'); settled()")
    verify("document.activeElement === $('.side-search')")
    print("Virtual search, 5,000-item range, IME and keyboard focus passed", flush=True)

    run("$('.browse-all').click(); settled()")
    verify("$$('.home-card').length===12")
    run("$('.home .grid-pager [aria-label=末页]').click(); settled()")
    verify("$$('.home-card').length===8 && $$('.hc-title').at(-1).innerText.includes('4999')")
    run("$('.home .grid-pager [aria-label=首页]').click(); $('.proj .th-more').click(); settled()")
    verify("$$('.proj .side-page .th-row').length===12")
    run("$('.proj .grid-pager [aria-label=末页]').click(); settled()")
    verify("$$('.proj .side-page .th-row').length===10")
    run("$$('.view-switch button')[1].click(); settled()")
    run("$('.status-shelf .th-more').click(); settled()")
    verify("$$('.status-shelf .side-page .th-row').length===12")
    run("$('.status-shelf .grid-pager [aria-label=末页]').click(); settled()")
    verify("$('.status-shelf .side-page').innerText.includes('4999')")
    capture("history")
    print("Full history, project and status pagination passed", flush=True)

    run("$('.home-card').click()")
    wait("!!$('[data-msg-idx=\"2999\"]') && !!$('.branch')", "end of long transcript")
    verify("$$('.tl-item').length<70 && $$('.tl-tick').length===40")
    run("key('f',{ctrlKey:true}); settled()")
    verify("document.activeElement === $('.find-bar input')")
    run("enterText('.find-bar input','#1500#')")
    wait("inside('.is-search-hit','.timeline')", "visible search hit in the middle")
    verify("$('.is-search-hit').dataset.msgIdx==='1500' && $$('.tl-item').length<70")
    capture("middle")
    run("enterText('.find-bar input','#0#')")
    wait("inside('.is-search-hit','.timeline') && $('.is-search-hit').dataset.msgIdx==='0'", "first search hit")
    run("key('Escape'); settled()")
    verify("!$('.find-bar') && !!$('.jump-bottom-pill')")
    run("$('.head-actions [title^=切换活动]').click(); settled()")
    verify("!$('.tool-card')")
    run("key('f',{ctrlKey:true}); settled()")
    run("enterText('.find-bar input','输出 #1501#')")
    wait("inside('.is-search-hit','.timeline')", "search across hidden tools")
    verify("$('.is-search-hit .tool-card-out:not(.is-command)')?.innerText==='输出 #1501#'")
    verify("!$('.jump-bottom-pill')?.innerText.includes('新消息')")
    run("key('Escape'); settled()")
    verify("!$('.tool-card') && inside('[data-msg-idx=\"1000\"]','.timeline')")
    run("$('.jump-bottom-pill').click()")
    wait("!!$('.timeline') && $('.timeline').scrollHeight-$('.timeline').scrollTop-$('.timeline').clientHeight < 2", "jump to bottom")
    run("$('.outline-wrap > button').click(); settled()")
    verify("$$('.outline-item').length===12")
    run("$('.outline-pop [aria-label=末页]').click(); settled()")
    verify("$$('.outline-idx').at(-1).innerText==='1000'")
    run("$('.outline-item').click(); settled()")
    verify("!$('.outline-pop') && document.activeElement === $('.outline-wrap > button')")
    print("3,000-message timeline, filtered search, minimap and outline passed", flush=True)

    run("""const selection = getSelection();
    const selected = $('[data-msg-idx="1992"] .msg-bubble');
    selection.selectAllChildren(selected); window.selectedText = selection.toString(); settled()""")
    verify("!!selectedText && !!$('.tl-minimap.is-passthrough')")
    run("$('.timeline').scrollTop=0; settled()")
    wait("!!$('[data-msg-idx=\"0\"]')", "scroll to top with selection")
    retained = run("[getSelection().toString() === selectedText, $$('.tl-item').length]")
    assert retained[0] and retained[1] < 70, retained
    run("getSelection().removeAllRanges(); settled()")
    verify("!$('[data-msg-idx=\"1992\"]')")
    print("Selection retained without rendering intervening messages", flush=True)

    browser.ask("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    for width in (1024, 720, 430, 390, 320):
        resize(width, 740)
        verify("$('.thread').getClientRects().length>0 && $('.timeline').clientHeight>220")
        verify("$$('.head-actions button').filter(b=>b.offsetWidth).every(b=>b.getBoundingClientRect().right<=innerWidth+1)")
        capture(f"thread-{width}")
        if width <= 430:
            verify("$('.tools-toggle').getAttribute('aria-expanded')==='false' && !$('.head-actions').offsetHeight && $('.thread-head').offsetHeight<=60")
            tap(".tools-toggle")
            verify("$('.head-actions').offsetHeight && $('.tools-toggle').getAttribute('aria-expanded')==='true'")
            verify("$$('.head-actions button').filter(b=>b.offsetWidth).every(b=>b.getBoundingClientRect().right<=innerWidth+1)")
        run("$('.head-actions [aria-label=变更与文件]').focus(); document.activeElement.click(); settled()")
        verify("$('.as-drawer')?.contains(document.activeElement)")
        run("key('f',{ctrlKey:true}); key('k',{ctrlKey:true}); settled()")
        verify("!$('.find-bar') && !$('.palette')")
        if width == 390:
            capture("files")
        run("key('Escape'); settled()")
        verify("!$('.as-drawer') && document.activeElement === $('.head-actions [aria-label=变更与文件]')")
        if 320 < width <= 430:
            tap(".tools-toggle")
    verify("$('.head-meta > button').offsetWidth>=56 && $('.thread-head').offsetHeight<=134")
    run("RemoteCliPaint('night'); settled()")
    verify("getComputedStyle($('.nav-item'),'::before').backgroundImage==='none'")
    verify("document.documentElement.dataset.theme==='dark' && !$('.tl-minimap').offsetHeight")
    tap(".branch .chip")
    wait("!!$('.branch-pop .pop-item')", "branch selector on touch")
    verify("$('.branch-pop').getBoundingClientRect().right<=innerWidth && $('.branch-pop .on').title.length>100")
    capture("branch-night")
    tap(".outline-wrap > button")
    verify("!$('.branch-pop') && inside('.outline-pop','.thread')")
    tap(".outline-pop [aria-label=末页]")
    verify("$$('.outline-idx').at(-1).innerText==='1000'")
    capture("outline-night")
    tap(".outline-item")
    verify("!$('.outline-pop')")
    resize(390, 400)
    verify("$('.timeline').clientHeight>=110 && inside('.composer-box','.thread')")
    capture("short-night")
    run("RemoteCliPaint('paper'); settled()")
    resize(320, 740)
    tap(".back-to-list")
    capture("list-320")
    verify("$('.side-filters').scrollWidth <= $('.side-filters').clientWidth && $('.side-nav').scrollWidth <= innerWidth")
    resize(390, 400)
    verify("$('.side-scroll').clientHeight >= 90")
    resize(320, 740)
    run("$('.side-nav button').click(); settled()")
    verify("$('main.home h1')?.innerText.trim()==='工作台' && $('main.home h1').getClientRects().length>0")
    capture("home-320")
    verify("$('.home-kpi-strip').scrollWidth <= $('.home-kpi-strip').clientWidth")
    verify("!errors.length")
    print("Compact desktop, 720, 430, 390, 320 px, modal shortcuts, dark theme and touch navigation passed")


def main():
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(Static, directory=str(ROOT / "web"))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, \
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = Browser(sys.argv[1], folder)
        try:
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
            origin = f"http://127.0.0.1:{server.server_port}"
            for query, skin in (("?upgrade", "pixel"), ("", "paper")):
                browser.open(origin + "/console/" + query, f"location.search==='{query}' && !!$('.login input') && document.documentElement.dataset.skin==='{skin}'",
                             f"expected {skin} on startup", width=1440, height=900, deviceScaleFactor=1, mobile=False)
                assert browser.value("localStorage.getItem('rcli-skin')") == skin
                if skin == "pixel":
                    browser.value("localStorage.setItem('rcli-skin','paper')")
            exercise(browser, output)
        except Exception:
            if output:
                browser.picture(output / "failure.png")
            raise
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    main()
