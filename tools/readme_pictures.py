"""Draws the pictures of the phone's pages for the README into docs/images/: the real embedded pages (web/) and the
real relay, with a computer that is played here and conversations that are made up, so nothing of this computer's
is drawn into a picture. Then sets them into the explained figures (docs/images/src/*.html) and draws those.

    python tools/readme_pictures.py <chrome.exe> [only: shots | terminal | figures]

The Windows program's own pages are drawn by tools/window_pictures.py, the terminal page by tests/pages_check.py.
"""
import base64
import http.client
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "relay"))
sys.path.insert(0, str(ROOT / "tests"))
from relay import Relay, RemoteError    # noqa: E402
from ws_client import Socket            # noqa: E402

OUT = ROOT / "docs" / "images"
SRC = OUT / "src"
PHONE = dict(width=390, height=844, deviceScaleFactor=2, mobile=True)
uuid = lambda n: "0199aaaa-bbbb-7ccc-8ddd-%012d" % n
ASKING, FIXING, THESIS, TABLES, EXPORT, DRAFTED = (uuid(n) for n in range(1, 7))


def story(now):
    """The computer as it is played: three projects, conversations of both tools in the places they run in."""
    live = dict(live=True, updated=now, can_takeover=False, ownership_known=True)
    app = "这段对话由电脑上的应用管理，请在那里关闭它"
    sessions = [
        dict(live, id=ASKING, tool="codex", dir="web-shop", title="部署到测试环境", origin="命令行", kind="终端", host="cli", status="confirm", now=True, can_takeover=True,
             reach=["say", "answer"], transport="", ask={"id": "a1b2c3d4e5f6", "text": "Deploy to staging\nBash：npm run deploy:staging"},
             ways={"say": "hook", "stop": "", "answer": "hook", "end": "process"}, why={}),
        dict(live, id=FIXING, tool="claude", dir="web-shop", title="修复结算页的金额显示", origin="Claude 桌面版", kind="Claude 桌面版", host="shared", status="busy", now=True,
             reach=["say", "stop"], transport="hook", last="", ways={"say": "hook", "stop": "hook", "answer": "", "end": ""}, why={"end": app},
             queued=[{"id": "c" * 32, "text": "改完后顺便把优惠券那里的金额也检查一下", "state": "queued", "at": now}]),
        dict(live, id=THESIS, tool="codex", dir="thesis", title="整理第三章的参考文献", origin="Codex 桌面版", kind="Codex 桌面版", host="shared", status="busy", now=True,
             reach=["say", "stop"], transport="codex-desktop", turn="turn-7", ways={"say": "codex-desktop", "stop": "codex-desktop", "answer": "", "end": ""}, why={"end": app}),
        dict(live, id=TABLES, tool="claude", dir="thesis", title="核对回归表的系数", origin="Positron", kind="终端", host="cli", status="idle", now=False, can_takeover=True,
             updated=now - 9 * 60000, reach=["say"], wake=True, transport="", last="三处系数与正文不一致，已列在 notes.md。", ways={"say": "wake", "stop": "", "answer": "", "end": "process"}, why={}),
        dict(live, id=EXPORT, tool="codex", dir="data-tools", title="把导出脚本改成增量", origin="命令行", kind="终端", host="cli", status="idle", now=False, can_takeover=True,
             updated=now - 26 * 60000, reach=["say"], wake=True, transport="", last="增量导出已通过三组样例。", ways={"say": "wake", "stop": "", "answer": "", "end": "process"}, why={}),
        dict(id=uuid(11), tool="claude", dir="web-shop", title="给结算页加上优惠券", updated=now - 3 * 3600000, live=False),
        dict(id=uuid(12), tool="codex", dir="data-tools", title="清理重复的导入记录", updated=now - 26 * 3600000, live=False),
        dict(id=uuid(13), tool="claude", dir="thesis", title="摘要翻译", updated=now - 70 * 3600000, live=False),
    ]
    said = {FIXING: [
        {"role": "user", "text": "结算页的金额有时多出一位小数，帮我看看"},
        {"role": "thought", "text": "先确认金额是在哪一步换算的，再对比两版的输出。"},
        {"role": "tool", "text": "Bash：对比两版的金额", "detail": "node compare.js --old 2.0 --new 4.0", "result": "2.0: 12.50\n4.0: 12.5\ndiffers in 3 of 40 rows"},
        {"role": "tool", "text": "Read：src/cart/formatPrice.js"},
        {"role": "assistant", "text": "问题在 `formatPrice`：金额从分换算成元之后没有固定两位小数。我来改，并补一条用例。"},
        {"role": "tool", "text": "Edit：src/cart/formatPrice.js"},
        {"role": "tool", "text": "Bash：运行测试", "detail": "npm test -- cart", "result": "PASS  cart/formatPrice.test.js\n  keeps two decimals (3 ms)\nTests: 14 passed, 14 total"},
    ]}
    return sessions, said


