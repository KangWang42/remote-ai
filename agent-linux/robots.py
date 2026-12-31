"""Robots: a standing piece of work given to one AI in one project, done by itself at its time (timing.py) or when its
owner says so. Unlike a question asked at a time, which needs a conversation that is open, a robot begins its own.
This keeps the robots and what came of each run (one file of the data folder, readable by its owner only), says what is
due, words what the AI is told, and follows a run until its turn is over; beginning and ending conversations is the
agent's (`Hands`). It may be allowed to give work to other AIs: that is delegations.py, which asks `crew_of` whom this
one may give work to. (As Robots.cs of the Windows program.)"""
import json
import os
import re
import tempfile
import threading
import time
import uuid

import crew
import timing
from delegations import progress, quota_stop
from timing import Refused

MOST, MOST_AT_ONCE, MOST_RUNS, WORD_CHARS, RESULT_CHARS, NAME_CHARS = 20, 3, 20, 4000, 4000, 40
GRACE = 12 * 3600           # how late one with an hour is still begun (the computer was off at its time)
LINGERS = 30 * 60           # how long the conversation of a run that had something to say stays open for an answer
MOST_NUDGES = 2
NOTHING = "NO_REPLY"        # what the AI answers with, and nothing else, where there is nothing its owner needs to know
_NOTHING = re.compile(r'\A[\s`*_"“”]*' + NOTHING + r'[\s`*_"“”.。!！]*\Z')
_ID = re.compile(r"\A[a-f0-9]{16,32}\Z")
WORDS, FLAGS = ("id", "name", "tool", "dir", "text", "session", "left"), ("read", "quiet", "keep")
RUN = {"state": "running", "trigger": "time", "tool": "", "session": "", "terminal": "", "note": "", "result": "", "at": 0, "ended": 0, "times": 1}


class Hands:
    """What the agent does for a robot; what it refuses is raised with words for the owner. begin(opening) -> a
    conversation under the terminal number given; holding(tool, session) -> the phone's idle terminal that has it, ""
    where nothing has; say(terminal, words); state_of(terminal) -> idle, busy, confirm, "" for gone;
    session_of(terminal); pending(terminal) -> work it gave out is not over; stop(terminal); close(terminal)."""

    def __init__(self, begin, holding, say, state_of, session_of, pending, stop, close, label):
        self.begin, self.holding, self.say, self.state_of, self.session_of = begin, holding, say, state_of, session_of
        self.pending, self.stop, self.close, self.label = pending, stop, close, label


def is_nothing(said):
    """Whether an answer is only the word for "nothing to tell", with whatever Markdown it was dressed in."""
    return bool(_NOTHING.match(said or ""))


def first_line(said):
    """The first line that says something, plain, for a list."""
    lines = (re.sub(r"^[\s#>*-]+|[*`]+", "", line).strip() for line in said.split("\n"))
    line = next((one for one in lines if one), "没有文字结果")
    return line if len(line) <= 120 else line[:119] + "…"


