"""The owner's way through one task, on the real relay and the real Windows program, the tools played by
tests/chat_standin.py (docs/TASK_FLOW.md, 使用旅程): give it out in a sentence, see how things stand, look at a subtask,
add a word, decide, have a used-up quota taken over by another AI, and read the result. Every step is pressed in the
page itself, compared with what the computer says, and photographed.

    python tests/journey_check.py <chrome.exe> <pictures folder> console|phone [<folder with RemoteCliAgent.exe>]
"""
import http.client
import json
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tools")]
from agent_build import built_agent       # noqa: E402
from made_up import Homes       # noqa: E402
from readme_pictures import Browser       # noqa: E402

GOAL = "优化观影线路，切换时不要断流"
WIDE = dict(width=1440, height=900, deviceScaleFactor=1, mobile=False)
SMALL = dict(width=390, height=844, deviceScaleFactor=2, mobile=True)


class Console:
    """Where things are on the console (web-app)."""
    screen, start = WIDE, "/console/"
    ready = "!!document.querySelector('.home h1') && !document.querySelector('.home-offline')"
    card = ".work-row"
    begin = "[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Agent')"
    words = "document.querySelector('dialog[open] textarea, [role=dialog] textarea')"
    go = "[...document.querySelectorAll('dialog[open] button, [role=dialog] button, #together button')].find(b => b.innerText.trim() === '开始')"
    unfold, subtasks, whole = ".sub-toggle", ".sub-row", "[...document.querySelectorAll('.sub-row')].find(r => r.innerText.includes('核对播放连续性')).querySelector('.mini-btn.quiet')"
    figure = "Number(document.querySelector('.state-strip [data-status=%s] b')?.innerText)"
    done = "document.querySelector('.state-strip [data-status=done]').click()"


class Phone:
    """Where things are on the phone's pages (web/)."""
    screen, start = SMALL, "/?tab=tasks"
    ready = "!!document.querySelector('#sections') && !document.getElementById('login')?.offsetParent"
    card = "#sections .work-row"
    begin = "[...document.querySelectorAll('button')].find(b => b.offsetParent && b.dataset.tab === 'together')"
    words = "document.querySelector('#together #new-goal')"
    go = "document.querySelector('#together #new-send')"
    unfold, subtasks = ".sub-fold", "[data-subtask]"
    whole = "[...document.querySelectorAll('dialog[open] button')].find(b => b.innerText.trim() === '打开对话')"
    figure = "Number([...document.querySelectorAll('#status-bar button')].find(b => b.innerText.includes({waiting: '等我拍板', running: '运行中', done: '已完成'}['%s']))?.querySelector('.sf-n').innerText)"
    done = "document.getElementById('done-toggle').click()"


