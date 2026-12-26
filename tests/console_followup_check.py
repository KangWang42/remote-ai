"""Exercise the built console with a busy conversation and controlled terminal receipts."""
import functools
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

from console_ux_check import Browser, FIXTURE, QuietStatic, ROOT


class RestartHandler(QuietStatic):
    def handle_one_request(self):
        try:
            super().handle_one_request()
        except ConnectionResetError:
            # Closing Chromium for the cold-start test can drop a speculative socket before its first GET.
            if hasattr(self, "raw_requestline"):
                raise
            self.close_connection = True


SCRIPT = FIXTURE + r"""
const fetchFixture = window.fetch;
const target = terminals[1];
target.seq = 3;
terminals.push({...target, id:'c'.repeat(32), parent:target.id, task:'c0ffee01', title:'核对条文',
  session:'00000000-0000-4000-8000-000000000099', tool:'agy', phase:'busy', status:'busy'});
if (location.search.startsWith('?replacement')) target.id = 'b'.repeat(32);
if (location.search.includes('external')) sessions.push({
  id:target.session, tool:target.tool, title:target.title, dir:target.dir, live:false, updated:now,
  queued:[{id:'f'.repeat(32), text:'原会话消息预览…', state:'queued', at:now-5000}],
});
window.ops = [];
window.externalOps = [];
window.failStop = false;
window.holdStop = false;
window.holdSay = false;
window.failSay = false;
window.emit = event => {
  chatChunks.push({seq: chatChunks.length + 1, data: JSON.stringify(event) + '\n'});
  window.wake?.();
};
window.fetch = async (input, init) => {
  const url = new URL(input, location.href);
  if (url.pathname === '/api/conversation' && init?.method === 'POST') {
    const op = JSON.parse(init.body);
    if (op.action === 'withdraw') {
      externalOps.push(op);
      return Response.json({state:'withdrawn'});
    }
  }
  if (url.pathname === '/api/terminal' && init?.method === 'POST') {
    const op = JSON.parse(init.body);
    if (['say', 'stop'].includes(op.action)) {
      ops.push(op);
      if (op.action === 'stop' && holdStop) await new Promise(r => window.releaseStop = r);
      if (op.action === 'stop' && failStop) return Response.json({error:'停止被拒绝'}, {status:400});
      if (op.action === 'say' && holdSay) await new Promise(r => window.releaseSay = r);
      if (op.action === 'say' && failSay) return Response.json({error:'消息过长'}, {status:400});
    }
    return Response.json({state:'done'});
  }
  if (url.pathname === '/api/terminal' && url.searchParams.get('terminal') === target.id) {
    const after = Number(url.searchParams.get('after'));
    if (after >= chatChunks.length) await new Promise((resolve, reject) => {
      window.wake = resolve;
      init.signal?.addEventListener('abort', () => reject(new DOMException('abort','AbortError')), {once:true});
    });
    return Response.json({chunks:chatChunks.slice(after), after:chatChunks.length,
      first_seq:1, terminal:{state:'running'}});
  }
  const response = await fetchFixture(input, init);
  if (url.pathname === '/api/terminal' && !url.searchParams.has('terminal')) {
    const snapshot = await response.json();
    snapshot.device?.features.push('outbox');
    return Response.json(snapshot);
  }
  return response;
};
"""


def enter(b, text, button=".composer button[type=submit]"):
    b.value(f"""(() => {{
      const el = document.querySelector('.composer textarea');
      el.value = {json.dumps(text)}; el.dispatchEvent(new Event('input', {{bubbles:true}}));
    }})()""")
    b.until(f"!!document.querySelector('{button}:not(:disabled)')", button)
    b.value(f"document.querySelector('{button}').click()")
    b.until("!document.querySelector('.composer textarea').value", "draft submitted")


def snapshot(b, output, width):
    b.ask("Emulation.setDeviceMetricsOverride", width=width, height=880, deviceScaleFactor=1, mobile=width < 600)
    time.sleep(.25)
    metrics = b.value("""(() => {
        const root=document.documentElement, body=document.body;
        const ids=[...document.querySelectorAll('[id]')].map(n=>n.id);
        const boxes=[...document.querySelectorAll('.pending-panel,.composer,.composer-right')].map(n=>{
          const r=n.getBoundingClientRect();return [n.className, r.left, innerWidth-r.right, r.width];
        });
        return {widths:[innerWidth,root.clientWidth,root.scrollWidth,body.scrollWidth],
          h1:document.querySelectorAll('h1').length, duplicates:ids.length-new Set(ids).size,
          badImages:[...document.images].filter(i=>!i.hasAttribute('alt')||!i.naturalWidth).length,
          boxes,errors:__ux.errors,ratio:devicePixelRatio};
    })()""")
    print(width, metrics)
    assert metrics["widths"] == [width] * 4 and not any(metrics[k] for k in ("duplicates", "badImages", "errors"))
    assert all(min(b[1:]) >= -1 for b in metrics["boxes"])
    b.picture(output / f"followup-{width}.png")


