"""Whether the owner has every permission request of a conversation with full permission answered with yes
(the Windows program's AutoApprove.cs). On until the owner turns it off; a file that cannot be read counts as off."""
import json
import os
import threading

KINDS = ("tool", "command", "edit")       # a question, a plan or this program's own confirmation stays the owner's


class AutoApprove:
    def __init__(self, data):
        self.file = os.path.join(data, "auto-approve.json")
        self.gate = threading.Lock()
        self.on = not os.path.exists(self.file)
        try:
            with open(self.file, encoding="utf-8") as stream:
                row = json.load(stream)
            self.on = isinstance(row, dict) and row.get("on") is True
        except (OSError, ValueError):
            pass

    def set(self, value):
        if type(value) is not bool:
            raise ValueError("请选择是否自动同意")
        with self.gate:
            temporary = self.file + ".tmp"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"on": value}, stream)
            os.replace(temporary, self.file)
            self.on = value

    def allows(self, mode, kind):
        return self.on and kind in KINDS and mode not in ("read", "edit")