def numbers(days, now):
    """The owner's work as the played computer tells it: made up, the same every time, with quiet days at the weekend."""
    import datetime
    today, out, hours = datetime.date.fromtimestamp(now / 1000), [], [0] * 24
    for back in range(days - 1, -1, -1):
        date = today - datetime.timedelta(days=back)
        seed = date.toordinal() * 7919 % 97
        busy = 0 if date.weekday() == 6 and back else (seed % 23 + 6) // (3 if date.weekday() == 5 else 1)
        active = busy * (190 + seed * 3)
        fresh = busy * (4100 + seed * 40)
        written = busy * (1900 + seed * 25)
        cached = busy * (88000 + seed * 900)
        c_p = busy * 52 // 100
        x_p = busy * 28 // 100
        a_p = max(0, busy - c_p - x_p)
        day_tools = {}
        if c_p:
            day_tools["claude"] = {"prompts": c_p, "active": active * 52 // 100, "tokens": (fresh + written) * 52 // 100, "cached": cached * 60 // 100}
        if x_p:
            day_tools["codex"] = {"prompts": x_p, "active": active * 28 // 100, "tokens": (fresh + written) * 28 // 100, "cached": cached * 22 // 100}
        if a_p:
            day_tools["agy"] = {"prompts": a_p, "active": active * 20 // 100, "tokens": (fresh + written) * 20 // 100, "cached": cached * 18 // 100}
        out.append({"date": date.isoformat(), "prompts": busy, "sessions": min(busy, seed % 5 + 1), "active": active, "in": fresh,
                    "out": written, "cached": cached, "wait": round(2.1 + seed % 30 / 10, 1) if busy else None, "tools": day_tools})
        for n in range(busy):
            hours[(9 + (seed + n * 5) % 13) % 24] += 1
    prompts, active, tokens, cached = (sum(day[k] for day in out) for k in ("prompts", "active", "in", "cached"))
    share = lambda names, parts: [{"name": name, "prompts": prompts * part // 100, "active": active * part // 100, "tokens": tokens * part // 100, "cached": cached * part // 100} for name, part in zip(names, parts)]
    return {"ready": True, "days": out, "tools": share(["claude", "codex", "agy"], [52, 28, 20]), "projects": share(["web-shop", "thesis", "data-tools"], [48, 33, 19]),
            "hours": hours, "wait": 3.4, "streak": 5, "best_streak": 12, "first_date": out[0]["date"], "ledger_days": max(days, 18), "sources": ["claude", "codex", "agy"], "updated": now}


class Played:
    """The relay as the phone's pages reach it, and the computer behind it, played."""

    def __init__(self, temporary):
        self.relay = Relay(str(Path(temporary) / "relay.json"))
        self.now = int(time.time() * 1000)
        self.info = {"instance": "d" * 32, "enabled": True, "tools": ["claude", "codex", "shell"], "workspaces": ["web-shop", "thesis", "data-tools"], "name": "办公室的电脑", "version": "1.6.0", "shell": "PowerShell",
                     "features": ["peek", "reach", "end", "outbox", "marks", "files", "projects", "work", "chains", "brief", "schedule-days", "robots", "codex-desktop-control", "codex-desktop-open", "claude-desktop-open"]}
        self.sessions, self.said = story(self.now)
        self.teams = []          # several AIs at one piece of work (Teams.cs)
        self.team_models = {}    # optional model catalog per tool for work_team_models
        # what the computer keeps of its owner's work (docs/PROTOCOL.md, `/api/work`), and what it was asked to do
        self.chains = [{"id": "e" * 32, "from": THESIS, "from_tool": "codex", "from_title": "整理第三章的参考文献", "to": TABLES, "to_tool": "claude", "to_title": "核对回归表的系数",
                        "text": "按上面整理好的文献，核对正文里的引用编号有没有对上。", "left": 2, "rounds": 3, "runs": 1, "last": {"at": self.now - 14 * 60000, "ok": True, "note": "已交给对话"}}]
        self.schedules = [{"id": "f" * 32, "tool": "codex", "session": EXPORT, "title": "把导出脚本改成增量", "text": "跑一遍夜间导出，把失败的记录列出来。", "kind": "daily", "time": "08:30", "at": 0, "minutes": 0,
                           "on": True, "next": self.now + 9 * 3600000, "runs": 4, "last": {"at": self.now - 15 * 3600000, "ok": True, "note": "已交给对话"}}]
        self.robots, self.robot_runs = [], {}
        self.asked = []
        self.relay.agent({"info": self.info, "sessions": self.sessions})
        threading.Thread(target=self.compute, daemon=True).start()
        played = self

        self.signed_in = True
        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

            def log_message(self, *args):
                pass

            def reply(self, value, status=200):
                body = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

            def do_GET(self):
                parsed = urlsplit(self.path)
                if parsed.path == "/api/session":
                    return self.reply({"signed_in": played.signed_in})
                if parsed.path == "/api/terminal":
                    played.relay.agent({"info": played.info, "sessions": played.sessions})
                    qs = parse_qs(parsed.query)
                    rev = max(0, int((qs.get("rev") or ["0"])[0]))
                    return self.reply(played.relay.overview(rev=rev))
                if parsed.path == "/favicon.ico":
                    self.send_response(204); self.end_headers(); return
                super().do_GET()

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/conversation" and payload.get("action", "read") == "read":
                    one = next(s for s in played.sessions if s["id"] == payload["session"])
                    return self.reply({"messages": played.said.get(one["id"], []), "status": one.get("status", ""), "stamp": "1", "asked": played.now - 84000, "updated": one["updated"]})
                # what is asked of the computer goes through the relay as it is, and the played computer answers it
                asks = {"/api/work": played.relay.work, "/api/conversation": played.relay.conversation}.get(self.path)
                if not asks and self.path != "/api/terminal":
                    return self.reply({"error": "这里只是画图"}, 400)
                try:
                    self.reply(asks(payload, wait=8) if asks else played.relay.command(payload))
                except RemoteError as refused:
                    self.reply({"error": str(refused)}, 400)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        self.closed = True
        self.server.shutdown(); self.server.server_close()

    closed = False

    def compute(self):
        """The computer: takes what the relay has for it and answers each thing at once."""
        while not self.closed:
            try:
                asked = self.relay.pull({"instance": self.info["instance"], "wait": 2})["operations"]
            except RemoteError:
                time.sleep(0.5)
                continue
            acks = []
            for op in asked:
                self.asked.append(op)
                try:
                    acks.append({"id": op["id"], "error": "", "result": self.answer(op)})
                except RemoteError as refused:
                    acks.append({"id": op["id"], "error": str(refused)})
            if acks:
                self.relay.agent({"info": self.info, "sessions": self.sessions, "acks": acks})

    def answer(self, op):
        action, now = op["action"], int(time.time() * 1000)
        title = lambda session: next((s["title"] for s in self.sessions if s["id"] == session), "")
        if action == "work_stats":
            return numbers(op["days"], self.now)
        if action == "work_chains":
            return {"chains": self.chains}
        if action == "work_schedules":
            return {"schedules": self.schedules}
        if action == "work_chain_set":
            item = dict(op["item"], from_title=title(op["item"]["from"]), to_title=title(op["item"]["to"]), left=op["item"]["rounds"], runs=0, last=None)
            self.chains[:] = [one for one in self.chains if one["id"] != item["id"]] + [item]
            return {"chain": item}
        if action == "work_chain_remove":
            self.chains[:] = [one for one in self.chains if one["id"] != op["chain"]]
            return {}
        if action == "work_schedule_set":
            given, known = op["item"], next((one for one in self.schedules if one["id"] == op["item"]["id"]), {})
            due = 0 if not given["on"] else given["at"] if given["kind"] == "once" else now + (given["minutes"] * 60000 if given["kind"] == "every" else 9 * 3600000)
            if given["kind"] == "once" and given["on"] and given["at"] <= now:
                raise RemoteError("时间需在现在之后、一年之内")
            item = dict(given, title=title(given["session"]), next=due, runs=known.get("runs", 0), last=known.get("last"))
            self.schedules[:] = [item if one["id"] == item["id"] else one for one in self.schedules] if known else self.schedules + [item]
            return {"schedule": item}
        if action == "work_schedule_remove":
            self.schedules[:] = [one for one in self.schedules if one["id"] != op["schedule"]]
            return {}
        if action == "work_robots":
            return {"robots": self.robots}
        if action == "work_robot_runs":
            return {"runs": self.robot_runs.get(op["robot"], [])}
        if action == "work_robot_set":
            given, known = op["item"], next((one for one in self.robots if one["id"] == op["item"]["id"]), {})
            due = 0 if not given["on"] else given["at"] if given["kind"] == "once" else now + (given["minutes"] * 60000 if given["kind"] == "every" else 9 * 3600000)
            item = dict(given, next=due, state=known.get("state", "idle"), runs=known.get("runs", 0), last=known.get("last"))
            self.robots[:] = [item if one["id"] == item["id"] else one for one in self.robots] if known else self.robots + [item]
            return {"robot": item}
        if action == "work_robot_remove":
            self.robots[:] = [one for one in self.robots if one["id"] != op["robot"]]
            return {}
        if action in ("work_robot_run", "work_robot_stop"):
            robot, starts = next(one for one in self.robots if one["id"] == op["robot"]), action == "work_robot_run"
            runs = self.robot_runs.setdefault(robot["id"], [])
            if starts:
                runs.insert(0, {"at": now, "ended": 0, "state": "running", "trigger": "hand", "tool": robot["tool"], "session": "", "terminal": "", "note": "", "times": 1, "result": ""})
            else:
                runs[0].update(state="stopped", ended=now, note="已停止")
            robot.update(state="running" if starts else "idle", runs=robot["runs"] + starts, last={k: v for k, v in runs[0].items() if k != "result"})
            return {"robot": robot} if starts else {}
        if action == "work_teams":
            return {"teams": self.teams}
        if action == "work_team_models":
            return {"models": self.team_models}
        if action == "work_team_start":
            given = op["item"]
            mode = given["mode"]
            if mode == "compare":
                members = {t: "1" * 32 for t in given["tools"]}
                candidates = [{"tool": t, "summary": f"{t} 的候选方案说明", "stat": "1 个文件改动：card.css", "diff": f"--- a/card.css\n+++ b/card.css\n+/* {t} */", "ready": True} for t in given["tools"]]
                item = dict(given, state="choose", phase="", picked="", note="各候选方案已完成，对比改动后选一个合并到主目录", round=1, created=now, members=members, awaited=[], candidates=candidates,
                            log=[{"at": now, "who": "目标", "text": given["goal"]}, {"at": now + 1, "who": given["tools"][0], "text": "方案已完成"}])
            else:
                role = "writer" if mode == "review" else "leader"
                item = dict(given, state="running", phase="discuss" if given.get("discuss") else "", picked="", note="", round=1, created=now, members={role: "1" * 32}, awaited=[role],
                            log=[{"at": now, "who": "目标", "text": given["goal"]}, {"at": now + 1, "who": role, "text": "开始：【协作任务】" + given["goal"]}])
            self.teams[:] = [one for one in self.teams if one["id"] != item["id"]] + [item]
            return {"team": item}
        if action == "work_team_say":
            team = next((one for one in self.teams if one["id"] == op["team"]), None)
            if team is None:
                raise RemoteError("没有找到这个协作任务")
            if team["state"] in ("done", "stopped"):
                team["round"] = team.get("round", 1) + 1
                team["rounds"] = max(team.get("rounds", 3), team["round"] + 1)
            team["state"] = "running"
            team["note"] = ""
            team["log"].append({"at": now, "who": "user", "text": op["text"]})
            return {"team": team}
        if action == "work_team_pick":
            team = next((one for one in self.teams if one["id"] == op["team"]), None)
            if team is None:
                raise RemoteError("没有找到这个协作任务")
            tool = op.get("tool", "")
            team["picked"] = tool
            team["state"] = "done"
            team["note"] = f"已合并 {tool} 的方案" if tool else "已放弃所有候选方案并清理工作区"
            for c in team.get("candidates", []):
                c["ready"] = False
            team["log"].append({"at": now, "who": "结果", "text": team["note"]})
            return {"team": team}
        if action == "work_team_swap":
            team = next((one for one in self.teams if one["id"] == op["team"]), None)
            if team is None:
                raise RemoteError("没有找到这个协作任务")
            role, new_tool, note = op.get("role", ""), op["tool"], op.get("note", "")
            if team["mode"] == "review":
                idx = 1 if role == "reviewer" else 0
                old_tool = team["tools"][idx]
                team["tools"][idx] = new_tool
                team["awaited"] = [role or ("reviewer" if idx == 1 else "writer")]
            else:
                old_tool = team["tools"][0] if role == "leader" else (role or (team["tools"][1] if len(team["tools"]) > 1 else team["tools"][0]))
                if role == "leader":
                    team["tools"] = [new_tool] + [t for t in team["tools"] if t != new_tool]
                    team["awaited"] = ["leader"]
                else:
                    if new_tool not in team["tools"]:
                        team["tools"].append(new_tool)
                    team["awaited"] = [new_tool]
            team["state"] = "running"
            team["note"] = ""
            team.setdefault("failed", {}).pop(new_tool, None)
            team["log"].append({"at": now, "who": "切换", "text": f"已将 {old_tool} 切换为 {new_tool}" + (f"（{note}）" if note else "")})
            return {"team": team}
        if action in ("work_team_stop", "work_team_resume", "work_team_remove"):
            team = next((one for one in self.teams if one["id"] == op["team"]), None)
            if team is None:
                raise RemoteError("没有找到这个协作任务")
            if action == "work_team_remove":
                self.teams[:] = [one for one in self.teams if one["id"] != op["team"]]
            else:
                team.update(state="stopped" if action == "work_team_stop" else "running", note="已停止" if action == "work_team_stop" else "")
            return {}
        if action == "work_handoff":
            return {"status": "accepted", "note": "已交给对话", "length": 420}
        if action == "work_brief":
            source = next(one for one in self.sessions if one["id"] == op["from"])
            return {"text": "【对话交接】下面是我在另一段对话里的进展（%s，“%s”，项目 %s），请接着处理。\n\n我最初的要求：\n整理第三章引用的文献，统一成 GB/T 7714 格式\n\n它最后的回答：\n已统一 42 条文献的格式，剩下 3 条缺少页码，列在 refs-todo.md 里。\n\n它最近做的操作：\n- Bash：python check_refs.py\n- Edit：chapter3/refs.bib" % ({"claude": "Claude Code", "codex": "Codex"}[source["tool"]], source["title"], source["dir"])
                    + ("\n\n我的补充：\n" + op["note"] if op.get("note") else ""), "tool": source["tool"], "dir": source["dir"], "title": source["title"]}
        if action == "session_say":
            return {"status": "accepted", "sent": True, "now": True, "way": "hook", "state": "handed", "message": op["id"]}
        # a new conversation: a terminal is started (nothing runs in it here), or a desktop app is handed the first words
        if action == "start":
            return {}
        if action == "app_open":
            return {"status": "handed_off", "tool": op["tool"], "sent": False, "message": "已交给 %s 桌面应用。请在电脑上确认项目和草稿，内容尚未发送。" % {"codex": "Codex", "claude": "Claude"}[op["tool"]]}
        if action == "project_add":
            name = op.get("name") or op["path"].replace("\\", "/").rstrip("/").split("/")[-1]
            self.info["workspaces"] = self.info["workspaces"] + [name]
            self.info["projects"] = self.info.get("projects", []) + [{"name": name, "path": op["path"]}]
            return {}
        raise RemoteError("这里只是画图")


class Browser:
    """A headless browser, driven over its own debugging pipe: a page at a phone's size, or one as wide as a figure."""

    def __init__(self, chrome, temporary):
        self.process = subprocess.Popen([chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", "--remote-debugging-port=0", "--remote-allow-origins=*",
                                         "--user-data-dir=" + str(Path(temporary) / "browser"), "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        active = Path(temporary) / "browser" / "DevToolsActivePort"
        for _ in range(100):
            try:
                port = int(active.read_text().splitlines()[0])
                break
            except (OSError, IndexError, ValueError):
                pass  # Chrome creates/locks this file before both lines have been written on Windows.
            time.sleep(0.1)
        else:
            self.process.terminate()
            self.process.wait(timeout=10)
            raise RuntimeError('Chrome did not expose its debugging port')
        connection = http.client.HTTPConnection("127.0.0.1", port)
        connection.request("PUT", "/json/new?about:blank")
        page = json.loads(connection.getresponse().read()); connection.close()
        self.pipe, self.sequence = Socket("http://127.0.0.1:%d" % port, "/devtools/page/" + page["id"], ""), 0
        self.ask("Page.enable"); self.ask("Runtime.enable")

    def ask(self, method, **params):
        self.sequence += 1
        self.pipe.send({"id": self.sequence, "method": method, "params": params})
        while True:
            message = self.pipe.receive(30)
            if message.get("id") == self.sequence:
                assert "error" not in message, message
                return message.get("result", {})

    def value(self, code):
        result = self.ask("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in result, result
        return result.get("result", {}).get("value")

    def until(self, code, what):
        for _ in range(150):
            if self.value(code):
                return
            time.sleep(0.1)
        raise AssertionError(what)

    def open(self, url, ready, what, **screen):
        self.ask("Emulation.setDeviceMetricsOverride", **(screen or PHONE))
        self.ask("Page.navigate", url=url)
        self.until(ready, what)
        time.sleep(0.5)

    def picture(self, path, whole=False, clear=False):
        if clear:
            self.ask("Emulation.setDefaultBackgroundColorOverride", color={"r": 0, "g": 0, "b": 0, "a": 0})
        shot = self.ask("Page.captureScreenshot", format="png", captureBeyondViewport=whole)
        Path(path).write_bytes(base64.b64decode(shot["data"]))

    def close(self):
        self.pipe.close(); self.process.terminate(); self.process.wait(timeout=10)


def shots(browser, played):
    """The phone's pages as they are: the first page, a conversation at work, and the sheet for a new task."""
    browser.open(played.origin + "/", "document.querySelectorAll('.card, .task, article').length > 3 || document.body.innerText.includes('部署到测试环境')", "the first page")
    browser.picture(OUT / "overview.png")
    browser.open(played.origin + "/?project=web-shop", "!document.getElementById('project').hidden && document.querySelectorAll('#launch button').length === 2", "one project")
    browser.picture(OUT / "project.png")
    browser.open(played.origin + "/?tab=together", "document.querySelectorAll('#chains .card, #schedules .card').length >= 4", "the tab of conversations working together")
    browser.picture(OUT / "together.png")
    # (a taller screen for this one, so that the days are in the picture with today's figures)
    browser.open(played.origin + "/?tab=me&stats=1", "document.querySelectorAll('#me .day').length === 7 && !!document.querySelector('#computer')", "the tab of the owner's work", **dict(PHONE, height=940))
    browser.picture(OUT / "me.png")
    browser.open(played.origin + "/?tab=tasks&take=" + FIXING, "document.querySelector('#sheet .state') && document.querySelector('#sheet .said')?.textContent.includes('formatPrice')", "a conversation's window")
    browser.value("(() => { const said = document.querySelector('#sheet .said'); said.scrollTop = said.scrollHeight; })()")
    time.sleep(0.4)
    browser.picture(OUT / "look.png")
    browser.open(played.origin + "/?tab=tasks&new=1", "document.querySelector('#sheet[open] h3')?.textContent === '新建对话'", "the sheet of a new conversation")
    browser.picture(OUT / "new-task.png")
    # the first page in a dark look; the look is kept by the browser, so the light one is put back after the picture
    browser.open(played.origin + "/?tab=tasks&skin=night", "document.body.innerText.includes('部署到测试环境')", "the first page, dark")
    browser.picture(OUT / "list-dark.png")
    browser.open(played.origin + "/?tab=tasks&skin=paper", "document.body.innerText.includes('部署到测试环境')", "the light look again")


def terminal(browser, temporary):
    """The terminal page with a terminal that really runs: a relay and the computer's own program on this computer
    for the moment (build it first), in a folder made for it, with homes of the tools that hold nothing."""
    import secrets
    from made_up import Homes
    port, password = 8739, "test-" + secrets.token_hex(8)
    data, project = Path(temporary) / "agent", Path(temporary) / "projects" / "web-shop"
    data.mkdir(); project.mkdir(parents=True)
    homes = Homes(temporary)
    (data / "config.json").write_text(json.dumps({"Server": "http://127.0.0.1:%d" % port, "RemoteEnabled": True, "RemoteMaxMode": "full", "RemoteDirs": ["web-shop=%s" % project]}), encoding="utf-8")
    relay = subprocess.Popen([sys.executable, str(ROOT / "relay" / "server.py"), "--port", str(port), "--data", str(Path(temporary) / "relay-data")],
                             env=dict(homes.environment(), RCLI_PASSWORD=password), stdout=subprocess.DEVNULL)
    program = ROOT / "agent-windows" / "bin" / "RemoteCliAgent.exe"
    subprocess.run([str(program), "--set-password", str(data)], input=password.encode(), check=True)
    agent = subprocess.Popen([str(program), "--data", str(data)], env=homes.environment())
    cookie = {}

    def call(path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        body = None if payload is None else json.dumps(payload).encode()
        connection.request("POST" if body is not None else "GET", path, body=body, headers=dict(cookie, **({"Content-Type": "application/json"} if body is not None else {})))
        reply = connection.getresponse()
        text = reply.read()
        if reply.getheader("Set-Cookie"):
            cookie["Cookie"] = reply.getheader("Set-Cookie").split(";")[0]
        assert reply.status == 200, (path, reply.status, text[:200])
        return json.loads(text)

    try:
        for _ in range(40):
            try:
                call("/api/login", {"password": password})
                break
            except OSError:
                time.sleep(0.5)
        for _ in range(60):
            if call("/api/terminal")["device"]["workspaces"]:
                break
            time.sleep(0.5)
        started = call("/api/terminal", {"action": "start", "id": secrets.token_hex(16), "tool": "shell", "dir": "web-shop"})["terminal"]
        time.sleep(3.5)
        call("/api/terminal", {"action": "rename", "id": secrets.token_hex(16), "terminal": started, "title": "跑一遍结算页的测试"})
        lines = ("function prompt { 'PS web-shop> ' }; Clear-Host; 'PS web-shop> npm test -- cart'; ''; "
                 "Write-Host ' PASS ' -ForegroundColor Black -BackgroundColor Green -NoNewline; ' cart/formatPrice.test.js'; '   keeps two decimals (3 ms)'; '   rounds half up (1 ms)'; "
                 "Write-Host ' PASS ' -ForegroundColor Black -BackgroundColor Green -NoNewline; ' cart/coupon.test.js'; '   applies one coupon per order (2 ms)'; ''; "
                 "Write-Host 'Tests:       ' -NoNewline; Write-Host '14 passed' -ForegroundColor Green -NoNewline; ', 14 total'; 'Time:        2.41 s'; ''")
        call("/api/terminal", {"action": "input", "id": secrets.token_hex(16), "terminal": started, "data": lines + chr(13)})
        time.sleep(3)
        origin = "http://127.0.0.1:%d" % port
        browser.open(origin + "/#p=" + password, "document.body.innerText.includes('web-shop')", "signed in")
        # (drawn once the terminal holds what was typed: its screen is read from the page, then drawn anew for the picture)
        held = "!!window.TerminalUI && (t => { const b = t.buffer.active; let said = ''; for (let y = 0; y < t.rows; y++) said += b.getLine(b.baseY + y).translateToString(true); return said.includes('14 passed'); })(TerminalUI.terminal)"
        browser.open(origin + "/terminal/?id=" + started, held, "the terminal page with its screen")
        browser.value("(TerminalUI.terminal.refresh(0, TerminalUI.terminal.rows - 1), new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))")
        time.sleep(2)
        browser.picture(OUT / "terminal.png")
    finally:
        agent.kill(); relay.kill()
        time.sleep(1)


def figures(browser):
    """The explained figures: each a page of its own in docs/images/src (its <main data-width> says how wide it is
    laid out), drawn at twice that size on a clear ground."""
    import re
    for page in sorted(SRC.glob("*.html")):
        width = int(re.search(r'data-width="(\d+)"', page.read_text(encoding="utf-8")).group(1))
        browser.open(page.as_uri(), "document.fonts.status === 'loaded' && Array.from(document.images).every(image => image.complete && image.naturalWidth > 0)", page.name,
                     width=width, height=900, deviceScaleFactor=2, mobile=False)
        high = int(browser.value("Math.ceil(document.querySelector('main').getBoundingClientRect().height)"))
        browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=high, deviceScaleFactor=2, mobile=False)
        time.sleep(0.3)
        browser.picture(OUT / (page.stem + ".png"), clear=True)
        print("figure", page.stem + ".png", "%dx%d" % (width * 2, high * 2))


def main():
    chrome, only = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
    with tempfile.TemporaryDirectory(prefix="remote-ai-pictures-", ignore_cleanup_errors=True) as temporary:
        played, browser = Played(temporary), Browser(chrome, temporary)
        try:
            if only in ("", "shots"):
                shots(browser, played)
            if only in ("", "terminal"):
                # (a browser of its own: one that has drawn other pages before leaves the terminal's canvas empty in a picture)
                with tempfile.TemporaryDirectory(prefix="remote-ai-terminal-", ignore_cleanup_errors=True) as apart:
                    fresh = Browser(chrome, apart)
                    try:
                        terminal(fresh, apart)
                    finally:
                        fresh.close()
            if only in ("", "figures"):
                figures(browser)
        finally:
            browser.close(); played.close()


if __name__ == "__main__":
    main()
