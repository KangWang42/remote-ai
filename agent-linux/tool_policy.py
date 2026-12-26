"""Per-computer tool choices. Only a failed chat turn can indicate a missing login."""
import json
import os
import re
import tempfile
import time

LABELS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "qoder": "Qoder", "cline": "Cline", "pi": "Pi"}
MODES = ("auto", "manual", "off")
LOGIN = re.compile(r"\b(?:not logged in|login required|please log in|not signed in|authentication_required)\b|未登录|请先登录", re.I)


class Refused(ValueError):
    """A policy explanation safe to show to the user."""


def installed(path):
    if not path or not os.path.isfile(path) or not os.access(path, os.X_OK):
        return False
    if not path.lower().endswith((".cmd", ".bat")):
        return True
    try:
        with open(path, encoding="utf-8", errors="ignore") as stream:
            target = re.search(r'%(?:~dp0|dp0%)[\\/]*(node_modules[\\/][^"\r\n]+)', stream.read(), re.I)
        return not target or os.path.isfile(os.path.join(os.path.dirname(path), target.group(1).replace("\\", os.sep)))
    except OSError:
        return False


class Policy:
    def __init__(self, data, find):
        self.path = os.path.join(data, "tool-policy.json")
        self.find = find
        self.signed_out = {}
        self.modes = {}
        try:
            with open(self.path, encoding="utf-8") as stream:
                saved = json.load(stream)
        except (OSError, ValueError):
            return
        if isinstance(saved, dict):
            self.modes = {k: v for k, v in saved.items() if k in LABELS and v in MODES}

    def mode(self, tool):
        return self.modes.get(tool, "auto" if tool in ("claude", "codex") else "manual")

    def installed_tools(self):
        return [tool for tool in LABELS if installed(self.find(tool))]

    def login_state(self, tool):
        return "signed_out" if self.signed_out.get(tool, 0) > time.time() else "ready"

    def state(self, tool):
        if tool not in LABELS or not installed(self.find(tool)):
            return "missing"
        return self.login_state(tool)

    def allows(self, tool, automatic=False):
        if automatic:
            return self.mode(tool) == "auto" and self.state(tool) == "ready"
        return self.mode(tool) != "off" and self.state(tool) != "missing"

    def chats(self, automatic=False):
        return [tool for tool in LABELS if self.allows(tool, automatic)]

    def require(self, tool, automatic=False):
        if self.allows(tool, automatic):
            return self.find(tool)
        if self.mode(tool) == "off":
            reason = "已停用，请先在设置中启用"
        elif self.state(tool) == "missing":
            reason = "未安装，请先安装"
        elif self.mode(tool) == "manual":
            reason = "仅限手动使用"
        else:
            reason = "未登录，请先在电脑上登录"
        others = [LABELS[name] for name in self.chats(automatic) if name != tool and self.state(name) == "ready"]
        suggestion = "，或改用 " + "、".join(others) if others else "，请留在当前对话"
        raise Refused(LABELS.get(tool, "该工具") + reason + suggestion)

    def change(self, tool, mode):
        if tool not in LABELS or mode not in MODES:
            raise Refused("请选择工具和使用方式")
        updated = dict(self.modes)
        updated[tool] = mode
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        temporary = tempfile.NamedTemporaryFile(mode="w", dir=folder, encoding="utf-8", delete=False)
        try:
            with temporary:
                json.dump(updated, temporary)
            os.replace(temporary.name, self.path)
        except BaseException:
            os.unlink(temporary.name)
            raise
        self.modes = updated

    def observe(self, tool, outcome, error):
        if outcome == "done":
            self.signed_out.pop(tool, None)
        elif outcome == "failed" and LOGIN.search(error or ""):
            self.signed_out[tool] = time.time() + 300

    def report(self, inventory=None):
        # Reuse the heartbeat's file scan. Login changes still appear on the next report.
        if inventory is None:
            inventory = self.installed_tools()
        return {tool: {"mode": self.mode(tool), "state": self.login_state(tool) if tool in inventory else "missing"}
                for tool in LABELS}


def usage(windows):
    now = time.time()
    return max((float(w["used"]) for w in windows or [] if not w.get("group") and "used" in w
                and (not w.get("resets") or w["resets"] > now)), default=None)


def exhausted(used):
    return used is not None and used >= 99.5
