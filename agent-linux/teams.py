"""Work several AI conversations do together on this machine (agent-windows/Teams.cs).

A team is one of three ways of working: `review` (one AI writes, another reviews read-only),
`lead` (a leader gives work out with the task tools of delegations.py and hears each result as
it comes: no rounds, no lines to be read out of its answers; the task is done when its turn ends
with nothing pending, and its last answer is the result), and `compare` (candidates each work in
their own Git worktree and the owner merges one). The members are conversations this agent begins
and tells; the orchestration below is a port of Teams.cs, and
what it needs from this computer is the `Hands` set of callables — on Windows they run the
tools' structured chats; here a member is a structured chat where the tool has one (Claude
Code, Codex) and a phone terminal otherwise, whose turn is known to have ended when its
conversation record has gone quiet after growing (the way chains knows, agent.py).

The state of every team is kept in one JSON file (0600) next to the other stores.
"""
import json
import os
import re
import threading
import time

import closer
import crew
import delegations as delegations_mod
import live_grant
import tool_policy
from worktrees import changes_in  # noqa: F401 (re-exported for callers/tests)

MOST = 10               # teams kept at all (ended ones are dropped oldest first)
MOST_ROUNDS = 10        # the most rounds a new team may ask for
MAX_TOTAL_ROUNDS = 20   # the most rounds a team can reach by being continued
MAX_PAST_SESSIONS = 60
CHAIN_QUIET_DEFAULT = 45.0
LINGERS = 30 * 60       # how long a leader's conversation stays after its task is done, for its owner (as robots.py)

MODES = ("review", "lead", "compare")
TOOL_LABELS = dict(tool_policy.LABELS, shell="终端", agy="Antigravity CLI")
# (The user's word: working together is there to use each AI's strengths, not to add steps.)
LEADER_GUIDE = ("\n\n"
                "- 先弄清用户要拿到什么、用什么证明做好了。只调查到能分工为止，细节留给做的人。\n"
                + "- " + delegations_mod.REFERENCE_GUIDE + "\n"
                "- 简单的活自己做。能并行或其他 AI 更擅长的工作，尽早用 delegate_task 派出。你自带的子代理不算成员，用户看不到它们的进度，不能代替派工。\n"
                "- 能同时做的一次全部派出，并写明各自要改的文件；有先后的用 after 接上。派完就结束本轮，每位成员一做完，结果会马上送来。\n"
                "- 收到一份就处理一份：能推进的接着派或自己整合，不用等其他人。返工和补充用 task_send 交给原来那位。\n"
                "- 改动影响面大、有风险或你没把握时，派一位没有参与的 AI 只读审查；小改动你自己看过就行。\n"
                "- 全部交回后，由你把各部分合起来，亲自跑一遍相关检查，小问题直接改好。\n\n"
                "没有子任务在进行时你结束一轮，就表示任务做完了。收尾前对照原目标逐项核对结果和证据，向用户说明做成了什么、改了哪里、检查结果和需要决定的事。")
ID_OK = re.compile(r"\A[a-f0-9]{16,32}\Z")
# 模型名与思考深度走命令行，只放工具会用的字符（与 Windows Models.Valid 同口径）
MODEL_OK = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}\Z")
EFFORT_OK = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,31}\Z")
ROSTER_ROLES = ("leader", "member-1", "member-2", "member-3")
GO_ON = "继续完成上面的任务。"


def cut(text, most):
    text = text or ""
    return text if len(text) <= most else text[:most] + "\n…（后面省略）"


def short_text(text, most):
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most - 1] + "…"


def now_ms():
    return int(time.time() * 1000)


def is_quota_error(text):
    return bool(text and text.strip()) and bool(delegations_mod.QUOTA_ERROR.search(text))


def verdict(review):
    """A review's verdict from its first lines: True pass, False changes, None none."""
    lines = [one.strip() for one in (review or "").split("\n") if one.strip()][:3]
    for line in lines:
        plain = re.sub(r"[*_`#>\s]", "", line).upper()
        if plain.startswith("REVIEW:PASS") or plain.startswith("REVIEW：PASS"):
            return True
        if plain.startswith("REVIEW:CHANGES") or plain.startswith("REVIEW：CHANGES"):
            return False
    return None


def label(tool):
    return TOOL_LABELS.get(tool, tool)


def failure_reason(said):
    if is_quota_error(said):
        return "额度已用尽"
    one_line = re.sub(r"\s+", " ", (said or "").strip())
    return cut(one_line, 140) if one_line else "执行出错"


def model_ok(value):
    """A model name safe to put on a command line; empty means the tool's default."""
    return isinstance(value, str) and (not value or bool(MODEL_OK.fullmatch(value)))


def effort_ok(value):
    """A thinking-effort level, or empty to leave the tool's default alone."""
    return isinstance(value, str) and (not value or bool(EFFORT_OK.fullmatch(value)))


def _open_task(task):
    return task["state"] in ("queued", "running", "waiting")


def _with_references(text, attachments):
    return "\n\n".join(part for part in (text, "\n".join(one["reference"] for one in attachments or [])) if part)


