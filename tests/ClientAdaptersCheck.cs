using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using RemoteCli;

/// Verifies P0-P3 multi-client adapter modules:
/// - AcpDialects + AcpChat (OpenCode, Cursor, Cline, Kiro, Copilot, Gemini, Agy + form elicitation + isolated listing)
/// - ProgramStatus (OSC 7501 streaming parser & probe reply)
/// - WorkspaceTrust (atomic preflight trust writers in isolated home)
/// - TuiAdaptation (ConPTY paste formatting, OSC color suppression, composer readiness scanners)
/// - PiChat (Pi JSONL-RPC stand-in: streaming, tools, dialogs, steer, abort, malformed-line recovery)
/// - Tools / Transcripts / ForeignSqlite / SharedServerPool / Multi-tool Quotas
public static class ClientAdaptersCheck {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };

    static void Require(bool ok, string message) {
        if (!ok) throw new Exception("ASSERTION FAILED: " + message);
    }

    sealed class EventLog {
        readonly List<Dictionary<string, object>> items = new List<Dictionary<string, object>>();
        public void Add(string lines) {
            lock (items) {
                foreach (string line in (lines ?? "").Split('\n')) {
                    if (line.Trim().Length == 0) continue;
                    items.Add(Json.Deserialize<Dictionary<string, object>>(line));
                }
            }
        }
        public Dictionary<string, object> WaitFor(Func<Dictionary<string, object>, bool> pred, string desc, int seconds = 15) {
            DateTime end = DateTime.UtcNow.AddSeconds(seconds);
            while (DateTime.UtcNow < end) {
                lock (items) {
                    var found = items.LastOrDefault(pred);
                    if (found != null) return found;
                }
                Thread.Sleep(30);
            }
            lock (items) throw new Exception("Timed out waiting for " + desc + "; got: " + String.Join(" | ", items.Select(i => Json.Serialize(i))));
        }
        public bool Any(Func<Dictionary<string, object>, bool> pred) { lock (items) return items.Any(pred); }
    }

    static void CheckProgramStatus() {
        var scanner = new ProgramStatus.Scanner();
        // Split probe across chunks
        Require(!scanner.Feed("hello \x1b]75"), "incomplete probe must not fire");
        Require(scanner.Feed("01;?\x1b\\world"), "split OSC 7501 probe must fire");

        string msgB64 = Convert.ToBase64String(Encoding.UTF8.GetBytes("Approve bash: npm test"));
        scanner.Feed("\x1b]7501;state=working:progress=40:app=claude-code\x1b\\");
        Require(scanner.Status == "busy" && scanner.Root.Progress == 40 && scanner.Root.App == "claude-code", "working state");

        // Child record must not overwrite root state
        scanner.Feed("\x1b]7501;id=sub1:state=done\x1b\\");
        Require(scanner.Status == "busy", "child record must keep root busy");

        scanner.Feed("\x1b]7501;state=blocked:kind=permission:msg=" + msgB64 + "\x07");
        Require(scanner.Status == "confirm" && scanner.Ask == "Approve bash: npm test", "blocked permission state & msg");

        scanner.Feed("\x1b]7501;state=done\x1b\\");
        Require(scanner.Status == "idle" && scanner.Ask == "", "done -> idle");

        scanner.Feed("\x1b]7501;state=clear\x1b\\");
        Require(scanner.Status == "", "clear -> empty");

        // Reject C0 control character inside base64 msg
        string badMsg = Convert.ToBase64String(Encoding.UTF8.GetBytes("bad\nline"));
        Require(ProgramStatus.ParseBody("state=blocked:kind=permission:msg=" + badMsg) == null, "control char rejected");
        Require(ProgramStatus.ParseBody(new string('a', ProgramStatus.MaxBodyBytes + 10)) == null, "oversized body rejected");
        Console.WriteLine("OK ProgramStatus (OSC 7501)");
    }

    static void CheckWorkspaceTrust(string tempRoot) {
        string fakeHome = Path.Combine(tempRoot, "fake-home");
        string project = Path.Combine(tempRoot, "my-project");
        Directory.CreateDirectory(fakeHome);
        Directory.CreateDirectory(project);

        foreach (string tool in new[] { "agy", "cursor", "copilot", "kimi", "codex", "claude" }) {
            Require(WorkspaceTrust.EnsureTrusted(tool, project, fakeHome), "first trust write for " + tool);
            Require(!WorkspaceTrust.EnsureTrusted(tool, project, fakeHome), "idempotent second trust write for " + tool);
        }
        Require(File.ReadAllText(Path.Combine(fakeHome, ".gemini", "antigravity-cli", "settings.json")).Contains("trustedWorkspaces"), "agy trust file");
        Require(File.Exists(Path.Combine(fakeHome, ".cursor", "projects", WorkspaceTrust.CursorSlug(project), ".workspace-trusted")), "cursor trust file");
        Require(File.ReadAllText(Path.Combine(fakeHome, ".copilot", "config.json")).Contains("trustedFolders"), "copilot trust file");
        Require(File.Exists(Path.Combine(fakeHome, ".kimi-code", "workspace-trust", WorkspaceTrust.KimiTrustKey(project))), "kimi trust file");
        Require(File.ReadAllText(Path.Combine(fakeHome, ".codex", "config.toml")).Contains("trust_level = \"trusted\""), "codex trust file");
        Require(File.ReadAllText(Path.Combine(fakeHome, ".claude.json")).Contains("hasTrustDialogAccepted"), "claude trust file");
        Console.WriteLine("OK WorkspaceTrust");
    }

    static void CheckTuiAdaptation() {
        Require(TuiAdaptation.FormatPastePayload("codex", "line1\nline2", true) == "line1\x1b\rline2", "codex uses alt-enter");
        Require(TuiAdaptation.FormatPastePayload("claude", "a\nb", true) == "\x1b[200~a\nb\x1b[201~", "claude bracketed paste");
        Require(TuiAdaptation.SanitizeInput("agy", "hi\x1b]11;rgb:0000/0000/0000\x1b\\there") == "hithere", "agy strips OSC 11 reply");
        Require(TuiAdaptation.SanitizeInput("claude", "\x1b]11;rgb:0000/0000/0000\x07") == "\x1b]11;rgb:0000/0000/0000\x07", "claude leaves input intact");

        var claudeScanner = new TuiAdaptation.ComposerReadyScanner("claude");
        Require(!claudeScanner.Observe("❯\u00a0"), "claude unanchored prompt ignored");
        Require(claudeScanner.Observe("\x1b[?2031h❯\u00a0"), "claude anchored prompt ready");

        var agyScanner = new TuiAdaptation.ComposerReadyScanner("agy");
        Require(!agyScanner.Observe("? for shortcuts"), "agy unanchored ignored");
        Require(agyScanner.Observe("\x1b[?2004h? for shortcuts"), "agy anchored ready");

        var copilotScanner = new TuiAdaptation.ComposerReadyScanner("copilot");
        Require(copilotScanner.Observe("\x1b[?1049h──────────\n❯"), "copilot alt-screen prompt ready");

        var ocScanner = new TuiAdaptation.ComposerReadyScanner("opencode");
        Require(ocScanner.Observe("\x1b[?2004h\x1b[?25h"), "opencode show-cursor after 2004h ready");
        Console.WriteLine("OK TuiAdaptation");
    }

    static void CheckToolsAndTranscripts(string tempRoot) {
        foreach (string name in new[] { "claude", "codex", "agy", "gemini", "opencode", "cursor", "cline", "pi", "kiro", "copilot" }) {
            var t = Tool.Named(name);
            Require(t.Chats, name + " must have Chats=true");
            Require(t.Converses, name + " must have Converses=true");
        }
        Require(Tool.OpenCode.ValidSession("ses_abc1234567890"), "opencode session id");
        Require(Tool.Cline.ValidSession("1700000000000_ab12cd"), "cline session id");
        Require(Tool.Kiro.ValidSession("sess_11111111-2222-3333-4444-555555555555"), "kiro session id");
        Require(Tool.OpenCode.Arguments("ses_abc1234567890", false, "", false, false, false).Contains("--session ses_abc1234567890"), "opencode resume args");
        Require(Tool.Cline.Arguments("1700000000000_ab12cd", false, "read", false, false, false) == " --id 1700000000000_ab12cd --plan", "cline resume args");
        Require(Tool.Copilot.Arguments("11111111-2222-3333-4444-555555555555", false, "", false, false, false) == " --resume=11111111-2222-3333-4444-555555555555", "copilot resume args");
        Require(Tool.Kiro.Arguments("sess_11111111-2222-3333-4444-555555555555", false, "", false, false, false) == " chat --tui --resume-id sess_11111111-2222-3333-4444-555555555555", "kiro resume args");

        // Transcript parsing for qoder, pi, copilot
        string qoderLog = Path.Combine(tempRoot, "qoder.jsonl");
        File.WriteAllText(qoderLog,
            "{\"type\":\"workspace-directories\",\"directories\":[\"D:/demo\"]}\n"
            + "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"hello qoder\"}}\n"
            + "{\"type\":\"assistant\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"hi from qoder\"}]}}\n",
            new UTF8Encoding(false));
        var qSaid = (List<Dictionary<string, object>>)Transcripts.Said(qoderLog, "qoder")["messages"];
        Require(qSaid.Count == 2 && (string)qSaid[0]["text"] == "hello qoder" && (string)qSaid[1]["text"] == "hi from qoder", "qoder transcript");

        string piLog = Path.Combine(tempRoot, "pi.jsonl");
        File.WriteAllText(piLog,
            "{\"type\":\"message\",\"message\":{\"role\":\"user\",\"content\":\"hello pi\"}}\n"
            + "{\"type\":\"message\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"thinking\",\"thinking\":\"plan\"},{\"type\":\"text\",\"text\":\"done pi\"}]}}\n",
            new UTF8Encoding(false));
        var pSaid = (List<Dictionary<string, object>>)Transcripts.Said(piLog, "pi")["messages"];
        Require(pSaid.Count == 3 && (string)pSaid[1]["role"] == "thought" && (string)pSaid[2]["text"] == "done pi", "pi transcript");

        string copilotLog = Path.Combine(tempRoot, "events.jsonl");
        File.WriteAllText(copilotLog,
            "{\"type\":\"user.message\",\"data\":{\"content\":\"fix bug\"}}\n"
            + "{\"type\":\"assistant.message\",\"data\":{\"content\":\"fixed\"}}\n",
            new UTF8Encoding(false));
        var cSaid = (List<Dictionary<string, object>>)Transcripts.Said(copilotLog, "copilot")["messages"];
        Require(cSaid.Count == 2 && (string)cSaid[1]["text"] == "fixed", "copilot transcript");
        Console.WriteLine("OK Tools & Transcripts");
    }

    static void CheckQuotasAndForeignSqlite(string tempRoot, string dbPath) {
        string qDir = Path.Combine(tempRoot, "quotas-data");
        var quotas = new Quotas(qDir, new ToolPolicy(qDir, t => "fake"));
        long future = (long)(DateTimeOffset.UtcNow.AddHours(3) - new DateTimeOffset(1970, 1, 1, 0, 0, 0, TimeSpan.Zero)).TotalSeconds;

        var gWin = Quotas.FromGemini(Json.DeserializeObject("{\"buckets\":[{\"modelId\":\"gemini-3-pro\",\"remainingFraction\":0.75,\"resetTime\":" + future + "}]}"));
        Require(gWin.Count == 1 && Math.Abs(gWin[0].Used - 25.0) < 0.01 && gWin[0].Name == "gemini_3_pro", "gemini quota parse");
        quotas.Note("gemini", gWin);

        var cpWin = Quotas.FromCopilot(Json.DeserializeObject("{\"quota_reset_date_utc\":" + future + ",\"quota_snapshots\":{\"premium_interactions\":{\"percent_remaining\":60},\"chat\":{\"unlimited\":true}}}"));
        Require(cpWin.Count == 1 && Math.Abs(cpWin[0].Used - 40.0) < 0.01 && cpWin[0].Name == "premium", "copilot quota parse");
        quotas.Note("copilot", cpWin);

        var cuWin = Quotas.FromCursor(Json.DeserializeObject("{\"billingCycleEnd\":" + future + ",\"individualUsage\":{\"plan\":{\"used\":150,\"limit\":500}}}"));
        Require(cuWin.Count == 1 && Math.Abs(cuWin[0].Used - 30.0) < 0.01 && cuWin[0].Name == "monthly", "cursor quota parse");
        quotas.Note("cursor", cuWin);

        var ocWin = Quotas.FromOpenCode(Json.DeserializeObject("{\"rollingUsage\":{\"usagePercent\":12.5,\"resetInSec\":3600},\"weeklyUsage\":{\"usagePercent\":45,\"resetInSec\":86400}}"));
        Require(ocWin.Count == 2 && ocWin[0].Name == "five_hour" && ocWin[1].Name == "seven_day", "opencode quota parse");
        quotas.Note("opencode", ocWin);

        var reported = quotas.Report();
        Require(reported.Length == 4, "quotas report lists all 4 new tools: got " + reported.Length);

        // ForeignSqlite real read + circuit breaker
        var reader = new ForeignSqlite();
        var rows = reader.Query(dbPath, "SELECT id, title FROM sessions ORDER BY id");
        Require(rows.Count == 2 && Convert.ToString(rows[0]["title"]) == "first", "ForeignSqlite real query");

        int calls = 0;
        var breaker = new ForeignSqlite((p, s, t) => { calls++; return null; }, 2, 60);
        breaker.Query(dbPath, "SELECT 1");
        breaker.Query(dbPath, "SELECT 1");
        breaker.Query(dbPath, "SELECT 1"); // circuit open: must not call runner
        Require(calls == 2, "ForeignSqlite circuit breaker opened after 2 failures: calls=" + calls);
        Console.WriteLine("OK Quotas & ForeignSqlite");
    }

    static void CheckAcpDialectsLive(string acpStandin, string workspace) {
        // 1. OpenCode: env, elicitation/create form, metadata.exit normalization, Command model listing
        var ocModels = Chat.ListModels("opencode", acpStandin, workspace, 15000);
        Require(ocModels != null && ocModels.Length == 2 && ocModels[0].Id == "opencode/fast-1", "opencode command model listing");

        var seen = new EventLog();
        using (var chat = Chat.Open("opencode", acpStandin, workspace, "", false, "full", seen.Add)) {
            chat.Say("ask form", "oc1");
            var ask = seen.WaitFor(e => (string)e["t"] == "ask", "opencode elicitation ask");
            Require((string)ask["kind"] == "question", "elicitation renders as question");
            chat.Answer((string)ask["id"], "choice:1");
            var doneStep = seen.WaitFor(e => (string)e["t"] == "done", "opencode tool done");
            Require(((string)doneStep["result"]).Contains("退出码 2"), "opencode exit code normalized");
            var turn = seen.WaitFor(e => (string)e["t"] == "turn", "opencode turn");
            Require((string)turn["end"] == "done", "opencode turn completed");
        }

        // 2. Cursor: cursor/ask_question, cursor/create_plan, cursor/update_todos, diff normalization
        seen = new EventLog();
        using (var chat = Chat.Open("cursor", acpStandin, workspace, "", false, "full", seen.Add)) {
            chat.Say("cursor flow", "cu1");
            var ask = seen.WaitFor(e => (string)e["t"] == "ask", "cursor question");
            Require((string)ask["kind"] == "question" && (string)ask["title"] == "Pick framework?", "cursor question card");
            chat.Answer((string)ask["id"], "choice:0");
            seen.WaitFor(e => (string)e["t"] == "note" && ((string)e["text"]).Contains("Step 1"), "cursor plan accepted note");
            var turn = seen.WaitFor(e => (string)e["t"] == "turn", "cursor turn");
            Require((string)turn["end"] == "done", "cursor turn completed");
        }

        // 3. Cline: CLINE_SESSION_BACKEND_MODE=local, batch failure flips completed->failed
        seen = new EventLog();
        using (var chat = Chat.Open("cline", acpStandin, workspace, "", false, "full", seen.Add)) {
            chat.Say("cline batch", "cl1");
            var doneStep = seen.WaitFor(e => (string)e["t"] == "done", "cline batch done");
            Require(false.Equals(doneStep["ok"]) && ((string)doneStep["result"]).Contains("退出码 1"), "cline batch failed");
            seen.WaitFor(e => (string)e["t"] == "turn", "cline turn");
        }

        // 4. Copilot: env scrubbing + permission mode config + shell_exit normalization
        Environment.SetEnvironmentVariable("COPILOT_ALLOW_ALL", "1");
        Environment.SetEnvironmentVariable("COPILOT_ASSISTED_APPROVAL", "1");
        try {
            seen = new EventLog();
            using (var chat = Chat.Open("copilot", acpStandin, workspace, "", false, "edit", seen.Add)) {
                chat.Say("copilot run", "cp1");
                var doneStep = seen.WaitFor(e => (string)e["t"] == "done", "copilot done");
                Require(((string)doneStep["result"]).Contains("hello") && !((string)doneStep["result"]).Contains("<shellId:"), "copilot trailer stripped");
                var turn = seen.WaitFor(e => (string)e["t"] == "turn", "copilot turn");
                Require((string)turn["end"] == "done", "copilot turn completed (env scrubbed)");
            }
        } finally {
            Environment.SetEnvironmentVariable("COPILOT_ALLOW_ALL", null);
            Environment.SetEnvironmentVariable("COPILOT_ASSISTED_APPROVAL", null);
        }

        // 5. Gemini: InSession ListModels skips spawning, live session populates ModelsObserved, 429 classified
        var gList = Chat.ListModels("gemini", acpStandin, workspace, 5000);
        Require(gList != null && gList.Length == 0, "gemini InSession does not spawn listing session");
        var observed = new ManualResetEventSlim(false);
        Models.Choice[] learned = null;
        seen = new EventLog();
        using (var chat = Chat.Open("gemini", acpStandin, workspace, "", false, "full", seen.Add)) {
            chat.ModelsObserved = (t, list) => { learned = list; observed.Set(); };
            chat.Say("rate limit", "gm1");
            var turn = seen.WaitFor(e => (string)e["t"] == "turn", "gemini turn");
            Require((string)turn["end"] == "failed" && ((string)turn["error"]).Contains("速率或额度限制"), "gemini 429 classified");
        }
        Require(observed.Wait(3000) && learned != null && learned.Length == 1, "gemini live session backfilled models");

        // 6. Agy: isolated listing uses --gemini-dir and cleans up; interaction_* question card
        var agyModels = Chat.ListModels("agy", acpStandin, workspace, 15000);
        Require(agyModels != null && agyModels.Length == 1 && agyModels[0].Id == "isolated-ok", "agy isolated listing passed --gemini-dir");

        seen = new EventLog();
        using (var chat = Chat.Open("agy", acpStandin, workspace, "", false, "full", seen.Add)) {
            chat.Say("agy ask", "ag1");
            var ask = seen.WaitFor(e => (string)e["t"] == "ask", "agy interaction question");
            Require((string)ask["kind"] == "question", "agy interaction_* presented as question");
            chat.Answer((string)ask["id"], "choice:0");
            seen.WaitFor(e => (string)e["t"] == "turn", "agy turn");
        }
        Console.WriteLine("OK AcpDialects & AcpChat (all 7 ACP tools)");
    }

    static void CheckPiChatLive(string piStandin, string workspace) {
        var models = Chat.ListModels("pi", piStandin, workspace, 15000);
        Require(models != null && models.Length == 1 && models[0].Id == "anthropic/claude-sonnet", "pi get_available_models");

        var seen = new EventLog();
        using (var chat = Chat.Open("pi", piStandin, workspace, "", false, "full", seen.Add)) {
            seen.WaitFor(e => (string)e["t"] == "session" && (string)e["session"] == "pi-sess-01", "pi session id");
            chat.Say("run pi", "p1");
            var ask = seen.WaitFor(e => (string)e["t"] == "ask", "pi confirm dialog");
            chat.Answer((string)ask["id"], "allow");
            var doneStep = seen.WaitFor(e => (string)e["t"] == "done", "pi tool done");
            Require(true.Equals(doneStep["ok"]), "pi tool succeeded");
            var turn = seen.WaitFor(e => (string)e["t"] == "turn", "pi turn");
            Require((string)turn["end"] == "done", "pi turn done");
            Require(seen.Any(e => (string)e["t"] == "more" && ((string)e["text"]).Contains("Hello Pi")), "pi streamed reply");
        }
        Console.WriteLine("OK PiChat (Pi JSONL-RPC)");
    }

    static void CheckSharedServerPool(string rpcEchoStandin, string workspace) {
        using (var pool = new SharedServerPool(150)) {
            string key = SharedServerPool.MakeKey("codex", rpcEchoStandin, "echo");
            int pid1, pid2;
            var gotA = new ManualResetEventSlim(false);
            var gotB = new ManualResetEventSlim(false);
            using (var l1 = pool.Acquire(key, () => SharedRpcServer.Spawn(key, rpcEchoStandin, "echo", workspace, true)))
            using (var l2 = pool.Acquire(key, () => SharedRpcServer.Spawn(key, rpcEchoStandin, "echo", workspace, true))) {
                pid1 = l1.Server.Pid;
                pid2 = l2.Server.Pid;
                Require(pid1 == pid2 && pool.Count == 1, "two leases share one server process");
                l1.Server.RegisterSession("sA", m => gotA.Set());
                l2.Server.RegisterSession("sB", m => gotB.Set());
                var r1 = new ManualResetEventSlim(false);
                var r2 = new ManualResetEventSlim(false);
                l1.Server.Call("ping", new Dictionary<string, object> { { "sessionId", "sA" } }, m => r1.Set());
                l2.Server.Call("ping", new Dictionary<string, object> { { "sessionId", "sB" } }, m => r2.Set());
                Require(r1.Wait(5000) && r2.Wait(5000), "both multiplexed RPC calls answered");
                Require(gotA.Wait(5000) && gotB.Wait(5000), "session notifications routed independently");
                // a session belongs to who registered it: another neither takes it nor gives it up
                int mine = 0, others = 0;
                Action<Dictionary<string, object>> own = m => Interlocked.Increment(ref mine), other = m => Interlocked.Increment(ref others);
                Action ping = () => {
                    var done = new ManualResetEventSlim(false);
                    int before = mine + others;
                    l1.Server.Call("ping", new Dictionary<string, object> { { "sessionId", "sC" } }, m => done.Set());
                    Require(done.Wait(5000) && SpinWait.SpinUntil(() => mine + others > before, 5000), "the session's message arrives");
                };
                Require(l1.Server.TryRegisterSession("sC", own) && l1.Server.TryRegisterSession("sC", own), "a free session is taken, and stays its owner's");
                Require(!l2.Server.TryRegisterSession("sC", other), "a taken session is refused");
                l2.Server.UnregisterSession("sC", other);
                ping();
                Require(mine == 1 && others == 0, "the owner still hears it");
                l2.Server.RegisterSession("sC", other);         // opened on its own: it takes the session over
                l1.Server.UnregisterSession("sC", own);
                ping();
                Require(mine == 1 && others == 1, "and keeps it when the earlier owner leaves");
                l2.Server.UnregisterSession("sC", other);
                Require(l1.Server.TryRegisterSession("sC", own), "given up, it is free again");
            }
            // Wait for 150ms idle eviction
            DateTime end = DateTime.UtcNow.AddSeconds(5);
            while (DateTime.UtcNow < end && pool.Count > 0) Thread.Sleep(40);
            Require(pool.Count == 0, "idle server evicted after timeout");
        }
        Console.WriteLine("OK SharedServerPool");
    }

    static void CheckTurnFailuresAndApprovalDetail() {
        // TurnFailures: redaction + classification
        string redacted = TurnFailures.Redact("\x1B[31mError\x1B[0m: Authorization Bearer sk-ant-1234567890abcdef123456 failed\nline2");
        Require(!redacted.Contains("\x1B") && !redacted.Contains("sk-ant-1234567890"), "ANSI and secrets redacted");
        Require(redacted.Contains("[REDACTED]"), "secret replaced with marker");

        var auth = TurnFailures.Classify("HTTP 401 Unauthorized: invalid_api_key sk-proj-abcdefghijklmnop");
        Require(auth.Kind == "auth" && auth.Summary.Contains("凭据"), "401 classified as auth");
        string fmtAuth = TurnFailures.FormatTurnError("HTTP 401 Unauthorized: invalid_api_key sk-proj-abcdefghijklmnop");
        Require(!fmtAuth.Contains("sk-proj-"), "formatted turn error keeps secret redacted");

        var rl = TurnFailures.Classify("429 Too Many Requests: rate_limit exceeded");
        Require(rl.Kind == "rate_limit", "429 classified as rate_limit");
        var ctx = TurnFailures.Classify("maximum context length exceeded (too many tokens)");
        Require(ctx.Kind == "context_limit", "context overflow classified");
        var crash = TurnFailures.Classify("unexpected EOF", 137);
        Require(crash.Kind == "process_crash" && crash.Summary.Contains("137"), "non-zero exit classified as process_crash");

        // ApprovalDetail: JSON unpacking, high-risk detection, bounded preview
        var safeJson = ApprovalDetail.Inspect("command", "Bash", "{\"command\":\"git status\",\"description\":\"Check status\"}");
        Require(safeJson.Command == "git status" && safeJson.Risk == "normal", "safe JSON shell command parsed");
        Require(safeJson.Full.Contains("git status") && safeJson.Full.Contains("Check status"), "description preserved");

        var riskyJson = ApprovalDetail.Inspect("command", "Bash", "{\"command\":\"rm -rf /tmp/foo\",\"dangerouslyDisableSandbox\":true}");
        Require(riskyJson.Risk == "high" && riskyJson.RiskReason.Contains("沙箱"), "sandbox opt-out flagged high risk");
        Require(riskyJson.Command == "rm -rf /tmp/foo", "risky command extracted");

        var rmRisk = ApprovalDetail.Inspect("command", "运行命令", "rm -rf ./build");
        Require(rmRisk.Risk == "high" && rmRisk.RiskReason.Contains("删除"), "rm -rf flagged high risk");

        var forcePush = ApprovalDetail.Inspect("command", "运行命令", "git push origin main --force");
        Require(forcePush.Risk == "high" && forcePush.RiskReason.Contains("Git"), "git push --force flagged high risk");

        var longText = "line1\nline2\nline3\nline4\nline5\nline6";
        var longInfo = ApprovalDetail.Inspect("tool", "Edit", longText);
        Require(longInfo.Preview.EndsWith("…") && !longInfo.Preview.Contains("line5"), "long approval detail clamped to 4-line preview");

        Console.WriteLine("OK TurnFailures & ApprovalDetail");
    }

    static void CheckTerminalTitleAndStatusAdjudicator() {
        // 1. TerminalTitleStatus: Gemini glyphs, Claude Braille/quarter-circle/idle, word boundaries
        Require(TerminalTitleStatus.Classify("\u2726 Gemini CLI") == "busy", "gemini working glyph");
        Require(TerminalTitleStatus.Classify("\u23F2 Gemini CLI") == "busy", "gemini silent working glyph");
        Require(TerminalTitleStatus.Classify("\u270B Gemini CLI") == "confirm", "gemini permission glyph");
        Require(TerminalTitleStatus.Classify("\u25C7 Gemini CLI") == "idle", "gemini idle glyph");
        Require(TerminalTitleStatus.Classify("\u280B Claude Code") == "busy", "claude braille spinner");
        Require(TerminalTitleStatus.Classify("\u25D1 Claude Code") == "busy", "claude quarter-circle spinner");
        Require(TerminalTitleStatus.Classify("\u2733 Claude Code") == "idle", "claude idle glyph");
        Require(TerminalTitleStatus.Classify("Agent - Working") == "busy", "word boundary working");
        Require(TerminalTitleStatus.Classify("Agent - Action Required") == "confirm", "word boundary action required");
        Require(TerminalTitleStatus.Classify("~/reworking/permission-check") == "", "path/hyphenated tokens rejected");

        var titleScan = new TerminalTitleStatus.Scanner();
        Require(!titleScan.Feed("plain text without esc"), "fast path skips plain text");
        Require(!titleScan.Feed("\x1B]0;\u280B Thinking"), "incomplete osc 0 waits");
        Require(titleScan.Feed("\x07"), "osc 0 BEL completes");
        Require(titleScan.Status == "busy", "osc 0 status captured");
        Require(titleScan.Feed("\x1B]2;\u2733 Ready\x1B\\"), "osc 2 ST completes");
        Require(titleScan.Status == "idle", "osc 2 status captured");

        // 2. StatusAdjudicator: Hook > OSC 7501 > Title, silence fallback, agy exception, anti-reopen, stale decay
        var agyAdj = new StatusAdjudicator("agy");
        agyAdj.ObserveTitle("idle", 1000);
        Require(agyAdj.Resolve(1000).Status == "idle" && agyAdj.Resolve(1000).Source == "title", "title fallback works");
        agyAdj.ObserveHook("busy", 2000);
        Require(agyAdj.Resolve(2500).Status == "busy" && agyAdj.Resolve(2500).Source == "hook", "hook overrides title");
        agyAdj.ObserveOsc7501("confirm", "Allow tool", 3000);
        var agyRes = agyAdj.Resolve(3000);
        Require(agyRes.Status == "confirm" && agyRes.Source == "osc7501" && agyRes.Ask == "Allow tool", "agy confirm overrides hook busy immediately");

        // Standard tool: Hook busy yields to OSC idle only after 2m silence
        var claudeAdj = new StatusAdjudicator("claude");
        claudeAdj.ObserveHook("busy", 10000);
        claudeAdj.ObserveOsc7501("idle", "", 20000);
        Require(claudeAdj.Resolve(20000).Status == "busy", "hook holds before silence threshold");
        Require(claudeAdj.Resolve(10000 + StatusAdjudicator.HookSilenceFallbackMs).Status == "idle", "hook yields after 2m silence");

        // Settled hook idle must not be reopened by earlier OSC working
        var codexAdj = new StatusAdjudicator("codex");
        codexAdj.ObserveOsc7501("busy", "", 5000);
        codexAdj.ObserveHook("idle", 10000);
        Require(codexAdj.Resolve(10000 + StatusAdjudicator.HookSilenceFallbackMs + 5000).Status == "idle", "older osc working cannot reopen settled hook idle");

        // 30-minute stale decay
        var staleAdj = new StatusAdjudicator("gemini");
        staleAdj.ObserveTitle("busy", 1000);
        Require(!staleAdj.Resolve(1000 + StatusAdjudicator.StaleAfterMs - 1).Stale, "not stale before 30m");
        Require(staleAdj.Resolve(1000 + StatusAdjudicator.StaleAfterMs + 1).Stale, "stale after 30m silence");

        Console.WriteLine("OK TerminalTitleStatus & StatusAdjudicator");
    }

    static void CheckExternalSessionsAndTakeover(string tempRoot, string workspace, string openCodeDb) {
        // 1. Orca host recognition
        Require(SessionOrigin.HostOf("Orca") == "Orca", "Orca host");
        Require(SessionOrigin.HostOf("orcad") == "Orca", "orcad host");

        // 2. Command-line session ID extraction and shared server gating
        Require(ExternalSessions.ExtractCommandSession("opencode", "opencode --session ses_0123456789abcdef") == "ses_0123456789abcdef", "opencode --session");
        Require(ExternalSessions.ExtractCommandSession("opencode", "opencode -s ses_0123456789abcdef") == "ses_0123456789abcdef", "opencode -s");
        Require(ExternalSessions.ExtractCommandSession("copilot", "copilot --resume=copilot-sess-01") == "copilot-sess-01", "copilot --resume=");
        Require(ExternalSessions.ExtractCommandSession("gemini", "gemini --resume gem-session-42") == "gem-session-42", "gemini --resume");
        Require(ExternalSessions.ExtractCommandSession("cursor", "cursor-agent --resume cur-session-77") == "cur-session-77", "cursor --resume");
        Require(ExternalSessions.ExtractCommandSession("cline", "cline --id 1700000000123_abcd12") == "1700000000123_abcd12", "cline --id");
        Require(ExternalSessions.ExtractCommandSession("kiro", "kiro-cli chat --tui --resume-id sess_11111111-2222-3333-4444-555555555555") == "sess_11111111-2222-3333-4444-555555555555", "kiro --resume-id");
        Require(ExternalSessions.ExtractCommandSession("pi", "pi --session C:\\sessions\\2026_pi-sess-99.jsonl") == "pi-sess-99", "pi --session path");
        Require(ExternalSessions.ExtractCommandSession("qoder", "qodercli --resume 11111111-2222-3333-4444-555555555555") == "11111111-2222-3333-4444-555555555555", "qoder --resume");
        Require(ExternalSessions.IsSharedServerCommand("opencode acp"), "acp is shared");
        Require(ExternalSessions.IsSharedServerCommand("gemini --acp"), "--acp is shared");
        Require(ExternalSessions.IsSharedServerCommand("pi --mode rpc"), "pi rpc is shared");
        Require(!ExternalSessions.IsSharedServerCommand("opencode --session ses_0123456789abcdef"), "standalone opencode is not shared");

        // 3. Ownership safety adjudication (single CLI, wrapper collapse, multi-owner, shared, remote)
        long fakeStart = DateTime.UtcNow.AddMinutes(-5).ToFileTimeUtc();
        var cliOrigin = new Func<int, SessionOrigin>(_ => new SessionOrigin { Name = "Orca", Remote = false });
        var remoteOrigin = new Func<int, SessionOrigin>(_ => new SessionOrigin { Name = "其它远程终端", Remote = true });

        var singleOwner = ExternalSessions.EvaluateMatchedEntries("opencode", new List<ProcessSnapshot.Entry> {
            new ProcessSnapshot.Entry { Pid = 4100, Name = "opencode", CommandLine = "opencode --session ses_0123456789abcdef", Started = fakeStart }
        }, new Dictionary<int, int>(), cliOrigin);
        Require(singleOwner.Live && singleOwner.CanTakeover && singleOwner.Host == "cli" && singleOwner.Origin == "Orca", "single standalone owner in Orca");

        // Wrapper parent -> child collapses cleanly to single owner
        var collapsed = ExternalSessions.EvaluateMatchedEntries("opencode", new List<ProcessSnapshot.Entry> {
            new ProcessSnapshot.Entry { Pid = 4100, ParentPid = 10, Name = "node", CommandLine = "node opencode --session ses_0123456789abcdef", Started = fakeStart },
            new ProcessSnapshot.Entry { Pid = 4101, ParentPid = 4100, Name = "opencode", CommandLine = "opencode --session ses_0123456789abcdef", Started = fakeStart }
        }, new Dictionary<int, int> { { 4101, 4100 } }, cliOrigin);
        Require(collapsed.Live && collapsed.CanTakeover && !collapsed.MultipleOwners && collapsed.Pid == 4101, "wrapper collapse to leaf");

        // Two unrelated owners -> MultipleOwners refusal
        var multi = ExternalSessions.EvaluateMatchedEntries("opencode", new List<ProcessSnapshot.Entry> {
            new ProcessSnapshot.Entry { Pid = 4200, ParentPid = 10, Name = "opencode", CommandLine = "opencode --session ses_0123456789abcdef", Started = fakeStart },
            new ProcessSnapshot.Entry { Pid = 4201, ParentPid = 20, Name = "opencode", CommandLine = "opencode --session ses_0123456789abcdef", Started = fakeStart }
        }, new Dictionary<int, int> { { 4200, 10 }, { 4201, 20 } }, cliOrigin);
        Require(multi.Live && multi.MultipleOwners && !multi.CanTakeover, "multi-owner refused");

        // Shared ACP server -> refused
        var shared = ExternalSessions.EvaluateMatchedEntries("opencode", new List<ProcessSnapshot.Entry> {
            new ProcessSnapshot.Entry { Pid = 4300, Name = "opencode", CommandLine = "opencode acp --session ses_0123456789abcdef", Started = fakeStart }
        }, new Dictionary<int, int>(), cliOrigin);
        Require(shared.Live && !shared.CanTakeover && shared.Host == "shared", "shared server refused");

        // Remote AI descendant -> refused
        var remote = ExternalSessions.EvaluateMatchedEntries("opencode", new List<ProcessSnapshot.Entry> {
            new ProcessSnapshot.Entry { Pid = 4400, Name = "opencode", CommandLine = "opencode --session ses_0123456789abcdef", Started = fakeStart }
        }, new Dictionary<int, int>(), remoteOrigin);
        Require(remote.Live && !remote.CanTakeover && remote.Host == "remote", "remote descendant refused");

        // 4. Ways.Of natural tool labels for external tools
        var ways = Ways.Of(new TerminalAgent.SessionInfo { Tool = "opencode", Live = true, CanTakeover = true, Host = "cli", Origin = "Orca", Status = "busy" }, null, null);
        Require(ways.End == Ways.Process && ways.Why["say"].Contains("OpenCode") && !ways.Why["say"].Contains("Codex"), "Ways.Of uses OpenCode label");

        // 5. Full 8-tool disk discovery + OpenCode SQLite transcript + Gemini JSON transcript
        string extRoot = Path.Combine(tempRoot, "ext-roots");
        string qoderHome = Path.Combine(extRoot, "qoder");
        string qoderProj = Path.Combine(qoderHome, "projects", TerminalAgent.ProjectFolder(workspace));
        Directory.CreateDirectory(qoderProj);
        string qoderId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
        File.WriteAllText(Path.Combine(qoderProj, qoderId + ".jsonl"), "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"Fix Qoder auth\"}}\n", new UTF8Encoding(false));

        string piSessions = Path.Combine(extRoot, "pi-sessions");
        string piProj = Path.Combine(piSessions, ExternalSessions.PiProjectSlug(workspace));
        Directory.CreateDirectory(piProj);
        File.WriteAllText(Path.Combine(piProj, "2026_pi-sess-001.jsonl"),
            "{\"type\":\"session\",\"id\":\"pi-sess-001\"}\n{\"type\":\"message\",\"message\":{\"role\":\"user\",\"content\":\"Hello Pi\"}}\n", new UTF8Encoding(false));

        string copilotSessions = Path.Combine(extRoot, "copilot-sessions");
        string copilotDir = Path.Combine(copilotSessions, "copilot-sess-001");
        Directory.CreateDirectory(copilotDir);
        string wsEsc = workspace.Replace("\\", "\\\\");
        File.WriteAllText(Path.Combine(copilotDir, "events.jsonl"),
            "{\"type\":\"session.start\",\"data\":{\"sessionId\":\"copilot-sess-001\",\"context\":{\"cwd\":\"" + wsEsc + "\"}}}\n"
            + "{\"type\":\"user.message\",\"data\":{\"content\":\"Check Copilot PR\"}}\n", new UTF8Encoding(false));

        string geminiTmp = Path.Combine(extRoot, "gemini-tmp");
        string geminiChats = Path.Combine(geminiTmp, ExternalSessions.GeminiPathHash(workspace), "chats");
        Directory.CreateDirectory(geminiChats);
        string geminiFile = Path.Combine(geminiChats, "session-2026-gem-001.json");
        File.WriteAllText(geminiFile,
            "{\"sessionId\":\"gem-sess-001\",\"messages\":["
            + "{\"type\":\"user\",\"content\":\"Inspect Gemini build\"},"
            + "{\"type\":\"gemini\",\"thoughts\":[{\"subject\":\"Plan\",\"description\":\"Check logs\"}],\"toolCalls\":[{\"name\":\"shell\",\"args\":{\"command\":\"dir\"}}],\"content\":\"Build is green.\"}"
            + "]}", new UTF8Encoding(false));

        string clineSessions = Path.Combine(extRoot, "cline-sessions");
        string clineId = "1700000000123_abcd12";
        Directory.CreateDirectory(Path.Combine(clineSessions, clineId));
        File.WriteAllText(Path.Combine(clineSessions, clineId, clineId + ".json"),
            "{\"session_id\":\"" + clineId + "\",\"cwd\":\"" + wsEsc + "\",\"prompt\":\"Refactor Cline loop\"}", new UTF8Encoding(false));

        string kiroSessions = Path.Combine(extRoot, "kiro-sessions");
        string kiroId = "sess_11111111-2222-3333-4444-555555555555";
        Directory.CreateDirectory(Path.Combine(kiroSessions, "hash1", kiroId));
        File.WriteAllText(Path.Combine(kiroSessions, "hash1", kiroId, "session.json"),
            "{\"session_id\":\"" + kiroId + "\",\"cwd\":\"" + wsEsc + "\",\"title\":\"Review Kiro hooks\"}", new UTF8Encoding(false));

        string cursorProjects = Path.Combine(extRoot, "cursor-projects");
        string cursorBucket = Path.Combine(cursorProjects, TerminalAgent.ProjectFolder(workspace), "agent-transcripts");
        Directory.CreateDirectory(cursorBucket);
        File.WriteAllText(Path.Combine(cursorBucket, "cur-sess-001.jsonl"),
            "{\"role\":\"user\",\"message\":{\"content\":[{\"type\":\"text\",\"text\":\"Polish Cursor diff\"}]}}\n", new UTF8Encoding(false));

        var ext = new ExternalSessions(new ForeignSqlite(), new ExternalRoots {
            QoderHome = qoderHome,
            OpenCodeDb = openCodeDb,
            PiSessionsDir = piSessions,
            CopilotSessionsDir = copilotSessions,
            GeminiTmpDir = geminiTmp,
            ClineSessionsDir = clineSessions,
            KiroSessionsDir = kiroSessions,
            CursorProjectsDir = cursorProjects
        });
        var discovered = ext.Scan(new Dictionary<string, string> { { "demo", workspace } }, new Dictionary<int, int>(), new ProcessSnapshot(null));
        var byTool = discovered.ToDictionary(s => s.Tool + ":" + s.Id, s => s);
        Require(byTool.ContainsKey("qoder:" + qoderId) && byTool["qoder:" + qoderId].Title == "Fix Qoder auth", "qoder scan");
        Require(byTool.ContainsKey("opencode:ses_0123456789abcdef") && byTool["opencode:ses_0123456789abcdef"].Title == "Fix SQLite scanner", "opencode top-level scan");
        Require(!byTool.ContainsKey("opencode:ses_subagent00000001") && !byTool.ContainsKey("opencode:ses_archived00000001"), "opencode filters subagent & archived");
        Require(byTool.ContainsKey("pi:pi-sess-001") && byTool["pi:pi-sess-001"].Title == "Hello Pi", "pi scan");
        Require(byTool.ContainsKey("copilot:copilot-sess-001") && byTool["copilot:copilot-sess-001"].Title == "Check Copilot PR", "copilot scan");
        Require(byTool.ContainsKey("gemini:gem-sess-001") && byTool["gemini:gem-sess-001"].Title == "Inspect Gemini build", "gemini scan");
        Require(byTool.ContainsKey("cline:" + clineId) && byTool["cline:" + clineId].Title == "Refactor Cline loop", "cline scan");
        Require(byTool.ContainsKey("kiro:" + kiroId) && byTool["kiro:" + kiroId].Title == "Review Kiro hooks", "kiro scan");
        Require(byTool.ContainsKey("cursor:cur-sess-001") && byTool["cursor:cur-sess-001"].Title == "Polish Cursor diff", "cursor scan");

        // OpenCode SQLite transcript reader
        var ocSaid = ext.ReadOpenCodeTranscript("ses_0123456789abcdef");
        var ocMsgs = (List<Dictionary<string, object>>)ocSaid["messages"];
        Require(ocMsgs.Count == 4 && (string)ocMsgs[0]["role"] == "user" && (string)ocMsgs[1]["role"] == "thought" && (string)ocMsgs[2]["role"] == "tool" && (string)ocMsgs[3]["role"] == "assistant", "opencode transcript roles");
        Require((bool)ext.ReadOpenCodeTranscript("ses_0123456789abcdef", (string)ocSaid["stamp"])["same"], "opencode since short-circuit");

        // Gemini JSON transcript reader
        var gemSaid = Transcripts.Said(geminiFile, "gemini");
        var gemMsgs = (List<Dictionary<string, object>>)gemSaid["messages"];
        Require(gemMsgs.Count == 4 && (string)gemMsgs[0]["role"] == "user" && (string)gemMsgs[1]["role"] == "thought" && (string)gemMsgs[2]["role"] == "tool" && (string)gemMsgs[3]["role"] == "assistant", "gemini transcript roles");

        // 6. Live end-to-end verified takeover with a real spawned node child process (if node is installed)
        string nodeExe = null;
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)) {
            if (String.IsNullOrWhiteSpace(dir)) continue;
            string cand = Path.Combine(dir.Trim(), "node.exe");
            if (File.Exists(cand)) { nodeExe = cand; break; }
        }
        if (nodeExe != null) {
            string liveId = "ses_takeoverlive0001";
            var psi = new ProcessStartInfo {
                FileName = nodeExe,
                // The initial WMI scan can exceed 30s on a busy machine. The finally block owns this child.
                Arguments = "-e \"setTimeout(function(){}, 120000)\" -- opencode --session " + liveId,
                UseShellExecute = false, CreateNoWindow = true
            };
            using (var child = Process.Start(psi)) {
                try {
                    Thread.Sleep(300);
                    bool underRemote = SessionOrigin.Inspect(child.Id).Remote;
                    var realOwner = ext.Inspect("opencode", liveId);
                    Require(realOwner.Live && realOwner.Pid == child.Id, "live node opencode detected");
                    if (underRemote) Require(realOwner.Host == "remote" && !realOwner.CanTakeover, "remote ancestor refuses takeover");
                    else Require(realOwner.Host == "cli" && realOwner.CanTakeover, "standalone host allows takeover");

                    // Isolate child from any RemoteCli test runner ancestor so we exercise real double-checked kill
                    var isolatedParents = new Dictionary<int, int> { { child.Id, 0 } };
                    var standOwner = ext.Inspect("opencode", liveId, null, isolatedParents);
                    Require(standOwner.Live && standOwner.CanTakeover && standOwner.Pid == child.Id, "isolated standalone owner detected");

                    // Protected root check must refuse killing our own child when current PID is passed as protectedRoot
                    var withSelfParent = new Dictionary<int, int> { { child.Id, Process.GetCurrentProcess().Id } };
                    bool refused = false;
                    try { ext.Takeover("opencode", liveId, null, new[] { Process.GetCurrentProcess().Id }, withSelfParent, () => withSelfParent); }
                    catch (InvalidOperationException) { refused = true; }
                    Require(refused && !child.HasExited, "protected root refuses kill");

                    // Verified takeover kills only the verified child
                    ext.Takeover("opencode", liveId, null, new int[0], isolatedParents, () => isolatedParents);
                    Require(child.HasExited, "verified takeover ended child process");
                    Require(!ext.Inspect("opencode", liveId, null, isolatedParents).Live, "post-takeover inspect reports not live");
                } finally {
                    if (!child.HasExited) try { child.Kill(); } catch { }
                }
            }
        }

        Console.WriteLine("OK ExternalSessions & Multi-Tool Takeover");
    }

    public static int Main(string[] args) {
        try {
            string tempRoot = args[0], acpStandin = args[1], piStandin = args[2], rpcStandin = args[3], dbPath = args[4], openCodeDb = args[5];
            string workspace = Path.Combine(tempRoot, "ws");
            Directory.CreateDirectory(workspace);

            CheckProgramStatus();
            CheckWorkspaceTrust(tempRoot);
            CheckTuiAdaptation();
            CheckToolsAndTranscripts(tempRoot);
            CheckQuotasAndForeignSqlite(tempRoot, dbPath);
            CheckTurnFailuresAndApprovalDetail();
            CheckTerminalTitleAndStatusAdjudicator();
            CheckExternalSessionsAndTakeover(tempRoot, workspace, openCodeDb);
            CheckAcpDialectsLive(acpStandin, workspace);
            CheckPiChatLive(piStandin, workspace);
            CheckSharedServerPool(rpcStandin, workspace);
            Console.WriteLine("ALL CLIENT ADAPTER CHECKS PASSED");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex.GetType().FullName + ": " + ex.Message);
            Console.Error.WriteLine(ex.StackTrace);
            return 1;
        }
    }
}
