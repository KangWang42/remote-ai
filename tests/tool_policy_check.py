"""Exercise actual MCP chat setup, catalogs and selection with only local fake launchers."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from agent_build import compile_check
from made_up import Homes

here = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    root = Path(temp)
    exe = root / 'RemoteCliAgent.exe'
    compile_check('PolicyCheck', exe, [here / 'ToolPolicyCheck.cs'])
    homes = Homes(root)
    env = homes.environment(REMOTECLI_DATA=temp, TEST_LAUNCHES=str(root / 'calls'))
    tools = homes.stand_ins(root, queue=True)
    original = homes.codex_saved(root, '019a0000-0000-7000-8000-000000000001', '旧对话', 0)
    for name in 'claude codex agy gemini opencode cursor-agent qodercli cline pi kiro-cli copilot omp'.split():
        command = '@exit /b 1'
        if name in ('claude', 'codex', 'agy'):
            command = f'@"{sys.executable}" "{here / "chat_standin.py"}" {name} %*'
        if name == 'opencode':
            command = '@echo %*>>"%TEST_LAUNCHES%"\n@echo test/model'
        (tools / (name + '.cmd')).write_text(command + '\n', encoding='mbcs')
    env['PATH'] = str(tools) + os.pathsep + str(Path(os.environ['WINDIR']) / 'System32')
    subprocess.run([exe], env=env, cwd=root, check=True, timeout=55)
    assert not original.exists() and (homes.codex / 'archived_sessions' / original.name).is_file()
    print('disabled Codex history archived by stand-in')
