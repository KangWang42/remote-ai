"""Work a conversation the phone runs hands to other AIs on this computer (`delegate_task`, offered to it by peers.py),
as the Windows program does (agent-windows/Delegations.cs); the leader of a team (teams.py) works by the same. Each task
is a conversation of its own, begun by this program, that the phone can open; it runs while the conversation that gave
it out goes on. When it ends its result is told to that conversation: at once where it waits, else as soon as its turn
ends, the results of several that ended meanwhile in one message. Nobody waits for a whole batch.
- Who does it: a named tool, else the one best placed for the `kind` of work (crew.py). A tool chosen that way whose
  account has run out is replaced by the next; one that was named is not, its failure is told.
- When: at once, unless it needs the result of other tasks (`after`, given to it with its first words), or would change
  files another task at work in the same folder has (`files`), or too many are at work.
- Afterwards: `task_send` steers a task at work, or gives one that ended more to do in the same conversation.
- Once it completed and its result was told, its conversation is closed (closer.py); one that failed, was stopped on the
  phone or asks for a decision stays open.
A question a task asks with choices is told too, and may be answered by that conversation (`task_answer`) or on the
phone. Stopping the conversation that gave the work out stops its tasks; so does its end."""
import re
import secrets
import threading
import time
import uuid

import closer
import crew
import live_grant
import tool_policy

MOST_RUNNING, MOST_OPEN = 6, 16     # tasks of one conversation at work at once (more wait), and not over yet
RESULT_CHARS = 12000
TASK_CHARS, TITLE_CHARS, STATUS_CHARS, HANDED_CHARS, MOST_KEPT = 20000, 40, 24000, 6000, 60
MOST_NUDGES = 2
SPENT_FOR = 20 * 60 * 1000          # how long a tool that said it has run out is passed over
ISOLATIONS = ("shared", "worktree")
MODEL_TOOLS = ("claude", "codex")   # the tools whose conversations take a model (agent.py CHAT_TOOLS)
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}")
DELEGATE, SEND, STATUS, CANCEL, ANSWER = "delegate_task", "task_send", "task_status", "task_cancel", "task_answer"
LIVE = "live_check"
REFERENCE_GUIDE = "有参考截图、页面或说明时，先确认文件在成员的项目或工作树中可读，把项目相对路径写入 references。只传路径，不传凭证、聊天正文或文件内容。"
STATES = {"queued": "排队中", "running": "进行中", "waiting": "在等回答", "completed": "已完成", "failed": "失败", "cancelled": "已停止"}
# A giver that is not there for the moment (a team whose leader is being replaced): its tasks go on, and what is owed
# is kept until `adopt` names the conversation that takes them over.
ABSENT = "team:"
IN_USE, NO_SESSION = "原对话正在使用，请等它空闲后再续派", "对话没有可核验的会话编号，没有自动关闭"
CLOSE_WAIT = 4.0                    # seconds a conversation that is closed is waited for before it is gone on with
DELIVERY_RETRY, DELIVERY_RETRY_MOST = 2000, 30000   # ms until a result that did not arrive is told again, doubled each time
KEEP_AT_IT = "【子任务】请等到当前操作返回，继续核对、修复并复测，完成后交回结果。确实无法继续时，写明阻塞原因和需要决定的事项。"

QUOTA_ERROR = re.compile(r"(hit your limit|rate[\s_-]*limit|usage[\s_-]*limit|quota(?: reached)?|out of credits"
                         r"|credit balance|upgrade your plan|too many requests|\b429\b|overloaded"
                         r"|额度|限额|已达上限|额度用尽|额度已用完|额度用完)", re.IGNORECASE)
# what an account that has run out answers instead of doing anything (agent-windows/Teams.cs QuotaStop)
QUOTA_STOP = re.compile(r"(quota (?:reached|exceeded|exhausted)|(?:usage|rate) limit (?:reached|exceeded)|hit your [\w\s-]{0,24}limit|out of credits"
                        r"|credit balance is too low|upgrade your (?:subscription|plan)|额度已用(?:尽|完)|额度用(?:尽|完)|已达(?:到)?(?:使用)?上限)", re.IGNORECASE)

_DOING = r"(?:generating|running|building|testing|compiling|checking|verifying|reviewing|inspecting|looking (?:at|into)|working on)"
_UNDERWAY = re.compile(
    r"(?:正在|还在|仍在)(?:运行|执行|跑|等待|等(?!待)|进行|测试|构建|编译|生成|检查|核对|验证|查看)(?!的)|待.{0,24}(?:返回|完成|结束|出来|跑完)后"
    r"|等.{0,24}(?:结果|完成|结束|跑完|返回)(?:后|再)|稍后(?:回报|汇报|继续|再)"
    r"|\b(?<!was )(?<!were )(?<!had been )(?<!no longer )(?:still running|in progress|waiting for)\b"
    r"|\b(?:will|['’]ll) (?:report|continue)\b|\b(?:once|as soon as) (?:it|they|the \w+) (?:finish(?:es)?|completes?|ends?|returns?)\b"
    r"|\b(?:I['’]m|I am|we['’]re|we are) (?:still |currently )?" + _DOING + r" [^.!?\r\n]+\bnow\b"
    r"|(?:^|[.!?;:\n]\s*)" + _DOING + r" [^.!?\r\n]+\bnow\b|(?:^|[.!?;:\n]\s*)now " + _DOING + r"\b", re.IGNORECASE)
_BLOCKED = re.compile(
    r"^[ \t>*_`#-]*(?:(?:阻塞|受阻|Blocked)[*_`]*[ \t]*[:：][*_` \t]*[^\s*_`]|\b(?:I|we) (?:cannot|can['’]t) (?:continue|proceed)\b"
    r"|(?:我(?:们)?)?(?:目前|暂时)?无法继续)", re.IGNORECASE | re.MULTILINE)
_FINISHED = re.compile(
    r"已(?:经)?(?:全部|均|都)?(?:通过|完成|跑完)|(?:核对|查验|验证|检查|复核)了|(?:测试|检查)(?:全部|均|都)?通过"
    r"|\b(?:I|we) (?:inspected|confirmed|verified)\b|\b(?<!not )(?:passed|succeeded)\b", re.IGNORECASE)

# a result that leaves something to its giver or the owner (`undecided`)
_ASKING = re.compile(r"^[ \t>*_`#-]*(?:TEAM|PANEL)\s*[:：]\s*WAIT\b|[?？][\s*_`）)」”]*\Z", re.IGNORECASE | re.MULTILINE)
_DECIDING = re.compile(r"(?:需要?|待|等待?|请)(?:用户|你|您|派工方|领队)[^。！!；;\n]{0,12}?(?:决定|确认|批准|授权|选择|拍板|答复|回答)")
_DENIED = re.compile(r"(?:无|没|不|未)[^。！!；;，,\n]*\Z")
_NOTHING = re.compile(r"[^。！!；;，,：:\n]{0,8}[:：]?[\s*_`-]*(?:没有|(?:无|暂无|不涉及|none)(?=[\s。.，,；;！!*_`]|\Z))", re.IGNORECASE)


class Refused(Exception):
    """What the hands refuse, in words for the AI that gave the work out."""


class NoTerminal(Refused):
    """The launch has not started and can be safely queued."""


def retry_time(windows):
    now = int(time.time())
    return max((int(w['resets']) for w in windows or [] if not w.get('group')
                and tool_policy.exhausted(w.get('used')) and (w.get('resets') or 0) > now), default=now + 1800)


