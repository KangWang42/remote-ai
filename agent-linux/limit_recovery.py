"""Quota pauses for individual chats. State mutations are serialized by Agent.work."""
import json
import os
import re
import subprocess
import tempfile
import time
import uuid

import chat_checks
import delegations
import tool_policy


DAY = 86400
MAX_CHECKPOINTS = 25
REF_PREFIX = "refs/remote-ai/checkpoints/limit-"
INSTRUCTION = "先查看检查点和 git diff，核对已完成的工作，不要重做。"


def exhausted(how, text):
    if how not in ("failed", "done") or not text or re.search(r"rate[ _-]?limit|too many requests|限流|请求过于频繁", text, re.I):
        return False
    return delegations.quota_stop(text) or how == "failed" and chat_checks.classify(text)["kind"] == "quota"


QUOTA_PREFIXES = (
    "quota reached", "quota exceeded", "quota exhausted", "usage limit reached", "usage limit exceeded",
    "out of credits", "credit balance is too low", "upgrade your plan", "upgrade your subscription",
    "hit your ", "额度已用完", "额度已用尽", "额度用完", "额度用尽", "已达上限", "已达到上限", "已达使用上限", "已达到使用上限",
)


def body_started(text):
    # Keep only ambiguous streaming prefixes provisional, not ordinary prose such as “You can …”.
    part = text.lstrip().lower()
    if not part or exhausted("done", part):
        return False
    if len(part) > 80:
        return True
    for lead in ("individual ", "your ", "you've ", "you’ve ", "you have ", "you ", "您的", "你的"):
        if lead.startswith(part):
            return False
        if part.startswith(lead):
            part = part[len(lead):]
            break
    return not part.startswith("hit your ") and not any(p.startswith(part) for p in QUOTA_PREFIXES)


def clean(text, size=8000):
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)", "[已隐藏]", text, flags=re.S)
    text = re.sub(r"""(?i)\b(?:api[_-]?key|authorization|password|secret|[\w-]*token)\b["']?\s*[:=]\s*[^\r\n]+""", "[已隐藏]", text)
    return chat_checks.redact(text, size).replace("【现在的要求】", "原要求")


def snapshot(folder):
    """A private index protects the user's staged content. Linux keeps the exact tree under a Git ref."""
    end = time.monotonic() + 5
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")

    def git(*args, commands=None):
        return subprocess.run(["git", "-c", "core.quotePath=false", "-C", folder, *args], capture_output=True,
                              input=commands,
                              env=env, check=True, timeout=max(.01, end - time.monotonic())).stdout.decode("utf8", "replace").strip()

    listing = ""
    try:
        files = git("status", "--porcelain", "--untracked-files=all")
        if not files:
            return "检查点未创建，没有未提交的文件。"
        listing = "\n改动文件：\n" + "\n".join(clean(p, 180) for p in files.splitlines()[:100])
        with tempfile.TemporaryDirectory() as folder_tmp:
            env["GIT_INDEX_FILE"] = os.path.join(folder_tmp, "index")
            git("read-tree", "HEAD")
            git("add", "-A")
            tree = git("write-tree")
            # Tree objects have no creation date. Timestamped names sort after older UUID-only refs.
            names = git("for-each-ref", "--format=%(refname)", REF_PREFIX + "*").splitlines()
            owned = sorted(n for n in names if re.fullmatch(REF_PREFIX + r"(?:t[0-9]+-)?[a-f0-9]{32}", n))
            ref = REF_PREFIX + "t%d-" % time.time_ns() + uuid.uuid4().hex
            commands = ["create " + ref + " " + tree] + ["delete " + n for n in owned[:-(MAX_CHECKPOINTS - 1)]]
            git("update-ref", "--stdin", commands=("\n".join(commands) + "\n").encode("ascii"))
        return "检查点 " + ref + listing
    except (OSError, subprocess.SubprocessError):
        return "检查点未创建，请核对工作区。" + listing


def reset_at(quotas, tool, now):
    exhausted_windows = [(w.get("resets") or 0) for w in quotas.of(tool) if not w.get("group") and tool_policy.exhausted(w.get("used"))]
    return max(exhausted_windows) if exhausted_windows and min(exhausted_windows) > now else 0


def best(policy, quotas, tools, current):
    choices = []
    for tool in tools:
        if tool == current or not policy.allows(tool, True):
            continue
        used = tool_policy.usage(quotas.of(tool))
        if used is not None and not tool_policy.exhausted(used):
            choices.append((used, tool))
    if not choices:
        return "", 0
    used, tool = min(choices)
    return tool, 100 - used


def blocked(chat):
    return bool(chat.asks or chat.asking or chat.status == "confirm" or chat.closed or chat.closing_at is not None
                or chat.stopped_request == chat.request_number)


def automatic_action(chat, row, now):
    if (blocked(chat) or chat.status != "idle" or chat.auto_hop or row["state"] != "paused" or row.get("tried")
            or row.get("fired") or not 0 <= now - row["at"] <= DAY):
        return ""
    if row.get("suggest"):
        return "switch"
    return "wait" if row["resets"] > now else ""


class Journal:
    def __init__(self, data):
        self.path = os.path.join(data, "limit-recovery.json")
        self.rows = {}
        # New installations opt in. An existing file, including an explicit false,
        # keeps its saved preference.
        self.automatic = not os.path.exists(self.path)
        self.folders = set()
        try:
            with open(self.path, encoding="utf8") as stream:
                saved = json.load(stream)
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict) or not isinstance(saved.get("items"), dict):
            return
        self.automatic = saved.get("auto") is True
        for key, row in saved["items"].items():
            if not isinstance(row, dict) or not all(k in row for k in ("run", "tool", "state", "at", "resets", "prompt")):
                continue
            if row["state"] == "switching":
                row.update(state="failed", tried=True, error="电脑端已重启，请重试")
            self.rows[key] = row

    def set_automatic(self, enabled):
        self.automatic = enabled
        if not enabled:
            for row in self.rows.values():
                if row.get("auto_wait") and row["state"] == "waiting":
                    row.update(auto_wait=False, state="paused", tried=True)
        self.save()

    def stop(self, chat):
        chat.stopped_request = chat.request_number
        row = self.waiting(chat) or self.get(chat)
        if row and row["state"] in ("waiting", "paused"):
            row.update(state="paused", tried=True, auto_wait=False)
            self.save()
            return True
        return False

    def save(self):
        stream = tempfile.NamedTemporaryFile(mode="w", dir=os.path.dirname(self.path), encoding="utf-8", delete=False)
        try:
            with stream:
                json.dump(dict(auto=self.automatic, items=self.rows), stream, ensure_ascii=False)
            os.replace(stream.name, self.path)
        finally:
            try:
                os.unlink(stream.name)
            except FileNotFoundError:
                pass

    def get(self, chat):
        return self.rows.get(chat.tool + ":" + (chat.session or ""))

    def waiting(self, chat):
        # Keep the original key through the handshake so a new session cannot inherit the timer.
        row = self.rows.get(chat.tool + ":" + chat.limit_session)
        return row if row and row["state"] == "waiting" else None

    def put(self, chat, row):
        chat.limit_session = chat.session
        self.rows[chat.tool + ":" + chat.session] = row
        self.save()

    def clear(self, chat):
        if self.rows.pop(chat.tool + ":" + (chat.session or ""), None):
            self.save()

    def view(self, chat):
        row = self.get(chat)
        if not row or chat.closed:
            return {}
        return dict({k: row.get(k) for k in ("tool", "resets", "state", "run", "suggest", "remaining", "target", "error")},
                    auto=self.automatic)
