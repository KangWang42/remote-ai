"""When something the owner set is due: once at a moment, every day (or on some days of the week) at an hour, or every
so many minutes, all by this computer's clock. What is done then is told by whoever keeps it: a question asked of a
conversation (agent.py Schedules), a robot's work (robots.py). (As Timing.cs of the Windows program.)"""
import datetime
import re


class Refused(Exception):
    """What the phone is told, in words."""


def week_days(given):
    """Days of the week as they are given ("1,2,3,4,5", or a list of numbers): each of 1 (Monday) to 7 (Sunday)
    once, in order; all seven are every day, and so none. None where one is not a day of the week."""
    if given is None or given == "":
        return []
    words = given.split(",") if isinstance(given, str) else given if isinstance(given, list) else [given]
    days = set()
    for word in words:
        if isinstance(word, bool) or not (type(word) is int or isinstance(word, str) and word.strip().isdigit()):
            return None
        day = int(word)
        if not 1 <= day <= 7:
            return None
        days.add(day)
    return [] if len(days) == 7 else sorted(days)


def next_of(item, now):
    """When an item is due next after `now` (seconds), in milliseconds: 0 for a single one whose time has passed, or
    one that is off."""
    if not item["on"]:
        return 0
    if item["kind"] == "once":
        return item["at"] if item["at"] > now * 1000 else 0
    if item["kind"] == "every":
        return int((now + item["minutes"] * 60) * 1000)
    try:
        hour, minute = (int(part) for part in item["time"].split(":"))
    except (ValueError, AttributeError, TypeError):
        return 0                        # a hand-edited time must not take the report down
    at = datetime.datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at.timestamp() <= now:
        at += datetime.timedelta(days=1)
    days = week_days(item.get("days", "")) or []
    while days and at.isoweekday() not in days:      # on the first of its days of the week from then on
        at += datetime.timedelta(days=1)
    return int(at.timestamp() * 1000)


def passed(item, now):
    """It has come due and is seen to: on to its next time, a single one is switched off."""
    if item["kind"] == "once":
        item["on"], item["next"] = False, 0
    else:
        item["next"] = next_of(item, now)


def take(given, now):
    """The time from what the phone gave; says in words what is wrong with it."""
    word = lambda name: given.get(name) if isinstance(given.get(name), str) else ""
    whole = lambda name: int(given.get(name)) if type(given.get(name)) in (int, float) else 0
    item = {"kind": word("kind"), "time": word("time"), "at": whole("at"), "minutes": whole("minutes"), "on": given.get("on") is not False}
    days = week_days(given.get("days"))
    if days is None:
        raise Refused("星期需在周一到周日之间")
    item["days"] = ",".join(str(day) for day in days) if item["kind"] == "daily" else ""
    if item["kind"] == "once":
        if item["on"] and not now * 1000 < item["at"] <= (now + 366 * 86400) * 1000:
            raise Refused("时间需在现在之后、一年之内")
    elif item["kind"] == "daily":
        if not re.match(r"\A([01]\d|2[0-3]):[0-5]\d\Z", item["time"]):
            raise Refused("每天的时间需写成 09:30 这样")
    elif item["kind"] == "every":
        if not 5 <= item["minutes"] <= 10080:
            raise Refused("间隔需在 5 分钟到 7 天之间")
    else:
        raise Refused("重复方式无效")
    item["next"] = next_of(item, now)
    return item
