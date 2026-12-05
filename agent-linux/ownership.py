"""Which program on this Linux computer holds a conversation open, and whether ending it
is safe for the phone to ask for.

Only the standard library is used. A process name alone is never trusted: the pid is the
one that was scanned (its /proc start time is checked again before anything is signalled),
its command line names the tool, its working directory is the conversation's folder, and
the tool's own record, open file, database row or command-line flag names the conversation.
A process that several conversations share (an `acp`, `app-server` or `mcp-server` daemon,
`--mode rpc`), a conversation held by more than one independent program, and this agent or
any of its ancestors are never ended.
"""
import os
import signal
import time


class Proc:
    """One process as /proc tells it: the start time a reused pid would not have, its
    command line, its working folder and what it calls itself."""

    __slots__ = ("pid", "ppid", "state", "start", "argv", "comm", "cwd")

    def __init__(self, pid, ppid, state, start, argv, comm, cwd):
        self.pid, self.ppid, self.state, self.start = pid, ppid, state, start
        self.argv, self.comm, self.cwd = argv, comm, cwd


# A conversation id is named on a command line after one of these, or as `<flag>=<id>`.
SESSION_FLAGS = ("--resume", "--session", "--session-id", "--id", "-r", "-s")
# A daemon that serves several conversations: ending it would end work it does for others.
SHARED_ARGS = ("acp", "--acp", "app-server", "mcp-server")
# What each tool's command line may call itself: (process name, or a word in its args).
TOOL_WORDS = {
    "claude": ("claude", "node"),
    "codex": ("codex", "node"),
    "opencode": ("opencode",),
    "qoder": ("qoder",),
    "cline": ("cline",),
    "pi": ("pi", "node"),
}
EVIDENCE = ("arg", "record", "fd", "db", "bare")


def read(pid):
    """The process with this pid, or None if it has left. Its start time is the kernel's
    own field 22 of /proc/<pid>/stat, the one a reused pid does not share."""
    base = "/proc/%d" % pid
    try:
        with open(base + "/stat", encoding="utf-8", errors="replace") as stream:
            rest = stream.read().rsplit(")", 1)[-1].split()
        if len(rest) < 20:
            return None
        state, ppid, start = rest[0], int(rest[1]), rest[19]
        with open(base + "/comm", encoding="utf-8", errors="replace") as stream:
            comm = stream.read().strip()
        with open(base + "/cmdline", "rb") as stream:
            argv = [part.decode("utf-8", "replace") for part in stream.read().split(b"\0") if part]
        try:
            cwd = os.path.realpath(os.readlink(base + "/cwd"))
        except OSError:
            cwd = ""
    except (OSError, ValueError, IndexError):
        return None
    return Proc(pid, ppid, state, start, argv, comm, cwd)


def processes():
    """Every process the person running this agent may look at, by pid."""
    procs = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return procs
    for name in names:
        if name.isdigit():
            one = read(int(name))
            if one is not None:
                procs[one.pid] = one
    return procs


def _ancestor(procs, parent, child):
    """Whether `parent` is one of `child`'s ancestors (not the child itself)."""
    seen = 0
    at = procs.get(child)
    while at is not None and at.ppid > 1 and seen < 64:
        if at.ppid == parent:
            return True
        at = procs.get(at.ppid)
        seen += 1
    return False


def collapse(procs, pids):
    """The same holder seen twice: a wrapper and the program it wraps count as one, the
    outer one. Two holders where neither is the other's ancestor stay two."""
    unique = sorted({pid for pid in pids if pid in procs})
    return [pid for pid in unique if not any(other != pid and _ancestor(procs, other, pid) for other in unique)]


def shared_service(argv):
    """A command line of a daemon that serves several conversations at once."""
    for at, arg in enumerate(argv or ()):
        if arg in SHARED_ARGS:
            return True
        if arg == "--mode" and at + 1 < len(argv) and argv[at + 1] == "rpc":
            return True
    return False


def names(argv):
    """Every conversation id a command line names, in either flag form."""
    found = []
    args = argv or ()
    for at, arg in enumerate(args):
        for flag in SESSION_FLAGS:
            if arg == flag and at + 1 < len(args):
                found.append(args[at + 1])
            elif arg.startswith(flag + "="):
                found.append(arg.split("=", 1)[1])
    return found


def _tool_ok(tool, proc):
    """Whether this really is the tool the conversation belongs to, by its command line."""
    words = TOOL_WORDS.get(tool, ())
    comm = (proc.comm or "").lower()
    argv = proc.argv or ()
    first = os.path.basename(argv[0]).lower() if argv else comm
    if tool == "claude" or tool == "codex":
        if comm not in words and first not in words:
            return False
        return comm == tool or first == tool or any(tool in arg.lower() for arg in argv[:4])
    if tool == "pi":
        return first == "pi" or comm == "pi" or any("pi-coding-agent" in arg for arg in argv[:3])
    return first in words or comm in words or any(tool in arg.lower() for arg in argv[:2])


