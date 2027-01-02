"""Copying text, on a computer and on a phone: the console's messages, code, commands and output; the terminal's
selection, keys and its page of text; a phone's conversation. Pages reached over plain http have no
`navigator.clipboard`, and the apps have a clipboard of their own, so each way is taken once. What would go to the
clipboard is caught in the page: this computer's own clipboard is neither read nor changed.

    python tests/copy_ui_check.py <chrome.exe> <folder for the pictures>
"""
import base64
import functools
import http.server
import json
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
from console_scale_check import FIXTURE, Static   # noqa: E402
from pond_ui_check import Browser, pictures, server  # noqa: E402

DESKTOP = dict(width=1280, height=860, deviceScaleFactor=1, mobile=False)
PHONE = dict(width=390, height=844, deviceScaleFactor=2, mobile=True)
# way: 'page' (navigator.clipboard), 'http' (none), 'app' (the app's own)
CATCH = """
window.copied = [];
const way = %s;
if (way === 'page') Object.defineProperty(navigator, 'clipboard', {value: {writeText: async t => { copied.push(['page', t]); }}});
if (way === 'http') Object.defineProperty(navigator, 'clipboard', {value: undefined});
if (way === 'app') window.RemoteCliNative = {copy: t => { copied.push(['app', t]); return true; }};
document.addEventListener('copy', e => {
  const box = document.activeElement;
  copied.push(['http', box && box.tagName === 'TEXTAREA' && !box.closest('.xterm') ? box.value : String(getSelection())]);
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
"""
SAID = """[
  {id:'m0', role:'user', text:'第一条提问'},
  {id:'m1', role:'tool', text:'Bash：对比两个版本', detail:'node compare.js --old 2.0 --new 4.0', result:'differs in 3 rows'},
  {id:'m2', role:'assistant', text:'改好了，**请看**：\\n\\n```js\\nconst a = 1;\\nconst b = 2;\\n```\\n\\n最后一段。'}]"""


def fixture():
    head, rest = FIXTURE.split("const messages = ", 1)
    return head + "const messages = " + SAID + ";\n" + rest[rest.index("const original = "):].replace("signed_in:!location.pathname.startsWith('/console/')", "signed_in:true")


def press(browser, selector, touch=False):
    """A real press: the older way of copying is refused without one."""
    x, y = browser.value("(n => { n.scrollIntoView({block: 'center'}); const r = n.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })(document.querySelector(%s))" % json.dumps(selector))
    if touch:
        browser.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
        browser.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    else:
        mouse(browser, "mousePressed", x, y)
        mouse(browser, "mouseReleased", x, y)


def console(chrome, out, way, screen):
    handler = functools.partial(Static, directory=ROOT / "web")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as web, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        browser = Browser(chrome, folder)
        value, until = browser.value, browser.until
        try:
            browser.ask("Emulation.setFocusEmulationEnabled", enabled=True)
            if screen is PHONE:
                browser.ask("Emulation.setTouchEmulationEnabled", enabled=True)
                browser.ask("Emulation.setEmulatedMedia", features=[{"name": "hover", "value": "none"}])
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source=CATCH % json.dumps(way) + fixture())
            browser.open("http://127.0.0.1:%d/console/" % web.server_port, "!!$('.home') && !!$('.th-row')", "tasks", **screen)
            if screen is PHONE:
                press(browser, ".back-to-list", True)
                until("!!$('.th-row').offsetHeight", "the projects")
            press(browser, ".th-row", screen is PHONE)
            until("$$('.tl-item').length === 3", "the messages")
            last = lambda: value("copied[copied.length - 1]")
            press(browser, ".tl-item:first-child [aria-label=复制消息]", screen is PHONE)
            until("$('.tl-item:first-child .msg-act').textContent === '已复制'", way + ": copied is said, " + str(value("[copied, $('.tl-item:first-child')?.outerHTML]")))
            assert last() == [way, "第一条提问"], (way, last())
            press(browser, ".tl-item:last-child [aria-label=复制消息]", screen is PHONE)
            until("copied.length === 2", "the reply")
            assert last()[1].startswith("改好了，**请看**") and "const b = 2;" in last()[1], last()
            press(browser, ".md-copy", screen is PHONE)
            until("$('.md-copy').dataset.copy === '已复制'", "the code")
            assert last() == [way, "const a = 1;\nconst b = 2;"], last()
            press(browser, ".tool-card-head", screen is PHONE)
            # The optional step title shares the wrapper with the two copyable blocks.
            until("$('.tool-card-head').ariaExpanded === 'true' && $$('.tool-card .tool-card-out').length === 2", "a step's command and output")
            press(browser, "[aria-label=复制命令]", screen is PHONE)
            until("copied.length === 4", "the command")
            assert last() == [way, "node compare.js --old 2.0 --new 4.0"], last()
            press(browser, "[aria-label=复制输出]", screen is PHONE)
            until("copied.length === 5", "the output")
            assert last() == [way, "differs in 3 rows"], last()
            # the words over the code are no part of the text; a selection is quoted, not the whole message
            assert "复制" not in value("$('.msg-assistant').innerText"), value("$('.msg-assistant').innerText")
            value("getSelection().selectAllChildren($('.msg-assistant p:last-of-type'))")
            press(browser, ".tl-item:last-child [aria-label=引用到输入框]", screen is PHONE)
            until("$('.composer textarea').value.trim() === '> 最后一段。'", "the quotation")
            # nothing is covered or pushed out by what can be done with a message
            assert value("document.documentElement.scrollWidth <= innerWidth")
            assert value("""$$('.msg-acts').every(a => { const r = a.getBoundingClientRect(), next = a.closest('.tl-item').nextElementSibling;
                return r.top >= a.previousElementSibling.getBoundingClientRect().bottom - 1 && (!next || r.bottom <= next.getBoundingClientRect().top + 1); })""")
            if screen is PHONE:
                assert value("getComputedStyle($('.msg-acts')).opacity") == "1"
                assert value("$('.msg-act').getBoundingClientRect().height") >= 36
            time.sleep(1.6)
            browser.picture(out / ("console-%s.png" % way))
            if screen is DESKTOP:
                selecting(browser)
            assert value("errors.length") == 0, value("errors")
        finally:
            browser.close()
        web.shutdown()


