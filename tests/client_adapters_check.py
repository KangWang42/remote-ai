"""End-to-end verification of P0-P3 multi-client adapter modules (AcpDialects, AcpChat, PiChat,
ProgramStatus OSC 7501, WorkspaceTrust, TuiAdaptation, ForeignSqlite, SharedServerPool, Quotas)."""
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import agent_build

ACP_STANDIN = r'''
import json, os, sys

args = sys.argv[1:]
if args == ["models"]:
    print("opencode/fast-1")
    print("opencode/pro-2")
    sys.exit(0)

# Determine simulated tool from launch args / env
if "OPENCODE_CLIENT" in os.environ:
    tool = "opencode"
elif "--disable-auto-update" in args:
    tool = "cursor"
elif os.environ.get("CLINE_SESSION_BACKEND_MODE") == "local":
    tool = "cline"
elif "NO_BROWSER" in os.environ:
    tool = "gemini"
elif "--acp" in args and "COPILOT_ALLOW_ALL" not in os.environ and "COPILOT_ASSISTED_APPROVAL" not in os.environ:
    tool = "copilot"
elif "--acp" in args:
    # Copilot env was NOT scrubbed! Fail loudly.
    sys.stderr.write("COPILOT_ASSISTED_APPROVAL not scrubbed\n")
    sys.exit(2)
else:
    tool = "agy"

isolated = any(a == "--gemini-dir" for a in args)

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def recv():
    line = sys.stdin.readline()
    return json.loads(line) if line else None

while True:
    msg = recv()
    if msg is None:
        break
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentCapabilities": {"promptCapabilities": {"image": True}}}})
    elif method == "session/new":
        if tool == "agy" and isolated:
            models = [{"value": "isolated-ok", "name": "Isolated OK"}]
        elif tool == "gemini":
            models = [{"value": "gemini-3-pro", "name": "Gemini 3 Pro"}]
        else:
            models = [{"value": "default-model", "name": "Default"}]
        cfg = [{"id": "model", "category": "model", "currentValue": models[0]["value"], "options": models}]
        if tool == "copilot":
            cfg.append({"id": "allow_all", "category": "permissions", "currentValue": "off", "options": [
                {"value": "off", "name": "Ask"}, {"value": "auto", "name": "Auto"}, {"value": "on", "name": "On"}
            ]})
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "11111111-2222-3333-4444-555555555555", "configOptions": cfg}})
    elif method == "session/set_config_option":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/prompt":
        if tool == "opencode":
            send({"jsonrpc": "2.0", "id": 101, "method": "elicitation/create", "params": {
                "mode": "form", "message": "Pick mode",
                "requestedSchema": {"properties": {"choice": {"type": "string", "title": "Choose one", "enum": ["alpha", "beta"]}}}
            }})
            ans = recv()
            assert ans["result"]["action"] == "accept" and ans["result"]["content"]["choice"] == "beta"
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "t1", "kind": "execute", "title": "run",
                "status": "completed", "rawOutput": {"output": "boom", "metadata": {"exit": 2}}
            }}})
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif tool == "cursor":
            send({"jsonrpc": "2.0", "id": 102, "method": "cursor/update_todos", "params": {"todos": []}})
            assert recv()["result"] == {}
            send({"jsonrpc": "2.0", "id": 103, "method": "cursor/ask_question", "params": {
                "questions": [{"id": "q1", "prompt": "Pick framework?", "options": [{"id": "optA", "label": "Preact"}]}]
            }})
            ans = recv()
            assert ans["result"]["outcome"]["outcome"] == "answered"
            send({"jsonrpc": "2.0", "id": 104, "method": "cursor/create_plan", "params": {"plan": "Step 1: build"}})
            assert recv()["result"]["outcome"]["outcome"] == "accepted"
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif tool == "cline":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "execute", "title": "run",
                "status": "completed", "rawInput": {"commands": ["echo hi"]},
                "rawOutput": [{"result": "[Command exited with code 1]\nfail line", "success": False}]
            }}})
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif tool == "copilot":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "cp1", "kind": "execute", "title": "run",
                "status": "completed",
                "rawOutput": {"content": "hello\n<shellId: s1 completed with exit code 0>", "contents": [{"type": "shell_exit", "exitCode": 0}]},
                "content": [{"type": "content", "content": {"type": "text", "text": "hello\n<shellId: s1 completed with exit code 0>"}}]
            }}})
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif tool == "gemini":
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": 429, "message": "Resource exhausted"}})
        elif tool == "agy":
            send({"jsonrpc": "2.0", "id": 105, "method": "session/request_permission", "params": {
                "toolCall": {"toolCallId": "interaction_1", "title": "Continue deployment?"},
                "options": [{"optionId": "yes", "name": "Yes"}, {"optionId": "no", "name": "No"}]
            }})
            ans = recv()
            assert ans["result"]["outcome"]["optionId"] == "yes"
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
'''

