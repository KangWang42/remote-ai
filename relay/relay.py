"""Relay for persistent terminals on the owner's computer. The HTTP layer in server.py does the authentication.

The computer makes outbound HTTPS requests. Operation IDs and output sequence numbers
make retrying a dropped response safe; input is never silently executed twice.
"""
import collections
import contextlib
import base64
import binascii
import copy
import gzip
import json
import os
import re
import threading
import time
import uuid

import screen as _screen
import rpc_v2 as _rpc_v2


class RemoteError(ValueError):
    """A request the relay refuses; its text is shown to the person at the phone."""


def _folder(path):
    return os.path.splitext(path)[0] + "-output"


def _write(path, text, mode="w"):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == "a" else os.O_TRUNC), 0o600), mode, encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _replace(tmp, path):
    for attempt in range(6):
        try:
            return os.replace(tmp, path)
        except PermissionError:     # Windows: a virus scanner or the indexer is reading the file at this moment
            if attempt == 5:
                raise
            time.sleep(0.01)


def _lines(chunks):
    return "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks)


SAVE_SECONDS = 2
# How long a phone, page or console counts as looking after its last request. The computer reads its conversation
# lists often only while someone looks; a reader that opens again after this is answered at once (pull, watch_seq).
WATCH_SECONDS = 45


class _Operations(collections.OrderedDict):
    """Operations by their id, oldest first, kept a while so that a repeated request gets the same answer. The few
    the computer has not carried out yet are kept beside them: a phone that scrolls sends dozens a second, and
    going through all of them at every request made the relay slower the longer it was used."""

    def __init__(self):
        super().__init__()
        self.queued = {}

    def clear(self):
        super().clear()
        self.queued.clear()


_id = re.compile(r"^[a-f0-9]{16,32}$")
_terminal = re.compile(r"^[a-f0-9]{32}$")
# a model and reasoning effort tier as a tool names them (agent-windows/Models.cs)
_model = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}")
_effort = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_session = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
_safe_session = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{3,95}$")
_session_re = {
    "opencode": re.compile(r"^(?:ses_[A-Za-z0-9]{10,48}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})$"),
    "cline": re.compile(r"^(?:[0-9]{10,16}_[A-Za-z0-9]{4,16}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})$"),
    "gemini": _safe_session,
    "cursor": _safe_session,
    "pi": _safe_session,
    "omp": _safe_session,
    "kiro": _safe_session,
    "copilot": _safe_session,
}
SESSION_TOOLS = ("claude", "codex", "agy", "gemini", "opencode", "cursor", "qoder", "cline", "pi", "omp", "kiro", "copilot")
SESSION_TOOLS_SET = frozenset(SESSION_TOOLS)
_COMPACT_ENCODER = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
_QUOTA_NAME_RE = re.compile(r"[a-z0-9_]{1,32}")
_BALANCE_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
_UNIT_RE = re.compile(r"(?:[A-Z]{2,8}|%)")
_CREDITS_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_PARENT_RE = re.compile(r"[a-f0-9]{32}")
_TASK_RE = re.compile(r"[a-f0-9]{8}")


def session_id_ok(tool, session):
    """A conversation id in this tool's own shape (aligned with agent-windows/Tools.cs & AcpDialects.cs)."""
    if not isinstance(session, str) or ".." in session:
        return False
    return bool(_session_re.get(tool, _session).fullmatch(session))
_word = re.compile(r"^[a-z0-9_]{1,40}$")
PROJECT_ACTIONS = ("project_add", "project_remove", "project_rename")
DESKTOP_ACTIONS = ("app_open",)
# the tools whose desktop application a computer can offer to open: it says so for each by "<tool>-desktop-open"
DESKTOP_TOOLS = ("codex", "claude", "agy")
UPDATE_ACTION = "update"      # the program on the computer looks for a newer version of itself and installs it
MAX_TERMINALS, MAX_HISTORY, OUTPUT_LIMIT, CLOSED_LIMIT = 16, 12, 2_000_000, 300_000
LABELS = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity CLI", "gemini": "Gemini CLI",
          "opencode": "OpenCode", "cursor": "Cursor Agent", "qoder": "Qoder", "cline": "Cline",
          "pi": "Pi", "omp": "OMP", "kiro": "Kiro CLI", "copilot": "Copilot CLI", "shell": "PowerShell"}
OP_SECONDS = 120


def _name(value, limit=40):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and not any(ord(c) < 32 for c in value)


# Linux also uses u<updated> for database records. A handover joins the participating files' stamps.
_part_stamp = r"(?:[0-9.]{1,48}|u[0-9]{1,20})"
_stamp = re.compile(_part_stamp + r"(?:," + _part_stamp + r"){0,31}(?:\.h[0-9]{1,10})?")

def _words(text, most=8000, allow_empty=False):
    """What a person wrote, as it may be handed on: without carriage returns, within the length limit, and with no
    control characters but line breaks and tabs. None where it is not that."""
    if not isinstance(text, str):
        return None
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if (not text and not allow_empty) or len(text) > most or any(ord(c) < 32 and c not in "\n\t" for c in text):
        return None
    return text


QUOTA_TOOLS = ("claude", "codex", "agy", "gemini", "copilot", "cursor", "opencode")


def _tool_policy(items):
    if not isinstance(items, dict):
        return {}
    return {key: {"mode": value["mode"], "state": value["state"]} for key, value in items.items()
            if key in SESSION_TOOLS and isinstance(value, dict) and value.get("mode") in ("auto", "manual", "off")
            and value.get("state") in ("missing", "signed_out", "ready")}


def _quotas(items):
    """How much of each tool's usage limits the computer's owner has used, as the computer read it from the tools
    (agent-windows/Quotas.cs): per tool, each window's share used (0..100) and when it starts anew; or why it is not
    known. Codex may also report its billing mode and credits."""
    kept = []
    for item in items[:8] if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("tool") not in QUOTA_TOOLS or type(item.get("at")) is not int:
            continue
        windows = []
        for w in (item.get("windows") if isinstance(item.get("windows"), list) else [])[:8]:
            if not (isinstance(w, dict) and isinstance(w.get("name"), str) and _QUOTA_NAME_RE.fullmatch(w["name"])
                    and type(w.get("used")) in (int, float) and 0 <= w["used"] <= 100):
                continue
            entry = {"name": w["name"], "used": float(w["used"]), "resets": w["resets"] if type(w.get("resets")) is int and w["resets"] >= 0 else 0}
            if _name(w.get("group"), 32):
                entry["group"] = w["group"].strip()
            windows.append(entry)
        reading = {"tool": item["tool"], "at": item["at"], "why": str(item.get("why") or "")[:80], "windows": windows}
        billing = item.get("billing")
        if item["tool"] == "codex" and isinstance(billing, dict):
            balance = billing.get("balance")
            if billing.get("type") == "api":
                reading["billing"] = {"type": "api"}
                unit = billing.get("unit")
                if (isinstance(balance, str) and len(balance) <= 32 and _BALANCE_RE.fullmatch(balance)
                        and isinstance(unit, str) and _UNIT_RE.fullmatch(unit)):
                    reading["billing"].update(balance=balance, unit=unit)
            elif billing.get("type") == "credits":
                if billing.get("unlimited") is True:
                    reading["billing"] = {"type": "credits", "unlimited": True}
                elif isinstance(balance, str) and len(balance) <= 24 and _CREDITS_RE.fullmatch(balance):
                    reading["billing"] = {"type": "credits", "balance": balance}
        kept.append(reading)
    return kept


TEAM_STATES = ("running", "paused", "done", "stopped", "failed", "choose")
TEAM_MEMBER_ROLES = ("member-1", "member-2", "member-3")
AUTONOMY = ("auto", "semi", "manual")


def _autonomy(item):
    value = item.get("autonomy", "auto")
    if value not in AUTONOMY:
        raise RemoteError("自治档位只能是 auto、semi 或 manual")
    return value


def _task_text(value, limit):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and "\0" not in value


def _team_roster(raw, tools, minimum=1, maximum=4):
    if not isinstance(raw, list) or not minimum <= len(raw) <= maximum:
        raise RemoteError("请选择一位领队和 1 至 3 位执行成员，或让领队自动组队")
    roster = []
    roles = set()
    for index, member in enumerate(raw):
        if not isinstance(member, dict):
            raise RemoteError("协作成员无效")
        role, tool, model, effort = member.get("role"), member.get("tool"), member.get("model", ""), member.get("effort", "")
        if (role not in (TEAM_MEMBER_ROLES if index else ("leader",)) or role in roles or tool not in tools
                or not isinstance(model, str) or (model.strip() and not _model.fullmatch(model.strip()))):
            raise RemoteError("协作成员无效")
        if not isinstance(effort, str):
            raise RemoteError("思考深度无效")
        clean_effort = effort.strip().lower()
        if clean_effort and not _effort.fullmatch(clean_effort):
            raise RemoteError("思考深度无效")
        roles.add(role)
        entry = {"role": role, "tool": tool, "model": model.strip()}
        if clean_effort:
            entry["effort"] = clean_effort
        roster.append(entry)
    return roster


def _project_dirs(item, workspaces=None):
    """The first workspace is also the single-project field used by older clients."""
    dirs = item.get("dirs", [item.get("dir")])
    if not isinstance(dirs, list) or not 1 <= len(dirs) <= 8:
        raise RemoteError("请选择 1 至 8 个项目")
    if any(not _name(d, 60) or len(d) > 60 or workspaces is not None and d not in workspaces for d in dirs):
        raise RemoteError("电脑没有报告这个项目")
    if len(set(dirs)) != len(dirs):
        raise RemoteError("项目不能重复")
    if "dir" in item and item["dir"] != dirs[0]:
        raise RemoteError("项目 dir 必须与 dirs 的首项一致")
    return list(dirs)


def _auto_dir(item, features, *, robot=False):
    auto = item.get("auto_dir", False)
    if type(auto) is not bool:
        raise RemoteError("自动选项目选项无效")
    if auto:
        if not robot and item.get("mode") != "lead":
            raise RemoteError("只有分工协作支持自动选项目")
        if "teams-auto-dir" not in features or robot and "robots-v2" not in features:
            raise RemoteError("电脑端版本不支持自动选项目，请更新电脑端")
        if item.get("dir", "") != "" or item.get("dirs", []) != []:
            raise RemoteError("自动选项目时请留空 dir 和 dirs")
    return auto


def _reported_dirs(item):
    # The working directory may only be a fallback. The labels record actual selections.
    if item.get("auto_dir") is True and item.get("mode", "lead") == "lead":
        dirs = item.get("dirs")
        return list(dict.fromkeys(d for d in dirs if _name(d, 60) and len(d) <= 60)) if isinstance(dirs, list) else []
    try:
        return _project_dirs(item)
    except RemoteError:
        return [str(item.get("dir") or "")[:60]]


def _team_status(card, source):
    def seat(value, current=False):
        if not isinstance(value, dict) or value.get("tool") not in TEAM_TOOLS:
            return None
        session = value.get("session")
        if not isinstance(session, str) or not (current and not session or _safe_session.fullmatch(session)):
            return None
        result = {"tool": value["tool"], "session": session}
        if current:
            result["terminal"] = _team(value.get("terminal"))
        return result

    if isinstance(source.get("title"), str):
        card["title"] = source["title"][:40]
    if source.get("status") in ("waiting", "running", "paused", "failed", "done"):
        card["status"] = source["status"]
    if type(source.get("retry_at")) is int and 0 < source["retry_at"] < 253402300800:
        card["retry_at"] = source["retry_at"]
    if type(source.get("archived")) is bool:
        card["archived"] = source["archived"]
    if isinstance(source.get("merged"), list):
        card["merged"] = [{"id": m["id"], "title": m["title"][:40], "state": m["state"]}
                          for m in source["merged"][:60] if isinstance(m, dict) and _team(m.get("id"))
                          and isinstance(m.get("title"), str) and m.get("state") in TEAM_STATES]
    leader = seat(source.get("leader"), True)
    if leader:
        card["leader"] = leader
    if isinstance(source.get("former"), list):
        card["former"] = [s for s in map(seat, source["former"][:60]) if s]


def _team_cards(items, status=True):
    """The computer's collaboration tasks in short (agent-windows/Teams.cs, agent-linux/teams.py), for the lists:
    what each is, how it stands, whom it waits for, and whether one of them asks for a confirmation."""
    cards = []
    for c in items[:60] if isinstance(items, list) else []:
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and _id.fullmatch(c["id"]) and c.get("mode") in ("review", "lead", "compare", "panel")
                and c.get("state") in TEAM_STATES and type(c.get("updated")) is int and c["updated"] >= 0):
            continue
        tools = [t for t in c["tools"][:4] if t in TEAM_TOOLS] if isinstance(c.get("tools"), list) else []
        models = c.get("models") if isinstance(c.get("models"), dict) else {}
        efforts_raw = c.get("efforts") if isinstance(c.get("efforts"), dict) else {}
        efforts = {tool: e.strip().lower() for tool, e in efforts_raw.items() if tool in tools and isinstance(e, str) and e.strip() and _effort.fullmatch(e.strip().lower())}
        dirs = _reported_dirs(c)
        primary = str(c.get("dir") or "")[:60] if c["mode"] == "lead" and c.get("auto_dir") is True else dirs[0]
        card = {"id": c["id"], "dir": primary, "dirs": dirs, "goal": str(c.get("goal") or "")[:200], "mode": c["mode"], "state": c["state"],
                "phase": c.get("phase") if c.get("phase") in ("discuss", "members", "decision", "verify", "inspect", "edit", "brief") else "", "note": str(c.get("note") or "")[:200], "updated": c["updated"],
                "awaited": [a for a in c["awaited"][:8] if isinstance(a, str) and re.fullmatch(r"(?:discuss:)?(?:[a-z]{1,16}|member-[123])", a)] if isinstance(c.get("awaited"), list) else [],
                "tools": tools, "models": {tool: m for tool, m in models.items() if tool in tools and isinstance(m, str) and _model.fullmatch(m)}}
        if efforts:
            card["efforts"] = efforts
        if c.get("confirm") is True:
            card["confirm"] = True
        if c.get("autonomy") in AUTONOMY:
            card["autonomy"] = c["autonomy"]
        if c["mode"] == "lead":
            if c.get("auto_dir") is True:
                card["auto_dir"] = True
            counts = c.get("task_counts")
            keys = ("running", "waiting", "failed", "done", "total")
            if isinstance(counts, dict) and all(type(counts.get(k)) is int and counts[k] >= 0 for k in keys):
                card["task_counts"] = {k: counts[k] for k in keys}
            question = c.get("waiting_question")
            if isinstance(question, dict) and _task_text(question.get("task_id"), 64) and question.get("tool") in TEAM_TOOLS:
                choices = question.get("choices")
                ask_id = question.get("ask_id", "")
                if (isinstance(choices, list) and 0 < len(choices) <= 40 and all(_task_text(choice, 400) for choice in choices)
                        and isinstance(ask_id, str) and len(ask_id) <= 80 and "\0" not in ask_id
                        and isinstance(question.get("title"), str) and len(question["title"]) <= 400
                        and isinstance(question.get("question"), str) and len(question["question"]) <= 4000):
                    card["waiting_question"] = {k: question[k] for k in ("task_id", "ask_id", "title", "tool", "question", "choices") if k in question}
        if c["mode"] == "lead" and "roster" in c:
            try:
                card["roster"] = _team_roster(c["roster"], TEAM_TOOLS)
                card["auto_roster"] = c.get("auto_roster") is True
            except RemoteError:
                pass
        if status:
            _team_status(card, c)
        cards.append(card)
    active = [c for c in cards if not c.get("archived")]
    history = sorted((c for c in cards if c.get("archived")), key=lambda c: c["updated"], reverse=True)
    return active + history[:30]


def _team(value):
    """The collaboration task a terminal or conversation belongs to, as the computer says it; "" for none."""
    return value if isinstance(value, str) and _id.fullmatch(value) else ""


def _folders(items, limit):
    """Folders as the computer reports them; the relay only shows them and hands the chosen one back."""
    out = []
    for item in items[:limit] if isinstance(items, list) else []:
        if isinstance(item, dict) and _name(item.get("name"), 60) and _name(item.get("path"), 260):
            out.append({"name": item["name"], "path": item["path"], "fixed": item.get("fixed") is True, "exists": item.get("exists") is not False,
                        "updated": item["updated"] if type(item.get("updated")) is int else 0, "live": item.get("live") is True,
                        "tools": [t for t in str(item.get("tools", "")).split() if t in ("claude", "codex", "agy", "gemini", "opencode", "cursor", "qoder", "cline", "pi", "omp", "kiro", "copilot")],
                        # by what the folder is used on the computer, in the computer's words: a desktop app, an editor, a terminal
                        "kinds": [k[:20] for k in item.get("kinds", []) if isinstance(k, str) and k.strip()][:4] if isinstance(item.get("kinds"), list) else []})
    return out


# A program says once that it draws on the alternate screen, reads the mouse or takes pasted text in brackets, and
# the output that said so is dropped when the history is full. These switches are therefore kept beside the output,
# in the order they were last changed, and are written again in front of a history that no longer begins at the
# terminal's start: a phone that opens the page later has to scroll and paste the way the program expects.
_SWITCHES = frozenset((1, 7, 9, 25, 47, 1000, 1002, 1003, 1004, 1005, 1006, 1007, 1015, 1016, 1047, 1049, 2004))
_ALTERNATE = ("47", "1047", "1049")
_SWITCH = re.compile(r"\x1b\[\?([0-9;]{1,40})([hl])|\x1bc")
_SWITCH_CUT = re.compile(r"\x1b(?:\[(?:\?[0-9;]{0,40})?)?\Z")
# A program that keeps the whole screen to itself has no history behind it: the last of its output is all that a
# reader who starts from nothing needs, and megabytes of earlier pictures only keep the page loading.
TAIL = 120_000


def _switch(modes, data, rest=""):
    """Follows the switches in a piece of output. Returns the beginning of a sequence the piece ends in the middle of."""
    data = rest + data
    cut = _SWITCH_CUT.search(data)
    for found in _SWITCH.finditer(data, 0, cut.start() if cut else len(data)):
        if not found.group(2):              # a full reset of the terminal
            modes.clear()
            continue
        for number in found.group(1).split(";"):
            if number.isdigit() and int(number) in _SWITCHES:
                modes.pop(str(int(number)), None)
                modes[str(int(number))] = found.group(2) == "h"
    return data[cut.start():] if cut else ""


def _preamble(modes):
    return "".join("\x1b[?%s%s" % (number, "h" if on else "l") for number, on in modes.items())


def _brackets(term):
    """Whether the program takes pasted text in brackets now, by what it last printed about it."""
    modes, rest = dict(term.get("modes") or {}), term.get("modes_rest", "")
    for chunk in term.get("output", []):
        rest = _switch(modes, chunk["data"], rest)
    return modes.get("2004") is True


def _resume(term, chunks):
    """Where a reader that has nothing yet begins, and what has to be said before that piece."""
    modes = dict(term.get("modes") or {})
    whole = 0, _preamble(modes)
    if term.get("state") != "running" or term.get("tool") == "shell" or term.get("form") == "chat":
        return whole            # a shell's history is read back, and an ended terminal is short already
    at, size = len(chunks), 0
    while at > 0 and size + len(chunks[at - 1]["data"]) <= TAIL:
        at -= 1
        size += len(chunks[at]["data"])
    for _ in range(20):         # not from the middle of a sequence
        if at <= 0 or not _screen._PARTIAL.search(chunks[at - 1]["data"]):
            break
        at -= 1
    if at <= 0:
        return whole
    rest = ""
    for chunk in chunks[:at]:
        rest = _switch(modes, chunk["data"], rest)
    then = dict(modes)
    for chunk in chunks[at:]:
        rest = _switch(modes, chunk["data"], rest)
    if any(then.get(key) for key in _ALTERNATE) and any(modes.get(key) for key in _ALTERNATE):
        return at, _preamble(then)
    return whole


