"""A computer as it stands after weeks of use, for looking at the lists: collaborations at work, asking, failed and long
done, conversations left open, one piece of a task that failed, and a long history. Serves the real pages (web/) and
answers what they, the console and the Android app ask; what is pressed changes the lists as the computer would.

    python tests/messy_day.py [port]        # then open http://127.0.0.1:<port>/console/ or /
"""
import http.server
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
HOUR = 3600
PROJECTS = ["10-remote-cli", "05-探针", "07-GPT反代", "05 ZY", "06 数据分析", "03-博客"]
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".webp": "image/webp", ".svg": "image/svg+xml",
         ".woff2": "font/woff2", ".json": "application/json", ".webmanifest": "application/manifest+json"}


def number(n):
    return "%032x" % n


class Day:
    def __init__(self, now=None):
        self.now, self.rev, self.lock = now or time.time(), 1, threading.Lock()
        self.asked = []         # every operation the pages sent, for the checks
        ago = lambda hours: int(self.now - hours * HOUR)
        ms = lambda hours: int((self.now - hours * HOUR) * 1000)

        def task(n, title, tool, state, said="", **more):
            return dict({"task_id": "t%d" % n, "title": title, "tool": tool, "state": state, "said": said, "session": "child-%d" % n, "terminal": "", "started": ago(1)}, **more)

        def team(n, goal, project, status, hours, tools=("claude", "codex"), tasks=(), **more):
            state = {"waiting": "running", "running": "running", "paused": "paused", "failed": "failed", "done": "done"}[status]
            tasks = list(tasks)
            counts = {"running": sum(t["state"] == "running" for t in tasks), "waiting": sum(t["state"] == "waiting" for t in tasks),
                      "failed": sum(t["state"] == "failed" for t in tasks), "done": sum(t["state"] == "completed" for t in tasks), "total": len(tasks)}
            return dict({"id": number(n), "dir": project, "dirs": [project], "goal": goal, "title": "", "mode": "lead", "state": state, "status": status, "phase": "",
                         "note": "", "updated": ago(hours), "tools": list(tools), "models": {}, "awaited": [], "autonomy": "auto", "task_counts": counts, "archived": False,
                         "merged": [], "former": [], "leader": {"tool": tools[0], "session": "lead-%d" % n, "terminal": ""}, "tasks": tasks,
                         "log": [{"at": ago(hours + 1), "who": "goal", "text": goal}]}, **more)

        self.teams = [
            team(1, "目前在线观影存在以下的问题 1不同服的差异很大，按什么顺序推荐 2 增加一个CF线路", "05-探针", "waiting", .2, phase="decision", title="观影线路：排序与新增 CF 线路",
                 tasks=[task(1, "核对各服延迟差异", "codex", "completed", "三台服务器的首播延迟已测完"), task(2, "部署 CF 线路", "claude", "completed", "已部署到预备环境")],
                 log=[{"at": ago(3), "who": "goal", "text": "在线观影"}, {"at": ago(.2), "who": "leader", "text": "CF 线路已在预备环境跑通，是否切到线上？切换约 10 秒，可随时切回。"}]),
            team(2, "手机端太丑了，重做任务页，能删能清", "10-remote-cli", "running", .05, title="重做手机任务页",
                 tasks=[task(3, "任务行改为紧凑样式", "claude", "running", "正在改 Workbench.java"), task(4, "归档与撤销接口", "codex", "completed", "接口与测试已完成"),
                        task(5, "手机宽度截图比对", "agy", "failed", "额度已用完，截图只完成 3/8 张")]),
            team(3, "把导师意见逐条改进论文讨论部分", "05 ZY", "paused", 2, title="论文讨论部分修改", retry_at=int(self.now + 2 * HOUR), note="Claude 额度用完",
                 tasks=[task(6, "核对引用", "codex", "completed", "42 条引用已核对")]),
            team(4, "服务器备份迁到新机", "05-探针", "failed", 5, title="备份迁移到新服务器", note="新机 SSH 连不上，已试 3 次",
                 tasks=[task(7, "迁移备份定时器", "codex", "failed", "ssh: connect timed out")]),
        ]
        done = [("修改优化remoteai的功能 比如为什么 我在Agent里修改一个很明显的另一个对话或者项目的内容它不知道", "10-remote-cli", "跨对话补充能找到原任务", 18),
                ("帮我看看为什么首页加载这么慢，能不能快一点", "03-博客", "首页加载提速", 26), ("反代报错 502 排查一下", "07-GPT反代", "排查反代 502", 30),
                ("基线表重跑", "06 数据分析", "重跑基线特征表", 47), ("审核影院 v115 开片换台", "05-探针", "审核影院 v115 换台", 50),
                ("发布 2.11.5", "10-remote-cli", "发布 v2.11.5", 52), ("把终端字体改小", "10-remote-cli", "终端字号设置", 74), ("写一篇进展", "03-博客", "整理十二月进展", 120)]
        self.teams += [team(10 + i, goal, project, "done", hours, title=title, tasks=[task(20 + i, "执行", "codex", "completed", "完成")],
                            log=[{"at": ago(hours), "who": "leader", "text": "已完成并通过检查。"}]) for i, (goal, project, title, hours) in enumerate(done)]

        def terminal(n, title, tool, project, phase, hours, **more):
            return dict({"id": number(100 + n), "title": title, "tool": tool, "form": "chat", "state": "running", "phase": phase, "status": "", "dir": project, "folder": "C:/Work/" + project,
                         "created": ms(hours + 2), "phase_at": ms(hours), "seen_at": ms(0), "session": "talk-%d" % n, "said": "", "done": phase == "idle", "seq": 1, "cols": 80, "rows": 24}, **more)
        self.terminals = [
            terminal(1, "升级依赖到最新版", "codex", "03-博客", "confirm", .1, approval={"id": "ask-1", "text": "npm install --save-dev vite@7"}, ask="npm install --save-dev vite@7", said="需要安装 vite 7"),
            terminal(2, "整理回归结果表", "claude", "06 数据分析", "busy", .02, said="正在核对第 3 张表的置信区间"),
            terminal(3, "登录页文案要不要改", "claude", "03-博客", "idle", 1, done=False, said="两种写法都可以，你倾向哪一种？"),
            terminal(4, "目标：修改优化remoteai的功能 比如为什么我在Agent里", "claude", "10-remote-cli", "idle", 31, said="改动已经提交。"),
            terminal(5, "26-12稿件结论与创新点", "claude", "05 ZY", "idle", 40, said="讨论里的 B、P 已经删好"),
            terminal(6, "看一下服务器余量", "agy", "05-探针", "idle", 55, said="两台余量不足 20%"),
        ]
        self.sessions = [dict({"id": "talk-%d" % (200 + i), "title": title, "tool": tool, "dir": project, "folder": "C:/Work/" + project, "live": live, "now": False, "status": "", "kind": kind, "origin": kind if live else "",
                               "updated": ms(hours), "last": last, "pinned": False, "hidden": False, "reach": [], "host": "shared" if live else ""})
                         for i, (title, tool, project, hours, live, kind, last) in enumerate([
                             ("Review cinema server deployment", "agy", "05-探针", 12, True, "Antigravity 桌面版", "部署检查完成"),
                             ("修改开题报告并根据导师意见完善", "agy", "06 数据分析", 9, False, "终端", "已交付最终上传版 PDF"),
                             ("GPT 反代的并发上限", "codex", "07-GPT反代", 20, True, "Codex 桌面版", "当前上限 64"),
                             *[("历史对话 %d" % n, ("claude", "codex")[n % 2], PROJECTS[n % 6], 60 + n * 7, False, "终端", "已结束") for n in range(1, 24)]])]
        self.robots = [{"id": number(900), "name": "每日服务器巡检", "text": "检查各服务器", "tool": "codex", "dir": "05-探针", "dirs": ["05-探针"], "on": True, "state": "idle", "next": int(self.now + 9 * HOUR),
                        "last": {"state": "done", "at": ago(15), "ended": ago(15), "note": "6 台正常", "tool": "codex", "session": ""}}]

    def features(self):
        return ["chat", "chat-agy", "work", "teams", "teams-v2", "teams-status", "teams-models", "teams-answer", "robots", "marks", "delete", "end", "peek", "reach", "files", "projects", "chains", "organize", "tidy"]

    def view(self):
        cards = [{k: v for k, v in t.items() if k not in ("tasks", "log")} for t in self.teams]
        return {"rev": self.rev, "device": {"online": True, "enabled": True, "instance": "messy", "environment_id": "messy", "tools": ["claude", "codex", "agy"], "features": self.features(), "workspaces": PROJECTS,
                                            "projects": [{"name": p, "path": "C:/Work/" + p, "fixed": True, "exists": True, "updated": int(self.now * 1000), "live": False, "tools": ["claude", "codex"], "kinds": ["终端"]} for p in PROJECTS],
                                            "team_cards": cards, "candidates": [], "routes": [], "version": "2.13.0", "seen": int(time.time()), "auto_archive": 3,
                                            "quotas": [{"tool": "claude", "at": int(self.now * 1000), "why": "", "windows": [{"name": "5 小时", "used": 62, "resets": int(self.now + 2 * HOUR)}]},
                                                       {"tool": "codex", "at": int(self.now * 1000), "why": "", "windows": [{"name": "5 小时", "used": 18, "resets": int(self.now + 3 * HOUR)}]}]},
                "terminals": self.terminals, "sessions": self.sessions}

    def work(self, op):
        act = op.get("action")
        if act == "teams":
            return {"teams": self.teams}
        if act == "robots":
            return {"robots": self.robots}
        if act in ("schedules", "chains"):
            return {act: []}
        team = next((t for t in self.teams if t["id"] == op.get("team")), None)
        if act == "team_archive":
            team["archived"] = op["on"]
        elif act == "team_remove":
            self.teams.remove(team)
        elif act == "team_say" and team:
            next((t for t in team["tasks"] if t["task_id"] == op.get("target")), {}).update(state="running", said="")
            team.update(status="running", phase="")
        elif act == "team_swap":
            next(t for t in team["tasks"] if t["task_id"] == op["role"]).update(state="running", said="", tool=op["tool"])
            team.update(status="running", state="running")
        return {"team": team} if team else {}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    day = None

    def log_message(self, *args):
        pass

    def said(self, body, kind="application/json", status=200):
        body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text") or "json" in kind else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.path.startswith("/api/login"):
            self.send_header("Set-Cookie", "rcli=messy; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/session":
            return self.said({"signed_in": True, "version": "2.13.0"})
        if url.path == "/api/terminal":
            rev = parse_qs(url.query).get("rev")
            for _ in range(80 if rev and rev[0] == str(self.day.rev) else 0):
                time.sleep(.1)
                if rev[0] != str(self.day.rev):
                    break
            return self.said(self.day.view())
        if url.path.startswith("/api/"):
            return self.said({"error": "不支持此操作"}, status=404)
        file = (ROOT / "web" / url.path.lstrip("/")).resolve()
        file = file / "index.html" if file.is_dir() else file
        if ROOT / "web" not in file.parents or not file.is_file():
            return self.said({"error": "not found"}, status=404)
        self.said(file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))

    def do_POST(self):
        op = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        day, path = self.day, urlparse(self.path).path
        if path == "/api/login":
            return self.said({"ok": True})
        with day.lock:
            if op.get("action") not in ("teams", "robots", "team_models"):
                day.asked.append(dict(op, path=path)); day.rev += 1
            if path == "/api/work":
                return self.said(day.work(op))
            if path == "/api/conversation" and op.get("action") == "mark":
                for s in day.sessions:
                    if s["id"] == op["session"]:
                        s.update({k: op[k] for k in ("pinned", "hidden") if k in op})
            elif path == "/api/conversation" and op.get("action") == "delete":
                day.sessions[:] = [s for s in day.sessions if s["id"] != op["session"]]
            elif path == "/api/terminal" and op.get("action") in ("close", "remove"):
                day.terminals[:] = [t for t in day.terminals if t["id"] != op["terminal"]]
            elif path == "/api/conversation" and op.get("action") == "read":
                return self.said({"messages": [], "rev": "1"})
        self.said({"state": "done", "ok": True})


def serve(port=0):
    """(the server, already answering; its day)"""
    day = Day()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), type("Here", (Handler,), {"day": day}))
    server.daemon_threads = True
    server.handle_error = lambda *_: None        # (a page that is left drops what it was waiting for)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, day


if __name__ == "__main__":
    here, _ = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8766)
    print("http://127.0.0.1:%d" % here.server_port, flush=True)
    threading.Event().wait()
