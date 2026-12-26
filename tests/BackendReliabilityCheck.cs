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
        var quotas = new Quotas(qDir, new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake"));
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
        var teams = new Teams(teamsFile, new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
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

        // 5. Simulated process crash recovery (Outbox Sending->Paused, Queued preserved, zero dupes/losses)
        string outboxDir = Path.Combine(root, "outbox-crash");
        var outbox1 = new Outbox(outboxDir);
        string msgQueued = "1111111111111111";
        string msgSending = "2222222222222222";
        outbox1.Add(msgQueued, "claude", sid1, "待发消息A");
        outbox1.Add(msgSending, "claude", sid1, "投递中崩溃消息B");
        // Simulate crash mid-delivery: mark Sending on disk (via Deliver throwing before Handed would Pause; write Sending directly to emulate hard kill)
        string sendingFile = Path.Combine(outboxDir, msgSending + ".json");
        string sendingJson = File.ReadAllText(sendingFile).Replace("\"state\":\"queued\"", "\"state\":\"sending\"");
        File.WriteAllText(sendingFile, sendingJson);
        File.WriteAllText(sendingFile + ".tmp", "{truncated-crash-junk");
        var swRecover = Stopwatch.StartNew();
        var outbox2 = new Outbox(outboxDir);
        swRecover.Stop();
        var recoveredQueued = outbox2.Find(msgQueued);
        var recoveredSending = outbox2.Find(msgSending);
        Check(recoveredQueued != null && recoveredQueued.State == Outbox.Queued && recoveredQueued.Text == "待发消息A", "queued outbox item survives crash intact");
        Check(recoveredSending != null && recoveredSending.State == Outbox.Paused && recoveredSending.Text == "投递中崩溃消息B", "in-flight sending item becomes paused on restart (0 silent duplicate resends)");
        var handed = outbox2.Hand("claude", sid1);
        Check(handed.Length == 1 && handed[0].Id == msgQueued, "only queued item delivers automatically after restart, paused waits for user");

        // 6. Schedule missed intervals (4h sleep) & duplicate-trigger protection across restart
        string schedFile = Path.Combine(root, "sched-edge.json");
        var s1 = new Schedules(schedFile);
        var baseTime = new DateTime(2026, 12, 25, 1, 0, 0, DateTimeKind.Local);
        string everyId = "3333333333333333", onceId = "4444444444444444";
        s1.Set(new Dictionary<string, object> {
            { "id", everyId }, { "tool", "claude" }, { "session", sid1 }, { "title", "巡检" },
            { "text", "检查状态" }, { "kind", "every" }, { "minutes", 15 }, { "on", true }
        }, baseTime);
        s1.Set(new Dictionary<string, object> {
            { "id", onceId }, { "tool", "claude" }, { "session", sid1 }, { "title", "单次" },
            { "text", "提醒一次" }, { "kind", "once" }, { "at", (long)(baseTime.AddMinutes(10).ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds }, { "on", true }
        }, baseTime);
        // Simulate 4-hour machine sleep (16 missed 15m ticks + 1 missed once)
        var afterSleep = baseTime.AddHours(4);
        var dueAfterSleep = s1.Due(afterSleep);
        Check(dueAfterSleep.Length == 2, "4h sleep triggers each overdue rule at most once (no 16x burst), got " + dueAfterSleep.Length);
        Check(s1.Due(afterSleep).Length == 0, "immediate re-tick produces 0 duplicates");
        // Reload from disk after simulated restart: must not re-fire
        var s2 = new Schedules(schedFile);
        Check(s2.Due(afterSleep.AddMinutes(1)).Length == 0, "reloaded schedules produce 0 duplicate triggers after restart");
        Check(!s2.All().First(x => x.Id == onceId).On, "once schedule remains off after restart");

        // 7. Chain edit preserves audit trail + case-insensitive UUID Taking/After
        string chainFile = Path.Combine(root, "chain-edge.json");
        var c1 = new Chains(chainFile);
        string cid = "5555555555555555";
        c1.Set(new Dictionary<string, object> {
            { "id", cid }, { "from_tool", "claude" }, { "from", sid1.ToUpperInvariant() }, { "from_title", "A" },
            { "to_tool", "codex" }, { "to", sid2.ToUpperInvariant() }, { "to_title", "B" }, { "text", "接力1" }, { "rounds", 2 }
        });
        var fired = c1.After("claude", sid1.ToLowerInvariant());
        Check(fired.Length == 1, "case-insensitive UUID matches chain After");
        c1.Done(cid, true, "已交给对话");
        c1.Set(new Dictionary<string, object> {
            { "id", cid }, { "from_tool", "claude" }, { "from", sid1 }, { "from_title", "A" },
            { "to_tool", "codex" }, { "to", sid2 }, { "to_title", "B" }, { "text", "接力2" }, { "rounds", 3 }
        });
        var editedChain = c1.All().First(x => x.Id == cid);
        Check(editedChain.Runs == 1 && editedChain.LastOk && editedChain.LastNote == "已交给对话" && editedChain.Left == 3,
            "editing chain preserves audit trail while resetting rounds");
        // Verify TerminalAgent.Taking matches uppercase/lowercase UUID
        var takingMethod = typeof(TerminalAgent).GetMethod("Taking", BindingFlags.Instance | BindingFlags.NonPublic);
        var sessionsField = typeof(TerminalAgent).GetField("sessions", BindingFlags.Instance | BindingFlags.NonPublic);
        Check(takingMethod != null && sessionsField != null, "Taking and sessions accessible");
        var sessList = (List<TerminalAgent.SessionInfo>)sessionsField.GetValue(agent);
        sessList.Add(new TerminalAgent.SessionInfo { Tool = "codex", Id = sid2.ToLowerInvariant(), Live = true, Title = "CodexB" });
        var foundUpper = takingMethod.Invoke(agent, new object[] { "codex", sid2.ToUpperInvariant() });
        Check(foundUpper != null, "TerminalAgent.Taking must match UUID case-insensitively");

        // 8. Expired windows are unknown. Only an explicit login failure excludes a tool.
        long nowSec = 1800000000L;
        var readings = new List<Dictionary<string, object>> {
            new Dictionary<string, object> {
                { "tool", "claude" },
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 100.0 }, { "resets", nowSec + 3600 } } } }
            },
            new Dictionary<string, object> {
                { "tool", "codex" },
                // Already-expired 100% window (resets in the past): must NOT false-positive block codex!
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 100.0 }, { "resets", nowSec - 60 } } } }
            },
            new Dictionary<string, object> {
                { "tool", "agy" },
                { "why", "Antigravity CLI 登录后才能读取额度" },
                { "windows", new object[0] }
            }
        };
        var policy = new ToolPolicy(Path.GetDirectoryName(teamsFile), t => "fake");
        policy.Observe("agy", "failed", "login required");
        var picked1 = LimitRecovery.PickFailoverTool("claude", new[] { "claude", "agy", "codex" }, readings, policy, nowSec);
        Check(picked1 != null && picked1.Tool == "codex", "expired 100% window must not block codex, and unauthenticated agy must not beat healthy codex");
        var readings2 = new List<Dictionary<string, object>> {
            new Dictionary<string, object> {
                { "tool", "codex" },
                { "windows", new object[] { new Dictionary<string, object> { { "name", "five_hour" }, { "used", 25.0 }, { "resets", nowSec + 3600 } } } }
            },
            new Dictionary<string, object> {
                { "tool", "agy" },
                { "why", "登录失败" },
                { "windows", new object[0] }
            }
        };
        policy.Observe("agy", "done", "");
        var picked2 = LimitRecovery.PickFailoverTool("claude", new[] { "claude", "agy", "codex" }, readings2, policy, nowSec);
        Check(picked2 != null && picked2.Tool == "codex", "known 25% before unknown quota");

        Console.WriteLine("BackendReliabilityCheck OK (crash_recover_ms=" + swRecover.ElapsedMilliseconds + ", dupes=0, lost=0)");
        return 0;
    }
}