def _turns_from_boundary(data):
    """A flush may group status, input and several replies under a single sequence."""
    if '"user"' not in data:
        return 0
    turns = 0
    for line in data.split("\n")[:-1]:  # the last line may continue in the next chunk
        if turns and '"user"' not in line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            break
        if not isinstance(event, dict):
            break
        if event.get("t") == "item" and event.get("kind") == "user":
            turns += 1
        elif not turns and event.get("t") != "state":
            break  # never replay an orphaned tool update or decision from a previous turn
    return turns


def _recent_chat_start(chunks):
    """Start at a whole user turn. A long tool call or split JSON line must stay intact."""
    start, turns = 0, 0
    for idx in range(len(chunks) - 1, max(0, len(chunks) - 76), -1):
        if not chunks[idx - 1]["data"].endswith("\n"):
            continue
        count = _turns_from_boundary(chunks[idx]["data"])
        if count:
            start = idx
            turns += count
            if turns >= 10:
                return start
    return start if len(chunks) > 75 else 0


def _trim(term):
    """A running screen keeps its recent history; an ended one keeps only its final screens."""
    limit = OUTPUT_LIMIT if term.get("state") in ("starting", "running") else CLOSED_LIMIT
    output = term.get("output", [])
    if "size" not in term:
        term["size"] = sum(len(c["data"]) for c in output)
    # The size is kept as pieces come and go: counting every piece again for each new one took longer the more there were.
    size, drop = term["size"], 0
    while size > limit and drop < len(output) - 1:
        size -= len(output[drop]["data"])
        term["modes_rest"] = _switch(term.setdefault("modes", {}), output[drop]["data"], term.get("modes_rest", ""))
        drop += 1
    del output[:drop]
    term["size"] = size
    return drop > 0


_THREAD_ID_RE = re.compile(r"^[a-z0-9_-]{1,20}:[a-zA-Z0-9._:-]{4,128}$")


def _thread_id(value):
    if not isinstance(value, str):
        return ""
    clean = value.strip()
    if len(clean) > 160 or not _THREAD_ID_RE.fullmatch(clean):
        return ""
    tool, _, sid = clean.partition(":")
    return tool.lower() + ":" + sid.lower()


def _chain(items):
    if not isinstance(items, list):
        return []
    out = []
    for item in items[:16]:
        if not isinstance(item, dict):
            continue
        tool = item.get("tool")
        if not isinstance(tool, str) or tool not in LABELS:
            continue
        row = {"tool": tool}
        model = item.get("model")
        if isinstance(model, str) and model.strip() and _model.fullmatch(model.strip()):
            row["model"] = model.strip()
        out.append(row)
    return out


def _superseded_set(items):
    out = set()
    if not isinstance(items, list):
        return out
    for raw in items[:400]:
        tid = _thread_id(raw)
        if tid:
            tool, _, sid = tid.partition(":")
            out.add((tool, sid))
    return out


def _single(state):
    """A conversation is listed once among the terminals. A terminal that runs it replaces the ended ones that
    showed it before (both same-tool session and cross-AI handover `thread_id`); of several ended ones the last
    that printed anything stays. Returns whether any went."""
    best = {}
    for term in state["threads"].values():
        if term["state"] == "starting":
            continue
        rank = (term["state"] == "running", term.get("seq", 0) > 0, term["created"])
        keys = []
        if term.get("session"):
            keys.append(("s", term["tool"], term["session"].lower()))
        if term.get("thread_id"):
            keys.append(("t", term["thread_id"].lower()))
        for key in keys:
            if key not in best or rank > best[key][0]:
                best[key] = (rank, term["id"])
    gone = []
    for term in state["threads"].values():
        if term["state"] != "closed":
            continue
        keys = []
        if term.get("session"):
            keys.append(("s", term["tool"], term["session"].lower()))
        if term.get("thread_id"):
            keys.append(("t", term["thread_id"].lower()))
        if any(key in best and best[key][1] != term["id"] for key in keys):
            gone.append(term["id"])
    for key in gone:
        del state["threads"][key]
    return bool(gone)


def _room(state):
    """Ended terminals beyond the number kept go, oldest first."""
    while len(state["threads"]) > MAX_HISTORY:
        closed = [t for t in state["threads"].values() if t["state"] not in ("starting", "running")]
        if not closed:
            break
        del state["threads"][min(closed, key=lambda t: t["created"])["id"]]


# What a terminal is doing, for the lists on the phone:
#   starting  not running yet            busy     the program is working
#   confirm   it asks a yes/no question   idle     it waits for the next message ("done": it worked before)
#   ended     it has ended                failed   it ended with an error code
_ESCAPES = re.compile(r"\x1b\[[0-9;?<=>]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x1f]")
# Questions the tools draw when they need a decision, compared without spaces and in lower case.
_ASKS = ("doyouwantto", "wouldyouliketo", "1.yes", "allowcommand", "yes,proceed", "approve?", "[y/n]", "(y/n)", "[y]yes", "[y]是", "presstoconfirm", "enter确认")
QUIET_SECONDS, ACTIVE_SECONDS = 1.5, 4
# Output that is only the screen being drawn again is not work: what a program prints before it has been given
# anything, the redraw after the phone changed the size of the screen, and the echo of keys without Enter.
REDRAW_SECONDS, ECHO_SECONDS = 3, 1.2


def _asks(term):
    seq = term.get("seq", 0)
    cached = term.get("_asks_cache")
    if cached and cached[0] == seq:
        return cached[1]
    text, size = [], 0
    for chunk in reversed(term.get("output", [])):
        text.append(chunk["data"])
        size += len(chunk["data"])
        if size >= 6000:
            break
    tail = "".join(_ESCAPES.sub("", "".join(reversed(text))).split()).lower()[-900:]
    matched = any(ask in tail for ask in _ASKS)
    term["_asks_cache"] = (seq, matched)
    return matched


def _phase(term, now):
    if term["state"] == "starting":
        return "starting"
    if term["state"] != "running":
        return "failed" if term.get("exit_code") not in (None, 0) else "ended"
    if term.get("form") == "chat":
        # a conversation run through its tool's structured mode says itself how it stands
        return term.get("status") if term.get("status") in ("starting", "busy", "confirm") else "idle"
    # Non-structured PTY whose status evidence went stale (e.g. > 30m silence) decays out of busy/confirm without claiming done.
    if term.get("stale") is True:
        return "idle"
    quiet = now - term.get("out_at", 0)
    # Program Status Protocol (OSC 7501) or OSC 0/2 title reports `confirm` directly when blocked.
    if term.get("status") == "confirm":
        return "confirm"
    # Hooks / OSC 7501 / OSC 0/2 title say whether the tool is working; for others, fresh output means work.
    working = term.get("status") == "busy" if term.get("status") else quiet < ACTIVE_SECONDS
    if quiet >= QUIET_SECONDS and (working or not term.get("status")) and _asks(term):
        return "confirm"
    return "busy" if working else "idle"


def _track(term, now):
    """Keeps the phase of a terminal up to date; returns whether it changed."""
    phase = _phase(term, now)
    if phase == term.get("phase"):
        return False
    if phase == "idle":
        # Intentional stops, session boundaries, and stale decay do not raise an unread completion dot.
        unclean_or_silent = (
            term.get("outcome") == "stopped"
            or term.get("session_boundary") is True
            or term.get("stale") is True
        )
        term["done"] = (not unclean_or_silent) and (term.get("phase") in ("busy", "confirm"))
    else:
        term["done"] = False
    term["phase"], term["phase_at"] = phase, int(now * 1000)
    return True


def _mark_seen(term, at=None):
    """Clears an unread completion when the viewer has seen up to the terminal's latest phase change."""
    phase_at = term.get("phase_at") if type(term.get("phase_at")) is int else 0
    if at is not None and at > 0 and phase_at > at:
        return False
    target = max(phase_at, term.get("created") if type(term.get("created")) is int else 0)
    prev_seen = term.get("seen_at") if type(term.get("seen_at")) is int else 0
    changed = False
    if term.get("done"):
        term["done"] = False
        changed = True
    if target > prev_seen:
        term["seen_at"] = target
        changed = True
    return changed


def _shell(value):
    """The name the computer gives its plain terminal ("PowerShell", "bash"), for titles and buttons."""
    value = "".join(c for c in value if c.isprintable()).strip() if isinstance(value, str) else ""
    return value[:24]


def _session_activity(session):
    """Classify a saved conversation without treating a writer lock as a window.

    The agent can prove an independent CLI owner (``host=cli``), but a shared
    app-server, another remote terminal, or an unknown lock has no visible
    computer window that this app can locate.  Keep those records available for
    history/fork actions while keeping them out of the active count.
    """
    if not session.get("live"):
        return "history"
    # A program holds it and it is not in use now (a desktop app keeps every conversation it has loaded): it is
    # kept apart from what is going on. A computer that does not say takes every held conversation for one in use.
    if session.get("now") is False:
        return "locked"
    # A conversation whose tool tells of it itself is seen at work, whatever program runs it.
    return "active" if session.get("host") == "cli" or session.get("reach") is not None else "locked"


def _public_session(session, terminal=""):
    shown = dict(session)
    shown["activity"] = _session_activity(session)
    shown["terminal"] = terminal
    return shown


UPLOAD_ACTIONS = ("file_upload_start", "file_upload_chunk", "file_upload_finish", "file_upload_cancel")
MANAGE_ACTIONS = ("file_copy", "file_move", "file_mkdir", "file_recycle")
FILE_ACTIONS = ("file_list", "file_read", "file_find") + UPLOAD_ACTIONS + MANAGE_ACTIONS
FILE_SECONDS = 25
WAKE_SECONDS = 85       # a message that is handed to a conversation where it sits idle takes a short run of its tool on the computer
_ROUTE_URL = re.compile(r"^https?://[^/\s]+(?:/c/[a-f0-9]{20})?$")
ROUTE_KINDS = ("lan", "tailscale", "tunnel", "own", "public")


def _routes(items):
    """Direct and fallback routes the computer advertises for multi-route selection."""
    kept, seen = [], set()
    for item in (items if isinstance(items, list) else [])[:12]:
        if not isinstance(item, dict):
            continue
        kind, url = item.get("kind"), item.get("url")
        priority = item.get("priority")
        if kind not in ROUTE_KINDS or not isinstance(url, str) or len(url) > 260 or not _ROUTE_URL.fullmatch(url):
            continue
        if type(priority) is not int or not 0 <= priority <= 1000:
            priority = {"lan": 10, "tailscale": 20, "tunnel": 30, "own": 40, "public": 50}[kind]
        if url in seen:
            continue
        seen.add(url)
        entry = {"kind": kind, "url": url, "priority": priority}
        if item.get("local_auth") is True:
            entry["local_auth"] = True
        kept.append(entry)
        if len(kept) >= 8:
            break
    kept.sort(key=lambda r: (r["priority"], r["url"]))
    return kept


# What the program on the computer is asked about itself: a few of its settings, and the line it is reached by.
COMPUTER_ACTIONS = ("settings_read", "settings_change", "line_switch", "line_take", "line_keep", "routes_read")
# Workspace Git review, diff, commit/push, worktree management and turn checkpoints (agent-windows/GitReview.cs).
GIT_ACTIONS = ("git_status", "git_file_diff", "git_commit", "git_push", "git_worktree_list", "git_worktree_apply", "git_worktree_remove", "git_checkpoint", "git_branches", "git_checkout", "git_checkpoints_list", "git_checkpoint_restore", "project_scripts")
_GIT_REF = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
_GIT_PATH = re.compile(r"^[^\x00-\x1f]{1,260}$")
# What the phone asks about its owner's work on the computer (the computer needs the feature "work"): the numbers of
# it, the questions set to be asked at a time, and one conversation handed over to another.
WORK_ACTIONS = ("stats", "schedules", "schedule_set", "schedule_remove", "handoff", "brief",
                "robots", "robot_set", "robot_remove", "robot_run", "robot_stop", "robot_runs", "chains", "chain_set", "chain_remove",
                "teams", "team_start", "team_stop", "team_resume", "team_remove", "team_archive", "team_say", "team_answer", "team_pick", "team_swap", "team_models")
# What the phone can do to a conversation that a program on the computer has open, where its tool lets it be reached.
REACH = ("say", "answer", "stop")
# What is done to a terminal that runs a conversation through its tool's structured mode (form "chat"; docs/PROTOCOL.md,
# "Chats"): what is said, a stop, an answer to what it asks, ending it. It has no screen to type into or size.
CHAT_TOOLS = ("claude", "codex", "agy", "gemini", "opencode", "cursor", "cline", "kiro", "copilot", "pi", "omp")
# Tools that can participate as collaboration members (chat-capable tools, plus Linux PTY tools when advertised via `<tool>-team`).
TEAM_TOOLS = ("claude", "codex", "agy", "gemini", "opencode", "cursor", "qoder", "cline", "pi", "omp", "kiro", "copilot")
# a tool beyond the first two runs as a conversation only where the computer says it can (ACP / Pi RPC)
CHAT_FEATURES = {
    "agy": "chat-agy",
    "gemini": "chat-gemini",
    "opencode": "chat-opencode",
    "cursor": "chat-cursor",
    "cline": "chat-cline",
    "kiro": "chat-kiro",
    "copilot": "chat-copilot",
    "pi": "chat-pi",
    "omp": "chat-omp",
}
ALLOWED_FEATURES = frozenset(
    (
        "codex-fork", "codex-takeover", "terminal-exit", "files", "file-upload", "file-manage",
        "attachments", "file-attachments", "update", "peek", "organize", "settings", "routes",
        "git", "worktree", "reach", "marks", "delete", "projects", "end", "outbox", "work",
        "chains", "brief", "schedule-days", "robots", "robots-v2", "teams-autonomy", "teams-answer", "codex-desktop-control", "agy-desktop-control",
        "chat", "chat-params", "osc-7501", "teams", "teams-v2", "teams-multi-dir", "teams-auto-dir", "teams-models", "teams-grouped",
        "teams-roster", "teams-effort", "teams-flex-rounds", "teams-panel", "teams-promote", "teams-status", "tidy", "auto-approve",
        "chat-model", "chat-empty", "handover", "reopen", "file-find", "tasks", "tool-policy", "limit-handover", "task-links",
    )
    + tuple(CHAT_FEATURES.values())
    + tuple(tool + "-desktop-open" for tool in DESKTOP_TOOLS)
    + tuple(tool + "-team" for tool in TEAM_TOOLS)
)


def _timing(item, features):
    """When something is done by itself, as the phone gives it: once, daily (on some days of the week) or every so
    many minutes. The fields the computer is given; the others are left empty."""
    kind = item.get("kind")
    if kind not in ("once", "daily", "every"):
        raise RemoteError("重复方式无效")
    if kind == "once" and type(item.get("at")) not in (int, float) or kind == "every" and type(item.get("minutes")) is not int \
            or kind == "daily" and not (isinstance(item.get("time"), str) and re.fullmatch(r"[0-2][0-9]:[0-5][0-9]", item["time"])):
        raise RemoteError("时间无效")
    timing = {"kind": kind, "on": item.get("on") is not False, "at": int(item["at"]) if kind == "once" else 0,
              "minutes": item["minutes"] if kind == "every" else 0, "time": item["time"] if kind == "daily" else ""}
    # a daily one on some days of the week only: 1 Monday to 7 Sunday (a computer without the days asks every day)
    days = item.get("days", [])
    if not isinstance(days, list) or len(days) > 7 or any(type(day) is not int or not 1 <= day <= 7 for day in days) or len(set(days)) != len(days):
        raise RemoteError("星期无效")
    if days and kind == "daily":
        if "schedule-days" not in features:
            raise RemoteError("这台电脑的电脑端不支持按星期提问，请更新电脑端")
        timing["days"] = sorted(days)
    return timing


CHAT_ACTIONS = ("say", "stop", "answer", "close", "rename", "limit")


def _child(raw, tool, features):
    if 'task-links' not in features or not isinstance(raw, dict):
        return None
    task = raw.get('task_id')
    state = raw.get('state')
    if not isinstance(task, str) or not (_TASK_RE.fullmatch(task) or session_id_ok(tool, task)):
        return None
    if state not in ('running', 'queued', 'waiting', 'completed', 'failed', 'cancelled', 'history', 'interrupted'):
        return None
    link = dict(task_id=task, state=state)
    parent = raw.get('parent_tool')
    if isinstance(parent, str) and parent in SESSION_TOOLS_SET and session_id_ok(parent, raw.get('parent_session')):
        link.update(parent_tool=parent, parent_session=raw['parent_session'])
    for field, length in (('title', 80), ('said', 200)):
        if isinstance(raw.get(field), str):
            link[field] = raw[field][:length]
    for field in ('started', 'ended'):
        if type(raw.get(field)) in (float, int) and 0 <= raw[field] < 10**15:
            link[field] = int(raw[field])
    return link


def _limit(item, term, features):
    raw = item.get('limit')
    if ('limit-handover' not in features or not isinstance(raw, dict) or term.get('state') != 'running'
            or not term.get('dir') or term.get('team') or term.get('parent') or term.get('task')
            or raw.get('tool') != term.get('tool') or raw.get('state') not in ('paused', 'waiting', 'switching', 'failed')
            or not isinstance(raw.get('run'), str) or not _terminal.fullmatch(raw['run'])):
        return None
    def name(key):
        value = raw.get(key)
        return value if isinstance(value, str) and value in CHAT_TOOLS else ''
    def number(key, maximum):
        value = raw.get(key)
        return value if type(value) is int and 0 < value <= maximum else 0
    remaining = raw.get('remaining')
    if type(remaining) not in (int, float) or not 0 < remaining <= 100:
        remaining = 0
    return dict(tool=term['tool'], run=raw['run'], state=raw['state'], suggest=name('suggest') if remaining else '', target=name('target'),
                resets=number('resets', 9999999999), remaining=remaining, auto=raw.get('auto') is True,
                error=raw['error'][:120] if isinstance(raw.get('error'), str) else '')


def _limit_choice(payload, term, device):
    limit = term.get('limit') or {}
    choice = payload.get('choice')
    if ('limit-handover' not in device['features'] or limit.get('state') not in ('paused', 'waiting', 'failed')
            or limit.get('run') != payload.get('run') or term.get('status') != 'idle'
            or term.get('team') or term.get('task') or term.get('parent') or not term.get('dir')):
        raise RemoteError('对话已变更，请刷新后重试')
    keys = {'action', 'id', 'terminal', 'choice', 'run'}
    if choice == 'switch':
        keys.update(('tool', 'model', 'effort'))
        tool = payload.get('tool')
        if (not isinstance(tool, str) or tool not in CHAT_TOOLS or tool not in device['tools']
                or tool == term['tool'] and (not payload.get('model') or payload['model'] == term.get('model'))
                or CHAT_FEATURES.get(tool, 'chat') not in device['features']
                or device.get('tool_policy', {}).get(tool, {}).get('mode') == 'off'):
            raise RemoteError('请选择其他可用的 AI')
        for key, pattern in (('model', _model), ('effort', _effort)):
            value = payload.get(key, '')
            if not isinstance(value, str) or value and not pattern.fullmatch(value):
                raise RemoteError('请重新选择模型和思考深度')
    elif choice == 'wait' and not limit.get('resets'):
        raise RemoteError('重置时间未知，请手动继续')
    elif choice not in ('wait', 'cancel') or choice == 'cancel' and limit['state'] != 'waiting':
        raise RemoteError('请选择如何继续')
    if set(payload) - keys:
        raise RemoteError('转交选项无效')
CHAT_DECISIONS = re.compile(r"^(allow|always|deny|choice:[0-9]{1,2})$")
ATTACHMENT_PATH = re.compile(r'^\.remote-ai/attachments/[0-9]{8}-[0-9]{6}-[0-9a-f]{6}(?:\.(?:png|jpg|jpeg|webp|gif)|-[^<>:"/\\|?*\x00-\x1f\x7f-\x9f\u2028\u2029]{1,60}(?<![. ]))$')


