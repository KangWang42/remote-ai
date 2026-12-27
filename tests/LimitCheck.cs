using System;
using System.IO;
using System.Threading;
using System.Reflection;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using RemoteCli;
using Row = System.Collections.Generic.Dictionary<string, object>;

class LimitCheck {
    static readonly BindingFlags Hidden = BindingFlags.Instance | BindingFlags.NonPublic;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static TerminalAgent agent;
    static string tid = Id(), folder, scenario;
    static Row prefs;
    static string Id() { return Guid.NewGuid().ToString("N"); }
    static long Now() { return DateTimeOffset.UtcNow.ToUnixTimeSeconds(); }
    static T Field<T>(string key) { return (T)typeof(TerminalAgent).GetField(key, Hidden).GetValue(agent); }
    static object Gate { get { return Field<object>("work"); } }
    static TerminalAgent.LiveTerminal Live { get { lock (Gate) return Field<Dictionary<string, TerminalAgent.LiveTerminal>>("terminals")[tid]; } }
    static void Check(bool yes, string what) { if (!yes) throw new Exception(scenario + ": " + what); }
    static void Wait(Func<bool> ok, string what) { Check(SpinWait.SpinUntil(ok, 14000), what); }
    static string Op(string action, Row args, bool wait = true) {
        string id = Id();
        args["action"] = action; args["id"] = id; args["at"] = Now(); args["terminal"] = tid;
        lock (Gate) typeof(TerminalAgent).GetMethod("Execute", Hidden).Invoke(agent, new object[] {args, prefs});
        if (!wait) return "";
        var done = Field<Dictionary<string, Row>>("completed");
        Wait(() => { lock (Gate) return done.ContainsKey(id); }, "receipt " + action);
        lock (Gate) return (string)done[id]["error"];
    }
    static Row State() {
        var method = typeof(LimitRecovery).GetMethod("View");
        if (method == null) return null;
        var result = method.Invoke(agent.LimitRecovery, new object[] {tid});
        return result == null ? null : Json.Deserialize<Row>(Json.Serialize(result));
    }
    static string Status() { var row = State(); return row == null ? "" : (string)row["state"]; }
    static void Pump(long at) {
        lock (Gate) typeof(TerminalAgent).GetMethod("RecoverLimits", Hidden).Invoke(agent, new object[] {prefs, at * 1000});
    }
    static int Main(string[] args) {
        scenario = args[0]; folder = args[1]; prefs = Json.Deserialize<Row>(File.ReadAllText(Path.Combine(folder, "config.json")));
        agent = new TerminalAgent(folder);
        agent.HandoverSilenceMs = 600;
        try { Test(); Console.WriteLine(scenario + " OK"); return 0; }
        catch (Exception e) { Console.WriteLine(e.GetBaseException().Message); return 1; }
        finally {
            foreach (var live in Field<Dictionary<string, TerminalAgent.LiveTerminal>>("terminals").Values) live.Pty.Dispose();
            agent.SharedServers.Dispose();
        }
    }
    static void Test() {
        long reset = Now() + 60;
        bool automatic = scenario.StartsWith("auto");
        if (automatic) Check(Op("settings_change", new Row { {"name", "limit_auto"}, {"value", true} }) == "", "setting");
        if (scenario == "auto-manual" || scenario == "auto-off") agent.Policy.Change("codex", scenario.Substring(5));
        if (scenario != "unknown") agent.Quotas.Note("claude", new[] {new Quotas.Window {Name="five_hour", Used=100, Resets=reset}});
        if (scenario == "refresh") {
            agent.Quotas.Note("claude", new[] {new Quotas.Window {Name="five_hour", Used=95, Resets=reset}});
            typeof(Quotas).GetField("nextClaude", Hidden).SetValue(agent.Quotas, DateTime.UtcNow.AddMinutes(5));
        }
        if (scenario != "auto-unknown") agent.Quotas.Note("codex", new[] {new Quotas.Window {Name="300m", Used=18, Resets=reset}});
        string err = Op("start", new Row { {"tool", "claude"}, {"dir", "demo"}, {"form", "chat"}, {"mode", "edit"} });
        Check(err == "", err);
        var old = Live;
        Wait(() => old.Chat.Status == "idle", "ready");
        if (scenario == "team") {
            var team = new Teams.Team {Id=Id(), State="finished"};
            team.Members["leader"] = tid;
            ((List<Teams.Team>)typeof(Teams).GetField("items", Hidden).GetValue(agent.Teams)).Add(team);
        }
        var text = scenario == "rate" ? "limit-test-rate-only" : scenario == "soft" ? "limit-test-soft" : "limit-test-hard";
        Check(Op("say", new Row { {"text", text + " finish work sk-test-1234567890abcde"} }) == "", "say");
        Wait(() => old.Chat.LastOutcome != "", "turn ended");
        if (scenario == "rate" || scenario == "team") { Thread.Sleep(550); Check(State() == null, "rate limit armed"); return; }
        Wait(() => Status() == "paused", "no paused state");
        var row = State();
        var change = new Row { {"choice", "switch"}, {"tool", "codex"}, {"run", row["run"]} };
        if (scenario == "child" || scenario == "no-checkpoint") {
            agent.LimitRecovery.Clear(tid);
            if (scenario == "child") {
                var tasks = (Dictionary<string, Delegations.Task>)typeof(Delegations).GetField("tasks", Hidden).GetValue(agent.Delegations);
                tasks[tid] = new Delegations.Task {Id=Id(), Parent=Id(), Child=tid, State="failed"};
            }
            tid = Id();
            string answer = Op("start", new Row { {"tool", "codex"}, {"form", "chat"}, {"dir", "demo"}, {"text", "check"},
                {"from_tool", "claude"}, {"from", old.Chat.Session} });
            Check(answer == "", "legacy handover: " + answer);
            return;
        }
        if (scenario.StartsWith("due-")) {
            var armed = agent.LimitRecovery.Get(tid);
            if (scenario == "due-target") { armed.Target = "codex"; armed.Error = "启动失败"; }
            Check(Op("limit", new Row { {"choice", "wait"}, {"run", row["run"]} }) == "", "arm");
            Check(armed.Target == "" && armed.Error == "", "stale target");
            var folders = Field<HashSet<string>>("limitFolders");
            string session = old.Chat.Session;
            var opening = new System.Threading.Tasks.TaskCompletionSource<bool>();
            if (scenario == "due-init") typeof(Chat).GetField("opened", Hidden).SetValue(old.Chat, opening);
            if (scenario == "due-folder") folders.Add(argsRoot());
            if (scenario == "due-start") typeof(Chat).GetProperty("Session").SetValue(old.Chat, "", null);
            if (scenario == "due-start" || scenario == "due-busy")
                typeof(Chat).GetProperty("Status").SetValue(old.Chat, scenario == "due-start" ? "starting" : "busy", null);
            if (scenario == "due-new") typeof(Chat).GetProperty("Session").SetValue(old.Chat, Id(), null);
            if (scenario == "due-off") agent.Policy.Change("claude", "off");
            if (scenario == "due-expired") reset += 90000;
            Pump(reset);
            var saved = new LimitRecovery(folder).Get(tid);
            if (scenario == "due-new" || scenario == "due-off" || scenario == "due-expired") {
                Check(saved != null && saved.State == "failed" && saved.Error != "" && !saved.Fired, "no cancellation reason");
                return;
            }
            if (scenario != "due-target") {
                Check(saved != null && saved.State == "waiting" && saved.ResetAtMs == reset * 1000 && !saved.Fired, "lost waiting");
                folders.Clear();
                opening.SetResult(true);
                typeof(Chat).GetProperty("Session").SetValue(old.Chat, session, null);
                typeof(Chat).GetProperty("Status").SetValue(old.Chat, "idle", null);
            }
            Pump(reset + 1); Pump(reset + 2);
            Wait(() => old.Chat.Said.Contains("continued once"), "not resumed");
            return;
        }
        if (scenario == "refresh") {
            agent.Quotas.Note("codex", new[] {new Quotas.Window {Name="300m", Used=25, Resets=reset}});
            Check(SpinWait.SpinUntil(() => { Pump(Now()); return Convert.ToInt64(State()["resets"]) > reset &&
                Convert.ToInt32(State()["remaining"]) == 75; }, 3000), "stale reset or recommendation");
            Check(File.ReadAllLines(Path.Combine(folder, "usage.jsonl")).Length == 1, "duplicate usage");
            return;
        }
        if (scenario == "legacy" || scenario == "legacy-ok") {
            string previous = tid;
            tid = Id();
            string answer = Op("start", new Row { {"tool", "codex"}, {"form", "chat"}, {"dir", "demo"}, {"text", "check"},
                {"from_tool", "claude"}, {"from", old.Chat.Session}, {"model", scenario == "legacy" ? "test-refused" : ""} });
            if (scenario == "legacy") {
                tid = previous;
                Check(answer != "" && Live == old && !old.Chat.Closed, "old start dropped source");
                Check(Op("say", new Row { {"text", "继续"} }) == "", "cannot resume");
            } else {
                Check(answer == "" && Live.Tool == "codex", "old start did not switch");
                Wait(() => Live.Chat.Said.Contains("接着处理"), "legacy receiver");
                Check(File.ReadAllText(Path.Combine(folder, "log.jsonl")).Contains("git diff"), "lost checkpoint");
            }
            return;
        }
        if (scenario == "model") {
            change["tool"] = "claude"; change["model"] = "alternate";
            Check(Op("limit", change) == "", "same tool");
            Wait(() => Live != old, "model switch");
            Check(Live.Tool == "claude" && Live.Model == "alternate" && Live.Mode == "edit", "model or permission");
            return;
        }
        if (scenario == "unknown") {
            Check(Convert.ToInt64(row["resets"]) == 0 && Op("limit", new Row { {"choice", "wait"}, {"run", row["run"]} }) != "", "unknown reset"); return;
        }
        if (scenario == "wait" || scenario == "close" || scenario == "interrupt" || scenario == "cancel" || scenario == "restart" || scenario == "stale") {
            Check(Op("limit", new Row { {"choice", "wait"}, {"run", row["run"]} }) == "" && Status() == "waiting", "waiting");
            if (scenario == "restart") {
                agent.KeepForRestart(); old.Pty.Dispose(); agent.SharedServers.Dispose(); agent = new TerminalAgent(folder);
                var saved = Field<List<Row>>("returning")[0];
                typeof(TerminalAgent).GetMethod("Return", Hidden).Invoke(agent, new object[] {saved, prefs});
                Wait(() => Live.Chat.HandshakeComplete && Live.Chat.Status == "idle", "restored chat");
                Check(Status() == "waiting", "restart lost waiting state");
            }
            if (scenario == "close") Check(Op("close", new Row()) == "", "close");
            if (scenario == "interrupt") Check(Op("limit", new Row { {"choice", "cancel"}, {"run", row["run"]} }) == "" && Status() == "paused", "cancel");
            if (scenario == "cancel") Check(Op("say", new Row { {"text", "只读请教 new request"} }) == "", "interruption");
            if (scenario == "stale") reset += 90000;
            Pump(reset); Pump(reset + 1); Thread.Sleep(400);
            Check(Status() != "waiting", "timer not consumed"); return;
        }
        if (automatic) {
            Pump(Now());
            if (scenario == "auto-manual" || scenario == "auto-off" || scenario == "auto-unknown") {
                Thread.Sleep(200); Check(Live == old && Status() == "paused", "ineligible auto"); return;
            }
        } else {
            Check((string)row["suggest"] == "codex" && Convert.ToInt32(row["remaining"]) == 82, "recommendation");
            if (scenario == "refuse") change["model"] = "test-refused";
            Op("limit", change, false);
            if (scenario == "race") {
                Check(Op("limit", new Row(change)) != "", "duplicate");
                Check(Op("say", new Row {{"text", "interleaved"}}) != "", "source can write during switch");
            }
        }
        if (scenario == "stop-transfer" || scenario == "close-transfer") {
            Wait(() => File.Exists(Path.Combine(argsRoot(), "waiting")), "receiver started");
            bool closing = scenario == "close-transfer";
            Check(Op(closing ? "close" : "stop", new Row()) == "", "cannot cancel");
            Wait(() => { lock (Gate) return Field<HashSet<string>>("limitFolders").Count == 0 &&
                Field<HashSet<TerminalAgent.LiveTerminal>>("replacementCandidates").Count == 0; }, "candidate leaked");
            Check(Live == old && !File.Exists(Path.Combine(folder, "handovers.json")), "late commit");
            if (closing) Wait(() => old.Chat.Closing && State() == null, "close original");
            else Check(Status() == "paused" && Op("say", new Row {{"text", "继续"}}) == "", "resume after stop");
            return;
        }
        Wait(() => Status() == "failed" || Live != old, "switch incomplete");
        if (scenario == "split" || scenario == "silent" || scenario == "thought-limit") {
            Check(Live == old && Status() == "failed", "false commit");
            string id = (string)Json.Deserialize<Row>(File.ReadAllLines(Path.Combine(folder, "log.jsonl"))[1])["session"];
            Check(agent.Marks.Is("replaced", "codex", id), "abandoned session visible");
            if (scenario == "silent") Check(((string)State()["error"]).Contains("没有输出"), "timeout reason");
            Check(Op("say", new Row {{"text", "继续"}}) == "", "could not resume");
            return;
        }
        if (scenario == "approve") {
            Check(Live != old && Live.Chat.Status == "confirm" && Live.Chat.Asking.Contains("git diff"), "lost approval");
            string ask = (string)Json.Deserialize<Row>(Json.Serialize(Live.Chat.QuickApproval))["id"];
            Check(Op("answer", new Row {{"ask", ask}, {"decision", "allow"}}) == "", "answer rejected");
        }
        if (scenario == "thinking" || scenario == "read-first" || scenario == "prose")
            Check(Live != old && Live.Chat.Status == "busy" && Live.Chat.LastOutcome == "", "waited for prose");
        if (scenario == "refuse" || scenario == "exit" || scenario == "second" || scenario == "soft-second") {
            Check(Live == old && !old.Chat.Closed && Status() == "failed", "lost original");
            Check(!File.Exists(Path.Combine(folder, "handovers.json")), "premature link");
            Check(Op("say", new Row { {"text", "继续"} }) == "", "original not usable");
            Wait(() => old.Chat.Said.Contains("continued once"), "old reply"); return;
        }
        Check(Live.Tool == "codex" && Live.Mode == "edit" && Live.Id == tid, "identity or permission changed");
        Wait(() => Live.Chat.LastOutcome != "", "receiver reply");
        Check(!agent.Marks.Is("replaced", "codex", Live.Chat.Session), "success hidden");
        if (scenario == "approve" || scenario == "thinking" || scenario == "read-first")
            Check(Live.Chat.Said.Contains("接着处理"), "receiver did not finish");
        Check(File.Exists(Path.Combine(folder, "handovers.json")), "no link");
        if (scenario == "after") Check(Live.Chat.LastOutcome == "failed" && File.Exists(Path.Combine(argsRoot(), "new.txt")), "lost edit");
        if (scenario == "auto-second") {
            Wait(() => Status() == "paused", "second pause");
            agent.Quotas.Note("claude", new[] {new Quotas.Window {Name="five_hour", Used=10, Resets=reset}});
            Wait(() => { Pump(Now()); return Convert.ToInt64(State()["resets"]) > reset; }, "Codex reset not refreshed");
            Check(Status() == "paused" && Live.Tool == "codex", "auto loop");
        }
        string tool, sid, title;
        foreach (string line in File.ReadAllLines(Path.Combine(folder, "log.jsonl"))) {
            var msg = Json.Deserialize<Row>(line);
            if ((string)msg["tool"] != "codex") continue;
            string prompt = (string)msg["text"];
            Check(Handovers.IsHandoverMessage(prompt) && Handovers.ParseHandoverSource(prompt, out tool, out sid, out title) && tool == "claude", "unparseable prompt");
            Check(Handovers.StripAsk(prompt).Contains("finish work") && !prompt.Contains("1234567890abcde") && prompt.Contains("git diff"), "missing or unsafe request");
            Check(prompt.Contains(scenario == "git" ? "refs/remote-ai/checkpoints/" : "未创建"), "checkpoint status"); return;
        }
        Check(false, "missing prompt");
    }
    static string argsRoot() { return agent.ProjectFolders()["demo"]; }
}