class Hands:
    """begin(opening) -> {"terminal", "worktree", "branch"}, for a new conversation or (opening["session"]) one gone on
    with; state_of(terminal) -> starting/busy/confirm/idle or "" where it ended; say(terminal, words); stop(terminal);
    close(terminal); answer(terminal, ask, decision) -> bool; card(terminal, card): shows a task's card in the
    conversation that gave it out; label(tool) -> its name; session_of(terminal) -> its number in its tool, "" where it
    is not known; available(parent) -> the tools it may give work to; limits(tool) -> its quota windows.
    live_of(terminal) -> (what the owner allowed a conversation that leads a team to do online, its project), None where it
    leads none (live_grant.py); reads_only(terminal): whether a conversation may only read; live_noted(terminal, text): a
    line about work online for the record of the team it leads."""

    def __init__(self, begin, state_of, say, stop, close, answer, card, label=None, session_of=None, available=None, limits=None, *, policy,
                 live_of=None, reads_only=None, live_noted=None, delivery_allowed=None):
        self.begin, self.state_of, self.say, self.stop, self.close = begin, state_of, say, stop, close
        self.answer, self.card, self.label = answer, card, label or (lambda tool: tool)
        self.session_of, self.available, self.limits, self.policy = session_of or (lambda terminal: ""), available, limits, policy
        self.live_of, self.reads_only, self.live_noted = live_of or (lambda terminal: None), reads_only or (lambda terminal: False), live_noted
        self.delivery_allowed = delivery_allowed or (lambda terminal: True)
        self.auto_team = lambda parent: None
        self.member_model = lambda parent, tool: ""
        self.claim_retry = lambda parent, key, due: False


def _now():
    return int(time.time() * 1000)


def _line(text, most=200):
    for one in str(text or "").replace("\r\n", "\n").split("\n"):
        one = one.strip().lstrip("#-* ").strip()
        if one:
            return one if len(one) <= most else one[:most - 1] + "…"
    return ""


def _fold(text, most):
    if len(text) <= most:
        return text
    head = most * 2 // 3
    return text[:head] + "\n…（中间已省略）…\n" + text[-(most - head - 12):]


def _open(task):
    return task["state"] in ("queued", "running", "waiting")


def _many(given):
    """A list of words, however the AI wrote it (a JSON list, or one string with commas)."""
    if given is None:
        return []
    listed = given.split(",") if isinstance(given, str) else given if isinstance(given, (list, tuple)) else [given]
    return list(dict.fromkeys(one for one in (str(one or "").strip() for one in listed) if one))[:40]


def _reference_paths(items):
    """Only pass names. Never read or copy file contents into prompts or cards."""
    if not isinstance(items, list) or len(items) > 40:
        return None
    paths = []
    for path in items:
        if not isinstance(path, str) or len(path) > 512 or re.search(r'[\x00-\x1f\x7f-\x9f\u2028\u2029<>:"|?*#=]', path):
            return None
        path = path.replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        if (path.startswith("~") or any(not part.rstrip(" .") for part in path.split("/"))
                or not re.search(r"[^/]\.[a-zA-Z0-9_-]+$", path)
                or re.search(r"(^|/)(\.env|credentials?|secrets?|auth)(\.|/|$)|\.(key|pem|pfx|p12)$", path, re.I)):
            return None
        paths.append(path)
    return list(dict.fromkeys(paths))


def _path(path):
    path = path.replace("\\", "/").rstrip("/*")
    while path.startswith("./"):
        path = path[2:]
    return path.rstrip("/")