def _attachments(payload, features):
    """Checks the reserved screenshot paths before handing a chat request to a computer."""
    if "attachments" not in payload:
        return None
    attachments = payload.get("attachments")
    if not isinstance(attachments, list) or not 1 <= len(attachments) <= 4:
        raise RemoteError("最多添加 4 个附件")
    if any(not isinstance(path, str) or not ATTACHMENT_PATH.fullmatch(path) for path in attachments):
        raise RemoteError("附件无效、过大或已被删除")
    if "attachments" not in features or ("file-attachments" not in features and any(path.rsplit("/", 1)[1][22] == "-" for path in attachments)):
        raise RemoteError("请先更新电脑端")
    return attachments
# Conversation organization is a computer-side queue. The relay validates the
# request and keeps the result only while the held request is waiting.
ORGANIZE_VERBS = ("status", "settings", "list", "count", "start", "retry", "edit")
ORGANIZE_SOURCES = ("off", "tool", "api")
ORGANIZE_TOOLS = ("claude", "codex", "agy")
# By which way the computer does each thing to a conversation that a program there has open (docs/PROTOCOL.md):
# its application's own channel, its tool's hooks, its tool's own way to one that sits idle; ending closes its program.
WAYS = {"say": ("codex-desktop", "agy-desktop", "hook", "wake"), "stop": ("codex-desktop", "agy-desktop", "hook"), "answer": ("hook", "agy-desktop"), "end": ("process",)}
_choice = re.compile(r"choice:(?:0|[1-9][0-9]{0,2})")
# What the owner has said of a conversation, kept by the computer: it stands first in the lists, or is left out of them.
MARKS = ("pinned", "hidden")
ANSWERED = FILE_ACTIONS + ("session_read", "session_say", "session_withdraw", "session_release", "session_stop", "session_answer", "session_mark", "session_delete", "session_end", "session_organize") + COMPUTER_ACTIONS + GIT_ACTIONS + DESKTOP_ACTIONS + tuple("work_" + name for name in WORK_ACTIONS)     # operations whose acknowledgment carries an answer
_ask = re.compile(r"^[a-f0-9]{8,32}$")


def _queued(session):
    """What the phone said to a conversation and it has not taken yet, as the computer keeps it: each message with
    its number, the beginning of its words, and whether it waits or is held since the conversation was told to stop."""
    listed = session.get("queued")
    return [{"id": item["id"], "text": item["text"][:200], "state": item["state"], "at": item["at"] if type(item.get("at")) in (int, float) else 0}
            for item in (listed if isinstance(listed, list) else [])[:20]
            if isinstance(item, dict) and isinstance(item.get("id"), str) and _id.fullmatch(item["id"]) and isinstance(item.get("text"), str) and item.get("state") in ("queued", "paused", "sending")]


def _reached(session):
    """What the computer says of a conversation its tool tells of: what the phone can do, the request it waits on,
    and what it said last. Nothing of it where the tool tells nothing."""
    # the way of each thing, and for what cannot be done the computer's words why: None from a computer that says neither
    ways, why = session.get("ways"), session.get("why")
    told = isinstance(ways, dict) and session.get("live") is True
    ways = {thing: ways[thing] if ways.get(thing) in allowed else "" for thing, allowed in WAYS.items()} if told else None
    why = {thing: text[:200] for thing, text in why.items() if thing in WAYS and isinstance(text, str) and text} if told and isinstance(why, dict) else {} if told else None
    if not isinstance(session.get("reach"), list):
        return {"reach": None, "ask": None, "last": "", "wake": False, "ways": ways and dict(ways, say="", stop="", answer=""), "why": why, "queued": _queued(session)}
    ask = session.get("ask")
    agy = session.get("tool") == "agy" and session.get("transport") == "agy-desktop" and session.get("live") is True
    kind = ask.get("kind") if agy and isinstance(ask, dict) else None
    options = ask.get("options") if isinstance(ask, dict) else None
    ask = {"id": ask["id"], "text": ask["text"][:600]} if (session.get("status") == "confirm" and isinstance(ask, dict) and isinstance(ask.get("id"), str)
                                                              and _ask.fullmatch(ask["id"]) and isinstance(ask.get("text"), str)) else None
    if ask is not None and kind in ("question", "permission", "command", "file", "mcp", "approval"):
        ask["kind"] = kind
    if ask is not None and isinstance(options, list):
        ask["options"] = [{"id": o["id"], "label": o["label"][:40], "detail": o.get("detail", "")[:600]}
                          for o in options[:64 if agy else 4] if isinstance(o, dict) and isinstance(o.get("id"), str)
                          and (o["id"] in ("once", "always") or agy and (o["id"] == "deny" or kind == "question" and _choice.fullmatch(o["id"])))
                          and isinstance(o.get("label"), str) and isinstance(o.get("detail", ""), str)]
    # wake: it sits idle, and a message is handed to it where it is (that takes some seconds), instead of being left for its next stop
    native = session.get("tool") == "codex" and session.get("transport") == "codex-desktop" and session.get("live") is True
    # told to stop through its tool's hooks, before its next step (Claude Code): no turn is named for that
    hook = session.get("transport") == "hook" and session.get("live") is True
    turn = session.get("turn") if isinstance(session.get("turn"), str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session["turn"]) else ""
    reach = [way for way in REACH if way in session["reach"] and (way != "answer" or ask) and (way != "stop" or (native and turn) or hook or agy)]
    return {"reach": reach, "ask": ask, "last": str(session.get("last") or "")[:300],
            "transport": "codex-desktop" if native else "agy-desktop" if agy else "hook" if hook else "", "turn": turn if native else "",
            "wake": session.get("wake") is True and "say" in session["reach"],
            # (a way is said only for what the list above lets through)
            "ways": ways and {thing: way if thing not in REACH or thing in reach else "" for thing, way in ways.items()}, "why": why, "queued": _queued(session)}


def _placed(session):
    """Where a conversation belongs: a project by its name, or, for one that is open in a folder that is no project
    (in a program on the computer, or in a terminal that took it on from there), no project and that folder. None
    for anything else."""
    if not isinstance(session.get("dir"), str):
        return None
    if session["dir"]:
        return {"dir": session["dir"], "folder": ""}
    return {"dir": "", "folder": session["folder"]} if _name(session.get("folder"), 260) else None


def _organize(value):
    """The computer's saved organization metadata, kept separate from its old session title."""
    if not isinstance(value, dict):
        return None
    shown = {}
    for key, limit in (("title", 80), ("original_title", 80), ("manual_title", 80), ("summary", 2000), ("error", 300), ("model", 80)):
        item = value.get(key)
        if isinstance(item, str):
            shown[key] = item.strip()[:limit]
    tags = value.get("tags")
    if isinstance(tags, list):
        shown["tags"] = [tag.strip()[:40] for tag in tags[:16] if isinstance(tag, str) and tag.strip()][:16]
    if type(value.get("follow_up")) is bool:
        shown["follow_up"] = value["follow_up"]
    if value.get("state") in ("pending", "queued", "running", "done", "failed"):
        shown["state"] = value["state"]
    if type(value.get("updated")) is int and value["updated"] >= 0:
        shown["updated"] = value["updated"]
    return shown


