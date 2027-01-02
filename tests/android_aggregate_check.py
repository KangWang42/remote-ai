"""Run native aggregation, notification and computer-update state fixtures without an Android device.

    python tests/android_aggregate_check.py --jdk <existing JDK directory>
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def state_check(root, output):
    cases = json.loads((root / "tests/work_state_cases.json").read_text(encoding="utf-8"))
    code = ["package io.github.kangwang42.remotecli;", "import java.util.*;", "class WorkStateCheck {",
            "public static void main(String[] args) {"]
    def check(name, expected, *args):
        values = ', '.join(json.dumps(v, ensure_ascii=False) for v in args)
        code.append('if (!Objects.equals(WorkState.%s(%s), %s)) throw new AssertionError("%s case %d");'
                    % (name, values, json.dumps(expected, ensure_ascii=False), name, len(code) - 3))
    for item, result in cases['team']:
        check('team', result, item['state'], item.get('phase'), item.get('status'), bool(item.get('confirm')),
              bool(item.get('waiting_question')), item.get('task_counts', {}).get('waiting', 0))
    for item, result in cases['robot']:
        check('robot', result, item['state'], (item.get('last') or {}).get('state'), item['on'])
    for item, result in cases['chat']:
        check('chat', result, item.get('needs'), item['busy'], item.get('activeTasks', 0), (item.get('limit') or {}).get('state'), bool(item.get('open')))
    for status, at, days, now, result in cases['aged']:
        code.append('if (WorkState.aged(%s, %dL, %d, %dL) != %s) throw new AssertionError("aged %s");' % (json.dumps(status), at, days, now, str(result).lower(), status))
    for status, at, seen, now, result in cases['fresh']:
        code.append('if (WorkState.fresh(%s, %dL, %dL, %dL) != %s) throw new AssertionError("fresh %s %d %d");' % (json.dumps(status), at, seen, now, str(result).lower(), status, at, now))
    for kind in ('title', 'said'):
        for text, result in cases[kind]:
            check(kind, result, text)
    for one, other, result in cases['same']:
        check('sameGoal', result, one, other)
    code.append('''AggregateSessions.Entry task = AggregateSessions.Entry.teamCard("t", "a", "优化观影线路", "lead", "running", "", "", 1, false, null, null, null);
        List<AggregateSessions.Entry> entries = new ArrayList<>(); entries.add(task);
        for (int i = 0; i < 5; i++) {
            String id = "m" + i;
            task.roles.put("codex:" + id, i == 0 ? "领队" : i == 1 ? "前任领队" : "成员");
            entries.add(new AggregateSessions.Entry(false, id, "b", "成员", "codex", "", "", "busy", true, "cli", "", "", false, 1));
        }
        List<AggregateSessions.Project> projects = AggregateSessions.projects(Arrays.asList("a", "b"), entries);
        if (task.members.size() != 5 || projects.get(0).active.size() != 1 || !projects.get(1).active.isEmpty()) throw new AssertionError("fold");
        AggregateSessions.Thing a = new AggregateSessions.Thing("a", "", task, task.kind(null));
        AggregateSessions.Thing b = new AggregateSessions.Thing("b", "", task, task.kind(null));
        AggregateSessions.Board board = AggregateSessions.board(Arrays.asList(a, a, b), "", false);
        if (board.counts.running != 2 || board.running.size() != 2) throw new AssertionError("computer + id");
        b.offline = true;
        if (WorkState.counts(Arrays.asList(a, b)).running != 1) throw new AssertionError("offline");
        task.teamConfirm = true;
        if (WorkState.counts(Arrays.asList(a, b)).waiting != 2) throw new AssertionError("waiting");
        task.archived = true;
        if (WorkState.counts(Arrays.asList(a)).waiting != 1) throw new AssertionError("shelved waiting");
        System.out.println("WorkState shared cases, about, grouping and counts passed");
    }}''')
    path = Path(output) / "WorkStateCheck.java"
    path.write_text("\n".join(code), encoding="utf-8")
    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk", default=os.environ.get("JAVA_HOME"))
    args = parser.parse_args()
    if not args.jdk:
        parser.error("Pass --jdk with the existing JDK directory")
    root = Path(__file__).resolve().parents[1]
    # The CI runner is Linux; the official build machine is Windows. Name the JDK tools
    # for the host instead of assuming the .exe suffix of the latter.
    suffix = ".exe" if os.name == "nt" else ""
    javac = Path(args.jdk) / ("bin/javac" + suffix)
    java = Path(args.jdk) / ("bin/java" + suffix)
    with tempfile.TemporaryDirectory(prefix="remote-cli-aggregate-") as output:
        subprocess.run([str(javac), "-J-Duser.language=en", "-Xlint:-options", "--release", "8", "-encoding", "UTF-8", "-d", output,
                        state_check(root, output), str(root / "android/src/io/github/kangwang42/remotecli/WorkState.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/AggregateSessions.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/Watch.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/ComputerUpdate.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/DesktopProtocol.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/ComputerIdentity.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/ConnectionHealth.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/RouteSelector.java"),
                        str(root / "tests/RouteSelectorCheck.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/ShellGrants.java"),
                        str(root / "tests/ShellGrantsCheck.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/QuotaLines.java"), str(root / "tests/QuotaLinesCheck.java"),
                        str(root / "android/src/io/github/kangwang42/remotecli/StatsRollup.java"), str(root / "tests/StatsRollupCheck.java"),
                        str(root / "tests/ConnectionHealthCheck.java"),
                        str(root / "tests/DesktopProtocolCheck.java"),
                        str(root / "tests/AggregateSessionsCheck.java"), str(root / "tests/WatchCheck.java"),
                        str(root / "tests/ComputerUpdateCheck.java")], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.WorkStateCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.AggregateSessionsCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.WatchCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.ComputerUpdateCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.DesktopProtocolCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.ConnectionHealthCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.RouteSelectorCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.ShellGrantsCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.QuotaLinesCheck"], check=True)
        subprocess.run([str(java), "-cp", output, "io.github.kangwang42.remotecli.StatsRollupCheck"], check=True)


if __name__ == "__main__":
    main()
