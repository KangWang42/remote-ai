"""Exercise the Windows idle paths with isolated histories and counted expensive operations."""
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check


def main():
    with tempfile.TemporaryDirectory(prefix="remote-ai-idle-") as folder:
        root = Path(folder)
        for name in ("first", "second"):
            home = root / name
            home.mkdir()
            with sqlite3.connect(home / "conversation_summaries.db") as db:
                db.execute("""CREATE TABLE conversation_summaries
                    (conversation_id, title, preview, last_modified_time, workspace_uris, status,
                     not_fully_idle, parent_conversation_id, killed)""")
                db.execute("INSERT INTO conversation_summaries VALUES (?, ?, '', '', '', '', 0, '', 0)",
                           ("12345678-1234-1234-1234-123456789abc", name))
            db.close()
        exe = root / "node.exe"
        compile_check("IdleBackendCheck", exe, [ROOT / "tests/IdleBackendCheck.cs"])
        subprocess.run([str(exe), str(root)], check=True, timeout=60)


if __name__ == "__main__":
    main()
