"""Lets one conversation on this machine ask another AI tool in the same project for a
read-only second opinion or cross-review (`ask_ai`), delivered as a local MCP server over a
Unix domain socket (agent-windows/Peers.cs uses a named pipe). Each caller conversation gets
its own seat — a token, the project folder, and cached read-only peer chats for follow-ups.
Peer chats are opened without MCP so consultation never recurses, their permission asks are
answered automatically (reads allowed, everything else denied), and all peer chats and
temporary config files are disposed when the caller chat ends.

A question is worked on by a thread of its own for as long as the AI asked needs (`Question`). A call that has waited
`timeout_seconds` is given its number, and `ask_result` fetches the answer (agent-windows/Consultations.cs).

A conversation the phone runs may also hand work to another AI (`delegate_task`, `task_send`, `task_status`,
`task_cancel`, `task_answer`, kept by delegations.py); a conversation that is such a task is not offered them.

A tool reaches it through a stdio MCP bridge this agent runs as
`python3 agent.py --mcp <socket> <token>`: the bridge speaks the MCP protocol on its standard
input and output and forwards the calls to the socket, one length-prefixed frame per request.
"""
import hashlib
import json
import os
import secrets
import socket
import sys
import threading
import time

import crew
import live_grant
import tool_policy
import delegations as delegations_mod

SERVER_NAME = "remote_ai"
DISPATCH = ("跟进已有工作时先核对原目标，本对话的子任务用 task_send 续派。无法跟进时说明原因，不要另派。只有新的独立工作才用 Remote AI 的 delegate_task。"
            "工具若延迟加载，先搜索 remote_ai 的工具。用户点名时按可用名单指定 tool（CC 对应 claude，Codex 对应 codex），未点名可按 kind 选人。"
            "写明标题、范围和验收要求。独立任务可并行，用 files 标明分工，依赖用 after。结果自动送回，不轮询或启动后台等待脚本。"
            + delegations_mod.REFERENCE_GUIDE + "仅在用户明确要求命令行或原生派工确实不可用时才考虑直接启动其他 AI。不得绕过权限、成员限制、拒绝或重复派工。")
CONSULT = "只需另一位 AI 提供意见或只读复核时用 ask_ai，按返回提示用 ask_result 取回。"
TOOL_NAME = "ask_ai"
RESULT_NAME = "ask_result"
CONVERSATION = "send_to_conversation"
TASK_TOOLS = (CONVERSATION, delegations_mod.DELEGATE, delegations_mod.SEND, delegations_mod.STATUS, delegations_mod.CANCEL, delegations_mod.ANSWER, delegations_mod.LIVE)
TOOL_NAMES = (TOOL_NAME, RESULT_NAME) + TASK_TOOLS
MCP_FLAG = "--mcp"
DEFAULT_TIMEOUT_SECONDS = 240       # how long one call waits
QUIET_SECONDS = 30 * 60             # without any event from the AI asked, before it is taken to be stuck
STOP_PATIENCE = 10
KEPT_ANSWERS = 20                   # ended questions kept, so that an answer lost on its way can be fetched again
PARTIAL_CHARS = 1500
MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_QUESTION_CHARS = 16000
MAX_ANSWER_CHARS = 24000


def socket_path(data_folder):
    """The socket file for one data folder, matching the Windows pipe's per-installation naming."""
    digest = hashlib.sha256(os.path.abspath(data_folder).lower().encode("utf-8")).hexdigest()[:12]
    return os.path.join(data_folder, "peers-" + digest + ".sock")


def _at(given, key):
    return given.get(key) if isinstance(given, dict) else None


def _text(given, key):
    value = _at(given, key)
    return value if isinstance(value, str) else ""


def step_title(peer_tool, question):
    who = "其他 AI" if not peer_tool else peers_label(peer_tool)
    first = ""
    for line in (question or "").replace("\r\n", "\n").split("\n"):
        first = line.strip()
        if first:
            break
    if len(first) > 140:
        first = first[:140] + "…"
    return "请教 " + who + ("：" + first if first else "")


def own_tool(name):
    """Which of this server's tools a chat driver's step calls, by the name its tool gives it; "" for none."""
    name = name or ""
    for one in TOOL_NAMES:
        if name == one or name.endswith("__" + one) or name.endswith("_" + one):
            return one
    return ""


