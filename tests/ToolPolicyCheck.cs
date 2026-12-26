using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Reflection;
using RemoteCli;
using Map = System.Collections.Generic.Dictionary<string, object>;

class PolicyCheck {
    static int failures;
    static void Check(bool ok, string why) {
        if (!ok) { failures++; Console.WriteLine("FAIL " + why); }
    }
    const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    static void Request(TerminalAgent agent, bool refresh) {
        string id = Guid.NewGuid().ToString("N");
        var op = new Map { { "id", id }, { "action", "work_team_models" }, { "tool", "opencode" },
            { "at", (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds }, { "refresh", refresh } };
        typeof(TerminalAgent).GetMethod("Execute", Private).Invoke(agent, new object[] { op, new Map { { "RemoteEnabled", true } } });
        var done = (System.Collections.Generic.Dictionary<string, Map>)typeof(TerminalAgent).GetField("completed", Private).GetValue(agent);
        Check(SpinWait.SpinUntil(() => done.ContainsKey(id), 9000) && done[id].ContainsKey("result"), "model reply");
    }
    static int Calls() {
        string path = Environment.GetEnvironmentVariable("TEST_LAUNCHES");
        return File.Exists(path) ? File.ReadAllLines(path).Length : 0;
    }
    static int Main() {
        try { Run(); return failures == 0 ? 0 : 1; }
        catch (Exception e) {
            var cause = e.GetBaseException();
            Console.WriteLine(cause.GetType().Name + " " + cause.Message + " " + cause.StackTrace);
            return 1;
        }
    }
    static void Run() {
        string dir = Directory.GetCurrentDirectory();
        foreach (Tool tool in Tool.All.Where(t => t.Converses))
            if (Path.GetDirectoryName(TerminalAgent.FindTool(tool.Name)) != Path.Combine(dir, "tools")) throw new Exception(tool.Name);
        File.WriteAllText(Path.Combine(dir, "config.json"), "{}");
        var agent = new TerminalAgent(dir);
        agent.Policy.Change("codex", "manual");
        agent.Policy.Observe("codex", "failed", "login required");
        Check(agent.CanQueueCodex(), "existing signed-out/manual conversations accept queued messages");
        agent.Policy.Change("codex", "off");
        Check(!agent.CanQueueCodex(), "disabled Codex cannot queue");
        agent.Policy.Change("codex", "auto");
        agent.Policy.Observe("codex", "done", "");
        foreach (string tool in new[] { "claude", "codex", "claude" }) {
            string id = Guid.NewGuid().ToString();
            var offer = agent.Peers.Offer(tool, dir, id, "demo");
            Check(offer != null, "MCP");
            using (var chat = Chat.Open(tool, TerminalAgent.FindTool(tool), dir, id, false, "full", _ => {}, agent.Quotas, offer))
                Thread.Sleep(450);
        }
        typeof(TerminalAgent).GetMethod("OrganizeModels", Private).Invoke(agent, new object[] { "opencode" });
        Check(Calls() == 0, "organizer must not probe manual tools");
        agent.Models.Listed();
        Console.WriteLine("three MCP chats: " + Calls());
        agent.Models.Listed(force: true);
        Console.WriteLine("after panel refresh: " + Calls());
        var tools = new[] { "opencode", "claude", "codex", "agy" };
        Func<string, Quotas.Window[]> limits = t => t == "opencode" ? null : new[] { new Quotas.Window { Used = 85 } };
        string chosen = "";
        var hands = new Delegations.Hands(agent.Policy) {
            Available = () => tools, Limits = limits,
            Begin = x => { chosen = x.Tool; return new Delegations.Began { Terminal = x.Terminal }; }
        };
        var tasks = new Delegations(hands);
        tasks.Start("parent", "claude", new Map { { "task", "test" } });
        var teams = new Teams(Path.Combine(dir, "test.dat"), new Teams.Hands(agent.Policy) { Available = () => tools, Limits = limits });
        var fallback = typeof(Teams).GetMethod("FallbackTool", BindingFlags.Instance | BindingFlags.NonPublic)
            .Invoke(teams, new object[] { new Teams.Team { Tools = tools }, "claude", "" }) as string;
        var readings = tools.Skip(1).Select(t => new Map { { "tool", t }, { "windows", new[] { new Map { { "used", 85 } } } } });
        var backup = LimitRecovery.PickFailoverTool("claude", tools, readings, policy: agent.Policy);
        Console.WriteLine("assignment={0} fallback={1} recovery={2} total={3}", chosen, fallback, backup.Tool, Calls());
        Check(Calls() == 0, "background OpenCode launches");
        Check(chosen == "codex" && fallback == "codex" && backup.Tool == "codex", "known before unknown");
        // Even when eligible, an unknown limit must not outrank any of the three 85%-used tools.
        agent.Policy.Change("opencode", "auto");
        chosen = "";
        tasks.Start("auto-parent", "claude", new Map { { "task", "test" } });
        fallback = typeof(Teams).GetMethod("FallbackTool", Private)
            .Invoke(teams, new object[] { new Teams.Team { Tools = tools }, "claude", "" }) as string;
        backup = LimitRecovery.PickFailoverTool("claude", tools, readings, policy: agent.Policy);
        Check(chosen == "codex" && fallback == "codex" && backup.Tool == "codex", "eligible unknown after 85% used");
        agent.Policy.Change("opencode", "manual");
        Request(agent, false);
        Request(agent, false);
        Console.WriteLine("two explicit requests: " + Calls());
        Check(Calls() == 1, "manual catalog cache");
        string shim = Path.Combine(dir, "bad.cmd");
        File.WriteAllText(shim, "@%~dp0node_modules\\opencode\\bin.js\r\n");
        Check(!ToolPolicy.Installed(shim), "broken npm shim is missing");
        var policy = new ToolPolicy(dir, TerminalAgent.FindTool);
        policy.Change("opencode", "off");
        Check(policy.Refusal("opencode", false).Contains("已停用"), "off refusal");
        Check(!policy.Allows("opencode", true), "off is not automatic");
        policy.Change("opencode", "manual");
        Check(policy.Allows("opencode", false), "manual remains selectable");
        Request(agent, true);
        Console.WriteLine("after explicit refresh: " + Calls());
        Check(Calls() == 2, "explicit manual refresh");
        policy.Observe("codex", "failed", "login required");
        Check(!policy.Allows("codex", true) && policy.Allows("codex") && policy.Refusal("codex", false) == null, "signed-out manual allowed");
        policy.Observe("codex", "done", "");
        Check(policy.Allows("codex", true), "success clears signed-out");
        Check(Teams.IsExhausted(new[] { new Quotas.Window { Used = 99.6 } }) && ToolPolicy.Rank(99.5) == 2 && ToolPolicy.Rank(99.4) == 0, "threshold");
        var savedTeam = new Map { { "id", Guid.NewGuid().ToString("N") }, { "mode", "lead" },
            { "tools", new[] { "claude", "opencode" } }, { "state", "paused" } };
        var restored = (Teams.Team)typeof(Teams).GetMethod("Read", Private).Invoke(teams, new object[] { savedTeam });
        Check(Teams.LeaderFirst(restored, "", agent.Policy).Contains("OpenCode"), "old manual member in prompt");
        hands.CrewOf = parent => Teams.CrewOf(restored);
        chosen = "";
        tasks.Start("lead", "claude", new Map { { "task", "test" }, { "tool", "opencode" } });
        Check(chosen == "opencode", "named manual member");
        chosen = "";
        tasks.Start("lead2", "claude", new Map { { "task", "test" } });
        Check(chosen == "opencode", "pick within roster");
        hands.CrewOf = null;
        chosen = "";
        var refused = tasks.Start("other", "claude", new Map { { "task", "test" }, { "tool", "opencode" } });
        Check(chosen == "" && !true.Equals(refused["ok"]) && Convert.ToString(refused["error"]).Contains("Codex"), "manual tool refused outside roster with alternatives");
        hands.Available = () => new[] { "opencode" };
        chosen = "";
        var none = tasks.Start("ordinary", "claude", new Map { { "task", "test" } });
        Check(chosen == "" && !true.Equals(none["ok"]) && new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(none).Contains("当前 AI"), "no automatic tools");
        agent.Policy.Change("claude", "off");
        string tid = Guid.NewGuid().ToString("N");
        var saved = new Map { { "id", tid }, { "session", Guid.NewGuid().ToString() }, { "tool", "claude" }, { "form", "chat" }, { "seq", 1 }, { "folder", dir } };
        typeof(TerminalAgent).GetMethod("Return", Private).Invoke(agent, new object[] { saved, new Map() });
        var terminals = (System.Collections.IDictionary)typeof(TerminalAgent).GetField("terminals", Private).GetValue(agent);
        Check(terminals.Contains(tid), "restore open chat when off");
        if (terminals.Contains(tid)) Check((bool)typeof(TerminalAgent).GetMethod("RestartMember", Private).Invoke(agent, new object[] { tid, "", "" }), "restart existing member");
        if (terminals.Contains(tid)) typeof(TerminalAgent).GetMethod("CloseMember", Private).Invoke(agent, new object[] { tid });
        agent.Policy.Change("codex", "off");
        string sid = "019a0000-0000-7000-8000-000000000001";
        var history = (System.Collections.IList)typeof(TerminalAgent).GetField("sessions", Private).GetValue(agent);
        history.Add(new TerminalAgent.SessionInfo { Id = sid, Tool = "codex", Dir = "demo" });
        var delete = new Map { { "id", Guid.NewGuid().ToString("N") }, { "action", "session_delete" },
            { "at", (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds }, { "session", sid }, { "tool", "codex" } };
        var prefs = new Map { { "RemoteEnabled", true }, { "RemoteDirs", new[] { "demo=" + dir } } };
        typeof(TerminalAgent).GetMethod("Execute", Private).Invoke(agent, new object[] { delete, prefs });
        Check(history.Count == 1 && !((System.Collections.IList)typeof(TerminalAgent).GetField("sessions", Private).GetValue(agent)).Contains(history[0]), "archive history when off");
        foreach (string bad in new[] { "[1]", "{", "null", @"{""codex"":[],""agy"":""bad"",""unknown"":""auto"",""pi"":""off""}" }) {
            File.WriteAllText(Path.Combine(dir, "tool-policy.json"), bad);
            try {
                var loaded = new ToolPolicy(dir, TerminalAgent.FindTool);
                Check(loaded.Mode("codex") == "auto" && loaded.Mode("agy") == "auto" && loaded.Mode("unknown") == "manual" && (!bad.Contains("pi") || loaded.Mode("pi") == "off"), "invalid modes");
            } catch (Exception) { Check(false, "malformed policy throws"); }
        }
        if (failures != 0) return;
        Console.WriteLine("policy assertions passed");
    }
}
