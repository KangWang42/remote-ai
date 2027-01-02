"""Short task titles and duplicate-goal matching.

The rules mirror agent-windows/TaskGoals.cs and web/ui/work-state.js.
"""
import re
from collections import Counter


_PREFIX = re.compile(r"^(?:【[^】]{0,20}】|目标\s*[:：]|任务\s*[:：]|请你?|麻烦|帮我|帮忙|我想要?|现在|目前)\s*")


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
    parts = re.split(r"[。！？!?；;\n]|[，,:：](?=.{6})", text)
    clause = next((p.strip() for p in parts if len(_plain(p).encode("utf-16-le")) >= 8), text)
    return clause[:23] + "…" if len(clause) > 24 else clause or "未命名任务"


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
