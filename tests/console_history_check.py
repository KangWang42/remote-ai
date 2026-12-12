"""Exercise the built console on the real WebSocket relay with a delayed history response."""
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "relay")]
from readme_pictures import Browser
import server


def exercise(browser, srv, release):
    relay = srv.space.relay
    info = dict(instance="1" * 32, enabled=True, tools=["claude"], features=["chat"], workspaces=["demo"])
    terminal = dict(id="a" * 32, tool="claude", dir="demo", form="chat", state="running",
                    created=int(time.time() * 1000), phase="idle", status="idle")

    def send(chunks, phase="idle"):
        relay.agent(dict(info=info, terminals=[dict(terminal, phase=phase, status=phase)], output=chunks))

    def piece(seq, event=None, restart=False):
        line = event or dict(t="item", id=f"m{seq}", kind="user" if seq % 2 else "text", text=f"第 {seq} 条记录")
        return dict(terminal=terminal["id"], seq=seq, data=json.dumps(line) + "\n", restart=restart)

    # Hold an actual page in transit while other pushes continue on the same connection.
    history = relay.thread_history_window
    ready = threading.Event()
    cursors = []

    def delayed(*args, **kwargs):
        page = history(*args, **kwargs)
        cursors.append(kwargs["before_seq"])
        ready.set()
        assert release.wait(10), "history response was never released"
        return page

    relay.thread_history_window = delayed
    send([piece(i) for i in range(1, 141)])
    run, wait = browser.value, browser.until
    browser.ask("Page.addScriptToEvaluateOnNewDocument", source="""
        window.errors = [];
        window.$ = s => document.querySelector(s);
        window.$$ = s => Array.from(document.querySelectorAll(s));
        window.key = (key, opts={}) => document.activeElement.dispatchEvent(
          new KeyboardEvent("keydown", {key, bubbles:true, cancelable:true, ...opts}));
        window.settled = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))));
        window.at = text => $$('.msg-bubble').find(m=>m.innerText===text)?.getBoundingClientRect().top;
        addEventListener('error', e => errors.push(e.message));
        addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
    """)
    browser.open(f"http://127.0.0.1:{srv.server_port}/console/#p=history-test-1234", "!!$('.th-row')", "active thread",
                 width=1240, height=750, deviceScaleFactor=1, mobile=False)
    run("$('.th-row').click()")
    wait("!!$('.tl-history-gap button') && $$('.tl-item').length===20", "last ten turns")
    run("$('.timeline').scrollTop=0; settled()")
    before = run("at('第 121 条记录')")
    run("$('.tl-history-gap button').click(); $('.tl-history-gap button').click(); settled()")
    assert ready.wait(3) and run("$('.tl-history-gap button').disabled")
    send([piece(141), piece(142)])
    wait("$('.jump-bottom-pill')?.innerText.includes('2 条新消息')", "push while waiting for history")
    release.set()
    wait("!$('.tl-history-gap button')?.disabled && !!$('[data-msg-idx=\"60\"]')", "first page merged")
    run("settled()")
    after = run("at('第 121 条记录')")
    assert abs(after - before) <= 2, (before, after)
    assert run("$('.jump-bottom-pill').innerText.includes('2 条新消息')")
    run("$('.timeline').scrollTop=0; settled()")
    before = run("at('第 61 条记录')")
    run("$('.tl-history-gap button').click()")
    wait("!$('.tl-history-gap') && !!$('[data-msg-idx=\"60\"]')", "last page merged")
    run("settled()")
    assert abs(run("at('第 61 条记录')") - before) <= 2
    assert cursors == [121, 61], cursors
    run("$('.timeline').scrollTop=0; settled()")
    wait("!!at('第 1 条记录')", "oldest message")
    run("$('.jump-bottom-pill').click()")
    wait("!!$('[data-msg-idx=\"141\"]') && $('.timeline').innerText.includes('第 142 条记录')", "live tail survived paging")
    print("Live WebSocket history, cursor order, scroll anchor and concurrent messages passed", flush=True)

    # A reset received before an earlier page returns invalidates that request.
    send([piece(i, restart=i == 201) for i in range(201, 241)])
    wait("!!$('.tl-history-gap') && !!at('第 221 条记录')", "new stream")
    ready.clear()
    release.clear()
    run("$('.timeline').scrollTop=0; settled()")
    run("$('.tl-history-gap button').click()")
    assert ready.wait(3)
    send([piece(301, restart=True), piece(302)])
    wait("!$('.tl-history-gap') && !!at('第 301 条记录')", "reset invalidates in-flight page")
    release.set()
    send([piece(303)])
    wait("!!at('第 303 条记录')", "live push after reset")
    assert run("$$('.tl-item').length===3 && !$('.tl-history-gap')") and cursors == [121, 61, 221]

    send([piece(304, dict(t="ask", id="ask1", title="读取项目", text="查看说明文件",
                         options=[dict(id="allow", label="允许"), dict(id="deny", label="拒绝")]))], "confirm")
    wait("!!$('.ask-card')", "confirmation")
    run("$('.side-search').focus(); key('1'); key('Escape'); key('k',{ctrlKey:true}); settled()")
    assert run("!!$('.palette')")
    run("key('1'); key('Escape'); settled()")
    run("$('.ask-actions button').focus(); key('1',{isComposing:true}); key('1',{repeat:true}); settled()")
    assert run("!$('.palette') && !!$('.ask-card') && !errors.length")
    assert not any(op.get("action") == "answer" for op in relay.agent(dict(info=info, terminals=[terminal]))["operations"])
    send([piece(305, dict(t="answered", id="ask1", decision="deny"))])
    wait("!$('.ask-card')", "answered elsewhere")
    assert not run("errors")
    print("Reset during paging and confirmation shortcut guards passed")


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
            server.make_server("127.0.0.1", 0, folder, ROOT / "web", password="history-test-1234") as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        browser = Browser(sys.argv[1], folder)
        release = threading.Event()
        try:
            exercise(browser, srv, release)
        except Exception:
            print(browser.value("[window.errors, document.body.innerText.slice(0,900)]"))
            raise
        finally:
            release.set()
            browser.close()
            srv.shutdown()


if __name__ == "__main__":
    main()
