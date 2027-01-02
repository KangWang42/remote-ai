"""Finished work asks for nothing: it stands under 刚完成 until it is looked at, and only questions count as 等我拍板.

    python tests/fresh_ui_check.py <chrome.exe> <folder for the pictures>
    python tests/fresh_ui_check.py serve <port>        the same made-up computer, for the app in an emulator

The phone's page and the console run side by side against a made-up computer.
"""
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
sys.path.insert(0, str(ROOT / "tools"))
from readme_pictures import Browser       # noqa: E402

SAID = "这次采用了通用 `billing.auto_renew` 字段，没有按名称硬编码。回滚资料在 `09_backup/workbench/auto_renew/`。"


def computer():
    now = int(time.time() * 1000)
    minute = 60000

    def terminal(mark, title, phase, ago, **more):
        return dict(id=mark * 32, title=title, tool="codex", form="chat", state="running", status="idle", phase=phase, dir="05-探针",
                    session="session-" + mark * 8, created=now - 600 * minute, phase_at=now - ago * minute, **more)

    def talk(name, title, status, ago, **more):
        return dict(id=name, title=title, tool="claude", dir="网站", folder="C:/Work/网站", live=True, now=True, status=status, reach=["say"],
                    origin="命令行", kind="终端", updated=now - ago * minute, **more)
    team = dict(mode="lead", dir="网站", tools=["claude", "codex"], members={}, tasks=[], phase="", note="")
    limit = lambda tool, *windows: dict(tool=tool, at=now, why="", windows=[dict(name=n, used=u, resets=now // 1000 + left) for n, u, left in windows])
    return dict(
        quotas=[limit("claude", ("five_hour", 16, 9000), ("seven_day", 41, 400000)), limit("codex", ("five_hour", 62, 5000), ("seven_day", 88, 200000))],
        terminals=[
            terminal("a", "给续费状态加自动续费字段", "idle", 6, done=True, said=SAID),
            terminal("b", "在线观影都很卡", "busy", 24, said="正在比较两条线路的首包时间"),
            terminal("c", "清理旧的构建目录", "confirm", 2, ask="允许运行 rm -rf build 吗？"),
            terminal("d", "早上看过的对话", "idle", 90, said="已经改好", seen_at=now)],
        sessions=[
            talk("talk-finished", "核对登录页文案", "waiting", 12, last="文案已核对，共改了 3 处。"),
            dict(id="talk-saved", title="上周的讨论", tool="claude", dir="网站", folder="C:/Work/网站", live=False, updated=now - 9000 * minute, last="好的")],
        teams=[
            dict(team, id="f" * 32, goal="改版官网首页", title="改版官网首页", state="done", status="done", updated=now // 1000 - 1800,
                 log=[dict(who="leader", text="首页已改版，测试全部通过。")]),
            dict(team, id="e" * 32, goal="停下的任务", title="停下的任务", state="stopped", status="done", updated=now // 1000 - 1800, log=[])])


class Relay(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, state, **kwargs):
        self.state = state
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def log_message(self, *args):
        pass

    def answer(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/session":
            return self.answer(dict(signed_in=True))
        if path == "/api/terminal":
            s = self.state
            return self.answer(dict(rev=s["rev"], terminals=s["terminals"], sessions=s["sessions"], device=dict(
                online=True, enabled=True, tools=["claude", "codex"], workspaces=["05-探针", "网站"], instance="made-up", environment_id="made-up", auto_archive=1, quotas=s["quotas"],
                features=["chat", "work", "teams", "teams-v2", "robots", "marks", "peek"], team_cards=[{k: v for k, v in t.items() if k != "log"} for t in s["teams"]])))
        if path.startswith("/api/"):
            return self.answer({}, 404)
        if path.endswith("/"):
            self.path = path + "index.html"
        super().do_GET()

    def do_POST(self):
        op = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        s, action = self.state, op.get("action")
        if self.path.startswith("/api/terminal") and action == "seen":
            for t in s["terminals"]:
                if t["id"] in [op.get("terminal"), *(op.get("terminals") or [])]:
                    t["done"], t["seen_at"] = False, t["phase_at"]
            s["rev"] += 1
        self.answer(dict(teams=s["teams"]) if action == "teams" else dict(robots=[]) if action == "robots" else dict(schedules=[], chains=[]) if action in ("schedules", "chains") else dict(messages=[]))


def serve(port=0):
    handler = functools.partial(Relay, state=dict(computer(), rev=1))
    handler.extensions_map = Relay.extensions_map
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)


class Phone:
    start, sizes = "/?tab=tasks", ((390, 844, True),)
    titles = "[...document.querySelectorAll('#%s .work-row .row-title')].filter(e => e.getClientRects().length).map(e => e.textContent)"
    waiting, running, fresh, done = "needs", "active", "fresh", "done-list"
    figure = "document.querySelector('#status-bar [data-status=%s] .sf-n').textContent"
    badge = "document.getElementById('tab-count').hidden ? '' : document.getElementById('tab-count').textContent"
    unfold = "document.getElementById('done-toggle').click()"
    words = "document.getElementById('fresh').innerText"
    more = "[...document.querySelectorAll('#fresh .work-row')].find(r => r.innerText.includes(%r)).querySelector('.row-more').click()"
    read = "[...document.querySelectorAll('dialog[open] button')].find(b => b.textContent.trim() === '标为已读').click()"
    everything = "document.getElementById('fresh-read').click()"


class Console:
    start, sizes = "/console/", ((1440, 900, False), (390, 844, True))
    titles = "[...document.querySelectorAll('[data-group=%s] .work-open')].map(e => e.textContent)"
    waiting, running, fresh, done = "waiting", "running", "fresh", "done"
    figure = "document.querySelector('.state-strip [data-status=%s] b').textContent"
    badge = "document.querySelector('.nav-badge')?.textContent || ''"
    unfold = "document.querySelector('[data-group=done] .fold-head button').click()"
    words = "document.querySelector('[data-group=fresh]').innerText"
    more = "[...document.querySelectorAll('[data-group=fresh] .work-row')].find(r => r.innerText.includes(%r)).querySelector('.row-more').click()"
    read = "[...document.querySelectorAll('.ctx-label')].find(b => b.textContent.trim() === '标为已读').click()"
    everything = "document.querySelector('[data-group=fresh] .link-btn').click()"


def exercise(chrome, out, where):
    server = serve()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    name = where.__name__.lower()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        browser = Browser(chrome, temporary)
        try:
            width, height, mobile = where.sizes[0]
            browser.open("http://127.0.0.1:%d%s" % (server.server_port, where.start), where.titles % where.fresh + ".length === 3", name + ": what has just finished",
                         width=width, height=height, deviceScaleFactor=2, mobile=mobile)

            def same(code, want, what):
                got = browser.value(code)
                assert got == want, (name, what, got, want)

            def listed(group):
                return browser.value(where.titles % group)
            same(where.titles % where.waiting, ["清理旧的构建目录"], "only a question waits")
            same(where.titles % where.running, ["在线观影都很卡"], "at work")
            same(where.titles % where.fresh, ["给续费状态加自动续费字段", "核对登录页文案", "改版官网首页"], "what has finished, the latest first")
            same(where.badge, "1", "the badge counts the question alone")
            same("[%s, %s]" % (where.figure % "waiting", where.figure % "done"), ["1", "5"], "the figures")
            browser.until("(%s).includes('首页已改版')" % where.words, "what the team reported, which comes with a second request")
            words = browser.value(where.words)
            assert "billing.auto_renew" in words and "`" not in words and "文案已核对" in words and "首页已改版" in words, words
            for width, height, mobile in where.sizes:
                browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=mobile)
                for skin in ("paper", "pixel", "night"):
                    browser.value("window.RemoteCliPaint?.('%s'); new Promise(r => setTimeout(() => r(true), 250))" % skin)
                    assert browser.value("document.documentElement.scrollWidth <= innerWidth"), (name, width, "wider than the screen")
                    browser.picture(out / ("%s-%d-%s.png" % (name, width, skin)))
            width, height, mobile = where.sizes[0]
            browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=mobile)
            # one is marked as read, then the rest at once; they stay finished, and nothing comes back after a reload
            browser.value(where.more % "核对登录页文案" + "; new Promise(r => setTimeout(() => r(true), 200))")
            browser.value(where.read)
            browser.until("!(%s).includes('核对登录页文案')" % (where.titles % where.fresh), "one is read")
            assert len(listed(where.fresh)) == 2
            browser.value(where.everything)
            browser.until("(%s).length === 0" % (where.titles % where.fresh), "all are read")
            browser.open("http://127.0.0.1:%d%s" % (server.server_port, where.start), "(%s).length === 1" % (where.titles % where.running), name + ": opened again",
                         width=width, height=height, deviceScaleFactor=2, mobile=mobile)
            same(where.titles % where.fresh, [], "still read")
            same("[%s, %s, %s]" % (where.figure % "waiting", where.figure % "done", where.badge), ["1", "5", "1"], "the figures stay")
            browser.value(where.unfold)
            browser.until("(%s).length === 5" % (where.titles % where.done), "all of them under 已完成")
            browser.picture(out / (name + "-read.png"))
            print(name + ": only the question waits; what finished is listed until it is read, one by one or all at once", flush=True)
        except BaseException:
            browser.picture(out / (name + "-stopped.png"))
            raise
        finally:
            browser.close()
            server.shutdown()


def main():
    if sys.argv[1] == "serve":
        return serve(int(sys.argv[2])).serve_forever()
    out = Path(sys.argv[2]).resolve(); out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(2) as both:
        for done in [both.submit(exercise, sys.argv[1], out, where) for where in (Phone, Console)]:
            done.result()


if __name__ == "__main__":
    main()
