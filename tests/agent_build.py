"""Builds a check program together with the Windows agent's sources, with the C# compiler that ships with Windows.
The list of the agent's sources is kept here once (agent-windows/build.ps1 keeps the one for the program itself)."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
AGENT = ["RemoteCliAgent", "AutoApprove", "ProcessText", "WorkspaceSnapshot", "RelayLink", "RouteDiscovery", "GitReview", "CheckpointSafety", "LimitRecovery", "ToolPolicy", "BotMemory", "Antigravity", "AntigravityDesktop", "Chats", "TurnFailures", "ApprovalDetail", "ClaudePermissions", "CodexSessions", "ExternalSessions", "SessionLocks", "Transcripts", "Reach", "Outbox", "Running", "Stats", "Timing", "Schedules", "Robots", "Chains", "Marks", "Handovers", "TaskLinks", "CodexExecLinks", "AgyExecLinks",
         "ClaudeRelay", "Folders", "FileTransfers", "FileOperations", "Removal", "CodexQueue", "DesktopAdapters", "Ways", "CodexDesktopControl", "Tools", "AcpChat", "AcpDialects", "PiChat", "ProgramStatus", "TerminalTitleStatus", "StatusAdjudicator", "WorkspaceTrust", "TuiAdaptation", "ForeignSqlite", "SharedServerPool", "Quotas", "CodexApiBalance", "CodexModels", "TaskGoals", "Teams", "Panel", "Models", "Peers", "Consultations", "Delegations", "Closer", "Crew", "FileSearch", "Worktrees",
         "Organizer", "OrganizeHistory", "OrganizeSource", "TitleRules", "CodexOrganizer", "ClaudeOrganizer", "AgyOrganizer", "ApiOrganizer", "Attachments"]
REFERENCES = ["System.Management", "System.Net.Http", "System.Web.Extensions", "System.Web", "System.Security"]


def compile_check(main, exe, extra=(), references=(), resources=()):
    """Compiles the agent's sources and `extra` (paths, or names of files in agent-windows/) into `exe`, entering at `main`."""
    sources = [str(ROOT / "agent-windows" / (name + ".cs")) for name in AGENT]
    for one in extra:
        sources.append(str(one) if ("/" in str(one) or "\\" in str(one)) else str(ROOT / "agent-windows" / (one + ".cs")))
    subprocess.run([str(COMPILER), "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
                    *["/reference:" + name + ".dll" for name in REFERENCES + list(references)],
                    *["/resource:" + str(path) + "," + name for path, name in resources],
                    "/main:" + main, "/out:" + str(exe), *dict.fromkeys(sources)], check=True)


def built_agent(folder=None):
    """The agent's program for a check that runs it: in `folder`, or the one agent-windows/build.ps1 leaves in
    agent-windows/bin, which has to be newer than its sources: a check of an older one says nothing about them."""
    program = Path(folder or ROOT / "agent-windows" / "bin").resolve() / "RemoteCliAgent.exe"
    if not folder:
        built = program.stat().st_mtime if program.exists() else 0
        newer = [name + ".cs" for name in AGENT if (ROOT / "agent-windows" / (name + ".cs")).stat().st_mtime > built]
        if newer:
            raise SystemExit("%s 早于源码（%s），请先运行 agent-windows\\build.ps1，或指定另一个构建目录" % (program, "、".join(newer[:5])))
    return program