def _bool(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() == "true"


def _int(value, fallback):
    if isinstance(value, bool):
        return fallback
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


class Hands:
    """What this computer does for a team: begin a member's conversation (optionally in a
    worktree folder), tell it something, stop a turn, close a terminal on removal, read
    project changes, read quota windows, list available tools, and manage Git worktrees."""

    def __init__(self, begin=None, begin_in=None, say=None, say_with_attachments=None,
                 stop=None, close=None, changes=None, limits=None, available=None,
                 make_worktree=None, worktree_diff=None, worktree_stat=None,
                 apply_worktree=None, clean_worktrees=None, tasks=None, leads=None, *, policy, state_of=None):
        self.begin, self.begin_in = begin, begin_in
        self.state_of = state_of
        self.say, self.say_with_attachments = say, say_with_attachments
        self.stop, self.close = stop, close
        self.changes, self.limits, self.available, self.policy = changes, limits, available, policy
        self.make_worktree, self.worktree_diff, self.worktree_stat = make_worktree, worktree_diff, worktree_stat
        self.apply_worktree, self.clean_worktrees = apply_worktree, clean_worktrees
        # the tasks a leader gives out (delegations.py), and the tools whose conversations are offered them
        self.tasks, self.leads = tasks, leads


class Team:
    def __init__(self):
        self.id = self.dir = self.mode = self.goal = self.rules = self.context = ""
        self.state = "running"
        self.note = self.phase = self.picked = ""
        self.discuss = False
        self.models, self.efforts = {}, {}
        self.roster, self.auto_roster = [], False
        self.tools = []
        self.rounds, self.round = 3, 1
        self.created = 0
        self.updated = 0            # Unix seconds of the last change/step (for team_cards)
        self.log = []               # [{"at": ms, "who": str, "text": str}]
        self.tasks = []             # lead: the cards of the tasks its leader gave out, newest as it stands
        self.bindings = {}          # durable launch evidence for lead tasks, never prompt or result text
        self.lead = ""              # lead: whose tasks they are: the leader's terminal, or ABSENT + the task's id
        self.members = {}           # role -> terminal id
        self.restoring = {}         # role -> terminal until the resumed driver's first turn ends
        self.opened = []            # all terminal ids started by this task
        self.ours = []              # of those the members' that `tidy` may close once the task is done: not one its owner wrote into
        self.sessions = {}          # role -> {"id": str, "tool": str}
        self.past = []              # [{"id": str, "tool": str}] (conversations belonging to this task)
        self.awaited = []           # roles whose turn is awaited
        self.answers = {}           # role -> what it said this round
        self.worktrees = {}         # tool -> path (compare)
        self.base_commits = {}      # tool -> base commit sha
        self.summaries, self.stats, self.diffs = {}, {}, {}
        self.failed = {}            # tool -> brief reason
        self.pending = {}           # role -> the prompt last dispatched
        self.live = None            # what the owner allowed to be done online (live_grant.py); replaced, never changed

    def copy(self):
        other = Team()
        for key, value in vars(self).items():
            if key == "sessions":
                other.sessions = {k: dict(v) for k, v in value.items()}
            elif key in ("log", "past", "tasks"):
                setattr(other, key, [dict(one) for one in value])
            elif key == "bindings":
                other.bindings = {k: dict(v) for k, v in value.items()}
            elif isinstance(value, list):
                setattr(other, key, list(value))
            elif isinstance(value, dict):
                setattr(other, key, dict(value))
            else:
                setattr(other, key, value)
        return other

    def touch(self):
        self.updated = int(time.time())

    def to_json(self):
        return {"id": self.id, "dir": self.dir, "mode": self.mode, "goal": self.goal, "rules": self.rules,
                "state": self.state, "note": self.note, "phase": self.phase, "picked": self.picked,
                "discuss": self.discuss, "context": self.context, "tasks": self.tasks,
                "models": self.models, "efforts": self.efforts,
                "roster": self.roster, "auto_roster": self.auto_roster,
                "tools": self.tools, "rounds": self.rounds, "round": self.round,
                "created": self.created, "updated": self.updated,
                "members": self.members, "opened": self.opened, "ours": self.ours,
                "bindings": self.bindings,
                "sessions": self.sessions, "past": self.past,
                "awaited": self.awaited, "answers": self.answers,
                "worktrees": self.worktrees, "base_commits": self.base_commits,
                "summaries": self.summaries, "stats": self.stats, "diffs": self.diffs,
                "failed": self.failed, "pending": self.pending, "live": self.live,
                "log": [{"at": s["at"], "who": s["who"], "text": s["text"]} for s in self.log]}

    @staticmethod
    def from_json(kept):
        if not isinstance(kept, dict):
            return None
        word = lambda name: str(kept.get(name) or "")
        team = Team()
        team.id, team.dir, team.mode = word("id"), word("dir"), word("mode")
        team.goal, team.rules, team.state = word("goal"), word("rules"), word("state") or "running"
        team.note, team.phase, team.picked = word("note"), word("phase"), word("picked")
        team.context = word("context")
        team.discuss = _bool(kept.get("discuss"))
        team.tasks = [dict(one) for one in kept.get("tasks") or [] if isinstance(one, dict) and one.get("task_id") and one.get("state")]
        team.models = {str(k): str(v) for k, v in (kept.get("models") or {}).items()}
        team.efforts = {str(k): str(v) for k, v in (kept.get("efforts") or {}).items()}
        team.roster = [dict(one) for one in kept.get("roster") or []
                       if isinstance(one, dict) and one.get("role") and one.get("tool")]
        team.auto_roster = _bool(kept.get("auto_roster"))
        team.tools = [str(one) for one in kept.get("tools") or [] if isinstance(one, str)]
        team.members = {str(k): str(v) for k, v in (kept.get("members") or {}).items() if v}
        opened = [str(one) for one in kept.get("opened") or [] if isinstance(one, str) and one]
        for term in team.members.values():
            if term not in opened:
                opened.append(term)
        team.opened = opened
        team.ours = [str(one) for one in kept.get("ours") or [] if isinstance(one, str) and one]
        team.bindings = {str(k): dict(v) for k, v in (kept.get("bindings") or {}).items() if isinstance(v, dict)}
        for role, seat in (kept.get("sessions") or {}).items():
            if isinstance(seat, dict) and seat.get("id") and seat.get("tool"):
                team.sessions[str(role)] = {"id": str(seat["id"]), "tool": str(seat["tool"])}
        for seat in kept.get("past") or []:
            if isinstance(seat, dict) and seat.get("id") and seat.get("tool"):
                entry = {"id": str(seat["id"]), "tool": str(seat["tool"])}
                if entry not in team.past:
                    team.past.append(entry)
        team.past = team.past[-MAX_PAST_SESSIONS:]
        team.awaited = [str(one) for one in kept.get("awaited") or []]
        team.answers = {str(k): str(v) for k, v in (kept.get("answers") or {}).items()}
        team.worktrees = {str(k): str(v) for k, v in (kept.get("worktrees") or {}).items()}
        team.base_commits = {str(k): str(v) for k, v in (kept.get("base_commits") or {}).items()}
        team.summaries = {str(k): str(v) for k, v in (kept.get("summaries") or {}).items()}
        team.stats = {str(k): str(v) for k, v in (kept.get("stats") or {}).items()}
        team.diffs = {str(k): str(v) for k, v in (kept.get("diffs") or {}).items()}
        team.failed = {str(k): str(v) for k, v in (kept.get("failed") or {}).items()}
        team.pending = {str(k): str(v) for k, v in (kept.get("pending") or {}).items()}
        team.live = live_grant.read(kept.get("live"))
        team.rounds = _int(kept.get("rounds"), 3)
        team.round = _int(kept.get("round"), 1)
        team.created = _int(kept.get("created"), 0)
        for step in kept.get("log") or []:
            if isinstance(step, dict):
                team.log.append({"at": _int(step.get("at"), 0), "who": str(step.get("who") or ""),
                                 "text": str(step.get("text") or "")})
        last_at = team.log[-1]["at"] // 1000 if team.log and team.log[-1]["at"] > 0 else team.created // 1000
        team.updated = _int(kept.get("updated"), last_at)
        if team.mode == "lead":     # (one kept by a version that worked in rounds: its leader goes on without them)
            team.rounds, team.phase = 0, ""
            team.awaited = ["leader"] if team.state in ("running", "paused") else []
        return team if ID_OK.match(team.id) and team.mode in MODES else None


class OpError(Exception):
    """What the phone is told, in its own words."""


class Teams:
    """The teams of this machine: the port of Teams.cs. `hands` carries this computer's ways;
    `chat_tools` names the tools whose conversations report their own turn endings (the rest
    are polled by the caller through `teams_step`).

    Lock ordering invariant: `hands.*`, `asking`, and `changed` are NEVER invoked while holding
    `self.gate`, preventing lock-order inversions with the agent's terminal lock."""

    def __init__(self, file, hands, chat_tools=(), quiet=None, labels=None, error_types=None):
        self.file = file
        self.hands = hands
        self.chat_tools = tuple(chat_tools)
        self.quiet = CHAIN_QUIET_DEFAULT if quiet is None else quiet
        self.labels = dict(TOOL_LABELS)
        if labels:
            self.labels.update(labels)
        self.error_types = tuple(error_types) if error_types else (OpError, ValueError)
        self.gate = threading.Condition(threading.RLock())
        self.opening = 0
        self.closer = closer.Closer(lambda terminal: self.hands.close and self.hands.close(terminal))
        self.rested = {}                    # since when a leader of a task that is done was seen idle
        self.items = []
        self.changed = None                 # a callable woken when a team changed
        self.load()

    def label(self, tool):
        return self.labels.get(tool, tool)

    def load(self):
        if not self.file or not os.path.isfile(self.file):
            return
        try:
            with open(self.file, encoding="utf-8") as stream:
                kept = json.load(stream)
            items = [Team.from_json(one) for one in kept if isinstance(one, dict)]
            for team in filter(None, items):
                # its members' turns were cut when this program stopped: it waits for its owner
                for task in filter(_open_task, team.tasks):
                    task.update(state="cancelled", error="电脑端重新启动时中断", cut=True)
                if team.state == "running":
                    team.state = "paused"
                    team.note = "电脑端重新启动，成员这一轮被打断：点“继续”接着做"
                    team.touch()
                self.items.append(team)
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        if not self.file:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.file))
            os.makedirs(parent, mode=0o700, exist_ok=True)
            fresh = self.file + ".new"
            fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump([team.to_json() for team in self.items], stream, ensure_ascii=False)
            os.replace(fresh, self.file)
        except OSError:
            pass

    def tell_changed(self):
        if self.changed:
            try:
                self.changed()
            except Exception:
                pass

    def all(self):
        with self.gate:
            return [team.copy() for team in self.items]

    @staticmethod
    def shown(team):
        shown = {"id": team.id, "dir": team.dir, "mode": team.mode, "goal": team.goal, "rules": team.rules,
                 "state": team.state, "note": team.note, "phase": team.phase, "discuss": team.discuss,
                 "picked": team.picked, "tools": list(team.tools), "rounds": team.rounds, "round": team.round,
                 "roster": [dict(one) for one in team.roster], "auto_roster": team.auto_roster,
                 "models": dict(team.models), "efforts": dict(team.efforts), "context": team.context,
                 "created": team.created, "members": dict(team.members),
                 "member_sessions": {role: dict(seat) for role, seat in team.sessions.items()},
                 "awaited": list(team.awaited), "failed": dict(team.failed),
                 "log": [{"at": s["at"], "who": s["who"], "text": s["text"]} for s in team.log[-80:]]}
        if team.live:
            shown["live"] = dict(team.live)
        if team.mode == "lead":
            shown["tasks"] = [{key: value for key, value in task.items() if key != "cut"} for task in team.tasks]
        if team.mode == "compare":
            shown["candidates"] = [{"tool": tool,
                                    "summary": team.summaries.get(tool, ""),
                                    "stat": team.stats.get(tool, ""),
                                    "diff": cut(team.diffs.get(tool, ""), 24000),
                                    "ready": tool in team.worktrees} for tool in team.tools]
        return shown

    def cards(self, asking=None):
        """Short summary cards (`device.team_cards`), newest first, with `confirm` when any
        awaited member terminal currently asks for user confirmation."""
        snapshot = []
        with self.gate:
            for team in sorted(self.items, key=lambda one: one.updated, reverse=True)[:MOST]:
                card = {"id": team.id, "dir": team.dir, "goal": short_text(team.goal, 200),
                        "mode": team.mode, "state": team.state, "phase": team.phase,
                        "note": short_text(team.note, 200), "updated": max(0, int(team.updated)),
                        "awaited": list(team.awaited), "tools": list(team.tools),
                        "models": dict(team.models), "efforts": dict(team.efforts),
                        "auto_roster": team.auto_roster}
                if team.roster:
                    card["roster"] = [dict(row) for row in team.roster]
                awaited_terms = [team.members[role] for role in team.awaited if team.members.get(role)] + \
                    [task["terminal"] for task in team.tasks if _open_task(task) and task.get("terminal")] \
                    if team.state == "running" else []
                snapshot.append((card, awaited_terms))
        if asking is not None:
            for card, awaited_terms in snapshot:
                if any(asking(term) for term in awaited_terms):
                    card["confirm"] = True
        return [card for card, _ in snapshot]

    def team_of(self, terminal, tool="", session=""):
        """The task id a terminal (or its conversation) belongs to; "" for none."""
        with self.gate:
            if terminal:
                for team in self.items:
                    if terminal in team.members.values() or terminal in team.opened \
                            or any(task.get("terminal") == terminal for task in team.tasks):
                        return team.id
            if tool and session:
                low = session.lower()
                for team in self.items:
                    if any(s["tool"] == tool and s["id"].lower() == low for s in team.past):
                        return team.id
        return ""

    def team_of_session(self, tool, session):
        """The task id a saved conversation belongs to; "" for none."""
        return self.team_of("", tool, session)

    def learn(self, terminal, tool, session):
        """Records which tool conversation a member terminal runs so history stays linked."""
        if not terminal or not tool or not session:
            return
        with self.gate:
            changed = False
            for team in self.items:
                role = next((r for r, tid in team.members.items() if tid == terminal), None)
                task = next((one for one in team.tasks if one.get("terminal") == terminal), None)
                if role is None and task is None:
                    continue
                seat = {"id": session, "tool": tool}
                if role is None:        # a task of its leader's: listed under the team, and opened again from there
                    if task.get("session") != session:
                        task["session"] = session
                        changed = True
                elif team.sessions.get(role) != seat:
                    team.sessions[role] = seat
                    changed = True
                if role == "leader" and team.lead == terminal:
                    for binding in team.bindings.values():
                        if binding and binding.get("parent_tool") == tool and not binding.get("parent_session"):
                            binding["parent_session"] = session
                            changed = True
                low = session.lower()
                if not any(s["tool"] == tool and s["id"].lower() == low for s in team.past):
                    team.past.append(seat)
                    if len(team.past) > MAX_PAST_SESSIONS:
                        del team.past[:len(team.past) - MAX_PAST_SESSIONS]
                    changed = True
            if changed:
                self.save()

    def log(self, team, who, text):
        with self.gate:
            team.log.append({"at": now_ms(), "who": who, "text": cut(text, 4000)})
            if len(team.log) > 200:
                del team.log[:len(team.log) - 200]
            team.touch()
            self.save()
        self.tell_changed()

    def of(self, id):
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            return team.copy() if team else None

    # ---- what the owner does
    def read_roster(self, rows):
        """The phone's roster rows, checked the way the Windows client checks them."""
        if not isinstance(rows, list) or not rows or len(rows) > len(ROSTER_ROLES):
            raise OpError("领队和成员人数需要在 1 至 4 位之间")
        available = self.hands.available() if callable(getattr(self.hands, "available", None)) else []
        available = [tool for tool in available if self.hands.policy.allows(tool)]
        seen, members = set(), []
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise OpError("协作成员无效")
            role, tool = row.get("role"), row.get("tool")
            model, effort = row.get("model") or "", row.get("effort") or ""
            role = role.strip() if isinstance(role, str) else ""
            tool = tool.strip() if isinstance(tool, str) else ""
            model = model.strip() if isinstance(model, str) else ""
            effort = effort.strip().lower() if isinstance(effort, str) else ""
            if role not in ROSTER_ROLES or role in seen or not tool:
                raise OpError("协作成员无效")
            if tool not in available:
                raise OpError("协作成员无效")
            if (index == 0) != (role == "leader"):
                raise OpError("协作成员无效")   # the first row is the leader, the rest are members
            if not model_ok(model):
                raise OpError("模型名称无效")
            if not effort_ok(effort):
                raise OpError("思考深度无效")
            seen.add(role)
            members.append({"role": role, "tool": tool, "model": model, "effort": effort})
        return members

    def start(self, given):
        word = lambda name: str(given.get(name) or "")
        tools = [str(one) for one in given.get("tools") or [] if isinstance(one, str)]
        rounds = _int(given.get("rounds"), 0)
        rules = word("rules").strip()
        if len(rules) > 1000:
            raise OpError("分工偏好不能超过 1000 字")
        context = word("context").strip()
        if len(context) > 6000:
            context = context[:6000]
        mode = word("mode")
        if given.get("auto_dir"):
            raise OpError("这台电脑不支持自动选项目，请选择项目后再派")
        discuss = mode in ("review", "lead") and _bool(given.get("discuss"))
        auto_roster = _bool(given.get("auto_roster"))
        roster_raw = given.get("roster")
        if (roster_raw is not None and mode != "lead") or (auto_roster and roster_raw is None):
            raise OpError("仅分工协作支持按成员安排")
        if roster_raw is not None and not isinstance(roster_raw, list):
            raise OpError("协作成员无效")
        roster = self.read_roster(roster_raw) if roster_raw is not None else []
        if auto_roster and len(roster) != 1:
            raise OpError("自动组队只需指定领队")
        if roster and not auto_roster and len(roster) < 2:
            raise OpError("按成员安排至少要两个角色")
        if roster:
            if any(not model_ok(one["model"]) for one in roster):
                raise OpError("模型名称无效")
            if any(not effort_ok(one["effort"]) for one in roster):
                raise OpError("思考深度选择无效")
            tools = [one["tool"] for one in roster]
        for tool in tools:
            self.hands.policy.require(tool)
        models = dict(given.get("models")) if isinstance(given.get("models"), dict) else {}
        efforts = dict(given.get("efforts")) if isinstance(given.get("efforts"), dict) else {}
        if roster:
            # The roster is where the owner picks a model and a thinking level for
            # each member; there is no separate roster field on this side, so they
            # land in the same maps the chat bridge reads. Explicit picks win.
            for one in roster:
                if one["model"]:
                    models.setdefault(one["tool"], one["model"])
                if one["effort"]:
                    efforts.setdefault(one["tool"], one["effort"])
        for name, value in (("models", models), ("efforts", efforts)):
            for key, chosen in value.items():
                if key not in tools:
                    raise OpError("%s 选择里有不在队伍中的 AI" % ("模型" if name == "models" else "思考深度"))
                ok = model_ok(chosen) if name == "models" else effort_ok(chosen)
                if not ok and str(chosen).strip():
                    raise OpError("%s 选择无效" % ("模型" if name == "models" else "思考深度"))
        models = {tool: chosen.strip() for tool, chosen in models.items() if str(chosen).strip()}
        efforts = {tool: chosen.strip().lower() for tool, chosen in efforts.items() if str(chosen).strip()}
        team = Team()
        team.id, team.dir, team.mode = word("id"), word("dir"), mode
        team.goal, team.rules, team.context = word("goal").strip(), rules, context
        team.discuss, team.tools = discuss, tools
        team.roster, team.auto_roster = roster, auto_roster
        team.models, team.efforts = models, efforts
        team.rounds = 0 if mode == "lead" else max(1, min(MOST_ROUNDS, rounds or (1 if mode == "compare" else 3)))
        team.created = now_ms()
        team.touch()
        if not ID_OK.match(team.id) or team.mode not in MODES:
            raise OpError("协作任务无效")
        if not team.goal or len(team.goal) > 4000:
            raise OpError("目标需为 1 至 4000 字")
        if given.get("rounds") == 0 and mode != "lead":
            raise OpError("只有分工协作可以不设轮数")
        if team.mode == "review" and len(tools) != 2:
            raise OpError("写审需要一个写的 AI 和一个审查的 AI")
        if team.mode == "lead" and len(tools) < 2 and not auto_roster:
            raise OpError("领队需要一个领队和 1 至 3 个不同的成员")
        if team.mode == "lead" and not roster:
            if len(tools) > 4 or len(set(tools[1:])) != len(tools) - 1 or tools[0] in tools[1:]:
                raise OpError("领队需要一个领队和 1 至 3 个不同的成员")
        if team.mode == "lead" and tools[0] not in self.leaders():
            raise OpError("领队需要能派工的 AI：" + "、".join(self.label(one) for one in self.leaders()))
        if team.mode == "compare" and (len(tools) < 2 or len(tools) > 3 or len(set(tools)) != len(tools)):
            raise OpError("并行比稿需要 2 至 3 个不同的 AI")
        if team.mode == "compare" and self.hands.make_worktree is None:
            raise OpError("当前环境不支持独立工作区比稿")
        if mode != "compare":
            team.live = self.live_heard(team, team.goal + "\n" + rules)

        with self.gate:
            same = next((one for one in self.items if one.id == team.id), None)
            if same is not None:
                return same.copy()
            if sum(1 for one in self.items if one.state in ("running", "paused")) >= 3:
                raise OpError("最多同时进行 3 个协作任务，请先结束一个")
            self.items.append(team)
            while len(self.items) > MOST:
                drop = next((one for one in self.items if one.state not in ("running", "paused", "choose")), self.items[0])
                self.items.remove(drop)
            self.save()

        if team.mode == "compare":
            try:
                for tool in team.tools:
                    created = self.hands.make_worktree(team.dir, team.id, tool)
                    with self.gate:
                        team.worktrees[tool] = created["path"]
                        team.base_commits[tool] = created["base_commit"]
                        team.awaited.append(tool)
                        team.touch()
                        self.save()
            except Exception:
                if self.hands.clean_worktrees:
                    try:
                        self.hands.clean_worktrees(team.dir, team.id)
                    except Exception:
                        pass
                with self.gate:
                    if team in self.items:
                        self.items.remove(team)
                    self.save()
                raise
            self.log(team, "目标", team.goal)
            for tool in team.tools:
                self.open(team, tool, tool, self.compare_first(team, tool), False, team.worktrees[tool])
            return self.of(team.id)

        self.log(team, "目标", team.goal)
        if team.live:
            self.log(team, "切换", live_grant.record(team.live))
        if team.discuss and team.mode == "review":
            discussants = list(dict.fromkeys(team.tools))
            with self.gate:
                team.phase = "discuss"
                for tool in discussants:
                    if "discuss:" + tool not in team.awaited:
                        team.awaited.append("discuss:" + tool)
                team.touch()
                self.save()
            for tool in discussants:
                self.open(team, "discuss:" + tool, tool, self.discuss_first(team, tool), True, None)
            return self.of(team.id)

        role = "writer" if team.mode == "review" else "leader"
        first = self.writer_first(team) if team.mode == "review" else self.leader_first(team)
        self.open(team, role, team.tools[0], first, False, None)
        return self.of(team.id)

    def stop(self, id):
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
            busy = [team.members[role] for role in team.awaited if team.members.get(role)]
            team.state = "stopped"
            team.note = "已停止"
            team.awaited.clear()
            team.touch()
            self.save()
        if team.mode == "lead" and self.hands.tasks is not None:
            running = {one["id"] for one in self.hands.tasks.given(team.lead) if _open_task(one)}
            self.hands.tasks.stop_all(team.lead, "协作任务被停止")
            with self.gate:
                for task in team.tasks:
                    if task["task_id"] in running:
                        task["cut"] = True
                self.save()
        for terminal in busy:
            if terminal and self.hands.stop:
                try:
                    self.hands.stop(terminal)
                except Exception:
                    pass
        self.tell_changed()

    def resume(self, id):
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
            if team.state != "paused":
                raise OpError("这个协作任务没有暂停")
            team.state = "running"
            team.note = ""
            # Clear stale failure marks on resume so paused or quota-recovered members can run again.
            team.failed.clear()
            again = [(role, team.members.get(role, "")) for role in team.awaited]
            team.touch()
            self.save()
        for role, terminal in again:
            self.deliver_or_reopen(team, role, terminal, GO_ON + self.live_stands(team, role))
        self.tell_changed()

    def cut_off(self, team, delivered=False):
        """The leader's tasks that were stopped without its doing (this program began again, the owner stopped the
        task), told to it once with the next words it is given."""
        with self.gate:
            lost = [task for task in team.tasks if task.get("cut")]
            if not lost:
                return ""
            if delivered:
                for task in lost:
                    task.pop("cut")
                self.save()
                return ""
            return "\n\n下面的子任务没做完就停了。请核对原任务和已有改动，需跟进时沿用原任务编号，无法续接时说明原因，不要另派：\n" + \
                "\n".join("- " + task["task_id"] + " · " + self.label(task["tool"]) + " · " + task["title"] for task in lost)

    def closed(self, terminal):
        """A member terminal closed while awaited: pause cleanly instead of hanging forever. A leader is always waited
        for: the members go on, and what they hand in is kept until it leads again."""
        if not terminal:
            return
        with self.gate:
            team = next((one for one in self.items if one.state == "running" and terminal in one.members.values()), None)
            if team is None:
                return
            role = next(key for key, value in team.members.items() if value == terminal)
            if team.mode == "lead" and role not in team.awaited:
                team.awaited.append(role)
            if role not in team.awaited:
                return
            team.state = "paused"
            team.restoring.pop(role, None)
            team.note = self.label(self.tool_of(team, role)) + " 的对话已中断：点“继续”重新打开接着做，或点“换 AI 接手”"
            team.touch()
            self.save()
        if team.mode == "lead":
            self.park(team)
        self.tell_changed()

    def say(self, id, text, target="", attachments=None):
        text = (text or "").strip()
        target = (target or "").strip()
        attachments = list(attachments or [])
        if (not text and not attachments) or len(text) > 4000:
            raise OpError("请输入文字或添加附件，文字最多 4000 字")
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
        if team is not None and team.mode == "lead":
            return self.say_to_lead(team, text, target, attachments)
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
            if team.state == "failed":
                raise OpError("这个协作任务没有启动成功，请重新新建")
            if team.mode == "compare" and (team.state == "done" or not team.worktrees):
                raise OpError("比稿方案已结束并清理工作区，请新建协作任务")
            state, mode = team.state, team.mode
            targets = []
            if state in ("running", "paused"):
                if target:
                    resolved = self.resolve_role(team, target)
                    if resolved is None:
                        raise OpError("没有找到这个成员")
                    targets.append(resolved)
                    if state == "paused":
                        team.awaited.clear()
                    if resolved not in team.awaited:
                        team.awaited.append(resolved)
                else:
                    targets.extend(team.awaited if team.awaited else
                                   ["writer" if mode == "review" else team.tools[0]])
                    for role in targets:
                        if role not in team.awaited:
                            team.awaited.append(role)
                if state == "paused":
                    team.state = "running"
                    team.note = ""
                    team.failed.clear()
                team.touch()
                self.save()
            elif mode == "compare" and state in ("choose", "stopped"):
                if target:
                    if target not in team.tools:
                        raise OpError("没有找到这个候选 AI")
                    targets.append(target)
                else:
                    targets.extend(team.tools)
                team.round += 1
                if team.round > team.rounds:
                    team.rounds = min(MAX_TOTAL_ROUNDS, team.round)
                team.state = "running"
                team.note = ""
                team.awaited.clear()
                team.awaited.extend(targets)
                team.touch()
                self.save()
            else:
                team.round += 1
                if team.round > team.rounds:
                    team.rounds = min(MAX_TOTAL_ROUNDS, team.round + 2)
                team.state = "running"
                team.note = ""
                team.phase = ""
                team.failed.clear()
                team.awaited.clear()
                team.answers.clear()
                team.touch()
                self.save()

        online = self.hear_live(team, text)
        shown_text = _with_references(text, attachments)
        self.log(team, "user", ("@" + self.label(self.tool_of(team, self.resolve_role(team, target) or target)) + " "
                                if target else "") + shown_text)

        if state in ("running", "paused"):
            prefix = "【用户插话】\n" if state == "running" else "【用户补充】\n"
            for role in targets:
                terminal = team.members.get(role)
                self.deliver_or_reopen(team, role, terminal, (prefix + text if text else prefix.rstrip()) + (online if role == "writer" else ""), attachments)
        elif mode == "compare":
            prompt = "【用户补充要求 · 第 " + str(team.round) + " 轮】\n" + text + \
                "\n\n请在你当前独立工作区中继续完善方案，完成后简要说明改了什么。"
            for tool in targets:
                self.ask(team, tool, tool, prompt, False, team.worktrees.get(tool), attachments)
        else:
            self.ask(team, "writer", team.tools[0],
                     "【用户新一轮要求 · 第 " + str(team.round) + " 轮】\n" + text +
                     "\n\n请按新要求继续修改，完成后简明说明改了什么。之后 " + self.label(team.tools[1]) +
                     " 会再次只读审查。" + online, False, None, attachments)
        return self.of(id)

    def say_to_lead(self, team, text, target, attachments):
        """The owner's word in a lead task: the leader hears it now where it is at work, else begins a turn with it; a
        task named by its number hears it itself, and takes it up where it was over."""
        if team.state == "failed":
            raise OpError("这个协作任务没有启动成功，请重新新建")
        said = _with_references(text, attachments)
        if target and target != "leader":
            with self.gate:
                task = next((one for one in team.tasks if one["task_id"] == target), None)
            if task is None:
                raise OpError("没有找到这个成员")
            self.hear_live(team, text)          # (the member is told with the words: Delegations.send)
            self.done_or_refused(team, target, lambda tasks: tasks.send(team.lead, target, said, True), "这个成员的对话已经结束，请把要求发给领队")
            self.running(team, False)
            self.log(team, "user", "@" + task["title"] + " " + said)
            return self.of(team.id)
        online = self.hear_live(team, text)
        with self.gate:
            terminal, paused = team.members.get("leader", ""), team.state == "paused"
            team.failed.clear()
        self.running(team, True)
        self.log(team, "user", said)
        self.deliver_or_reopen(team, "leader", terminal, (GO_ON + "\n\n" if paused else "") + "【用户补充】\n" + text + online, attachments)
        return self.of(team.id)

    # ---- what the owner allows to be done online (live_grant.py)
    @staticmethod
    def live_heard(team, text, asked=""):
        """The grant after the owner's words. A task here is at work in one project, and the grant holds there alone."""
        return live_grant.update(team.live, text, [team.dir], named=lambda words: [team.dir] if team.dir and team.dir.lower() in words.lower() else [], asked=asked)

    def hear_live(self, team, text):
        """The owner said something to a task at hand: it may allow work online, or take that back. Kept with the task
        and in its record; returns what the AI that heard it is told besides, "" where nothing changed."""
        if team.mode == "compare":
            return ""
        with self.gate:
            had = team.live
            # (what a leader that handed in last asked: a short yes may be the answer to it)
            last = next((one for one in reversed(team.log) if one["who"] == "leader"), None) if team.state == "done" else None
            now = self.live_heard(team, text, last["text"] if last else "")
            if now is had:
                return ""
            team.live = now
        self.log(team, "切换", live_grant.record(now) if now else "线上授权已收回")
        if now is None and team.mode == "lead" and self.hands.tasks is not None:
            self.hands.tasks.withdrawn(team.lead)
        return live_grant.guide(now, team.mode == "lead") if now else live_grant.WITHDRAWN

    def owner_said(self, terminal, text):
        """What the owner wrote into a member's own conversation."""
        with self.gate:
            team = next((one for one in self.items if terminal and one.state != "failed" and (
                terminal in (one.members.get("leader"), one.members.get("writer")) or any(task.get("terminal") == terminal for task in one.tasks))), None)
        return self.hear_live(team, text) if team else ""

    def live_of(self, terminal):
        """What a conversation that leads a task may do online, and its project; None where it leads none."""
        with self.gate:
            team = self.led_by(terminal)
            return (team.live, team.dir) if team else None

    def live_noted(self, terminal, text):
        with self.gate:
            team = self.led_by(terminal)
        if team:
            self.log(team, "切换", short_text(text, 400))

    @staticmethod
    def live_stands(team, role):
        """The grant goes with the words a task is gone on with: after a restart nothing is asked again."""
        return "\n\n【线上授权】仍然有效，不需要再次确认。" + live_grant.record(team.live) if team.live and role in ("leader", "writer") else ""

    def done_or_refused(self, team, task_id, act, gone):
        """What the owner asks of one of the leader's tasks: done by delegations.py, or refused in its words."""
        self.leader_back(team)
        tasks = self.hands.tasks
        if tasks is None or not any(one["id"] == task_id for one in tasks.given(team.lead)):
            raise OpError(gone)
        back = act(tasks)
        if back.get("ok") is not True:
            raise OpError(back.get("error") or "没有完成")
        return back

    def running(self, team, leading):
        """A lead task is at work: its leader (`leading`), or only the tasks it gave out."""
        with self.gate:
            team.state, team.note, team.phase = "running", "", "" if leading else "members"
            team.awaited[:] = ["leader"] if leading else []
            team.touch()
            self.save()

    def pick(self, id, tool):
        tool = (tool or "").strip().lower()
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
            if team.mode != "compare":
                raise OpError("只有并行比稿任务才可以选择方案")
            if team.state == "running":
                raise OpError("还有 AI 正在执行，请等它们做完或先停止")
            if not team.worktrees:
                raise OpError("这个比稿任务的工作区已经清理")
            wt_path = team.worktrees.get(tool, "")
            base_commit = team.base_commits.get(tool, "")
        note = ""
        if not tool:
            if self.hands.clean_worktrees:
                try:
                    self.hands.clean_worktrees(team.dir, id)
                except Exception:
                    pass
            note = "已放弃所有候选方案并清理工作区"
        else:
            if not wt_path:
                raise OpError("没有找到这个候选方案")
            if self.hands.apply_worktree is None:
                raise OpError("当前环境不支持合并工作区改动")
            applied = self.hands.apply_worktree(team.dir, wt_path, base_commit)
            if self.hands.clean_worktrees:
                try:
                    self.hands.clean_worktrees(team.dir, id)
                except Exception:
                    pass
            note = "已合并 " + self.label(tool) + " 的方案（" + applied + "），其余工作区已清理"
        with self.gate:
            team.worktrees.clear()
            team.base_commits.clear()
            team.picked = tool
            team.state = "done"
            team.note = note
            team.awaited.clear()
            team.touch()
            self.save()
        self.log(team, "结果", note)
        return self.of(id)

    def swap(self, id, role, new_tool, note=""):
        role = (role or "").strip()
        new_tool = (new_tool or "").strip().lower()
        note = (note or "").strip()
        if len(note) > 1000:
            raise OpError("补充说明不能超过 1000 字")
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
        if new_tool not in ((self.hands.available() or []) if self.hands.available else []):
            raise OpError("接手 AI 无效")
        if team.mode == "lead":
            if role and role != "leader":
                back = self.done_or_refused(team, role, lambda tasks: tasks.swap(team.lead, role, new_tool, note), "这个成员的任务已经结束，请把要求发给领队")
                self.running(team, False)
                self.log(team, "切换", "「" + back["title"] + "」改由 " + self.label(new_tool) + " 做" + ("（" + cut(note, 120) + "）" if note else ""))
                return self.of(id)
            if new_tool not in self.leaders():
                raise OpError("领队需要能派工的 AI：" + "、".join(self.label(one) for one in self.leaders()))
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                raise OpError("没有找到这个协作任务")
            if team.state == "failed":
                raise OpError("这个协作任务没有启动成功，请重新新建")
            if team.mode == "compare":
                raise OpError("并行比稿不支持替换角色")
            prev_state = team.state
            resolved = self.resolve_role(team, role) if role else self.default_swap_role(team)
            if resolved is None:
                raise OpError("没有找到这个角色")
            old_tool = self.tool_of(team, resolved)
            old_terminal = team.members.get(resolved)
            pending = team.pending.get(resolved, "")
            was_active = resolved in team.awaited or prev_state != "running"
            launch_now = False
            if old_tool == new_tool:
                # The phone uses the role's own tool for "restart", not a handoff.
                if resolved not in team.awaited or prev_state not in ("paused", "running"):
                    raise OpError("请在原对话中继续这个成员的任务")
            elif team.mode == "review":
                slot = 0 if resolved == "writer" else 1
                team.tools[slot] = new_tool
                team.members.pop(resolved, None)
                team.sessions.pop(resolved, None)
                if team.phase == "discuss":
                    old_discuss = "discuss:" + old_tool
                    new_discuss = "discuss:" + new_tool
                    if old_discuss in team.members:
                        old_terminal = team.members.pop(old_discuss)
                    if old_discuss in team.awaited:
                        team.awaited.remove(old_discuss)
                        if new_discuss not in team.awaited:
                            team.awaited.append(new_discuss)
                        resolved = new_discuss
                        launch_now = True
                elif was_active:
                    team.state = "running"
                    team.note = ""
                    team.awaited.clear()
                    team.awaited.append(resolved)
                    launch_now = True
            else:
                self.promote_leader(team, new_tool)
                team.members.pop("leader", None)
                team.state, team.note, team.phase = "running", "", ""
                team.awaited[:] = ["leader"]
                launch_now = True
            if old_tool != new_tool:
                team.failed.pop(new_tool, None)
                team.touch()
                self.save()
        if old_tool == new_tool:
            if old_terminal and getattr(self.hands, "state_of", None) and self.hands.state_of(old_terminal):
                raise OpError("原会话仍在使用，请在原对话中继续")
            with self.gate:
                if team.members.get(resolved) != old_terminal or resolved not in team.awaited or team.state != prev_state:
                    raise OpError("成员状态已改变，请刷新后重试")
                team.state, team.note = "running", ""
            self.deliver_or_reopen(team, resolved, "", GO_ON)
            if team.state == "paused":
                raise OpError(team.note)
            return self.of(id)
        if team.mode == "lead":
            self.park(team)         # (its tasks go on, and are the next leader's)
        if old_terminal and self.hands.stop:
            try:
                self.hands.stop(old_terminal)
            except Exception:
                pass
        if team.mode == "review":
            summary = "已将" + ("审查" if resolved == "reviewer" else "写手") + "从 " + self.label(old_tool) + \
                " 切换为 " + self.label(new_tool)
        else:
            summary = "已将领队从 " + self.label(old_tool) + " 切换为 " + self.label(new_tool)
        if note:
            summary += "（" + cut(note, 120) + "）"
        self.log(team, "切换", summary)
        if not launch_now:
            return self.of(id)
        read_only = resolved == "reviewer" or resolved.startswith("discuss:")
        prompt = self.handoff_prompt(team, resolved, old_tool, "用户指定切换", pending, note)
        self.open(team, resolved, new_tool, prompt, read_only, None)
        return self.of(id)

    def default_swap_role(self, team):
        failed_awaited = next((role for role in team.awaited if team.failed.get(self.tool_of(team, role))), None)
        if failed_awaited:
            return failed_awaited
        if team.awaited:
            return team.awaited[0]
        return "writer" if team.mode == "review" else "leader"

    def promote_leader(self, team, new_leader):
        team.sessions.pop("leader", None)
        if team.roster:
            self.set_roster_tool(team, "leader", new_leader)
            return
        team.tools = [new_leader] + [one for one in team.tools if one != new_leader]

    @staticmethod
    def set_roster_tool(team, role, tool):
        row = next((row for row in team.roster if row["role"] == role), None)
        if row is None:
            row = {"role": role}
            team.roster.append(row)
        row.update(tool=tool, model="", effort="")
        team.tools = [row["tool"] for row in team.roster]

    def remove(self, id):
        with self.gate:
            team = next((one for one in self.items if one.id == id), None)
            if team is None:
                return False
            if team.state == "running":
                raise OpError("这个协作任务还在进行，请先停止")
            has_worktrees = bool(team.worktrees)
            dir_name = team.dir
            opened = list(team.opened)
            self.items.remove(team)
            self.save()
        if self.hands.close:
            for terminal in opened:
                try:
                    self.hands.close(terminal)
                except Exception:
                    pass
        if has_worktrees and self.hands.clean_worktrees:
            try:
                self.hands.clean_worktrees(dir_name, id)
            except Exception:
                pass
        self.tell_changed()
        return True

    @staticmethod
    def resolve_role(team, wanted):
        if not wanted:
            return None
        if wanted in team.members:
            return wanted
        if team.phase == "discuss" and "discuss:" + wanted in team.members:
            return "discuss:" + wanted
        if team.mode == "lead":
            return "leader" if wanted in ("leader", team.tools[0]) else None
        if team.mode == "review":
            if wanted == team.tools[0]:
                return "writer"
            if len(team.tools) > 1 and wanted == team.tools[1]:
                return "reviewer"
        if wanted in team.tools:
            return wanted
        return None

    @staticmethod
    def tool_of(team, role):
        if role.startswith("discuss:"):
            role = role[8:]
        if team.roster:
            for row in team.roster:
                if row["role"] == role:
                    return row["tool"]
        if role in ("writer", "leader"):
            return team.tools[0]
        if role == "reviewer":
            return team.tools[1] if len(team.tools) > 1 else team.tools[0]
        return role

    def _tell_member(self, terminal, words, attachments=None):
        if attachments and self.hands.say_with_attachments:
            self.hands.say_with_attachments(terminal, words, attachments)
            return
        if attachments:
            suffix = "\n".join(one["reference"] for one in attachments)
            words = (words + "\n\n" + suffix).strip() if words else suffix
        self.hands.say(terminal, words)

    def deliver_or_reopen(self, team, role, terminal, words, attachments=None):
        cut_notice = self.cut_off(team) if role == "leader" else ""
        words += cut_notice
        if terminal:
            try:
                self._tell_member(terminal, words, attachments)
            except Exception:
                pass
            else:
                if role == "leader":
                    self.take(team, terminal, self.tool_of(team, role))
                if cut_notice:
                    self.cut_off(team, delivered=True)
                return
        if role == "leader":
            self.park(team)
        tool = self.tool_of(team, role)
        with self.gate:
            wt = team.worktrees.get(tool) if team.mode == "compare" else None
        read = role == "reviewer" or role.startswith("discuss:")
        if self.open(team, role, tool, _with_references(words, attachments), read, wt, resume=True) and cut_notice:
            self.cut_off(team, delivered=True)

    # ---- the members' turns
    def open(self, team, role, tool, words, read, folder_override, resume=False):
        with self.gate:
            self.opening += 1
            seat = team.sessions.get(role, {})
            if not resume or words not in (GO_ON, GO_ON + self.live_stands(team, role)):
                team.pending[role] = cut(words, 6000)
        try:
            begin_in = self.hands.begin_in or self.hands.begin
            how = {"leads": True} if team.mode == "lead" else {}
            if resume:
                if seat.get("tool") != tool or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", seat.get("id", "")):
                    raise OpError("没有可恢复的原会话编号")
                how["session"] = seat["id"]
            model = self.model_for(team, role, tool, resume)
            if model:
                how["model"] = model
            terminal = (begin_in(tool, team.dir, words, read, folder_override, **how) if self.hands.begin_in and folder_override
                        else begin_in(tool, team.dir, words, read, **how))
            if not terminal:
                raise OpError("没有返回成员终端")
        except Exception as problem:
            with self.gate:
                team.state = "failed" if not resume and not team.members and len(team.log) <= 1 else "paused"
                detail = str(problem) if isinstance(problem, self.error_types) else "电脑端出错"
                team.note = self.label(tool) + (" 未能恢复原对话：" if resume else " 没有开始：") + detail
                if team.state == "failed":
                    if role in team.awaited:
                        team.awaited.remove(role)
                elif role not in team.awaited:
                    team.awaited.append(role)
                self.opening -= 1
                team.touch()
                self.save()
                self.gate.notify_all()
            self.tell_changed()
            return False
        with self.gate:
            team.members[role] = terminal
            if resume:
                team.restoring[role] = terminal
            else:
                team.restoring.pop(role, None)
                team.sessions.pop(role, None)
            if terminal not in team.opened:
                team.opened.append(terminal)
            team.ours.append(terminal)
            if role not in team.awaited:
                team.awaited.append(role)
            self.opening -= 1
            team.touch()
            self.save()
            self.gate.notify_all()
        if team.mode == "lead":
            self.take(team, terminal, tool)
        self.log(team, role, "开始：" + cut(words, 240) if words else "已接回原对话")
        return True

    def model_for(self, team, role, tool, resume):
        """The model a member's conversation is begun with. Chosen once (crew.py where its owner chose none) and kept with
        the task, so that what goes on with the conversation later, also after a restart, has the same."""
        with self.gate:
            name = role.split(":", 1)[1] if role.startswith("discuss:") else role
            row = next((one for one in team.roster if one["role"] == name), None)
            model = (row.get("model") if row else team.models.get(tool)) or ""
            if not model and not resume:
                model = crew.default_model(tool)
                if model and row:
                    row["model"] = model
                elif model:
                    team.models[tool] = model
            return model

    def ask(self, team, role, tool, words, read, folder_override=None, attachments=None):
        with self.gate:
            terminal = team.members.get(role)
            resume = role in team.members or role in team.sessions
            team.pending[role] = cut(words, 6000)
            if role not in team.awaited:
                team.awaited.append(role)
            team.touch()
            self.save()
        if terminal:
            try:
                self._tell_member(terminal, words, attachments)
            except Exception:
                pass
            else:
                self.log(team, role, "收到：" + cut(words, 240))
                return
        self.open(team, role, tool, _with_references(words, attachments), read, folder_override, resume=resume)

    def end(self, team, state, note):
        with self.gate:
            team.state = state
            team.note = note
            team.awaited.clear()
            team.touch()
            self.save()
        self.log(team, "结果", note)

    def turned(self, terminal, how, said):
        """A member's turn ended (its chat said so, or the quiet poll in agent.py). `how` is one of
        done / stopped / failed; `said` is what the member said in its turn."""
        with self.gate:
            team = next((one for one in self.items if one.state == "running" and terminal in one.members.values()), None)
            if team is None and self.opening > 0:
                self.gate.wait(0.2)
                team = next((one for one in self.items if one.state == "running" and terminal in one.members.values()), None)
            if team is None:
                return
            role = next(key for key, value in team.members.items() if value == terminal)
            if role not in team.awaited and team.mode != "lead":
                return          # (a turn of its own owner's, from the phone)
            restore_failed = team.restoring.pop(role, None) == terminal and how == "failed"
            if restore_failed:
                team.state = "paused"
                team.note = self.label(self.tool_of(team, role)) + " 未能在原对话中继续：" + failure_reason(said)
                if role not in team.awaited:
                    team.awaited.append(role)
            elif role in team.awaited:
                team.awaited.remove(role)
            team.touch()
            self.save()
        if restore_failed:
            if role == "leader":
                self.park(team)
            self.tell_changed()
            return
        if how == "done" and delegations_mod.quota_stop(said) and verdict(said) is None:
            how = "failed"
        if team.mode == "lead" and how == "done":
            with self.gate:
                team.failed.pop(team.tools[0], None)
            self.led(team, terminal, said or "")
            return
        self.log(team, role, cut(said, 4000))
        if team.mode == "compare":
            self.compared(team, role, how, said)
            return
        if how == "done":
            with self.gate:
                if team.failed.pop(self.tool_of(team, role), None) is not None:
                    self.save()
        elif how == "stopped":
            with self.gate:
                team.state = "paused"
                team.note = self.label(self.tool_of(team, role)) + " 这一轮被停止：点“继续”接着做，或点“换 AI 接手”"
                if role not in team.awaited:
                    team.awaited.append(role)
                team.touch()
                self.save()
            self.tell_changed()
            return
        else:
            self.handle_failure(team, role, said)
            return
        if team.phase == "discuss":
            self.discussed(team, role, said)
            return
        self.reviewed(team, role, said)

    def handle_failure(self, team, role, said):
        failed_tool = self.tool_of(team, role)
        reason = failure_reason(said)
        with self.gate:
            team.failed[failed_tool] = reason
            pending = team.pending.get(role, "")
            team.touch()
            self.save()

        if team.phase == "discuss":
            self.log(team, "切换", self.label(failed_tool) + " 讨论阶段失败（" + reason + "），其余成员继续")
            self.discussed(team, role, "（" + self.label(failed_tool) + " 未完成讨论：" + reason + "）")
            return

        # the leader failed: its tasks go on, and another AI leads where there is one
        if team.mode == "lead":
            self.park(team)
            backup = self.fallback_tool(team, failed_tool, among=self.leaders())
            if backup:
                with self.gate:
                    self.promote_leader(team, backup)
                    team.members.pop("leader", None)
                    team.awaited.clear()
                    team.awaited.append("leader")
                    team.touch()
                    self.save()
                self.log(team, "切换", self.label(failed_tool) + "（领队）失败（" + reason + "），已自动由 " +
                         self.label(backup) + " 接任领队继续")
                self.open(team, "leader", backup, self.handoff_prompt(team, "leader", failed_tool,
                         "因 " + reason + " 中断", pending, ""), False, None)
                return
            with self.gate:
                team.state = "paused"
                team.note = self.label(failed_tool) + "（领队）失败（" + reason + "），没有可用备用 AI：可点“换 AI 接手”或稍后继续"
                if "leader" not in team.awaited:
                    team.awaited.append("leader")
                team.touch()
                self.save()
            self.tell_changed()
            return

        slot = 0 if role == "writer" else 1
        other = team.tools[1 - slot] if len(team.tools) > 1 else ""
        replacement = self.fallback_tool(team, failed_tool, other)
        if replacement:
            with self.gate:
                team.tools[slot] = replacement
                team.members.pop(role, None)
                team.sessions.pop(role, None)
                team.awaited.clear()
                team.awaited.append(role)
                team.touch()
                self.save()
            self.log(team, "切换", self.label(failed_tool) + "（" + ("写手" if role == "writer" else "审查") +
                     "）失败（" + reason + "），已自动切换为 " + self.label(replacement) + " 继续")
            self.open(team, role, replacement, self.handoff_prompt(team, role, failed_tool, "因 " + reason + " 中断",
                     pending, ""), role == "reviewer", None)
            return
        with self.gate:
            team.state = "paused"
            team.note = self.label(failed_tool) + " 失败（" + reason + "），没有其他可用备用 AI：可点“换 AI 接手”指定接替，或稍后继续"
            if role not in team.awaited:
                team.awaited.append(role)
            team.touch()
            self.save()
        self.tell_changed()

    def discussed(self, team, role, said):
        collected = None
        with self.gate:
            team.answers[role] = said
            if any(one.startswith("discuss:") for one in team.awaited):
                self.save()
                return
            collected = dict(team.answers)
            team.answers.clear()
            team.phase = ""
            team.touch()
            self.save()
        discussion = "\n\n".join("### " + self.label(self.tool_of(team, key)) + "\n" + cut(value, 5000)
                                 for key, value in collected.items())
        writer_tool = team.tools[0]
        if team.failed.get(writer_tool):
            backup = self.fallback_tool(team, writer_tool, team.tools[1])
            if backup:
                with self.gate:
                    team.tools[0] = backup
                    self.save()
                self.log(team, "切换", self.label(writer_tool) + " 讨论阶段不可用，写手已自动切换为 " + self.label(backup))
                writer_tool = backup
        self.open(team, "writer", writer_tool, self.writer_first(team, discussion), False, None)

    def compared(self, team, tool, how, said):
        with self.gate:
            wt = team.worktrees.get(tool)
            base_commit = team.base_commits.get(tool)
        diff = stat = ""
        if wt:
            if self.hands.worktree_diff:
                try:
                    diff = self.hands.worktree_diff(wt, base_commit) or ""
                except Exception:
                    pass
            if self.hands.worktree_stat:
                try:
                    stat = self.hands.worktree_stat(wt, base_commit) or ""
                except Exception:
                    pass
        with self.gate:
            team.summaries[tool] = cut(said, 6000) if how == "done" else \
                (("（这一轮已停止）" if how == "stopped" else "（执行出错）") if not (said or "").strip() else cut(said, 6000))
            team.diffs[tool] = cut(diff, 30000)
            team.stats[tool] = stat or ("没有文件改动" if how == "done" else "未完成")
            all_done = not team.awaited
            any_ok = any(not value.startswith("（执行出错") and not value.startswith("（这一轮已停止")
                         for value in team.summaries.values())
            if all_done:
                team.state = "choose" if any_ok else "paused"
                team.note = "各候选方案已完成，对比改动后选一个合并到主目录" if any_ok else "候选 AI 均未完成，请检查后重试或删除"
            team.touch()
            self.save()
        if all_done:
            self.log(team, "结果", "候选方案已就绪，等待对比选择" if any_ok else "候选方案未完成")
        else:
            self.tell_changed()

    def reviewed(self, team, role, said):
        if role == "writer":
            self.ask(team, "reviewer", team.tools[1] if len(team.tools) > 1 else team.tools[0],
                     self.reviewer_ask(team, said, self.safe_changes(team)), True)
            return
        passed = verdict(said)
        if passed is True:
            self.end(team, "done", "审查通过（第 " + str(team.round) + " 轮）")
            return
        if team.round >= team.rounds:
            team.ours.clear()       # (what is left open can be looked into: nothing is closed)
            self.end(team, "done", "已到 " + str(team.rounds) + " 轮，最后一轮的审查意见没有处理")
            return
        with self.gate:
            team.round += 1
            team.touch()
            self.save()
        self.ask(team, "writer", team.tools[0], self.writer_again(team, said), False)

    # ---- lead: the tasks of the leader (delegations.py)
    def leaders(self):
        """The tools that can lead: those whose conversations are offered the task tools."""
        available = (self.hands.available() or []) if self.hands.available else []
        return [one for one in available if self.hands.leads is None or one in self.hands.leads]

    def crew_of(self, terminal):
        """Whom the leader of a team may give work to: the members its owner set, or every tool of this computer where
        it forms the team itself; None for a conversation that leads none."""
        with self.gate:
            team = self.led_by(terminal)
            if team is None:
                return None
            named = [] if team.auto_roster else list(dict.fromkeys(team.tools[1:]))
        if team.auto_roster:
            return [tool for tool in self.hands.available() if self.hands.policy.allows(tool, True)]
        return [tool for tool in named if self.hands.policy.allows(tool)]

    def led_by(self, terminal):
        return next((one for one in self.items if terminal and one.mode == "lead" and terminal in (one.lead, one.members.get("leader"))), None)

    def board(self, terminal, card):
        """A task of a leader's moved on: its card is kept with the team, and said in the record where it began or ended."""
        kept = {key: value for key, value in card.items() if key not in ("t", "id")}
        binding = self.hands.tasks.capture(terminal, kept.get("task_id", ""), kept.get("terminal", "")) if self.hands.tasks else None
        state, was, had = kept.get("state"), "", ""
        with self.gate:
            team = self.led_by(terminal)
            if team is None:
                return
            at = next((n for n, one in enumerate(team.tasks) if one["task_id"] == kept["task_id"]), None)
            if at is None:
                team.tasks.append(kept)
            else:
                was, had = team.tasks[at]["state"], team.tasks[at].get("close_error", "")
                if team.tasks[at].get("session") and team.tasks[at].get("terminal") == kept.get("terminal"):
                    kept["session"] = team.tasks[at]["session"]
                team.tasks[at] = kept
            if binding:
                binding["team"] = team.id
                leader = team.sessions.get("leader")
                if leader and binding.get("parent_tool") == leader.get("tool"):
                    binding["parent_session"] = leader.get("id", "")
                if not binding.get("session"):
                    binding["session"] = kept.get("session", "")
                else:
                    kept["session"] = binding["session"]
                team.bindings[kept["task_id"]] = binding
            else:
                team.bindings.pop(kept.get("task_id", ""), None)
            for old in team.tasks[:-60]:
                team.bindings.pop(old.get("task_id", ""), None)
            del team.tasks[:-60]
            if kept.get("terminal") and kept["terminal"] not in team.opened:
                team.opened.append(kept["terminal"])
            team.touch()
            self.save()
        who, title, note = self.label(kept["tool"]), "「" + kept["title"] + "」", kept.get("note", "")
        after = lambda key: "：" + kept[key] if kept.get(key) else ""
        text = ""
        if state != was or note and state == "running":
            if state == "queued":
                text = title + "排队：" + note
            elif state == "running" and was != "waiting":
                text = title + note if note else who + (" 接着做" if kept.get("turns") else " 开始") + title
            elif state == "waiting":
                text = who + " 在" + title + "里等回答" + after("question")
            elif state == "completed":
                text = who + " 完成" + title + after("said")
            elif state == "failed":
                text = who + " 没有做成" + title + after("error")
            elif state == "cancelled":
                text = title + "已停止" + after("error")
        elif kept.get("close_error") and kept["close_error"] != had:
            text = title + kept["close_error"]
        if text:
            self.log(team, "成员", text)
        else:
            self.tell_changed()

    def told(self, terminal):
        """The leader was told something (a result, a question): it is its turn."""
        with self.gate:
            team = self.led_by(terminal)
            if team is None or team.state != "running" or not team.phase:
                return
        self.running(team, True)
        self.tell_changed()

    def led(self, team, terminal, said):
        """The leader's turn ended: the task is done where nothing it gave out is pending, else its members are at work."""
        if self.hands.tasks is not None and self.hands.tasks.pending(terminal):
            self.running(team, False)
            self.log(team, "leader", cut(said, 4000))
            return
        with self.gate:
            team.state, team.phase, team.note = "done", "", short_text(said, 200)
            team.awaited.clear()
            self.save()
        self.log(team, "leader", cut(said, 4000))

    def sweep(self, state_of):
        """Now and then: a leader spoken to in its own chat, or that took up words queued while its turn ended, is at
        work, so its task is."""
        with self.gate:
            done = [one for one in self.items if one.mode == "lead" and one.state == "done" and one.members.get("leader")]
        for team in done:
            if state_of(team.members["leader"]) in ("busy", "confirm"):
                self.running(team, True)
                self.tell_changed()
        self.tidy(state_of)

    def owner_spoke(self, terminal):
        """The owner wrote into a member's conversation of a task that is done: it is theirs now, and stays. (A leader
        written to is at work again, and so is its task: `sweep`.)"""
        with self.gate:
            for team in self.items:
                if team.state == "done" and team.mode != "lead" and terminal in team.ours:
                    team.ours.remove(terminal)
                    self.save()

    def tidy(self, state_of):
        """Closes the conversations of the tasks that are done: the members' at once, the leader's after a while. Only what
        this program began, that is idle and can be opened again by its number; a task its owner has to decide, that
        waits, was stopped or failed keeps them all. The tasks of a leader are closed by themselves (delegations.py)."""
        self.closer.sweep(state_of)
        with self.gate:
            over = [(team, role, terminal) for team in self.items if team.state == "done" for role, terminal in team.members.items()
                    if terminal in team.ours and team.sessions.get(role, {}).get("id")]
        for gone in set(self.rested) - {terminal for _, _, terminal in over}:
            del self.rested[gone]
        for team, role, terminal in over:
            state, leads = state_of(terminal), team.mode == "lead"
            if state not in ("", "idle") or leads and self.hands.tasks is not None and self.hands.tasks.pending(terminal):
                self.rested.pop(terminal, None)
                continue
            if leads and state and time.monotonic() - self.rested.setdefault(terminal, time.monotonic()) < LINGERS:
                continue
            with self.gate:
                if team.state != "done" or team.members.get(role) != terminal or terminal not in team.ours:
                    continue
                team.ours.remove(terminal)
                self.save()
            self.rested.pop(terminal, None)
            if not state:
                continue
            if leads:
                self.park(team)     # (what it gave out can be gone on with once it is opened again)
            self.closer.close(terminal, state_of, lambda problem, team=team, role=role: self.log(
                team, "结果", self.label(self.tool_of(team, role)) + " 的对话未能关闭：" + short_text(problem, 80)) if problem else self.tell_changed())

    def leader_back(self, team):
        """A leader whose conversation was closed after its task was done (`tidy`) is opened again, without a word, where
        its owner gives one of its members more to do: what that one hands in is the leader's to hear."""
        with self.gate:
            if team.state != "done" or not team.lead.startswith(delegations_mod.ABSENT):
                return
        if not self.open(team, "leader", self.tool_of(team, "leader"), "", False, None, resume=True):
            raise OpError(team.note)

    def park(self, team):
        """The leader is gone for now: its tasks go on and what they hand in is kept until another takes over (`take`)."""
        with self.gate:
            before, team.lead = team.lead, delegations_mod.ABSENT + team.id
        if self.hands.tasks is not None:
            self.hands.tasks.adopt(before, team.lead)

    def take(self, team, terminal, tool):
        """`terminal` leads now, and has the tasks of the one before it."""
        with self.gate:
            before, team.lead = team.lead, terminal
            self.save()
        if self.hands.tasks is not None:
            self.hands.tasks.adopt(before, terminal, tool)
            self.hands.tasks.restore(team, terminal, tool)

    def board_words(self, team):
        """The tasks given out so far, for a leader that takes over."""
        with self.gate:
            if not team.tasks:
                return ""
            return "\n\n## 已派出的子任务\n" + "\n".join(
                "- " + one["task_id"] + " · " + self.label(one["tool"]) + " · " + one["title"] + "：" + delegations_mod.STATES.get(one["state"], one["state"])
                + ("（" + one["error"] + "）" if one.get("error") else "") + ("，" + one["said"] if one.get("said") else "") for one in team.tasks) + \
                "\n还在进行的会把结果送给你。中断的优先续接原任务，无法续接时说明原因。"

    def leader_first(self, team):
        """The leader's first words: the goal, whom it may give work to, and how the work goes. How the tools are used
        is said by the tools themselves (peers.py), once."""
        members = "成员由你按需要派，不写 tool 时电脑端按工作类型和剩余额度选 AI。" if team.auto_roster else \
            "用户指定的成员：" + "、".join(self.label(tool) for tool in dict.fromkeys(team.tools[1:])
                                      if self.hands.policy.allows(tool)) + "。只派给他们。"
        return "【协作任务 · 领队】目标：" + team.goal + ("\n\n## 前期已确认背景\n" + cut(team.context, 4000) if team.context else "") + self.extra_rules(team) + \
            "\n\n你带几位 AI 完成这件事，用 delegate_task 派工。" + members + LEADER_GUIDE + \
            ("\n\n用户希望先讨论再动手：先用只读子任务请成员各自给出方案要点，由你定下做法后再派实现。" if team.discuss else "") + live_grant.guide(team.live)

    def reviewer_ask(self, team, words, changes):
        return "【协作任务 · 审查 · 第 " + str(team.round) + " 轮】另一个 AI（" + self.label(team.tools[0]) + "）正在完成这项任务：\n" + \
            team.goal + self.extra_rules(team) + "\n\n它这一轮的说明：\n" + cut(words, 6000) + \
            ("\n\n改动：\n" + cut(changes, 30000) if changes else "") + \
            "\n\n请只审查，不要修改任何文件。没有必须修改的实质问题就直接通过，不要吹毛求疵。回答的第一行只写 REVIEW: PASS 或 REVIEW: CHANGES，之后逐条列出必须修改的问题与建议。"

    def writer_again(self, team, review):
        return "【协作任务 · 审查意见 · 第 " + str(team.round) + " 轮】" + \
            self.label(team.tools[1] if len(team.tools) > 1 else team.tools[0]) + " 的审查意见：\n" + cut(review, 12000) + \
            "\n\n请据此修改，完成后简要说明改了什么。"

    def compare_first(self, team, tool):
        return "【协作任务 · 并行比稿】目标：" + team.goal + self.extra_rules(team) + \
            "\n\n你正在该项目的独立 Git worktree 副本中工作，不会与其他候选 AI 冲突。请直接完成你的最佳实现并验证关键路径，" \
            "完成后简明说明你的方案思路、改了哪些文件以及取舍理由。用户会对比各候选方案并选择一个合并。"

    def handoff_prompt(self, team, role, from_tool, why, pending, user_note):
        changes = self.safe_changes(team)
        extra = ("" if not why else "\n\n【接手说明】原负责成员（" + self.label(from_tool) + "）" + why + "，现在由你接手继续完成。") + \
            ("" if not user_note else "\n【用户补充】" + user_note)
        if role.startswith("discuss:"):
            return self.discuss_first(team, self.tool_of(team, role)) + extra
        if team.mode == "review" and role == "writer":
            # (what was pending may say of working online what has changed since: the first words say how it stands now)
            first, before = self.writer_first(team), (pending or "").split("\n\n【线上授权】", 1)[0]
            return first + \
                ("" if not before or first.startswith(before) else "\n\n## 当前待完成的任务/意见\n" + cut(before, 6000)) + \
                ("\n\n## 当前工作区已有改动\n" + cut(changes, 20000) if changes else "") + extra + \
                "\n\n请基于当前工作区已有改动继续完成，不要推倒重做已经正确的部分。"
        if team.mode == "review" and role == "reviewer":
            return self.reviewer_ask(team, "原审查 AI（" + self.label(from_tool) + "）未能完成本轮审查，请你接手只读审查。" +
                                     ("" if not user_note else "\n用户补充：" + user_note), changes)
        with self.gate:
            recent = "\n\n".join("[" + step["who"] + "] " + cut(step["text"], 800) for step in team.log[-10:])
        return self.leader_first(team) + extra + self.board_words(team) + \
            ("\n\n## 此前进展\n" + cut(recent, 8000) if recent else "") + \
            ("\n\n## 当前工作区改动\n" + cut(changes, 16000) if changes else "")

    def discuss_first(self, team, tool):
        return "【协作任务 · 方案讨论（只读）】目标：" + team.goal + self.extra_rules(team) + \
            "\n\n正式动手修改代码前，各位 AI 先只读查看相关代码并简明提出自己的方案建议（3–6 条要点：核心思路、涉及文件、潜在风险与边界条件）。不要修改任何文件。"

    @staticmethod
    def extra_rules(team):
        return "" if not team.rules else "\n\n【分工偏好】\n" + cut(team.rules, 1000)

    def fallback_tool(self, team, failed_tool, avoid_tool="", among=None):
        with self.gate:
            failed = dict(team.failed)
            candidates = [one for one in team.tools if one and one != failed_tool and one != avoid_tool]
        if self.hands.available:
            try:
                for tool in self.hands.available() or []:
                    if tool and tool != failed_tool and tool != avoid_tool and tool not in candidates:
                        candidates.append(tool)
            except Exception:
                pass
        usable = []
        for index, tool in enumerate(one for one in candidates if among is None or one in among):
            if tool in failed or not self.hands.policy.allows(tool, True):
                continue
            score = tool_policy.usage(self.safe_limits(tool))
            if not tool_policy.exhausted(score):
                usable.append((float("inf") if score is None else score, index, tool))
        return min(usable)[2] if usable else None

    @staticmethod
    def is_exhausted(windows):
        return tool_policy.exhausted(tool_policy.usage(windows))

    def safe_changes(self, team):
        if self.hands.changes is None:
            return ""
        try:
            return self.hands.changes(team.dir) or ""
        except Exception:
            return ""

    def safe_limits(self, tool):
        if self.hands.limits is None:
            return None
        try:
            return self.hands.limits(tool)
        except Exception:
            return None

    def writer_first(self, team, discussion=""):
        return "【协作任务 · 写】" + team.goal + self.extra_rules(team) + \
            ("" if not discussion else "\n\n## 前期方案讨论汇总\n" + cut(discussion, 12000)) + \
            "\n\n请直接干脆地完成任务，完成后简明说明做了什么、改了哪些文件。之后 " + self.label(team.tools[1] if len(team.tools) > 1 else team.tools[0]) + \
            " 会只读审查你的改动，有问题再交回修改。" + live_grant.guide(team.live, False)