def step_of(tool, given):
    """The title of a step that calls one of this server's tools, and what it shows unfolded."""
    given = given if isinstance(given, dict) else {}
    word = lambda key: str(given.get(key) or "")
    if tool == TOOL_NAME:
        return step_title(word("tool"), word("question")), word("question")
    if tool == RESULT_NAME:
        who = peers_label(word("ask_id").rpartition("-")[0]) or "其他 AI"
        return "停止请教 " + who if given.get("stop") is True else "等待 " + who + " 的回答", ""
    if tool == delegations_mod.DELEGATE:
        title = word("title").strip() or next((l.strip() for l in word("task").replace("\r\n", "\n").split("\n") if l.strip()), "")
        if len(title) > 60:
            title = title[:60] + "…"
        return ("派给 " + peers_label(word("tool")) if word("tool") else "派出子任务") + ("：" + title if title else ""), word("task")
    if tool == CONVERSATION:
        return "跟进对话 " + word("session"), word("text")
    if tool == delegations_mod.SEND:
        return "续派子任务 " + word("task_id"), word("message")
    if tool == delegations_mod.STATUS:
        return "查看子任务 " + word("task_id"), ""
    if tool == delegations_mod.CANCEL:
        return "停止子任务 " + word("task_id"), word("reason")
    if tool == delegations_mod.ANSWER:
        return "回答子任务 " + word("task_id") + ("：" + word("answer") if word("answer") else ""), word("answer")
    if tool == delegations_mod.LIVE:
        return ("核对上线结果：" if word("stage") == "after" else "上线前检查：") + word("service"), word("note")
    return tool, ""


def peers_label(tool, labels=None):
    # A saved card may have come from another platform.
    fallback = "Antigravity CLI" if tool == "agy" else tool
    return (labels or {}).get(tool, tool_policy.LABELS.get(tool, fallback))


def read_frame(stream):
    """One length-prefixed frame: a little-endian four-byte length, then the bytes."""
    head = b""
    while len(head) < 4:
        part = stream.recv(4 - len(head))
        if not part:
            return None
        head += part
    length = int.from_bytes(head, "little")
    if length < 0 or length > MAX_FRAME_BYTES:
        return None
    body = b""
    while len(body) < length:
        part = stream.recv(length - len(body))
        if not part:
            return None
        body += part
    return body


def write_frame(stream, body):
    stream.sendall(len(body).to_bytes(4, "little") + body)


class McpServer:
    """The MCP server a chat is offered: what the tool is told to launch, and what is undone
    when the conversation ends."""

    def __init__(self, name, command, args, config_file, on_dispose=None, on_stopped=None, can_delegate=False):
        self.can_delegate = can_delegate
        self.name, self.command, self.args = name, command, args
        self.config_file = config_file
        self.on_dispose, self.on_stopped = on_dispose, on_stopped

    def stopped(self):
        """The conversation was stopped by its person: what it had begun through this server ends too."""
        if self.on_stopped:
            self.on_stopped()

    def dispose(self):
        if self.on_dispose:
            self.on_dispose()