def _refuse(reason, known=True):
    return {"can_takeover": False, "ownership_known": known, "takeover_reason": reason,
            "pid": 0, "start": ""}


def verdict(procs, tool, session, folder, pid, evidence="arg", holders=None, self_pid=None):
    """Whether the conversation named by `tool` and `session` is held by exactly one
    program that may be ended, and which process that is.

    `holders` are the pids the scan found for this conversation (one is enough when the
    tool's own record, open file or store names it); `evidence` says how the binding was
    found: a command-line flag (`arg`), Claude Code's own open-session record (`record`),
    Codex's open rollout file (`fd`), Cline's own sessions database (`db`), or only a bare
    Pi that names no conversation (`bare`, never enough)."""
    wanted = {pid} if isinstance(pid, int) and not isinstance(pid, bool) else set()
    for one in holders or ():
        if isinstance(one, int) and not isinstance(one, bool):
            wanted.add(one)
    if not wanted:
        return _refuse("电脑上没有找到使用这个对话的程序，请刷新后重试")
    live = [procs[one] for one in sorted(wanted) if one in procs]
    if not pid or pid not in procs or not live:
        return _refuse("使用这个对话的程序已经退出，请刷新后重试")
    root_pids = collapse(procs, [one.pid for one in live])
    if len(root_pids) > 1:
        return _refuse("这段对话同时被多个程序使用，无法安全结束，请先在电脑上处理")
    root = procs[root_pids[0]]
    if root.state == "Z" or root.pid <= 1:
        return _refuse("使用这个对话的程序已经退出，请刷新后重试")
    if self_pid and (root.pid == self_pid or _ancestor(procs, root.pid, self_pid)):
        return _refuse("这段对话由本程序自身使用，不能在手机上结束")
    if shared_service(root.argv):
        return _refuse("这个对话由一个共用的后台服务托管，不能在手机上结束")
    if not _tool_ok(tool, root):
        return _refuse("无法确认使用这个对话的程序", known=False)
    if folder:
        if not root.cwd:
            return _refuse("无法确认这段对话属于哪个文件夹", known=False)
        if os.path.realpath(folder) != root.cwd:
            return _refuse("无法确认这段对话属于这个程序", known=False)
    if evidence not in EVIDENCE:
        return _refuse("无法确认这段对话的归属", known=False)
    if evidence == "bare":
        return _refuse("无法确认是哪个程序在使用这段对话，请先在电脑上结束它", known=False)
    named = [one.lower() for one in names(root.argv)]
    if evidence == "arg" and session.lower() not in named:
        return _refuse("这个程序现在没有使用这段对话，请刷新后重试")
    if named and session.lower() not in named:
        return _refuse("这个程序正在使用另一段对话，请刷新后重试")
    return {"can_takeover": True, "ownership_known": True, "takeover_reason": "",
            "pid": root.pid, "start": root.start}


def _gone(pid, start):
    """Whether the process we looked at has left — a newer process with its number, or a
    zombie that holds nothing, counts as gone."""
    one = read(pid)
    return one is None or one.start != start or one.state == "Z"


def end(procs, pid, start, grace=3.0, force=2.0):
    """Ends the process that was verified, and the programs it started, first asking with
    SIGTERM and only then with SIGKILL. The answer is whether every one of them has left;
    a process number that no longer carries that start time is never signalled."""
    if not isinstance(pid, int) or pid <= 1:
        return False, "没有可以结束的程序"
    one = procs.get(pid)
    if one is None or one.start != start:
        return False, "使用这个对话的程序已经退出，请刷新后重试"
    tree = [pid] + _descendants(procs, pid)
    for target in tree:
        try:
            os.kill(target, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + max(0.1, grace)
    while time.monotonic() < deadline:
        if all(_gone(target, procs[target].start if target in procs else start) for target in tree):
            return True, ""
        time.sleep(0.05)
    for target in tree:
        if target in procs and not _gone(target, procs[target].start):
            try:
                os.kill(target, signal.SIGKILL)
            except OSError:
                pass
    deadline = time.monotonic() + max(0.1, force)
    while time.monotonic() < deadline:
        if all(_gone(target, procs[target].start if target in procs else start) for target in tree):
            return True, ""
        time.sleep(0.05)
    return False, "程序没有退出，请稍后重试"


def _descendants(procs, pid):
    """Every process started under this one, deepest last."""
    children = {}
    for one in procs.values():
        children.setdefault(one.ppid, []).append(one.pid)
    found, queue = [], [pid]
    while queue:
        at = queue.pop(0)
        for child in children.get(at, []):
            if child not in found and child != pid:
                found.append(child)
                queue.append(child)
    return found