def fold(text, most):
    text = text or ""
    return text if len(text) <= most else text[:most * 2 // 3] + "\n…（中间已折叠）…\n" + text[-(most // 3 - 20):]


def words_for(robot, trigger, now, before, label):
    """What the AI is told: its work as its owner wrote it, that nobody sits there, what came of the last run, and how to end."""
    said = "【自动任务】这是自动任务“%s”，现在是 %s，%s\n\n我的要求：\n%s\n" % (
        robot["name"], time.strftime("%Y-%m-%d %H:%M", time.localtime(now)), "按设定的时间自动执行。" if trigger == "time" else "由我手动启动。", robot["text"])
    if before:
        said += "\n上一次执行的结果，供对照，不必重复其中没有变化的内容：\n" + fold(before, 1600) + "\n"
    if robot["crew"]:
        said += "\n你可以用 Remote AI 的 delegate_task 把适合的部分交给下列 AI，结果会自动送回，由你核对后汇总：\n" + "\n".join(
            "- %s（%s）%s" % (tool, label(tool), "：" + crew.STRENGTHS[tool] if tool in crew.STRENGTHS else "") for tool in robot["crew"]) + "\n"
    said += "\n执行方式：\n- 我不在电脑旁，直接做完，不要中途反问。需要我决定的事写进结果。\n- " + (
        "这次只读，不修改任何文件。" if robot["read"] else "只做要求里的事，不提交、不推送、不发布，除非要求里写明。") + "\n- 最后一条回复就是结果，先写结论，再写依据，方便在手机上看。"
    if robot["quiet"]:
        said += "\n- 如果检查后没有需要我知道的内容，最后一条回复只写 " + NOTHING + "，不写其他文字。"
    return said


def working(robot):
    return next((run for run in robot["history"] if run["state"] == "running"), None)


class Robots:
    def __init__(self, path, hands, chat_tools, changed=None, clock=time.time):
        self.path, self.hands, self.chat_tools, self.changed, self.clock = path, hands, chat_tools, changed, clock
        self.gate = threading.RLock()       # never held while a hand is used: the agent has a lock of its own
        self.items = []
        try:
            with open(path, encoding="utf-8") as stream:
                kept = json.load(stream)
        except (OSError, ValueError, TypeError):
            kept = []
        for one in kept if isinstance(kept, list) else []:
            robot = self._read(one)
            if robot:
                self.items.append(robot)

    @staticmethod
    def _read(one):
        """One read from disk; one that is hand-edited beyond use is dropped rather than taking the others with it."""
        if not isinstance(one, dict) or not _ID.match(str(one.get("id") or "")) or one.get("kind") not in ("once", "daily", "every"):
            return None
        whole = lambda source, name: source[name] if type(source.get(name)) is int else 0
        robot = {name: one[name] if isinstance(one.get(name), str) else "" for name in WORDS + ("kind", "time", "days")}
        robot.update({name: one.get(name) is True for name in FLAGS + ("on",)})
        robot.update({name: whole(one, name) for name in ("at", "minutes", "next", "runs")})
        robot["crew"] = [tool for tool in one.get("crew") or [] if isinstance(tool, str)] if isinstance(one.get("crew"), list) else []
        robot["history"] = []
        for run in one.get("history") if isinstance(one.get("history"), list) else []:
            if isinstance(run, dict):
                robot["history"].append({name: run[name] if type(run.get(name)) is type(plain) else plain for name, plain in RUN.items()})
                if robot["history"][-1]["state"] == "running":
                    robot["history"][-1]["cut"] = True          # it was at work when this program stopped
        return robot

    def _save(self):
        try:
            folder = os.path.dirname(self.path)
            os.makedirs(folder, exist_ok=True)
            handle, fresh = tempfile.mkstemp(dir=folder)        # (readable by its owner only)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(self.items, stream, ensure_ascii=False)
                os.replace(fresh, self.path)
            except OSError:
                os.unlink(fresh)
        except OSError:
            pass

    def _tell(self):
        if self.changed:
            self.changed()

    # ---- what the phone is told
    @staticmethod
    def _told(run, whole):
        return {name: run[name] for name in RUN if whole or name != "result"}

    def _shown(self, robot):
        run = working(robot)
        out = {name: robot[name] for name in ("id", "name", "tool", "dir", "text", "kind", "time", "at", "minutes", "on", "next", "runs") + FLAGS}
        out.update(model="", effort="", crew=list(robot["crew"]), days=timing.week_days(robot["days"]) or [],
                   state="idle" if run is None else "confirm" if self.hands.state_of(run["terminal"]) == "confirm" else "running",
                   last=self._told(robot["history"][0], False) if robot["history"] else None)
        return out

    def _copies(self):
        with self.gate:
            return [dict(one, history=[dict(run) for run in one["history"]]) for one in self.items]

    def _find(self, key):
        robot = next((one for one in self._copies() if one["id"] == key), None)
        if robot is None:
            raise Refused("没有找到这个自动任务")
        return robot

    def _at_work(self, terminal):
        """The robot (kept, not a copy) whose run is in this terminal; called with the gate held."""
        return next((one for one in self.items if (working(one) or {}).get("terminal") == terminal), None)

    def all(self):
        return [self._shown(robot) for robot in self._copies()]

    def runs(self, key):
        """The runs of one, the newest first, each with its whole answer."""
        return [self._told(run, True) for run in self._find(key)["history"]]

    def crew_of(self, terminal):
        """Whom the conversation of a run may give work to; None where a terminal is no robot's."""
        with self.gate:
            robot = self._at_work(terminal)
            return None if robot is None else list(robot["crew"])

    # ---- what the phone does
    def set(self, given):
        """Sets one: a new one under a new number, or the one of that number anew. Says in words what is wrong with it."""
        word = lambda name: given[name].strip() if isinstance(given.get(name), str) else ""
        robot = {name: word(name) for name in ("id", "tool", "dir", "text")}
        robot.update({name: given.get(name) is True for name in FLAGS})
        robot.update(name=" ".join(word("name").split()), session="", left="", runs=0, history=[],
                     crew=list(dict.fromkeys(given["crew"])) if isinstance(given.get("crew"), list) else [])
        if not _ID.match(robot["id"]):
            raise Refused("编号无效")
        if not 0 < len(robot["name"]) <= NAME_CHARS:
            raise Refused("名称需为 1 至 %d 字" % NAME_CHARS)
        if not 0 < len(robot["text"]) <= WORD_CHARS:
            raise Refused("要做的事需为 1 至 %d 字" % WORD_CHARS)
        if not robot["dir"]:
            raise Refused("请选择项目")
        if any(tool not in self.chat_tools for tool in [robot["tool"]] + robot["crew"]):
            raise Refused("工具无效")
        if robot["read"] and robot["crew"]:
            raise Refused("只读的自动任务不能指挥其他 AI")
        robot.update(timing.take(given, self.clock()))
        with self.gate:
            known = next((one for one in self.items if one["id"] == robot["id"]), None)
            if known is None and len(self.items) >= MOST:
                raise Refused("最多保存 %d 个自动任务" % MOST)
            if known is None:
                self.items.append(robot)
            else:
                robot.update(history=known["history"], runs=known["runs"], left=known["left"])
                if all(robot[name] == known[name] for name in ("tool", "dir", "read")):
                    robot["session"] = known["session"]         # (else its next run begins anew)
                self.items[self.items.index(known)] = robot
            self._save()
        self._tell()
        return self._shown(self._find(robot["id"]))

    def remove(self, key):
        self._find(key)
        with self.gate:
            robot = next(one for one in self.items if one["id"] == key)
            if working(robot):
                raise Refused("自动任务正在执行，请先停止")
            self.items.remove(robot)
            self._save()
        self._close(robot["left"])
        self._tell()

    def run_now(self, key):
        """Begun by its owner, whatever its time says."""
        if working(self._find(key)):
            raise Refused("自动任务正在执行")
        refused = self._launch(key, "hand")
        if refused:
            raise Refused(refused)
        return self._shown(self._find(key))

    def stop(self, key):
        run = working(self._find(key))
        if run is None:
            raise Refused("自动任务没有在执行")
        self.hands.stop(run["terminal"])        # (the turn that ends then ends the run)

    # ---- when it is time
    def step(self):
        """Begins what is due, and sees to runs whose conversation is gone and to conversations left open long enough."""
        now, begin, changed = self.clock(), [], False
        with self.gate:
            busy = sum(1 for one in self.items if working(one))
            for robot in self.items:
                if not robot["on"] or not 0 < robot["next"] <= now * 1000:
                    continue
                if working(robot):
                    self._skip(robot, now, "上一次还没有结束")
                elif robot["kind"] != "every" and now * 1000 - robot["next"] > GRACE * 1000:
                    self._skip(robot, now, "电脑当时没有运行，已错过")
                elif busy >= MOST_AT_ONCE:
                    continue                    # it stays due until another is done
                else:
                    begin.append(robot["id"])
                    busy += 1
                timing.passed(robot, now)
                changed = True
            if changed:
                self._save()
        for key in begin:
            self._launch(key, "time")
        if changed:
            self._tell()
        self._sweep(now)

    def _skip(self, robot, now, why):
        at = int(now * 1000)
        last = next((run for run in robot["history"][:2] if run["state"] != "running"), None)
        if last and last["state"] == "skipped" and last["note"] == why:
            last.update(times=last["times"] + 1, ended=at)
        else:
            self._add(robot, dict(RUN, state="skipped", note=why, tool=robot["tool"], at=at, ended=at))

    @staticmethod
    def _add(robot, run):
        robot["history"].insert(1 if working(robot) else 0, run)        # (the one at work stays in front)
        del robot["history"][MOST_RUNS:]

    def _launch(self, key, trigger):
        """Begins a run. Returns why it could not, in words, or None."""
        now, terminal = self.clock(), uuid.uuid4().hex
        with self.gate:
            kept = next(one for one in self.items if one["id"] == key)
            before = next((time.strftime("%Y-%m-%d %H:%M", time.localtime(run["at"] / 1000)) + "：\n" + run["result"]
                           for run in kept["history"] if run["state"] == "done"), "")
            run = dict(RUN, trigger=trigger, tool=kept["tool"], at=int(now * 1000), terminal=terminal)
            left, kept["left"] = kept["left"], ""
            kept["runs"] += 1
            self._add(kept, run)
            self._save()
            robot = dict(kept)
        try:
            session = robot["session"] if robot["keep"] else ""
            held = self.hands.holding(robot["tool"], session) if session else ""
            if left != held:
                self._close(left)
            words = words_for(robot, trigger, now, "" if session else before, self.hands.label)
            if held:
                with self.gate:
                    run["terminal"] = terminal = held
                    self._save()
                self.hands.say(held, words)
            else:
                self.hands.begin({"terminal": terminal, "tool": robot["tool"], "dir": robot["dir"], "session": session,
                                  "words": words, "read": robot["read"], "commands": bool(robot["crew"])})
        except Exception as problem:            # whatever the agent refuses it with, a run that did not begin is over
            why = str(problem) or "没有启动"
            self._end(terminal, "failed", why, "", "")
            return why
        self._tell()
        return None

    # ---- how a run goes
    def turned(self, terminal, how, said):
        """A turn of a conversation ended (before the tasks hear of it: what is owed to it is not told yet)."""
        with self.gate:
            robot = self._at_work(terminal)
            if robot is None:
                return
            run, quiet = working(robot), robot["quiet"]
        said = (said or "").strip()
        if how == "done" and self.hands.pending(terminal):
            return                              # the results of what it gave out come yet
        spent = quota_stop(said)
        if how == "done" and spent:
            how = "failed"
        if how == "done" and progress(said) and run.get("nudged", 0) < MOST_NUDGES:
            run["nudged"] = run.get("nudged", 0) + 1
            try:
                self.hands.say(terminal, "【自动任务】请等当前操作返回，做完后给出最终结果。确实无法继续时，写明原因。")
                return
            except Exception:
                pass                            # (it is gone: what it said is all there is)
        session = self.hands.session_of(terminal) or ""
        if how == "failed" and not spent:
            # it may not open again: the next run begins anew
            session = ""
            with self.gate:
                robot["session"] = ""
        if how != "done":
            stopped = how == "stopped"
            self._end(terminal, "stopped" if stopped else "failed", "已停止" if stopped else first_line(said) if said else "执行出错", said, session)
        elif quiet and is_nothing(said):
            self._end(terminal, "quiet", "没有新情况", "", session)
        else:
            self._end(terminal, "done", first_line(said), said, session)

    def _end(self, terminal, state, note, result, session):
        with self.gate:
            robot = self._at_work(terminal)
            if robot is None:
                return
            run = working(robot)
            run.update(state=state, note=note, result=fold(result, RESULT_CHARS), ended=int(self.clock() * 1000), session=session or run["session"])
            robot["session"] = session or robot["session"]
            # nothing to read: its conversation closes, and the phone is not told
            robot["left"] = "" if state == "quiet" else terminal
            self._save()
        if state == "quiet":
            self._close(terminal)
        self._tell()

    def owner_spoke(self, terminal):
        """The owner wrote into the conversation a run left open: it is theirs now, and stays."""
        with self.gate:
            robot = next((one for one in self.items if terminal and one["left"] == terminal), None)
            if robot:
                robot["left"] = ""
                self._save()

    def closed(self, terminal):
        """The owner ended a conversation on the phone."""
        self._end(terminal, "stopped", "对话已被结束", "", "")

    def _close(self, terminal):
        if terminal:
            try:
                self.hands.close(terminal)
            except Exception:
                pass                            # (it was gone already)

    def _sweep(self, now):
        for robot in self._copies():
            run = working(robot)
            if run:
                state = self.hands.state_of(run["terminal"])
                if not state:
                    self._end(run["terminal"], "failed", "电脑端中途退出，执行中断" if run.get("cut") else "对话已经结束", "", "")
                elif run.get("cut") and state == "idle":
                    self._end(run["terminal"], "failed", "电脑端更新，执行中断", "", "")
                continue
            if not robot["left"]:
                continue
            left = self.hands.state_of(robot["left"])
            over = left == "idle" and now * 1000 - robot["history"][0]["ended"] > LINGERS * 1000
            if left and not over:
                continue
            with self.gate:
                kept = next((one for one in self.items if one["id"] == robot["id"]), None)
                if kept is None or kept["left"] != robot["left"]:
                    continue
                kept["left"] = ""
                self._save()
            if over:
                self._close(robot["left"])