def selecting(browser):
    """A drag over a message and Ctrl+C, as at the computer: with the message box in use, as it is after a message."""
    browser.value("$('.composer textarea').focus()")
    box = browser.value("(r => [r.x, r.y, r.width, r.height])($('.msg-bubble').getBoundingClientRect())")
    y = box[1] + box[3] / 2
    mouse(browser, "mousePressed", box[0] + 14, y)
    mouse(browser, "mouseMoved", box[0] + 40, y)
    mouse(browser, "mouseMoved", box[0] + box[2] - 8, y)
    mouse(browser, "mouseReleased", box[0] + box[2] - 8, y)
    assert "条提" in browser.value("String(getSelection())"), (box, browser.value("[String(getSelection()), document.activeElement.className, (n => n && n.outerHTML.slice(0, 200))(document.elementFromPoint(%f, %f)), getComputedStyle($('.msg-bubble')).userSelect]" % (box[0] + 40, y)))
    count = browser.value("copied.length")
    key(browser, "c", 2, commands=["copy"])
    assert browser.value("copied.length") == count + 1 and "条提" in browser.value("copied[copied.length - 1][1]")


def mouse(browser, kind, x, y, **more):
    browser.ask("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", buttons=0 if kind == "mouseReleased" else 1, clickCount=1, **more)


def key(browser, letter, modifiers, **more):
    for kind in ("rawKeyDown", "keyUp"):
        browser.ask("Input.dispatchKeyEvent", type=kind, key=letter, code="Key" + letter.upper(), windowsVirtualKeyCode=ord(letter.upper()), modifiers=modifiers,
                    **(more if kind == "rawKeyDown" else {}))


