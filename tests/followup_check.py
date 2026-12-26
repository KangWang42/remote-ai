"""Deterministic barriers for steering, interrupt and back-to-back turns. No real tool or session."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agent_build import ROOT, compile_check


def driver(tool):
    def emit(**data):
        print(json.dumps(data), flush=True)

    def wait(name):
        while not Path(name).exists():
            time.sleep(.01)

    def note(method, **params):
        emit(method=method, params=dict(threadId=session, **params))

    session = "12345678-1234-4000-8000-000000000001"
    turn = 0
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        if tool == "claude":
            if msg["type"] == "user":
                if msg["message"]["content"] == "original":
                    emit(type="system", subtype="status", status="compacting")
                    wait("compacted")
                    emit(type="system", subtype="compact_boundary")
                elif msg["message"]["content"] == "steer":
                    emit(type="system", subtype="status", status="compacting")
                    emit(type="system", subtype="status", status=None)
                emit(type="user", message=msg["message"])
            elif msg["request"]["subtype"] == "interrupt":
                wait("finish")
                emit(type="result", subtype="error_during_execution", is_error=True)
            continue
        method, args, num = msg["method"], msg.get("params"), msg.get("id")
        if method in ("thread/start", "thread/resume"):
            emit(id=num, result={"thread": {"id": session}})
        elif method in ("turn/start", "turn/steer"):
            if method == "turn/start":
                turn += 1
                Path(f"start-{turn}").touch()
                if turn == 2:
                    wait("start-reply")
                if turn == 3:
                    wait("late-start")
                emit(id=num, result={"turn": {"id": str(turn)}})
                note("turn/started", turn={"id": str(turn)})
            else:
                assert args["expectedTurnId"] == str(turn)
                if args["clientUserMessageId"] == "closing":
                    emit(id=num, error={"code": -32600, "message": "expected active turn id"})
                    note("turn/completed", turn={"id": str(turn), "status": "completed"})
                    continue
                emit(id=num, result={"turnId": str(turn)})
            note("item/started", turnId=str(turn), item={"type": "userMessage", "id": args["clientUserMessageId"],
                                                       "clientId": args["clientUserMessageId"], "content": args["input"]})
            if turn == 2 and method == "turn/start":
                note("turn/completed", turn={"id": "1", "status": "interrupted"})
        elif method == "turn/interrupt":
            emit(id=num, result={})
            wait("finish")
            note("turn/completed", turn={"id": str(turn), "status": "completed"})
        elif num is not None:
            emit(id=num, result={})


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        exe = root / "check.exe"
        compile_check("FollowupCheck", exe, [ROOT / "tests/FollowupCheck.cs"])
        for tool in ("codex", "claude"):
            work = root / tool
            work.mkdir()
            launcher = root / (tool + ".cmd")
            launcher.write_text(f'@"{sys.executable}" "{Path(__file__).resolve()}" {tool}\r\n', encoding="mbcs")
            subprocess.run([exe, tool, launcher, work], timeout=30, check=True,
                           env=dict(os.environ, CODEX_HOME=str(work), CLAUDE_CONFIG_DIR=str(work)))


if __name__ == "__main__":
    driver(sys.argv[1]) if len(sys.argv) > 1 else main()
