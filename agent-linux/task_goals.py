"""Short task titles and duplicate-goal matching.

The rules mirror agent-windows/TaskGoals.cs and web/ui/work-state.js.
"""
import re
from collections import Counter


_PREFIX = re.compile(r"^(?:【[^】]{0,20}】|目标\s*[:：]|任务\s*[:：]|请你?|麻烦|帮我|帮忙|我想要?|现在|目前|看一?下|看看)\s*")
_LISTING = re.compile(r"\s*(?:存在|有)(?:着)?(?:以下|如下|下面|这些|一些|几个|很多)(?:的)?(?:几个)?(问题|需求|情况).*$")
_ASIDE = re.compile(r"\s+(?=(?:比如|例如|为什么|就是|然后|还有|另外|顺便|\d{1,2}\s*[.、．)）]?\s*[^\d\s.%a-z])).*$", re.I)


def _plain(text):
    return "".join(c for c in (text or "").lower() if c.isalnum())


def title(goal):
    text = re.sub(r"```[\s\S]*?```", " ", goal or "")
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[\s\ufeff]+", " ", text).strip()
    while True:
        rest = _PREFIX.sub("", text)
        if rest == text or not rest:
            break
        text = rest
    for rest in (_LISTING, _ASIDE):
        next_text = rest.sub(lambda match: match.group(1) if match.lastindex else "", text)
        if len(_plain(next_text).encode("utf-16-le")) >= 8:
            text = next_text
    parts = re.split(r"[。！？!?；;\n]|[，,:：](?=.{6})", text)
    clause = next((p.strip() for p in parts if len(_plain(p).encode("utf-16-le")) >= 8), text)
    room = 40
    for end, sign in enumerate(clause):
        room -= 1 if ord(sign) < 0x250 else 2
        if room < 0:
            return clause[:end - 1].rstrip() + "…"
    return clause or "未命名任务"


def same(one, other):
    a, b = _plain(one), _plain(other)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < 12:
        return False
    common = Counter(zip(a, a[1:])) & Counter(zip(b, b[1:]))
    return 5 * sum(common.values()) >= 2 * (len(a) + len(b) - 2)
