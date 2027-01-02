"""Persistent automatic team archive policy."""
import json
import os
import threading

ALLOWED = ("0", "1", "3", "7")


class AutoArchive:
    def __init__(self, data):
        self.file = os.path.join(data, "auto-archive.json")
        self.gate = threading.Lock()
        self.days = 1
        try:
            with open(self.file, encoding="utf-8") as stream:
                row = json.load(stream)
            value = row.get("days") if isinstance(row, dict) else None
            if value in ALLOWED:
                self.days = int(value)
        except (OSError, ValueError, TypeError):
            pass

    def set(self, value):
        if value not in ALLOWED:
            raise ValueError("自动归档天数只能是 0、1、3 或 7")
        with self.gate:
            temporary = self.file + ".tmp"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"days": value}, stream)
            os.replace(temporary, self.file)
            self.days = int(value)