def main():
    chrome, out, where = sys.argv[1], Path(sys.argv[2]).resolve(), {"console": Console, "phone": Phone}[sys.argv[3]]
    program = built_agent(sys.argv[4] if len(sys.argv) > 4 else None)
    out.mkdir(parents=True, exist_ok=True)
    (out / (sys.argv[3] + "-prompts.jsonl")).unlink(missing_ok=True)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    password, cookie = "test-" + secrets.token_hex(8), {}
    temp = tempfile.TemporaryDirectory(prefix="remote-ai-journey-", ignore_cleanup_errors=True)
    data, shop, gate = Path(temp.name) / "agent", Path(temp.name) / "projects" / "观影", Path(temp.name) / "go-on"
    data.mkdir(); shop.mkdir(parents=True)
    homes = Homes(temp.name)
    environment = homes.environment(RCLI_PASSWORD=password, STANDIN_TEAM_AUTO="1", STANDIN_JOURNEY=str(gate), STANDIN_PROMPT_LOG=str(out / (sys.argv[3] + "-prompts.jsonl")))
    tools = homes.stand_ins(temp.name)
    for name in ("claude", "codex", "agy"):
        (tools / (name + ".cmd")).write_text('@if "%%1"=="--help" (echo stand-in) else ("%s" "%s" %s %%*)\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py", name), encoding="mbcs")
    environment["PATH"] = str(tools) + ";" + environment["PATH"]
    (data / "config.json").write_text(json.dumps({"Server": "http://127.0.0.1:%d" % port, "RemoteEnabled": True, "RemoteMaxMode": "full", "RemoteDirs": ["观影=" + str(shop)]}), encoding="utf-8")
    relay = subprocess.Popen([sys.executable, str(ROOT / "relay" / "server.py"), "--port", str(port), "--data", str(Path(temp.name) / "relay")], env=environment, stdout=subprocess.DEVNULL)
    subprocess.run([str(program), "--set-password", str(data)], input=password.encode(), check=True)
    agent = subprocess.Popen([str(program), "--data", str(data)], env=environment)
    browser = Browser(chrome, temp.name)

    def call(path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        body = None if payload is None else json.dumps(payload).encode()
        connection.request("POST" if body else "GET", path, body=body, headers=dict(cookie, **({"Content-Type": "application/json"} if body else {})))
        reply = connection.getresponse(); text = reply.read()
        if reply.getheader("Set-Cookie"):
            cookie["Cookie"] = reply.getheader("Set-Cookie").split(";")[0]
        assert reply.status == 200, (path, reply.status, text[:300].decode("utf-8", "replace"))
        return json.loads(text)

    teams = lambda: call("/api/work", {"id": secrets.token_hex(16), "action": "teams"})["teams"]

    def until(test, what, seconds=25):
        deadline = time.time() + seconds
        while time.time() < deadline:
            found = test()
            if found:
                return found
            time.sleep(.25)
        raise AssertionError((what, teams(), browser.value("document.body.innerText.slice(0, 1500)")))

    step = [0]

    def seen(name):
        step[0] += 1
        time.sleep(.4)
        browser.picture(out / ("%s-%d-%s.png" % (sys.argv[3], step[0], name)))
        assert browser.value("document.documentElement.scrollWidth <= innerWidth + 1"), "wider than the screen: " + name

    def page(code, what, seconds=15):
        return until(lambda: browser.value(code), what, seconds)

    def write(area, words):
        browser.value("(() => { const a = %s; a.focus(); Object.getOwnPropertyDescriptor(a.tagName === 'INPUT' ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype, 'value').set.call(a, %s); a.dispatchEvent(new Event('input', {bubbles: true})); })()" % (area, json.dumps(words, ensure_ascii=False)))

    cards = "[...document.querySelectorAll(%s)]" % json.dumps(where.card)
    mine = cards + ".filter(c => c.innerText.includes('观影线路'))"

    try:
        for _ in range(60):
            try:
                call("/api/login", {"password": password}); break
            except OSError:
                time.sleep(.3)
        until(lambda: call("/api/terminal")["device"]["online"], "the computer online")
        origin = "http://127.0.0.1:%d" % port
        browser.open(origin + "/#p=" + password, "!!document.querySelector('#sections') && !document.getElementById('login')?.offsetParent && !location.hash.includes('p=')", "signed in", **where.screen)
        browser.open(origin + where.start, where.ready, "the first page", **where.screen)

        # 1 one sentence, one press
        page("!!" + where.begin, "where a task is begun")
        browser.value(where.begin + ".click()")
        page("!!" + where.words, "the box for it")
        write(where.words, GOAL)
        page("%s && !%s.disabled" % (where.go, where.go), "ready without choosing anything")
        seen("协作")
        pressed = time.time()
        browser.value(where.go + ".click()")
        page("document.body.innerText.includes('观影线路')", "the new card at once", 6)
        print("1 given out with one sentence, shown after %.1f s" % (time.time() - pressed))

        # 6 the quota of one member runs out at its first turn: another AI takes the piece over by itself
        def replaced():
            work = teams()[0]
            piece = next((t for t in work.get("tasks", []) if t["title"].startswith("测试备用线路")), None)
            return piece and piece["tool"] != "claude" and piece["state"] == "completed" and work
        work = until(replaced, "the piece taken over by another AI")
        assert work["state"] == "running" and len(teams()) == 1, work
        browser.open(origin + where.start, where.ready, "the list again", **where.screen)

        # 2 and 3 one card; its subtasks by name, and figures that agree
        page(mine + ".length === 1", "exactly one card of it")
        assert browser.value(mine + "[0].innerText.includes('1/2')"), "how many of its subtasks are done"
        browser.value("%s[0].querySelector(%s).click()" % (mine, json.dumps(where.unfold)))
        page("[...%s[0].querySelectorAll(%s)].length === 2" % (mine, json.dumps(where.subtasks)), "both subtasks on the card")
        said = browser.value(mine + "[0].innerText")
        assert all(words in said for words in ("核对播放连续性", "测试备用线路", "1/2")), said
        assert browser.value(where.figure % "running") == 1 and browser.value(where.figure % "waiting") == 0, "the figures"
        seen("扫一眼")
        browser.value("[...%s[0].querySelectorAll(%s)].find(b => b.innerText.includes('核对播放连续性')).click()" % (mine, json.dumps(where.subtasks)))
        # (one with nothing to read yet opens at once on the phone)
        talk = "document.body.innerText.includes('核对切换线路时播放是否连续')"
        page("%s || !!(%s)" % (talk, where.whole), "its result, and the way into its conversation")
        if not browser.value(talk):
            browser.value(where.whole + ".click()")
        page(talk, "the subtask's own conversation")
        assert "【协作任务" not in browser.value("document.body.innerText"), "the way back is named as the task is"
        seen("子任务")

        # 4 a word in passing reaches the same work, no second card
        browser.open(origin + where.start, where.ready, "back at the list", **where.screen)
        page("!!" + where.begin, "where a task is begun")
        browser.value(where.begin + ".click()")
        page("!!" + where.words, "the box for it")
        write(where.words, "刚才那个观影线路的任务，顺便把切换提示改短")
        page("[...document.querySelectorAll('dialog[open] button, [role=dialog] button, #together button')].some(b => b.innerText.includes('观影线路'))", "the earlier work offered")
        assert browser.value("!%s || %s.disabled" % (where.go, where.go)), "nothing may be sent before one is picked"
        seen("随口补充")
        browser.value("[...document.querySelectorAll('dialog[open] button, [role=dialog] button, #together button')].find(b => b.innerText.includes('观影线路')).click()")
        time.sleep(.3)
        browser.value("[...document.querySelectorAll('dialog[open] button, [role=dialog] button, #together button')].filter(b => !b.disabled && b.offsetParent).find(b => /补充到原任务|^开始$/.test(b.innerText.trim())).click()")
        until(lambda: any("切换提示改短" in json.dumps(t, ensure_ascii=False) for t in teams()), "told to the same work")
        assert len(teams()) == 1, "no second card"

        # 5 decide on the card itself
        gate.touch()
        until(lambda: teams()[0]["phase"] == "decision", "the leader asks")
        browser.open(origin + where.start, where.ready, "the list", **where.screen)
        page("document.body.innerText.includes('git push origin main')", "the whole request on the card, its command too")
        assert browser.value(where.figure % "waiting") == 1 and browser.value(where.figure % "running") == 0, "the figures"
        seen("等我拍板")
        assert "TEAM:" not in browser.value("document.body.innerText"), "words meant for the program"
        answers = browser.value("[...%s[0].querySelectorAll('button')].map(b => b.innerText.trim())" % mine)
        assert "同意" in answers and "先不做" in answers and any("补充" in b for b in answers), answers
        browser.value("[...%s[0].querySelectorAll('button')].find(b => b.innerText.trim() === '同意').click()" % mine)
        until(lambda: teams()[0]["state"] == "done", "goes on and ends")

        # 7 the result first
        browser.open(origin + where.start, where.ready, "the list", **where.screen)
        page(where.figure % "done" + " === 1", "counted as done")
        assert browser.value(where.figure % "waiting") == 0 and browser.value(where.figure % "running") == 0, "the figures"
        page("document.body.innerText.includes('刚完成') && document.body.innerText.includes('已切换到 CF 线路')", "the result at once, until it is looked at")
        seen("刚完成")
        browser.value("(%s[0].querySelector('.work-open, .row-main') || %s[0].querySelector('button') || %s[0]).click()" % (mine, mine, mine))
        page("document.body.innerText.includes('未验证：真机播放')", "what was done and what was not checked")
        seen("验收")
        browser.open(origin + where.start, where.ready, "the list after it was looked at", **where.screen)
        page(where.figure % "done" + " === 1", "still counted as done")
        assert not browser.value("document.body.innerText.includes('已切换到 CF 线路')"), "what was looked at takes no room on the first screen"
        browser.value(where.done)
        page("document.body.innerText.includes('已切换到 CF 线路')", "the result on the row, nothing to open first")
        seen("已完成")
        print("journey on the %s: all steps passed, %d pictures" % (sys.argv[3], step[0]))
    except BaseException:
        browser.picture(out / (sys.argv[3] + "-stopped.png"))
        raise
    finally:
        browser.close(); agent.kill(); relay.kill(); homes.close()
        time.sleep(.3)


if __name__ == "__main__":
    main()
