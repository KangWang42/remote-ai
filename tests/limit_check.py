"""Run real chat drivers against local stand-ins. The git case clones a local repository without modifying it."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check
from made_up import Homes


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        base = Path(root)
        exe = base / 'LimitCheck.exe'
        compile_check('LimitCheck', exe, [ROOT / 'tests/LimitCheck.cs'])
        homes = Homes(root)
        tools = homes.stand_ins(root)
        for tool in ('claude', 'codex'):
            (tools / (tool + '.cmd')).write_text('@"%s" "%s" %s %%*\r\n' % (
                sys.executable, ROOT / 'tests/chat_standin.py', tool), encoding='mbcs')
        cases = sys.argv[1:] or ('self-approve thinking read-first prose approve silent split thought-limit activity stop-transfer close-transfer refresh hard soft rate team legacy legacy-ok model interrupt close refuse exit second soft-second race after wait cancel restart stale unknown auto auto-second auto-manual auto-off auto-unknown '
                               'auto-none auto-confirm auto-question auto-stop auto-disable '
                               'child no-checkpoint due-folder due-start due-init due-busy due-target due-new due-off due-expired').split()
        for case in cases:
            data = base / case
            data.mkdir()
            project = data / 'project'
            project.mkdir()
            if case == 'git':
                repo = Path(os.environ.get('LIMIT_TEST_REPO', ROOT)).resolve(strict=True)
                subprocess.run(['git', 'clone', '--shared', '--local', '--no-checkout', str(repo), str(project)], check=True)
                subprocess.run(['git', '-c', 'core.hooksPath=NUL' if os.name == 'nt' else 'core.hooksPath=/dev/null',
                                'checkout', '--detach', 'HEAD'], cwd=project, check=True)
                (project / 'pending.txt').write_text('pending edit\n', 'utf-8')
            log = data / 'log.jsonl'
            (data / 'config.json').write_text(json.dumps(dict(RemoteEnabled=True, RemoteMaxMode='full',
                                                RemoteDirs=['demo=' + str(project)])), encoding='utf-8')
            env = homes.environment(REMOTECLI_DATA=str(data), STANDIN_PROMPT_LOG=str(log), LIMIT_CASE=case,
                                    STANDIN_USAGE_LOG=str(data / "usage.jsonl"),
                                    STANDIN_REFUSE_MODEL='test-refused', GIT_CEILING_DIRECTORIES=str(base))
            env.update(GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid',
                       GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid')
            env['PATH'] = str(tools) + os.pathsep + os.environ['PATH']
            subprocess.run([exe, case, data], cwd=data, env=env, check=True, timeout=35)
            rows = [json.loads(line) for line in log.read_text('utf-8').splitlines()]
            if case.startswith('due-'):
                assert sum(r['text'] == '继续' for r in rows) == int(case in ('due-folder', 'due-start', 'due-init', 'due-busy', 'due-target'))
            if case in ('wait', 'restart', 'cancel', 'stale', 'close', 'interrupt'):
                assert sum(r['text'] == '继续' for r in rows) == int(case in ('wait', 'restart'))
            if case in ('race', 'auto-second'):
                assert sum(r['tool'] == 'codex' for r in rows) == 1
            if case.startswith('auto'):
                assert sum(r['text'] == '继续' for r in rows) == int(case in ('auto-off', 'auto-manual', 'auto-unknown'))
                assert sum(r['tool'] == 'codex' for r in rows) == int(case in ('auto', 'auto-second'))
            if case == 'git':
                prompt = rows[-1]['text']
                assert 'pending.txt' in prompt
                ref = next(w for w in prompt.split() if w.startswith('refs/remote-ai/checkpoints/'))
                assert subprocess.check_output(['git', 'show', ref + ':pending.txt'], cwd=project, env=env).strip() == b'pending edit'


if __name__ == '__main__':
    main()
