"""Compiles and runs isolated Windows C# unit tests for Remote AI v2 backend modules:
- LimitRecovery (auto-resume arming, expired-window anti-loop, quota-aware failover, portable handoff)
- CheckpointSafety (shared workspace isolation, read-only side-chat allowance, provider rollback guard)
- BotMemory (SOUL.md/MEMORY.md persistence, silent-forget auto-restore, explicit Forget)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT = os.path.join(ROOT, "agent-windows")
CSC = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")

HARNESS_CS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using RemoteCli;

public static class V2BackendHarness {
    static void Assert(bool cond, string msg) {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main(string[] args) {
        string tmpDir = args[0];

        // 1. LimitRecovery tests
        var lr = new LimitRecovery();
        // Expired reset window must be rejected (prevents retry loop)
        Assert(lr.Arm("t1", "claude", "r1", 10000, 9000, true, 10000) == null, "expired window must not arm");
        // Valid future reset arms cleanly and fires exactly once when due
        var armed = lr.Arm("t1", "claude", "r1", 10000, 20000, true, 10000);
        Assert(armed != null && armed.DeliveryId.StartsWith("limit-resume:t1:r1:"), "valid arm failed");
        Assert(lr.NextWakeAtMs() == 20000, "next wake hint mismatch");
        Assert(lr.TakeDue(19999).Count == 0, "should not fire early");
        var due = lr.TakeDue(20000);
        Assert(due.Count == 1 && due[0].TerminalId == "t1", "should fire at resetAt");
        Assert(lr.TakeDue(25000).Count == 0, "must not fire twice");

        // Failover selection picks lowest primary pool usage <90%
        var quotas = new List<Dictionary<string, object>> {
            new Dictionary<string, object> {
                { "tool", "claude" },
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 98.0 } } } }
            },
            new Dictionary<string, object> {
                { "tool", "codex" },
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 25.0 } } } }
            },
            new Dictionary<string, object> {
                { "tool", "agy" },
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 60.0 } } } }
            }
        };
        var pick = LimitRecovery.PickFailoverTool("claude", new[] { "claude", "codex", "agy" }, quotas);
        Assert(pick != null && pick.Tool == "codex", "expected codex as lowest-usage failover");

        // Portable handoff keeps first turn + recent turns + full new prompt intact
        var turns = new List<KeyValuePair<string, string>> {
            new KeyValuePair<string, string>("user", "INITIAL GOAL: refactor auth"),
            new KeyValuePair<string, string>("assistant", new string('A', 3000)),
            new KeyValuePair<string, string>("assistant", "RECENT RESULT: middleware done")
        };
        string handoff = LimitRecovery.BuildPortableHandoff("claude", turns, "Finish unit tests now", 2400);
        Assert(handoff.Contains("INITIAL GOAL: refactor auth"), "handoff must preserve initial ask");
        Assert(handoff.Contains("RECENT RESULT: middleware done"), "handoff must preserve recent turn");
        Assert(handoff.Contains("Finish unit tests now"), "handoff must never truncate new prompt");

        // 2. CheckpointSafety tests
        var v1 = CheckpointSafety.CheckRestoreIsolation("t1", @"D:\repo", false, false, false, true, null);
        Assert(!v1.Allowed, "must reject when conversation rollback requested but unsupported");

        var v2 = CheckpointSafety.CheckRestoreIsolation("t1", @"D:\repo", true, false, true, false, null);
        Assert(!v2.Allowed, "must reject non-worktree when isolation required");

        var activeUsers = new[] {
            new CheckpointSafety.ActiveWorkspaceUser { TerminalId = "t2", Folder = @"D:\repo", Mode = "read", Running = true, ReadOnlySideChat = true }
        };
        var v3 = CheckpointSafety.CheckRestoreIsolation("t1", @"D:\repo", false, false, true, false, activeUsers);
        Assert(v3.Allowed, "read-only side chat must not block restore");

        var busyWriter = new[] {
            new CheckpointSafety.ActiveWorkspaceUser { TerminalId = "t3", Folder = @"D:\repo\sub", Mode = "edit", Running = true, ReadOnlySideChat = false }
        };
        var v4 = CheckpointSafety.CheckRestoreIsolation("t1", @"D:\repo", false, false, true, false, busyWriter);
        Assert(!v4.Allowed, "active writer in overlapping subfolder must block restore");

        // 3. BotMemory tests (silent-forget protection)
        var mem = new BotMemory(Path.Combine(tmpDir, "mem"));
        mem.EnsureInitialized("team-lead");
        mem.Remember("team-lead", "Never force-push main branch");
        mem.Remember("team-lead", "Always run pytest before commit");
        string memFile = Path.Combine(tmpDir, "mem", "team-lead", "MEMORY.md");
        // Simulate an agent silently deleting a protected line while adding a new fact
        File.WriteAllText(memFile, "# Memory\n\n- [2026-12-06] Always run pytest before commit\n- [2026-12-06] Prefer small PRs\n", new UTF8Encoding(false));
        var reconciled = mem.ReconcileAfterTurn("team-lead");
        Assert(reconciled.RestoredCount == 1, "expected 1 silently deleted fact restored");
        Assert(reconciled.Facts.Count == 3, "expected 3 total facts after reconcile");
        // Explicit Forget removes it permanently
        Assert(mem.Forget("team-lead", "Never force-push"), "explicit Forget should succeed");
        var afterForget = mem.ReconcileAfterTurn("team-lead");
        Assert(afterForget.RestoredCount == 0 && afterForget.Facts.Count == 2, "explicitly forgotten fact must stay gone");

        Console.WriteLine("V2_BACKEND_HARNESS_OK");
        return 0;
    }
}
"""


def main() -> int:
    if not os.path.exists(CSC):
        print("SKIP: Windows csc.exe not found")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        harness = os.path.join(tmp, "harness.cs")
        exe = os.path.join(tmp, "v2_harness.exe")
        with open(harness, "w", encoding="utf-8") as fh:
            fh.write(HARNESS_CS)
        sources = [
            harness,
            os.path.join(AGENT, "ProcessText.cs"),
            os.path.join(AGENT, "LimitRecovery.cs"),
            os.path.join(AGENT, "CheckpointSafety.cs"),
            os.path.join(AGENT, "BotMemory.cs"),
        ]
        comp = subprocess.run(
            [CSC, "/nologo", "/target:exe", "/platform:x64", "/codepage:65001", f"/out:{exe}", *sources],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if comp.returncode != 0:
            print(comp.stdout)
            print(comp.stderr, file=sys.stderr)
            return comp.returncode
        run = subprocess.run([exe, tmp], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        print(run.stdout.strip())
        if run.stderr.strip():
            print(run.stderr.strip(), file=sys.stderr)
        return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())
