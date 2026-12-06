"""Run native aggregation, notification and computer-update state fixtures without an Android device.

    python tests/android_aggregate_check.py --jdk <existing JDK directory>
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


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