def terminal(chrome, out):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        played = pictures.Played(folder)
        typed, answer = [], played.answer

        def answered(op):
            if op["action"] == "input":
                typed.append(op["data"])
            return {} if op["action"] in ("resize", "input") else answer(op)
        played.answer = answered
        played.server.shutdown()
        played.server.server_close()
        played.server = server.make_server("127.0.0.1", 0, str(Path(folder) / "relay"), str(ROOT / "web"), password="copy-test")
        played.server.space.relay = played.relay
        played.origin = "http://127.0.0.1:%d" % played.server.server_port
        threading.Thread(target=played.server.serve_forever, daemon=True).start()
        browser = Browser(chrome, folder)
        value, until = browser.value, browser.until
        try:
            browser.ask("Emulation.setFocusEmulationEnabled", enabled=True)
            browser.ask("Network.setCookie", name="rcli", value=played.server.space.sessions.create(), url=played.origin + "/", httpOnly=True)
            name = played.relay.command({"action": "start", "id": "a" * 32, "tool": "shell", "dir": "web-shop"})["terminal"]
            running = [{"id": name, "state": "running", "cols": 50, "rows": 35}]
            played.relay.agent({"info": played.info, "terminals": running, "output": [{"terminal": name, "seq": 1, "data": "Fixture ready\r\n"}]})

            def alive():
                while not played.closed:
                    played.relay.agent({"info": played.info, "terminals": running})
                    time.sleep(.3)
            threading.Thread(target=alive, daemon=True).start()
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source=CATCH % '"page"')
            page = played.origin + "/terminal/?id=" + name
            ready = "window.TerminalUI?.screenText().includes('Fixture ready')"
            write = lambda text: value("new Promise(done => TerminalUI.terminal.write(%s, done))" % json.dumps(text))
            cell = lambda col, row: value("(r => [r.x + (%f + .5) * r.width / TerminalUI.terminal.cols, r.y + (%d + .5) * r.height / TerminalUI.terminal.rows])(document.querySelector('.xterm-screen').getBoundingClientRect())" % (col, row))

            def came(what):
                for _ in range(60):
                    if what in "".join(typed):
                        return True
                    time.sleep(.05)
                return False

            def drag(row, first, last, **more):
                mouse(browser, "mousePressed", *cell(first, row), **more)
                mouse(browser, "mouseMoved", *cell(first + 2, row), **more)
                mouse(browser, "mouseMoved", *cell(last + .4, row), **more)
                mouse(browser, "mouseReleased", *cell(last + .4, row), **more)

            # ---- on a computer
            browser.open(page + "&embed=1", ready, "the terminal", **DESKTOP)
            time.sleep(.5)
            write("\x1b[2J\x1b[Hcopy-this-word and more\r\n")
            for tracking in ("", "\x1b[?1002h\x1b[?1006h"):
                write(tracking)
                typed.clear()
                value("copied.length = 0")
                drag(0, 0, 13)
                until("TerminalUI.terminal.getSelection() === 'copy-this-word'", "a drag selects" + (" under a program with the mouse" if tracking else ""))
                key(browser, "c", 2)
                until("copied.length === 1", "Ctrl+C copies")
                assert value("copied[0]") == ["page", "copy-this-word"], value("copied")
                until("!document.getElementById('zoom-hud').hidden", "copied is said")
                assert not value("TerminalUI.terminal.hasSelection()")
                time.sleep(.3)
                assert not typed, ("copying reaches no program", typed)
                key(browser, "c", 2)
                assert came("\x03"), "Ctrl+C without a selection interrupts"
            typed.clear()
            mouse(browser, "mousePressed", *cell(4, 0))
            mouse(browser, "mouseReleased", *cell(4, 0))
            assert came("\x1b[<0;5;1M") and came("\x1b[<0;5;1m"), ("a click is the program's", typed)
            typed.clear()
            drag(0, 0, 8, modifiers=1)
            assert came("\x1b[<"), "with Alt a drag is the program's"
            assert not value("TerminalUI.terminal.hasSelection()")
            write("\x1b[?1002l\x1b[?1006l")
            typed.clear()
            value("""(() => { const data = new DataTransfer(); data.setData('text/plain', '粘贴的文字');
                document.querySelector('.xterm-helper-textarea').dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true})); })()""")
            assert came("粘贴的文字"), typed
            typed.clear()
            value("TerminalUI.terminal.focus()")
            key(browser, "v", 2)
            time.sleep(.3)
            assert not typed, ("Ctrl+V is the browser's paste, no key for the program", typed)
            # a program that copies: its words reach the clipboard, and a question about the clipboard has no answer
            value("copied.length = 0")
            write("\x1b]52;c;" + base64.b64encode("程序复制的".encode()).decode() + "\x07\x1b]52;c;?\x07")
            until("copied.length === 1", "a program's copy")
            assert value("copied[0][1]") == "程序复制的" and not typed, (value("copied"), typed)

            # ---- on a phone
            browser.ask("Emulation.setTouchEmulationEnabled", enabled=True)
            browser.open(page, ready, "the terminal on a phone", **PHONE)
            time.sleep(.5)
            long = "https://example.com/" + "a-long-address/" * 6
            write("\x1b[2J\x1b[H" + "".join("line %d\r\n" % n for n in range(120)) + long + "\r\nthe last line\r\n")
            typed.clear()
            value("copied.length = 0")
            x, y = cell(3, 6)
            browser.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
            time.sleep(.7)
            browser.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
            until("!!document.querySelector('dialog[open] .terminal-text')", "a held finger shows the text")
            text = value("document.querySelector('.terminal-text').textContent")
            assert long in text and text.startswith("Fixture ready") or "line 0\n" in text, text[:80]
            assert long in text and text.endswith("the last line"), text[-200:]
            assert value("getComputedStyle(document.querySelector('.terminal-text')).userSelect") == "text"
            time.sleep(.4)
            browser.picture(out / "terminal-text.png")
            press(browser, "#copy-all", True)
            until("copied.length === 1 && !document.querySelector('dialog[open]')", "all of it copied")
            assert value("copied[0][1]") == text
            time.sleep(.6)
            # a flick still scrolls, and a tap opens nothing
            browser.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
            for step in range(1, 12):
                browser.ask("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{"x": x, "y": y + step * 20}])
                time.sleep(.05)
            browser.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
            assert not value("!!document.querySelector('dialog[open]')"), "a drag is no held finger"
            value("document.getElementById('menu').click()")
            until("!!document.getElementById('menu-copy')", "the menu")
            value("document.getElementById('menu-copy').click()")
            until("!!document.querySelector('dialog[open] .terminal-text')", "the same page from the menu")
            time.sleep(.8)
            assert value("!!document.querySelector('dialog[open] .terminal-text')"), "it stays"
            assert not typed, typed
            assert not browser.problems, browser.problems
        finally:
            browser.close()
            played.close()


def main():
    chrome, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    # (the parts share nothing)
    with ThreadPoolExecutor(4) as parts:
        for part in [parts.submit(console, chrome, out, way, screen) for way, screen in (("page", DESKTOP), ("http", DESKTOP), ("app", PHONE))] + [parts.submit(terminal, chrome, out)]:
            part.result()
    print("copying: messages, code, commands and output by all three ways; quoting; the terminal's selection, keys, program and page of text")


if __name__ == "__main__":
    main()
