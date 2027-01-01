"""Robots through the real relay and the Windows agent just built, with stand-ins for the tools: begun by hand and at
their time, in conversations of their own; one that gives work to another AI through the real MCP bridge; one with
nothing to tell; one that waits for its owner and is stopped; one that goes on in the same conversation; and what is
kept when the program is started anew.

    python tests/robots_e2e_check.py [<folder with RemoteCliAgent.exe>]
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
sys.path.insert(0, str(ROOT / "tests"))
from agent_build import built_agent       # noqa: E402
from made_up import Homes       # noqa: E402


def main():
    program = built_agent(sys.argv[1] if len(sys.argv) > 1 else None)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0)); port = reserved.getsockname()[1]
    password = "test-" + secrets.token_hex(8)
    temp = tempfile.TemporaryDirectory(prefix="remote-ai-robots-e2e-", ignore_cleanup_errors=True)
    base = Path(temp.name)
    data, prompts = base / "agent", base / "prompts.jsonl"
    folders = {name: base / "projects" / name for name in ("web-shop", "thesis", "notes", "tools", "nightly")}
    for folder in (data, *folders.values()):
        folder.mkdir(parents=True)
    homes = Homes(temp.name)
    environment = homes.environment(RCLI_PASSWORD=password, STANDIN_PROMPT_LOG=str(prompts), STANDIN_TEAM_AUTO="1")
    tools = homes.stand_ins(temp.name)
    for name in ("claude", "codex", "agy"):
        (tools / (name + ".cmd")).write_text('@if "%%1"=="--help" (echo stand-in) else ("%s" "%s" %s %%*)\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py", name), encoding="mbcs")
    environment["PATH"] = str(tools) + ";" + environment["PATH"]
    (data / "config.json").write_text(json.dumps({"Server": "http://127.0.0.1:%d" % port, "RemoteEnabled": True, "RemoteMaxMode": "full",
                                                  "RemoteDirs": [name + "=" + str(folder) for name, folder in folders.items()]}), encoding="utf-8")
    relay = subprocess.Popen([sys.executable, str(ROOT / "relay" / "server.py"), "--port", str(port), "--data", str(base / "relay")], env=environment, stdout=subprocess.DEVNULL)
    subprocess.run([str(program), "--set-password", str(data)], input=password.encode(), check=True)
    agent, cookie = subprocess.Popen([str(program), "--data", str(data)], env=environment), {}
    try:
        def call(path, payload=None, expect=200):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            body = None if payload is None else json.dumps(payload).encode()
            connection.request("POST" if body is not None else "GET", path, body=body, headers=dict(cookie, **({"Content-Type": "application/json"} if body else {})))
            reply = connection.getresponse(); text = reply.read()
            if reply.getheader("Set-Cookie"):
                cookie["Cookie"] = reply.getheader("Set-Cookie").split(";")[0]
            assert reply.status == expect, (path, payload, reply.status, text[:300].decode("utf-8", "replace"))
            return json.loads(text)

        def work(action, expect=200, **more):
            return call("/api/work", dict({"id": secrets.token_hex(16), "action": action}, **more), expect)

        def until(what, found, seconds=40):
            end = time.time() + seconds
            while time.time() < end:
                value = found()
                if value:
                    return value
                time.sleep(.2)
            raise AssertionError((what, work("robots")))

        def online():
            for _ in range(80):
                try:
                    device = call("/api/terminal")["device"]
                    if device["online"] and "robots" in device.get("features", []) and {"claude", "codex", "agy"} <= set(device["tools"]):
                        return
                except OSError:
                    pass
                time.sleep(.25)
            raise AssertionError("the agent never came online with robots")

        def made(name, tool, folder, text, **more):
            item = dict({"id": secrets.token_hex(16), "name": name, "tool": tool, "dir": folder, "text": text, "kind": "daily", "time": "03:00", "on": True}, **more)
            return work("robot_set", item=item)["robot"]

        one = lambda robot: next(r for r in work("robots")["robots"] if r["id"] == robot["id"])
        runs = lambda robot: work("robot_runs", robot=robot["id"])["runs"]
        ended = lambda robot, count=1: until(robot["name"] + " is done", lambda: (lambda r: r["runs"] == count and r["state"] == "idle" and runs(r))(one(robot)))
        said = lambda tool: [entry for entry in map(json.loads, prompts.read_text(encoding="utf-8").splitlines()) if entry["tool"] == tool]
        terminal = lambda run: next((t for t in call("/api/terminal")["terminals"] if t["id"] == run["terminal"] and t["state"] == "running"), None)

        for _ in range(60):
            try:
                call("/api/login", {"password": password}); break
            except OSError:
                time.sleep(.5)
        online()

        # begun by hand: a conversation of its own in the project, and what it said is kept
        checks = made("每日检查", "codex", "web-shop", "看看测试有没有失败。")
        assert checks["state"] == "idle" and checks["last"] is None and checks["next"] > time.time() * 1000, checks
        assert work("robot_run", robot=checks["id"])["robot"]["state"] == "running"
        run = ended(checks)[0]
        assert (run["state"], run["trigger"], run["note"]) == ("done", "hand", "已检查 3 个文件，一切正常。") and "测试全部通过" in run["result"] and run["session"], run
        shown = until("its conversation is open for an answer", lambda: terminal(run))
        assert shown["dir"] == "web-shop" and shown["form"] == "chat" and shown["tool"] == "codex", shown
        words = said("codex")[-1]["text"]
        assert words.startswith("【自动任务】这是自动任务“每日检查”") and "看看测试有没有失败。" in words and "由我手动启动" in words and "delegate_task" not in words, words

        # agy by itself at its time, with nothing to tell: its conversation is closed again
        due = int(time.time() * 1000) + 2500
        quiet = made("文献更新", "agy", "thesis", "有没有新文献，只在有变化时说。", quiet=True, kind="once", at=due)
        run = ended(quiet)[0]
        assert run["state"] == "quiet" and run["trigger"] == "time" and run["result"] == "" and 0 <= run["at"] - due < 20000, (run, due)
        until("the quiet conversation is closed", lambda: not terminal(run))
        assert one(quiet)["on"] is False and "NO_REPLY" in said("agy")[-1]["text"]

        # Codex gives a piece to agy through the bridge, and tells its owner after the result came back
        leads = made("夜间分工", "codex", "nightly", "完成待办里的第一件事。", crew=["agy"])
        work("robot_run", robot=leads["id"])
        run = ended(leads)[0]
        assert run["state"] == "done" and run["result"] == "成员的改动已合并，检查全部通过。", run
        assert "delegate_task" in [e["text"] for e in said("codex") if "夜间分工" in e["text"]][0]
        assert any("实现并自测目标改动" in entry["text"] for entry in said("agy")), said("agy")
        assert any(entry["text"].startswith("【子任务结果】") for entry in said("codex"))

        # Claude Code asks before a command: the robot waits for its owner, and is stopped
        waits = made("慢检查", "claude", "tools", "慢慢看一遍。")
        work("robot_run", robot=waits["id"])
        until("it waits for its owner", lambda: one(waits)["state"] == "confirm")
        assert "正在执行" in work("robot_run", 400, robot=waits["id"])["error"]
        assert "请先停止" in work("robot_remove", 400, robot=waits["id"])["error"]
        work("robot_stop", robot=waits["id"])
        assert ended(waits)[0]["state"] == "stopped"

        # one that goes on in the same conversation
        keeps = made("接着做", "codex", "notes", "接着上次的进度往下做。", keep=True)
        work("robot_run", robot=keeps["id"]); first = ended(keeps)[0]
        work("robot_run", robot=keeps["id"]); second = ended(keeps, 2)[0]
        assert second["session"] == first["session"] and second["state"] == "done", (first, second)

        # started anew in the middle of a run: the run is told as broken off, everything else is kept
        work("robot_run", robot=waits["id"])
        until("at work again", lambda: one(waits)["state"] == "confirm")
        before = {r["id"]: r for r in work("robots")["robots"]}
        agent.kill(); agent.wait()
        agent = subprocess.Popen([str(program), "--data", str(data)], env=environment)
        time.sleep(1); online()
        broken = until("the broken run is told", lambda: (lambda r: r["state"] == "idle" and r)(one(waits)))
        assert broken["last"]["state"] == "failed" and broken["last"]["note"], broken
        after = {r["id"]: r for r in work("robots")["robots"]}
        assert {k: {f: v[f] for f in ("name", "text", "next", "runs", "crew")} for k, v in after.items()} == {k: {f: v[f] for f in ("name", "text", "next", "runs", "crew")} for k, v in before.items()}
        assert runs(leads)[0]["result"] == "成员的改动已合并，检查全部通过。"

        # refused in words, and removed
        assert "没有报告这个项目" in work("robot_set", 400, item={"id": "a" * 32, "name": "x", "tool": "codex", "dir": "elsewhere", "text": "x", "kind": "every", "minutes": 60, "on": True})["error"]
        for robot in after.values():
            work("robot_remove", robot=robot["id"])
        assert work("robots")["robots"] == []
        print("robots: by hand, at its time, another AI commanded through the bridge, quiet, waiting and stopped, the same conversation, a program started anew, refusals and removal passed")
    finally:
        for process in (agent, relay):
            process.kill(); process.wait()
        homes.close(); temp.cleanup()


if __name__ == "__main__":
    main()