class Question:
    """One question put to another AI: worked on by a thread of its own, waited for by any number of calls."""

    def __init__(self, tool, label, text, fresh):
        self.id = tool + "-" + secrets.token_hex(4)
        self.tool, self.label, self.text, self.fresh = tool, label, text, fresh
        self.asked = time.time()
        self.ended = threading.Event()
        self.stop_why = ""
        self.ok, self.result = False, ""
        self.partial = ""

    def end(self, ok, result):
        if not self.ended.is_set():
            self.ok, self.result = ok, result
            self.ended.set()

    def fail(self, why):
        """An end without an answer: why, and what had been written until then."""
        self.end(False, why + ("\n\n中断前已写出的部分：\n" + self.partial if self.partial else ""))

    def still_working(self):
        spent = int(time.time() - self.asked)
        partial = self.partial
        if len(partial) > PARTIAL_CHARS:
            partial = "…" + partial[-PARTIAL_CHARS:]
        return ("【对方仍在工作，没有被打断】" + self.label + " 还没答完（已用 " + ("%d 分 " % (spent // 60) if spent >= 60 else "") + "%d 秒" % (spent % 60) +
                "）。ask_id：" + self.id + "\n请调用 ask_result，ask_id 填 " + self.id +
                "，它会等到对方答完再返回；仍未答完就再调用一次。不要重复提问，拿到完整回答前不要当作对方已经答复。" +
                ("\n\n目前已写出的部分（未完）：\n" + partial if partial else ""))

    def page(self, offset):
        """The result from offset on, as much as one call gives, and how to fetch what follows."""
        rest = self.result[max(0, offset):]
        if len(rest) <= MAX_ANSWER_CHARS:
            return rest
        part = rest[:MAX_ANSWER_CHARS]
        line = part.rfind("\n")
        if line > len(part) // 2:
            part = part[:line + 1]
        following = max(0, offset) + len(part)
        return (part.rstrip() + "\n\n…（全文 %d 字，以上到第 %d 字。取后文：调用 ask_result，ask_id 填 %s，offset 填 %d）"
                % (len(self.result), following, self.id, following))


class Peers:
    """The seats of this machine, and the Unix-domain socket that serves them."""

    def __init__(self, sock_path, policy, quota_of=None, config_dir="", labels=None,
                 open_read_only=None, chat_tools=("claude", "codex"), bridge_script=None, delegations=None, conversation=None):
        self.path = sock_path
        self.policy = policy
        self.quota_of = quota_of or (lambda tool: [])
        self.config_dir = config_dir
        self.labels = labels or {}
        self.open_read_only = open_read_only      # (tool, launcher, folder) -> a Chat without MCP
        self.chat_tools = tuple(chat_tools)
        self.bridge_script = os.path.abspath(bridge_script or sys.argv[0])
        self.delegations, self.conversation = delegations, conversation
        self.timeout_seconds, self.quiet_seconds = DEFAULT_TIMEOUT_SECONDS, QUIET_SECONDS
        self.gate = threading.RLock()
        self.seats = {}
        self.disposed = False
        self.listener = None
        if self.path and hasattr(socket, "AF_UNIX"):
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), mode=0o700, exist_ok=True)
            if os.path.exists(self.path):
                os.remove(self.path)
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.listener.bind(self.path)
            os.chmod(self.path, 0o600)
            self.listener.listen(8)
            threading.Thread(target=self._accept, daemon=True, name="peers").start()

    def offer(self, caller_tool, folder, terminal="", child=False, leads=False):
        """Offers `ask_ai` to a conversation of caller_tool working in folder, and to one the phone runs (`terminal`)
        that is no task itself (`child`) the task tools. `leads`: it is begun to lead a team, which may not know it yet
        when its tool asks what there is. None when there is nothing to offer."""
        tasks = self.delegations is not None and bool(terminal) and not child
        if self.disposed or not folder or not (self.available_peers(caller_tool) or tasks or self.can_check_live({"terminal": terminal})):
            return None
        token = secrets.token_hex(16)
        command, args = self.bridge_command(token)
        config_file = self._write_claude_config(token, command, args)
        seat = {"token": token, "caller_tool": caller_tool or "", "folder": folder, "terminal": terminal or "", "child": bool(child), "leads": bool(leads),
                "config_file": config_file, "consultants": {}, "questions": [], "closed": False}
        with self.gate:
            if self.disposed:
                self._delete_quietly(config_file)
                return None
            self.seats[token] = seat
        return McpServer(SERVER_NAME, command, args, config_file, can_delegate=tasks,
                         on_dispose=lambda: self.withdraw(token), on_stopped=lambda: self._stop_all(seat, "原对话被停止"))

    def bridge_command(self, token):
        """What the tool launches as its MCP server for this seat: this Python interpreter and
        agent script, told the socket path and the seat's token."""
        return sys.executable, [self.bridge_script, MCP_FLAG, self.path or "", token]

    def _write_claude_config(self, token, command, args):
        if not self.config_dir:
            return ""
        try:
            os.makedirs(self.config_dir, mode=0o700, exist_ok=True)
            file = os.path.join(self.config_dir, "mcp-" + token + ".json")
            fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"mcpServers": {SERVER_NAME: {"command": command, "args": args}}}, stream)
            return file
        except OSError:
            return ""

    def withdraw(self, token):
        with self.gate:
            seat = self.seats.pop(token, None)
        if seat:
            self._close_seat(seat)

    def _close_seat(self, seat):
        with self.gate:
            seat["closed"] = True
            chats = [one["chat"] for one in seat["consultants"].values() if one.get("chat")]
            seat["consultants"] = {}
        self._stop_all(seat, "原对话已结束")
        for chat in chats:
            try:
                chat.dispose()
            except Exception:
                pass
        self._delete_quietly(seat.get("config_file"))

    @staticmethod
    def _delete_quietly(file):
        if file:
            try:
                os.remove(file)
            except OSError:
                pass

    def dispose_all(self):
        if self.disposed:
            return
        self.disposed = True
        with self.gate:
            active = list(self.seats.values())
            self.seats.clear()
        for seat in active:
            self._close_seat(seat)
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
            self.listener = None
        if self.path:
            self._delete_quietly(self.path)

    def available_tools(self):
        return [tool for tool in self.chat_tools if self.policy.allows(tool, True)]

    def available_peers(self, caller_tool):
        return [tool for tool in self.available_tools() if tool != caller_tool]

    def crew_of(self, seat):
        """The tools a conversation may give work to: those of its team where it leads one, else those installed here."""
        listed = self.delegations.available(seat["terminal"]) if self.delegations is not None else None
        return self.available_tools() if listed is None else listed

    def can_delegate(self, seat):
        return self.delegations is not None and bool(seat.get("terminal")) and not seat.get("child") and bool(self.crew_of(seat))

    def can_check_live(self, seat):
        return self.delegations is not None and bool(seat.get("terminal")) and self.delegations.may_check(seat["terminal"])

    def tool_lines(self, tools):
        """One line per tool for the lists the AI reads: its name, what it is good at, and how much is left."""
        lines = []
        for peer in tools:
            strength = "，" + crew.STRENGTHS[peer] if peer in crew.STRENGTHS else ""
            quota = ""
            try:
                room = self.room(self.quota_of(peer))
            except Exception:
                room = "额度未知"
            if room != "额度未知":
                quota = "；" + room + ("（非必要请勿调用）" if room.endswith("紧张") else "")
            lines.append("- " + peer + "（" + peers_label(peer, self.labels) + strength + quota + "）")
        return lines

    def tool_definitions(self, seat):
        live = bool(seat.get("leads")) or self.can_check_live(seat)
        tasks = self.task_tool_definitions(self.crew_of(seat), live) if self.can_delegate(seat) else []
        if self.conversation and seat.get("terminal") and not seat.get("child"):
            tasks.append({"name": CONVERSATION,
                          "description": "向已有对话发送跟进指令。原领队地址转给现任领队，原成员地址沿用原子任务。普通对话每次需用户确认，不可代为确认。",
                          "inputSchema": {"type": "object", "properties": {k: {"type": "string", "maxLength": n}
                                          for k, n in (("tool", 32), ("session", 128), ("text", 2000))},
                                          "required": ["tool", "session", "text"], "additionalProperties": False}})
        if live:
            tasks.append(self.live_tool_definition())
        peers = self.available_peers(seat["caller_tool"])
        if not peers:
            return tasks
        lines = self.tool_lines(peers)
        description = ("向同一项目中的另一位 AI 只读请教或请求交叉审查（例如架构权衡、疑难排查、方案复核或代码审查）。"
                       "对方默认只读，只给意见、不修改文件；同一段对话内再次请教同一 AI 会延续上下文，传入 fresh=true 可开启新上下文。\n"
                       "对方需要较长时间时，会先返回“仍在工作”和 ask_id，对方不会被打断，再用 ask_result 取回完整回答。\n"
                       "当前可请教的 AI：\n" + "\n".join(lines) +
                       "\n标记“紧张”的 AI 额度已用 80% 以上，尽量减少调用或保持问题简短。")
        return [{"name": TOOL_NAME, "description": description,
                 "inputSchema": {"type": "object", "properties": {
                     "tool": {"type": "string", "enum": peers,
                              "description": "要请教的 AI 工具名：" + " / ".join(peers)},
                     "question": {"type": "string",
                                  "description": "具体问题、背景、涉及的文件路径及希望对方重点核验或拍板的点"},
                     "fresh": {"type": "boolean",
                               "description": "为 true 时不延续本次对话里与该 AI 之前的请教记录，另起一段新的只读上下文（默认 false）"}},
                     "required": ["tool", "question"], "additionalProperties": False},
                 "annotations": {"title": "请教另一位 AI（只读）", "readOnlyHint": True,
                                 "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}},
                {"name": RESULT_NAME,
                 "description": "取回 ask_ai 返回“仍在工作”的请教的完整回答。会等到对方答完再返回；仍未答完时会说明进展，再调用一次即可，对方一直不会被打断。回答较长时按返回的 offset 继续取后文。",
                 "inputSchema": {"type": "object", "properties": {
                     "ask_id": {"type": "string", "description": "ask_ai 返回的 ask_id"},
                     "offset": {"type": "integer", "minimum": 0, "description": "选填：从第几个字开始取，按上次返回的提示填写"},
                     "stop": {"type": "boolean", "description": "选填：为 true 时停止这次请教，返回已写出的部分。只在不再需要回答时使用"}},
                     "required": ["ask_id"], "additionalProperties": False},
                 "annotations": {"title": "取回请教的回答", "readOnlyHint": True, "destructiveHint": False,
                                 "idempotentHint": True, "openWorldHint": False}}] + tasks

    @staticmethod
    def live_actions(about):
        return {"type": "array", "items": {"type": "string", "enum": list(live_grant.ACTIONS)},
                "description": about + "：backup 备份，modify 修改线上文件，restart 重启受影响的服务，verify 真实验证，release 发布版本"}

    def live_tool_definition(self):
        """`live_check`, for the leader of a team and its members (the same words as agent-windows/Peers.cs)."""
        text = lambda about: {"type": "string", "description": about}
        one = lambda about, *of: {"type": "string", "enum": list(of), "description": about}
        return {"name": delegations_mod.LIVE,
                "description": "线上改动前后的检查：核对用户授权、预检、备份、回滚和文件哈希，通过后直接执行，不再请用户确认。未通过时返回具体原因。本工具不连接服务器，只按你填写的核对结果判断并记录。",
                "inputSchema": {"type": "object", "properties": {
                    "stage": one("before：改动前；after：改动后", "before", "after"), "service": text("目标线上服务"),
                    "actions": self.live_actions("这次要做的操作"),
                    "preflight": one("before 必填：runbook 要求的核查是否通过", "passed", "failed"),
                    "backup": text("修改文件时必填：备份的位置"), "rollback": text("修改文件时必填：回滚办法"),
                    "files": {"type": "array", "description": "修改文件时必填：要改的线上文件", "items": {"type": "object", "properties": {
                        "path": text("线上路径"), "expected_sha256": text("改前基线的 SHA-256，新文件填 absent"),
                        "actual_sha256": text("刚从线上读到的 SHA-256，不存在填 absent")},
                        "required": ["path", "expected_sha256", "actual_sha256"], "additionalProperties": False}},
                    "health": one("after 必填：健康检查和真实验证是否通过", "passed", "failed"),
                    "note": text("未通过时写明哪一项，不写凭据")}, "required": ["stage", "service"], "additionalProperties": False},
                "annotations": {"title": "线上检查", "readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}

    def task_tool_definitions(self, tools, live=False):
        """The task tools (the same words as agent-windows/Peers.cs): their descriptions are the rules the AI works by.
        `live`: for the leader of a team, which may give out work online."""
        schema = lambda properties, required: {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
        text = lambda about: {"type": "string", "description": about}
        marks = lambda title, read_only, destructive: {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive,
                                                       "idempotentHint": read_only, "openWorldHint": False}
        task_id = text("delegate_task 返回的 task_id")
        many = lambda about: {"type": "array", "items": {"type": "string"}, "description": about}
        about = ("派一位 AI 完成新的独立工作。已有工作优先跟进原目标，避免另开对话。新子任务看不到你的对话历史，task 里要写清背景、范围和要交回的验收证据。"
                 + delegations_mod.REFERENCE_GUIDE + "调用会立即返回 task_id，子任务在后台进行，完成后结果会作为一条消息自动送回这段对话：不要查询或等待，继续做其它事，没有其它事就结束本轮回答。\n"
                 "选人：写 kind，由电脑端按专长和剩余额度选 AI，额度用尽时自动换人；用户点名或你确有理由时才写 tool。\n"
                 "并行：互不依赖的工作同时派出，用 files 写明各自要改的文件，写了同样文件的会自动排队；要用到别的子任务结果的用 after 写它的 task_id，前者完成后自动开始并带上结果，不必等结果回来再派。\n"
                 "续派：要补充、返工或接着做，用 task_send 交给原来的子任务，它记得之前的内容，不要另派新的。\n"
                 "适合：需要另一种工具的长处；几块互不依赖的工作要并行；需要独立的 Git 工作树（isolation=worktree，改动不进主目录）。\n"
                 "简单的活自己做，审查意见里的小问题自己改。你自带的子代理不算派工，用户看不到它们的进度，只用来辅助你自己那部分的查找。给成员分工用本工具。\n"
                 "子任务的权限不超过本对话；本对话被停止或结束时，子任务一并停止。\n"
                 "可派的 AI：\n" + "\n".join(self.tool_lines(tools)))
        return [
            {"name": delegations_mod.DELEGATE, "description": about, "inputSchema": schema({
                "tool": {"type": "string", "enum": list(tools), "description": "选填，点名由谁做：" + " / ".join(tools) + "；省略时按 kind 选"},
                "kind": {"type": "string", "enum": list(crew.KINDS), "description": "工作类型：" + crew.kinds_line() + "。review 和 research 默认只读"},
                "task": text("完整的任务说明：背景与已定约束、成品与范围、接口约定、已有线索、要交回的验收证据"),
                "task_id": text("续派本对话派出的子任务，等同 task_send，只需另填 task"),
                "session": text("按原会话编号续派本对话的子任务，找不到唯一目标时不会新建"),
                "files": many("选填：它要改的文件或文件夹（相对项目目录）"),
                "references": many("只读参考文件的项目相对路径，如 refs/首页.png、refs/page.html。与 files 分开，不占用写入队列。"),
                "after": many("选填：要等哪些子任务完成（task_id），它们的结果会一并交给它"),
                "read_only": {"type": "boolean", "description": "选填：只检查、不改文件"},
                "title": text("卡片上显示的简短标题，不超过 20 字"),
                "model": text("选填，仅 Claude Code 和 Codex：模型名或别名（如 opus、sonnet、haiku）。省略时 Claude Code 使用 Opus，其余使用工具自己的默认模型。"),
                "isolation": {"type": "string", "enum": list(delegations_mod.ISOLATIONS),
                              "description": "shared（默认）：在本项目目录里工作；worktree：在新的独立 Git 工作树里工作，改动不进主目录"},
                **({"live": {"type": "object", "additionalProperties": False, "required": ["service"],
                             "description": "派线上修改、发布或真实联调时填写。须在用户的【线上授权】内，否则不派出并说明缺少哪项授权",
                             "properties": {"service": text("目标线上服务"), "actions": self.live_actions("选填，默认除 release 外的全部操作")}}} if live else {})}, ["task"]),
             "annotations": marks("派出子任务", False, False)},
            {"name": delegations_mod.SEND, "description": "对你派出的一个子任务说话。还在做的会马上看到；已经结束的在原来的对话里接着做，做完再送回结果。用于补充要求、纠正方向、按审查意见返工。",
             "inputSchema": schema({"task_id": task_id, "message": text("要补充或要它接着做的内容")}, ["task_id", "message"]),
             "annotations": marks("续派子任务", False, False)},
            {"name": delegations_mod.STATUS, "description": "读取你派出的一个子任务的状态和结果。只在送回的消息说“用 task_status 读取”或用户问起时用；不要用来轮询进行中的子任务。",
             "inputSchema": schema({"task_id": task_id}, ["task_id"]), "annotations": marks("查看子任务", True, False)},
            {"name": delegations_mod.CANCEL, "description": "停止你派出的一个子任务：不再需要、要换人重做或用户要求少派时。已经结束的子任务保留结果。",
             "inputSchema": schema({"task_id": task_id, "reason": text("选填：停止的原因")}, ["task_id"]), "annotations": marks("停止子任务", False, True)},
            {"name": delegations_mod.ANSWER, "description": "回答子任务提出的问题（送回的消息会列出问题和选项）。答案能从任务和用户的要求推出时才代答，推不出时先问用户。",
             "inputSchema": schema({"task_id": task_id, "answer": text("选项的序号（从 1 开始）或选项原文")}, ["task_id", "answer"]),
             "annotations": marks("回答子任务的问题", False, False)}]

    def task_call(self, seat, name, args):
        if name == CONVERSATION:
            if not self.conversation or not seat.get("terminal") or seat.get("child") or seat.get("closed"):
                return self._fail("这段对话不能发送指令")
            if not isinstance(args, dict) or set(args) != {"tool", "session", "text"} or any(
                    not isinstance(args[k], str) or not args[k].strip() or len(args[k]) > n
                    for k, n in (("tool", 32), ("session", 128), ("text", 2000))):
                return self._fail("接收方或指令无效")
            return self.conversation(seat, args["tool"], args["session"], args["text"])
        if name == delegations_mod.LIVE:
            return self.delegations.live_check(seat["terminal"], args) if self.can_check_live(seat) else self._fail("缺少授权：只有协作任务可以使用 live_check")
        if not self.can_delegate(seat):
            return self._fail("这段对话不能派出子任务")
        args = args if isinstance(args, dict) else {}
        d, task_id = self.delegations, str(args.get("task_id") or "")
        back = (d.start(seat["terminal"], seat["caller_tool"], args) if name == delegations_mod.DELEGATE
                else d.send(seat["terminal"], task_id, args.get("message")) if name == delegations_mod.SEND
                else d.status(seat["terminal"], task_id) if name == delegations_mod.STATUS
                else d.cancel(seat["terminal"], task_id, str(args.get("reason") or "")) if name == delegations_mod.CANCEL
                else d.answer(seat["terminal"], task_id, str(args.get("answer") if args.get("answer") is not None else "")) if name == delegations_mod.ANSWER
                else self._fail("不支持的工具：" + str(name)))
        if back.get("ok") is not True:
            return back
        return {"ok": True, "text": d.said(name, back)}

    def room(self, windows):
        if not windows:
            return "额度未知"
        said = []
        for one in windows:
            name = {"five_hour": "5 小时窗口", "seven_day": "本周"}.get(one["name"], one["name"])
            said.append(name + "已用 " + str(round(one["used"])) + "%" +
                        ("（" + _when(one["resets"]) + " 重置）" if one.get("resets", 0) > 0 else ""))
        exhausted = tool_policy.exhausted(tool_policy.usage(windows))
        tag = "，已用尽（不可派工）" if exhausted else ("，紧张" if any(round(one["used"]) >= 80 for one in windows) else "")
        return "额度：" + "，".join(said) + tag

    def ask(self, seat, peer_tool, question, fresh):
        peer_tool = (peer_tool or "").strip().lower()
        question = (question or "").strip()
        if not question:
            return self._fail("请提供要请教的具体问题")
        if len(question) > MAX_QUESTION_CHARS:
            question = question[:MAX_QUESTION_CHARS] + "\n…（问题过长，后文已省略）"
        if peer_tool not in self.chat_tools:
            return self._fail("不支持请教工具：" + peer_tool)
        if peer_tool == seat["caller_tool"]:
            return self._fail("不能请教自己，请选择另一位 AI")
        try:
            launcher = self.policy.require(peer_tool, True)
        except ValueError as refused:
            return self._fail(str(refused))
        if self.open_read_only is None:
            return self._fail("当前环境不支持只读请教")

        with self.gate:
            if seat["closed"] or self.disposed:
                return self._fail("原对话已结束")
            consultant = seat["consultants"].setdefault(peer_tool, {"chat": None, "turns": 0, "line": []})
            asked = Question(peer_tool, peers_label(peer_tool, self.labels), question, fresh)
            consultant["line"].append(asked)
            over = [one for one in seat["questions"] if one.ended.is_set()]
            for old in over[:max(0, len(over) - KEPT_ANSWERS + 1)]:
                seat["questions"].remove(old)
            seat["questions"].append(asked)
        threading.Thread(target=self._run, args=(seat, consultant, asked, launcher), daemon=True, name="consultation").start()
        return self._answered(asked, 0)

    def ask_result(self, seat, args):
        """The answer to an earlier question, waited for as long as one call may."""
        wanted = _text(args, "ask_id").strip().lower()
        with self.gate:
            asked = next((one for one in seat["questions"] if one.id == wanted), None)
        if asked is None:
            return self._fail("没有找到这个 ask_id，请核对 ask_ai 返回的编号；较早的回答不再保留")
        offset = _at(args, "offset") or 0
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return self._fail("offset 必须是非负整数")
        if _at(args, "stop") is True and not asked.ended.is_set():
            asked.stop_why = "提问方不再需要回答"
        return self._answered(asked, offset)

    def _answered(self, asked, offset):
        if not asked.ended.wait(self.timeout_seconds):
            return {"ok": True, "text": asked.still_working()}
        text = asked.page(offset)
        return {"ok": True, "text": text} if asked.ok else self._fail(text)

    def _stop_all(self, seat, why):
        with self.gate:
            questions = [one for one in seat["questions"] if not one.ended.is_set()]
        for one in questions:
            one.stop_why = why

    def _run(self, seat, consultant, asked, launcher):
        """Works on one question from its place in the line to its end."""
        try:
            while consultant["line"][0] is not asked and not asked.stop_why:
                time.sleep(0.05)
            if not asked.stop_why:
                self._consult(seat, consultant, asked, launcher)
        except Exception as ex:
            asked.fail(asked.label + " 未能完成回答：" + str(ex))
        finally:
            with self.gate:
                consultant["line"].remove(asked)
            asked.fail("请教已取消" + ("：" + asked.stop_why if asked.stop_why else ""))

    def _consult(self, seat, consultant, asked, launcher):
        label = asked.label
        if asked.fresh or consultant["chat"] is None or consultant["chat"].closed:
            self._drop(consultant)
            try:
                chat = self.open_read_only(asked.tool, launcher, seat["folder"])
            except Exception as ex:
                return asked.fail("未能启动 " + label + "：" + str(ex))
            chat.auto_ask = True      # reads allowed, everything else denied
            with self.gate:
                consultant["chat"], gone = chat, seat["closed"] or self.disposed
            if gone:                  # closed while this one was being opened: nobody else will end it
                return self._drop(consultant)
        chat = consultant["chat"]
        prompt = "【继续请教】\n" + asked.text if consultant["turns"] else (
            "【只读请教】同一项目里的另一位 AI（" + peers_label(seat["caller_tool"], self.labels) +
            "）向你请教以下问题。请只读查看所需文件并直接给出简明、具体、可操作的意见；不要修改任何文件，"
            "不要执行会改动状态的命令，也不要等待额外确认。\n时间安排：对方每次等待约 %d 秒，简单的问题请在这之内答完。"
            "需要深入查看时可以继续，不会被打断：先写一两句初步判断，再接着查，最后一条消息给出完整回答。\n\n" % self.timeout_seconds + asked.text)
        consultant["turns"] += 1

        done, answer = threading.Event(), {}

        def on_turned(how, said):
            answer["how"], answer["said"] = how, (said or "").strip()
            done.set()

        chat.turned = on_turned
        try:
            try:
                chat.say(prompt)
            except Exception as ex:
                self._drop(consultant)
                return asked.fail(label + " 没有收下问题：" + str(ex))
            events, alive = -1, time.monotonic()
            while not done.wait(0.2):
                asked.partial = (getattr(chat, "turn_words", "") or "").strip() or asked.partial
                seen = len(getattr(chat, "pending", ()))
                if seen != events:
                    events, alive = seen, time.monotonic()
                if asked.stop_why:
                    # The end of the stopped turn is waited for here, or the next question would take it for its own.
                    try:
                        chat.stop_turn()
                    except Exception:
                        pass
                    if chat.closed or not done.wait(STOP_PATIENCE):
                        self._drop(consultant)
                    return None
                if chat.closed and not done.wait(1):
                    self._drop(consultant)
                    return asked.fail(label + " 未能完成回答：已提前退出")
                if time.monotonic() - alive >= self.quiet_seconds:
                    self._drop(consultant)
                    return asked.fail(label + " 连续 %d 分钟没有任何动静，已停止" % max(1, self.quiet_seconds // 60))
        finally:
            chat.turned = None
        how, said = answer["how"], answer["said"]
        if how == "done":
            return asked.end(True, said) if said else asked.fail(label + " 没有给出文字回答")
        if chat.closed:
            self._drop(consultant)
        return asked.fail(label + " 未能完成回答：" + ("被停止" if how == "stopped" else said[-200:] or "执行出错"))

    def _drop(self, consultant):
        with self.gate:
            chat, consultant["chat"], consultant["turns"] = consultant["chat"], None, 0
        if chat is not None:
            self._reset(chat)

    @staticmethod
    def _reset(chat):
        try:
            chat.dispose()
        except Exception:
            pass

    @staticmethod
    def _fail(error):
        return {"ok": False, "error": error}

    def handle_request(self, req):
        """Handles one decoded request dict; shared by the socket server and unit tests."""
        if not isinstance(req, dict):
            return self._fail("不支持的请求")
        op, token = _text(req, "op"), _text(req, "token")
        with self.gate:
            seat = self.seats.get(token)
        if seat is None or seat["closed"]:
            return {"ok": True, "tools": []} if op == "list" else self._fail("当前对话已结束，无法请教其他 AI")
        if op == "list":
            return {"ok": True, "tools": self.tool_definitions(seat)}
        if op == "instructions":
            parts = [DISPATCH] if self.can_delegate(seat) else []
            if self.available_peers(seat["caller_tool"]):
                parts.append(CONSULT)
            return {"instructions": "\n".join(parts)}
        if op == "call":
            return self.ask(seat, _text(req, "tool"), _text(req, "question"), _at(req, "fresh") is True)
        if op == "result":
            return self.ask_result(seat, _at(req, "args"))
        if op == "task":
            return self.task_call(seat, _text(req, "name"), _at(req, "args"))
        return self._fail("不支持的请求")

    # ---- the socket server: one frame in, one reply out (as the Windows pipe serves)
    def _accept(self):
        while not self.disposed and self.listener is not None:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                if self.disposed:
                    return
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                raw = read_frame(conn)
                if raw is None:
                    return
                req = json.loads(raw.decode("utf-8"))
                reply = self.handle_request(req)
                write_frame(conn, json.dumps(reply, ensure_ascii=False).encode("utf-8"))
            except (OSError, ValueError):
                pass


def _when(seconds):
    moment = time.localtime(max(0, seconds))
    return time.strftime("%H:%M", moment) if time.strftime("%Y-%m-%d", moment) == time.strftime("%Y-%m-%d") \
        else time.strftime("%m月%d日 %H:%M", moment)


def bridge(sock_path, token, input=None, output=None, call_handler=None):
    """A stdio MCP server for one seat: the tool launches this as
    `python3 agent.py --mcp <socket> <token>`, and the calls it is asked forward to the socket.
    Runs until the input ends. Returns 0."""
    write_lock = threading.Lock()
    stream_in = input if input is not None else sys.stdin
    stream_out = output if output is not None else sys.stdout

    def send(message):
        with write_lock:
            stream_out.write(json.dumps(message, ensure_ascii=False) + "\n")
            stream_out.flush()

    def reply(request_id, result):
        send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def fail(request_id, code, message):
        send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})

    def tool_result(text, is_error):
        return {"content": [{"type": "text", "text": text or ""}], "isError": is_error}

    def pipe_call(payload, timeout_ms=3000):
        if call_handler is not None:
            return call_handler(payload, timeout_ms)
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(timeout_ms / 1000.0)
                client.connect(sock_path)
                write_frame(client, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                raw = read_frame(client)
                return json.loads(raw.decode("utf-8")) if raw else None
        except (OSError, ValueError):
            return None

    def dispatch_call(request_id, payload):
        back = pipe_call(payload, (DEFAULT_TIMEOUT_SECONDS + 30) * 1000)
        ok = bool(back and _at(back, "ok") is True)
        text = _text(back, "text") if ok else (_text(back, "error") or ("请教失败" if payload["op"] in ("call", "result") else "子任务操作失败")) if back else "电脑端协作服务暂时不可用或调用已取消"
        reply(request_id, tool_result(text, not ok))

    for raw in stream_in:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue
        request_id, method = msg["id"], _text(msg, "method")
        params = _at(msg, "params") or {}
        if method == "initialize":
            version = _text(params, "protocolVersion") or "2025-03-26"
            hints = pipe_call({"op": "instructions", "token": token}, 1500)
            reply(request_id, {"protocolVersion": version,
                               "instructions": _text(hints, "instructions") if hints else "",
                               "capabilities": {"tools": {}},
                               "serverInfo": {"name": "remote-ai", "version": "1"}})
        elif method == "ping":
            reply(request_id, {})
        elif method == "resources/list":
            reply(request_id, {"resources": []})
        elif method == "prompts/list":
            reply(request_id, {"prompts": []})
        elif method == "tools/list":
            back = pipe_call({"op": "list", "token": token}, 3000)
            tools = (_at(back, "tools") or []) if back else []
            reply(request_id, {"tools": tools})
        elif method == "tools/call":
            name = _text(params, "name")
            arguments = _at(params, "arguments") or {}
            if name not in TOOL_NAMES:
                fail(request_id, -32602, "不支持的工具：" + name)
                continue
            payload = {"op": "call", "token": token,
                       "tool": _text(arguments, "tool"),
                       "question": _text(arguments, "question"),
                       "fresh": _at(arguments, "fresh") is True} if name == TOOL_NAME else \
                {"op": "result" if name == RESULT_NAME else "task", "token": token, "name": name, "args": arguments if isinstance(arguments, dict) else {}}
            threading.Thread(target=dispatch_call, args=(request_id, payload), daemon=True).start()
        else:
            fail(request_id, -32601, "Method not found")
    return 0
