"""Windows agent contract, with real drivers and local protocol stand-ins, without a relay."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check
from made_up import Homes


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        exe = base / "EmptySwitchCheck.exe"
        compile_check("EmptySwitchCheck", exe, [ROOT / "tests/EmptySwitchCheck.cs"])
        homes = Homes(folder)
        tools = homes.stand_ins(folder)
        for name in ("agy", "codex"):
            (tools / (name + ".cmd")).write_text('@"%s" "%s" %s %%*\r\n' % (
                sys.executable, ROOT / "tests/chat_standin.py", name), encoding="mbcs")
        for case in sys.argv[1:] or ("switch", "starting", "continue", "read", "slow", "restart"):
            data = base / case
            data.mkdir()
            (data / "config.json").write_text(json.dumps(dict(RemoteEnabled=True, RemoteMaxMode="full",
                                                              RemoteDirs=["demo=" + str(data)])), encoding="utf-8")
            log = data / "prompts.jsonl"
            env = homes.environment(STANDIN_PROMPT_LOG=str(log), STANDIN_REFUSE_MODEL="test-refused")
            if case == "slow":
                env["STANDIN_WAITING"] = str(data / "waiting")
            if case == "starting":
                env["STANDIN_DELAY_SESSION"] = "1"
            env.update(REMOTECLI_DATA=str(data), PATH=str(tools) + ";" + os.environ["PATH"])
            result = subprocess.run([str(exe), str(data), case], env=env, timeout=20)
            assert result.returncode == 0
            if case == "slow":
                continue
            if case not in ("continue", "read"):
                assert not log.exists()
            else:
                # The original AGY request is also logged. Check the receiving Codex turn.
                entries = map(json.loads, log.read_text(encoding="utf-8").splitlines())
                text, = [entry["text"] for entry in entries if entry["tool"] == "codex"]
                assert "【对话交接】" in text and "first request" in text and "agy只读回复" in text


if __name__ == "__main__":
    main()