class Relay:
    """The terminals of one computer, as a relay knows them: what the computer last reported, the operations on their
    way to it, and each terminal's recent output. A relay for one computer has one of these; a relay for everyone has
    one for each computer's space, and nothing of one is known to another.

    The list of terminals is one small file, `path`. The output of each terminal is a file of its own in the folder
    beside it, one piece per line, and saving adds only the new pieces: with megabytes of history kept, writing all
    of it again every few seconds held up every key and every line for as long as the writing took."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)       # new terminal output or state: waiting stream/overview readers wake
        self._ops_changed = threading.Condition(self._lock)   # new queued operations or RPC answers: pull() and _held() wake
        self._tick = [1]            # counts terminal output/state wake-ups, so a waiter can tell one happened between look and wait
        self._list_rev = [1]        # counts list-level metadata changes only (isolates overview pollers from raw PTY output bursts)
        self._kept = None           # the list of terminals, once it has been read
        self._unsaved = None        # the time of the oldest output not yet written to disk
        self._logged = {}           # terminal -> [seq of the last piece in its file, characters in the file]
        self._pending = _Operations()
        self._env_path = os.path.join(os.path.dirname(os.path.abspath(path)), "environment.json")
        self._device = {"seen": 0, "instance": "", "environment_id": self._load_environment_id(), "enabled": False, "workspaces": [], "tools": [], "projects": [], "candidates": [], "team_cards": [], "routes": [], "auto_archive": 1}
        self._sessions = []         # conversations saved on the computer, as its last report listed them
        self._session_titles = {}   # session id -> title (rebuilt only when self._sessions changes)
        self._last_attached = None  # last attached map pushed to sidebar_feed
        self._screens = {}          # terminal -> (instance, Screen): rebuilt from the kept output when it is missing
        self.command_hub = _rpc_v2.CommandOutputHub()
        self.sidebar_feed = _rpc_v2.SidebarFeed()
        self.review_notes = _rpc_v2.ReviewNotesStore(os.path.join(os.path.dirname(os.path.abspath(path)), "review-notes.json"))
        self.e2ee = _rpc_v2.E2eeRelayBroker()
        self._viewers = 0           # open streams and sockets of readers (SSE, terminal WS, RPC WS)
        self._viewed = 0.0          # the time of a reader's last request, or of its last stream closing
        self._watch_seq = 0         # counts the moments someone began to look after nobody did
        self._pruned_folder = False
        self._overview_cache = None  # (list_rev, tick, seen, online, raw_bytes, gz_bytes)

    def _watching(self, now):
        """Whether a phone, page or console looks now. Called with self._lock held."""
        return self._viewers > 0 or now - self._viewed <= WATCH_SECONDS

    def is_watching(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return self._watching(now)

    def _seen(self, now, change):
        """A reader asked something (change 0), opened a stream (1) or closed one (-1). Called with self._lock held.
        When nobody looked before, the computer's held pull is answered at once, so it reads its lists anew."""
        was = self._watching(now)
        self._viewers = max(0, self._viewers + change)
        self._viewed = now
        if change >= 0 and not was:
            self._watch_seq += 1
            self._wake_ops()

    def note_viewer(self, now=None):
        with self._lock:
            self._seen(time.time() if now is None else now, 0)

    def enter_viewer(self, now=None):
        with self._lock:
            self._seen(time.time() if now is None else now, 1)

    def leave_viewer(self, now=None):
        with self._lock:
            self._seen(time.time() if now is None else now, -1)

    @contextlib.contextmanager
    def viewing(self):
        """Counts a reader's open stream or socket for as long as it lasts."""
        self.enter_viewer()
        try:
            yield
        finally:
            self.leave_viewer()

    def _load_environment_id(self):
        try:
            with open(self._env_path, encoding="utf-8") as stream:
                saved = json.load(stream).get("environment_id", "")
            return saved if isinstance(saved, str) and _terminal.fullmatch(saved) else ""
        except (OSError, ValueError, AttributeError):
            return ""

    def _save_environment_id(self, environment_id):
        try:
            os.makedirs(os.path.dirname(self._env_path), exist_ok=True)
            tmp = self._env_path + ".tmp"
            _write(tmp, json.dumps({"environment_id": environment_id}))
            _replace(tmp, self._env_path)
        except OSError:
            pass

    def discovery(self, now=None):
        """Unauthenticated identity probe for multi-route selection (/.well-known/remote-ai)."""
        now = time.time() if now is None else now
        with self._lock:
            out = {"service": "remote-ai", "environment_id": self._device.get("environment_id", ""),
                   "online": now - self._device["seen"] < 15,
                   "capabilities": ["routes", "ws", "rpc-v2", "sidebar-feed-v2", "command-output-hub", "review-notes", "e2ee-v2"]}
            host_pub = self.e2ee.host_public_key()
            if host_pub:
                out["host_pub_b64"] = host_pub
                out["e2ee_latched"] = self.e2ee.is_latched()
            return out

    def wait_command(self, payload, wait=FILE_SECONDS, now=None):
        """Submits a terminal command and blocks on _ops_changed until acknowledged (eliminates 62-poll HTTP loops)."""
        result = self.command(payload, now=now)
        if result.get("state") != "queued":
            return result
        op_id = result.get("id")
        deadline = time.monotonic() + max(0.5, min(60.0, float(wait)))
        with self._lock:
            while True:
                op = self._pending.get(op_id)
                if op is None:
                    return result
                if op["state"] != "queued":
                    ans = {"id": op["id"], "terminal": op["terminal"], "state": op["state"], "error": op["error"]}
                    if "result" in op:
                        ans["result"] = op["result"]
                    return ans
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"id": op["id"], "terminal": op["terminal"], "state": "queued", "error": ""}
                self._ops_changed.wait(min(remaining, 1.0))

    def review(self, action, payload):
        """Host/relay persisted review notes scoped by (project, worktree)."""
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        if action == "review_notes_list":
            project = str(payload.get("dir") or payload.get("project") or "").strip()
            if not project:
                raise RemoteError("请选择项目")
            return {"notes": self.review_notes.list(project, str(payload.get("worktree") or ""))}
        if action == "review_note_upsert":
            note_payload = payload.get("note") if isinstance(payload.get("note"), dict) else payload
            merged = dict(note_payload)
            if not merged.get("project") and payload.get("dir"):
                merged["project"] = payload["dir"]
            if "worktree" not in merged and payload.get("worktree"):
                merged["worktree"] = payload["worktree"]
            try:
                saved = self.review_notes.upsert(merged)
            except ValueError as exc:
                raise RemoteError(str(exc)) from None
            self.sidebar_feed.update_domain("review", {f"{saved['project']}:{saved['worktree']}": {"updated": int(time.time() * 1000)}})
            return {"note": saved}
        if action == "review_note_mark_sent":
            ids = payload.get("ids")
            if not isinstance(ids, list):
                raise RemoteError("批注编号无效")
            return {"updated": self.review_notes.mark_sent([str(x) for x in ids[:200]])}
        if action == "review_note_delete":
            ids = payload.get("ids")
            if not isinstance(ids, list):
                raise RemoteError("批注编号无效")
            return {"deleted": self.review_notes.delete([str(x) for x in ids[:200]])}
        raise RemoteError("不支持此批注操作")

    def thread_history_window(self, terminal, anchor=None, limit=75, detach=False, strip_command_output=True, before_seq=None):
        """Bounded thread history window with optional detach gap paging and raw command body omission."""
        if not isinstance(terminal, str) or not _terminal.fullmatch(terminal):
            raise RemoteError("终端编号无效")
        cap = max(1, min(200, int(limit)))
        with self._lock:
            state = self._state()
            term = state["threads"].get(terminal)
            if term is None:
                raise RemoteError("没有这个终端")
            raw_chunks = term.get("output") or []
            total = len(raw_chunks)
            after = raw_chunks[-1]["seq"] if total else 0
            gap = None
            if before_seq is not None:
                if type(before_seq) is not int or before_seq < 1:
                    raise RemoteError("历史记录序号无效")
                # Ordinals shift as the retained log is trimmed. Sequence numbers do not.
                lo, end = 0, total
                while lo < end:
                    mid = (lo + end) // 2
                    if raw_chunks[mid]["seq"] < before_seq:
                        lo = mid + 1
                    else:
                        end = mid
                start = max(0, end - cap)
            elif detach and anchor is not None:
                idx = max(0, min(total - 1, int(anchor)))
                start = max(0, idx - cap // 2)
                end = min(total, start + cap)
                if end < total:
                    gap = {"kind": "gap", "id": f"gap:{end}:{total}", "afterOrdinal": end, "beforeOrdinal": total, "omittedCount": total - end}
            else:
                start, end = max(0, total - cap), total
            window = raw_chunks[start:end]
        has_more = start > 0
        items = []
        used_bytes = 0
        max_bytes = 1024 * 1024
        # Under the byte cap keep the chunks adjacent to the caller's cursor.
        for chunk in reversed(window) if before_seq is not None else window:
            data = chunk.get("data", "")
            if strip_command_output and data:
                data = self._strip_heavy_chat_output(data)
            piece = {"seq": chunk.get("seq", 0), "data": data}
            used_bytes += len(data.encode("utf-8"))
            if items and used_bytes > max_bytes:
                has_more = True
                break
            items.append(piece)
        if before_seq is not None:
            items.reverse()
        return {"terminal": terminal, "items": items, "total": total, "after": after, "has_more": has_more, "gap": gap}

    @staticmethod
    def _strip_heavy_chat_output(raw_jsonl):
        lines = []
        changed = False
        for line in raw_jsonl.splitlines():
            s = line.strip()
            if not s or not s.startswith("{"):
                lines.append(line)
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                lines.append(line)
                continue
            if isinstance(ev, dict) and ev.get("t") == "out" and len(str(ev.get("text") or "")) > 512:
                ev = {"t": "out", "id": ev.get("id", ""), "text": "", "output_omitted": True}
                lines.append(json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
                changed = True
            else:
                lines.append(line)
        return ("\n".join(lines) + ("\n" if raw_jsonl.endswith("\n") else "")) if changed else raw_jsonl

    def _mirror_chat_output_to_hub(self, terminal_id, raw_jsonl):
        if not raw_jsonl or "{" not in raw_jsonl:
            return
        for line in raw_jsonl.splitlines():
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("t")
            item_id = ev.get("id")
            if not isinstance(item_id, str) or not item_id:
                continue
            if kind == "out":
                text = ev.get("text")
                if isinstance(text, str) and text:
                    self.command_hub.append(terminal_id, item_id, text)
            elif kind == "done":
                res = ev.get("result")
                self.command_hub.finish(terminal_id, item_id, ok=ev.get("ok") is not False, final_text=res if isinstance(res, str) else None)

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as stream:
                state = json.load(stream)
            if not isinstance(state, dict) or not isinstance(state.get("threads"), dict):
                raise ValueError
        except (OSError, ValueError):
            return {"threads": {}}
        for key, term in state["threads"].items():
            self._logged.pop(key, None)
            if "output" not in term:        # a list from before this arrangement carries the output itself
                chunks, whole = [], True
                try:
                    with open(os.path.join(_folder(self.path), key + ".jsonl"), encoding="utf-8", newline="\n") as stream:
                        for line in stream:
                            try:
                                chunk = json.loads(line)
                                if type(chunk["seq"]) is not int or not isinstance(chunk["data"], str) or (chunks and chunk["seq"] <= chunks[-1]["seq"]):
                                    raise ValueError
                            except (ValueError, KeyError, TypeError):
                                whole = False       # a line cut off by a crash: what came before it is kept
                                break
                            chunks.append({"seq": chunk["seq"], "data": chunk["data"]})
                except OSError:
                    whole = False
                term["output"] = chunks
                if chunks:
                    term["seq"] = max(term.get("seq", 0), chunks[-1]["seq"])
                if whole:
                    self._logged[key] = [chunks[-1]["seq"] if chunks else 0, sum(len(c["data"]) for c in chunks)]
            term["size"] = sum(len(c["data"]) for c in term["output"])
        return state

    def _save(self, state):
        folder = _folder(self.path)
        os.makedirs(folder, exist_ok=True)
        for key, term in state["threads"].items():
            output, kept, file = term.get("output", []), self._logged.get(key), os.path.join(folder, key + ".jsonl")
            last = output[-1]["seq"] if output else 0
            # Added to while the file continues where the kept output goes on; written again when it does not, and when
            # the file has grown to twice what is still kept.
            if kept and kept[0] <= last and (not output or output[0]["seq"] <= kept[0] + 1) and kept[1] <= 2 * term.get("size", 0) + 100_000:
                start = len(output)
                while start > 0 and output[start - 1]["seq"] > kept[0]:
                    start -= 1
                if start < len(output):
                    _write(file, _lines(output[start:]), "a")
                    kept[0], kept[1] = last, kept[1] + sum(len(c["data"]) for c in output[start:])
            elif not kept or kept != [last, term.get("size", 0)]:
                _write(file + ".tmp", _lines(output))
                _replace(file + ".tmp", file)
                self._logged[key] = [last, sum(len(c["data"]) for c in output)]
        _write(self.path + ".tmp", _COMPACT_ENCODER({"threads": {key: {k: v for k, v in term.items() if k not in ("output", "_asks_cache")} for key, term in state["threads"].items()}}))
        _replace(self.path + ".tmp", self.path)
        orphan_logged = [k for k in self._logged if k not in state["threads"]]
        if not self._pruned_folder or orphan_logged:
            self._pruned_folder = True
            for k in orphan_logged:
                self._logged.pop(k, None)
            for name in os.listdir(folder):
                if name.endswith(".jsonl") and name[:-6] not in state["threads"]:
                    self._logged.pop(name[:-6], None)
                    try:
                        os.remove(os.path.join(folder, name))
                    except OSError:
                        pass

    def _state(self):
        if self._kept is None:
            state = self._load()
            changed = False
            # Starts awaiting delivery are in memory. Never replay them after a server restart.
            for term in state["threads"].values():
                if term.get("state") == "starting" and not any(
                        op["terminal"] == term["id"]
                        for op in self._pending.queued.values()):
                    term.update(state="closed", error="中转服务重启前的启动未完成，请重新打开终端")
                    changed = True
                changed = _trim(term) or changed
            changed = _single(state) or changed
            self._kept = state
            if changed:
                self._save(state)
        return self._kept

    def _view(self, now):
        return {**self._device, "online": now - self._device["seen"] < 25}

    def _adopt(self, state, item, instance):
        """A terminal the computer has and this relay does not know: the computer was using another relay when it was
        started, or this relay lost its list. The computer says what it is, and it is listed here as it was there. An
        ended one is taken only where it would be kept: not beside a terminal of the same conversation, and not when
        the list is full of newer ones."""
        key, tool, folder, created, session = item.get("id"), item.get("tool"), item.get("dir"), item.get("created"), item.get("session")
        # a terminal belongs to a project, or runs in a folder that is none and says which
        apart = item.get("folder") if folder == "" and _name(item.get("folder"), 260) else ""
        if not isinstance(key, str) or not _terminal.fullmatch(key) or tool not in LABELS or not (_name(folder, 60) or apart) \
                or type(created) is not int or created <= 0 or item.get("state") not in ("running", "closed"):
            return None
        session = session if isinstance(session, str) and session_id_ok(tool, session) else ""
        threads = state["threads"]
        if item["state"] == "closed":
            if session and any(t["tool"] == tool and t.get("session") == session for t in threads.values()):
                return None
            closed = [t["created"] for t in threads.values() if t["state"] == "closed"]
            if len(threads) >= MAX_HISTORY and not any(at < created for at in closed):
                return None
        named = _name(item.get("title"), 60)
        if item.get("form") == "chat" and tool not in CHAT_TOOLS:
            return None
        term = {"id": key, "tool": tool, "dir": folder, "folder": apart, "title": item["title"].strip() if named else self._device.get("shell") or LABELS[tool] if tool == "shell" else LABELS[tool],
                "session": session, "status": "", "created": created, "state": item["state"], "error": "", "seq": 0, "output": [], "size": 0, "cols": 80, "rows": 24,
                "instance": instance, "previous": "", "history": False, "touched": True}
        tid_val = _thread_id(item.get("thread_id"))
        if tid_val:
            term["thread_id"] = tid_val
        chain_val = _chain(item.get("chain"))
        if chain_val:
            term["chain"] = chain_val
        if named:
            term["renamed"] = True
        if item.get("form") == "chat":
            term["form"] = "chat"
        threads[key] = term
        _room(state)
        return threads.get(key)

    def _said(self, term):
        """One line of what a terminal's program last said or did, for the lists. The screen is brought up to date only
        when someone looks, so a terminal nobody watches costs nothing."""
        if term.get("form") == "chat":
            return term.get("said", "")
        output = term.get("output") or []
        if not output:
            return ""
        kept = self._screens.get(term["id"])
        if not kept or kept[0] != term.get("instance") or kept[1].seq > term["seq"] or kept[1].seq < output[0]["seq"] - 1:
            kept = self._screens[term["id"]] = (term.get("instance"), _screen.Screen(term.get("cols", 80), term.get("rows", 24)))
            size, start = 0, len(output)
            while start > 0 and size < 200_000:         # the last screens are enough to draw the present one
                start -= 1
                size += len(output[start]["data"])
            kept[1].seq = output[start]["seq"] - 1
        view = kept[1]
        if view.seq < term["seq"]:
            start, size = len(output), 0
            while start > 0 and output[start - 1]["seq"] > view.seq and size < 200_000:
                start -= 1
                size += len(output[start]["data"])
            if start > 0 and output[start - 1]["seq"] > view.seq:      # nobody looked for a long time: again from the last screens
                view = _screen.Screen(term.get("cols", 80), term.get("rows", 24))
                self._screens[term["id"]] = (term.get("instance"), view)
        view.resize(term.get("cols", 80), term.get("rows", 24))
        if view.seq < term["seq"]:
            for chunk in output[start:]:
                view.feed(chunk["data"])
            view.seq = term["seq"]
            view.text = view.said()
        return view.text

    def _question(self, term):
        """The question a terminal's program is waiting on, as the last lines of its screen: enough to answer it from
        the list without opening the terminal, and never answered without having been shown."""
        if term.get("form") == "chat":
            return [line[:160] for line in term.get("asking", "").split("\n") if line.strip()][:14]
        self._said(term)                         # brings the kept screen up to date
        kept = self._screens.get(term["id"])
        if not kept:
            return []
        lines = [line[:160] for line in kept[1].lines()]
        while lines and not lines[-1].strip():
            lines.pop()
        lines = lines[-14:]
        while lines and not lines[0].strip():
            lines.pop(0)
        return lines

    def _reopened(self, state, payload, tool, folder, chat):
        """Find the original terminal for a view switch, an in-place chat model change, or a cold process restart."""
        if "reopen" not in self._device.get("features", []):
            raise RemoteError("电脑端版本不支持切换视图，请更新电脑端")
        restart = payload.get("restart") is True
        replacing = payload.get("replace_empty") is True and "chat-empty" in self._device.get("features", [])
        tune = "model" in payload and (replacing or "chat-model" in self._device.get("features", []))
        allowed = {"id", "action", "tool", "dir", "form", "reopen"}
        if replacing and tune and not restart and folder:
            allowed.add("replace_empty")
        if restart:
            allowed.add("restart")
        if tune:
            allowed.update(("model", "effort", "mode"))
        valid_tools = SESSION_TOOLS if restart else (CHAT_TOOLS if tune else ("claude", "codex"))
        if set(payload) - allowed or tool not in valid_tools:
            raise RemoteError("重启对话的选项无效" if restart else "切换视图的选项无效")
        source = state["threads"].get(payload["reopen"]) if isinstance(payload["reopen"], str) else None
        if not source or source["state"] not in ("starting", "running") or (not replacing and source["tool"] != tool) or source["dir"] != folder:
            raise RemoteError("原对话已结束，请刷新后重试")
        if replacing and (source.get("empty") is not True or source.get("parent") or source.get("task")):
            raise RemoteError("原对话已变更，请刷新后重试")
        if any(one["payload"].get("replace_empty") and one["payload"].get("reopen") == source["id"]
               for one in self._pending.queued.values()):
            raise RemoteError("正在切换，请稍后重试")
        if restart:
            if (source.get("form") == "chat") != chat:
                raise RemoteError("重启对话需保持原有显示方式")
            if source.get("phase") in ("busy", "confirm", "starting") or source.get("status") in ("busy", "confirm"):
                raise RemoteError("对话正在执行或等待确认，请等这一轮结束或先停止")
            if source.get("team"):
                raise RemoteError("协作任务中的对话请在协作页重启成员")
            return source
        blocked = ("busy", "confirm") if replacing else ("busy", "confirm", "starting")
        if tune and (not chat or source.get("form") != "chat" or source.get("phase") in blocked or source.get("status") in blocked):
            raise RemoteError("请等对话空闲后再切换模型")
        if not tune and (source.get("form") == "chat") == chat:
            raise RemoteError("这段对话已经是这种视图")
        if not tune and not source.get("session"):
            raise RemoteError(f"{LABELS[tool]} 还没有给这段对话编号，发一条消息后再切换")
        if source.get("team"):
            raise RemoteError("协作任务中的对话不能切换视图")
        return source

    def _handed(self, state, payload, tool, folder, chat):
        """Validate an in-place AI switch (`from` + `from_tool`) on a project chat."""
        if "handover" not in self._device.get("features", []):
            raise RemoteError("电脑端版本不支持同对话换 AI，请更新电脑端")
        allowed = {"id", "action", "tool", "dir", "form", "from", "from_tool", "text", "model", "effort", "mode"}
        if not chat or not folder or set(payload) - allowed:
            raise RemoteError("换 AI 的选项无效")
        if not _words(payload.get("text")):
            raise RemoteError("请写下要交给它的话")
        from_tool, from_id = payload.get("from_tool"), payload.get("from")
        if not isinstance(from_tool, str) or not isinstance(from_id, str) or not session_id_ok(from_tool, from_id):
            raise RemoteError("换 AI 的选项无效")
        saved = next((s for s in self._sessions if s["id"].lower() == from_id.lower() and s["tool"] == from_tool and s["dir"] == folder), None)
        running = next((t for t in state["threads"].values()
                        if t["state"] in ("starting", "running") and t["tool"] == from_tool
                        and t["dir"] == folder and (t.get("session") or "").lower() == from_id.lower()), None)
        if not saved and running and running.get("form") == "chat" and running.get("empty") is False:
            saved = dict(running, id=from_id)
        if not saved:
            raise RemoteError("电脑上没有找到原来的对话，请刷新后重试")
        if saved.get("team"):
            raise RemoteError("协作任务中的对话请在协作里换 AI")
        if running:
            if running.get("team"):
                raise RemoteError("协作任务中的对话请在协作里换 AI")
            if running.get("status") in ("busy", "confirm") or running.get("phase") in ("busy", "confirm"):
                raise RemoteError("对话正在执行或等待确认，请等这一轮结束或先停止")
        return saved, running

    def _public(self, term, session_titles=None):
        shown = {k: v for k, v in term.items() if k not in ("output", "instance", "size", "out_at", "touched", "calm_until", "modes", "modes_rest", "asking", "_asks_cache", "handed_from")}
        shown["team"] = term.get("team", "")
        # Until the owner names a terminal, it carries the name of the conversation it has open.
        if not term.get("renamed"):
            sid = term.get("session")
            if session_titles is not None:
                shown["title"] = session_titles.get(sid, term["title"])
            else:
                shown["title"] = next((s["title"] for s in self._sessions if s["id"] == sid), term["title"])
            if shown["title"].startswith(("【子任务结果】", "【子任务提问】", "【派工方补充】")):
                shown["title"] = term["title"]
        return shown

    def _expire(self, now):
        for op in [o for o in self._pending.queued.values() if now - o["at"] > OP_SECONDS]:
            op.update(state="error", error="桌面操作结果未知，请先检查电脑上的应用" if op["payload"]["action"] in DESKTOP_ACTIONS else "电脑未及时接收，操作没有执行，请重试")
            del self._pending.queued[op["id"]]
            term = self._kept["threads"].get(op["terminal"]) if self._kept else None
            if term and op["payload"].get("replace_empty"):
                op["error"] = "切换结果尚未确认，请刷新查看"
                op["result"] = {"unconfirmed": True}
                # Keep only the starting record for a late ack, outside the visible list and slot count.
                op["expired_target"] = self._kept["threads"].pop(op["terminal"])
                self._save(self._kept)
                self._wake()
                self._wake_ops()
                continue
            if term:
                term["error"] = op["error"]
                if op["payload"]["action"] == "start":
                    term["state"] = "closed"
                    _trim(term)
                self._save(self._kept)
        while self._pending and now - next(iter(self._pending.values()))["at"] > 600:
            self._pending.queued.pop(self._pending.popitem(last=False)[0], None)

    def overview(self, terminal="", after=0, now=None, wait=0, rev=0):
        """The list, or one terminal's output after `after`. With `wait`, an answer that has nothing new is held back
        until there is output or state changed, at most that many seconds. When `rev` matches the current list revision,
        an unchanged overview returns a tiny sentinel instead of resending full lists."""
        self.note_viewer(now)
        deadline = time.monotonic() + min(max(wait, 0), 25)
        first = None
        while True:
            if not terminal and rev > 0:
                with self._lock:
                    current_rev = self._list_rev[0]
                    online = (time.time() if now is None else now) - self._device["seen"] < 15
                if current_rev == rev:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return {"unchanged": True, "rev": current_rev, "online": online}
                    self._wait_list(current_rev, remaining)
                    continue
            result = self._overview(terminal, after, time.time() if now is None else now)
            if not terminal:
                return result
            if deadline <= time.monotonic():
                result.pop("tick", None)
                return result
            mark = (result["terminal"], result["device"])
            first = mark if first is None else first
            remaining = deadline - time.monotonic()
            tick = result.pop("tick")
            if result["chunks"] or result["reset"] or mark != first or remaining <= 0:
                return result
            self._wait(tick, remaining)

    def _wait(self, seen, seconds):
        """Sleeps until the next terminal output/state wake-up, unless one already happened after the caller looked."""
        with self._changed:
            if self._tick[0] == seen:
                self._changed.wait(min(seconds, 5))

    def _wait_list(self, seen, seconds):
        """Sleeps until list-level metadata changes, ignoring raw PTY output bursts on individual terminals."""
        with self._changed:
            if self._list_rev[0] == seen:
                self._changed.wait(min(seconds, 5))

    def _wake(self, list_changed=True):
        self._tick[0] += 1
        if list_changed:
            self._list_rev[0] += 1
        self._changed.notify_all()

    def _wake_ops(self):
        self._ops_changed.notify_all()

    def stream(self, terminal, after=0, seconds=55, beat=15, recent_turns=False):
        """Yields a terminal's output as it arrives, for about `seconds`; the reader then asks again from where it is.
        A line without output goes out when the terminal's state changes, and every `beat` seconds so that the reader
        and anything between it and the relay can tell the response is alive."""
        deadline = time.monotonic() + seconds
        sent, last = None, time.monotonic()
        while True:
            result = self._overview(terminal, after, time.time(), recent_turns)
            tick = result.pop("tick")
            mark = (result["terminal"], result["device"])
            now = time.monotonic()
            if result["chunks"] or result["reset"] or mark != sent or now - last >= beat:
                sent, last, after = mark, now, result["after"]
                yield result
                if result["chunks"] and after < result["terminal"]["seq"]:
                    continue        # more is waiting: no pause between the pieces
            if now >= deadline:
                return
            self._wait(tick, min(deadline - now, beat - (now - last)) + 0.01)

    def overview_encoded(self, wait=0, rev=0, want_gzip=False, now=None):
        """Returns pre-encoded (bytes, is_gzipped) for the list overview (`GET /api/terminal` without `terminal`).
        Reuses a per-Relay single-entry cache keyed by `(list_rev, tick, seen, online)` so repeated viewer polls
        on unchanged state avoid rebuilding dicts, JSON serialization and gzip compression."""
        self.note_viewer(now)
        deadline = time.monotonic() + min(max(wait, 0), 25)
        while True:
            ts = time.time() if now is None else now
            if rev > 0:
                with self._lock:
                    current_rev = self._list_rev[0]
                    online = ts - self._device["seen"] < 15
                if current_rev == rev:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return _COMPACT_ENCODER({"unchanged": True, "rev": current_rev, "online": online}).encode("utf-8"), False
                    self._wait_list(current_rev, remaining)
                    continue
            with self._lock:
                self._expire(ts)
                state = self._state()
                key = (self._list_rev[0], self._tick[0], self._device["seen"], ts - self._device["seen"] < 25)
                cached = self._overview_cache
                if cached is not None and cached[0] == key:
                    raw, gz = cached[1], cached[2]
                    if want_gzip and gz is not None:
                        return gz, True
                    return raw, False
                payload = self._build_list_overview_locked(state, ts)
            raw = _COMPACT_ENCODER(payload).encode("utf-8")
            gz = gzip.compress(raw, 3, mtime=0) if len(raw) > 2048 else None
            with self._lock:
                self._overview_cache = (key, raw, gz)
            if want_gzip and gz is not None:
                return gz, True
            return raw, False

    def _build_list_overview_locked(self, state, now):
        attached = {t.get("session"): t["id"] for t in state["threads"].values() if t["state"] in ("starting", "running")}
        session_titles = self._session_titles
        for gone in [key for key in self._screens if key not in state["threads"]]:
            del self._screens[gone]
        return {"rev": self._list_rev[0], "device": self._view(now), "terminals": sorted(
            [dict(self._public(t, session_titles), said=self._said(t) if t["state"] == "running" else "",
                  asks=self._question(t) if t["state"] == "running" and t.get("phase") == "confirm" else [])
             for t in state["threads"].values()], key=lambda t: -t["created"]),
            "sessions": [_public_session(s, attached.get(s["id"], "")) for s in self._sessions]}

    def _overview(self, terminal, after, now, recent_turns=False):
        with self._lock:
            self._expire(now)
            state = self._state()
            if not terminal:
                return self._build_list_overview_locked(state, now)
            term = state["threads"].get(terminal)
            if not term:
                raise RemoteError("终端已不存在")
            chunks = term.get("output", [])
            reset = bool(chunks and (after < chunks[0]["seq"] - 1 or after > term.get("seq", 0)))
            start, lead = len(chunks), ""
            if chunks and (reset or after == 0):
                # A reader that has nothing: it may be given the last of the output only, and is told so.
                if recent_turns and term.get("form") == "chat" and term.get("phase") != "confirm":
                    start = _recent_chat_start(chunks)
                else:
                    start, lead = _resume(term, chunks)
                reset = reset or start > 0
            else:
                # A reader is nearly always at the end: the new pieces are found from there, not by going through all of them.
                while start > 0 and chunks[start - 1]["seq"] > after:
                    start -= 1
            # Bound each mobile reply, without skipping the remaining output.
            out, length = [], 0
            for at in range(start, len(chunks)):
                out.append(dict(chunks[at]))
                length += len(chunks[at]["data"])
                if length >= 180_000:
                    break
            if lead and out:
                out[0]["data"] = lead + out[0]["data"]
            device = {"online": now - self._device["seen"] < 15, "enabled": self._device["enabled"], "shell": self._device.get("shell", "")}
            if term.get("limit"):
                device["tool_policy"] = self._device.get("tool_policy", {})
            return {"device": device, "terminal": self._public(term), "chunks": out, "reset": reset,
                    "after": out[-1]["seq"] if out else term.get("seq", 0), "tick": self._tick[0],
                    **({"first_seq": chunks[0]["seq"]} if recent_turns and chunks else {})}

    def command(self, payload, now=None):
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, action = payload.get("id"), payload.get("action")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        with self._lock:
            self._expire(now)
            old = self._pending.get(op_id)
            if old:
                if old.get("asked", old["payload"]) != payload:
                    raise RemoteError("操作编号已被其它操作使用")
                return {k: old[k] for k in ("id", "terminal", "state", "error", "result") if k in old}
            state = self._state()
            if action == "seen":
                if set(payload) - {"id", "action", "terminal", "terminals", "at"}:
                    raise RemoteError("已读标记参数无效")
                at = payload.get("at")
                if at is not None and (type(at) is not int or at < 0):
                    raise RemoteError("已读时间戳无效")
                ids = []
                if "terminal" in payload:
                    one = payload.get("terminal")
                    if not isinstance(one, str) or not _terminal.fullmatch(one):
                        raise RemoteError("终端编号无效")
                    ids.append(one)
                if "terminals" in payload:
                    many = payload.get("terminals")
                    if not isinstance(many, list) or len(many) > 200 or any(not isinstance(x, str) or not _terminal.fullmatch(x) for x in many):
                        raise RemoteError("终端列表无效")
                    ids.extend(many)
                if not ids:
                    raise RemoteError("请指定要标为已读的终端")
                changed = False
                for tid in dict.fromkeys(ids):
                    term = state["threads"].get(tid)
                    if term and _mark_seen(term, at):
                        changed = True
                if changed:
                    self._wake()
                    self._save(state)
                return {"id": op_id, "terminal": ids[0] if len(ids) == 1 else "", "state": "done", "error": ""}
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            terminal, asked = payload.get("terminal", ""), None
            if action == UPDATE_ACTION:
                terminal = ""
                if "update" not in self._device.get("features", []):
                    raise RemoteError("电脑端版本不支持从手机更新，请先在电脑上更新一次")
            elif action in DESKTOP_ACTIONS:
                terminal = ""
                if payload.get("tool") not in DESKTOP_TOOLS or payload["tool"] + "-desktop-open" not in self._device.get("features", []):
                    raise RemoteError("这台电脑暂不支持此桌面应用入口")
                if payload.get("dir") not in self._device["workspaces"]:
                    raise RemoteError("电脑没有报告这个项目")
                draft = payload.get("draft", "")
                limit = 8000 if payload["tool"] == "agy" else 1000
                if not isinstance(draft, str) or len(draft.encode("utf-16-le", errors="surrogatepass")) > 2 * limit or any(ord(c) < 32 and c not in "\n\r\t" for c in draft):
                    raise RemoteError(f"草稿需在 {limit} 字以内，且不能含控制字符")
                if set(payload) - {"id", "action", "tool", "dir", "draft"}:
                    raise RemoteError("桌面操作参数无效")
            elif action in PROJECT_ACTIONS:
                # The computer keeps the list of project folders and checks the folder itself; this only refuses malformed requests.
                terminal = ""
                if action == "project_add":
                    if not _name(payload.get("path"), 240) or payload.get("create", False) not in (True, False) or not (payload.get("name", "") == "" or _name(payload.get("name"))):
                        raise RemoteError("文件夹路径或名称无效")
                else:
                    project = next((x for x in self._device["projects"] if x["name"] == payload.get("name")), None)
                    if not project:
                        raise RemoteError("没有这个项目")
                    # one that stands in the computer's own settings is changed there, unless the computer says that
                    # it changes those from the phone too (`projects`)
                    if project["fixed"] and "projects" not in self._device.get("features", []):
                        raise RemoteError("这个项目写在电脑的配置文件里，请在电脑上修改")
                    if action == "project_rename" and not _name(payload.get("to")):
                        raise RemoteError("名称需为 1 至 40 字")
            elif action == "start":
                tool, folder = payload.get("tool"), payload.get("dir")
                # A terminal is started in a project. Only one that goes on with a conversation that is open in a
                # folder that is no project runs there instead (`dir` is then empty): which folder is what the
                # computer said of that conversation, never what the viewer says.
                apart, where, called = folder == "", "", ""
                policy = self._device.get("tool_policy", {}).get(tool, {}) if isinstance(tool, str) else {}
                if policy.get("mode") == "off":
                    raise RemoteError("该工具已停用，请先在设置中启用")
                if policy.get("state") == "missing":
                    raise RemoteError("该工具未安装，请先在电脑上安装")
                if tool not in self._device["tools"] or not (apart or folder in self._device["workspaces"]):
                    raise RemoteError("电脑没有报告这个工具或目录")
                previous = payload.get("previous", "")
                if previous and (not isinstance(previous, str) or not _id.fullmatch(previous)):
                    raise RemoteError("历史对话编号无效")
                if any(type(payload.get(k, False)) is not bool for k in ("history", "takeover", "fork", "worktree")):
                    raise RemoteError("历史选项无效")
                if payload.get("worktree", False):
                    if apart or "worktree" not in self._device.get("features", []):
                        raise RemoteError("电脑端暂不支持在此处创建独立 Worktree")
                    for ref_key in ("branch", "base_branch"):
                        ref = payload.get(ref_key, "")
                        if ref and (not isinstance(ref, str) or not _GIT_REF.fullmatch(ref.strip()) or ".." in ref or ref.startswith("-") or ref.startswith("/")):
                            raise RemoteError("分支名称无效")
                chat = payload.get("form", "") == "chat"
                if payload.get("form", "") not in ("", "chat") or "text" in payload and not chat:
                    raise RemoteError("终端选项无效")
                if "model" in payload:
                    raw_model = payload.get("model")
                    if not isinstance(raw_model, str) or (raw_model.strip() and not _model.fullmatch(raw_model.strip())):
                        raise RemoteError("模型名称无效")
                if "effort" in payload:
                    raw_effort = payload.get("effort")
                    if not isinstance(raw_effort, str) or (raw_effort.strip() and not _effort.fullmatch(raw_effort.strip().lower())):
                        raise RemoteError("思考深度无效")
                if "mode" in payload and payload.get("mode") not in ("", "full", "edit", "read"):
                    raise RemoteError("权限模式无效")
                if chat:
                    features = self._device.get("features", [])
                    if tool not in CHAT_TOOLS or "chat" not in features or CHAT_FEATURES.get(tool, "chat") not in features:
                        raise RemoteError("电脑端版本不支持这种对话，请更新电脑端")
                    if payload.get("history") or payload.get("fork"):
                        raise RemoteError("对话选项无效")
                    if "text" in payload and _words(payload["text"]) is None:
                        raise RemoteError("内容为空、超过 8000 字或含有控制字符")
                # Reuse the source session and workspace on both view switches and chat model changes.
                source = self._reopened(state, payload, tool, folder, chat) if "reopen" in payload else None
                handed, handed_src = self._handed(state, payload, tool, folder, chat) if ("from" in payload or "from_tool" in payload) else (None, None)
                replacing = "replace_empty" in payload
                if replacing and not source:
                    raise RemoteError("换 AI 的选项无效")
                session = source["session"] if source and not replacing else payload.get("session", "")
                if tool == "agy" and (payload.get("history") or (payload.get("takeover") and not session)):
                    raise RemoteError("请在项目中选择具体的 Antigravity 对话，或新建终端")
                if payload.get("history") and not session and not previous:
                    raise RemoteError("请在项目中选择具体的历史对话；新建终端不会打开 resume 选择器")
                saved = None
                fork = payload.get("fork", False)
                if fork and (tool != "codex" or not session or payload.get("takeover") or "codex-fork" not in self._device.get("features", [])):
                    raise RemoteError("电脑端不支持这个副本选项，请更新电脑后台")
                if source:
                    where, called = source.get("folder", ""), "" if replacing else self._public(source)["title"]
                elif handed:
                    where, called = handed.get("folder", ""), self._public(handed_src)["title"] if handed_src else handed["title"]
                elif session:
                    saved = next((s for s in self._sessions if s["id"] == session and s["tool"] == tool and s["dir"] == folder), None)                     if isinstance(session, str) and session_id_ok(tool, session) else None
                    if not saved:
                        raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
                    if saved.get("live") and not fork and not payload.get("takeover"):
                        raise RemoteError("原对话仍被占用，请选择接管原对话，先结束原终端")
                    if not fork and any(t.get("session") == session and t["state"] in ("starting", "running") for t in state["threads"].values()):
                        raise RemoteError("这个对话已经在手机终端里打开")
                    where, called = saved["folder"], saved["title"]
                elif apart:
                    # going on from a terminal that ran in such a folder: the folder is that terminal's
                    earlier = state["threads"].get(previous) if previous else None
                    where = earlier.get("folder", "") if earlier and earlier["tool"] == tool and earlier["dir"] == "" else ""
                    called = self._public(earlier)["title"] if where else ""
                if apart and not where:
                    raise RemoteError("电脑没有报告这个工具或目录")
                if apart:
                    asked, payload = payload, dict(payload, folder=where)       # what the viewer sent is kept, to know the same request again
                # (the terminal a reopened or handed-over conversation leaves is ended by the computer before the new one starts)
                if sum(t["state"] in ("starting", "running") for t in state["threads"].values()) - (1 if (source or handed_src) else 0) >= MAX_TERMINALS:
                    raise RemoteError(f"最多同时运行 {MAX_TERMINALS} 个终端，请先结束一个")
                terminal = uuid.uuid4().hex
                if chat and not called and payload.get("text"):
                    # a new conversation is called by what it was first told, until its tool names it
                    called = " ".join(_words(payload["text"]).split())[:40]
                given = source or payload
                if source and "model" in payload:
                    given = dict(source, model=payload["model"], effort=payload.get("effort", ""), mode=payload.get("mode") or source.get("mode"))
                term = {"id": terminal, "tool": tool, "dir": folder, "folder": where,
                        # one outside every project is called what its conversation is: the computer lists that conversation only while it is open
                        "title": (called[:60] if (apart or chat or source) and called else self._device.get("shell") or LABELS[tool] if tool == "shell" else LABELS[tool]) + (" · 副本" if fork else ""), "session": "" if fork else session, "status": "",
                        "model": (given.get("model") or "").strip() if isinstance(given.get("model"), str) else "",
                        "effort": (given.get("effort") or "").strip().lower() if isinstance(given.get("effort"), str) else "",
                        "mode": given.get("mode") if given.get("mode") in ("full", "edit", "read") else "",
                        "created": int(now * 1000), "state": "starting", "error": "", "seq": 0, "output": [], "size": 0, "cols": 80, "rows": 24,
                        "instance": self._device["instance"], "previous": previous, "history": bool(payload.get("history")), "touched": False}
                if chat:
                    term.update(form="chat", touched=True)
                if source and source.get("renamed"):
                    term.update(title=source["title"], renamed=True)
                elif handed_src and handed_src.get("renamed"):
                    term.update(title=handed_src["title"], renamed=True)
                if source and not replacing:
                    if source.get("thread_id"):
                        term["thread_id"] = source["thread_id"]
                    if source.get("chain"):
                        term["chain"] = copy.deepcopy(source["chain"])
                if handed:
                    term["handed_from"] = [handed["tool"], handed["id"].lower()]
                    term["thread_id"] = handed.get("thread_id") or f"{handed['tool']}:{handed['id'].lower()}"
                    if handed.get("chain"):
                        term["chain"] = copy.deepcopy(handed["chain"])
                state["threads"][terminal] = term
                _room(state)
            else:
                term = state["threads"].get(terminal) if isinstance(terminal, str) else None
                if not term:
                    raise RemoteError("终端已不存在")
                if action == "rename":
                    title = payload.get("title")
                    if not isinstance(title, str) or not title.strip() or len(title) > 60 or any(ord(c) < 32 for c in title):
                        raise RemoteError("名称需为 1 至 60 字")
                    term.update(title=title.strip(), renamed=True)
                    self._wake()
                    self._save(state)
                    return {"id": op_id, "terminal": terminal, "state": "done", "error": ""}
                if term["state"] != "running":
                    raise RemoteError("终端已结束或尚未启动")
                if "if_empty" in payload and (action != "close" or payload["if_empty"] is not True
                        or term.get("form") != "chat" or term.get("empty") is not True or term.get("status") != "idle"
                        or term.get("team") or term.get("parent") or term.get("task")):
                    raise RemoteError("原对话已变更，请刷新后重试")
                if term.get("form") == "chat":
                    if action not in CHAT_ACTIONS:
                        raise RemoteError("这段对话不支持此操作")
                    if action == "limit":
                        _limit_choice(payload, term, self._device)
                    elif action == "say":
                        attachments = _attachments(payload, self._device.get("features", []))
                        text = _words(payload.get("text"), allow_empty=bool(attachments))
                        if text is None:
                            raise RemoteError("内容为空、超过 8000 字或含有控制字符")
                        if _mark_seen(term):
                            self._wake()
                        asked, payload = payload, {"id": op_id, "action": "say", "terminal": terminal, "text": text}
                        if attachments is not None:
                            payload["attachments"] = attachments
                    elif action == "stop":
                        limit = term.get("limit") or {}
                        if limit.get("state") == "switching":
                            if payload.get("run", limit["run"]) != limit["run"]:
                                raise RemoteError("转交已变更，请刷新后重试")
                            payload = dict(action="stop", terminal=terminal, id=op_id, run=limit["run"])
                        elif "run" in payload or term.get("phase") not in ("busy", "confirm"):
                            raise RemoteError("它现在没有在执行")
                    elif action == "answer":
                        if not isinstance(payload.get("ask"), str) or not _ask.fullmatch(payload["ask"]) or not isinstance(payload.get("decision"), str) or not CHAT_DECISIONS.fullmatch(payload["decision"]):
                            raise RemoteError("回答无效")
                        payload = {"id": op_id, "action": "answer", "terminal": terminal, "ask": payload["ask"], "decision": payload["decision"]}
                elif action == "say":
                    # A message, as typed into the box of the terminal's page and sent: the text, then Enter. It comes
                    # from where the terminal is not on the screen, so the relay puts it the way the program takes
                    # pasted text, which it knows from what the program printed; the computer is given plain input.
                    text = _words(payload.get("text"))
                    if text is None:
                        raise RemoteError("内容为空、超过 8000 字或含有控制字符")
                    # Enter answers "yes" to a question the program waits on: that is answered where the question is read.
                    if term.get("phase") == "confirm":
                        raise RemoteError("这个终端正在等待确认，请先回答它的问题")
                    data = ("\x1b[200~%s\x1b[201~" % text if _brackets(term) else " ".join(text.split("\n"))) + "\r"
                    asked, payload, action = payload, {"id": op_id, "action": "input", "terminal": terminal, "data": data}, "input"
                if action == "input":
                    data = payload.get("data")
                    if not isinstance(data, str) or not data or len(data) > 16000:
                        raise RemoteError("输入为空或超过 16000 字")
                    term["touched"] = True
                    if _mark_seen(term):
                        self._wake()
                    if "\r" not in data and "\n" not in data:
                        term["calm_until"] = max(term.get("calm_until", 0), now + ECHO_SECONDS)
                elif action == "resize":
                    if any(type(payload.get(k)) is not int for k in ("cols", "rows")) or not (20 <= payload["cols"] <= 240 and 6 <= payload["rows"] <= 100):
                        raise RemoteError("终端尺寸无效")
                    term["calm_until"] = max(term.get("calm_until", 0), now + REDRAW_SECONDS)
                elif action not in ("close", "say", "stop", "answer", "limit") or term.get("form") != "chat" and action != "close":
                    raise RemoteError("不支持此操作")
            op = {"id": op_id, "terminal": terminal, "state": "queued", "error": "", "at": now, "payload": copy.deepcopy(payload)}
            if asked is not None:
                op["asked"] = asked         # what the viewer sent, to know the same request again
            self._pending[op_id] = self._pending.queued[op_id] = op
            self._wake_ops()
            if action == "start":
                self._wake()
                self._save(state)
            return {k: op[k] for k in ("id", "terminal", "state", "error")}

    def files(self, payload, now=None, wait=FILE_SECONDS):
        """What a project folder holds, or a piece of one of its files. The computer reads it; the relay passes the
        question on and holds the request until the answer is there. Nothing of it is written anywhere, and the answer
        is handed over once."""
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, action, folder, where = payload.get("id"), payload.get("action"), payload.get("dir"), payload.get("path", "")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if action not in FILE_ACTIONS:
            raise RemoteError("不支持此操作")
        if not isinstance(where, str) or len(where) > 1000 or any(ord(c) < 32 for c in where):
            raise RemoteError("路径无效")
        if type(payload.get("offset", 0)) is not int or payload.get("offset", 0) < 0:
            raise RemoteError("位置无效")
        question = {"id": op_id, "action": action, "dir": folder, "path": where, "offset": payload.get("offset", 0)}
        if action in MANAGE_ACTIONS:
            if action in ("file_copy", "file_move"):
                question["to"] = payload.get("to")
            for path in (where, question.get("to", where)):
                if (not isinstance(path, str) or len(path) > 1000 or "\\" in path or ":" in path
                        or any(ord(c) < 32 for c in path) or any(p in ("", ".", "..") for p in path.split("/"))):
                    raise RemoteError("请选择项目内的文件或文件夹")
            if action == "file_recycle":
                if payload.get("confirmed") is not True:
                    raise RemoteError("请先确认删除")
                question["confirmed"] = True
        if action in UPLOAD_ACTIONS:
            upload = payload.get("upload")
            if not isinstance(upload, str) or not re.fullmatch(r"[a-f0-9]{32}", upload):
                raise RemoteError("上传编号无效")
            question["upload"] = upload
            if action == "file_upload_start":
                size = payload.get("size")
                if type(size) is not int or not 0 <= size <= 300 * 1024 * 1024:
                    raise RemoteError("单个文件上传上限为 300 MB")
                question["size"] = size
            if action == "file_upload_chunk":
                data = payload.get("data")
                if not isinstance(data, str) or not 0 < len(data) <= 983040:
                    raise RemoteError("上传分块大小无效")
                try:
                    base64.b64decode(data, validate=True)
                except (ValueError, binascii.Error):
                    raise RemoteError("上传内容无效")
                question["data"] = data
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            if "files" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持查看文件，请更新电脑端")
            if action == "file_find" and "file-find" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持按文件名查找，请更新电脑端")
            if action in UPLOAD_ACTIONS and "file-upload" not in self._device.get("features", []):
                raise RemoteError("这台电脑暂不支持上传文件，请更新 Windows 电脑端")
            if action in MANAGE_ACTIONS and "file-manage" not in self._device.get("features", []):
                raise RemoteError("这台电脑暂不支持文件管理，请更新 Windows 电脑端")
            if folder not in self._device["workspaces"]:
                raise RemoteError("没有这个项目")
            return self._held(question, now, wait)

    def _held(self, question, now, wait):
        """Passes a question on to the computer and waits for its answer. Called with self._lock held."""
        op_id = question["id"]
        op = {"id": op_id, "terminal": "", "state": "queued", "error": "", "at": now, "payload": question}
        self._pending[op_id] = self._pending.queued[op_id] = op
        self._wake_ops()
        deadline = time.monotonic() + wait
        while op["state"] == "queued":
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._ops_changed.wait(min(remaining, 5))
        self._pending.queued.pop(op_id, None)
        self._pending.pop(op_id, None)           # asked once, answered once: nothing of the answer stays here
        if op["state"] == "queued":
            op["state"] = "error"
            raise RemoteError("电脑没有及时回应，请重试")
        if op["error"]:
            raise RemoteError(op["error"])
        return op.get("result") or {}

    def conversation(self, payload, now=None, wait=FILE_SECONDS):
        """A conversation saved on the computer. Without an action: the last things said in it, so that it can be
        looked at before anything is done to the program that has it open; the computer reads it, and nothing of it
        is written here. With one ("say", "answer"): a message for it, or the answer to what it asks, where a program
        has it open and its tool lets it be reached. The program is not taken from the computer by either."""
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, session, action = payload.get("id"), payload.get("session"), payload.get("action", "read")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if not isinstance(session, str) or not any(session_id_ok(tool, session) for tool in SESSION_TOOLS):
            raise RemoteError("对话编号无效")
        more = {}
        if action == "say":
            if not isinstance(payload.get("text"), str) or not 0 < len(payload["text"].strip()) <= 8000:
                raise RemoteError("消息需为 1 至 8000 字")
            more = {"text": payload["text"]}
        elif action == "stop":
            # the application's channel stops the one turn that is named; a tool's hooks stop what it is at
            if payload.get("transport") == "codex-desktop":
                if not isinstance(payload.get("turn"), str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", payload["turn"]):
                    raise RemoteError("执行轮次无效，请刷新后重试")
                more = {"turn": payload["turn"]}
        elif action == "answer":
            if not isinstance(payload.get("ask"), str) or not _ask.fullmatch(payload["ask"]) or type(payload.get("allow")) is not bool:
                raise RemoteError("回答无效")
            more = {"ask": payload["ask"], "allow": payload["allow"]}
            if "scope" in payload:
                if payload["scope"] not in ("once", "always") or (payload["scope"] == "always" and not payload["allow"]):
                    raise RemoteError("授权范围无效")
                more["scope"] = payload["scope"]
        elif action == "mark":
            more = {mark: payload[mark] for mark in MARKS if mark in payload}
            if not more or any(type(value) is not bool for value in more.values()):
                raise RemoteError("标记无效")
        elif action == "withdraw":
            # one message that still waits for the conversation, by its number, is taken back
            if not isinstance(payload.get("message"), str) or not _id.fullmatch(payload["message"]):
                raise RemoteError("消息编号无效")
            more = {"message": payload["message"]}
        elif action in ("delete", "end", "release"):
            pass
        elif action == "read":
            # a page that follows a conversation says what it has: the computer answers {"same": true} to that
            if isinstance(payload.get("since"), str) and _stamp.fullmatch(payload["since"]):
                more = {"since": payload["since"]}
        else:
            raise RemoteError("不支持此操作")
        transport = payload.get("transport")
        if "receipt" in payload and type(payload["receipt"]) is not bool:
            raise RemoteError("回执查询无效")
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            needed, without = {"read": ("peek", "电脑端版本不支持查看对话内容，请更新电脑端"), "mark": ("marks", "电脑端版本不支持置顶和隐藏对话，请更新电脑端"),
                               "delete": ("delete", "电脑端版本不支持删除对话，请更新电脑端"), "end": ("end", "电脑端版本不支持在手机上结束电脑上的对话，请更新电脑端"),
                               "withdraw": ("outbox", "电脑端版本不支持撤回消息，请更新电脑端"), "release": ("outbox", "电脑端版本不支持继续发送暂停的消息，请更新电脑端")}.get(
                action, ("reach", "电脑端版本不支持在手机上处理电脑上的对话，请更新电脑端"))
            if needed not in self._device.get("features", []):
                raise RemoteError(without)
            saved = next((s for s in self._sessions if s["id"] == session), None)
            if not saved:
                raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
            if saved.get("transport") == "agy-desktop" and action in ("say", "stop", "answer"):
                if transport not in (None, "agy-desktop"):
                    raise RemoteError("原应用连接已变化，请刷新后重试")
                transport = "agy-desktop"
            native = (transport == "codex-desktop" and action in ("say", "stop")
                      or transport == "agy-desktop" and action in ("say", "stop", "answer"))
            if (transport == "agy-desktop" or payload.get("receipt") is True) and not native:
                raise RemoteError("此操作没有可用的桌面回执")
            if action == "stop" and not native and transport != "hook":
                raise RemoteError("此对话没有可用的停止接口")
            if native:
                more.update(transport=transport, receipt=payload.get("receipt") is True)
                if saved["tool"] + "-desktop" != transport or transport + "-control" not in self._device.get("features", []):
                    raise RemoteError("电脑端没有可用的原应用控制接口")
                if not more["receipt"] and saved.get("transport") != transport:
                    raise RemoteError("原应用连接已变化，请刷新后重试")
            if "choice" in payload:
                choice = payload["choice"]
                if (action != "answer" or transport != "agy-desktop" or not isinstance(choice, str)
                        or not (_choice.fullmatch(choice) or choice == "deny")
                        or (choice == "deny") == more["allow"] or more.get("scope", "once") != "once"):
                    raise RemoteError("回答选项无效")
                more["choice"] = choice
            if action == "delete":
                # A saved conversation is put away by the computer (nothing is destroyed: its tool's archive, or the
                # recycle bin). Not one a program has open, nor one a terminal here runs. It leaves the list at once.
                if saved.get("live") or not saved["dir"] or any(t.get("session") == session and t["state"] in ("starting", "running") for t in self._state()["threads"].values()):
                    raise RemoteError("这段对话正开着，请先结束它再删除")
                answer = self._held({"id": op_id, "action": "session_delete", "session": session, "tool": saved["tool"], "dir": saved["dir"]}, now, wait)
                self._sessions[:] = [s for s in self._sessions if s["id"] != session]
                return answer
            if action == "end":
                # The computer ends the program that has the conversation there: it stops at once and is open no more.
                # Only one that a program has open; the list says so with the computer's next report.
                if not saved.get("live"):
                    raise RemoteError("这段对话没有开着")
                return self._held({"id": op_id, "action": "session_end", "session": session, "tool": saved["tool"], "dir": saved["dir"]}, now, wait)
            if action in ("withdraw", "release"):
                # The computer keeps what waits, and decides: only what it listed for this conversation is asked for.
                waiting = saved.get("queued") or []
                if action == "withdraw" and not any(item["id"] == more["message"] for item in waiting):
                    raise RemoteError("这条消息已经交给对话，或已撤回")
                if action == "release" and not any(item["state"] == "paused" for item in waiting):
                    raise RemoteError("没有暂停的消息")
                answer = self._held({"id": op_id, "action": "session_" + action, "session": session, "tool": saved["tool"], "dir": saved["dir"], **more}, now, wait)
                # (the list here says so at once, and again with the computer's next report)
                saved["queued"] = [dict(item, state="queued") if action == "release" else item for item in waiting if action == "release" or item["id"] != more["message"]]
                return answer
            if action == "mark":
                # the computer keeps it; the list here says so at once, and again with the computer's next report
                answer = self._held({"id": op_id, "action": "session_mark", "session": session, "tool": saved["tool"], "dir": saved["dir"], **more}, now, wait)
                saved.update(more)
                return answer
            if action != "read":
                if not (native and more["receipt"]) and action not in (saved.get("reach") or []):
                    raise RemoteError("这个确认请求已经处理过了，或只能在电脑上回答" if action == "answer" else "这段对话现在没有在执行，请刷新后重试" if action == "stop" else "这段对话现在不能从手机发消息，请刷新后重试")
                if action == "stop" and not native and saved.get("transport") != "hook":
                    raise RemoteError("这段对话的停止方式已变化，请刷新后重试")
                if action == "answer" and not more.get("receipt"):
                    ask = saved.get("ask") or {}
                    if ask.get("id") != more["ask"]:
                        raise RemoteError("这个确认请求已经处理过了")
                    if transport == "agy-desktop":
                        options = {o["id"] for o in ask.get("options", [])}
                        selected = more.get("choice") or (more.get("scope", "once") if more["allow"] else "deny")
                        if selected not in options and not (selected == "deny" and ask.get("kind") == "question"):
                            raise RemoteError("回答选项已变化，请刷新后重试")
                if action == "say" and saved.get("wake") and wait == FILE_SECONDS:
                    wait = WAKE_SECONDS
            return self._held({"id": op_id, "action": "session_" + action, "session": session, "tool": saved["tool"], "dir": saved["dir"], **more}, now, wait)

    def organize(self, payload, now=None, wait=FILE_SECONDS):
        """Passes a conversation organization request to the computer.

        The computer owns the catalog, queue, model selection and generated metadata.
        The relay only validates the target and bounded paging/settings fields.
        """
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, verb = payload.get("id"), payload.get("verb")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if verb not in ORGANIZE_VERBS:
            raise RemoteError("整理操作无效")
        question = {"id": op_id, "action": "session_organize", "verb": verb}
        has_tool, has_session = "tool" in payload, "session" in payload
        if has_tool != has_session:
            raise RemoteError("对话标识无效")
        if has_tool:
            tool, session = payload.get("tool"), payload.get("session")
            if tool not in ORGANIZE_TOOLS or not isinstance(session, str) or not session_id_ok(tool, session):
                raise RemoteError("对话标识无效")
            question.update(tool=tool, session=session)
        if verb == "settings":
            if "model" in payload:
                model = payload.get("model")
                if not isinstance(model, str) or not _model.fullmatch(model):
                    raise RemoteError("模型名称无效")
                question["model"] = model
            if "auto" in payload:
                if type(payload.get("auto")) is not bool:
                    raise RemoteError("自动整理设置无效")
                question["auto"] = payload["auto"]
            if "auto_follow_up" in payload:
                if type(payload.get("auto_follow_up")) is not bool:
                    raise RemoteError("自动待跟进设置无效")
                question["auto_follow_up"] = payload["auto_follow_up"]
            if "source" in payload:
                if payload["source"] not in ORGANIZE_SOURCES:
                    raise RemoteError("整理来源无效")
                question["source"] = payload["source"]
            if "source_tool" in payload:
                if payload["source_tool"] not in ORGANIZE_TOOLS:
                    raise RemoteError("整理工具无效")
                question["source_tool"] = payload["source_tool"]
            if "api_url" in payload:
                url = payload["api_url"]
                if not isinstance(url, str) or len(url) > 300 or (url and not re.fullmatch(r"https?://[^\s?#]+", url.strip())):
                    raise RemoteError("API 地址无效")
                question["api_url"] = url.strip()
            if "api_key" in payload:
                key = payload["api_key"]
                if not isinstance(key, str) or len(key) > 400 or any(c.isspace() or ord(c) < 32 for c in key.strip()):
                    raise RemoteError("API 密钥格式无效")
                question["api_key"] = key.strip()
        elif verb == "list":
            offset, limit = payload.get("offset", 0), payload.get("limit", 50)
            if type(offset) is not int or offset < 0:
                raise RemoteError("分页位置无效")
            if type(limit) is not int or not 1 <= limit <= 120:
                raise RemoteError("分页大小无效")
            question.update(offset=offset, limit=limit)
        elif verb == "count":
            if has_tool or payload.get("scope") != "all":
                raise RemoteError("整理范围无效")
            question["scope"] = "all"
        elif verb in ("start", "retry"):
            scope = payload.get("scope", "")
            if scope not in ("", "all") or (not has_tool and scope != "all"):
                raise RemoteError("整理范围无效")
            if scope:
                question["scope"] = scope
        elif verb == "edit":
            scope = payload.get("scope", "")
            if scope == "all":
                if has_tool or "title" in payload or payload.get("follow_up") is not False:
                    raise RemoteError("批量清除待跟进参数无效")
                question.update(scope="all", follow_up=False)
            else:
                if scope or not has_tool or ("title" not in payload and "follow_up" not in payload):
                    raise RemoteError("请选择对话，并填写名称或设置待跟进标记")
                if "title" in payload:
                    title = payload["title"]
                    if not isinstance(title, str) or not title.strip() or len(title) > 80 or any(ord(c) < 32 for c in title):
                        raise RemoteError("整理名称无效")
                    question["title"] = title.strip()
                if "follow_up" in payload:
                    if type(payload["follow_up"]) is not bool:
                        raise RemoteError("待跟进标记无效")
                    question["follow_up"] = payload["follow_up"]
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远程已关闭，请等待电脑上线后重试")
            if "organize" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持对话整理，请更新电脑端")
            answer = self._held(question, now, wait)
            if verb == "edit" and question.get("scope") == "all":
                for saved in self._sessions:
                    if isinstance(saved.get("organize"), dict):
                        saved["organize"]["follow_up"] = False
            elif verb == "edit" and isinstance(answer.get("item"), dict):
                saved = next((item for item in self._sessions if item["id"] == question.get("session") and item["tool"] == question.get("tool")), None)
                organized = _organize(answer["item"])
                if saved is not None and organized is not None:
                    saved["organize"] = organized
            return answer

    def git(self, payload, now=None, wait=FILE_SECONDS):
        """Workspace Git status, on-demand per-file diff, commit/push, worktree management and checkpoints."""
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, action, folder = payload.get("id"), payload.get("action"), payload.get("dir", "")
        if action in ("review_notes_list", "review_note_upsert", "review_note_mark_sent", "review_note_delete"):
            return self.review(action, payload)
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if action not in GIT_ACTIONS:
            raise RemoteError("不支持此 Git 操作")
        if not isinstance(folder, str) or not folder:
            raise RemoteError("请选择项目")
        question = {"id": op_id, "action": action, "dir": folder}
        wt = payload.get("worktree", "")
        if wt:
            if not isinstance(wt, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", wt) or ".." in wt:
                raise RemoteError("工作区标识无效")
            question["worktree"] = wt
        if action == "git_file_diff":
            path = payload.get("path", "")
            if not isinstance(path, str) or not _GIT_PATH.fullmatch(path) or ".." in path.replace("\\", "/").split("/") or path.startswith(("/", "\\")):
                raise RemoteError("文件路径无效")
            scope = payload.get("scope", "working")
            if scope not in ("working", "staged", "base", "turn"):
                raise RemoteError("差异范围无效")
            question.update(path=path, scope=scope)
            base = payload.get("base", "")
            if base:
                if not isinstance(base, str) or not _GIT_REF.fullmatch(base) or ".." in base or base.startswith("-"):
                    raise RemoteError("基线引用无效")
                question["base"] = base
        elif action == "git_commit":
            message = _words(payload.get("message"), most=2000)
            if message is None:
                raise RemoteError("请输入有效的提交说明")
            question["message"] = message
            files = payload.get("files")
            if files is not None:
                if not isinstance(files, list) or len(files) > 200 or any(not isinstance(p, str) or not _GIT_PATH.fullmatch(p) or ".." in p.replace("\\", "/").split("/") or p.startswith(("/", "\\")) for p in files):
                    raise RemoteError("提交文件列表无效")
                question["files"] = files
        elif action == "git_push":
            if payload.get("set_upstream") is True:
                question["set_upstream"] = True
        elif action in ("git_worktree_apply", "git_worktree_remove"):
            if not wt:
                raise RemoteError("请指定要操作的 Worktree")
            if payload.get("remove_after") is True:
                question["remove_after"] = True
        elif action == "git_checkpoint":
            label = payload.get("label", "")
            if label and (not isinstance(label, str) or len(label) > 80 or any(ord(c) < 32 for c in label)):
                raise RemoteError("快照说明无效")
            if label:
                question["label"] = label
        elif action == "git_checkout":
            branch = payload.get("branch", "")
            if not isinstance(branch, str) or not _GIT_REF.fullmatch(branch) or ".." in branch or branch.startswith("-"):
                raise RemoteError("分支名称无效")
            question["branch"] = branch
            if payload.get("create") is True:
                question["create"] = True
        elif action == "git_checkpoint_restore":
            ref = payload.get("ref", "")
            if not isinstance(ref, str) or not re.fullmatch(r"refs/remote-ai/checkpoints/[A-Za-z0-9._/-]{1,80}", ref) or ".." in ref:
                raise RemoteError("快照引用无效")
            question["ref"] = ref
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            if "git" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持 Git 审阅操作，请更新电脑端")
            if folder not in self._device["workspaces"]:
                raise RemoteError("没有这个项目")
            return self._held(question, now, wait)

    def computer(self, payload, now=None, wait=FILE_SECONDS):
        """A question to the program on the computer about itself: its settings, and the line the phone reaches it
        by. The program answers and decides; the relay checks the shape of the question, passes it on, holds the
        request until the answer is there and keeps nothing of it."""
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, action = payload.get("id"), payload.get("action")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if action not in COMPUTER_ACTIONS:
            raise RemoteError("不支持此操作")
        question = {"id": op_id, "action": action}
        if action == "settings_change":
            name, value = payload.get("name"), payload.get("value")
            if not isinstance(name, str) or not _word.fullmatch(name) or not (type(value) is bool or isinstance(value, str) and _word.fullmatch(value)):
                raise RemoteError("设置无效")
            if name.startswith("tool_") and (name[5:] not in SESSION_TOOLS or value not in ("auto", "manual", "off")):
                raise RemoteError("请选择工具和使用方式")
            question.update(name=name, value=value)
        elif action == "line_switch":
            if not isinstance(payload.get("to"), str) or not _word.fullmatch(payload["to"]):
                raise RemoteError("线路无效")
            question["to"] = payload["to"]
        elif action == "line_keep":
            if not isinstance(payload.get("key"), str) or not _id.fullmatch(payload["key"]):
                raise RemoteError("线路无效")
            question["key"] = payload["key"]
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            features = self._device.get("features", [])
            if question.get("name") == "limit_auto" and ("limit-handover" not in features or type(question.get("value")) is not bool):
                raise RemoteError("请更新电脑端后再设置自动转交")
            if question.get("name") == "auto_approve" and ("auto-approve" not in features or type(question.get("value")) is not bool):
                raise RemoteError("请更新电脑端后再设置自动同意")
            if question.get("name") == "auto_archive":
                if "tidy" not in features:
                    raise RemoteError("请更新电脑端后再设置自动归档天数")
                if question.get("value") not in ("0", "1", "3", "7"):
                    raise RemoteError("自动归档天数只能是 0、1、3 或 7")
            policy_request = action == "settings_read" or question.get("name", "").startswith("tool_") or question.get("name") in ("limit_auto", "auto_approve", "auto_archive")
            if "settings" not in features and not (policy_request and "tool-policy" in features):
                raise RemoteError("电脑端版本不支持在手机上设置，请更新电脑端")
            return self._held(question, now, wait)

    def _team_runs(self):
        """Tools on this computer eligible to join a collaboration task."""
        features = self._device.get("features", [])
        runs = [t for t in CHAT_TOOLS if t in self._device["tools"] and "chat" in features and CHAT_FEATURES.get(t, "chat") in features]
        runs += [t for t in self._device.get("tools", []) if t in TEAM_TOOLS and t not in runs and t + "-team" in features]
        return runs

    def _robot(self, item):
        """A robot as the phone sets it: who does what in which project, and when (called with the lock held)."""
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _id.fullmatch(item["id"]):
            raise RemoteError("自动任务无效")
        features = self._device.get("features", [])
        chats = [t for t in CHAT_TOOLS if t in self._device["tools"] and "chat" in features and CHAT_FEATURES.get(t, "chat") in features]
        name, text, crew = item.get("name"), item.get("text"), item.get("crew", [])
        model, effort = item.get("model", ""), item.get("effort", "")
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 40 or "\0" in name:
            raise RemoteError("名称需为 1 至 40 字")
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 4000 or "\0" in text:
            raise RemoteError("要做的事需为 1 至 4000 字")
        auto = _auto_dir(item, features, robot=True)
        # Only the computer knows whether this id already has a saved selection.
        explicit = "dir" in item or "dirs" in item
        dirs = _project_dirs(item, self._device["workspaces"]) if explicit and not auto else []
        if len(dirs) > 1 and ("robots-v2" not in features or "teams-multi-dir" not in features):
            raise RemoteError("电脑端版本不支持多项目自动任务，请更新电脑端")
        if item.get("tool") not in chats:
            raise RemoteError("这台电脑不能让这个工具执行自动任务")
        if not isinstance(crew, list) or len(crew) > len(CHAT_TOOLS) or any(not isinstance(t, str) or t not in chats for t in crew) or len(set(crew)) != len(crew):
            raise RemoteError("可指挥的 AI 无效")
        if not isinstance(model, str) or model.strip() and not _model.fullmatch(model.strip()):
            raise RemoteError("模型名称无效")
        if not isinstance(effort, str) or effort.strip() and not _effort.fullmatch(effort.strip().lower()):
            raise RemoteError("思考深度无效")
        if (model.strip() or effort.strip()) and "teams-models" not in features:
            raise RemoteError("这台电脑的电脑端不支持为自动任务选择模型")
        flags = {key: item.get(key) is True for key in ("read", "quiet", "keep")}
        check, failover = item.get("check", ""), item.get("failover", True)
        if not isinstance(check, str) or len(check) > 400 or "\0" in check:
            raise RemoteError("预检命令需为 400 字以内的文本")
        if type(failover) is not bool:
            raise RemoteError("额度自动换 AI 选项无效")
        check = check.strip()
        if flags["read"] and check:
            raise RemoteError("只读自动任务不能设置预检命令")
        if flags["read"] and crew:
            raise RemoteError("只读的自动任务不能指挥其他 AI")
        autonomy = _autonomy(item)
        if (check or not failover or autonomy != "auto") and "robots-v2" not in features:
            raise RemoteError("电脑端版本不支持自动任务的预检、换人或自治设置，请更新电脑端")
        for key, value in (("check", check), ("failover", failover), ("autonomy", autonomy)):
            if key in item:
                flags[key] = value
        # Omission lets the computer preserve the stored scope on an edit from an older client.
        if auto:
            flags.update(auto_dir=True, dir="", dirs=[])
        elif explicit:
            flags["dir"] = dirs[0]
        if not auto and ("auto_dir" in item or explicit and "teams-auto-dir" in features):
            flags["auto_dir"] = False
        if "dirs" in item:
            flags["dirs"] = dirs
        return dict(_timing(item, features), id=item["id"], name=name.strip(), text=text.strip(), tool=item["tool"],
                    model=model.strip(), effort=effort.strip().lower(), crew=crew, **flags)

    def work(self, payload, now=None, wait=FILE_SECONDS):
        """The owner's work on the computer: its numbers by day ("stats"), the questions set to be asked at a time
        ("schedules", "schedule_set", "schedule_remove"), the robots that work by themselves at theirs ("robots",
        "robot_set", "robot_run", …), a conversation handed over to another ("handoff"), and what such
        a hand-over says ("brief"), to be read first or to begin a new conversation with.
        The computer keeps and does all of it; the relay checks the question, passes it on and keeps nothing."""
        now = time.time() if now is None else now
        self.note_viewer(now)
        if not isinstance(payload, dict):
            raise RemoteError("请求格式无效")
        op_id, action = payload.get("id"), payload.get("action")
        if not isinstance(op_id, str) or not _id.fullmatch(op_id):
            raise RemoteError("操作编号无效")
        if action not in WORK_ACTIONS:
            raise RemoteError("不支持此操作")
        question = {"id": op_id, "action": "work_" + action}
        with self._changed:
            self._expire(now)
            if op_id in self._pending:
                raise RemoteError("操作编号已被其它操作使用")
            if not self._view(now)["online"] or not self._device["enabled"]:
                raise RemoteError("电脑未连接或远控已关闭，请等待电脑上线后重试")
            if "work" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持这项功能，请更新电脑端")
            # (passing on when a conversation stops needs its tool's own word that it has: a computer says whether it has that)
            if action.startswith("chain") and "chains" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端不支持接力")
            if action.startswith("robot") and "robots" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端不支持自动任务，请更新电脑端")
            if action == "brief" and "brief" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端不支持交给新对话，请更新电脑端")
            if action.startswith("team") and action != "team_answer" and "teams" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端不支持协作任务，请更新电脑端")
            if action == "team_answer" and "teams-answer" not in self._device.get("features", []):
                raise RemoteError("电脑端版本不支持直接回答子任务，请更新电脑端")
            if action in ("team_say", "team_pick", "team_swap") and "teams-v2" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端版本较旧，不支持此协作操作，请更新电脑端")
            if action == "team_models" and "teams-models" not in self._device.get("features", []):
                raise RemoteError("这台电脑的电脑端版本较旧，不支持为协作成员选择模型，请更新电脑端")
            listed = {s["id"]: s for s in self._sessions}
            # (a conversation in one of the phone's own terminals is open too: the computer types into that terminal)
            typed = {t.get("session") for t in self._state()["threads"].values() if t["state"] == "running" and t.get("session")}
            if action == "stats":
                days = payload.get("days", 14)
                if type(days) is not int or not 1 <= days <= 90:
                    raise RemoteError("天数无效")
                question["days"] = days
            elif action == "schedule_set":
                item = payload.get("item")
                if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _id.fullmatch(item["id"]):
                    raise RemoteError("定时提问无效")
                of = listed.get(item.get("session"))
                if not of:
                    raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
                text = item.get("text")
                if not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
                    raise RemoteError("要问的话需为 1 至 2000 字")
                # (the tool is the one the computer listed the conversation with, whatever the phone says)
                question["item"] = dict(_timing(item, self._device.get("features", [])), id=item["id"], session=of["id"], tool=of["tool"], text=text)
            elif action == "schedule_remove":
                if not isinstance(payload.get("schedule"), str) or not _id.fullmatch(payload["schedule"]):
                    raise RemoteError("定时提问无效")
                question["schedule"] = payload["schedule"]
            elif action == "robot_set":
                question["item"] = self._robot(payload.get("item"))
            elif action in ("robot_remove", "robot_run", "robot_stop", "robot_runs"):
                if not isinstance(payload.get("robot"), str) or not _id.fullmatch(payload["robot"]):
                    raise RemoteError("自动任务无效")
                question["robot"] = payload["robot"]
                if action == "robot_run" and wait == FILE_SECONDS:
                    wait = 40  # allow a 30-second precheck and the agent's reply
            elif action == "chain_set":
                # when the first has stopped, what it said last goes to the second, with these words
                item = payload.get("item")
                if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _id.fullmatch(item["id"]):
                    raise RemoteError("接力无效")
                first, then, text, rounds = listed.get(item.get("from")), listed.get(item.get("to")), item.get("text"), item.get("rounds")
                if not first or not then:
                    raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
                if first["id"] == then["id"]:
                    raise RemoteError("不能接力给同一段对话")
                if not isinstance(text, str) or not 0 < len(text.strip()) <= 1000:
                    raise RemoteError("要说的话需为 1 至 1000 字")
                if type(rounds) is not int or not 1 <= rounds <= 10:
                    raise RemoteError("次数需在 1 到 10 之间")
                question["item"] = {"id": item["id"], "from": first["id"], "from_tool": first["tool"], "to": then["id"], "to_tool": then["tool"], "text": text, "rounds": rounds}
            elif action == "team_start":
                # several AIs at one piece of work (agent-windows/Teams.cs): each member a conversation the computer runs
                item = payload.get("item")
                if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _id.fullmatch(item["id"]):
                    raise RemoteError("协作任务无效")
                mode, goal, tools, rounds = item.get("mode"), item.get("goal"), item.get("tools"), item.get("rounds", 3)
                if mode not in ("review", "lead", "compare", "panel"):
                    raise RemoteError("协作方式无效")
                auto = _auto_dir(item, self._device.get("features", []))
                dirs = [] if auto else _project_dirs(item, self._device["workspaces"])
                if len(dirs) > 1 and mode != "lead":
                    raise RemoteError("只有分工协作支持多个项目")
                if len(dirs) > 1 and "teams-multi-dir" not in self._device.get("features", []):
                    raise RemoteError("电脑端版本不支持多项目协作，请更新电脑端")
                if not isinstance(goal, str) or not 0 < len(goal.strip()) <= 4000 or "\0" in goal:
                    raise RemoteError("目标需为 1 至 4000 字")
                features = self._device.get("features", [])
                runs = self._team_runs()
                roster = None
                auto_roster = item.get("auto_roster", False)
                if type(auto_roster) is not bool:
                    raise RemoteError("自动安排成员选项无效")
                if "roster" in item or auto_roster:
                    if mode != "lead" or "teams-roster" not in features:
                        raise RemoteError("当前协作方式或电脑端版本不支持按成员安排")
                    roster = _team_roster(item.get("roster"), runs, 1 if auto_roster else 2, 1 if auto_roster else 4)
                    if any(member["model"] for member in roster) and "teams-models" not in features:
                        raise RemoteError("这台电脑的电脑端版本较旧，不支持为协作成员选择模型，请更新电脑端")
                    if any(member.get("effort") for member in roster) and "teams-effort" not in features:
                        raise RemoteError("这台电脑的电脑端版本较旧，不支持设置思考深度，请更新电脑端")
                    tools = [member["tool"] for member in roster]
                if not isinstance(tools, list) or any(t not in runs for t in tools):
                    raise RemoteError("这台电脑不能让这个工具参与协作")
                if mode == "review" and len(tools) != 2:
                    raise RemoteError("写审需要一个写的 AI 和一个审查的 AI")
                if mode == "panel":
                    if "teams-panel" not in features:
                        raise RemoteError("当前电脑端不支持会审")
                    if not 3 <= len(tools) <= 4 or len(set(tools[1:])) != len(tools) - 1:
                        raise RemoteError("会审需要一位主笔和 2 至 3 个不同的审查工具")
                    if item.get("discuss", False) is not False:
                        raise RemoteError("会审不另设讨论")
                if mode == "lead" and roster is None and (not 2 <= len(tools) <= 4 or len(set(tools)) != len(tools)):
                    raise RemoteError("领队需要一个领队和 1 至 3 个不同的成员")
                if mode == "compare" and (not 2 <= len(tools) <= 3 or len(set(tools)) != len(tools)):
                    raise RemoteError("并行比稿需要 2 至 3 个不同的 AI")
                if type(rounds) is not int or not (1 <= rounds <= 10 or rounds == 0 and mode == "lead"):
                    raise RemoteError("轮数需在 1 到 10 之间")
                if rounds == 0 and "teams-flex-rounds" not in features:     # 0: the leader decides how many (自由轮数)
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持自由轮数，请更新电脑端")
                rules = item.get("rules", "")
                if not isinstance(rules, str) or len(rules.strip()) > 1000 or "\0" in rules:
                    raise RemoteError("分工偏好不能超过 1000 字")
                discuss = item.get("discuss", False)
                if not isinstance(discuss, bool):
                    raise RemoteError("讨论选项无效")
                if (mode == "compare" or discuss) and "teams-v2" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持先议后写或并行比稿，请更新电脑端")
                # the model and reasoning effort each tool's members begin with, by tool; empty or left out: the tool's own default
                models = item.get("models", {})
                if not isinstance(models, dict) or any(tool not in tools or not isinstance(m, str) or (m.strip() and not _model.fullmatch(m.strip())) for tool, m in models.items()):
                    raise RemoteError("模型选择无效")
                models = {tool: m.strip() for tool, m in models.items() if m.strip()}
                if models and "teams-models" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持为协作成员选择模型，请更新电脑端")
                efforts = item.get("efforts", {})
                if not isinstance(efforts, dict) or any(tool not in tools or not isinstance(e, str) or (e.strip() and not _effort.fullmatch(e.strip().lower())) for tool, e in efforts.items()):
                    raise RemoteError("思考深度选择无效")
                efforts = {tool: e.strip().lower() for tool, e in efforts.items() if e.strip()}
                if efforts and "teams-effort" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持设置思考深度，请更新电脑端")
                from_terminal = item.get("from_terminal", "")
                if from_terminal is None:
                    from_terminal = ""
                if not isinstance(from_terminal, str) or (from_terminal and not _id.fullmatch(from_terminal)):
                    raise RemoteError("来源对话无效")
                context = item.get("context", "")
                if context is None:
                    context = ""
                if not isinstance(context, str) or len(context.strip()) > 6000 or "\0" in context:
                    raise RemoteError("前期背景不能超过 6000 字")
                if (from_terminal or context.strip()) and "teams-promote" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持将对话转为协作，请更新电脑端")
                if from_terminal and mode == "compare":
                    raise RemoteError("对话转为协作不支持比稿")
                if from_terminal and discuss:
                    raise RemoteError("对话转为协作不支持先议后写")
                question["item"] = {"id": item["id"], "mode": mode, "dir": "" if auto else dirs[0], "dirs": dirs, "goal": goal.strip(), "tools": tools, "rounds": rounds}
                if "duplicate" in item and "teams-status" in features:
                    if item["duplicate"] not in ("ask", "separate"):
                        raise RemoteError("查重选项无效")
                    question["item"]["duplicate"] = item["duplicate"]
                if auto:
                    question["item"]["auto_dir"] = True
                if "autonomy" in item:
                    question["item"]["autonomy"] = _autonomy(item)
                    if question["item"]["autonomy"] != "auto" and "teams-autonomy" not in features:
                        raise RemoteError("电脑端版本不支持协作自治档位，请更新电脑端")
                if models:
                    question["item"]["models"] = models
                if efforts:
                    question["item"]["efforts"] = efforts
                if roster is not None:
                    question["item"]["roster"] = roster
                    question["item"]["auto_roster"] = auto_roster
                if discuss and not auto_roster and mode in ("review", "lead"):
                    question["item"]["discuss"] = True
                if rules.strip():
                    question["item"]["rules"] = rules.strip()
                if from_terminal:
                    question["item"]["from_terminal"] = from_terminal
                if context.strip():
                    question["item"]["context"] = context.strip()
            elif action == "team_models":
                if "tool" in payload:
                    if payload["tool"] not in self._team_runs():
                        raise RemoteError("请选择这台电脑上的可用工具")
                    question["tool"] = payload["tool"]
                if payload.get("refresh") is True:
                    question["refresh"] = True
            elif action in ("team_stop", "team_resume", "team_remove", "team_answer", "team_archive"):
                if not isinstance(payload.get("team"), str) or not _id.fullmatch(payload["team"]):
                    raise RemoteError("协作任务无效")
                question["team"] = payload["team"]
                if action == "team_archive":
                    if "teams-status" not in self._device.get("features", []):
                        raise RemoteError("电脑端不支持归档，请更新电脑端")
                    if type(payload.get("on")) is not bool:
                        raise RemoteError("归档选项无效")
                    question["on"] = payload["on"]
                if action == "team_answer":
                    task, answer = payload.get("task"), payload.get("answer")
                    if not _task_text(task, 64):
                        raise RemoteError("子任务编号无效")
                    if not _task_text(answer, 400):
                        raise RemoteError("回答需为 1 至 400 字")
                    question.update(task=task.strip(), answer=answer.strip())
                    if "ask_id" in payload:
                        ask_id = payload["ask_id"]
                        if not isinstance(ask_id, str) or len(ask_id) > 80 or "\0" in ask_id:
                            raise RemoteError("问题编号无效")
                        question["ask_id"] = ask_id
            elif action == "team_say":
                if not isinstance(payload.get("team"), str) or not _id.fullmatch(payload["team"]):
                    raise RemoteError("协作任务无效")
                text, target = payload.get("text"), payload.get("target", "")
                attachments = _attachments(payload, self._device.get("features", []))
                if not isinstance(text, str) or len(text.strip()) > 4000 or "\0" in text or (not text.strip() and not attachments):
                    raise RemoteError("请输入文字或添加附件，文字最多 4000 字")
                if not isinstance(target, str) or len(target.strip()) > 32 or "\0" in target:
                    raise RemoteError("发送对象无效")
                question["team"] = payload["team"]
                question["text"] = text.strip()
                if attachments is not None:
                    question["attachments"] = attachments
                if target.strip():
                    question["target"] = target.strip()
            elif action == "team_pick":
                if not isinstance(payload.get("team"), str) or not _id.fullmatch(payload["team"]):
                    raise RemoteError("协作任务无效")
                tool = payload.get("tool", "")
                runs = self._team_runs()
                if not isinstance(tool, str) or (tool != "" and tool not in CHAT_TOOLS and tool not in runs):
                    raise RemoteError("候选方案无效")
                question["team"] = payload["team"]
                question["tool"] = tool
            elif action == "team_swap":
                if not isinstance(payload.get("team"), str) or not _id.fullmatch(payload["team"]):
                    raise RemoteError("协作任务无效")
                role, tool, note = payload.get("role", ""), payload.get("tool"), payload.get("note", "")
                if not isinstance(role, str) or len(role.strip()) > 32 or "\0" in role:
                    raise RemoteError("角色无效")
                features = self._device.get("features", [])
                runs = self._team_runs()
                if not isinstance(tool, str) or tool not in runs:
                    raise RemoteError("这台电脑不能让这个工具参与协作")
                if not isinstance(note, str) or len(note.strip()) > 1000 or "\0" in note:
                    raise RemoteError("补充说明不能超过 1000 字")
                model = payload.get("model", "")
                if not isinstance(model, str) or (model.strip() and not _model.fullmatch(model.strip())):
                    raise RemoteError("模型名称无效")
                if model.strip() and "teams-models" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持为协作成员选择模型，请更新电脑端")
                effort = payload.get("effort", "")
                if not isinstance(effort, str):
                    raise RemoteError("思考深度无效")
                clean_effort = effort.strip().lower()
                if clean_effort and not _effort.fullmatch(clean_effort):
                    raise RemoteError("思考深度无效")
                if clean_effort and "teams-effort" not in features:
                    raise RemoteError("这台电脑的电脑端版本较旧，不支持设置思考深度，请更新电脑端")
                question["team"] = payload["team"]
                if role.strip():
                    question["role"] = role.strip()
                question["tool"] = tool
                if note.strip():
                    question["note"] = note.strip()
                if "model" in payload:
                    question["model"] = model.strip()
                if "effort" in payload:
                    question["effort"] = clean_effort
            elif action == "chain_remove":
                if not isinstance(payload.get("chain"), str) or not _id.fullmatch(payload["chain"]):
                    raise RemoteError("接力无效")
                question["chain"] = payload["chain"]
            elif action == "handoff":
                given, taking, note = listed.get(payload.get("from")), listed.get(payload.get("to")), payload.get("note", "")
                if not given or not taking:
                    raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
                if given["id"] == taking["id"]:
                    raise RemoteError("不能交接给同一段对话")
                if not taking.get("live") and taking["id"] not in typed:
                    raise RemoteError("接手的对话没有在电脑上开着")
                if not isinstance(note, str) or len(note) > 1000:
                    raise RemoteError("补充说明需在 1000 字以内")
                question.update({"from": given["id"], "from_tool": given["tool"], "to": taking["id"], "to_tool": taking["tool"], "note": note})
                if wait == FILE_SECONDS:
                    wait = WAKE_SECONDS         # (the one that takes over may have to be woken first)
            elif action == "brief":
                given, note = listed.get(payload.get("from")), payload.get("note", "")
                if not given:
                    raise RemoteError("电脑上没有找到这个对话，请刷新后重试")
                if not isinstance(note, str) or len(note) > 1000:
                    raise RemoteError("补充说明需在 1000 字以内")
                question.update({"from": given["id"], "from_tool": given["tool"], "note": note})
            result = self._held(question, now, wait)
            if action in ("teams", "robots") and isinstance(result.get(action), list):
                for entry in result[action]:
                    if isinstance(entry, dict) and "dir" in entry:
                        entry["dirs"] = _reported_dirs(entry)
            return result

    def pull(self, payload, now=None):
        """Held open by the computer: answers with the operations it has not been given yet, as soon as there is one.
        They stay queued until the computer reports them done, so a lost answer is made up by its next report.
        `watching` says whether someone looks; the answer also comes at once when someone begins to look while this
        request is held, once for each such moment, so that the computer reads its conversation lists anew."""
        if not isinstance(payload, dict) or not isinstance(payload.get("instance"), str) or not _id.fullmatch(payload["instance"]):
            raise RemoteError("电脑实例编号无效")
        seconds = payload.get("wait", 12)
        deadline = time.monotonic() + (min(max(seconds, 0), 12) if type(seconds) in (int, float) else 12)
        at = lambda: time.time() if now is None else now
        with self._ops_changed:
            began = self._watch_seq
            while True:
                fresh = [op for op in self._pending.queued.values() if not op.get("sent")] if payload["instance"] == self._device["instance"] else []
                if fresh:
                    for op in fresh:
                        op["sent"] = True
                    return {"operations": [{**op["payload"], "terminal": op["terminal"], "at": op["at"]} for op in fresh], "watching": self._watching(at())}
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._watch_seq != began:
                    return {"operations": [], "watching": self._watching(at())}
                self._ops_changed.wait(min(remaining, 5))

    def agent(self, payload, now=None):
        now = time.time() if now is None else now
        if not isinstance(payload, dict) or not isinstance(payload.get("info"), dict):
            raise RemoteError("请求格式无效")
        info = payload["info"]
        instance = info.get("instance")
        if not isinstance(instance, str) or not _id.fullmatch(instance):
            raise RemoteError("电脑实例编号无效")
        with self._lock:
            self._expire(now)
            state = self._state()
            was_online = now - self._device["seen"] < 15
            was_enabled = self._device["enabled"]
            before_device = {k: v for k, v in self._device.items() if k != "seen"}
            before_sessions = list(self._sessions) if isinstance(payload.get("sessions"), list) else None
            dirty = wrote = answered = list_dirty = False
            if isinstance(payload.get("sessions"), list):
                parsed_sessions = []
                budgets = {True: 200, False: 200}
                for s in payload["sessions"][:800]:
                    if not isinstance(s, dict):
                        continue
                    sid = s.get("id")
                    stool = s.get("tool")
                    stitle = s.get("title")
                    if not (isinstance(sid, str) and stool in SESSION_TOOLS_SET and session_id_ok(stool, sid)
                            and isinstance(stitle, str) and type(s.get("updated")) is int):
                        continue
                    title_clean = stitle.strip()
                    if not title_clean:
                        continue
                    placed = _placed(s)
                    if not placed:
                        continue
                    child = _child(s.get('child'), stool, info.get('features', []))
                    if not budgets[bool(child)]:
                        continue
                    budgets[bool(child)] -= 1
                    live = s.get("live") is True
                    status_val = s.get("status")
                    host_val = s.get("host")
                    opened_val = s.get("opened")
                    entry = {
                        "id": sid, "tool": stool, **placed, "title": title_clean[:80], "updated": s["updated"],
                        **{mark: s.get(mark) is True for mark in MARKS}, "now": live and s.get("now") is not False,
                        "live": live, "status": status_val if status_val in ("idle", "busy", "confirm", "waiting") else "", **_reached(s),
                        "host": host_val if host_val in ("cli", "shared", "remote", "unknown") else "",
                        "origin": str(s.get("origin") or "")[:60],
                        "completion": str(s.get("completion") or "")[:200],
                        "opened": opened_val if isinstance(opened_val, str) and _id.fullmatch(opened_val) else "",
                        "kind": str(s.get("kind") or "")[:20],
                        "can_takeover": s.get("can_takeover") is True, "ownership_known": s.get("ownership_known") is True,
                        "takeover_reason": str(s.get("takeover_reason") or "")[:200],
                        "team": _team(s.get("team")),
                    }
                    if child:
                        entry['child'] = child
                    tid_val = _thread_id(s.get("thread_id"))
                    if tid_val:
                        entry["thread_id"] = tid_val
                    chain_val = _chain(s.get("chain"))
                    if chain_val:
                        entry["chain"] = chain_val
                    org = s.get("organize")
                    if isinstance(org, dict):
                        entry["organize"] = _organize(org)
                    parsed_sessions.append(entry)
                self._sessions[:] = parsed_sessions
            host_pub = info.get("host_pub_b64")
            if isinstance(host_pub, str) and len(host_pub) >= 32:
                try:
                    self.e2ee.register_host_key(host_pub)
                except ValueError:
                    pass
            env_id = info.get("environment_id")
            if isinstance(env_id, str) and _terminal.fullmatch(env_id):
                if env_id != self._device.get("environment_id"):
                    self._device["environment_id"] = env_id
                    self._save_environment_id(env_id)
            self._device.update(seen=now, instance=instance, enabled=info.get("enabled") is True,
                           at_desk=info.get("at_desk") is True,
                           version=str(info.get("version") or "")[:20], newer=str(info.get("newer") or "")[:20], shell=_shell(info.get("shell")),
                           max_mode=info.get("max_mode") if info.get("max_mode") in ("full", "edit", "read") else "",
                           features=[x for x in info.get("features", []) if x in ALLOWED_FEATURES],
                           tools=[x for x in info.get("tools", []) if isinstance(x, str) and x in LABELS],
                           tool_policy=_tool_policy(info.get("tool_policy")),
                           limit_auto=info.get("limit_auto") is True and "limit-handover" in info.get("features", []),
                           auto_approve=info.get("auto_approve") is True and "auto-approve" in info.get("features", []),
                           auto_archive=info.get("auto_archive") if type(info.get("auto_archive")) is int and info.get("auto_archive") in (0, 1, 3, 7) and "tidy" in info.get("features", []) else 1,
                           agy_external=[x for x in info["agy_external"][:16] if type(x) is int and 0 < x < 8640000000000000]
                           if info.get("enabled") is True and isinstance(info.get("agy_external"), list) else [],
                           workspaces=[x for x in info.get("workspaces", []) if isinstance(x, str) and 0 < len(x) <= 60],
                           projects=_folders(info.get("projects"), 60), candidates=_folders(info.get("candidates"), 40),
                           quotas=_quotas(info.get("quotas")) if info.get("enabled") is True else [],
                           team_cards=_team_cards(info.get("team_cards"), "teams-status" in info.get("features", [])) if info.get("enabled") is True else [],
                           routes=_routes(info.get("routes")) if info.get("enabled") is True else [])
            if not was_online or was_enabled != self._device["enabled"]:
                wrote = True
                list_dirty = True
            sessions_changed = before_sessions is not None and self._sessions != before_sessions
            if sessions_changed:
                list_dirty = True
                titles = {}
                for s in self._sessions:
                    sid = s["id"]
                    if sid not in titles:
                        titles[sid] = s["title"]
                self._session_titles = titles
            device_changed = (not was_online) or ({k: v for k, v in self._device.items() if k != "seen"} != before_device)
            if device_changed:
                list_dirty = True
            for term in state["threads"].values():
                if term.get("instance") != instance and term["state"] in ("starting", "running"):
                    term.update(state="closed", error="电脑后台已重启，请从历史对话恢复")
                    _track(term, now)       # or it would keep the phase it had, and be listed as still working
                    _trim(term)
                    dirty = True
            reported = payload.get("terminals") if isinstance(payload.get("terminals"), list) else None
            listings = [item for item in (reported or [])[:200] if isinstance(item, dict)]
            listings.sort(key=lambda item: item.get("state") != "running")
            listings = listings[:MAX_TERMINALS + MAX_HISTORY]
            running = {item["id"] for item in listings
                       if item.get("state") == "running" and isinstance(item.get("id"), str)}
            replaced = set()
            for ack in payload.get("acks", [])[:200]:
                if not isinstance(ack, dict):
                    continue
                op = self._pending.get(ack.get("id"))
                if op and "expired_target" in op:
                    target = op.pop("expired_target")
                    if target.get("instance") != instance:
                        op.pop("result", None)
                        op["error"] = "电脑后台已重启，请刷新查看对话"
                    elif ack.get("error"):
                        op.pop("result", None)
                        op["error"] = str(ack["error"])[:300]
                    elif ack.get("result") == {"replaced_empty": True} and reported is not None:
                        op.pop("result", None)
                        if op["terminal"] in running:
                            state["threads"].setdefault(op["terminal"], target)
                            op["state"] = "queued"
                        else:
                            op["error"] = "新对话已不在运行，请刷新查看对话"
                    # An ack-only frame leaves success unconfirmed until a live `replaces` report.
                if op and op["state"] == "queued":
                    answer = ack.get("result")
                    if op["payload"]["action"] in ANSWERED or (op["payload"]["action"] == "start" and isinstance(answer, dict)):
                        op["result"] = answer if isinstance(answer, dict) else {}
                    answered = True        # wake any held HTTP or WS RPC waiter as soon as the ack lands
                    op.update(state="error" if ack.get("error") else "done", error=str(ack.get("error", ""))[:300])
                    self._pending.queued.pop(op["id"], None)
                    term = state["threads"].get(op["terminal"])
                    if term and term.get("error") != op["error"]:       # nearly every key ends without one: nothing to write
                        term["error"] = op["error"]
                        dirty = True
                    if op["payload"]["action"] == "project_rename" and not op["error"]:
                        # Records made under the old name follow the project.
                        for record in state["threads"].values():
                            if record["dir"] == op["payload"]["name"]:
                                record["dir"] = op["payload"]["to"].strip()
                                dirty = True
                    if term and op["payload"].get("if_empty") and op["payload"]["action"] == "close" and not op["error"]:
                        replaced.add(op["terminal"])
                        state["threads"].pop(op["terminal"])
                        dirty = list_dirty = True
                    elif term and op["payload"]["action"] == "start" and op["error"]:
                        term.update(state="closed", error=op["error"])
                        _trim(term)
                        dirty = True
                        if op["payload"].get("replace_empty"):
                            state["threads"].pop(op["terminal"])
                            list_dirty = True
                    elif term and op["payload"]["action"] == "start" and not op["error"] and "reopen" in op["payload"]:
                        old_reopen = op["payload"]["reopen"]
                        if old_reopen != op["terminal"] and state["threads"].pop(old_reopen, None) is not None:
                            dirty = list_dirty = True
                        if op.get("result", {}).get("replaced_empty") is True:
                            replaced.add(old_reopen)
                            term["replaces"] = old_reopen
                            if term["state"] == "starting":
                                term["session"] = ""
                            dirty = list_dirty = True
                    elif term and op["payload"]["action"] == "start" and not op["error"] and "from" in op["payload"]:
                        from_tool, from_id = op["payload"].get("from_tool"), str(op["payload"].get("from") or "").lower()
                        new_tid = term.get("thread_id") or ""
                        for old_id in [tid for tid, old in state["threads"].items()
                                       if tid != op["terminal"] and (
                                           (old.get("tool") == from_tool and (old.get("session") or "").lower() == from_id)
                                           or (new_tid and old.get("thread_id") == new_tid)
                                       )]:
                            state["threads"].pop(old_id, None)
                            dirty = True
                            list_dirty = True
            if reported is not None:
                # The computer names every terminal it has. One that is listed here as running and is no longer among
                # them ended while the computer was using another relay, or without this relay being told.
                there = {item.get("id") for item in reported[:200] if isinstance(item, dict) and isinstance(item.get("id"), str)}
                for term in state["threads"].values():
                    if term.get("instance") == instance and term["state"] == "running" and term["id"] not in there:
                        term.update(state="closed", status="")
                        _trim(term)
                        dirty = True
            # Closed terminals awaiting their last output must not displace running ones in a report.
            superseded = {tuple(t["handed_from"]) for t in state["threads"].values()
                          if isinstance(t.get("handed_from"), list) and len(t["handed_from"]) == 2}
            superseded |= _superseded_set(info.get("superseded"))
            if superseded:
                for old_id in [tid for tid, old in state["threads"].items()
                               if old["state"] == "closed" and (old.get("tool"), (old.get("session") or "").lower()) in superseded]:
                    state["threads"].pop(old_id, None)
                    dirty = list_dirty = True
            for item in listings:
                # A start ack may travel with the previous heartbeat's terminal list.
                if isinstance(item.get("id"), str) and item["id"] in replaced:
                    continue
                term = state["threads"].get(item.get("id")) if isinstance(item.get("id"), str) else None
                if term is None and isinstance(item.get("id"), str):
                    if (item.get("tool"), str(item.get("session") or "").lower()) in superseded:
                        continue
                    term = self._adopt(state, item, instance)
                    dirty = dirty or term is not None
                if term and term.get("instance") == instance:
                    status = item.get("state")
                    if status in ("running", "closed") and status != term["state"]:
                        if status == "running" and term["state"] == "closed":
                            # An update can resume a terminal under its original id.
                            term.pop("exit_code", None)
                            term["error"] = ""
                            term["done"] = False
                        term["state"] = status
                        _trim(term)
                        dirty = True
                    session = item.get("session")
                    # The agent only changes a chat's driver after the first productive event.
                    target = item.get("tool")
                    if ("limit-handover" in self._device["features"] and term.get("form") == "chat"
                            and item.get("limit_from") == term["tool"] and target != term["tool"]
                            and isinstance(target, str) and target in CHAT_TOOLS and not item.get("team")
                            and not item.get("parent") and not item.get("task") and term.get("dir")
                            and isinstance(session, str) and session_id_ok(target, session)):
                        term.update(tool=target, session=session, error="", done=False)
                        wrote = dirty = list_dirty = True
                    if isinstance(session, str) and session_id_ok(term["tool"], session) and session != term.get("session"):
                        term["session"] = session
                        dirty = True
                    status = item.get("status") if item.get("status") in (("idle", "busy", "confirm", "starting") if term.get("form") == "chat" else ("idle", "busy", "confirm")) and term["state"] == "running" else ""
                    if status != term.get("status"):
                        wrote = True
                        list_dirty = True
                    term["status"] = status
                    outcome = item.get("outcome") if item.get("outcome") in ("", "done", "stopped", "failed") else ""
                    if outcome != term.get("outcome", ""):
                        term["outcome"] = outcome
                        list_dirty = True
                    working_mode = item.get("working_mode") if item.get("working_mode") in ("", "monitoring", "compacting") and status == "busy" else ""
                    if working_mode != term.get("working_mode", ""):
                        term["working_mode"] = working_mode
                        list_dirty = True
                    stale = item.get("stale") is True and term.get("form") != "chat" and term["state"] == "running"
                    if stale != bool(term.get("stale", False)):
                        term["stale"] = stale
                        list_dirty = True
                    if "session_boundary" in item:
                        term["session_boundary"] = item.get("session_boundary") is True
                    term["completion"] = str(item.get("completion") or "")[:200]
                    # the collaboration task the computer lists it under; kept with the terminal for its history
                    child = _child(item.get('child'), term['tool'], self._device['features'])
                    if child and child != term.get('child'):
                        term['child'] = child
                        dirty = list_dirty = True
                    team = _team(item.get("team"))
                    if team != term.get("team", ""):
                        term["team"] = team
                        dirty = True
                    if "thread_id" in item:
                        tid_val = _thread_id(item.get("thread_id"))
                        if tid_val and tid_val != term.get("thread_id", ""):
                            term["thread_id"] = tid_val
                            dirty = list_dirty = True
                    if "chain" in item:
                        chain_val = _chain(item.get("chain"))
                        if chain_val != term.get("chain", []):
                            if chain_val:
                                term["chain"] = chain_val
                            else:
                                term.pop("chain", None)
                            dirty = list_dirty = True
                    for k, check in (("model", lambda v: isinstance(v, str) and (not v or bool(_model.fullmatch(v)))),
                                     ("effort", lambda v: isinstance(v, str) and (not v or bool(_effort.fullmatch(v.lower())))),
                                     ("mode", lambda v: v in ("", "full", "edit", "read")),
                                     ("branch", lambda v: isinstance(v, str) and len(v) <= 120),
                                     ("worktree", lambda v: isinstance(v, str) and len(v) <= 80),
                                     # a task another conversation gave out: that conversation's terminal, and the task's id
                                     ("parent", lambda v: isinstance(v, str) and (not v or bool(_PARENT_RE.fullmatch(v)))),
                                     ("task", lambda v: isinstance(v, str) and (not v or bool(_TASK_RE.fullmatch(v))))):
                        if k in item and check(item[k]):
                            val = item[k].strip().lower() if k == "effort" else item[k].strip()
                            if val != term.get(k, ""):
                                term[k] = val
                                dirty = True
                    if term.get("form") == "chat":
                        limit = _limit(item, term, self._device["features"])
                        if term.get("limit") != limit:
                            if limit:
                                term["limit"] = limit
                            else:
                                term.pop("limit", None)
                            wrote = dirty = list_dirty = True
                        old = item.get("replaces")
                        if ("chat-empty" in self._device["features"] and isinstance(old, str)
                                and _terminal.fullmatch(old) and old != term["id"] and term.get("replaces") != old):
                            source = state["threads"].get(old)
                            if not source or (source.get("instance") == instance and source["dir"] == term["dir"]
                                              and source.get("form") == "chat" and source.get("empty") is True):
                                replaced.add(old)
                                state["threads"].pop(old, None)
                                term["replaces"] = old
                                dirty = list_dirty = True
                                # A restart may preserve the new terminal but lose its pending acknowledgment.
                                for switch in reversed(self._pending.values()):
                                    if (switch["terminal"] == term["id"] and switch["payload"].get("replace_empty")
                                            and switch["payload"].get("reopen") == old):
                                        switch.pop("expired_target", None)
                                        self._pending.queued.pop(switch["id"], None)
                                        switch.update(state="done", error="", result={"replaced_empty": True})
                                        answered = True
                                        break
                        empty = item.get("empty") if "chat-empty" in self._device["features"] else None
                        if type(empty) is bool and term.get("empty") is not empty:
                            term["empty"] = empty
                            dirty = list_dirty = True
                        elif type(empty) is not bool and "empty" in term:
                            del term["empty"]
                            dirty = list_dirty = True
                        # what it said last and what it asks, in the computer's words
                        said, asking = str(item.get("said") or "")[:200], str(item.get("ask") or "")[:2000]
                        approval = item.get("approval")
                        if (term["state"] == "running" and item.get("status") == "confirm" and isinstance(approval, dict)
                                and isinstance(approval.get("id"), str) and _ask.fullmatch(approval["id"])
                                and approval.get("text") == asking and 0 < len(asking) <= 160):
                            approval = {"id": approval["id"], "text": asking}
                        else:
                            approval = None
                        if asking != term.get("asking") or approval != term.get("approval"):
                            wrote = True
                            list_dirty = True
                        elif said != term.get("said"):
                            wrote = True
                        term["said"], term["asking"] = said, asking
                        if approval:
                            term["approval"] = approval
                        else:
                            term.pop("approval", None)
                    exit_code = item.get("exit_code")
                    if term["state"] == "closed" and type(exit_code) is int and term.get("exit_code") != exit_code:
                        term["exit_code"] = exit_code
                        if exit_code != 0:
                            term["error"] = "程序退出（代码 %d），请检查终端画面中的原因" % exit_code
                        dirty = True
                    for key in ("cols", "rows"):
                        if type(item.get(key)) is int:
                            term[key] = item[key]
            for chunk in payload.get("output", [])[:200]:
                if not isinstance(chunk, dict):
                    continue
                term = state["threads"].get(chunk.get("terminal"))
                seq, data = chunk.get("seq"), chunk.get("data")
                # A piece is taken once. A gap can only follow a relay restart that lost the last unsaved pieces; the
                # computer has discarded them by then, so later output is accepted rather than refused forever.
                if not term or term.get("instance") != instance or type(seq) is not int or seq <= term["seq"] or not isinstance(data, str) or len(data) > 30000:
                    continue
                if chunk.get("restart") is True:
                    # The computer gives its history again and it does not continue what is kept here: this piece begins
                    # with the terminal modes in force, and what was kept before it is dropped. Readers are told to start anew.
                    term["output"], term["size"] = [], 0
                    term["modes"], term["modes_rest"] = {}, ""
                term["output"].append({"seq": seq, "data": data})
                term["seq"] = seq
                if term.get("form") == "chat":
                    self._mirror_chat_output_to_hub(term["id"], data)
                # A terminal from before this rule has no "touched" and keeps the old behaviour. Output given again is not work.
                if term.get("touched", True) and now >= term.get("calm_until", 0) and chunk.get("old") is not True:
                    term["out_at"] = now
                term["size"] = term.get("size", 0) + len(data)
                _trim(term)
                wrote = True
                if self._unsaved is None:
                    self._unsaved = now
            for term in state["threads"].values():
                if term.get("instance") == instance and _track(term, now):
                    dirty = True
            if dirty:
                _single(state)
            # States are written at once. Output alone is written every few seconds: a busy screen reports many times a second.
            if dirty or (self._unsaved is not None and now - self._unsaved >= SAVE_SECONDS):
                self._save(state)
                self._unsaved = None
            if dirty or wrote or list_dirty:
                if dirty or list_dirty:
                    attached = {t.get("session"): t["id"] for t in state["threads"].values() if t["state"] in ("starting", "running")}
                    attached_changed = attached != self._last_attached
                    self._last_attached = attached
                    domains = ["terminals", "activity"]
                    if device_changed:
                        domains.extend(("host", "routes", "projects", "teams", "quotas"))
                    if sessions_changed or attached_changed:
                        domains.append("sessions")
                    overview_patch = {
                        "device": self._view(now) if device_changed else {},
                        "terminals": [
                            dict(self._public(t, self._session_titles), said=t.get("said", "") if t.get("form") == "chat" else "")
                            for t in state["threads"].values()
                        ],
                        "sessions": [_public_session(s, attached.get(s["id"], "")) for s in self._sessions] if (sessions_changed or attached_changed) else [],
                    }
                    self.sidebar_feed.update_from_overview(overview_patch, domains=domains)
                self._wake(list_changed=dirty or list_dirty)
            if answered:
                self._wake_ops()
            for op in self._pending.queued.values():
                op["sent"] = True
            ops = [{**op["payload"], "terminal": op["terminal"], "at": op["at"]} for op in self._pending.queued.values()]
            mine = [t for t in state["threads"].values() if t.get("instance") == instance]
            # The names the owner gave: the computer keeps them, so that another relay it turns to can show them too.
            return {"operations": ops, "output_ack": {t["id"]: t["seq"] for t in mine}, "titles": {t["id"]: t["title"] for t in mine if t.get("renamed")},
                    "watching": self._watching(now)}
