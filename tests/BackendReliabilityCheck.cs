using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using RemoteCli;

public static class BackendReliabilityCheck {
    static void Check(bool cond, string msg) {
        if (!cond) throw new Exception("FAILED: " + msg);
    }

    public static int Main(string[] args) {
        try {
            return Run(args);
        } catch (Exception ex) {
            Console.Error.WriteLine(ex.GetType().FullName + ": " + ex.Message + "\n" + ex.StackTrace);
            return 1;
        }
    }
    static int Run(string[] args) {
        string root = args[0];

        // 1. RelayLink FIFO reported op cache (no wipe cliff at 5001) + exponential listen backoff + instant WakeListen
        using (var link = new RelayLink(new RelayEndpoint { Name = "local", Origin = "http://127.0.0.1:8787", Password = "secret" })) {
            for (int i = 0; i < 5050; i++) link.MarkReported("op-" + i);
            Check(!link.HasReported("op-0"), "oldest op-0 should be evicted");
            Check(!link.HasReported("op-49"), "op-49 should be evicted");
            Check(link.HasReported("op-50"), "op-50 should be retained (5000 window)");
            Check(link.HasReported("op-4999"), "op-4999 must not be wiped on 5001st op");
            Check(link.HasReported("op-5049"), "op-5049 should be retained");

            // Duplicate MarkReported should not evict extra entries
            link.MarkReported("op-5049");
            Check(link.HasReported("op-50"), "duplicate op should not shift FIFO window");

            // ClearReported + refill must keep window intact
            link.ClearReported("op-5049");
            Check(!link.HasReported("op-5049"), "ClearReported should remove entry");

            // Exponential listen backoff: 1s -> 2s -> 4s -> 8s -> 15s -> 15s
            int[] expected = { 1000, 2000, 4000, 8000, 15000, 15000 };
            for (int i = 0; i < expected.Length; i++) {
                int got = link.NextListenDelayMs();
                Check(got == expected[i], "backoff step " + i + " expected " + expected[i] + " got " + got);
            }
            link.ResetListenBackoff();
            Check(link.NextListenDelayMs() == 1000, "ResetListenBackoff should reset to 1000ms");

            // RecordSuccess resets backoff and wakes WaitListenBackoffAsync immediately
            link.NextListenDelayMs(); // now step 2
            var sw = Stopwatch.StartNew();
            var waitTask = link.WaitListenBackoffAsync(15000);
            Task.Run(() => { Thread.Sleep(40); link.RecordSuccess(DateTime.UtcNow); });
            bool woke = waitTask.GetAwaiter().GetResult();
            sw.Stop();
            Check(woke, "RecordSuccess should wake WaitListenBackoffAsync");
            Check(sw.ElapsedMilliseconds < 2000, "WakeListen should finish promptly, took " + sw.ElapsedMilliseconds + "ms");
            Check(link.NextListenDelayMs() == 1000, "RecordSuccess should reset listen backoff to 1000ms");
        }

        // 2. Quotas.RetryDelay + clean atomic Write with no temp-file leaks
        Check(Quotas.RetryDelay(true, 0, 5) == TimeSpan.FromMinutes(5), "claude success keeps 5m");
        Check(Quotas.RetryDelay(true, 0, 10) == TimeSpan.FromMinutes(10), "codex/agy success keeps 10m");
        Check(Quotas.RetryDelay(false, 1, 10) == TimeSpan.FromMinutes(2), "first transient failure retries in 2m");
        Check(Quotas.RetryDelay(false, 2, 10) == TimeSpan.FromMinutes(5), "second transient failure backs off to 5m");
        Check(Quotas.RetryDelay(false, 3, 10) == TimeSpan.FromMinutes(10), "third transient failure caps at 10m");
        Check(Quotas.RetryDelay(false, 2, 5) == TimeSpan.FromMinutes(5), "claude failure caps at 5m");

        string qDir = Path.Combine(root, "quotas-test");
        var quotas = new Quotas(qDir);
        quotas.Note("claude", new List<Quotas.Window> {
            new Quotas.Window { Name = "five_hour", Used = 40.5, Resets = (long)(DateTime.UtcNow.AddHours(3) - new DateTime(1970, 1, 1)).TotalSeconds }
        });
        quotas.Note("claude", new List<Quotas.Window> {
            new Quotas.Window { Name = "five_hour", Used = 45.0, Resets = (long)(DateTime.UtcNow.AddHours(3) - new DateTime(1970, 1, 1)).TotalSeconds }
        });
        string[] qFiles = Directory.GetFiles(Path.Combine(qDir, "quotas"));
        Check(qFiles.Length == 1 && Path.GetFileName(qFiles[0]) == "claude.json", "quotas folder should have only claude.json, got " + String.Join(",", qFiles));

        // 3. Aged-out session editing for existing Schedules & Chains via TerminalAgent.Work
        string agentDir = Path.Combine(root, "agent-work-test");
        Directory.CreateDirectory(agentDir);
        string sid1 = "11111111-2222-4333-8444-555555555555";
        string sid2 = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";
        string schedId = "0123456789abcdef";
        string chainId = "fedcba9876543210";
        var preSched = new Schedules(Path.Combine(agentDir, "schedules.json"));
        preSched.Set(new Dictionary<string, object> {
            { "id", schedId }, { "tool", "claude" }, { "session", sid1 }, { "title", "老会话标题" },
            { "text", "原提示词" }, { "kind", "every" }, { "minutes", 30 }, { "on", true }
        }, DateTime.Now);
        var preChain = new Chains(Path.Combine(agentDir, "chains.json"));
        preChain.Set(new Dictionary<string, object> {
            { "id", chainId }, { "from_tool", "claude" }, { "from", sid1 }, { "from_title", "旧来源" },
            { "to_tool", "codex" }, { "to", sid2 }, { "to_title", "旧目标" }, { "text", "请复核" }, { "rounds", 2 }
        });

        // Create TerminalAgent with empty `sessions` list (simulating aged-out beyond top-120)
        var agent = new TerminalAgent(agentDir);
        var workMethod = typeof(TerminalAgent).GetMethod("Work", BindingFlags.Instance | BindingFlags.NonPublic);
        Check(workMethod != null, "TerminalAgent.Work should exist");
        var prefs = new Dictionary<string, object>();

        // Editing existing aged-out schedule should succeed and preserve saved title
        var schedRes = (Dictionary<string, object>)workMethod.Invoke(agent, new object[] {
            "work_schedule_set",
            new Dictionary<string, object> {
                { "item", new Dictionary<string, object> {
                    { "id", schedId }, { "tool", "claude" }, { "session", sid1 },
                    { "text", "更新后的提示词" }, { "kind", "every" }, { "minutes", 60 }, { "on", false }
                } }
            },
            prefs
        });
        var schedShown = (Dictionary<string, object>)schedRes["schedule"];
        Check((string)schedShown["title"] == "老会话标题", "aged-out schedule edit should keep saved title");
        Check((string)schedShown["text"] == "更新后的提示词", "aged-out schedule edit should update text");
        Check((bool)schedShown["on"] == false, "aged-out schedule toggle off should persist");

        // Creating a BRAND NEW schedule for an unknown session must still be rejected
        bool rejectedNew = false;
        try {
            workMethod.Invoke(agent, new object[] {
                "work_schedule_set",
                new Dictionary<string, object> {
                    { "item", new Dictionary<string, object> {
                        { "id", "aaaaaaaaaaaaaaaa" }, { "tool", "claude" }, { "session", sid1 },
                        { "text", "新建" }, { "kind", "every" }, { "minutes", 30 }, { "on", true }
                    } }
                },
                prefs
            });
        } catch (TargetInvocationException ex) {
            rejectedNew = ex.InnerException is ArgumentException;
        }
        Check(rejectedNew, "new schedule for unknown session should still throw ArgumentException");

        // Editing existing aged-out chain should succeed and preserve both saved titles
        var chainRes = (Dictionary<string, object>)workMethod.Invoke(agent, new object[] {
            "work_chain_set",
            new Dictionary<string, object> {
                { "item", new Dictionary<string, object> {
                    { "id", chainId }, { "from_tool", "claude" }, { "from", sid1 },
                    { "to_tool", "codex" }, { "to", sid2 }, { "text", "改后接力词" }, { "rounds", 3 }
                } }
            },
            prefs
        });
        var chainShown = (Dictionary<string, object>)chainRes["chain"];
        Check((string)chainShown["from_title"] == "旧来源" && (string)chainShown["to_title"] == "旧目标", "aged-out chain edit should preserve saved titles");
        Check((string)chainShown["text"] == "改后接力词", "aged-out chain edit should update text");

        // Verify zero leftover .tmp files in agentDir
        string[] leftovers = Directory.GetFiles(agentDir, "*.tmp");
        Check(leftovers.Length == 0, "no .tmp files should remain in agentDir");

        // 4. Teams End() single-save & log check (via real review pass flow)
        string teamsFile = Path.Combine(root, "teams.dpapi");
        int changedEvents = 0;
        int seq = 0;
        var teams = new Teams(teamsFile, new Teams.Hands {
            Begin = opening => "t" + Interlocked.Increment(ref seq),
            Say = (t, w) => { },
            Stop = t => { },
            Changes = d => "diff --git a/x b/x",
            Snapshot = d => ""
        });
        teams.Changed += () => Interlocked.Increment(ref changedEvents);
        var started = teams.Start(new Dictionary<string, object> {
            { "id", "1122334455667788" }, { "dir", "demo" }, { "mode", "review" }, { "goal", "核对改动" },
            { "tools", new[] { "claude", "codex" } }, { "rounds", 2 }
        });
        // Wait briefly for async Start Open(writer -> t1) to finish
        for (int w = 0; w < 40; w++) {
            var cur = teams.All().First(t => t.Id == started.Id);
            if (cur.Members.ContainsKey("writer")) break;
            Thread.Sleep(25);
        }
        teams.Turned("t1", "done", "已完成修改并通过本地测试");
        for (int w = 0; w < 40; w++) {
            var cur = teams.All().First(t => t.Id == started.Id);
            if (cur.Members.ContainsKey("reviewer")) break;
            Thread.Sleep(25);
        }
        int beforePass = Volatile.Read(ref changedEvents);
        teams.Turned("t2", "done", "REVIEW: PASS\n代码干净无问题。");
        var after = teams.All().First(t => t.Id == started.Id);
        Check(after.State == "done", "team should be done after REVIEW: PASS, got " + after.State);
        Check(after.Log.Any(l => l.Who == "结果" && l.Text.Contains("审查通过")), "team log should contain single-save End result entry");
        Check(!File.Exists(teamsFile + ".new"), "no leftover teams .new temp file");
        int passEvents = Volatile.Read(ref changedEvents) - beforePass;
        Check(passEvents == 2, "Turned(reviewer)+End should trigger 2 Changed events (1 log + 1 single-save End), got " + passEvents);

        Console.WriteLine("BackendReliabilityCheck OK");
        return 0;
    }
}
