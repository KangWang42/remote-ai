using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Threading;
using RemoteCli;
using Row = System.Collections.Generic.Dictionary<string, object>;

class EmptySwitchCheck {
    static void Check(bool ok, string message) { if (!ok) throw new Exception(message); }
    static string Id() { return Guid.NewGuid().ToString("N"); }
    static void Main(string[] args) {
        var agent = new TerminalAgent(args[0]);
        var flags = BindingFlags.Instance | BindingFlags.NonPublic;
        var run = typeof(TerminalAgent).GetMethod("Execute", flags);
        var work = typeof(TerminalAgent).GetField("work", flags).GetValue(agent);
        var live = (Dictionary<string, TerminalAgent.LiveTerminal>)typeof(TerminalAgent).GetField("terminals", flags).GetValue(agent);
        var done = (Dictionary<string, Row>)typeof(TerminalAgent).GetField("completed", flags).GetValue(agent);
        var prefs = new Row { {"RemoteEnabled", true}, {"RemoteMaxMode", "full"}, {"RemoteDirs", new[] { "demo=" + args[0] }} };
        Action<Row> execute = op => { lock (work) run.Invoke(agent, new object[] {op, prefs}); };
        Func<string, string> receipt = id => {
            Check(SpinWait.SpinUntil(() => { lock (work) return done.ContainsKey(id); }, 17000), "missing receipt");
            lock (work) return (string)done[id]["error"];
        };
        Func<string, string, Row, string> start = (terminal, tool, op) => {
            string id = op.ContainsKey("id") ? (string)op["id"] : Id();
            op["id"] = id; op["terminal"] = terminal; op["action"] = "start"; op["tool"] = tool;
            op["dir"] = "demo"; op["form"] = "chat"; op["at"] = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            execute(op);
            return receipt(id);
        };
        try {
            string old = Id(), next = Id(), last = Id();
            string mode = args[1] == "read" ? "read" : "edit";
            string error = start(old, "agy", new Row { {"mode", mode} });
            Check(error == "", error);
            var chat = live[old].Chat;
            if (args[1] == "starting") Check(chat.Status == "starting" && chat.Session.Length == 0, "waiting for ACP session");
            else Check(SpinWait.SpinUntil(() => chat.Status == "idle", 5000) && chat.Session.Length > 0, "ACP ready");
            Func<Row> replace = () => new Row { {"reopen", old}, {"replace_empty", true}, {"model", "gpt-6.2-astra"}, {"effort", "high"} };
            if (args[1] == "switch") {
                agent.Policy.Change("codex", "off");
                Check(start(Id(), "codex", replace()).Contains("停用") && !chat.Closed && live.Count == 1, "off lost draft");
                agent.Policy.Change("codex", "manual");
                agent.Policy.Observe("codex", "failed", "login required");
            }
            if (args[1] == "slow") {
                Check(start(last, "agy", new Row()) == "", "second chat");
                Check(SpinWait.SpinUntil(() => live[last].Chat.Status == "idle", 5000), "second ready");
                var op = replace();
                op["model"] = "test-slow";
                string outcome = null;
                var thread = new Thread(() => { outcome = start(next, "codex", op); });
                thread.Start();
                Check(SpinWait.SpinUntil(() => File.Exists(Path.Combine(args[0], "waiting")), 5000), "slow handshake");
                var timer = System.Diagnostics.Stopwatch.StartNew();
                lock (work) { Check(live.ContainsKey(last), "heartbeat"); }
                long heartbeat = timer.ElapsedMilliseconds;
                Func<string, string, string> command = (terminal, action) => {
                    string id = Id();
                    execute(new Row {{"id", id}, {"terminal", terminal}, {"at", DateTimeOffset.UtcNow.ToUnixTimeSeconds()},
                        {"action", action}, {"text", "during handshake"}});
                    return receipt(id);
                };
                string say = command(last, "say"), stop = command(last, "stop");
                long elapsed = timer.ElapsedMilliseconds;
                execute(new Row(op));
                string conflict = start(Id(), "codex", replace());
                string first = command(old, "say");
                thread.Join();
                Console.WriteLine("heartbeat {0}ms, say + stop by {1}ms", heartbeat, elapsed);
                Check(elapsed < 1000 && say == "" && stop == "", "other terminal blocked");
                Check(conflict != "" && outcome != "" && first == "" && !chat.IsEmpty && !chat.Closed && live.Count == 2
                    && !live.ContainsKey(next) && chat.RecentMessages().Exists(m => (string)m["text"] == "during handshake"), "lost first turn");
                Check(start(next, "codex", op) == outcome, "repeat receipt");
            } else if (args[1] == "restart") {
                var op = replace();
                Check(start(next, "codex", op) == "", "start before restart");
                agent.KeepForRestart();
                live[next].Pty.Dispose();
                agent.SharedServers.Dispose();
                agent = new TerminalAgent(args[0]);
                work = typeof(TerminalAgent).GetField("work", flags).GetValue(agent);
                live = (Dictionary<string, TerminalAgent.LiveTerminal>)typeof(TerminalAgent).GetField("terminals", flags).GetValue(agent);
                done = (Dictionary<string, Row>)typeof(TerminalAgent).GetField("completed", flags).GetValue(agent);
                var kept = (List<Row>)typeof(TerminalAgent).GetField("returning", flags).GetValue(agent);
                var restore = typeof(TerminalAgent).GetMethod("Return", flags);
                var removed = new Row(kept[0]);
                removed["dir"] = "removed";
                removed["worktree"] = "orphan";
                restore.Invoke(agent, new object[] {removed, prefs});
                Check(live.Count == 0, "restored worktree from removed project");
                restore.Invoke(agent, new object[] {kept[0], prefs});
                Check(live[next].Chat.IsEmpty && live[next].Mode == mode, "restart lost draft or mode");
                Check(start(next, "codex", op) == "" && done[(string)op["id"]].ContainsKey("result") && live.Count == 1, "restart receipt");
            } else if (args[1] != "continue" && args[1] != "read") {
                foreach (string field in new[] { "worktree", "session", "text", "restart", "from", "branch" }) {
                    var bad = replace();
                    bad[field] = "unexpected";
                    Check(start(Id(), "codex", bad) != "" && !chat.Closed, "accepted " + field);
                }
                var refused = replace();
                refused["model"] = "test-refused";
                Check(start(Id(), "codex", refused) != "" && live.Count == 1 && !chat.Closed, "failed launch lost source");
                error = start(next, "codex", replace());
                Check(error == "", error);
                Check(live.Count == 1 && live[next].Mode == "edit" && live[next].Chat.IsEmpty && live[next].Chat.Status == "idle", "replacement");
                var adjust = replace();
                adjust["reopen"] = next;
                adjust["effort"] = "medium";
                error = start(last, "codex", adjust);
                Check(error == "", error);
                Check(live.Count == 1 && live[last].Effort == "medium" && live[last].Chat.IsEmpty, "change thinking effort");
                var marks = new Marks(Path.Combine(args[0], "conversation-marks.json"));
                Check(marks.Replaced().Length > 0, "replaced metadata must remain excluded after a restart");
                Check(!File.Exists(Path.Combine(args[0], "handovers.json")), "unexpected handover");
            } else {
                chat.Say("只读请教 first request", Id());
                Check(SpinWait.SpinUntil(() => chat.Status == "idle" && chat.Said.Length > 0, 5000), "first reply");
                Check(start(Id(), "codex", replace()) != "" && !chat.Closed, "overwrote a conversation");
                error = start(last, "codex", new Row { {"from_tool", "agy"}, {"from", chat.Session}, {"text", "continue"} });
                Check(error == "", error);
                Check(SpinWait.SpinUntil(() => live[last].Chat.Said.Length > 0, 5000), "continued");
                Check(live[last].Mode == mode, "handover changed " + mode + " to " + live[last].Mode);
            }
            Console.WriteLine(args[1] + " OK");
        } catch (Exception e) { Console.Error.WriteLine(e.Message); Environment.ExitCode = 1; } finally {
            foreach (var t in live.Values) t.Pty.Dispose();
            agent.SharedServers.Dispose();
        }
    }
}
