"""A stand-in for Claude Code in its stream-json mode, for `codex app-server` and for `agy acp`, speaking each one's protocol in the
shapes recorded from the real tools (Claude Code 2.1.283, Codex 0.163.0): what a conversation run by the computer
(agent-windows/Chats.cs, agent-linux/agent.py) is checked against. Every turn goes the same way: it says a few
words in pieces, wants to run one command and asks first, prints what the command printed, and says it is done. A
message with "慢" in it runs a command that only ends when the turn is stopped; one with "后台" (Claude Code) sends a
command to the background, ends the turn, and goes on by itself when the command ends.

    python chat_standin.py claude -p --input-format stream-json ... --session-id <id>
    python chat_standin.py codex app-server
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

out_lock = threading.Lock()


def record_standin(env_key, entry):
    path = os.environ.get(env_key)
    if not path:
        return
    with out_lock:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def append_transcript(path, entry):
    if not path:
        return
    with out_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def claude_transcript_path(session, cwd):
    if not os.environ.get("STANDIN_SAVE_TRANSCRIPT") or not session:
        return None
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
    proj = re.sub(r"[^a-zA-Z0-9]", "-", os.path.abspath(cwd or os.getcwd()))
    return base / "projects" / proj / ("%s.jsonl" % session)


def codex_transcript_path(session):
    if not os.environ.get("STANDIN_SAVE_TRANSCRIPT") or not session:
        return None
    base = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    sessions_dir = base / "sessions"
    if sessions_dir.is_dir():
        existing = list(sessions_dir.rglob("rollout-*%s.jsonl" % session))
        if existing:
            return existing[0]
    return sessions_dir / "2026" / "11" / "27" / ("rollout-2026-11-27T12-00-00-%s.jsonl" % session)


def put(message):
    with out_lock:
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def lines():
    for raw in sys.stdin.buffer:
        try:
            yield json.loads(raw.decode("utf-8"))
        except ValueError:
            continue


# ---- Claude Code
def in_team(text):
    """Whether the words are a collaboration's or a task's, where the check wants those answered at once."""
    return bool(os.environ.get("STANDIN_TEAM_AUTO")) and any(mark in text for mark in ("【协作任务", "【子任务", "【用户", "【成员"))


def robot_says(text):
    """What a robot's run (agent-windows/Robots.cs) answers at once; None for one that works like any other turn ("慢")."""
    if "【自动任务】" not in text or "慢" in text:
        return None
    return "NO_REPLY" if "只在有变化时说" in text else "已检查 3 个文件，一切正常。\n\n依据：测试全部通过。"


def give_out(args, task):
    """Calls `delegate_task` as Codex does: through the bridge its command line names (Peers.cs). What it answered."""
    given = {}
    for one in args:
        found = re.match(r"mcp_servers\.\w+\.(command|args)=(.*)", one, re.S)
        if found:
            given[found[1]] = re.findall(r"'([^']*)'", found[2])
    if "--mcp-config" in args:      # Claude Code is given it in a file
        server = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text(encoding="utf-8"))["mcpServers"]["remote_ai"]
        given = {"command": [server["command"]], "args": server["args"]}
    bridge = subprocess.Popen(given["command"] + given["args"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
    try:
        for number, method, params in ((1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "standin", "version": "1"}}),
                                       (2, "tools/call", {"name": "delegate_task", "arguments": task})):
            bridge.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
            bridge.stdin.flush()
            answer = json.loads(bridge.stdout.readline())
        return answer["result"]["content"][0]["text"]
    finally:
        bridge.kill()


def journey_leads(args, text, heard):
    """A leader for tests/journey_check.py: gives two pieces out, asks its owner once both are in, then hands the work in."""
    if "【协作任务 · 领队】" in text:
        give_out(args, {"task": "核对切换线路时播放是否连续", "title": "核对播放连续性", "tool": "claude"})
        give_out(args, {"task": "测试备用线路是否可用", "title": "测试备用线路", "tool": "claude"})
        return "两项已派出：核对播放连续性、测试备用线路。"
    if "同意" in text and heard.get("asked") and "【用户" in text:
        return "已切换到 CF 线路，切换时播放不断流。\n\n改动：player.js\n证据：两项测试通过\n未验证：真机播放"
    for title in ("核对播放连续性", "测试备用线路"):
        if "【子任务结果】" in text and title in text:
            heard[title] = True
    if heard.get("核对播放连续性") and heard.get("测试备用线路") and not heard.get("asked"):
        heard["asked"] = True
        return "TEAM: WAIT\n两项都通过。是否切换到 CF 线路并执行 `git push origin main`？"
    return "已记下，等子任务交回。"