def open_thread(b, url):
    b.open(url, "!!document.querySelector('.home-quota-strip')", "home",
           width=1440, height=900, deviceScaleFactor=1, mobile=False)
    b.value("Array.from(document.querySelectorAll('.nav-item')).find(e => e.textContent.includes('并行看板')).click()")
    b.until("!!document.querySelector('.board-tile.is-busy .board-tile-title')", "busy tile")
    b.value("document.querySelector('.board-tile.is-busy .board-tile-title').click()")
    b.until("!!document.querySelector('.composer .stop')", "busy composer")


def main():
    chrome, output = sys.argv[1], Path(sys.argv[2])
    output.mkdir(exist_ok=True, parents=True)
    handler = functools.partial(RestartHandler, directory=str(ROOT / "web"))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/console/"
        b = Browser(chrome, tmp)
        try:
            b.ask("Page.addScriptToEvaluateOnNewDocument", source=SCRIPT)
            open_thread(b, url)
            enter(b, "补充 A")
            time.sleep(.4)
            print("busy after 400ms:", b.value("[ops.map(o=>o.action), document.querySelector('.pending-panel')?.innerText]"))
            assert b.value("ops.length===1 && ops[0].action==='say' && ops[0].text==='补充 A'"), "busy follow-up did not leave the console"
            b.value("""emit({t:'state',state:'busy',working_mode:'compacting',at:Date.now()-83000});
                emit({t:'task',kind:'consult',id:'consult-agy-test',task_id:'agy-test',terminal:'',tool:'agy',
                title:'只读请教',question:'核对当前项目的规则',started:Date.now()-70000,state:'running',note:'第 2 步 · 读取文档'})""")
            b.until("document.querySelector('.pending-panel')?.innerText.includes('等待压缩完成') && document.querySelector('.pending-panel [role=timer]')?.innerText !== '0:00'", "compression and pending timer")
            b.until("document.querySelector('.task-card-state')?.innerText.includes('进行中 · 1:')", "consultation clock")
            b.value("document.querySelector('.task-card').click(); document.querySelector('.worker-dock-pill').click()")
            b.until("document.querySelector('.consult-detail')?.innerText.includes('核对当前项目') && document.querySelector('.worker-dock-item')?.innerText.includes('核对条文')", "consultation and hidden worker")
            for width in (1440, 390):
                snapshot(b, output, width)
                b.picture(output / f"progress-{width}.png")
            b.value("emit({t:'state',state:'busy',at:Date.now()})")
            b.value("emit({t:'item',id:'first',kind:'user',op:ops[0].id,text:ops[0].text})")
            b.until("!document.querySelector('.pending-panel')", "echo clears receipt")
            enter(b, "第一项", ".queue-next")
            enter(b, "第二项", ".queue-next")
            b.until("document.querySelectorAll('.pending-list li').length===2", "both waiting")
            assert b.value("ops.length===1")
            # Use another Chromium process with the same profile and no sessionStorage.
            b.value("sessionStorage.clear()")
            b.pipe.send({"id": 99999, "method": "Browser.close"})
            b.process.wait(timeout=10)
            b.pipe.close()
            (Path(tmp) / "browser/DevToolsActivePort").unlink(missing_ok=True)
            b = Browser(chrome, tmp)
            b.ask("Page.addScriptToEvaluateOnNewDocument", source=SCRIPT)
            open_thread(b, url)
            b.until("document.querySelectorAll('.pending-list li').length===2", "survive restart")
            b.value("document.querySelector('.pending-list .link-btn').click()")
            b.until("!!document.querySelector('.pending-edit-slot textarea')", "edit waiting entry")
            b.value("""(() => {const el=document.querySelector('.pending-edit-slot textarea');
              el.value='改过的第一项';el.dispatchEvent(new Event('input',{bubbles:true}));})()""")
            b.value("document.querySelector('.pending-edit-slot button').click()")
            b.until("document.querySelector('.pending-text')?.textContent==='改过的第一项'", "edit retains order")
            b.value("""(() => {const el=document.querySelector('.composer textarea');
              el.value='新指令';el.dispatchEvent(new Event('input',{bubbles:true}));})()""")
            snapshot(b, output, 1440)
            snapshot(b, output, 390)
            b.value("holdStop=true; holdSay=true; document.querySelector('.pending-act.primary').click()")
            b.until("!!window.releaseStop", "stop pending")
            b.value("emit({t:'state',state:'idle',at:Date.now()})")
            b.until("!document.querySelector('.composer .stop')", "idle before stop response")
            assert b.value("ops.length===1 && ops[0].action==='stop'")
            b.value("releaseStop()")
            b.until("!!window.releaseSay", "merged follow-up")
            assert b.value(r"ops.length===2 && ops[1].text==='改过的第一项\n\n第二项'"), b.value("ops")
            b.value("emit({t:'item',id:'merged',kind:'user',op:ops[1].id,text:ops[1].text})")
            b.until("!document.querySelector('.pending-panel')", "echo before HTTP")
            b.value("holdStop=false;holdSay=false;releaseSay();emit({t:'state',state:'busy',at:Date.now()})")
            b.until("!!document.querySelector('.composer .stop:not(:disabled)')", "busy again")
            enter(b, "暂存这条", ".queue-next")
            b.value("failStop=true;document.querySelector('.composer .stop').click()")
            b.until("document.querySelector('.composer-note')?.innerText.includes('停止被拒绝')", "surface rejected stop")
            assert b.value("ops.length===3 && document.querySelector('.pending-title').innerText.includes('待发送')")
            b.value("failStop=false;document.querySelector('.composer .stop').click()")
            b.until("!!document.querySelector('.pending-group.is-paused')", "pause on plain stop")
            b.value("emit({t:'state',state:'idle',at:Date.now()})")
            b.until("!!document.querySelector('.is-paused .primary:not(:disabled)')", "resume ready")
            assert b.value("ops.length===4")
            b.value("document.querySelector('.is-paused .primary').click()")
            b.until("ops.length===5 && ops[4].text==='暂存这条'", "paused prompt sent once")
            b.value("emit({t:'item',id:'p',kind:'user',op:ops[4].id,text:ops[4].text});emit({t:'state',state:'busy',at:Date.now()})")
            b.until("!!document.querySelector('.composer .stop')", "busy after resume")
            enter(b, "替换原轮", ".composer .stop-send")
            assert b.value("ops.slice(5).map(o=>o.action).join(',')==='stop,say' && ops[6].text==='替换原轮'")
            enter(b, "下轮 A", ".queue-next")
            enter(b, "下轮 B", ".queue-next")
            b.value("emit({t:'state',state:'idle',at:Date.now()})")
            b.until(r"ops.length===8 && ops[7].text==='下轮 A\n\n下轮 B'", "auto flush on idle")
            assert b.value("new Set(ops.map(o=>o.id)).size===8 && !__ux.errors.length")
            b.value("failSay=true;emit({t:'state',state:'busy',at:Date.now()})")
            b.until("!!document.querySelector('.composer .stop')", "busy before rejection")
            enter(b, "重启后仍保留", ".queue-next")
            b.value("emit({t:'state',state:'idle',at:Date.now()})")
            b.until("!!document.querySelector('.is-paused .pending-text')", "rejection preserved draft")
            assert b.value("ops.length===9")
            b.value("emit({t:'state',state:'busy',at:Date.now()})")
            b.until("!!document.querySelector('.composer .stop')", "busy before replacement")
            enter(b, "新终端请确认", ".queue-next")
            b.ask("Page.navigate", url="about:blank")
            b.until("location.href==='about:blank'", "close old page")
            open_thread(b, url + "?replacement")
            b.until("document.querySelectorAll('.is-paused .pending-text').length===2", "rebind only to matching session")
            b.value("emit({t:'state',state:'idle',at:Date.now()})")
            b.until("!!document.querySelector('.is-paused .primary:not(:disabled)')", "manual resume only")
            assert b.value("!ops.length")
            b.value("document.querySelector('.is-paused .primary').click()")
            b.until(r"ops.length===1 && ops[0].text==='重启后仍保留\n\n新终端请确认' && ops[0].terminal===target.id", "resume on new terminal")
            b.value("holdSay=true;emit({t:'state',state:'busy',at:Date.now()})")
            b.until("!!document.querySelector('.composer .stop')", "busy before lost receipt")
            b.value("""(() => { const el=document.querySelector('.composer textarea'); el.value='等待回执';
              el.dispatchEvent(new Event('input',{bubbles:true})); })()""")
            b.until("!!document.querySelector('.composer button[type=submit]:not(:disabled)')", "new prompt ready")
            b.value("document.querySelector('.composer button[type=submit]').click()")
            b.until("!!window.releaseSay", "unconfirmed operation")
            pending_id = b.value("ops.at(-1).id")
            b.ask("Page.navigate", url="about:blank")
            b.until("location.href==='about:blank'", "interrupt HTTP response")
            open_thread(b, url + "?replacement&external")
            b.until("document.querySelector('.pending-panel')?.innerText.includes('送达结果未知')", "unknown on restart")
            assert b.value("!ops.length && document.querySelector('.pending-panel').innerText.includes('等待原会话重新打开')")
            b.value("Array.from(document.querySelectorAll('.pending-list button')).find(b=>b.innerText==='撤回').click()")
            b.until("externalOps.length===1 && externalOps[0].message==='f'.repeat(32) && !ops.length", "withdraw by ID without sending preview")
            b.value("Array.from(document.querySelectorAll('.pending-list button')).find(b=>b.innerText==='安全重试').click()")
            b.until(f"ops.length===1 && ops[0].id==='{pending_id}' && ops[0].text==='等待回执'", "same operation ID on explicit retry")
            assert b.value("!__ux.errors.length")
            print("PASS busy, cold restart, editing, stop/idle race, early echo, rejection, pause, replace, auto merge, terminal change, unknown receipt, external withdrawal")
        finally:
            b.close()
            server.shutdown()


if __name__ == "__main__":
    main()