def _overlap(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def quota_stop(said):
    """Whether what a tool answered is only its account saying that it has run out."""
    text = (said or "").strip()
    return bool(text) and len(text) <= 600 and bool(QUOTA_STOP.search(text))


def progress(said):
    """Whether a task handed in a note of progress while what it waits for still runs, rather than its result."""
    said = (said or "").strip()
    if _BLOCKED.search(said):
        return False
    last = re.split(r"\n\s*\n", said)[-1][-400:]
    pending = list(_UNDERWAY.finditer(last))
    return bool(pending) and not _FINISHED.search(last, pending[-1].end())


def undecided(said):
    """Whether a result leaves something to its giver or the owner: it is blocked, asks, or names what is to be decided
    ("需要用户决定：…", but not "无需用户确认" or "需要用户决定的事：无")."""
    said = (said or "").strip()
    if _ASKING.search(said):
        return True
    return any(not _DENIED.search(said[max(0, found.start() - 10):found.start()])
               and not _NOTHING.match(said[found.end() - (1 if found.group().endswith("无") else 0):])
               for pattern in (_BLOCKED, _DECIDING) for found in pattern.finditer(said))


class Delegations:
    def __init__(self, hands, changed=None):
        self.hands, self.changed = hands, changed
        self.closer = closer.Closer(lambda terminal: self.hands.close(terminal))
        self.retries = {}           # conversation -> [how often telling it failed, when it is told again]
        self.gate = threading.RLock()
        self.tasks, self.owed, self.questions = {}, {}, {}
        self.spent = {}             # tool -> until when it is passed over
        self.begun = set()          # conversations that were begun: only of these it can be said that they are gone
        self.cards = {}             # task -> its cards still to be handed over, while one is being handed over (_show)

    # ---- what the AI that gives work out asks for (peers.py)
    def start(self, parent, parent_tool, args):
        args = args or {}
        word = lambda key: str(args.get(key) or "").strip()
        tool, kind, words, title = word("tool").lower(), word("kind").lower(), word("task"), _line(word("title"))
        isolation, only_reads = word("isolation").lower() or "shared", args.get("read_only")
        if not words:
            return _fail("请在 task 里写清子任务：背景、范围、负责的文件和要交回的验收证据")
        if len(words) > TASK_CHARS:
            return _fail("子任务说明太长（最多 %d 字），请精简或改为指向项目里的文件" % TASK_CHARS)
        if "team_id" in args:
            return _fail("请跟进原协作的领队，不能将协作编号用作新子任务")
        if "task_id" in args or "session" in args:
            task_id, session = word("task_id"), word("session")
            if args.keys() - {"task", "task_id", "session", "tool", "title"}:
                return _fail("续派沿用原任务的范围、权限和依赖，请用 task_send 补充要求")
            if ("task_id" in args and not task_id) or ("session" in args and not session):
                return _fail("请提供原任务或会话编号")
            matches = [t for t in self.given(parent) if (not task_id or t["id"] == task_id) and (not tool or t["tool"] == tool)
                       and (not session or session.lower() == (t["session"] or t["child"] and self.hands.session_of(t["child"]) or "").lower())]
            if len(matches) != 1:
                return _fail("无法唯一定位本对话派出的子任务，请核对原任务编号，不要另派")
            return self.send(parent, matches[0]["id"], words)
        if isolation not in ISOLATIONS:
            return _fail("isolation 只能是 shared 或 worktree")
        if kind and kind not in crew.KINDS:
            return _fail("kind 只能是 " + "、".join(crew.KINDS))
        model = word("model")
        if model and not MODEL_NAME.fullmatch(model):
            return _fail("模型名称无效")
        title = title or _line(words)
        if len(title) > TITLE_CHARS:
            title = title[:TITLE_CHARS - 1] + "…"
        after = _many(args.get("after"))
        references = _reference_paths(args.get("references", []))
        if references is None:
            return _fail("references 只接受项目内的参考文件相对路径数组，最多 40 项")
        task = {"id": secrets.token_hex(4), "parent": parent, "parent_tool": parent_tool or "", "child": "", "tool": tool, "kind": kind,
                "title": title, "worktree": "", "branch": "", "state": "running", "result": "", "error": "", "note": "", "started": _now(), "ended": 0,
                # what it was given to do, what it is told when it begins (or goes on), and its conversation in the tool
                "words": words, "next": "", "session": "", "isolated": isolation == "worktree",
                "read": crew.reads(kind) if only_reads is None else str(only_reads).lower() == "true",
                "references": references, "after": after, "files": [f for f in dict.fromkeys(_path(one) for one in _many(args.get("files"))) if f],
                # the tool was chosen here, so that another may take over; those that were tried
                "chosen": False, "tried": [], "turns": 0, "nudged": 0,
                # the model, whether it is the default rather than one that was asked for, and what is to be said of it
                "model": "", "assumed": False, "model_note": "",
                # what it is to do online and how its last check stood, None for none. Whether it may is the team's grant
                # alone, asked anew each time; `live_told`: which grant its conversation knows of ("at"), 0 for none
                "live": None, "live_told": 0,
                "ask": "", "question": "", "choices": [], "delivered": False, **self._unclosed()}
        if args.get("live") is not None:
            task["live"], wrong = live_grant.asked_for(args["live"])
            wrong = wrong or self._live_barred(task)
            if wrong:
                return _fail(wrong)
        with self.gate:
            for one in after:
                before = self.tasks.get(one)
                if before is None or before["parent"] != parent:
                    return _fail("after 里没有找到这个子任务：" + one)
                if before["state"] in ("failed", "cancelled"):
                    return _fail("前置子任务 %s 没有完成（%s），请先处理它" % (one, STATES[before["state"]]))
            if sum(1 for t in self.tasks.values() if t["parent"] == parent and _open(t)) >= MOST_OPEN:
                return _fail("这段对话已有 %d 个未结束的子任务，请等其中一些完成或用 task_cancel 取消后再派" % MOST_OPEN)
        # named, or chosen for the kind of work among those this conversation may give work to
        if tool in ("", "auto"):
            task["tool"], task["chosen"] = self._pick(task), True
            if not task["tool"]:
                return _fail("现在没有可以派工的 AI（没有安装，或额度已用尽），请自己完成或告诉用户")
        else:
            allowed = self.available(parent)
            try:
                self.hands.policy.require(tool, automatic=allowed is None or tool not in allowed)
            except tool_policy.Refused as refused:
                return _fail(str(refused))
            if allowed is not None and tool not in allowed:
                return _fail("这里不能派给 %s，可派：%s" % (tool, "、".join(allowed)))
        if model and task["tool"] not in MODEL_TOOLS:
            return _fail("这台电脑上只有 Claude Code 和 Codex 的子任务可以指定模型")
        self._set_model(task, model)
        with self.gate:
            self.tasks[task["id"]] = task
            task["note"] = self._waits(task)
            task["state"] = "queued" if task["note"] else "running"
        if task["state"] == "running":
            refused = self._launch(task)
            if refused is not None:
                with self.gate:
                    self.tasks.pop(task["id"], None)
                return _fail(refused)
        self._show(task)
        back = self._shown(task)
        back["next"] = "完成后结果会自动作为一条消息送回这段对话。不要查询或等待它；继续做其它事，没有其它事就结束本轮回答。"
        return _ok(back)

    @staticmethod
    def _set_model(task, named=""):
        """The model a task is begun with: the one that was named, else the default for its tool (crew.py). Set once,
        so that going on with the task, also after a restart, keeps it."""
        task.update(model=named or crew.default_model(task["tool"]), assumed=not named, model_note="")

    def available(self, parent):
        """The tools a conversation may give work to; None where that is not known here."""
        if not self.hands.available:
            return None
        return [tool for tool in self.hands.available(parent) or [] if self.hands.policy.allows(tool)]

    def status(self, parent, task_id):
        task = self._mine(parent, task_id)
        if task is None:
            return _fail("没有找到这个子任务：" + str(task_id))
        child_state = self._state_of(task["child"])
        with self.gate:
            self._settle(task, child_state)
            back = self._shown(task)
            if task["state"] in ("completed", "failed"):
                if task["result"]:
                    back["result"] = _fold(task["result"], STATUS_CHARS)
                task["delivered"] = task["returned"] = True
            if task["state"] in ("queued", "running"):
                back["next"] = "子任务还没有结束，完成后结果会自动送回，不必再查询。"
        self._tidy()
        return _ok(back)

    def cancel(self, parent, task_id, reason=""):
        task = self._mine(parent, task_id)
        if task is None:
            return _fail("没有找到这个子任务：" + str(task_id))
        with self.gate:
            stopping = _open(task)
            if stopping:
                self._end(task, "cancelled", _line(reason), True)
        if stopping:
            self._halt(task)
            self._show(task)
            self._advance(parent)
        return _ok(self._shown(task))

    def send(self, parent, task_id, message, from_user=False):
        """Says something to a task. At work, it hears it now (or at its next step); not begun, it is begun with it;
        over, it takes it up in the same conversation and reports again."""
        task, message = self._mine(parent, task_id), str(message or "").strip()
        if task is None:
            return _fail("没有找到这个子任务：" + str(task_id))
        if not message:
            return _fail("请在 message 里写要对子任务说的话")
        if len(message) > TASK_CHARS:
            return _fail("要说的话太长（最多 %d 字）" % TASK_CHARS)
        with self.gate:
            still = "" if _open(task) else task["child"]
            recover_for = "" if task["session"] else still
        if self._in_use(still):
            return _fail(IN_USE)
        recovered = self.hands.session_of(recover_for) if recover_for else ""
        words = ("【用户补充】\n" if from_user else "【派工方补充】\n") + message
        with self.gate:
            child = task["child"]
            if task.get("retry_at"):
                if not task["session"]:
                    return _fail("原子任务没有可核验的会话编号，不能安全续接")
                task.update(next=words, retry_at=0, retries=0, tried=[], note=self._waits(task))
                task["state"] = "queued" if task["note"] else "running"
                how = "queued" if task["note"] else "reopened"
            elif task["state"] == "queued":
                task["next" if task["next"] else "words"] += "\n\n" + words
                how = "queued"
            elif _open(task):
                how = "told"
            else:
                if not task["session"] and child == recover_for and recovered:
                    task["session"] = recovered
                if not task["session"]:
                    return _fail("原子任务没有可核验的会话编号，不能安全续接；请先核对原任务，不要另派")
                if sum(1 for t in self.tasks.values() if t["parent"] == parent and _open(t)) >= MOST_OPEN:
                    return _fail("未结束的子任务太多，请等其中一些完成后再续派")
                # (one that never began still wants the results it was to be given; those that were lost are not waited for)
                after = [] if child else [k for k in task["after"] if k in self.tasks and (_open(self.tasks[k]) or self.tasks[k]["state"] == "completed")]
                task.update(next=words + "\n\n请在原来的范围内继续，做完后写清这次的结果、改动的文件和验证证据。", turns=task["turns"] + 1,
                            nudged=0, delivered=False, returned=False, theirs=False, error="", ended=0, started=_now(), after=after)
                self._forget(task)
                task["note"] = self._waits(task)
                task["state"] = "queued" if task["note"] else "running"
                how = "reopened" if task["state"] == "running" else "queued"
        if how == "told":
            try:
                self.hands.say(child, words + self._live_news(task))
            except Exception as error:
                return _fail(str(error) or "没有送到")
        if how == "reopened":
            refused = self._launch(task)
            if refused is not None:
                with self.gate:
                    self._end(task, "failed", refused, True)
                self._show(task)
                return _fail(refused)
        self._show(task)
        back = dict(self._shown(task), how=how)
        if how != "told":
            back["next"] = "完成后结果会自动送回，不要查询或等待。"
        return _ok(back)

    def swap(self, parent, task_id, tool, note=""):
        """Gives a task to another AI (or the same one anew): the owner's word, on the phone. What it did so far stays
        in the folder; the new one is told so."""
        task = self._mine(parent, task_id)
        if task is None:
            return _fail("没有找到这个子任务：" + str(task_id))
        before = self.hands.label(task["tool"])
        with self.gate:
            begun = bool(task["child"])
            if _open(task):
                self._end(task, "cancelled", "", True)
        self._halt(task)
        with self.gate:
            self._forget(task)
            same = tool == task["tool"]
            task.update(tool=tool, chosen=False)
            if not same:
                self._set_model(task)
            self._again(task, "用户把这项工作从 " + before + " 转交给你" if begun else "", note)
        refused = self._launch(task) if task["state"] == "running" else None
        if refused is not None:
            with self.gate:
                self._end(task, "failed", refused, False)
        self._show(task)
        return _fail(refused) if refused is not None else _ok(self._shown(task))

    def answer(self, parent, task_id, answer, ask_id=""):
        task = self._mine(parent, task_id)
        if task is None:
            return _fail("没有找到这个子任务：" + str(task_id))
        child_state = self._state_of(task["child"])
        with self.gate:
            self._settle(task, child_state)
            if task["state"] != "waiting" or not task["ask"]:
                return _fail("这个子任务现在没有在等回答")
            if ask_id and ask_id != task["ask"]:
                return _fail("这个问题已经回答过或不再需要回答")
            ask, given, decision = task["ask"], str(answer or "").strip(), None
            if given.isdigit() and 1 <= int(given) <= len(task["choices"]):
                decision = "choice:%d" % (int(given) - 1)
            else:
                for at, choice in enumerate(task["choices"]):
                    if choice.strip().lower() == given.lower():
                        decision = "choice:%d" % at
                        break
            if decision is None:
                return _fail("answer 要写选项的序号（1 至 %d）或选项原文：%s" % (len(task["choices"]), _choices(task)))
        if not self.hands.answer(task["child"], ask, decision):
            return _fail("这个问题已经回答过或不再需要回答")
        with self.gate:
            _unask(task)
        self._show(task)
        return _ok(self._shown(task))

    # ---- what the conversations do
    def turned(self, terminal, how, said):
        """A turn of a conversation the phone runs ended. A task's: its result is kept and told, and what waited for it
        begins. One that gave work out: what is owed to it is told now; stopped, its tasks are stopped too."""
        said = str(said or "").strip()
        # a tool that has run out says so as its answer and ends the turn as if it were done
        out = quota_stop(said) or how not in ("done", "stopped") and bool(QUOTA_ERROR.search(said))
        if out and how == "done":
            how = "failed"
        find = lambda: next((t for t in self.tasks.values() if t["child"] == terminal and _open(t) and not t.get("retry_at")), None)
        session, follower, nudge, again, plain = "", "", False, False, False
        with self.gate:
            failing = find()
            # only the default model is out: the same tool goes on with its own, before another tool takes over
            plain = bool(failing is not None and how == "failed" and failing["assumed"] and failing["model"] and crew.default_refused(failing["tool"], said))
            if failing is not None and out and not plain:
                self.spent[failing["tool"]] = _now() + SPENT_FOR
                if failing["tool"] not in failing["tried"]:
                    failing["tried"].append(failing["tool"])
        due = 0
        if failing is not None:
            session = self.hands.session_of(terminal) or ""
            if out:
                auto = self.hands.auto_team(failing["parent"])
                if auto is False:
                    plain = False
                if not plain and (auto or auto is None and failing["chosen"]):
                    follower = self._pick(failing, automatic=bool(auto))
                if auto and not plain and not follower and failing.get("retries", 0) < 3:
                    try:
                        windows = self.hands.limits(failing["tool"]) if self.hands.limits else None
                    except Exception:
                        windows = None
                    due = retry_time(windows)
        with self.gate:
            ended = find()
            if ended is not None:
                if session:
                    ended["session"] = session
                    if ended.get("_binding") is not None:
                        ended["_binding"]["session"] = session
                if how == "done" and progress(said) and ended["nudged"] < MOST_NUDGES:
                    ended["nudged"] += 1
                    nudge = True
                elif follower or plain:
                    again = True
                elif due:
                    ended.update(state="queued", retry_at=due, note=self.hands.label(ended["tool"]) + " 额度已用尽，等待重置后自动继续")
                else:
                    self._end(ended, "completed" if how == "done" else "cancelled" if how == "stopped" else "failed",
                              "" if how == "done" else "在手机上被停止" if how == "stopped" else _line(said) or "子任务出错", False)
                    ended.update(result=said, undecided=undecided(said))
                    self._owe(ended["parent"], ended["id"], False)
            parent = any(t["parent"] == terminal for t in self.tasks.values())
        if nudge:
            try:
                self.hands.say(terminal, KEEP_AT_IT)
            except Exception:
                pass
        elif again:
            self._replace(ended, "" if plain else follower)
        elif ended is not None:
            self._show(ended)
            self._advance(ended["parent"])
            if self._idle(ended["parent"]):
                self._deliver(ended["parent"])
        if not parent:
            return
        if how == "stopped":
            self.stop_all(terminal, "原对话被停止")
        self._deliver(terminal)

    def _replace(self, task, tool):
        """Another AI takes a task over whose account has run out; or ("") the same one with its own default model, where
        only the model it was begun with cannot be used."""
        before = self.hands.label(task["tool"])
        auto = bool(tool and self.hands.auto_team(task["parent"]))
        model = self.hands.member_model(task["parent"], tool) if auto else ""
        with self.gate:
            if not _open(task):
                return
            left, task["child"] = task["child"], ""         # (what ends now is no longer the task's)
        self._retire(task, left, task["session"])
        with self.gate:
            if not _open(task):
                return
            if tool:
                task["tool"] = tool
                self._set_model(task, model)
                self._again(task, before + " 的额度用尽，这项工作由你接手", "")
                task.update(note=before + " 额度用尽，改由 " + self.hands.label(tool) + " 接手", state="running")
                if auto:
                    task["switch_note"] = task["note"]
                    self._owe(task["parent"], task["id"], False)
            else:
                model, kept = task["model"], task["session"] if task["turns"] else ""
                self._again(task, "默认模型 %s 不可用或额度已用完，这项工作由你接着做" % model, "")
                if kept:        # (it had handed in before: what it was last asked is in that conversation)
                    task.update(session=kept, next="【继续】默认模型不可用，已换用另一个模型。请接着完成上一条要求，正确的部分不要重做。")
                note = "默认模型 %s 不可用或额度已用完，已改用工具自己的默认模型" % model
                task.update(model="", assumed=False, model_note=note, note=note, state="running")
        refused = self._launch(task)
        if refused is not None:
            with self.gate:
                self._end(task, "failed", refused, False)
                self._owe(task["parent"], task["id"], False)
        self._show(task)
        if auto and self._idle(task["parent"]):
            self._deliver(task["parent"])
        if refused is not None:
            self._advance(task["parent"])
            if self._idle(task["parent"]):
                self._deliver(task["parent"])

    def asked(self, terminal, ask, kind, title, text, choices):
        with self.gate:
            task = next((t for t in self.tasks.values() if t["child"] == terminal and _open(t)), None)
            if task is None or kind != "question" or not choices:
                return
            task.update(state="waiting", ask=ask, question=_line(str(title or "") + " " + str(text or ""), 600), choices=list(choices))
            self._owe(task["parent"], task["id"], True)
        self._show(task)
        if self._idle(task["parent"]):
            self._deliver(task["parent"])

    def _retry_members(self):
        with self.gate:
            due = [(t, t["parent"], t["retry_at"]) for t in self.tasks.values()
                   if t["state"] == "queued" and 0 < t.get("retry_at", 0) <= int(time.time()) and not self._waits(t)]
        for task, parent, at in due:
            if self._state_of(parent) not in ("idle", "busy") or self.hands.auto_team(parent) is not True:
                continue
            if not self.hands.claim_retry(parent, task["id"], at):
                continue
            with self.gate:
                if task.get("retry_at") != at or task["state"] != "queued" or task["parent"] != parent:
                    continue
                task.update(retry_at=0, retries=task.get("retries", 0) + 1, tried=[], state="running",
                            next="【自动续接】请接着完成上次的工作，正确的部分不要重做。")
                task["note"] = "额度到点，自动重试第 %d 次" % task["retries"]
            error = self._launch(task) if task["session"] else "原子任务没有可核验的会话编号，不能安全续接"
            if error:
                with self.gate:
                    self._end(task, "failed", error, False)
                    self._owe(parent, task["id"], False)
            self._show(task)

    def sweep(self):
        """Now and then: a task whose conversation ended by itself failed; the tasks of a conversation that ended
        stop; a question answered on the phone is no longer waited for; what did not arrive or close is tried again."""
        self._retry_members()
        self.closer.sweep(self._state_of)
        self._tidy()
        with self.gate:
            every = list(self.tasks.values())
        # how the conversations stand is asked outside the gate: the agent answers it under its own lock
        states = {terminal: self._state_of(terminal) for terminal in {t[k] for t in every for k in ("parent", "child") if t[k]}}
        gone, moved, parents = [], [], set()
        with self.gate:
            for task in [t for t in self.tasks.values() if _open(t) and t["parent"] in states]:
                if not states[task["parent"]]:
                    parents.add(task["parent"])
                    continue
                # (one that waits its turn or is just being begun has no conversation yet)
                if task["state"] == "queued" or task["child"] not in self.begun or task["child"] not in states:
                    continue
                state = states[task["child"]]
                if not state:
                    self._end(task, "failed", "子任务的对话已经结束", False)
                    self._owe(task["parent"], task["id"], False)
                    gone.append(task)
                elif task["state"] == "waiting" and state != "confirm":
                    _unask(task)
                    moved.append(task)
            # what is owed to a conversation that ended is dropped with its tasks once they are over
            for task in [t for t in self.tasks.values() if not _open(t) and t["parent"] in states and not states[t["parent"]]]:
                self._drop(task)
        for parent in parents:
            self.stop_all(parent, "原对话已结束")
        for task in gone + moved:
            self._show(task)
        for parent in {t["parent"] for t in every if t["state"] == "queued" and not t.get("retry_at")} | {t["parent"] for t in gone}:
            self._advance(parent)
            if self._idle(parent):
                self._deliver(parent)
        with self.gate:
            due = [parent for parent in set(self.owed) | set(self.questions) | set(self.retries)
                   if _now() >= self.retries.get(parent, (0, 0))[1]]
        for parent in due:
            if self._idle(parent):
                self._deliver(parent)
            elif not self._state_of(parent):
                with self.gate:
                    self.retries.pop(parent, None)

    # ---- the conversations of tasks that are over
    @staticmethod
    def _unclosed():
        """Of a task's conversation: whether its result did reach the giver (`delivered` is also set where nothing is told
        any more), leaves a decision, or the owner wrote into it since; whether it is being closed, is seen to be
        closed, or why it is not."""
        return {"returned": False, "undecided": False, "theirs": False, "closing": False, "closed": False, "close_error": ""}

    def owner_spoke(self, terminal):
        """The owner wrote into the conversation of a task that is over: it is theirs now, and stays."""
        with self.gate:
            for task in self.tasks.values():
                if task["child"] == terminal and not _open(task):
                    task["theirs"] = True

    def _in_use(self, child):
        return self._state_of(child) not in ("", "idle")

    def _finished(self, task):
        return (task["state"] == "completed" and task["returned"] and task["child"] in self.begun
                and not any(task[key] for key in ("undecided", "theirs", "closed", "closing")))

    def _tidy(self):
        """Closes the conversations of the tasks that completed and whose result was told: each can be opened, and gone
        on with (`task_send`), again. One that failed, was stopped, asks for a decision or is being written into stays."""
        with self.gate:
            over = [(task, task["child"]) for task in self.tasks.values() if self._finished(task)]
        for task, child in over:
            if self._in_use(child):
                continue
            session = self.hands.session_of(child) or ""
            with self.gate:
                if not self._finished(task) or task["child"] != child:
                    continue
                task["session"] = session or task["session"]
            self._retire(task, child, task["session"])

    def _retire(self, task, child, session):
        """Closes a conversation a task no longer needs, where its number in its tool is known to open it again by. That
        it did not close is kept with the task and shown."""
        if not child:
            return
        if not session and self._state_of(child):
            self._left(task, child, NO_SESSION)
            return
        with self.gate:
            if task["child"] == child:
                if task["closed"] or task["closing"]:
                    return
                task["closing"] = True
        self.closer.close(child, self._state_of, lambda problem: self._left(task, child, problem and "对话未能关闭：" + _line(problem, 80)))

    def _left(self, task, child, problem):
        """What became of closing a task's conversation: "" where it is gone."""
        with self.gate:
            tell = task["close_error"] != problem
            task["close_error"] = problem
            if task["child"] == child and not problem:
                tell = tell or not task["closed"]
                task.update(closed=True, closing=False)
            tell = tell and bool(problem or not _open(task))
        if tell:
            self._show(task)

    def _freed(self, task):
        """A task goes on in the conversation it had: what is still open of it is closed first, so that no two programs
        write one conversation and what is allowed is asked anew. None, or why it cannot be."""
        with self.gate:
            child = task["child"]
            if task["closed"] or child not in self.begun:
                return None
        if self._in_use(child):
            return IN_USE
        self._retire(task, child, task["session"])
        deadline = time.monotonic() + CLOSE_WAIT
        while self._state_of(child):
            if time.monotonic() >= deadline:
                return "原对话还没有关闭，请稍后再续派"
            time.sleep(0.05)
        return None

    def adopt(self, source, to, tool=""):
        """The tasks of one conversation go over to another that takes its place, with what is owed (a team whose
        leader is replaced; ABSENT + a number while there is none)."""
        if not source or not to or source == to:
            return
        with self.gate:
            for task in self.tasks.values():
                if task["parent"] == source:
                    task["parent"] = to
                    task["parent_tool"] = tool or task["parent_tool"]
                    if tool and task.get("_binding"):
                        task["_binding"].update(parent_tool=tool, parent_session="")
            for into, question in ((self.owed, False), (self.questions, True)):
                for task_id in into.pop(source, []):
                    self._owe(to, task_id, question)
            self.retries.pop(source, None)
        self._advance(to)
        if self._idle(to):
            self._deliver(to)

    def pending(self, parent):
        """Whether a conversation has tasks that are not over, or results it was not told yet."""
        with self.gate:
            return any(t["parent"] == parent and _open(t) for t in self.tasks.values()) or \
                any(k in self.tasks and not self.tasks[k]["delivered"] for k in self.owed.get(parent, []))

    def pending_reports(self, parent):
        with self.gate:
            return {t["id"]: self._told([t], [], 0) for t in self.tasks.values()
                    if t["parent"] == parent and not _open(t) and not t["delivered"]}

    def reports_sent(self, parent, sent):
        with self.gate:
            for key, text in self.pending_reports(parent).items():
                if sent.get(key) == text:
                    task = self.tasks[key]
                    task["delivered"] = task["returned"] = True
                    self._forget(task)
            self.retries.pop(parent, None)
        self._tidy()

    def blocked(self, parent):
        with self.gate:
            return self.retries.get(parent, [0])[0] >= 6

    # ---- what the phone lists
    def of(self, terminal):
        with self.gate:
            return next((dict(t) for t in self.tasks.values() if terminal and t["child"] == terminal), None)

    def given(self, parent):
        with self.gate:
            return sorted((dict(t) for t in self.tasks.values() if t["parent"] == parent), key=lambda t: t["started"])

    def at_work(self):
        """The conversations of the tasks that are at work now."""
        with self.gate:
            return [t["child"] for t in self.tasks.values() if t["state"] in ("running", "waiting") and t["child"]]

    # ---- when a task begins
    def _waits(self, task):
        """Why a task cannot begin yet, in words; "" where it can. (Inside the gate.)"""
        before = [self.tasks[k] for k in task["after"] if k in self.tasks and _open(self.tasks[k])]
        if before:
            return "等 " + "、".join("「" + t["title"] + "」" for t in before) + " 完成"
        # two that change the same files in one folder do not work at once; the earlier one goes first
        others = [t for t in self.tasks.values() if t is not task and t["parent"] == task["parent"] and t["state"] != "queued" and _open(t)]
        if not task["read"] and not task["isolated"]:
            for one in others:
                if not one["read"] and not one["isolated"] and any(_overlap(a, b) for a in one["files"] for b in task["files"]):
                    return "「" + one["title"] + "」 正在改同样的文件，等它完成"
        return "同时进行的子任务已满，等空位" if len(others) >= MOST_RUNNING else ""

    def _advance(self, parent):
        """Begins what no longer has to wait; a task that needed one that did not complete is not begun, and that is told."""
        if parent.startswith(ABSENT):
            return
        while True:
            following, refused = None, None
            with self.gate:
                for task in sorted((t for t in self.tasks.values() if t["parent"] == parent and t["state"] == "queued"), key=lambda t: t["started"]):
                    if task.get("retry_at"):
                        continue
                    lost = next((self.tasks[k] for k in task["after"] if k in self.tasks and self.tasks[k]["state"] in ("failed", "cancelled")), None)
                    if lost is not None:
                        following, refused = task, "前置子任务「" + lost["title"] + "」没有完成"
                        break
                    previous_note = task["note"]
                    task["note"] = self._waits(task)
                    if not task["note"]:
                        task.update(state="running", started=_now())
                        following = task
                        break
            if following is None:
                return
            if refused is None:
                refused = self._launch(following)
            if refused is not None:
                with self.gate:
                    self._end(following, "failed", refused, False)
                    self._owe(parent, following["id"], False)
            if following["state"] == "queued":
                if previous_note != following["note"]:
                    self._show(following)
                return  # Retry on a later sweep, never spin when all terminals are occupied.
            self._show(following)

    # ---- work online (live_grant.py)
    def may_check(self, terminal):
        """Whether a conversation leads a team or works for one: only these are offered `live_check`."""
        task = self.of(terminal)
        return bool(terminal) and self.hands.live_of(task["parent"] if task else terminal) is not None

    def _live_barred(self, task):
        """Why a task may not do online what it was given to; "" where it may."""
        online = self.hands.live_of(task["parent"])
        if online is None:
            return "缺少授权：只有协作任务可以派出线上工作。普通对话里由当前 AI 按用户的要求处理。"
        return live_grant.refusal(online[0], online[1], task["live"]["service"], task["live"]["actions"], task["read"] or self.hands.reads_only(task["parent"]))

    def _live_news(self, task, first=False):
        """What a task of a team is told of work online: always with its first words, later where that changed since."""
        online = None if task["read"] else self.hands.live_of(task["parent"])
        if online is None:
            return ""
        grant, project = online
        now = grant["at"] if grant and project in grant["projects"] else 0
        with self.gate:
            if not first and task["live_told"] == now:
                return ""
            task["live_told"] = now
            return live_grant.member(grant, project, task["live"])

    def withdrawn(self, parent):
        """The owner took the grant back: those at work hear it at once, the others when they begin or go on."""
        with self.gate:
            told = [t for t in self.tasks.values() if t["parent"] == parent and _open(t) and t["child"] and t["live_told"]]
            for task in told:
                task["live_told"] = 0
        for task in told:
            try:
                self.hands.say(task["child"], live_grant.WITHDRAWN.strip())
            except Exception:
                pass

    def live_check(self, terminal, args):
        """The look before and after a change online, by the leader or by the member that makes it. What came of it
        stands on the member's card and in the team's record."""
        args, given = args if isinstance(args, dict) else {}, self.of(terminal)
        leader = given["parent"] if given else terminal
        online = self.hands.live_of(leader)
        if online is None:
            return _fail("缺少授权：只有协作任务可以使用 live_check")
        grant, own = online
        project = str(args.get("project") or "").strip() or own
        if given and project != own:
            allowed, words, state = False, "缺少授权：这项子任务只负责「%s」，不能操作「%s」的线上服务。请由派工方另派。" % (own, project), "refused"
        else:
            allowed, words, state = live_grant.check(grant, project, args, bool(given and given["read"]) or self.hands.reads_only(terminal))
        if state:
            if given:
                with self.gate:
                    task = self.tasks.get(given["id"], given)
                    work = live_grant.asked_for({key: args[key] for key in ("service", "actions") if args.get(key) is not None})[0] or task["live"]
                    if work:
                        task["live"] = {"service": work["service"], "actions": work["actions"], "state": state, **({} if allowed else {"reason": words})}
                self._show(task)
            if self.hands.live_noted:
                self.hands.live_noted(leader, "线上检查" + ("（" + given["title"] + "）" if given else "") + "：" + words)
        return _ok({"text": words}) if allowed else _fail(words)

    def _launch(self, task):
        """Begins a task's conversation, or goes on with the one it had; None, or why it did not begin."""
        with self.gate:
            goes_on = bool(task["next"] and task["session"])
        held = self._freed(task) if goes_on else None
        # (one that waited its turn may begin after the owner took the grant back)
        held = held or (self._live_barred(task) if task["live"] and not goes_on else "")
        if held:
            return held
        with self.gate:
            previous = {k: task[k] for k in ("child", "next", "closed", "live_told")}
        online = self._live_news(task, not goes_on)
        with self.gate:
            task.update(closed=False, closing=False, undecided=False, close_error="" if goes_on else task["close_error"])
            words = task["next"] if goes_on else self._brief(task) + ("\n\n" + task["next"] if task["next"] else "")
            words += online
            # (its number is chosen beforehand so that its first turn is known for the task's)
            task.update(next="", child=uuid.uuid4().hex)
            opening = {"terminal": task["child"], "parent": task["parent"], "parent_tool": task["parent_tool"], "tool": task["tool"], "title": task["title"],
                       "words": words, "session": task["session"] if goes_on else "", "model": task["model"], "read": task["read"], "worktree": task["isolated"],
                       "worktree_path": task["worktree"], "branch": task["branch"]}
            if task.get("_binding"):
                opening["binding"] = dict(task["_binding"])
        try:
            began = self.hands.begin(opening)
        except NoTerminal:
            with self.gate:
                if task["state"] == "running" and task["child"] == opening["terminal"]:
                    task.update(previous, state="queued", note="等空闲终端")
            return None
        except (Refused, tool_policy.Refused) as error:
            return str(error)
        with self.gate:
            task["child"] = began["terminal"]
            self.begun.add(began["terminal"])
            task["_binding"] = {"id": task["id"], "terminal": began["terminal"], "parent_tool": task["parent_tool"], "parent_session": "",
                                "tool": task["tool"], "session": task["session"],
                                "project": began.get("project", ""), "root": began.get("root", ""), "folder": began.get("folder", ""),
                                "mode": began.get("mode", ""), "model": task.get("model", ""), "effort": task.get("effort", ""),
                                "read": task["read"], "isolated": task["isolated"], "worktree": task["worktree"],
                                "worktree_id": began.get("worktree_id", ""), "branch": task["branch"],
                                "files": list(task["files"]), "references": list(task["references"]), "after": list(task["after"]),
                                "started": task["started"]}
            if task["isolated"]:
                task["worktree"], task["branch"] = began.get("worktree") or "", began.get("branch") or ""
                task["_binding"]["worktree"] = task["worktree"]
                task["_binding"]["worktree_id"] = began.get("worktree_id", "")
                task["_binding"]["branch"] = task["branch"]
        return None

    def capture(self, parent, task_id, terminal):
        with self.gate:
            task = self.tasks.get(task_id)
            binding = task.get("_binding") if task and task["parent"] == parent and task["child"] == terminal else None
            if binding:
                return dict(binding, retry_at=task.get("retry_at", 0), retries=task.get("retries", 0),
                            words=task["words"] if task.get("retry_at") else "")
            return None

    def restore(self, team, parent, tool):
        leader = team.sessions.get("leader") or {}
        if team.lead != parent or leader.get("tool") != tool or not leader.get("id"):
            return
        for card in team.tasks:
            task_id, state = str(card.get("task_id") or ""), str(card.get("state") or "")
            binding = dict(team.bindings.get(task_id) or {})
            if type(binding.get("started")) is not int or type(binding.get("retries", 0)) is not int or type(binding.get("retry_at", 0)) is not int:
                continue
            age = _now() - binding["started"]
            if (not binding or binding.get("team") != team.id or binding.get("id") != task_id or
                    binding.get("parent_tool") != tool or binding.get("parent_session") != leader["id"] or
                    not re.fullmatch(r"[0-9a-f]{8}", task_id) or binding.get("terminal") != card.get("terminal") or
                    binding.get("tool") != card.get("tool") or not binding.get("session") or
                    binding.get("session") != card.get("session") or
                    not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", binding["session"]) or
                    binding.get("project") != (card.get("dir") or team.dir) or
                    binding.get("project") != team.dir or not binding.get("root") or not binding.get("folder") or
                    binding.get("mode") not in ("read", "edit", "full") or
                    bool(binding.get("read")) != bool(card.get("read")) or
                    binding.get("model", "") != card.get("model", "") or binding.get("effort", "") != card.get("effort", "") or
                    bool(binding.get("isolated")) != bool(card.get("worktree")) or
                    binding.get("worktree", "") != card.get("worktree", "") or binding.get("branch", "") != card.get("branch", "") or
                    list(binding.get("files") or []) != list(card.get("files") or []) or
                    list(binding.get("references") or []) != list(card.get("references") or []) or
                    list(binding.get("after") or []) != list(card.get("after") or []) or
                    binding.get("started") != card.get("started") or
                    sum(c.get("task_id") == task_id or c.get("session") == binding["session"] and c.get("tool") == binding["tool"] for c in team.tasks) != 1 or
                    not (state in ("completed", "failed", "cancelled") or state == "queued" and
                         binding.get("retry_at", 0) > 0 and binding["retry_at"] == card.get("retry_at") and binding.get("retries", 0) < 3) or age < 0 or age > 30 * 86400000):
                continue
            restored = {"id": task_id, "parent": parent, "parent_tool": tool, "child": "", "tool": binding["tool"], "kind": card.get("kind", ""),
                        "title": card.get("title", ""), "worktree": binding.get("worktree", ""), "branch": binding.get("branch", ""),
                        "state": state, "result": "", "error": card.get("error", ""), "note": "", "started": binding["started"], "ended": binding["started"],
                        "words": "", "next": "", "session": binding["session"], "isolated": bool(binding.get("isolated")),
                        "read": bool(binding.get("read")), "references": list(binding.get("references") or []), "after": list(binding.get("after") or []),
                        "files": list(binding.get("files") or []), "chosen": False, "tried": [], "turns": 0, "nudged": 0,
                        "model": binding.get("model", ""), "assumed": False, "model_note": card.get("model_note", ""),
                        "live": live_grant.kept(card.get("live")), "live_told": 0,
                        "ask": "", "question": "", "choices": [], "delivered": True, **self._unclosed(), "_binding": binding}
            if state == "queued":
                restored.update(retry_at=binding["retry_at"], retries=binding.get("retries", 0), words=binding.get("words", ""),
                                note=card.get("note", ""), ended=0, delivered=False)
            # (a conversation that is still open is the task's: it is not opened a second time)
            still = self._state_of(binding["terminal"]) and self.hands.session_of(binding["terminal"]) == binding["session"]
            with self.gate:
                if task_id not in self.tasks:
                    if still:
                        restored["child"] = binding["terminal"]
                        self.begun.add(binding["terminal"])
                    self.tasks[task_id] = restored

    def _again(self, task, why, note):
        """A task is begun from the start by another conversation. (Inside the gate.)"""
        task.update(retry_at=0, session="", result="", error="", ended=0, started=_now(), delivered=False, returned=False, theirs=False, nudged=0,
                    next=("【接手】" + why + "。前一位可能已经改了一部分，先看 git diff 和相关文件，在已有改动上接着做，正确的部分不要重做。" if why else "")
                    + ("\n【用户补充】" + note if note else ""))
        task["note"] = self._waits(task)
        task["state"] = "queued" if task["note"] else "running"

    def _pick(self, task, automatic=False):
        tools = self.available(task["parent"]) or []
        with self.gate:
            passed = set(task["tried"]) | {tool for tool, until in self.spent.items() if until > _now()}
            others = [t["tool"] for t in self.tasks.values() if t["parent"] == task["parent"] and t is not task and _open(t)]
        return crew.pick(task["kind"], task["parent_tool"], [t for t in tools if t not in passed and (not automatic or self.hands.policy.allows(t, True))], self._used, others.count)

    def _used(self, tool):
        try:
            return tool_policy.usage(self.hands.limits(tool) if self.hands.limits else None)
        except Exception:
            return None

    # ---- inside
    def _mine(self, parent, task_id):
        with self.gate:
            task = self.tasks.get(str(task_id or "").strip())
            return task if task is not None and task["parent"] == parent else None

    @staticmethod
    def _settle(task, child_state):
        if task["state"] == "waiting" and child_state != "confirm":
            _unask(task)

    def _end(self, task, state, error, told):
        """A task is over. (Inside the gate.)"""
        task.update(retry_at=0, state=state, error=error or "", note="", next="", ended=_now(), delivered=told, ask="", question="", choices=[])
        if told:
            self._forget(task)
        # the oldest that are over and told are forgotten, so that a long conversation does not gather them for ever
        over = sorted((t for t in self.tasks.values() if t["parent"] == task["parent"] and t is not task and not _open(t) and t["delivered"]),
                      key=lambda t: t["ended"])
        for old in over[:max(0, len(over) - MOST_KEPT)]:
            self._drop(old)

    def _drop(self, task):
        self._forget(task)
        self.tasks.pop(task["id"], None)
        self.begun.discard(task["child"])

    def _state_of(self, terminal):
        return "" if not terminal else "busy" if terminal.startswith(ABSENT) else self.hands.state_of(terminal) or ""

    def _idle(self, terminal):
        return self._state_of(terminal) == "idle"

    def _owe(self, parent, task_id, question):
        listed = (self.questions if question else self.owed).setdefault(parent, [])
        if task_id not in listed:
            listed.append(task_id)

    def _forget(self, task):
        for into in (self.owed, self.questions):
            if task["id"] in into.get(task["parent"], []):
                into[task["parent"]].remove(task["id"])

    def stop_all(self, parent, why):
        with self.gate:
            stopping = [t for t in self.tasks.values() if t["parent"] == parent and _open(t)]
            for task in stopping:
                self._end(task, "cancelled", why, True)
        for task in stopping:
            self._halt(task)
            self._show(task)

    def _halt(self, task):
        child = task["child"]
        if not child:
            return
        # A cancelled turn no longer reaches turned() as an open task.
        session = self.hands.session_of(child)
        with self.gate:
            if session and task["child"] == child:
                task["session"] = session
        try:
            self.hands.stop(child)
        except Exception:
            pass
        self._retire(task, child, task["session"])

    def _deliver(self, parent):
        if not self._idle(parent) or not self.hands.delivery_allowed(parent) or self.blocked(parent) and self.hands.auto_team(parent) is not None:
            return
        with self.gate:
            pending = [self.tasks[k] for k in self.owed.pop(parent, []) if k in self.tasks and not self.tasks[k]["delivered"]]
            done = [t for t in pending if not _open(t)]
            switches = [(t, t["switch_note"]) for t in pending if t.get("switch_note")]
            waiting = [self.tasks[k] for k in self.questions.pop(parent, []) if k in self.tasks and self.tasks[k]["state"] == "waiting"]
            if not done and not waiting and not switches:
                return
            # (one that is given more to do meanwhile ends anew: this telling is not for that)
            ends = [(task, task["ended"]) for task in done]
            still = sum(1 for t in self.tasks.values() if t["parent"] == parent and t["state"] in ("running", "queued"))
            words = self._told(done, waiting, still) if done or waiting else ""
            for task, note in switches:
                words += ("\n\n" if words else "") + "【成员切换】子任务 " + task["id"] + "：" + note + "。"
        try:
            self.hands.say(parent, words)
        except Exception:
            with self.gate:
                for task, ended in ends:
                    if not _open(task) and task["ended"] == ended and not task["delivered"]:
                        self._owe(task["parent"], task["id"], False)
                for task, note in switches:
                    if task.get("switch_note") == note:
                        self._owe(task["parent"], task["id"], False)
                for task in waiting:
                    if task["state"] == "waiting":
                        self._owe(task["parent"], task["id"], True)
                failed = self.retries.get(parent, [0])[0] + 1
                self.retries[parent] = [failed, _now() + min(DELIVERY_RETRY_MOST, DELIVERY_RETRY * 2 ** min(failed - 1, 10))]
            return
        with self.gate:
            self.retries.pop(parent, None)
            for task, note in switches:
                if task.get("switch_note") == note:
                    task.pop("switch_note")
            for task, ended in ends:
                if not _open(task) and task["ended"] == ended:
                    task["delivered"] = task["returned"] = True
        self._tidy()

    def _told(self, done, waiting, still):
        """The message that brings results and questions back. It says whose they are, so that it is not taken for
        the user's own words."""
        text = ["【子任务结果】以下是你派出的子任务的结果，由 Remote AI 送回，不是用户的新要求。" if done else
                "【子任务提问】你派出的子任务在等回答，由 Remote AI 转来，不是用户的新要求。"]
        room = RESULT_CHARS
        for task in done:
            text.append("\n\n## 子任务 %s（%s）%s" % (task["id"], self._who(task), _ending(task)))
            if task["worktree"]:
                text.append("\n改动在独立工作树 %s%s，主目录未改动；是否合入由你检查后决定。" % (task["worktree"], "（分支 %s）" % task["branch"] if task["branch"] else ""))
            if task["model_note"]:
                text.append("\n" + task["model_note"] + "。")
            result = task["result"].strip()
            if not result:
                continue
            if len(result) <= room:
                text.append("\n" + result)
                room -= len(result)
            elif room == RESULT_CHARS:
                text.append("\n" + _fold(result, room) + "\n（中间已省略，全文用 task_status 读取，task_id: %s）" % task["id"])
                room = 0
            else:
                text.append("\n结果较长，用 task_status 读取（task_id: %s）。" % task["id"])
        for task in waiting:
            text.append("\n\n## 子任务 %s（%s）在等回答\n%s\n选项：%s" % (task["id"], self._who(task), task["question"], _choices(task)))
        if waiting:
            text.append("\n\n答案能从任务和用户的要求推出时，用 task_answer 回答（task_id 和选项序号）；推不出时先问用户。用户也可以在手机上直接回答。")
        if still:
            text.append("\n\n还有 %d 个子任务没有结束，完成后会再送来，不必等待或查询。" % still)
        if done:
            text.append("\n\n请据此继续原来的工作。同一项工作要补充或返工，用 task_send 交给原来的子任务。")
        return "".join(text)

    def _who(self, task):
        return self.hands.label(task["tool"]) + " · " + task["title"] + (" · " + task["model"] if task["model"] else "")

    @staticmethod
    def _shown(task):
        """What the AI and the phone are shown of a task."""
        shown = {"task_id": task["id"], "tool": task["tool"], "title": task["title"], "state": task["state"], "terminal": task["child"],
                 "started": task["started"]}
        if task.get("retry_at"):
            shown["retry_at"] = task["retry_at"]
        for key in ("kind", "note", "turns", "ended", "error", "model", "model_note"):
            if task[key]:
                shown[key] = task[key]
        for key in ("after", "files", "references"):
            if task[key]:
                shown[key] = list(task[key])
        if task["closed"]:
            shown["closed"] = True
        if task["close_error"]:
            shown["close_error"] = task["close_error"]
        if task["read"]:
            shown["read"] = True
        if task["live"]:
            shown["live"] = dict(task["live"])
        if task["worktree"]:
            shown["worktree"], shown["branch"] = task["worktree"], task["branch"]
        if task["state"] == "waiting":
            shown["ask_id"] = task["ask"]
            shown["question"], shown["choices"] = task["question"], list(task["choices"])
        return shown

    def _show(self, task):
        """Hands the task's card over as it is now. Cards are made under the gate and handed over outside it, by one
        thread at a time: a task that is over can be told of and closed on another thread while its card is still on its
        way, and who keeps the cards keeps the last one."""
        with self.gate:
            card = dict(self._shown(task), t="task", id="task-" + task["id"])
            said = _line(task["result"], 200) if task["state"] == "completed" else ""
            if said:
                card["said"] = said
            cards = self.cards.get(task["id"])
            if cards is not None:       # another thread is handing its cards over, and takes this one too
                cards.append(card)
                return
            cards = self.cards[task["id"]] = [card]
        while True:
            with self.gate:
                if not cards:
                    del self.cards[task["id"]]
                    break
                card = cards.pop(0)
            try:
                self.hands.card(task["parent"], card)
            except Exception:
                pass
        if self.changed:
            try:
                self.changed()
            except Exception:
                pass

    def _brief(self, task):
        """The first words the task's conversation is given: the task, and how it is to work and report."""
        # the others at work beside it, and what the ones it waited for handed in
        before = [self.tasks[k] for k in task["after"] if k in self.tasks and self.tasks[k]["state"] == "completed"]
        handed = "".join("\n\n## 前置工作的结果：" + t["title"] + "（" + self.hands.label(t["tool"]) + "）"
                         + ("\n改动在工作树 " + t["worktree"] + "（分支 " + t["branch"] + "）" if t["worktree"] else "")
                         + "\n" + _fold(t["result"], HANDED_CHARS // len(before)) for t in before)
        beside = [] if task["isolated"] else [t for t in self.tasks.values() if t is not task and t["parent"] == task["parent"]
                                              and _open(t) and not t["read"] and not t["isolated"]]
        others = "\n\n## 同一文件夹里同时在做的工作\n" + "\n".join(
            "- " + t["title"] + ("（" + "、".join(t["files"][:8]) + "）" if t["files"] else "") for t in beside) + \
            "\n不要改它们负责的文件，也不要回退不是你做的改动。" if beside else ""
        return ("【子任务】" + self.hands.label(task["parent_tool"]) + " 在另一段对话里把这项工作派给你。你看不到那段对话，下面就是全部要求：\n\n" + task["words"]
                + ("\n\n## 只读参考文件（相对项目目录）\n先逐一打开查看，不要修改。无法读取时向派工方说明，不要猜测。\n- " + "\n- ".join(task["references"]) if task["references"] else "")
                + handed + ("\n\n你负责的文件：" + "、".join(task["files"]) if task["files"] and not task["read"] else "") + others
                + ("\n\n只做检查和建议，不要修改任何文件。" if task["read"] else "")
                + ("\n\n你在这个项目的独立 Git 工作树里工作，改动不会影响主目录；不要合并到其它分支。" if task["isolated"] else "")
                + "\n\n请自己完成，不要再派出子任务。做完后，在回答的最后写清结果、改动的文件和验证证据；需要用户决定的事写明后结束本轮。")

    def said(self, tool, back):
        """What a task tool answers, in words the AI reads."""
        word = lambda key: str(back.get(key) or "")
        who = self.hands.label(word("tool")) + " · " + word("title") + (" · " + word("model") if word("model") else "")
        state = word("state")
        if tool == DELEGATE and not word("how"):
            text = ("子任务已排队 " if state == "queued" else "已派出子任务 ") + word("task_id") + "（" + who + "）。"
            if state == "queued":
                text += word("note") + "，之后自动开始。"
            if word("worktree"):
                text += "它在独立工作树 %s（分支 %s）里工作。" % (word("worktree"), word("branch"))
        elif tool in (SEND, DELEGATE):
            text = {"told": "已转告子任务 %s（%s）。", "queued": "子任务 %s（%s）还在排队，开始时会一并看到。"}.get(
                word("how"), "子任务 %s（%s）已在原来的对话里接着做。") % (word("task_id"), who)
        elif tool == ANSWER:
            text = "已回答子任务 %s 的问题，它会接着做。" % word("task_id")
        else:
            text = "子任务 %s（%s）：%s%s。" % (word("task_id"), who, STATES.get(state, state), "（%s）" % word("error") if word("error") else "")
            if state == "waiting":
                text += "\n问题：%s\n选项：%s" % (word("question"), "；".join("%d. %s" % (n + 1, c) for n, c in enumerate(back.get("choices") or [])))
            if word("close_error"):
                text += "\n" + word("close_error") + "。"
            if word("result"):
                text += "\n\n" + word("result")
        if tool in (DELEGATE, STATUS) and back.get("references"):
            text += "\n只读参考文件：" + "、".join(back["references"])
        if tool in (DELEGATE, STATUS) and word("model_note"):
            text += "\n" + word("model_note") + "。"
        if word("next"):
            text += "\n" + word("next")
        return text


def _unask(task):
    task.update(state="running", ask="", question="", choices=[])


def _ending(task):
    took = ""
    if task["ended"] > task["started"]:
        seconds = (task["ended"] - task["started"]) // 1000
        took = "%d 秒" % seconds if seconds < 60 else "%d 分 %d 秒" % (seconds // 60, seconds % 60)
    if task["state"] == "completed":
        return "已完成" + ("，用时 " + took if took else "")
    if task["state"] == "cancelled":
        return "已停止" + ("：" + task["error"] if task["error"] else "")
    return "失败" + ("：" + task["error"] if task["error"] else "")


def _choices(task):
    return "；".join("%d. %s" % (n + 1, c) for n, c in enumerate(task["choices"]))


def _ok(back):
    back["ok"] = True
    return back


def _fail(error):
    return {"ok": False, "error": error}