PI_STANDIN = r'''
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    t = msg.get("type")
    if t == "get_available_models":
        send({"type": "response", "command": "get_available_models", "success": True,
              "data": {"models": [{"provider": "anthropic", "id": "claude-sonnet", "name": "Claude Sonnet"}]}})
    elif t == "get_state":
        send({"type": "response", "command": "get_state", "success": True,
              "data": {"sessionId": "pi-sess-01", "sessionFile": "/tmp/pi.jsonl", "isStreaming": False, "isCompacting": False}})
    elif t == "prompt":
        send({"type": "extension_ui_request", "id": 7, "method": "confirm", "title": "Run tool?", "message": "ls"})
        reply = json.loads(sys.stdin.readline())
        assert reply["type"] == "extension_ui_response" and reply["confirmed"] is True
        send({"type": "tool_execution_start", "toolCallId": "tc1", "toolName": "bash", "args": {"command": "ls"}})
        send({"type": "tool_execution_end", "toolCallId": "tc1", "toolName": "bash", "result": "ok", "isError": False})
        send({"type": "message_start", "message": {"role": "assistant", "content": []}})
        send({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "Hello Pi"}})
        send({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hello Pi"}]}})
        send({"type": "agent_end"})
'''

RPC_ECHO_STANDIN = r'''
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    sid = (msg.get("params") or {}).get("sessionId", "")
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "ok": True}}) + "\n")
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"pong": sid}}) + "\n")
    sys.stdout.flush()
'''


def make_cmd(folder: Path, name: str, script: str) -> Path:
    py = folder / (name + ".py")
    py.write_text(script.lstrip(), encoding="utf-8")
    cmd = folder / (name + ".cmd")
    cmd.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0{py.name}" %*\r\n', encoding="utf-8")
    return cmd


def main():
    with tempfile.TemporaryDirectory(prefix="remote-ai-adapters-") as tmp:
        root = Path(tmp)
        exe = root / "ClientAdaptersCheck.exe"
        agent_build.compile_check("ClientAdaptersCheck", exe, extra=[str(ROOT / "tests" / "ClientAdaptersCheck.cs")])

        acp_cmd = make_cmd(root, "acp_standin", ACP_STANDIN)
        pi_cmd = make_cmd(root, "pi_standin", PI_STANDIN)
        rpc_cmd = make_cmd(root, "rpc_standin", RPC_ECHO_STANDIN)

        db_path = root / "test.db"
        con = sqlite3.connect(str(db_path))
        con.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, title TEXT)")
        con.executemany("INSERT INTO sessions VALUES (?, ?)", [(1, "first"), (2, "second")])
        con.commit()
        con.close()

        ws_forward = str((root / "ws").resolve()).replace("\\", "/")
        oc_db = root / "opencode.db"
        oc = sqlite3.connect(str(oc_db))
        try:
            oc.execute("CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, slug TEXT, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER, time_archived INTEGER)")
            oc.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)")
            oc.execute("CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)")
            oc.execute("INSERT INTO session VALUES (?, 'p1', NULL, 's1', ?, 'Fix SQLite scanner', 1700000001000, 1700000009000, NULL)", ("ses_0123456789abcdef", ws_forward))
            oc.execute("INSERT INTO session VALUES (?, 'p1', 'ses_0123456789abcdef', 's2', ?, 'Subagent child', 1700000002000, 1700000008000, NULL)", ("ses_subagent00000001", ws_forward))
            oc.execute("INSERT INTO session VALUES (?, 'p1', NULL, 's3', ?, 'Archived task', 1700000003000, 1700000007000, 1700000007500)", ("ses_archived00000001", ws_forward))
            oc.execute("INSERT INTO message VALUES ('m1', 'ses_0123456789abcdef', 1700000001100, 1700000001100, '{\"role\":\"user\"}')")
            oc.execute("INSERT INTO message VALUES ('m2', 'ses_0123456789abcdef', 1700000002100, 1700000002100, '{\"role\":\"assistant\"}')")
            oc.execute("INSERT INTO part VALUES ('p1', 'm1', 'ses_0123456789abcdef', 1700000001100, 1700000001100, '{\"type\":\"text\",\"text\":\"Check the scanner\"}')")
            oc.execute("INSERT INTO part VALUES ('p2', 'm2', 'ses_0123456789abcdef', 1700000002100, 1700000002100, '{\"type\":\"reasoning\",\"text\":\"Inspecting DB\"}')")
            oc.execute("INSERT INTO part VALUES ('p3', 'm2', 'ses_0123456789abcdef', 1700000002200, 1700000002200, '{\"type\":\"tool\",\"tool\":\"bash\",\"state\":{\"input\":{\"command\":\"git status\"},\"output\":\"clean\"}}')")
            oc.execute("INSERT INTO part VALUES ('p4', 'm2', 'ses_0123456789abcdef', 1700000002300, 1700000002300, '{\"type\":\"text\",\"text\":\"Scanner verified.\"}')")
            oc.commit()
        finally:
            oc.close()

        subprocess.run([str(exe), str(root), str(acp_cmd), str(pi_cmd), str(rpc_cmd), str(db_path), str(oc_db)], check=True)


if __name__ == "__main__":
    main()