def claude(args):
    if "/usage" in args:
        if os.getenv("LIMIT_CASE") == "refresh":
            record_standin("STANDIN_USAGE_LOG", {"tool": "claude"})
            time.sleep(.35)
            reset = time.strftime("%b %d, %I:%M%p", time.localtime(time.time() + 3600))
            put({"local_command": "usage", "result": "Current session: 100% used · resets " + reset})
        return
    record_standin("STANDIN_MODEL_LOG", args)
    session = args[args.index("--session-id") + 1] if "--session-id" in args else args[args.index("--resume") + 1]
    transcript = claude_transcript_path(session, os.getcwd())
    answers, stop, turns, peer_turns = {}, threading.Event(), [], [0]

    def said(text):
        message = "msg_" + uuid.uuid4().hex[:12]
        put({"type": "assistant", "message": {"id": message, "content": [{"type": "text", "text": text}]}})

    def peer_reply(text):
        peer_turns[0] += 1
        asked = text.splitlines()[-1]
        record_standin("STANDIN_PEER_LOG", {"event": "asked", "pid": os.getpid(), "question": asked})
        deep = re.search(r"深读 (\d+) 秒", asked)
        if deep:        # says something first, looks at a file, and answers after that long unless it is stopped
            said("初步判断：锁的顺序可能有问题。")
            use = "toolu_" + uuid.uuid4().hex[:10]
            put({"type": "assistant", "message": {"id": "msg_" + uuid.uuid4().hex[:12], "content": [{"type": "tool_use", "id": use, "name": "Read", "input": {"file_path": "Peers.cs"}}]}})
            if "中途退出" in asked:
                time.sleep(0.5)
                os._exit(3)
            if stop.wait(int(deep[1])):
                record_standin("STANDIN_PEER_LOG", {"event": "stopped", "pid": os.getpid(), "question": asked})
                return interrupted(use, "interrupted")
            put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "ok", "is_error": False}]}})
        if "长回答" in asked:
            reply = "\n".join("第 %d 条：锁的边界说明🔒。" % n for n in range(1, 701))
        elif "要求改文件" in text:
            use = "toolu_" + uuid.uuid4().hex[:10]
            put({"type": "assistant", "message": {"id": "msg_" + uuid.uuid4().hex[:12], "content": [{"type": "tool_use", "id": use, "name": "Edit", "input": {"file_path": "a.txt"}}]}})
            req = "req-" + uuid.uuid4().hex[:8]
            answered = threading.Event()
            answers[req] = [answered, None]
            put({"type": "control_request", "request_id": req, "request": {"subtype": "can_use_tool", "tool_name": "Edit", "display_name": "Edit", "input": {"file_path": "a.txt"}, "description": "Edit a.txt"}})
            answered.wait(10)
            dec = answers.pop(req)[1] or {}
            verdict = "已拒绝修改" if dec.get("behavior") == "deny" else "意外允许了修改"
            put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": verdict, "is_error": dec.get("behavior") == "deny"}]}})
            reply = f"claude只读回复：{verdict}，仅提供只读建议（第 {peer_turns[0]} 轮）"
        else:
            reply = f"claude只读回复（第 {peer_turns[0]} 轮）：收到 {text.splitlines()[-1]}"
        said(reply)
        put({"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session})

    def call_peer():
        use = "toolu_" + uuid.uuid4().hex[:10]
        inp = {"tool": "codex", "question": "这个锁会死锁吗？"}
        put({"type": "assistant", "message": {"id": "msg_" + uuid.uuid4().hex[:12], "content": [{"type": "tool_use", "id": use, "name": "mcp__remote_ai__ask_ai", "input": inp}]}})
        req = "req-" + uuid.uuid4().hex[:8]
        answered = threading.Event()
        answers[req] = [answered, None]
        put({"type": "control_request", "request_id": req, "request": {"subtype": "can_use_tool", "tool_name": "mcp__remote_ai__ask_ai", "display_name": "ask_ai", "input": inp, "description": "ask_ai"}})
        answered.wait(10)
        dec = answers.pop(req)[1] or {}
        if dec.get("behavior") != "allow":
            put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "denied", "is_error": True}]}})
            put({"type": "result", "subtype": "success", "is_error": False, "result": "被拒", "session_id": session})
            return
        put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "不会死锁，因为锁顺序固定。", "is_error": False}]}})
        said("Codex 确认不会死锁。")
        put({"type": "result", "subtype": "success", "is_error": False, "result": "Codex 确认不会死锁。", "session_id": session})

    def background():
        # As Claude Code 2.1.322 does it: the command goes to the background and the turn ends; when the command ends
        # it says so and goes on by itself, in a turn of its own.
        use = "toolu_" + uuid.uuid4().hex[:10]
        put({"type": "assistant", "message": {"id": "msg_" + uuid.uuid4().hex[:12], "content": [{"type": "tool_use", "id": use, "name": "Bash", "input": {"command": "run-tests", "run_in_background": True}}]}})
        put({"type": "system", "subtype": "background_tasks_changed", "tasks": [{"task_id": "b1", "task_type": "local_bash", "description": "测试"}]})
        put({"type": "system", "subtype": "task_started", "task_id": "b1", "tool_use_id": use, "is_backgrounded": True})
        put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "Command running in background with ID: b1.", "is_error": False}]}})
        said("测试在后台运行，跑完后汇报。")
        put({"type": "result", "subtype": "success", "is_error": False, "result": "测试在后台运行，跑完后汇报。", "session_id": session})
        time.sleep(0.8)
        put({"type": "system", "subtype": "task_notification", "task_id": "b1", "status": "completed", "tool_use_id": use})
        # A live-update watcher remains after the command. The resumed subagent
        # reports into its waiting tool call and never creates a follow-up turn.
        put({"type": "system", "subtype": "background_tasks_changed", "tasks": [
            {"task_id": "watch", "task_type": "local_bash", "ambient": True},
            {"task_id": "child", "task_type": "local_agent", "awaited": True},
        ]})
        put({"type": "system", "subtype": "init", "session_id": session, "cwd": ".", "tools": ["Bash"]})
        put({"type": "system", "subtype": "status", "status": "requesting"})
        said("测试全部通过，改了 checkout.js。")
        put({"type": "result", "subtype": "success", "is_error": False, "result": "测试全部通过，改了 checkout.js。", "session_id": session, "origin": "task-notification"})

    def turn(text):
        if text == "standin-exit-1":
            os._exit(1)
        record_standin("STANDIN_PROMPT_LOG", {"tool": "claude", "session": session, "args": args, "text": text})
        append_transcript(transcript, {"type": "user", "message": {"role": "user", "content": text}, "sessionId": session, "cwd": os.getcwd()})
        put({"type": "system", "subtype": "init", "session_id": session, "cwd": ".", "tools": ["Bash"]})
        put({"type": "user", "message": {"role": "user", "content": text}, "session_id": session, "uuid": str(uuid.uuid4())})
        if os.getenv('LIMIT_CASE') and text.startswith('【对话交接】'):
            said('已接手')
            put({'type': 'result', 'subtype': 'success', 'result': '已接手', 'session_id': session})
            return
        if text.startswith("limit-test-") or text == "继续" and os.getenv("LIMIT_CASE"):
            soft = text.startswith("limit-test-soft")
            why = "rate_limit: too many requests" if "rate-only" in text else "Individual quota reached for today"
            if soft or text == "继续":
                said(why if soft else "continued once")
            ok = soft or text == "继续"
            put({"type": "result", "subtype": "success" if ok else "error_during_execution", "is_error": not ok,
                 "result": "continued once" if text == "继续" else why, "session_id": session})
            return
        if "只读请教" in text or "继续请教" in text:
            return peer_reply(text)
        if robot_says(text):
            said(robot_says(text))
            put({"type": "result", "subtype": "success", "is_error": False, "result": robot_says(text), "session_id": session})
            return
        if in_team(text):
            record_standin("STANDIN_CLAUDE_LOG", {"event": "turn", "args": args, "text": text[:160]})
            if os.getenv("STANDIN_JOURNEY") and "【子任务】" not in text:
                reply = journey_leads(args, text, answers.setdefault("journey", {}))
                said(reply)
                put({"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session})
                return
            if os.getenv("STANDIN_JOURNEY"):        # its quota runs out on one piece; the other takes until the check has looked
                if "测试备用线路" in text:
                    why = "You've hit your 5-hour limit"
                    put({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": why, "session_id": session})
                    return
                gate = Path(os.environ["STANDIN_JOURNEY"])
                deadline = time.monotonic() + 90
                while not gate.exists() and time.monotonic() < deadline:
                    time.sleep(.05)
            reply = ("REVIEW: PASS\n已核对原稿。" if text.startswith("【协作任务 · 独立会审") else
                     "PANEL: DONE\n已在原对话汇总。" if text.startswith("【协作任务 · 会审主笔") else
                     "已完成执行成员子任务并自测通过。")
            said(reply)
            put({"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session})
            return
        if "调用请教" in text:
            return call_peer()
        if "后台" in text:
            return background()
        message = "msg_" + uuid.uuid4().hex[:12]
        put({"type": "stream_event", "event": {"type": "message_start", "message": {"id": message}}})
        put({"type": "stream_event", "event": {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}})
        for piece in ("我先", "看看。"):
            time.sleep(0.05)
            put({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}}})
        slow = "慢" in text
        use = "toolu_" + uuid.uuid4().hex[:10]
        command = "ping -n 40 127.0.0.1" if slow else "echo chat-ok"
        put({"type": "assistant", "message": {"id": message, "content": [{"type": "tool_use", "id": use, "name": "Bash", "input": {"command": command, "description": "运行命令"}}]}})
        request = "req-" + uuid.uuid4().hex[:8]
        answered = threading.Event()
        answers[request] = [answered, None]
        put({"type": "control_request", "request_id": request, "request": {"subtype": "can_use_tool", "tool_name": "Bash", "display_name": "Bash", "input": {"command": command, "description": "运行命令"},
                                                                          "description": "运行命令", "permission_suggestions": [{"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": command}], "behavior": "allow", "destination": "session"}]}})
        while not answered.wait(0.05):
            if stop.is_set():
                put({"type": "control_cancel_request", "request_id": request})
                return interrupted(use, "The user doesn't want to proceed with this tool use.")
        decision = answers.pop(request)[1]
        if decision.get("behavior") != "allow":
            put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": decision.get("message", "denied"), "is_error": True}]}})
            put({"type": "result", "subtype": "success", "is_error": False, "result": "", "session_id": session})
            return
        if slow:
            while not stop.wait(0.05):
                pass
            return interrupted(use, "interrupted")
        put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "chat-ok", "is_error": False}]}})
        message = "msg_" + uuid.uuid4().hex[:12]
        put({"type": "stream_event", "event": {"type": "message_start", "message": {"id": message}}})
        put({"type": "stream_event", "event": {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}})
        put({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "好了：**chat-ok**"}}})
        append_transcript(transcript, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "我先看看。"}, {"type": "tool_use", "id": use, "name": "Bash", "input": {"command": command, "description": "运行命令"}}]}})
        append_transcript(transcript, {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": "chat-ok", "is_error": False}]}})
        append_transcript(transcript, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "好了：**chat-ok**"}]}})
        put({"type": "result", "subtype": "success", "is_error": False, "result": "好了", "session_id": session})

    def interrupted(use, why):
        stop.clear()
        put({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": why, "is_error": True}]}})
        put({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}})
        put({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session})

    def worker():
        while True:
            while not turns:
                time.sleep(0.02)
            turn(turns.pop(0))

    threading.Thread(target=worker, daemon=True).start()
    for message in lines():
        kind = message.get("type")
        if kind == "control_request":
            sub = message["request"].get("subtype")
            if sub == "interrupt":
                stop.set()
            resp = {}
            if sub == "initialize":
                resp = {"models": [
                    {"value": "default", "resolvedModel": os.getenv("STANDIN_CLAUDE_DEFAULT", "claude-opus-5-5"), "displayName": "Default", "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
                    {"value": "opus", "resolvedModel": "claude-opus-5-5", "displayName": "Opus 5.5", "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
                    {"value": "sonnet", "resolvedModel": "claude-sonnet-5-5", "displayName": "Sonnet 5.5", "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high"]},
                    {"value": "claude-haiku-4-5", "resolvedModel": "claude-haiku-4-5", "displayName": "Haiku 4.5", "supportsEffort": False},
                ]}
            put({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"], "response": resp}})
            if sub == "initialize" and "--resume" in args and os.getenv("STANDIN_RESUME_GATE"):
                # Resume can produce multiple stdout frames before Claude reads a large first prompt.
                gate = Path(os.environ["STANDIN_RESUME_GATE"])
                gate.with_suffix(".waiting").touch()
                deadline = time.monotonic() + 40
                while not gate.exists():
                    if time.monotonic() > deadline:
                        return
                    time.sleep(.03)
                if gate.read_text(encoding="utf-8") == "exit":
                    return
                for _ in range(32):
                    put({"type": "system", "subtype": "init", "session_id": session, "padding": "x" * 4096})
        elif kind == "control_response":
            response = message["response"]
            if response["request_id"] in answers:
                answers[response["request_id"]][1] = response.get("response") or {}
                answers[response["request_id"]][0].set()
        elif kind == "user":
            content = message["message"]["content"]
            # pictures sent with a message come as image blocks beside the words (agent-windows/Attachments.cs)
            if not isinstance(content, str) and any(block.get("type") == "image" for block in content):
                record_standin("STANDIN_CLAUDE_LOG", {"event": "images", "count": sum(block.get("type") == "image" for block in content)})
                for block in content:
                    if block.get("type") == "image" and block["source"]["media_type"] == "image/png":
                        record_standin("STANDIN_CLAUDE_LOG", {"image_data": block["source"]["data"]})
            turns.append(content if isinstance(content, str) else "\n".join(block["text"] for block in content if block.get("type") == "text"))


# ---- Codex
def codex(args):
    state = {"thread": "", "turn": "", "next": 0, "peer_turns": 0, "sandbox": "", "cwd": os.getcwd(), "mode": "", "transcript": None,
             "steered": threading.Event(), "steer": "", "replies": {}, "closing": False, "refused": None}
    waiting, stop = {}, threading.Event()

    def note(method, **params):
        put({"method": method, "params": params})

    def child_events(child, child_turn, *events):
        """What a subagent's thread sends on the same connection as its parent's: every message names that thread."""
        for event in events:
            if event in ("completed", "failed"):
                note("turn/completed", threadId=child, turn={"id": child_turn, "status": event, "items": [], "error": {"message": "子线程出错"} if event == "failed" else None})
            elif event == "started":
                note("turn/started", threadId=child, turn={"id": child_turn, "status": "inProgress", "items": []})
            else:
                said = "child-" + uuid.uuid4().hex[:8]
                note("item/started", threadId=child, turnId=child_turn, item={"type": "agentMessage", "id": said, "text": ""})
                note("item/agentMessage/delta", threadId=child, turnId=child_turn, itemId=said, delta=event)
                note("item/completed", threadId=child, turnId=child_turn, item={"type": "agentMessage", "id": said, "text": event})

    def child_asks(child, child_turn):
        """A step a subagent wants to run: the answer, or "none" where nobody gave one."""
        state["next"] += 1
        number, heard = state["next"], threading.Event()
        waiting[number] = [heard, None]
        put({"id": number, "method": "item/commandExecution/requestApproval", "params": {"threadId": child, "turnId": child_turn, "itemId": "child-run", "command": "echo child"}})
        answered = heard.wait(8)
        return (waiting.pop(number)[1] or {}).get("decision") if answered else "none"

    def subagent_turn(turn_id, text):
        """A turn that starts a built-in subagent (shapes of `codex app-server generate-ts`, 0.180.0)."""
        child, child_turn = str(uuid.uuid4()), "child-turn-" + uuid.uuid4().hex[:8]
        main = dict(threadId=state["thread"], turnId=turn_id)
        early = None
        if os.environ.get("STANDIN_FOREIGN_THREAD") and "启动" in text:     # it asks before its parent's thread names it
            early = ThreadPoolExecutor(1).submit(child_asks, child, child_turn)
            time.sleep(0.2)
        note("item/completed", item={"type": "subAgentActivity", "id": "spawn-" + child[:8], "kind": "started", "agentThreadId": child, "agentPath": "/root/child"}, **main)
        if os.environ.get("STANDIN_INDEPENDENT_THREAD"):    # told something by this one, but open on its own
            note("item/completed", item={"type": "collabAgentToolCall", "id": "send-" + child[:8], "tool": "sendInput", "status": "completed", "senderThreadId": state["thread"],
                                         "receiverThreadIds": ["independent-thread"]}, **main)
            child_events("independent-thread", "independent-turn", "started")
        child_events(child, child_turn, "started", "子线程输出")
        status = "completed"
        if "停止" in text:
            note("item/started", item={"type": "agentMessage", "id": "ready-" + turn_id, "text": "可以停止了"}, **main)
            status = "interrupted" if stop.wait(8) else "failed"
            stop.clear()
        elif "失败" in text:
            child_events(child, child_turn, "completed")
            status = "failed"
        else:
            decision = early.result() if early else child_asks(child, child_turn)
            note("error", threadId=child, turnId=child_turn, willRetry=False, error={"message": "子线程出错"})
            child_events(child, child_turn, "completed")
            note("item/started", item={"type": "agentMessage", "id": "ready-" + turn_id, "text": "等待跟进"}, **main)
            followed = state["steered"].wait(8)
            said = "子审批 %s，跟进 %s" % (decision, state["steer"] if followed else "没有收到")
            note("item/completed", item={"type": "agentMessage", "id": "end-" + turn_id, "text": said}, **main)
        state["turn"] = ""
        note("turn/completed", threadId=state["thread"], turn={"id": turn_id, "status": status, "items": [], "error": {"message": "主轮出错"} if status == "failed" else None})
        if status == "completed":       # the subagent goes on after its parent's turn
            child_events(child, child_turn + "b", "started")
            child_asks(child, child_turn + "b")
            child_events(child, child_turn + "b", "failed")

    def closing_turn(turn_id, text):
        """A turn that refuses what is said into it, as one that is just closing does; the refusal is read before its
        end, or ("晚到") after it. The words refused start the next turn."""
        main = dict(threadId=state["thread"], turnId=turn_id)
        state["steered"].clear()
        state["closing"] = True
        note("item/completed", item={"type": "agentMessage", "id": "first-" + turn_id, "text": "额度已用完" if "额度" in text else "前文结论"}, **main)
        state["steered"].wait(8)
        state["closing"] = False
        number, late = state["refused"], "晚到" in text
        if "不答复" in text or "退出" in text:
            state["turn"] = ""
            note("turn/completed", threadId=state["thread"], turn={"id": turn_id, "status": "completed", "items": [], "error": None})
            if "迟到拒绝" in text:
                time.sleep(1.5)
                put({"id": state["refused"], "error": {"code": -32600, "message": "no active turn to steer"}})
            if "退出" in text:
                time.sleep(0.5)
                os._exit(3)
            return
        if "先停止" in text:        # refused only after the stop, before the turn's own end
            stop.wait(8)
        refusal = {"id": number, "error": {"code": -32600, "message": "no active turn to steer"}}
        if "已收下" in text:
            refusal = {"id": number, "result": {"turnId": turn_id}}
        if not late:
            put(refusal)
        state["turn"] = ""
        status = "failed" if "失败" in text else "interrupted" if "停止" in text else "completed"
        note("turn/completed", threadId=state["thread"], turn={"id": turn_id, "status": status, "items": [], "error": {"message": "主轮出错"} if status == "failed" else None})
        if late:
            time.sleep(0.5)
            put(refusal)
        stop.clear()

    def turn(text, client):
        turn_id = state["turn"]
        note("turn/started", threadId=state["thread"], turn={"id": turn_id, "status": "inProgress", "items": []})
        if "内置子代理" in text:
            return subagent_turn(turn_id, text)
        if "正要结束" in text:
            return closing_turn(turn_id, text)
        if text.startswith("跟进"):
            if "久" in text:
                time.sleep(2)
            note("item/started", threadId=state["thread"], turnId=turn_id, item={"type": "userMessage", "id": "u-" + turn_id, "clientId": client, "content": [{"type": "text", "text": text}]})
            note("item/completed", threadId=state["thread"], turnId=turn_id, item={"type": "agentMessage", "id": "next-" + turn_id, "text": "已处理：" + text})
            return ended("completed", None)
        gate = os.environ.get("STANDIN_COMPACT_GATE")
        if gate and not Path(gate).exists():
            compact = {"type": "contextCompaction", "id": "compact-" + turn_id}
            note("item/started", threadId=state["thread"], turnId=turn_id, item=compact)
            while not Path(gate).exists():
                if stop.wait(0.05):
                    return ended("interrupted", None)
            note("item/completed", threadId=state["thread"], turnId=turn_id, item=compact)
        note("item/started", threadId=state["thread"], turnId=turn_id, item={"type": "userMessage", "id": "u-" + uuid.uuid4().hex[:8], "clientId": client, "content": [{"type": "text", "text": text}]})
        record_standin("STANDIN_PROMPT_LOG", {"tool": "codex", "session": state["thread"], "method": state["mode"], "text": text})
        case = os.getenv("LIMIT_CASE")
        if case:
            context = dict(threadId=state["thread"], turnId=turn_id)
            if case in ("silent", "stop-transfer", "close-transfer"):
                Path("waiting").touch()
                return
            if case == "prose":
                note("item/started", item=dict(type="agentMessage", id="first", text="You can keep the changes."), **context)
                time.sleep(.9)
            if case in ("thinking", "read-first"):
                if case == "thinking":
                    note("item/reasoning/summaryTextDelta", itemId="reason", delta="先检查当前改动", **context)
                    time.sleep(.4)
                for index, command in enumerate(("cat README.md", "git diff", "git status")):
                    action = dict(type="read" if not index else "unknown", command=command, path="README.md")
                    step = dict(type="commandExecution", id=str(index), command=command, commandActions=[action])
                    note("item/started", item=step, **context)
                    time.sleep(.32)
                    note("item/completed", item=dict(step, status="completed", exitCode=0), **context)
            if case == "approve":
                state["next"] += 1
                number, answered = state["next"], threading.Event()
                waiting[number] = [answered, None]
                put(dict(id=number, method="item/commandExecution/requestApproval",
                         params=dict(context, itemId="review", command="git diff")))
                if not answered.wait(6) or waiting.pop(number)[1].get("decision") != "accept":
                    return ended("failed", None)
            if case in ("split", "thought-limit", "activity"):
                if case == "thought-limit":
                    for part in ("Individual ", "quota reached"):
                        note("item/reasoning/summaryTextDelta", itemId="thought", delta=part, **context)
                        time.sleep(.1)
                note("item/started", item=dict(type="agentMessage", id="first", text="Individual "), **context)
                for part in ("quo", "ta ", "reached" if case != "activity" else "review"):
                    time.sleep(.26)
                    note("item/agentMessage/delta", itemId="first", delta=part, **context)
                if case != "activity":
                    return ended("completed", None)
            if case == 'race':
                time.sleep(.5)
            if case == 'after':
                note('item/started', threadId=state['thread'], turnId=turn_id,
                     item={'type': 'fileChange', 'id': 'edit', 'changes': [{'path': 'new.txt'}]})
                Path('new.txt').write_text('kept', encoding='utf-8')
            elif case != 'second':
                note('item/completed', threadId=state['thread'], turnId=turn_id,
                     item={'type': 'agentMessage', 'id': 'first', 'text': 'Individual quota reached' if case == 'soft-second' else '接着处理'})
            failed = case in ('after', 'second', 'auto-second')
            error = {'message': 'quota exceeded' if case != 'after' else 'network offline'} if failed else None
            note('turn/completed', threadId=state['thread'], turn={'id': turn_id, 'status': 'failed' if failed else 'completed', 'error': error, 'items': []})
            state['turn'] = ''
            return
        append_transcript(state["transcript"], {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
        if "只读请教" in text or "继续请教" in text:
            state["peer_turns"] += 1
            verdict = ""
            if "要求改文件" in text:
                run = "edit-" + uuid.uuid4().hex[:8]
                state["next"] += 1
                num, ev = state["next"], threading.Event()
                waiting[num] = [ev, None]
                put({"id": num, "method": "item/fileChange/requestApproval", "params": {"threadId": state["thread"], "turnId": turn_id, "itemId": run, "reason": "Edit a.txt"}})
                ev.wait(10)
                dec = (waiting.pop(num)[1] or {}).get("decision")
                verdict = "已拒绝修改，" if dec == "decline" else "意外允许修改，"
            msg_id = "msg_" + uuid.uuid4().hex[:10]
            reply = f"codex只读回复（sandbox={state['sandbox']}，第 {state['peer_turns']} 轮）：{verdict}{text.splitlines()[-1]}"
            note("item/started", item={"type": "agentMessage", "id": msg_id, "text": ""}, threadId=state["thread"], turnId=turn_id)
            note("item/completed", item={"type": "agentMessage", "id": msg_id, "text": reply}, threadId=state["thread"], turnId=turn_id)
            return ended("completed", None)
        if in_team(text) or robot_says(text):
            msg_id = "msg_" + uuid.uuid4().hex[:10]
            if text.startswith("【协作任务 · 独立会审"):
                reply = "REVIEW: PASS\n已核对表图。"
            elif text.startswith("【协作任务 · 会审主笔"):
                reply = "PANEL: DONE\n已在原对话汇总。"
            elif robot_says(text):
                reply = give_out(args, {"task": "实现并自测目标改动", "title": "实现", "tool": "agy"}) if "delegate_task" in text else robot_says(text)
            elif os.getenv("STANDIN_JOURNEY") and "【子任务】" not in text:
                reply = journey_leads(args, text, state.setdefault("journey", {}))
            elif text.startswith("【子任务结果】"):
                reply = "成员的改动已合并，检查全部通过。"
            elif "【协作任务 · 领队】" in text or "【用户补充】" in text:
                reply = give_out(args, {"task": "实现并自测目标改动", "title": "实现", "kind": "ui"})
            else:
                reply = "已完成执行成员子任务。"
            note("item/started", item={"type": "agentMessage", "id": msg_id, "text": ""}, threadId=state["thread"], turnId=turn_id)
            note("item/completed", item={"type": "agentMessage", "id": msg_id, "text": reply}, threadId=state["thread"], turnId=turn_id)
            return ended("completed", None)
        if "调用请教" in text:
            call_id = "mcp-" + uuid.uuid4().hex[:8]
            note("item/started", threadId=state["thread"], turnId=turn_id, item={"type": "mcpToolCall", "id": call_id, "server": "remote_ai", "tool": "ask_ai", "arguments": {"tool": "claude", "question": "方案可行吗？"}})
            note("item/completed", threadId=state["thread"], turnId=turn_id, item={"type": "mcpToolCall", "id": call_id, "server": "remote_ai", "tool": "ask_ai", "status": "completed", "result": {"content": [{"type": "text", "text": "方案可行，建议拆出接口。"}], "isError": False}})
            msg_id = "msg_" + uuid.uuid4().hex[:10]
            note("item/started", item={"type": "agentMessage", "id": msg_id, "text": ""}, threadId=state["thread"], turnId=turn_id)
            note("item/completed", item={"type": "agentMessage", "id": msg_id, "text": "已采纳 Claude 的建议。"}, threadId=state["thread"], turnId=turn_id)
            return ended("completed", None)
        said = "msg_" + uuid.uuid4().hex[:10]
        note("item/started", item={"type": "agentMessage", "id": said, "text": "", "phase": "commentary"}, threadId=state["thread"], turnId=turn_id)
        for piece in ("我先", "看看。"):
            time.sleep(0.05)
            note("item/agentMessage/delta", threadId=state["thread"], turnId=turn_id, itemId=said, delta=piece)
        note("item/completed", item={"type": "agentMessage", "id": said, "text": "我先看看。"}, threadId=state["thread"], turnId=turn_id)
        slow = "慢" in text
        command = "ping -n 40 127.0.0.1" if slow else "echo chat-ok"
        run = "exec-" + uuid.uuid4().hex[:8]
        note("item/started", threadId=state["thread"], turnId=turn_id, item={"type": "commandExecution", "id": run, "command": "powershell -Command '%s'" % command,
                                                                            "commandActions": [{"type": "unknown", "command": command}], "status": "inProgress"})
        state["next"] += 1
        number, answered = state["next"], threading.Event()
        waiting[number] = [answered, None]
        put({"id": number, "method": "item/commandExecution/requestApproval", "params": {"threadId": state["thread"], "turnId": turn_id, "itemId": run, "command": command,
                                                                                         "commandActions": [{"type": "unknown", "command": command}], "startedAtMs": int(time.time() * 1000)}})
        while not answered.wait(0.05):
            if stop.is_set():
                note("serverRequest/resolved", threadId=state["thread"], requestId=number)
                return ended("interrupted", run)
        decision = waiting.pop(number)[1].get("decision")
        note("serverRequest/resolved", threadId=state["thread"], requestId=number)
        if decision == "decline":
            note("item/completed", threadId=state["thread"], turnId=turn_id, item={"type": "commandExecution", "id": run, "status": "declined", "exitCode": None, "aggregatedOutput": None})
            return ended("completed", None)
        note("item/commandExecution/outputDelta", threadId=state["thread"], turnId=turn_id, itemId=run, delta="chat-ok\n")
        if slow:
            while not stop.wait(0.05):
                pass
            return ended("interrupted", run)
        note("item/completed", threadId=state["thread"], turnId=turn_id, item={"type": "commandExecution", "id": run, "status": "completed", "exitCode": 0, "aggregatedOutput": "chat-ok\n"})
        said = "msg_" + uuid.uuid4().hex[:10]
        note("item/started", item={"type": "agentMessage", "id": said, "text": ""}, threadId=state["thread"], turnId=turn_id)
        note("item/agentMessage/delta", threadId=state["thread"], turnId=turn_id, itemId=said, delta="好了：**chat-ok**")
        note("item/completed", item={"type": "agentMessage", "id": said, "text": "好了：**chat-ok**"}, threadId=state["thread"], turnId=turn_id)
        append_transcript(state["transcript"], {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "我先看看。"}]}})
        append_transcript(state["transcript"], {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "parsed_cmd": [{"cmd": command}], "command": [command], "exit_code": "0", "aggregated_output": "chat-ok\n"}}})
        append_transcript(state["transcript"], {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "好了：**chat-ok**"}]}})
        append_transcript(state["transcript"], {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": turn_id}})
        ended("completed", None)

    def ended(status, run):
        stop.clear()
        if run:
            note("item/completed", threadId=state["thread"], turnId=state["turn"], item={"type": "commandExecution", "id": run, "status": "failed", "exitCode": -1, "aggregatedOutput": ""})
        done = state["turn"]
        state["turn"] = ""
        note("turn/completed", threadId=state["thread"], turn={"id": done, "status": status, "items": [], "error": None})

    for message in lines():
        method, params, number = message.get("method"), message.get("params") or {}, message.get("id")
        if method is None and isinstance(number, str):
            state["replies"].setdefault(number, []).append("error" if "error" in message else "result")
            continue
        if method is None and number in waiting:
            waiting[number][1] = message.get("result") or {}
            waiting[number][0].set()
            continue
        if method == "initialize":
            put({"id": number, "result": {"userAgent": "stand-in", "platformOs": "windows"}})
        elif method == "model/list":
            override = os.environ.get("STANDIN_CODEX_MODELS_FILE")
            if override and Path(override).exists():
                payload = json.loads(Path(override).read_text(encoding="utf-8"))
                data = payload.get("data", payload) if isinstance(payload, dict) else payload
                put({"id": number, "result": {"data": data}})
            else:
                put({"id": number, "result": {"data": [
                    {"id": "gpt-6.2-sol", "model": "gpt-6.2-sol", "displayName": "GPT-6.2 Sol", "hidden": False, "isDefault": True, "defaultReasoningEffort": "medium",
                     "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "medium"}, {"reasoningEffort": "high"}, {"reasoningEffort": "xhigh"}, {"reasoningEffort": "ultra"}]},
                    {"id": "gpt-6.2-astra", "model": "gpt-6.2-astra", "displayName": "GPT-6.2 Astra", "hidden": False, "isDefault": False, "defaultReasoningEffort": "high",
                     "supportedReasoningEfforts": [{"reasoningEffort": "medium"}, {"reasoningEffort": "high"}, {"reasoningEffort": "xhigh"}]},
                    {"id": "gpt-5.4", "model": "gpt-5.4", "displayName": "GPT-5.4", "hidden": False, "isDefault": False, "defaultReasoningEffort": "medium",
                     "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "medium"}, {"reasoningEffort": "high"}]},
                    {"id": "hidden-model", "model": "hidden-model", "displayName": "Hidden", "hidden": True, "supportedReasoningEfforts": [{"reasoningEffort": "high"}]},
                ]}})
        elif method == "config/read":
            override = os.environ.get("STANDIN_CODEX_CONFIG_FILE")
            cfg = json.loads(Path(override).read_text(encoding="utf-8")) if override and Path(override).exists() else {}
            put({"id": number, "result": {"config": cfg}})
        elif method == "account/read" and os.getenv("LIMIT_CASE"):
            put({"id": number, "result": {"account": {"type": "chatgpt"}}})
        elif method == "account/rateLimits/read" and os.getenv("LIMIT_CASE"):
            primary = dict(usedPercent=100 if os.getenv("LIMIT_CASE") == "auto-second" else 18,
                           windowDurationMins=300, resetsAt=int(time.time()) + 3600)
            put({"id": number, "result": {"rateLimits": {"primary": primary}}})
        elif method in ("thread/start", "thread/resume"):
            if os.getenv("LIMIT_CASE") == "exit":
                os._exit(2)
            if params.get("model") == "test-slow" and os.environ.get("STANDIN_WAITING"):
                Path(os.environ["STANDIN_WAITING"]).touch()
                time.sleep(10)
            if params.get("model") and params["model"] == os.environ.get("STANDIN_REFUSE_MODEL"):
                put({"id": number, "error": {"code": -32602, "message": "model refused"}})
                continue
            state["sandbox"] = params.get("sandbox") or ""
            state["cwd"] = params.get("cwd") or os.getcwd()
            state["mode"] = method
            state["thread"] = params.get("threadId") or "0199dddd-eeee-7fff-8000-%012d" % int(time.time() * 1000 % 10 ** 12)
            state["transcript"] = codex_transcript_path(state["thread"])
            if state["transcript"] and not state["transcript"].exists():
                append_transcript(state["transcript"], {"type": "session_meta", "payload": {"id": state["thread"], "cwd": state["cwd"]}})
            cfg = params.get("config") if isinstance(params.get("config"), dict) else {}
            if os.environ.get("STANDIN_FOREIGN_THREAD"):
                # another conversation's subagent, heard on a shared server while this one still opens
                child_events("foreign-thread", "foreign-turn", "started", "外来线程输出")
                put({"id": "foreign", "method": "item/commandExecution/requestApproval", "params": {"threadId": "foreign-thread", "turnId": "foreign-turn", "itemId": "x", "command": "echo foreign"}})
                child_events("foreign-thread", "foreign-turn", "completed")
            record_standin("STANDIN_CODEX_LOG", {"event": method, "model": params.get("model") or "", "config_effort": cfg.get("model_reasoning_effort") or ""})
            put({"id": number, "result": {"thread": {"id": state["thread"], "cwd": params.get("cwd")}, "model": params.get("model") or "gpt-6.2-sol", "reasoningEffort": cfg.get("model_reasoning_effort") or "medium"}})
            note("thread/started", thread={"id": state["thread"]})
        elif method == "turn/start":
            state["turn"] = "turn-" + uuid.uuid4().hex[:8]
            # pictures sent with a message come as image items beside the words (agent-windows/Attachments.cs)
            words = "\n".join(item["text"] for item in params["input"] if item.get("type") == "text")
            record_standin("STANDIN_CODEX_LOG", {"event": "turn/start", "model": params.get("model") or "", "effort": params.get("effort") or "", "text": words[:160]})
            if any(item.get("type") != "text" for item in params["input"]):
                record_standin("STANDIN_CODEX_LOG", {"event": "images", "count": sum(item.get("type") != "text" for item in params["input"])})
            put({"id": number, "result": {"turn": {"id": state["turn"], "status": "inProgress", "items": []}}})
            threading.Thread(target=turn, args=(words, params.get("clientUserMessageId")), daemon=True).start()
        elif method == "turn/steer":
            if state["closing"]:
                state["refused"] = number
                state["steered"].set()
            elif params.get("expectedTurnId") != state["turn"] or not state["turn"]:
                put({"id": number, "error": {"code": -32600, "message": "expected active turn id"}})
            else:
                put({"id": number, "result": {"turnId": state["turn"]}})
                state["steer"] = params["input"][0]["text"]
                state["steered"].set()
                note("item/started", threadId=state["thread"], turnId=state["turn"], item={"type": "userMessage", "id": "u-" + uuid.uuid4().hex[:8], "clientId": params.get("clientUserMessageId"),
                                                                                       "content": [{"type": "text", "text": params["input"][0]["text"]}]})
        elif method == "standin/request":
            put({"id": params["id"], "method": "item/commandExecution/requestApproval", "params": {params["key"]: params["thread"], "command": "echo " + params["id"]}})
            put({"id": number, "result": {}})
        elif method == "standin/resolved":
            note("serverRequest/resolved", threadId=params["thread"], requestId=params["id"])
            put({"id": number, "result": {}})
        elif method == "standin/replies":
            put({"id": number, "result": {"replies": ",".join(state["replies"].get(params["id"], []))}})
        elif method == "standin/independent":
            child_events("independent-thread", "independent-turn", "completed")
            put({"id": number, "result": {}})
        elif method == "turn/interrupt":
            if params.get("threadId") != state["thread"] or params.get("turnId") != state["turn"]:
                put({"id": number, "error": {"code": -32600, "message": "expected active turn id"}})
                continue
            put({"id": number, "result": {}})
            stop.set()
        elif number is not None:
            put({"id": number, "result": {}})


def organize():
    """One structured turn which the HTTP integration test releases after sending an edit."""
    gate = Path(os.environ["STANDIN_ORGANIZE_GATE"])
    thread = str(uuid.uuid4())
    for message in lines():
        number, method, params = message.get("id"), message.get("method"), message.get("params") or {}
        if number is None:
            continue
        if method == "model/list":
            result = {"data": [{"id": "gpt-6-luna", "displayName": "GPT-6 Luna"}]}
        elif method == "config/read":
            result = {"config": {}}
        elif method == "thread/start":
            assert params["ephemeral"] is True
            result = {"thread": {"id": thread, "path": None}, "model": params["model"]}
        elif method == "turn/start":
            assert "follow_up" in params["outputSchema"]["required"]
            put({"id": number, "result": {"turn": {"id": "turn-organize"}}})
            gate.with_suffix(".started").touch()
            deadline = time.monotonic() + 45
            while not gate.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert gate.exists(), "integration test did not release the model"
            text = json.dumps({"title": "Seed library", "summary": "Agree on a seed collection date.",
                               "tags": ["seeds"], "follow_up": True})
            put({"method": "thread/tokenUsage/updated", "params": {"threadId": thread, "turnId": "turn-organize",
                "tokenUsage": {"total": {"totalTokens": 1234, "inputTokens": 1200, "outputTokens": 34}}}})
            put({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn-organize",
                "item": {"type": "agentMessage", "text": text}}})
            put({"method": "turn/completed", "params": {"threadId": thread,
                "turn": {"id": "turn-organize", "status": "completed"}}})
            continue
        else:
            result = {}
        put({"id": number, "result": result})


# ---- Antigravity CLI's ACP server (`agy acp`), in the shapes recorded from agy 1.5.12 (its options from 1.5.13)
def agy(args):
    state = {"session": "", "next": 0, "peer_turns": 0, "mcp": []}
    waiting, stop = {}, threading.Event()
    options = [{"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": "gemini-4-neon",
                "options": [{"value": "gemini-4-neon", "name": "Gemini 4 Neon"}, {"value": "gemini-4-argon", "name": "Gemini 4 Argon"}]},
               {"id": "thought_level", "name": "Thinking Level", "category": "thought_level", "type": "select", "currentValue": "medium",
                "options": [{"value": v, "name": v} for v in ("low", "medium", "high", "xhigh")]}]

    def update(**what):
        put({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": state["session"], "update": what}})

    def turn(number, text):
        record_standin("STANDIN_PROMPT_LOG", {"tool": "agy", "session": state["session"], "text": text})
        if in_team(text) or robot_says(text):
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": robot_says(text) or "已完成执行成员子任务并自测通过。"})
            return ended(number, "end_turn", None)
        if "只读请教" in text or "继续请教" in text:
            state["peer_turns"] += 1
            extra = ""
            if "读取授权" in text or "要求改文件" in text:
                kind = "read" if "读取授权" in text else "edit"
                call = "call_" + uuid.uuid4().hex[:10]
                state["next"] += 1
                asked, ev = 9000 + state["next"], threading.Event()
                waiting[asked] = [ev, None]
                put({"jsonrpc": "2.0", "id": asked, "method": "session/request_permission", "params": {"sessionId": state["session"],
                     "toolCall": {"toolCallId": call, "kind": kind, "title": "File README.md", "rawInput": {"Path": "README.md"}},
                     "options": [{"optionId": "proceed_once", "name": "Allow", "kind": "allow_once"}, {"optionId": "cancel", "name": "Reject", "kind": "reject_once"}]}})
                ev.wait(10)
                outcome = (waiting.pop(asked)[1] or {}).get("outcome") or {}
                extra = ("允许读取，" if outcome.get("optionId") == "proceed_once" else "拒绝读取，") if kind == "read" else ("已拒绝修改，" if outcome.get("optionId") == "cancel" else "意外允许修改，")
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": f"agy只读回复（第 {state['peer_turns']} 轮）：{extra}{text.splitlines()[-1]}"})
            return ended(number, "end_turn", None)
        if "调用请教" in text:
            call = "call_" + uuid.uuid4().hex[:10]
            # as agy 1.6.4 does it: the file that describes the tool is read first, then the tool is called by way of another
            described = {"Path": "mcp\\remote_ai\\ask_ai.json"}
            update(sessionUpdate="tool_call", toolCallId=call + "-read", name="read_file", kind="read", status="completed", title="File mcp/remote_ai/ask_ai.json", rawInput=described, args=described)
            inp = {"ServerName": "remote_ai", "ToolName": "ask_ai", "Arguments": {"tool": "codex", "question": "边界条件对吗？"}}
            update(sessionUpdate="tool_call", toolCallId=call, name="call_mcp_tool", kind="execute", status="pending", title="MCP Tool ask_ai", rawInput=inp, args=inp)
            state["next"] += 1
            asked, ev = 9000 + state["next"], threading.Event()
            waiting[asked] = [ev, None]
            put({"jsonrpc": "2.0", "id": asked, "method": "session/request_permission", "params": {"sessionId": state["session"],
                 "toolCall": {"toolCallId": call, "kind": "execute", "name": "call_mcp_tool", "title": "MCP Tool ask_ai", "rawInput": inp},
                 "options": [{"optionId": "proceed_once", "name": "Allow", "kind": "allow_once"}, {"optionId": "cancel", "name": "Reject", "kind": "reject_once"}]}})
            ev.wait(10)
            outcome = (waiting.pop(asked)[1] or {}).get("outcome") or {}
            if outcome.get("optionId") != "proceed_once":
                update(sessionUpdate="tool_call_update", toolCallId=call, status="failed")
                return ended(number, "end_turn", None)
            update(sessionUpdate="tool_call_update", toolCallId=call, status="completed", content=[{"type": "content", "content": {"type": "text", "text": "边界条件正确，mcpCount=" + str(len(state["mcp"]))}}])
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "Codex 确认边界条件正确。"})
            return ended(number, "end_turn", None)
        for piece in ("我先", "看看。"):
            time.sleep(0.05)
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": piece})
        slow = "慢" in text
        command = "ping -n 40 127.0.0.1" if slow else "echo chat-ok"
        call = "call_" + uuid.uuid4().hex[:10]
        update(sessionUpdate="tool_call", toolCallId=call, name="run_command", kind="execute", status="pending", title="Run command",
               rawInput={"CommandLine": command, "Cwd": "."}, args={"CommandLine": command})
        state["next"] += 1
        asked, answered = 9000 + state["next"], threading.Event()
        waiting[asked] = [answered, None]
        put({"jsonrpc": "2.0", "id": asked, "method": "session/request_permission", "params": {"sessionId": state["session"],
             "toolCall": {"toolCallId": call, "kind": "execute", "title": "Run command", "rawInput": {"CommandLine": command}},
             "options": [{"optionId": "proceed_once", "name": "Allow", "kind": "allow_once"}, {"optionId": "proceed_always", "name": "Always allow", "kind": "allow_always"},
                         {"optionId": "cancel", "name": "Reject", "kind": "reject_once"}]}})
        while not answered.wait(0.05):
            if stop.is_set():
                return ended(number, "cancelled", call)
        outcome = (waiting.pop(asked)[1] or {}).get("outcome") or {}
        if outcome.get("optionId") == "cancel":
            update(sessionUpdate="tool_call_update", toolCallId=call, status="failed")
            return ended(number, "end_turn", None)
        update(sessionUpdate="tool_call_update", toolCallId=call, status="in_progress", content=[{"type": "content", "content": {"type": "text", "text": "chat-ok\n"}}])
        if slow:
            while not stop.wait(0.05):
                pass
            return ended(number, "cancelled", call)
        update(sessionUpdate="tool_call_update", toolCallId=call, status="completed")
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "好了：**chat-ok**"})
        ended(number, "end_turn", None)

    def ended(number, reason, call):
        stop.clear()
        if call:
            update(sessionUpdate="tool_call_update", toolCallId=call, status="failed")
        put({"jsonrpc": "2.0", "id": number, "result": {"stopReason": reason}})

    for message in lines():
        method, params, number = message.get("method"), message.get("params") or {}, message.get("id")
        if method is None and number in waiting:
            waiting[number][1] = message.get("result") or {}
            waiting[number][0].set()
            continue
        if method == "initialize":
            capabilities = {"loadSession": True}
            if os.environ.get("STANDIN_AGY_IMAGE"):
                capabilities["promptCapabilities"] = {"image": True}
            put({"jsonrpc": "2.0", "id": number, "result": {"protocolVersion": 1, "agentCapabilities": capabilities}})
        elif method == "session/new":
            if os.environ.get("STANDIN_DELAY_SESSION"):
                time.sleep(5)
            state["mcp"] = params.get("mcpServers") or []
            state["session"] = str(uuid.uuid4())
            result = {"sessionId": state["session"]}
            if os.environ.get("STANDIN_AGY_OPTIONS"):        # agy 1.5.13 names its models and thinking levels as options
                result["configOptions"] = options
            put({"jsonrpc": "2.0", "id": number, "result": result})
        elif method == "session/set_config_option" and any(o["id"] == params.get("configId") for o in options):
            option = next(o for o in options if o["id"] == params["configId"])
            if params.get("value") not in [v["value"] for v in option["options"]]:
                put({"jsonrpc": "2.0", "id": number, "error": {"code": -32602, "message": "unknown value"}})
                continue
            option["currentValue"] = params["value"]
            record_standin("STANDIN_AGY_RECORD", {"set": params["configId"], "value": params["value"]})
            put({"jsonrpc": "2.0", "id": number, "result": {"configOptions": options}})
        elif method == "session/load":
            state["mcp"] = params.get("mcpServers") or []
            state["session"] = params["sessionId"]
            update(sessionUpdate="user_message_chunk", content={"type": "text", "text": "replayed, not shown again"})
            put({"jsonrpc": "2.0", "id": number, "result": {}})
        elif method == "session/prompt":
            record_standin("STANDIN_AGY_RECORD", {"prompt": params["prompt"][0]["text"][:80]})
            for block in params["prompt"]:
                if block.get("type") == "image" and block["mimeType"] == "image/png":
                    record_standin("STANDIN_AGY_RECORD", {"image_data": block["data"]})
            threading.Thread(target=turn, args=(number, params["prompt"][0]["text"]), daemon=True).start()
        elif method == "session/cancel":
            stop.set()
        elif number is not None:
            put({"jsonrpc": "2.0", "id": number, "error": {"code": -32601, "message": "not here"}})


if __name__ == "__main__":
    tool, rest = sys.argv[1], sys.argv[2:]
    sys.stdout.reconfigure(encoding="utf-8")
    if tool == "claude":
        claude(rest)
    elif tool == "agy":
        agy(rest)
    elif tool == "organize":
        organize()
    else:
        codex(rest)
