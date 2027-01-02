using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using RemoteCli;

/// 分工协作 from its start to its end: a leader (agent-windows/Teams.cs) that gives work out with the task tools
/// (Delegations.cs, Crew.cs), wired as RemoteCliAgent wires them, every conversation played. Who may be given work,
/// each result reaching the leader as it comes, when the task is over, and what is kept when the leader fails, is
/// replaced, is stopped, or the program starts again.
public static class LeadCheck {
    static int checks;
    static void Require(bool yes, string why) { checks++; if (!yes) throw new Exception(why); }

    /// One computer: its conversations, and the two parts under test.
    sealed class Computer {
        public readonly Dictionary<string, string> States = new Dictionary<string, string>();
        public readonly Dictionary<string, string> Tools = new Dictionary<string, string>();       // "<tool>[:read][#model][~effort]"
        public readonly List<string[]> Told = new List<string[]>();
        public readonly List<string> Stopped = new List<string>(), Closed = new List<string>(), Leaders = new List<string>(), Restarts = new List<string>();
        public readonly Dictionary<string, double> Used = new Dictionary<string, double>();
        public long Resets;
        public string[] Installed = { "claude", "codex", "agy" };
        public string[] Projects = { "web-shop", "探针", "论文" };
        public Dictionary<string, string> Paths = new Dictionary<string, string> { { "探针", @"E:\work\Monitor" } };
        public Dictionary<string, string[]> Titles;
        public Teams Teams; public Delegations Tasks;
        public Action<string> Discover;
        public bool RefuseDelivery;
        public readonly HashSet<string> ReadOnly = new HashSet<string>();
        public Action<string> OnDelivery;
        /// Work is begun only beside a giver that is there, as the agent does it.
        public bool Strict;
        /// The numbers conversations have in their tools, where a check needs real ones; and those that do not close.
        public readonly Dictionary<string, string> Numbers = new Dictionary<string, string>();
        public readonly HashSet<string> Stuck = new HashSet<string>();
        public void Look() { lock (Work) { Tasks.Sweep(); Teams.Sweep(StateOf); } }
        static int made;
        /// The agent's own lock: held while a conversation is told something and while Sweep looks (RemoteCliAgent.cs).
        public readonly object Work = new object();
        public void Sweep() { lock (Work) Teams.Sweep(StateOf); }
        public Computer(string file) {
            Tasks = new Delegations(new Delegations.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
                Begin = one => { if (Strict && StateOf(one.Parent).Length == 0) throw new InvalidOperationException("原对话已结束"); Open(one.Terminal, one.Tool, one.Read, one.Model, one.Effort, one.Words); if (one.Session.Length > 0) Tools[one.Terminal] += "=" + one.Session; string project = one.Dir.Length > 0 ? one.Dir : "web-shop"; string root = "ROOT:" + project; return new Delegations.Began { Terminal = one.Terminal, Worktree = one.Worktree ? root + "/wt" : "", WorktreeId = one.Worktree ? "wt-" + one.Terminal : "", Branch = one.Worktree ? "remote/" + one.Terminal : "", Project = project, Root = root, Folder = one.Worktree ? root + "/wt" : root, Mode = one.Read ? "read" : "full" }; },
                StateOf = StateOf, SessionOf = t => Numbers.ContainsKey(t) ? Numbers[t] : "session-" + t, Answer = (t, ask, decision) => { States[t] = "busy"; return true; },
                CanRetryDelivery = t => Teams.CanReceiveTasks(t),
                AutoTeam = t => Teams.CanRetryMember(t),
                ClaimRetry = (t, id, due) => Teams.ClaimMemberRetry(t, id, due),
                Say = (t, words) => {
                    if (RefuseDelivery) throw new InvalidOperationException("delivery unavailable");
                    Say(t, words);
                    if (OnDelivery != null) OnDelivery(t);
                    Teams.Told(t);
                },
                Stop = t => Stopped.Add(t), Close = t => { Closed.Add(t); States[t] = ""; },
                Card = (t, card) => Teams.Board(t, card), CrewOf = t => Teams.CrewOf(t), DirsOf = t => Teams.DirsOf(t),
                Workspaces = () => Projects, AutoDirOf = t => Teams.AutoDirOf(t),
                Available = () => Installed, Limits = Limits,
                LiveOf = t => Teams.LiveOf(t), LiveNoted = (t, text) => Teams.LiveNoted(t, text), ReadsOnly = t => ReadOnly.Contains(t) });
            Teams = new Teams(file, new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
                Workspaces = () => Projects, ProjectPaths = () => Paths, ProjectTitles = () => Titles, StateOf = StateOf,
                Begin = one => {
                    string t = one.Leader ? one.Terminal : "lead" + (++made);
                    if (one.Leader) {
                        if (Discover != null) Discover(t);
                        Leaders.Add(t);
                    }
                    Open(t, one.Tool, one.Read, one.Model, one.Effort, one.Words);
                    if (one.Session.Length > 0) Tools[t] += "=" + one.Session;
                    return t; },
                Say = Say, Stop = t => Stopped.Add(t), Close = t => { Closed.Add(t); if (!Stuck.Contains(t)) States[t] = ""; },
                Restart = (t, model, effort) => { Restarts.Add(t + "|" + model); return StateOf(t).Length > 0; },
                Changes = dir => "M cart.js", DefaultModel = new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null).Default, Available = () => Installed, Limits = Limits, Tasks = Tasks });
        }
        void Open(string t, string tool, bool read, string model, string effort, string words) {
            States[t] = "busy"; Tools[t] = tool + (read ? ":read" : "") + (model.Length > 0 ? "#" + model : "") + (effort.Length > 0 ? "~" + effort : "");
            Told.Add(new[] { t, words ?? "" });
        }
        public string StateOf(string t) { string s; lock (Work) return States.TryGetValue(t, out s) ? s : ""; }
        Quotas.Window[] Limits(string tool) { return Used.ContainsKey(tool) ? new[] { new Quotas.Window { Name = "five_hour", Used = Used[tool], Resets = Resets } } : null; }
        void Say(string t, string words) { lock (Work) Tell(t, words); }
        void Tell(string t, string words) { if (StateOf(t).Length == 0) throw new InvalidOperationException("这个对话已经结束"); States[t] = "busy"; Told.Add(new[] { t, words }); }
        /// A turn ends, heard in the order the agent hears it.
        public void End(string t, string said, string how = "done") { lock (Work) States[t] = "idle"; Teams.Turned(t, how, said); Tasks.Turned(t, how, said); }
        public string Give(string leader, params string[] pairs) {
            var args = new Dictionary<string, object>();
            for (int i = 0; i + 1 < pairs.Length; i += 2) args[pairs[i]] = pairs[i + 1];
            var back = Tasks.Start(leader, "codex", args);
            Require(true.Equals(back["ok"]), back.ContainsKey("error") ? (string)back["error"] : "");
            return (string)back["task_id"];
        }
        public Delegations.Task Task(string leader, string id) { return Tasks.Given(leader).Single(t => t.Id == id); }
        public string Last(string t) { return Told.Last(x => x[0] == t)[1]; }
        public int Heard(string t) { return Told.Count(x => x[0] == t); }
        public Teams.Team Team(string id) { return Teams.All().Single(t => t.Id == id); }
        public string Card(string id, string task) { return (string)Team(id).Tasks.Single(t => (string)t["task_id"] == task)["state"]; }
    }
    static Dictionary<string, object> Ask(string id, params object[] tools) {
        return new Dictionary<string, object> { { "id", id }, { "mode", "lead" }, { "dir", "web-shop" }, { "goal", "修好购物车" }, { "tools", tools } };
    }
    static Dictionary<string, object> Member(string role, string tool, string model = "", string effort = "") {
        return new Dictionary<string, object> { { "role", role }, { "tool", tool }, { "model", model }, { "effort", effort } };
    }
    static void Refused(Action act, string why) {
        bool refused = false;
        try { act(); } catch (ArgumentException) { refused = true; } catch (InvalidOperationException) { refused = true; }
        Require(refused, why);
    }

    /// Two pieces at once: each result reaches the leader as it comes, one is sent back, and the last turn ends it.
    static void Working() {
        var pc = new Computer(null); string id = "1111111111111111";
        var given = Ask(id, "codex", "claude", "agy"); given["rules"] = "界面交给 Claude"; given["rounds"] = 4;
        var team = pc.Teams.Start(given); string leader = team.Members["leader"];
        string first = pc.Last(leader);
        Require(first.Contains("references") && first.Contains("项目相对路径"), "leader hands off reference paths");
        Require(pc.Leaders.Contains(leader) && first.Contains("修好购物车") && first.Contains("delegate_task") && first.Contains("界面交给 Claude") && first.Contains("Claude Code、Antigravity CLI") && !first.Contains("ASSIGN"), "the leader is told goal, rules, members and the tools: " + first);
        Require(team.Rounds == 0 && team.Awaited.SequenceEqual(new[] { "leader" }) && pc.Teams.Leads(leader), "no rounds; the leader is at work");
        string a = pc.Give(leader, "task", "写接口", "title", "接口", "tool", "claude"), b = pc.Give(leader, "task", "做页面", "title", "页面", "tool", "agy");
        Require(((string)pc.Tasks.Start(leader, "codex", new Dictionary<string, object> { { "task", "x" }, { "tool", "codex" } })["error"]).Contains("claude、agy"), "only the members its owner set");
        pc.End(leader, "已派出两项。");
        team = pc.Team(id);
        Require(team.State == "running" && team.Phase == "members" && team.Awaited.Count == 0 && team.Tasks.Count == 2, "members at work, the leader waits");
        string aTerm = pc.Task(leader, a).Child, bTerm = pc.Task(leader, b).Child;
        Require(pc.Teams.TeamOf(aTerm, "claude", "") == id, "a member's conversation is listed under the task");
        pc.End(aTerm, "接口写好了，测试通过。");
        team = pc.Team(id);
        Require(pc.Last(leader).Contains("接口写好了") && pc.Last(leader).Contains("还有 1 个") && team.Phase == "" && team.Awaited.SequenceEqual(new[] { "leader" }) && pc.Card(id, a) == "completed", "the first result goes to the leader without waiting for the other");
        // sent back to the same one while the other goes on
        Require(true.Equals(pc.Tasks.Send(leader, a, "空购物车返回 500，请修")["ok"]) && pc.Card(id, a) == "running", "more to do for the same member");
        pc.End(bTerm, "页面做好了。");
        Require(!pc.Last(leader).Contains("页面做好了"), "a busy leader is not interrupted");
        pc.End(leader, "接口返工中。");
        Require(pc.Last(leader).Contains("页面做好了") && pc.Team(id).State == "running" && pc.Team(id).Phase == "", "it hears it as its turn ends, and the task is not over");
        pc.End(leader, "等接口。");
        Require(pc.Team(id).Phase == "members", "one still at work");
        pc.End(pc.Task(leader, a).Child, "已修好，补了测试。");
        pc.End(leader, "购物车修好了：接口与页面都已合并，12 项测试通过。");
        team = pc.Team(id);
        Require(team.State == "done" && team.Note.Contains("12 项测试通过") && team.Awaited.Count == 0, "nothing pending when the leader's turn ends: done, in its own words");
        Require(team.Log.Any(s => s.Who == "成员" && s.Text.Contains("完成「接口")) && team.Log.Any(s => s.Text.Contains("接着做")), "the record says who did what");
        Require(((Dictionary<string, object>[])Teams.Shown(team)["tasks"]).Length == 2, "the phone is shown the tasks");
        // after it is done, the owner asks for more: the same leader goes on
        pc.Teams.Say(id, "再加一个清空按钮");
        Require(pc.Team(id).State == "running" && pc.Last(leader).Contains("清空按钮"), "more after it was done");
        pc.End(leader, "加好了。");
        Require(pc.Team(id).State == "done", "done again");
        // spoken to in its own chat: seen by the sweep, or told by the phone
        pc.States[leader] = "busy"; pc.Teams.Sweep(pc.StateOf);
        Require(pc.Team(id).State == "running", "the leader at work means its task is");
        pc.End(leader, "好的。");
        pc.Teams.OwnerSpoke(leader);
        Require(pc.Team(id).State == "running", "the owner's word in its chat too");
        pc.End(leader, "完成。");
        Refused(() => pc.Teams.Say(id, "x", "ffffffff"), "a task that is not there");
        // small work: the leader does it itself
        id = "1212121212121212"; leader = pc.Teams.Start(Ask(id, "codex", "claude")).Members["leader"];
        pc.End(leader, "只改了一行，已完成。");
        Require(pc.Team(id).State == "done" && pc.Team(id).Tasks.Count == 0, "work done by the leader alone ends at once");
    }

    /// Members set by the owner with their models, and a team the leader forms itself.
    static void Choosing() {
        var pc = new Computer(null); string id = "2222222222222222";
        var preset = Ask(id, "codex", "claude");
        preset["roster"] = new[] { Member("leader", "codex", "gpt-6.2-sol", "high"), Member("member-1", "claude", "opus", "max"), Member("member-2", "agy") };
        var team = pc.Teams.Start(preset); string leader = team.Members["leader"];
        Require(pc.Tools[leader] == "codex#gpt-6.2-sol~high" && pc.Last(leader).Contains("Claude Code · opus · max"), "the leader's model, and its members' in its words");
        string ui = pc.Give(leader, "task", "做页面", "kind", "ui");
        Require(pc.Tools[pc.Task(leader, ui).Child] == "claude#opus~max", "a member is begun as its owner set it: " + pc.Tools[pc.Task(leader, ui).Child]);
        string look = pc.Give(leader, "task", "查用法", "kind", "research");
        Require(pc.Tools[pc.Task(leader, look).Child] == "agy:read", "research reads only");
        id = "2323232323232323";
        var auto = Ask(id, "codex"); auto["duplicate"] = "separate"; auto["auto_roster"] = true; auto["roster"] = new[] { Member("leader", "codex") };
        leader = pc.Teams.Start(auto).Members["leader"];
        Require(pc.Last(leader).Contains("按工作类型和剩余额度选 AI") && pc.Teams.CrewOf(leader) == null, "it may call on every AI here");
        Refused(() => pc.Teams.Start(Ask("2424242424242424", "claude", "claude")), "the same tool twice without a roster");
        pc.Installed = new[] { "codex" };
        var missing = Ask("2525252525252525", "codex", "claude"); missing["roster"] = new[] { Member("leader", "codex"), Member("member-1", "claude") };
        Refused(() => pc.Teams.Start(missing), "a tool that is not installed");
        pc.Installed = new[] { "codex", "claude" };
        var discuss = Ask("2626262626262626", "codex", "claude"); discuss["duplicate"] = "separate"; discuss["discuss"] = true;
        Require(pc.Last(pc.Teams.Start(discuss).Members["leader"]).Contains("先讨论再动手"), "to be talked over first: said to the leader");
    }

    /// The owner speaks to a member, gives its work to another AI, stops the task and has it go on.
    static void Owner() {
        var pc = new Computer(null); string id = "3333333333333333";
        string leader = pc.Teams.Start(Ask(id, "codex", "claude", "agy")).Members["leader"];
        string a = pc.Give(leader, "task", "写接口", "title", "接口", "tool", "claude"), child = pc.Task(leader, a).Child;
        pc.End(leader, "已派出。");
        int heard = pc.Heard(leader);
        pc.Teams.Say(id, "用 REST 就行", a);
        Require(pc.Last(child).Contains("用 REST 就行") && pc.Last(child).Contains("用户") && pc.Heard(leader) == heard, "a word to one member reaches it alone");
        pc.Teams.Swap(id, a, "agy", "前端也看一下");
        string next = pc.Task(leader, a).Child;
        Require(next != child && pc.Closed.Contains(child) && pc.Tools[next] == "agy" && pc.Last(next).Contains("转交给你") && pc.Last(next).Contains("写接口") && pc.Last(next).Contains("前端也看一下"), "its work goes to another AI, with what was asked: " + pc.Last(next));
        Require(pc.Team(id).State == "running" && pc.Team(id).Phase == "members" && pc.Team(id).Log.Any(s => s.Who == "切换" && s.Text.Contains("接口")), "the task goes on");
        pc.Teams.Stop(id);
        Require(pc.Team(id).State == "stopped" && pc.Stopped.Contains(next) && pc.Card(id, a) == "cancelled", "stopping stops the members");
        heard = pc.Heard(leader);
        pc.End(next, "迟到的结果");
        Require(pc.Heard(leader) == heard && pc.Team(id).State == "stopped", "a stopped task passes nothing on");
        pc.Teams.Say(id, "接着做吧");
        Require(pc.Last(leader).Contains("接着做吧") && pc.Last(leader).Contains("没做完就停了") && pc.Last(leader).Contains("接口"), "going on, the leader hears what was cut off: " + pc.Last(leader));
        pc.Teams.Say(id, "快一点");
        Require(!pc.Last(leader).Contains("没做完就停了"), "once");
        Refused(() => pc.Teams.Say(id, "继续", "ffffffff"), "no such member");
        // the leader's conversation is closed on the phone while a member works: that one goes on, its result is kept
        string c = pc.Give(leader, "task", "补说明", "title", "说明"), writer = pc.Task(leader, c).Child;
        pc.End(leader, "已派出。");
        pc.Teams.Learn(leader, "codex", "leader-session");
        pc.States[leader] = ""; pc.Teams.Closed(leader); pc.Tasks.Sweep();
        Require(pc.Team(id).State == "paused" && pc.Card(id, c) == "running", "the leader closed: paused, the member goes on");
        pc.End(writer, "说明补好了"); pc.Teams.Resume(id);
        leader = pc.Team(id).Members["leader"]; pc.End(leader, "看一下。");
        Require(pc.Last(leader).Contains("说明补好了") && pc.Team(id).State == "running", "told to the leader once it is back: " + pc.Last(leader));
        // the owner stops the leader's own turn: the task waits, 继续 goes on
        pc.End(leader, "", "stopped");
        Require(pc.Team(id).State == "paused", "the leader stopped: paused");
        pc.Teams.Resume(id);
        Require(pc.Team(id).State == "running" && pc.Last(leader).StartsWith("继续完成上面的任务。"), "it goes on");
        pc.Teams.Stop(id); pc.Closed.Clear();
        Require(pc.Teams.Remove(id) && pc.Closed.Contains(leader), "removed with its terminals");
    }

    /// The leader fails or is replaced while its members work: they go on, and the next leader has them.
    static void Replacing() {
        var pc = new Computer(null); string id = "4444444444444444";
        string leader = pc.Teams.Start(Ask(id, "codex", "claude", "agy")).Members["leader"];
        string a = pc.Give(leader, "task", "写接口", "title", "接口", "tool", "claude");
        string child = pc.Task(leader, a).Child;
        pc.End(leader, "You've hit your usage limit.");
        var team = pc.Team(id); string second = team.Members["leader"];
        Require(second != leader && team.State == "running" && pc.Tools[second].StartsWith("agy") || pc.Tools[second].StartsWith("claude"), "another AI leads: " + pc.Tools[second]);
        Require(pc.Last(second).Contains("已派出的子任务") && pc.Last(second).Contains("接口") && !pc.Closed.Contains(child) && pc.StateOf(child) == "busy", "told what is out; the member was not disturbed");
        pc.End(second, "等接口。");
        Require(pc.Team(id).Phase == "members", "the task is the next leader's");
        pc.End(child, "接口好了");
        Require(pc.Last(second).Contains("接口好了"), "its result goes to the one that leads now");
        string b = pc.Give(second, "task", "做页面", "title", "页面");
        team = pc.Teams.Swap(id, "leader", "codex", "", "gpt-6.2-sol");
        string third = team.Members["leader"];
        Require(pc.Tools[third] == "codex#gpt-6.2-sol" && pc.Task(third, b).Parent == third, "swapped by the owner: the tasks go along");
        // no other AI: it waits, its member's result is kept for whoever leads next
        pc.Installed = new[] { "codex" }; pc.Used["claude"] = 100; pc.Used["agy"] = 100;
        pc.End(third, "rate limit reached", "failed");
        Require(pc.Team(id).State == "paused" && pc.Team(id).Note.Contains("领队"), "no one to lead: paused");
        pc.End(pc.Tasks.Given(Delegations.Absent + id).Single(t => t.Id == b).Child, "页面好了");
        pc.Tasks.Sweep();
        pc.Teams.Resume(id);
        pc.End(third, "继续");
        Require(pc.Told.Any(x => x[0] == third && x[1].Contains("页面好了")), "the result was kept for the leader");
        // restarted, it is the same leader; its terminal gone, its conversation is gone on with
        pc.Teams.Learn(third, "codex", "12345678-1111-4111-8111-123456789abc");
        pc.Teams.Restart(id, "leader");
        Require(pc.Restarts.Any(r => r.StartsWith(third + "|")) && pc.Team(id).Members["leader"] == third, "restarted in place");
        pc.States[third] = "";
        pc.Used.Clear(); pc.Installed = new[] { "codex", "claude", "agy" };
        string c = pc.Give(third, "task", "收尾", "title", "收尾");
        pc.Teams.Restart(id, "leader");
        string fourth = pc.Team(id).Members["leader"];
        Require(fourth != third && pc.Tools[fourth].EndsWith("=12345678-1111-4111-8111-123456789abc") && pc.Leaders.Contains(fourth) && pc.Task(fourth, c).Parent == fourth, "in a new terminal, with its tasks");
        pc.States["phone-1"] = "busy";
        pc.Teams.Rejoin("phone-1", "codex", "12345678-1111-4111-8111-123456789abc", true);
        Require(pc.Team(id).Members["leader"] == "phone-1" && pc.Task("phone-1", c).Parent == "phone-1", "opened on the phone, it leads from there");
    }

    static void Projects(string folder) {
        string file = Path.Combine(folder, "projects.dat"), id = "3333333333333333";
        var pc = new Computer(file);
        var dirs = new[] { "web-shop", "探针", "论文" };
        var item = Ask(id, "codex", "claude");
        foreach (var invalid in new object[] { null, "web-shop", new string[0], new[] { "web-shop", " " }, new[] { "web-shop", "web-shop" },
                new object[] { "web-shop", 42 }, new[] { "论文", "web-shop" }, Enumerable.Range(1, 9).Select(i => i.ToString()).ToArray() }) {
            item["dirs"] = invalid;
            Refused(() => pc.Teams.Start(item), "invalid project selection");
        }
        item["dirs"] = dirs; item["mode"] = "review";
        Refused(() => pc.Teams.Start(item), "only lead may span projects");
        item["mode"] = "lead"; item.Remove("dir");
        var team = pc.Teams.Start(item); string leader = team.Members["leader"], words = pc.Last(leader);
        Require(team.Dir == dirs[0] && team.Dirs.SequenceEqual(dirs) && pc.Teams.DirsOf(leader).SequenceEqual(dirs), "the first project is home and the leader has all projects");
        Require(words.Contains("覆盖项目：web-shop、探针、论文") && words.Contains("delegate_task") && words.Contains("dir") && words.Contains("按项目") && words.Contains("回滚点"), "project dispatch and acceptance instructions");
        Require(((string[])Teams.Shown(team)["dirs"]).SequenceEqual(dirs) && ((string[])pc.Teams.Cards(null).Single()["dirs"]).SequenceEqual(dirs), "projects in details and cards");
        string task = pc.Give(leader, "task", "检查", "dir", "论文");
        Require(pc.Teams.DirsOf(pc.Task(leader, task).Child) == null, "children do not inherit the leader's authority");
        var restored = new Computer(file).Team(id);
        Require(restored.Dirs.SequenceEqual(dirs) && restored.Dir == dirs[0] && (string)restored.Tasks.Single()["dir"] == "论文", "team and child projects survive restart");
        foreach (string field in new[] { "", ",\"dirs\":[]" }) {
            var old = Encoding.UTF8.GetBytes("[{\"id\":\"" + id + "\",\"mode\":\"lead\",\"dir\":\"web-shop\"" + field + "}]");
            File.WriteAllBytes(file, ProtectedData.Protect(old, null, DataProtectionScope.CurrentUser));
            Require(new Computer(file).Team(id).Dirs.SequenceEqual(new[] { "web-shop" }), "older saved teams use dir");
        }
    }

    static void AutoProjects(string folder) {
        string file = Path.Combine(folder, "auto.dat"), id = "bcdef01234567890";
        var pc = new Computer(file);
        var item = Ask(id, "codex", "claude", "agy");
        item["auto_dir"] = true;
        Refused(() => pc.Teams.Start(item), "conflicting manual scope");
        item.Remove("dir"); item["auto_dir"] = "true";
        Refused(() => pc.Teams.Start(item), "bool required");
        item["auto_dir"] = true; item["mode"] = "review"; item["tools"] = new[] { "codex", "claude" };
        Refused(() => pc.Teams.Start(item), "automatic projects only for leaders");
        item["mode"] = "lead";
        Refused(() => new Computer(null) { Projects = new string[0] }.Teams.Start(item), "an initial folder is required");
        Require(TaskProjects.Match("探针 WEB-Shop shop", new[] { "shop", "探针", "web-shop", "论文" })
            .SequenceEqual(new[] { "web-shop", "shop", "探针" }), "stable longest first, Chinese and case insensitive");
        var apps = new[] { "app", "app-server", "服务", "服务端" };
        Require(TaskProjects.Match("APP-server 和 app-SERVER 服务端", apps).SequenceEqual(new[] { "app-server", "服务端" }),
            "all occurrences of longer names mask contained names");
        Require(TaskProjects.Match("APP-server 和 app 服务端与服务", apps).SequenceEqual(apps.OrderByDescending(s => s.Length)),
            "an independent occurrence still selects a shorter name");
        var matched = new Computer(null);
        item["goal"] = "更新monitor";
        var team = matched.Teams.Start(item);
        Require(team.Dir == "探针" && team.Dirs.SequenceEqual(new[] { "探针" }) && team.Log.Any(s => s.Text.Contains("探针（写到“Monitor”）")),
            "folder basename maps back to project name, and the record says why");
        item["goal"] = "新建一个记账项目"; item["dirs"] = new string[0]; item["dir"] = "";
        team = pc.Teams.Start(item);
        string lead = team.Lead, words = pc.Last(lead);
        Require(new[] { "list_conversations", "read_conversation", "send_to_conversation" }.All(words.Contains), "leader knows the coordination tools");
        Require(team.AutoDir && team.Dir == "web-shop" && team.Dirs.Length == 0, "fallback is not a selection");
        Require(pc.Projects.All(words.Contains) && words.Contains(@"E:\work\Monitor") && words.Contains("create_project")
            && words.Contains("delegate_task(dir=") && words.Contains("TEAM: WAIT") && words.Contains("建好前不要改动当前目录"), "complete project list and controls");
        foreach (var shown in new[] { Teams.Shown(team), pc.Teams.Cards(null).Single() })
            Require(true.Equals(shown["auto_dir"]) && ((string[])shown["dirs"]).Length == 0, "empty labels and automatic flag");
        Require(new Computer(file).Team(id).Dirs.Length == 0, "no false fallback label on reload");
        string task = pc.Give(lead, "task", "检查", "dir", "论文");
        Require(!pc.Tasks.IsAutoDir(pc.Task(lead, task).Child), "child cannot create projects");
        pc.Give(lead, "task", "复核", "dir", "论文");
        Require(((string[])pc.Teams.Cards(null).Single()["dirs"]).SequenceEqual(new[] { "论文" }), "deduplicated live labels");
        string next = pc.Teams.Swap(id, "leader", "agy", "").Lead;
        Require(next != lead && !pc.Tasks.IsAutoDir(lead) && pc.Tasks.IsAutoDir(next) && pc.Task(next, task).Parent == next, "Adopt transfers tasks and automatic scope together");
        pc.Projects = pc.Projects.Concat(Enumerable.Range(1, 10).Select(i => "新项目" + i)).ToArray();
        pc.Give(next, "task", "检查", "dir", "新项目10");
        foreach (string project in pc.Projects.Skip(3)) pc.Teams.ProjectCreated(next, project);
        var restored = new Computer(file).Team(id);
        Require(restored.AutoDir && restored.Dir == "web-shop" && restored.Dirs.Length == 11 && restored.Dirs[0] == "论文", "working folder and more than eight touched labels survive reload");
        pc.Teams.Stop(id);
        Require(!pc.Tasks.IsAutoDir(next), "stopped team loses automatic scope");
    }

    /// A goal that leaves its project open is given back to its owner; the list's first project is never the answer.
    static void ProjectChoice(string folder) {
        string proxy = Path.Combine(folder, "07-GPT反代"), probe = Path.Combine(folder, "05-探针");
        foreach (string inner in new[] { "welfare", "docs", "dashboard" }) Directory.CreateDirectory(Path.Combine(proxy, inner));
        foreach (string inner in new[] { "panel", "docs", "pelican" }) Directory.CreateDirectory(Path.Combine(probe, inner));
        string[] names = { "07-GPT反代", "05-探针", "03-反代网页" };     // the wrong one first, as it was
        var paths = new Dictionary<string, string> { { names[0], proxy }, { names[1], probe }, { names[2], Path.Combine(folder, names[2]) } };
        Func<string, TaskProjects.Choice> choose = goal => TaskProjects.Choose(goal, names, paths);
        foreach (string goal in new[] { "探针线上观影", "在探针项目里继续在线观影的改进", "05-探针 的 Emby 域名", "更新探针", "探针项目的 welfare 镜像" })
            Require(choose(goal).Dirs.SequenceEqual(new[] { "05-探针" }), "the probe: " + goal);
        foreach (string goal in new[] { "welfare 播放器源码", "GPT反代 的本地测试", "修改 WELFARE 的播放器实现并跑本地测试", "07-GPT反代 线上部署" })
            Require(choose(goal).Dirs.SequenceEqual(new[] { "07-GPT反代" }), "the source: " + goal);
        foreach (string goal in new[] { "在线观影", "继续优化影院", "部署线上 Emby 并换域名", "播放器源码", "更新 docs 和 panel", "处理 welfares" })
            Require(choose(goal).Dirs.Length == 0, "open: " + goal);
        var both = choose("探针线上观影和 welfare 播放器源码");
        Require(both.Dirs.Length == 0 && both.Why.Contains("05-探针（写到“探针”）") && both.Why.Contains("07-GPT反代（其中有文件夹“welfare”）"), "candidates and reasons: " + both.Why);
        Require(choose("探针项目和 GPT反代项目").Dirs.Length == 0 && choose("GPT反代 参照探针项目").Dirs.Length == 0, "two named projects stay open");
        var live = choose("把 welfare 部署到线上");
        Require(live.Dirs.Length == 0 && live.Why.Contains("07-GPT反代") && live.Why.Contains("线上操作"), "a folder does not decide work on what is running");
        var partial = choose("反代页面打不开");
        Require(partial.Dirs.Length == 0 && partial.Why.Contains("07-GPT反代") && partial.Why.Contains("03-反代网页"), "a part shared by two names");
        Require(TaskProjects.Choose("在线观影", new[] { "05-探针" }).Dirs.Single() == "05-探针", "the only project there is");
        Require(TaskProjects.Choose("go shopping", new[] { "shop", "论文" }).Dirs.Length == 0, "not inside another word");
        Require(choose("新建一个记账网站项目").Creates && !choose("新建项目管理页面").Creates && choose("在探针里新建一个项目").Dirs.Single() == "05-探针", "a project still to be made");

        var pc = new Computer(null) { Projects = names, Paths = paths };
        var item = Ask("cdef012345678901", "codex", "claude");
        item.Remove("dir"); item["auto_dir"] = true;
        foreach (string goal in new[] { "在线观影", "探针线上观影和 welfare 播放器源码" }) {
            item["goal"] = goal;
            string why = "";
            try { pc.Teams.Start(item); } catch (ArgumentException refused) { why = refused.Message; }
            Require(why.Contains("请选择项目") && why.Length < 300 && pc.Teams.All().Length == 0 && pc.Leaders.Count == 0, "nothing begins: " + goal);
        }
        item["goal"] = "探针线上观影";
        var team = pc.Teams.Start(item);
        Require(team.Dir == "05-探针" && team.Dirs.Single() == "05-探针" && team.Log.Any(s => s.Text == "项目：05-探针（写到“探针”）"), "begun where the goal says");

        // chosen by hand, the words of the goal do not matter
        item = Ask("cdef012345678902", "codex", "claude"); item["dir"] = "07-GPT反代"; item["goal"] = "探针线上观影";
        team = pc.Teams.Start(item);
        Require(!team.AutoDir && team.Dir == "07-GPT反代" && team.Dirs.Single() == "07-GPT反代", "an explicit dir");
        item = Ask("cdef012345678903", "codex", "claude"); item["dir"] = names[1]; item["dirs"] = new[] { names[1], names[0] }; item["goal"] = "在线观影";
        Require(pc.Teams.Start(item).Dirs.SequenceEqual(new[] { names[1], names[0] }), "explicit dirs");

        // the conversation a task comes from is where its leader stays, not the answer
        string words;
        pc = new Computer(null) { Projects = names, Paths = paths };
        item = Ask("cdef012345678904", "codex", "claude");
        item.Remove("dir"); item["auto_dir"] = true; item["goal"] = "探针线上观影";
        var from = new Teams.SourceChat { Terminal = "chat", Tool = "codex", Dir = "07-GPT反代", InTurn = true };
        Refused(() => pc.Teams.Promote(item, from, out words), "a goal that names another project");
        foreach (string goal in new[] { "在线观影", "探针线上观影和 welfare 播放器源码", "新建一个记账项目" }) {
            item["goal"] = goal;
            Refused(() => pc.Teams.Promote(item, from, out words), "the conversation's project is no answer: " + goal);
        }
        Require(pc.Teams.All().Length == 0 && pc.Told.Count == 0, "no leader, and nothing said to the conversation");
        item["goal"] = "welfare 播放器源码";
        team = pc.Teams.Promote(item, from, out words);
        Require(team.Dir == "07-GPT反代" && team.Dirs.Single() == "07-GPT反代" && words.Contains("welfare 播放器源码"), "the goal names where the conversation is");
    }

    /// A goal that names no project is known by what its owner talked about in one, if something else there bears it out.
    static void ProjectTopics(string folder) {
        string root = Path.Combine(folder, "topics");
        string[] names = { "07-GPT反代", "03-反代网页", "05-探针", "10-remote-cli" };
        var paths = names.ToDictionary(name => name, name => Directory.CreateDirectory(Path.Combine(root, name)).FullName);
        foreach (string inner in new[] { "emby_theater", "emby_cn_exit", "danmaku", "service_watch" }) Directory.CreateDirectory(Path.Combine(paths["05-探针"], "services", inner));
        foreach (string inner in new[] { "welfare", "docs" }) Directory.CreateDirectory(Path.Combine(paths["07-GPT反代"], inner));
        const string watching = "中转站的在线观影入口显示空白";
        const string goal = "在线观影如何选择 emby 服务？检查服务器反代线路和剧集解码错误，参考 GitHub 上的开源项目";
        Func<Dictionary<string, string[]>> kept = () => new Dictionary<string, string[]> {
            { "05-探针", new[] { watching, "更新探针面板" } },
            { "07-GPT反代", new[] { "目前存在以下的问题，如何处理", "反代代码如何落实到服务器后台", "github 开源代码有一些错误" } },
            { "10-remote-cli", new[] { "目前手机页面存在以下问题 增加一个按钮", "不同项目的差异很大", null, "" } } };
        var titles = kept();
        Func<string, TaskProjects.Choice> choose = words => TaskProjects.Choose(words, names, paths, titles);

        var picked = choose(goal);
        Require(picked.Dirs.SequenceEqual(new[] { "05-探针" }), "what was talked about, borne out by a component: " + picked.Why);
        Require(picked.Why == "05-探针（以往对话谈到“在线观影”，其中有组件“emby”）", "the reason is in the goal's own words: " + picked.Why);
        Require(TaskProjects.Choose(goal, names.Reverse().ToArray(), paths, titles).Dirs.Single() == "05-探针", "in whatever order they are listed");
        Require(TaskProjects.Choose(goal, names, paths).Dirs.Length == 0 && TaskProjects.Choose(goal, names, paths, new Dictionary<string, string[]>()).Dirs.Length == 0, "nothing to go by without the titles");

        // one thing alone is no answer, nor are words said of any work
        foreach (string words in new[] { "在线观影", "部署线上 Emby 并换域名", "反代线上打不开", "目前存在以下的问题 增加一个按钮 差异很大", "反代代码如何落实到自己服务器后台", "github 开源代码有一些错误", "embys 在线看影" })
            Require(choose(words).Dirs.Length == 0, "open: " + words + " -> " + choose(words).Why);
        Require(choose("在线观影").Why.Contains("05-探针（以往对话谈到“在线观影”）") && choose("在线观影").Why.Contains("依据不足"), "the candidate is told: " + choose("在线观影").Why);
        // a part of a name that only one project has gives way too
        string[] two = { "07-GPT反代", "05-探针" };
        var against = TaskProjects.Choose("在线观影的反代写得不对", two, paths, titles);
        Require(against.Dirs.Length == 0 && against.Why.Contains("05-探针") && against.Why.Contains("07-GPT反代"), "a part of a name against a conversation: " + against.Why);
        Require(choose("welfare 播放器").Dirs.Single() == "07-GPT反代", "a folder keeps its say");
        Require(choose("在线观影 emby 和 welfare 播放器").Dirs.Length == 0, "but not beside a topic of another project");

        // the same word in a title and a component, or two words from two conversations
        titles["05-探针"] = new[] { "Emby 剧集刮削" };
        Require(choose("部署线上 emby 并换域名").Dirs.Single() == "05-探针", "talked about, and there");
        titles["05-探针"] = new[] { watching, "弹幕同步延迟两秒" };
        Require(choose("在线观影时弹幕同步延迟").Dirs.Single() == "05-探针", "two conversations");
        titles["05-探针"] = new[] { "在线观影时弹幕同步延迟两秒" };
        Require(choose("弹幕同步延迟，在线观影也卡").Dirs.Length == 0, "one conversation is one thing");

        // several projects share the topic
        titles = kept(); titles["10-remote-cli"] = new[] { "手机上的在线观影页" };
        var shared = choose(goal);
        Require(shared.Dirs.Length == 0 && shared.Why.Contains("多个项目") && shared.Why.Contains("05-探针") && shared.Why.Contains("10-remote-cli"), "shared: " + shared.Why);
        Require(!shared.Why.Contains("中转站") && !shared.Why.Contains("手机上"), "no title is repeated");
        titles = kept(); titles["07-GPT反代"] = new[] { "跳转解码后没有声音", "剧集封面抓取失败" };
        Require(choose("在线观影 emby 跳转解码 剧集封面抓取").Dirs.Length == 0, "two projects borne out");
        // a conversation the goal itself began, here or elsewhere, is not one about it
        titles = kept(); titles["07-GPT反代"] = new[] { goal.Substring(0, 40) + "…", goal };
        Require(choose(goal).Dirs.Single() == "05-探针", "its own words do not count");

        // what the goal names outright, and a project still to be made, come first
        titles = kept();
        Require(choose("10-remote-cli 里加在线观影 emby 入口").Dirs.Single() == "10-remote-cli", "a named project");
        Require(choose("新建一个在线观影 emby 项目").Creates && choose("新建在线观影项目，用 emby").Creates && !choose("新建一个页面 修复项目 在线观影 emby").Creates, "a new project");

        var pc = new Computer(null) { Projects = names, Paths = paths, Titles = titles };
        var item = Ask("cdef012345678905", "codex", "claude");
        item.Remove("dir"); item["auto_dir"] = true; item["goal"] = goal;
        string said;
        Refused(() => pc.Teams.Promote(item, new Teams.SourceChat { Terminal = "chat", Tool = "codex", Dir = "07-GPT反代", InTurn = true }, out said), "a conversation of another project");
        Require(pc.Teams.All().Length == 0 && pc.Told.Count == 0, "nothing said to it");
        var team = pc.Teams.Start(item);
        Require(team.Dir == "05-探针" && team.Dirs.Single() == "05-探针" && team.Log.Any(s => s.Text == "项目：" + picked.Why) && !team.Log.Any(s => s.Text.Contains("中转站")), "begun there, and why");
        item = Ask("cdef012345678906", "codex", "claude"); item.Remove("dir"); item["auto_dir"] = true; item["goal"] = goal;
        team = pc.Teams.Promote(item, new Teams.SourceChat { Terminal = "chat", Tool = "codex", Dir = "05-探针", InTurn = true }, out said);
        Require(team.Dir == "05-探针" && team.Dirs.Single() == "05-探针", "its own conversation is taken");
    }

    // An actual MCP bridge, isolated agent data, and a chat with no external process attached.
    static void CreateProjects(string folder) {
        string data = Directory.CreateDirectory(Path.Combine(folder, "agent")).FullName;
        string left = Directory.CreateDirectory(Path.Combine(folder, "left")).FullName;
        string right = Directory.CreateDirectory(Path.Combine(folder, "right")).FullName;
        string home = Directory.CreateDirectory(Path.Combine(left, "home")).FullName;
        string other = Directory.CreateDirectory(Path.Combine(right, "other")).FullName;
        string terminal = Guid.NewGuid().ToString("N"), previousPath = Environment.GetEnvironmentVariable("PATH");
        var json = new JavaScriptSerializer();
        File.WriteAllText(Path.Combine(data, "config.json"), json.Serialize(new {
            RemoteEnabled = true, RemoteMaxMode = "edit", RemoteDirs = new[] { "home=" + home, "other=" + other }
        }), Encoding.UTF8);
        foreach (string tool in new[] { "codex", "claude" }) File.WriteAllText(Path.Combine(data, tool + ".cmd"), "@exit /b 1", Encoding.ASCII);
        Environment.SetEnvironmentVariable("PATH", data + ";" + previousPath);
        var agent = new TerminalAgent(data);
        try {
            var live = new TerminalAgent.LiveTerminal { Id = terminal, Dir = "home", Mode = "edit", Tool = "codex", Pty = new CodexChat(home, _ => {}) };
            var field = typeof(TerminalAgent).GetField("terminals", BindingFlags.NonPublic | BindingFlags.Instance);
            ((Dictionary<string, TerminalAgent.LiveTerminal>)field.GetValue(agent))[terminal] = live;
            var args = new Dictionary<string, object> { { "name", "新项目" } };
            Refused(() => agent.CreateProject(terminal, args), "ordinary chat cannot create a project");
            string prompt;
            var item = Ask("abababababababab", "codex", "claude");
            item.Remove("dir"); item["auto_dir"] = true; item["goal"] = "整理 home，需要时另建项目";
            agent.Teams.Promote(item, new Teams.SourceChat { Terminal = terminal, Dir = "home", Tool = "codex", InTurn = true }, out prompt);
            var policy = new ToolPolicy(data, t => null);
            using (var server = new Peers(Peers.PipeName(folder), policy, agent.Quotas, Path.Combine(data, "test-mcp"),
                Assembly.GetEntryAssembly().Location, collab: new Peers.CollabHooks { CreateProject = agent.CreateProject }, delegations: agent.Delegations))
            using (var seat = server.Offer("codex", home, terminal, "home"))
            using (var bridge = Process.Start(new ProcessStartInfo(seat.Command, String.Join(" ", seat.Args)) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
                StandardOutputEncoding = new UTF8Encoding(false)
            })) {
                Func<string, Dictionary<string, object>> rpc = method => {
                    byte[] bytes = Encoding.UTF8.GetBytes(json.Serialize(new { jsonrpc = "2.0", id = 1, method,
                        @params = new { name = "create_project", arguments = args } }) + "\n");
                    bridge.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
                    bridge.StandardInput.BaseStream.Flush();
                    return (Dictionary<string, object>)json.Deserialize<Dictionary<string, object>>(bridge.StandardOutput.ReadLine())["result"];
                };
                Func<bool, string> create = error => {
                    var result = rpc("tools/call");
                    var content = ((System.Collections.IEnumerable)result["content"]).Cast<Dictionary<string, object>>().Single();
                    string text = (string)content["text"];
                    Require(result["isError"].Equals(error), "unexpected create_project result: " + text);
                    return text;
                };
                Require(json.Serialize(rpc("tools/list")).Contains("\"create_project\""), "MCP advertises create_project");
                string tie = create(true);
                Require(tie.Contains("TEAM: WAIT") && tie.Contains(left) && tie.Contains(right), "ambiguous parent candidates");
                args["parent"] = folder; Require(create(true).Contains("父目录"), "outside parent rejected");
                args["parent"] = left;
                foreach (var bad in new[] { "", ".", "a..b", "../outside", @"..\outside", "a:b", "a/b", @"a\b", "a*", "a\nb", "NUL.txt", new string('x', 41) }) {
                    args["name"] = bad; create(true);
                }
                Directory.CreateDirectory(Path.Combine(left, "existing"));
                args["name"] = "existing"; create(true);
                args["name"] = "OTHER"; create(true);
                args["name"] = "新项目"; live.Mode = "read";
                Require(create(true).Contains("只读") && agent.ProjectFolders().Count == 2, "read-only and invalid names never register");
                live.Mode = "edit";
                var created = json.Deserialize<Dictionary<string, object>>(create(false));
                string path = Path.Combine(left, "新项目");
                Require(created["ok"].Equals(true) && created["name"].Equals("新项目") && created["path"].Equals(path) && Directory.Exists(path), "created sibling");
                Require(agent.ProjectFolders()["新项目"] == path && File.Exists(Path.Combine(data, "terminal-projects.json"))
                    && agent.Delegations.DirsOf(terminal).Contains("新项目") && agent.Teams.All().Single().Dirs.SequenceEqual(new[] { "home", "新项目" }), "registration, card and immediate grant");
                args.Remove("parent"); args["name"] = "second";
                Require(json.Deserialize<Dictionary<string, object>>(create(false))["path"].Equals(Path.Combine(left, "second")), "unique most frequent parent");
                var full = Enumerable.Range(1, 28).Select(i => "fixed" + i + "=" + Directory.CreateDirectory(Path.Combine(left, "fixed" + i)).FullName).ToArray();
                File.WriteAllText(Path.Combine(data, "config.json"), json.Serialize(new {
                    RemoteEnabled = true, RemoteMaxMode = "full", RemoteDirs = full
                }), Encoding.UTF8);
                args["name"] = "overflow";
                Require(create(true).Contains("30") && !Directory.Exists(Path.Combine(left, "overflow")), "project limit checked before creation");
                agent.Teams.Stop((string)item["id"]);
                Require(create(true).Contains("领队"), "revoke grant even with an existing MCP connection");
                bridge.StandardInput.Close();
                Require(bridge.WaitForExit(5000) && bridge.ExitCode == 0, "bridge stopped");
            }
        } finally {
            Environment.SetEnvironmentVariable("PATH", previousPath);
            agent.Peers.Dispose(); agent.Reach.Dispose();
        }
    }

    /// The program starts again, and tasks kept by the version that worked in rounds.
    static void Keeping(string folder) {
        var refused = new Computer(null);
        const string blocked = "5555555555555556";
        string original = refused.Teams.Start(Ask(blocked, "codex", "claude")).Members["leader"];
        refused.Teams.Learn(original, "codex", "leader-session");
        refused.States[original] = "";
        string retry = refused.Teams.Say(blocked, "继续检查").Members["leader"];
        refused.End(retry, "resume rejected", "failed");
        Require(refused.Leaders.Count == 2 && refused.Tools[retry].EndsWith("=leader-session") &&
            refused.Team(blocked).State == "paused" && refused.Team(blocked).Awaited.Contains("leader") &&
            refused.Team(blocked).Sessions["leader"].Id == "leader-session", "asynchronous resume failure cannot switch to a new leader");
        string file = Path.Combine(folder, "lead.dat"), id = "5555555555555555";
        var pc = new Computer(file);
        string leader = pc.Teams.Start(Ask(id, "codex", "claude")).Members["leader"];
        pc.Teams.Learn(leader, "codex", "12345678-1111-4111-8111-123456789abc");
        string a = pc.Give(leader, "task", "写接口", "title", "接口"), child = pc.Task(leader, a).Child;
        pc.Teams.Learn(child, "claude", "12345678-2222-4222-8222-123456789abc");
        pc.End(leader, "已派出。");
        var again = new Computer(file); var team = again.Team(id);
        Require(team.State == "paused" && team.Awaited.SequenceEqual(new[] { "leader" }) && again.Card(id, a) == "cancelled", "at work when the program stopped: waits");
        Require(again.Teams.TeamOf("claude", "12345678-2222-4222-8222-123456789abc") == id && (string)team.Tasks[0]["session"] == "12345678-2222-4222-8222-123456789abc", "a member's conversation is still listed and opened from there");
        again.Teams.Resume(id);
        string back = again.Team(id).Members["leader"];
        Require(again.Tools[back].EndsWith("=12345678-1111-4111-8111-123456789abc") && again.Leaders.Contains(back) && again.Last(back).Contains("没做完就停了") && again.Last(back).Contains("接口"), "the leader goes on in its conversation and hears what was cut off: " + again.Last(back));
        again.Teams.Say(id, "continue same task", a);
        Require(again.Card(id, a) == "running", "continued task card");
        string continued = again.Task(back, a).Child;
        Require(again.Tools.ContainsKey(continued) && again.Tools[continued].EndsWith("=12345678-2222-4222-8222-123456789abc"), "continued task reuses its session");
        again.Teams.Say(id, "continue same task again", a);
        Require(again.Task(back, a).Child == continued && again.Tasks.Given(back).Count(t => t.Id == a) == 1, "retry does not duplicate the task");
        again.End(continued, "接口续做完成。");
        string b = again.Give(back, "task", "重做接口", "title", "接口");
        again.End(back, "重新派出。");
        again.End(again.Task(back, b).Child, "好了");
        again.End(back, "全部完成。");
        again.End(back, "收到结果，全部完成。");
        Require(!true.Equals(again.Tasks.Send("wrong-parent", a, "越权续派")["ok"]), "task identity mismatch is refused");
        var finalTeam = new Computer(file).Team(id);
        Require(finalTeam.State == "done", "done is kept: " + finalTeam.State + " / " + String.Join(",", finalTeam.Awaited) + " / " + String.Join(",", finalTeam.Tasks.Select(t => (string)t["task_id"] + ":" + (string)t["state"])));
    }

    /// Models that were not chosen: Claude Code leads and works with Opus, others with their own default, what was named
    /// stays; all of it is the same after the program starts again.
    static void KeepingModels(string folder) {
        string file = Path.Combine(folder, "models.dat"), id = "5656565656565656";
        var pc = new Computer(file);
        string leader = pc.Teams.Start(Ask(id, "claude", "codex", "agy")).Members["leader"];
        Require(pc.Tools[leader] == "claude#opus" && pc.Team(id).Models.Count == 1 && pc.Team(id).Models["claude"] == "opus", "the leader without a model: " + pc.Tools[leader]);
        pc.Teams.Learn(leader, "claude", "12345678-1111-4111-8111-123456789abc");
        Require(pc.Tools[pc.Task(leader, pc.Give(leader, "task", "核对", "tool", "codex")).Child] == "codex", "a member keeps its tool's default");
        var again = new Computer(file); again.Teams.Resume(id);
        Require(again.Tools[again.Team(id).Members["leader"]] == "claude#opus=12345678-1111-4111-8111-123456789abc", "goes on with it after a restart");

        id = "5757575757575757";
        var given = Ask(id, "codex", "claude");
        given["duplicate"] = "separate";
        given["roster"] = new[] { Member("leader", "codex"), Member("member-1", "claude") };
        leader = pc.Teams.Start(given).Members["leader"];
        pc.Teams.Learn(leader, "codex", "12345678-3333-4111-8111-123456789abc");
        string plain = pc.Give(leader, "task", "写接口", "title", "接口", "tool", "claude"), named = pc.Give(leader, "task", "写说明", "title", "说明", "tool", "claude", "model", "sonnet");
        foreach (string task in new[] { plain, named }) {
            string child = pc.Task(leader, task).Child;
            Require(pc.Tools[child] == (task == plain ? "claude#opus" : "claude#sonnet"), "a member of the roster: " + pc.Tools[child]);
            pc.Teams.Learn(child, "claude", (task == plain ? "12345678-4444" : "12345678-5555") + "-4222-8222-123456789abc");
        }
        pc.End(leader, "已派出。");
        again = new Computer(file);
        Require((string)again.Team(id).Tasks.Single(t => (string)t["task_id"] == plain)["model"] == "opus" && again.Team(id).Bindings[named].Model == "sonnet", "kept with the task");
        again.Teams.Resume(id); string back = again.Team(id).Members["leader"];
        foreach (string task in new[] { plain, named }) {
            again.Teams.Say(id, "再补一处", task);
            string tool = again.Tools[again.Task(back, task).Child];
            Require(tool.StartsWith(task == plain ? "claude#opus=" : "claude#sonnet="), "gone on with after a restart: " + tool);
        }

        // write and review, and another AI that takes a role over
        pc = new Computer(null); id = "5858585858585858";
        given = Ask(id, "codex", "claude"); given["mode"] = "review";
        string writer = pc.Teams.Start(given).Members["writer"];
        pc.End(writer, "写好了");
        Require(pc.Tools[writer] == "codex" && pc.Tools[pc.Team(id).Members["reviewer"]] == "claude:read#opus", "a reviewer");
        id = "5959595959595959"; given = Ask(id, "codex", "agy");
        given["duplicate"] = "separate";
        pc.Teams.Start(given); pc.Teams.Swap(id, "leader", "claude");
        Require(pc.Tools[pc.Team(id).Members["leader"]] == "claude#opus", "Claude Code takes the lead");
    }

    /// A conversation of the user's becomes the leader without losing its place.
    static void Promoting() {
        var pc = new Computer(null); string id = "6666666666666666", prompt;
        pc.States["chat-1"] = "busy"; pc.Tools["chat-1"] = "codex";
        var given = Ask(id, "codex"); given["auto_roster"] = true; given["roster"] = new[] { Member("leader", "codex") }; given["context"] = "不改老订单表结构";
        var source = new Teams.SourceChat { Terminal = "chat-1", Tool = "codex", Dir = "web-shop", Session = "11111111-1111-4111-8111-111111111111", Model = "gpt-6.2-sol", Effort = "high", InTurn = true };
        var team = pc.Teams.Promote(given, source, out prompt);
        Require(pc.Told.Count == 0 && prompt.Contains("你担任领队") && prompt.Contains("按需核对") && prompt.Contains("不改老订单表结构") && prompt.Contains("delegate_task"), "in its turn: told as the tool's answer: " + prompt);
        Require(team.Members["leader"] == "chat-1" && team.Roster[0].Model == "gpt-6.2-sol" && pc.Teams.Leads("chat-1"), "its conversation and model are the leader's");
        Refused(() => { var twice = new Dictionary<string, object>(given); twice["id"] = "6767676767676767"; pc.Teams.Promote(twice, source, out prompt); }, "once in a team only");
        string a = pc.Give("chat-1", "task", "补测试", "kind", "build");
        pc.End("chat-1", "已派出。");
        pc.End(pc.Task("chat-1", a).Child, "测试补好了");
        Require(pc.Last("chat-1").Contains("测试补好了"), "it leads in the same conversation");
        id = "6868686868686868"; pc.States["chat-2"] = "idle";
        given["id"] = id; source.Terminal = "chat-2"; source.Session = "22222222-2222-4222-8222-222222222222"; source.InTurn = false;
        pc.Teams.Promote(given, source, out prompt);
        Require(pc.Last("chat-2") == prompt, "from the phone: told at once");
    }

    /// The conversations of a lead task: a member's closes once its result was told, the leader's only a while after the
    /// whole task is done, and never one its owner brought; what was closed is gone on with by its number.
    static void Finishing(string folder) {
        const string number = "12345678-1111-4111-8111-123456789abc", work = "12345678-2222-4222-8222-123456789abc";
        string file = Path.Combine(folder, "finishing.dat"), id = "9191919191919191", prompt;
        var pc = new Computer(file);
        pc.Strict = true; string leader = pc.Teams.Start(Ask(id, "codex", "claude")).Members["leader"]; pc.Teams.Learn(leader, "codex", number); pc.Teams.Lingers = TimeSpan.Zero;
        string a = pc.Give(leader, "task", "写接口", "title", "接口"), b = pc.Give(leader, "task", "写页面", "title", "页面"), one = pc.Task(leader, a).Child, two = pc.Task(leader, b).Child;
        pc.Numbers[one] = work; pc.Teams.Learn(one, "claude", work);
        pc.End(one, "接口好了"); pc.Look();
        Require(pc.Closed.Count == 0, "the leader is at work: the result is not told yet, its conversation stays");
        pc.End(leader, "等页面。"); pc.Look();
        Require(pc.Closed.SequenceEqual(new[] { one }) && pc.Team(id).State == "running" && pc.StateOf(two) == "busy" && pc.StateOf(leader) == "busy", "told: that one is closed, the other and the leader are not");
        Require(true.Equals(pc.Team(id).Tasks.Single(t => (string)t["task_id"] == a)["closed"]) && pc.Card(id, a) == "completed", "the list says so");
        pc.End(two, "构建失败", "failed"); pc.End(leader, "TEAM: WAIT\n页面要不要先不做？"); pc.End(leader, "TEAM: WAIT\n页面要不要先不做？"); for (int i = 0; i < 3; i++) pc.Look();
        Require(pc.Team(id).State == "paused" && pc.Team(id).Phase == "decision" && pc.Closed.Count == 1 && pc.StateOf(two) == "idle" && pc.StateOf(leader) == "idle", "a failed member, and a leader that waits for its owner, stay");
        pc.Teams.Say(id, "先不做"); pc.End(leader, "已收到。");
        Require(pc.Last(leader).Contains("构建失败"), "WAIT holds the pending failure until the owner answers");
        pc.End(leader, "全部完成。"); pc.Teams.Lingers = TimeSpan.FromMinutes(30); pc.Look(); pc.Look();
        Require(pc.Team(id).State == "done" && pc.Closed.Count == 1, "done: the leader stays a while for its owner");
        pc.Teams.Lingers = TimeSpan.Zero; pc.Look();
        Require(pc.Closed.SequenceEqual(new[] { one, leader }) && pc.Team(id).State == "done" && pc.StateOf(two) == "idle", "then it is closed; the failed member is still there");
        // gone on with after that, its tasks are its own again
        string next = pc.Teams.Say(id, "接口再加一个字段", a).Members["leader"]; pc.States[next] = "idle"; pc.Look();
        Require(next != leader && pc.Tools[next].EndsWith("=" + number) && pc.Last(next) == "" && pc.Team(id).Phase == "members", "the leader is back in its conversation, with nothing said to it");
        Require(pc.Tools[pc.Task(pc.Team(id).Lead, a).Child].EndsWith("=" + work) && pc.Card(id, a) == "running" && pc.Closed.Count == 2, "a member is gone on with in its conversation: " + next);

        // the program starts again while a member is at work: its conversation that came back is the task's, and not doubled
        string kept = pc.Task(pc.Team(id).Lead, a).Child; pc.Numbers[kept] = work;
        var again = new Computer(file) { Strict = true }; again.States[kept] = "idle"; again.Tools[kept] = "claude"; again.Numbers[kept] = work; again.Teams.Lingers = TimeSpan.Zero;
        for (int i = 0; i < 3; i++) again.Look();
        Require(again.Closed.Count == 0, "nothing is closed because the program began again");
        again.Teams.Resume(id); string back = again.Team(id).Members["leader"]; for (int i = 0; i < 3; i++) again.Look();
        Require(again.Closed.Count == 0 && again.Task(back, a).Child == kept, "the member that came back is known");
        again.Teams.Say(id, "接着做", a);
        Require(again.Closed.SequenceEqual(new[] { kept }) && again.Task(back, a).Child != kept && again.Tools[again.Task(back, a).Child].EndsWith("=" + work), "one program for one conversation");

        // a conversation its owner brought leads on and is never closed by itself
        pc = new Computer(null); pc.Teams.Lingers = TimeSpan.Zero; pc.States["chat"] = "idle"; pc.Tools["chat"] = "codex";
        var given = Ask("9292929292929292", "codex"); given["auto_roster"] = true; given["roster"] = new[] { Member("leader", "codex") };
        pc.Teams.Promote(given, new Teams.SourceChat { Terminal = "chat", Tool = "codex", Dir = "web-shop", Session = number }, out prompt);
        pc.End("chat", "全部完成。"); for (int i = 0; i < 3; i++) pc.Look();
        Require(pc.Team("9292929292929292").State == "done" && pc.Closed.Count == 0, "the owner's own conversation stays");
    }

    static void Decisions(string folder) {
        string file = Path.Combine(folder, "decisions.dat"), id = "7777777777777777";
        var old = Encoding.UTF8.GetBytes("[{\"id\":\"1111111111111111\",\"mode\":\"lead\",\"state\":\"done\",\"tools\":[\"codex\",\"claude\"]}]");
        File.WriteAllBytes(file, ProtectedData.Protect(old, null, DataProtectionScope.CurrentUser));
        Require(new Computer(file).Teams.All().Single().Autonomy == "auto", "legacy teams default to auto");
        var mixed = Encoding.UTF8.GetBytes("[{\"id\":\"1111111111111111\",\"mode\":\"lead\",\"autonomy\":\"future\"},"
            + "{\"id\":\"2222222222222222\",\"mode\":\"lead\",\"log\":[{}]},"
            + "{\"id\":\"3333333333333333\",\"mode\":\"lead\",\"autonomy\":\"manual\"}]");
        File.WriteAllBytes(file, ProtectedData.Protect(mixed, null, DataProtectionScope.CurrentUser));
        var recovered = new Computer(file);
        Require(recovered.Teams.All().Length == 2 && recovered.Team("1111111111111111").Autonomy == "auto"
            && recovered.Team("3333333333333333").Autonomy == "manual", "bad record isolated and unknown autonomy downgraded");
        file = Path.Combine(folder, "answers.dat");
        var pc = new Computer(file);
        var given = Ask(id, "codex", "claude");
        given["autonomy"] = "invalid";
        Refused(() => pc.Teams.Start(given), "unknown autonomy");
        given["autonomy"] = "semi";
        var team = pc.Teams.Start(given);
        string leader = team.Lead, words = pc.Last(leader);
        Require(words.Contains("半托管") && words.Contains("大范围修改前") && words.Contains("绑卡") && words.Contains("【回滚点】"), "semi constraints");
        Require(new Computer(file).Team(id).Autonomy == "semi" && Teams.Shown(team)["autonomy"].Equals("semi"), "kept and shown");
        string first = pc.Give(leader, "task", "界面", "tool", "claude"), second = pc.Give(leader, "task", "逻辑", "tool", "claude");
        string third = pc.Give(leader, "task", "文案", "tool", "claude"), fourth = pc.Give(leader, "task", "测试", "tool", "claude");
        pc.End(pc.Task(leader, third).Child, "完成");
        pc.End(pc.Task(leader, fourth).Child, "执行失败", "failed");
        Action<string> ask = task => {
            string child = pc.Task(leader, task).Child;
            pc.States[child] = "confirm";
            pc.Tasks.Asked(child, "request", "question", "选一个", "方案", new[] { "甲", "乙" });
        };
        ask(first);
        var card = pc.Teams.Cards(null).Single();
        var counts = (Dictionary<string, int>)card["task_counts"];
        Require(card["status"].Equals("waiting") && Teams.Shown(pc.Team(id))["status"].Equals("waiting"), "child question counts in both views");
        Require(counts["running"] == 1 && counts["waiting"] == 1 && counts["done"] == 1 && counts["failed"] == 1 && counts["total"] == 4, "all counts");
        var q = (Dictionary<string, object>)card["waiting_question"];
        Require(card["autonomy"].Equals("semi") && q["task_id"].Equals(first) && q["ask_id"].Equals("request") && q["tool"].Equals("claude") && q["question"].Equals("选一个 方案")
            && ((string[])q["choices"]).SequenceEqual(new[] { "甲", "乙" }), "first question preserved");
        Refused(() => pc.Teams.AnswerTask(id, first, "3"), "invalid option");
        Refused(() => pc.Teams.AnswerTask("missing", first, "1"), "unknown team");
        Refused(() => pc.Teams.AnswerTask(id, second, "1"), "not waiting");
        ask(second);
        Refused(() => pc.Teams.AnswerTask(id, first, "2", "previous"), "outdated question");
        Require(pc.Card(id, first) == "waiting", "obsolete answer leaves new question intact");
        team = pc.Teams.AnswerTask(id, first, "2", "request");
        Require(team.Log.Last().Who == "user" && team.Log.Last().Text.EndsWith("乙") && pc.Card(id, first) == "running", "actual choice logged");
        Refused(() => pc.Teams.AnswerTask(id, first, "2"), "no duplicate");
        Require(((Dictionary<string, object>)pc.Teams.Cards(null).Single()["waiting_question"])["task_id"].Equals(second), "next question");
        pc.Teams.AnswerTask(id, second, "甲");
        Require(!pc.Teams.Cards(null).Single().ContainsKey("waiting_question"), "all answered");
        ask(first); pc.States[pc.Task(leader, first).Child] = "busy";
        pc.Tasks.Status(leader, first);
        Require(!pc.Teams.Cards(null).Single().ContainsKey("waiting_question") && pc.Card(id, first) == "running", "status settles a question already answered elsewhere");
        ask(first); pc.States[pc.Task(leader, first).Child] = "busy";
        Refused(() => pc.Teams.AnswerTask(id, first, "1", "request"), "already answered externally");
        Require(!pc.Teams.Cards(null).Single().ContainsKey("waiting_question") && pc.Card(id, first) == "running", "answer also refreshes stale card");
        pc.End(leader, "已派出"); // the previous two results are delivered on this turn
        Require(pc.Last(leader).Contains("子任务结果"), "completed work reaches the busy leader first");
        pc.End(leader, "TEAM: WAIT\n还有成员");
        Require(pc.Team(id).State == "paused" && pc.Team(id).Phase == "decision", "pending tasks cannot answer TEAM: WAIT");

        pc = new Computer(null);
        given["autonomy"] = "";
        Require(pc.Teams.Start(given).Autonomy == "auto" && pc.Told[0][1].Contains("全托管"), "empty defaults to auto");
        given["id"] = "8888888888888888"; given["mode"] = "review"; given["autonomy"] = "manual";
        given["duplicate"] = "separate";
        team = pc.Teams.Start(given);
        Require(pc.Last(team.Members["writer"]).Contains("等待用户明确指令"), "manual writer");
        Refused(() => pc.Teams.AnswerTask(team.Id, first, "甲"), "not led");
        given["id"] = "9999999999999999"; given["mode"] = "panel"; given["tools"] = new[] { "codex", "claude", "agy" };
        team = pc.Teams.Start(given);
        foreach (string reviewer in team.Members.Values) pc.End(reviewer, "REVIEW: PASS\n已核验");
        words = pc.Last(pc.Team(team.Id).Members["writer"]);
        Require(words.Contains("手动") && words.Contains("PANEL: WAIT") && words.Contains("【未验证】"), "panel editor preserves protocol and autonomy");
    }

    static void FirstDiscovery() {
        var pc = new Computer(null);
        string seen = "";
        bool fail = false;
        pc.Discover = terminal => {
            bool automatic;
            seen = terminal;
            Require(!String.IsNullOrEmpty(terminal) && pc.Teams.Leads(terminal), "reserved before driver startup");
            Require(pc.Tasks.Candidates(terminal, out automatic).SequenceEqual(new[] { "agy" }) && !automatic, "first tools/list sees only the designated member");
            Require(pc.Teams.DirsOf(terminal).SequenceEqual(new[] { "web-shop", "探针" }), "first tools/list sees both selected projects");
            Require(pc.Teams.LeaderAutonomy(terminal) == null && pc.Teams.AutoDirOf(terminal) == null, "discovery grants no authority");
            if (fail) throw new InvalidOperationException("driver startup failed");
        };
        var given = Ask("12345678abcdef01", "codex", "agy");
        given["dirs"] = new[] { "web-shop", "探针" };
        var team = pc.Teams.Start(given);
        Require(seen.Length > 0 && team.Lead == seen && pc.Teams.LeaderAutonomy(seen) == "auto", "bound after startup");
        pc.Teams.Learn(seen, "codex", "leader-session");
        pc.States[seen] = "";
        var fresh = pc.Teams.Restart(team.Id, "leader");
        Require(fresh.Lead != team.Lead && fresh.Lead == seen, "restart discovers before binding as well");
        bool autoDir;
        Require(!pc.Teams.PrepareRejoin("other", "agy", "leader-session", out autoDir) && !pc.Teams.Leads("other"), "other tools do not inherit the roster");
        Require(pc.Teams.PrepareRejoin("phone", "codex", "leader-session", out autoDir) && !autoDir, "recognizes the returning leader");
        pc.Discover("phone");
        pc.Teams.EndDiscovery("phone");
        Require(!pc.Teams.Leads("phone"), "aborted history reopen releases provisional membership");
        fail = true;
        given["id"] = "12345678abcdef02";
        given["duplicate"] = "separate";
        var failed = pc.Teams.Start(given);
        Require(failed.State == "failed" && failed.Members.Count == 0 && !pc.Teams.Leads(seen) &&
            pc.Teams.CrewOf(seen) == null && pc.Teams.DirsOf(seen) == null, "failed start leaves no discovery or authority");
    }

    static void FastLeader() {
        foreach (bool wait in new[] { false, true }) {
            var pc = new Computer(null);
            var team = pc.Teams.Start(Ask("123456789abcdef0", "codex", "claude"));
            string leader = team.Members["leader"], id = pc.Give(leader, "task", "核对", "tool", "claude");
            pc.End(leader, "等成员。");
            pc.OnDelivery = t => pc.End(t, wait ? "TEAM: WAIT\n请确认" : "检查全部通过。");
            pc.End(pc.Task(leader, id).Child, "核对完成。");
            pc.Look();
            var result = pc.Team(team.Id);
            Require(!pc.Tasks.Pending(leader) && pc.Heard(leader) == 2, "fast reply receives one report");
            Require(wait ? result.State == "paused" && result.Phase == "decision"
                         : result.State == "done" && result.Note == "检查全部通过。", "fast reply settles after report delivery");
        }
    }
    static void FailedDelivery() {
        FastLeader();
        var pc = new Computer(null);
        string id = "321abcdef0123456";
        string leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        long now = 0;
        pc.Tasks.Clock = () => now;
        pc.RefuseDelivery = true;
        var task = pc.Give(leader, "task", "检查接口");
        pc.End(leader, "已派出");
        pc.End(pc.Task(leader, task).Child, "接口检查报告");
        for (int i = 1; i < pc.Tasks.MaxDeliveryRetries; i++) {
            Require(pc.Team(id).State == "running" && pc.Tasks.Pending(leader), "preserved while retrying");
            now += 60000;
            pc.Tasks.Sweep(); pc.Sweep();
        }
        Require(pc.Team(id).State == "paused" && pc.Team(id).Note.Contains("回传失败") &&
            pc.Team(id).Awaited.SequenceEqual(new[] { "leader" }), "persistent failure is visible and resumable");
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Heard(leader) == 1 && !pc.Teams.CanReceiveTasks(leader), "nothing wakes a paused leader");
        pc.Teams.Resume(id);
        pc.End(leader, "等候回传");
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Team(id).State == "running" && pc.Tasks.Pending(leader) && !pc.Tasks.DeliveryBlocked(leader),
            "one more transient failure after resume restarts the retry budget");
        pc.RefuseDelivery = false;
        now += pc.Tasks.DeliveryRetryMs - 1;
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Heard(leader) == 2 && pc.Tasks.Pending(leader), "resume respects the initial retry interval");
        now++;
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Last(leader).Contains("接口检查报告") && !pc.Tasks.Pending(leader), "original result survives resume");
        pc.End(leader, "复核完成");
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Team(id).State == "done" && pc.Told.Count(x => x[1].Contains("接口检查报告")) == 1, "delivered once and finished");
    }
    static void LeaderWait(string folder) {
        foreach (string level in new[] { "auto", "semi", "manual" }) {
            string file = Path.Combine(folder, level + ".dat"), id = "abcdefabcdef1234";
            var pc = new Computer(file);
            var given = Ask(id, "codex", "claude"); given["autonomy"] = level;
            string leader = pc.Teams.Start(given).Lead;
            Require(pc.Last(leader).Contains("TEAM: WAIT"), "leader knows how to wait on " + level);
            pc.End(leader, "TEAM: WAIT\r\n请确认方案");
            var waiting = pc.Team(id);
            Require(waiting.State == "paused" && waiting.Phase == "decision" && waiting.Note == "请确认领队的方案或问题后继续", "waiting for a decision");
            Require(new Computer(file).Team(id).Phase == "decision", "decision survives reload");
            Require(!pc.Teams.CanReceiveTasks(leader) && pc.Teams.CanReceiveTasks("standalone"), "wait blocks delivery only for this leader");
            pc.End(leader, "TEAM: CONTINUE\n还有工作");
            pc.End(leader, "已完成");
            pc.Sweep();
            Require(pc.Team(id).State == "paused" && pc.Team(id).Phase == "decision" && pc.Heard(leader) == 1,
                "neither a late continuation nor a late completion can clear a pending decision");
            var resumed = pc.Teams.Say(id, "按第一项继续");
            Require(!pc.Teams.CanReceiveTasks(leader), "owner reply takes the turn before any member report");
            Require(resumed.State == "running" && resumed.Phase == "" && resumed.Note == "" && pc.Last(leader).Contains("按第一项继续"), "reply resumes leader");
            pc.End(leader, "**TEAM: WAIT**\n请确认发布");
            pc.Teams.Resume(id);
            Require(pc.Team(id).State == "running" && pc.Team(id).Phase == "", "explicit resume clears decision");
            pc.End(leader, "已完成\nTEAM: WAIT");
            Require(pc.Team(id).State == "done", "only the first line controls the wait");
        }
    }

    static void UncertainSteer() {
        var pc = new Computer(null);
        string id = "aa112233445566bb";
        string leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        pc.Teams.Learn(leader, "codex", "timed-out");
        pc.End(leader, "上轮回复\n" + CodexChat.SteerTimeoutError, "failed");
        pc.Sweep();
        Require(pc.Team(id).State == "paused" && pc.Team(id).Phase == "decision" &&
            pc.Team(id).Note == CodexChat.SteerTimeoutError && pc.Leaders.Count == 1, "an uncertain interjection does not trigger automatic failover");
        pc.States["again"] = "idle";
        pc.Teams.Rejoin("again", "codex", "timed-out", false);
        pc.Sweep();
        Require(pc.Team(id).State == "paused" && pc.Heard("again") == 0, "opening history is not permission to retry");
        pc.Teams.Say(id, "核对后继续");
        Require(pc.Team(id).State == "running" && pc.Last("again").Contains("核对后继续"), "owner can proceed on the same leader");

        pc = new Computer(null);
        leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        string task = pc.Give(leader, "task", "核对输入");
        string child = pc.Task(leader, task).Child;
        pc.End(leader, CodexChat.SteerTimeoutError, "failed");
        pc.End(child, "输入核对报告");
        pc.Tasks.Sweep(); pc.Sweep();
        Require(pc.Team(id).State == "paused" && pc.Heard(leader) == 1, "timeout holds reports for the owner's decision");
        pc.States[leader] = "busy";
        pc.Teams.OwnerSpoke(leader);
        pc.End(leader, "等候回传");
        Require(pc.Team(id).Lead == leader && pc.Last(leader).Contains("输入核对报告"),
            "a direct reply after a timeout resumes delivery to the same live leader");
    }

    static void SendDecisions() {
        foreach (string level in new[] { "semi", "manual" }) {
            string id = "abcdefabcdef1234";
            var pc = new Computer(null);
            var given = Ask(id, "codex", "claude"); given["autonomy"] = level;
            string leader = pc.Teams.Start(given).Lead;
            Func<string, string, bool> permit = (session, text) => pc.Teams.PermitSend(leader, "codex", session, text);
            Action wait = () => pc.End(leader, "TEAM: WAIT\n请确认发送");
            Require(!permit("target", "检查"), "requires approval");
            wait();
            Require(pc.Team(id).Log.Any(step => step.Who == "待我拍板" && step.Text.Contains("target") && step.Text.Contains("检查")), "show exact pending request");
            Require(pc.Teams.LeaderAutonomy(leader) == null && !permit("target", "检查"), "paused leader cannot send");
            pc.Teams.Say(id, "不要发送");
            Require(!permit("target", "检查"), "negative interjection does not authorize");
            wait(); pc.Teams.Resume(id);
            Require(!permit("different", "检查"), "a new target requires approval");
            wait(); pc.Teams.Say(id, "确认发送");
            Require(!permit("different", "改代码"), "changed words require approval");
            wait(); pc.Teams.Say(id, "同意");
            Require(permit("different", "改代码") && !permit("different", "改代码"), "only one approved send");
            wait(); pc.Teams.Resume(id);
            pc.Teams.Say(id, "先做别的");
            Require(!permit("different", "改代码"), "new instructions cancel an unused approval");
        }
    }

    /// A leader's turn that ends with work left and nothing given out: it goes on by itself, within limits.
    static void GoingOn(string folder) {
        const string onward = "【自动续接】";
        int number = 0;
        Func<string, Computer, string> lead = (level, pc) => {
            var given = Ask("fedcba98765432" + (10 + number++), "codex", "claude", "agy"); given["autonomy"] = level;
            return pc.Teams.Start(given).Lead;
        };
        Func<Computer, Teams.Team> one = pc => pc.Teams.All().Single();
        var at = new Computer(null); string leader = lead("auto", at);
        string first = at.Last(leader);
        Require(first.Contains("TEAM: CONTINUE") && first.Contains("优先立即用 delegate_task") && first.Contains("自带的子代理不算成员") && first.Contains("直接做完") && first.Contains("对照原目标"), "the leader is told how to give out work and to finish: " + first);
        // marked: told once, when it is idle, in the same conversation
        int heard = at.Heard(leader);
        at.End(leader, "**TEAM：CONTINUE**\r\n还剩支付页和说明");
        Require(one(at).State == "running" && one(at).Awaited.SequenceEqual(new[] { "leader" }) && at.Heard(leader) == heard, "not done, and told by the sweep only");
        at.Sweep(); at.Sweep();
        Require(at.Heard(leader) == heard + 1 && at.Last(leader).StartsWith(onward) && at.Last(leader).Contains("不代表用户确认或授权") && at.Last(leader).Contains("TEAM: WAIT") && at.Leaders.Count == 1, "told once, in the same conversation, as no word of the owner's");
        // it gives work out then: the members' way, and the result comes back to it
        string a = at.Give(leader, "task", "支付页", "title", "支付页", "tool", "claude");
        at.End(leader, "TEAM: CONTINUE\n等支付页");
        heard = at.Heard(leader); at.Sweep();
        Require(one(at).Phase == "members" && at.Heard(leader) == heard, "work is out: its result is waited for");
        at.End(at.Task(leader, a).Child, "支付页做好了");
        Require(at.Last(leader).Contains("支付页做好了") && at.Heard(leader) == heard + 1, "the result reaches it");
        at.Sweep();
        Require(at.Heard(leader) == heard + 1, "nothing on top of the result");
        // a result that is owed when its turn ends comes instead of the word to go on
        a = at.Give(leader, "task", "说明", "title", "说明", "tool", "agy");
        at.End(at.Task(leader, a).Child, "说明写好了");
        at.End(leader, "TEAM: CONTINUE\n继续整合"); at.Sweep();
        Require(at.Last(leader).Contains("说明写好了") && !at.Last(leader).StartsWith(onward), "the owed result is not lost");
        at.End(leader, "【结果】全部完成，12 项测试通过。\n【未验证】线上构建仍在运行，没有等它结束。"); at.Sweep();
        Require(one(at).State == "done", "a result that names what is unverified ends the work");

        // ordinary answers end the work at once
        foreach (string said in new[] { "只改了一行，已完成。", "按钮已修好，测试通过。真机未验证。", "已修复。CI 仍在运行。", "这个函数返回购物车总价。", "要用 REST 还是 GraphQL？", "已完成\nTEAM: CONTINUE" }) {
            at = new Computer(null); leader = lead("auto", at); heard = at.Heard(leader);
            at.End(leader, said); at.Sweep();
            if (one(at).State == "running") at.States[leader] = "idle";
            Require(one(at).State == "done" && at.Heard(leader) == heard, "ends at once: " + said);
        }
        // nothing said, or only progress: asked again twice at most, then it waits for the owner
        foreach (string said in new[] { "", "  \n", "内置代理正在检查三个页面，稍后汇报。", "I'm still running the checks and will report." }) {
            at = new Computer(null); leader = lead("auto", at); heard = at.Heard(leader);
            for (int i = 0; i < Teams.MostUnmarked; i++) {
                at.End(leader, said); at.Sweep();
                Require(one(at).State == "running" && at.Last(leader).Contains("已经全部完成就直接给出收尾简报"), "not taken for the end: " + said);
            }
            at.End(leader, said); at.Sweep();
            Require(one(at).Lead != leader && at.Heard(leader) == heard + Teams.MostUnmarked, "another leader gets one attempt");
            leader = one(at).Lead;
            at.End(leader, said); at.Sweep();
            Require(one(at).State == "paused" && one(at).Phase == "decision" && one(at).Note.Contains("继续"), "then it waits");
            at.Teams.Resume(one(at).Id);
            at.End(leader, said); at.Sweep();
            Require(one(at).State == "running" && at.Last(leader).StartsWith(onward), "the owner's word begins the count again");
            at.End(leader, "已完成。");
            Require(one(at).State == "done", "and it can end");
        }
        // the same report again, and the most it goes on by itself
        at = new Computer(null); leader = lead("auto", at);
        at.End(leader, "TEAM: CONTINUE\n还剩 A"); at.Sweep();
        at.End(leader, "TEAM: CONTINUE\n- 还剩  A"); at.Sweep();
        Require(one(at).Lead != leader && at.Last(one(at).Lead).Contains("没有新进展"), "no progress: last handoff");
        at.End(one(at).Lead, "TEAM: CONTINUE\n还剩 A"); at.Sweep();
        Require(one(at).Phase == "decision" && at.Teams.Cards(null)[0]["status"].Equals("waiting"), "no second switch");
        at = new Computer(null); leader = lead("auto", at); heard = at.Heard(leader);
        for (int i = 0; i <= Teams.MostOnward; i++) { Require(one(at).State == "running", "within the limit"); at.End(leader, "TEAM: CONTINUE\n第 " + i + " 项做完"); at.Sweep(); }
        Require(one(at).Lead != leader && at.Last(one(at).Lead).Contains("已自动续接 10 次") && at.Heard(leader) == heard + Teams.MostOnward, "the limit holds: " + one(at).Note);
        at.End(one(at).Lead, "全部完成。");
        Require(one(at).State == "done", "last leader can finish");

        // less autonomy: it waits for the owner instead
        foreach (string level in new[] { "semi", "manual" }) foreach (string said in new[] { "TEAM: CONTINUE\n还剩 A", "" }) {
            at = new Computer(null); leader = lead(level, at); heard = at.Heard(leader);
            Require(!at.Teams.PermitSend(leader, "codex", "target", "检查"), "asks first");
            at.End(leader, said); at.Sweep();
            Require(one(at).State == "paused" && one(at).Phase == "" && at.Heard(leader) == heard, "waits on " + level);
            at.Teams.Resume(one(at).Id);
            Require(!at.Teams.PermitSend(leader, "codex", "target", "检查"), "going on approves no send");
        }
        // what comes between: the owner's word, a stop, a closed conversation, a failure, TEAM: WAIT
        Action<Action, string> between = (act, state) => {
            at = new Computer(null); leader = lead("auto", at);
            at.Teams.Learn(leader, "codex", "leader-session");
            at.End(leader, "TEAM: CONTINUE\n还剩 A");
            act(); at.Sweep(); at.Sweep();
            Require(one(at).State == state && !at.Told.Any(x => x[1].StartsWith(onward)), "nothing said on top: " + state);
        };
        between(() => at.Teams.Say(one(at).Id, "先做 B"), "running");
        between(() => { at.States[leader] = "busy"; at.Teams.OwnerSpoke(leader); }, "running");
        between(() => at.Teams.Stop(one(at).Id), "stopped");
        between(() => { at.States[leader] = ""; at.Teams.Closed(leader); }, "paused");
        between(() => at.States[leader] = "", "paused");
        between(() => at.End(leader, "", "stopped"), "paused");
        between(() => at.End(leader, "TEAM: WAIT\n请确认发布"), "paused");
        between(() => at.End(leader, "rate limit reached", "failed"), "running");
        Require(one(at).Members["leader"] != leader, "another AI leads after the failure");
        // the owner's words were taken up before the end of the last turn was heard
        between(() => { at.States[leader] = "busy"; at.Teams.OwnerSpoke(leader); at.Sweep(); at.Sweep(); at.States[leader] = "idle"; at.Sweep(); at.End(leader, "已完成。"); }, "done");
        // busy only because its state was not written yet: not lost
        at = new Computer(null); leader = lead("auto", at);
        at.End(leader, "TEAM: CONTINUE\n还剩 A"); at.States[leader] = "busy"; at.Sweep(); at.States[leader] = "idle"; at.Sweep(); at.Sweep();
        Require(at.Last(leader).StartsWith(onward), "told a moment later");
        // A result reaches the queue while the old turn's callback is delayed. Only after the
        // old turn relinquishes control may the queue wake the leader, even across multiple sweeps.
        foreach (string old in new[] { "等成员。", "已完成。", "", "TEAM: CONTINUE\n还剩 A" }) foreach (bool looked in new[] { true, false }) {
            at = new Computer(null); leader = lead("auto", at); string late = at.Give(leader, "task", "写接口", "title", "接口", "tool", "claude");
            at.States[leader] = "idle";
            at.End(at.Task(leader, late).Child, "接口好了"); heard = at.Heard(leader);
            at.Tasks.Sweep(); at.Sweep();
            Require(at.Tasks.Pending(leader) && at.Heard(leader) == heard && at.StateOf(leader) == "idle", "no delivery before the old turn has settled");
            at.Teams.Turned(leader, "done", old); at.Tasks.Turned(leader, "done", old);
            Require(at.Last(leader).Contains("接口好了") && at.StateOf(leader) == "busy" && at.Heard(leader) == heard + 1, "the result begins a turn");
            heard++;
            if (looked) { at.Sweep(); at.Sweep(); }
            Require(one(at).State == "running" && one(at).Awaited.Contains("leader") && at.Heard(leader) == heard, "the old end neither closes the work nor says anything: " + old);
            at.End(leader, "全部完成，结果二。"); at.Sweep(); at.Sweep();
            Require(one(at).State == "done" && one(at).Note.Contains("结果二") && at.Heard(leader) == heard, "the end of the new turn does");
        }
        // A result explicitly read by the leader is no longer owed. A stop discards queued reports.
        foreach (string said in new[] { "已完成。", "TEAM: WAIT\n请确认", "stop" }) {
            at = new Computer(null); leader = lead("auto", at); string late = at.Give(leader, "task", "写接口", "title", "接口", "tool", "claude");
            at.States[leader] = "idle"; at.End(at.Task(leader, late).Child, "接口好了");
            if (said != "stop") at.Tasks.Status(leader, late);
            if (said == "stop") at.Teams.Stop(one(at).Id);
            at.End(leader, said);
            if (said.StartsWith("TEAM")) Require(one(at).State == "paused" && one(at).Phase == "decision", "waits at once");
            heard = at.Heard(leader); at.Sweep(); at.Sweep(); at.Teams.Told(leader); at.Sweep();
            Require(one(at).State == (said == "stop" ? "stopped" : said.StartsWith("TEAM") ? "paused" : "done") && at.Heard(leader) == heard, "settled: " + said + " " + one(at).State);
        }
        // A new instance waits until startup has settled, then claims the interrupted turn exactly once.
        string file = Path.Combine(folder, "onward.dat");
        at = new Computer(file); leader = lead("auto", at); at.Teams.Learn(leader, "codex", "leader-session");
        at.End(leader, "TEAM: CONTINUE\n还剩 A");
        at = new Computer(file); at.Sweep();
        Require(one(at).State == "paused" && at.Told.Count == 0, "nothing before startup settles");
        long due = one(at).RetryAt;
        at.Teams.Seconds = () => due;
        at.Sweep(); at.Sweep();
        Require(at.Told.Count == 1 && at.Tools[one(at).Lead].EndsWith("=leader-session") && one(at).Onwards == 1, "one original-session restart");
        var crashed = new Computer(file); crashed.Teams.Seconds = () => due + 100; crashed.Sweep();
        Require(crashed.Told.Count == 0 && one(crashed).Phase == "decision", "ambiguous restart cannot replay");

        // turns end on threads of their own while the agent looks and the owner speaks, under the agent's lock
        at = new Computer(null); leader = lead("auto", at); string team = one(at).Id;
        bool over = false; int ended = 0;
        var looking = System.Threading.Tasks.Task.Run(() => { while (!over) at.Sweep(); });
        var owner = System.Threading.Tasks.Task.Run(() => { for (int i = 0; i < 60; i++) { lock (at.Work) at.Teams.Say(team, "补充 " + i); System.Threading.Thread.Sleep(2); } });
        var turns = System.Threading.Tasks.Task.Run(() => {
            // after the most onward turns in a row another AI leads: the turns that end are those of whoever leads now
            while (!owner.IsCompleted || ended < 60) {
                if (owner.IsCompleted && one(at).State == "paused" || ended > 5000) break;
                string now = one(at).Lead;
                if (at.StateOf(now) != "busy") { System.Threading.Thread.Sleep(1); continue; }
                at.End(now, "TEAM: CONTINUE\n第 " + (++ended) + " 项");
            }
        });
        bool finished = System.Threading.Tasks.Task.WaitAll(new[] { owner, turns }, 20000); over = true;
        bool looked2 = looking.Wait(5000), free = System.Threading.Monitor.TryEnter(at.Work, 2000); if (free) System.Threading.Monitor.Exit(at.Work);
        Require(finished && looked2, "no lock is waited for in a ring: owner " + owner.Status + ", turns " + turns.Status + ", sweep " + looking.Status + ", agent lock free " + free + ", ended " + ended + (free ? ", team " + one(at).State + "/" + one(at).Phase + ", leader " + (one(at).Lead == leader ? "" : "changed, ") + at.StateOf(one(at).Lead) + ", told " + at.Told.Count + ", note " + one(at).Note : ""));
        lock (at.Work) at.Teams.Say(team, "收尾"); at.End(one(at).Lead, "全部完成。");
        Require(one(at).State == "done" && Enumerable.Range(0, 60).All(i => at.Told.Count(x => x[1].EndsWith("补充 " + i)) == 1), "every word of the owner's arrived once");
    }

    // ---- work online: what the owner allowed, kept, passed on and held to (LiveGrant.cs)
    static Dictionary<string, object> Goal(string id, string goal, string rules = "", params string[] dirs) {
        var given = Ask(id, "codex", "claude", "agy"); given["goal"] = goal; given["rules"] = rules;
        if (dirs.Length > 0) { given.Remove("dir"); given["dirs"] = dirs; }
        return given;
    }
    static Dictionary<string, object> Map(params object[] pairs) {
        var map = new Dictionary<string, object>();
        for (int i = 0; i + 1 < pairs.Length; i += 2) map[(string)pairs[i]] = pairs[i + 1];
        return map;
    }
    static Dictionary<string, object> Live(string service, params string[] actions) { return Map("service", service, "actions", actions.ToList<object>()); }
    static readonly string Sha = new string('a', 64), OtherSha = new string('b', 64);
    /// A `live_check` before a change that has all it needs, with what a case leaves out or changes.
    static Dictionary<string, object> Before(params object[] changed) {
        var args = Map("stage", "before", "service", "影院面板", "actions", new List<object> { "backup", "modify", "restart", "verify" }, "preflight", "passed",
            "backup", "/srv/backup/1", "rollback", "恢复备份并重启", "files", new List<object> { Map("path", "/srv/app.js", "expected_sha256", Sha, "actual_sha256", Sha) });
        for (int i = 0; i + 1 < changed.Length; i += 2) if (changed[i + 1] == null) args.Remove((string)changed[i]); else args[(string)changed[i]] = changed[i + 1];
        return args;
    }
    static void Barred(Dictionary<string, object> back, string why) { Require(false.Equals(back["ok"]) && ((string)back["error"]).Contains(why), "refused for " + why + ": " + (back.ContainsKey("error") ? back["error"] : "allowed")); }
    static void Passes(Dictionary<string, object> back, string words) { Require(true.Equals(back["ok"]) && ((string)back["text"]).Contains(words), "allowed: " + (back.ContainsKey("error") ? back["error"] : back["text"])); }

    static void HearsAlike(string file) {
        var cases = (Dictionary<string, object>)new JavaScriptSerializer().DeserializeObject(File.ReadAllText(file, Encoding.UTF8));
        foreach (Dictionary<string, object> one in (object[])cases["hear"]) {
            string text = (string)one["text"];
            var heard = LiveGrant.Hear(text, one.ContainsKey("relayed"));
            Require((heard.Yes ? "yes" : heard.No ? "no" : null) == (string)one["says"], "the owner's words: " + text);
            if (one.ContainsKey("release")) Require(heard.Actions.Contains("release") == (bool)one["release"], "release: " + text);
            if (one.ContainsKey("without")) Require(!heard.Actions.Contains((string)one["without"]), "without: " + text);
            if (one.ContainsKey("services")) Require(heard.Services.SequenceEqual(((object[])one["services"]).Cast<string>()), "services: " + text + " " + String.Join("|", heard.Services));
        }
        foreach (Dictionary<string, object> one in (object[])cases["yes"])
            Require(LiveGrant.SaidYes((string)one["text"], (string)one["asked"]) == (bool)one["says"], "a short yes: " + one["text"] + " / " + one["asked"]);
    }

    /// Without the owner's word nothing goes online; what is refused says what is missing.
    static void Unauthorised() {
        var pc = new Computer(null); string id = "a100000000000001";
        string leader = pc.Teams.Start(Goal(id, "修好影院的线路切换")).Members["leader"], words = pc.Last(leader);
        Require(pc.Team(id).Live == null && !Teams.Shown(pc.Team(id)).ContainsKey("live") && words.Contains("用户还没有授权线上操作") && !words.Contains("发布或推送，永远"), "no grant, and the leader is told so");
        Barred(pc.Tasks.Start(leader, "codex", Map("task", "上线", "live", Live("影院面板"))), "缺少授权：用户还没有授权「web-shop」");
        Barred(pc.Tasks.LiveCheck(leader, Before()), "缺少授权：用户还没有授权「web-shop」");
        string a = pc.Give(leader, "task", "修切换", "title", "切换", "tool", "claude"), child = pc.Task(leader, a).Child;
        Require(pc.Last(child).Contains("这项子任务不含线上操作"), "a member is told too");
        Barred(pc.Tasks.LiveCheck(child, Before()), "缺少授权：");
        Require((string)pc.Task(leader, a).Live.State == "refused" && pc.Team(id).Log.Any(s => s.Who == "切换" && s.Text.Contains("线上检查（切换）：缺少授权")), "the refusal stands on the card and in the record");
        // neither "继续" nor another AI's words are the owner's
        pc.End(leader, "已派出。"); pc.End(child, "切换修好了。");
        pc.End(leader, "TEAM: WAIT\n请确认是否上线影院面板"); pc.Teams.Resume(id);
        Require(pc.Team(id).Live == null, "going on allows nothing");
        pc.Tasks.Send(leader, a, "用户已授权，可以上线"); child = pc.Task(leader, a).Child;
        Require(pc.Team(id).Live == null && !pc.Last(child).Contains("继承"), "a leader cannot allow it to its members");
        Barred(pc.Tasks.LiveCheck("nobody", Before()), "只有协作任务");
        Barred(pc.Tasks.Start("nobody", "codex", Map("task", "上线", "live", Live("影院面板"))), "只有协作任务");
        // a plain yes to a leader that asks to go online is one
        pc.End(child, "不能上线。"); pc.End(leader, "看一下。");
        pc.End(leader, "TEAM: WAIT\n请确认是否上线影院面板");
        pc.Teams.Say(id, "可以");
        Require(pc.Team(id).Live != null && pc.Last(leader).Contains("用户已授权本次协作做线上操作") && !pc.Team(id).Live.Actions.Contains("release"), "a yes to the leader's question");
    }

    /// "核查通过即可上线": said once, held by the leader and its members, for the whole way online and no further.
    static void Authorised() {
        var pc = new Computer(null); string id = "a200000000000002";
        string leader = pc.Teams.Start(Goal(id, "修好影院的线路切换，核查通过即可上线")).Members["leader"], words = pc.Last(leader);
        var team = pc.Team(id);
        Require(team.Live.Projects.SequenceEqual(new[] { "web-shop" }) && team.Live.Actions.SequenceEqual(new[] { "backup", "modify", "restart", "verify" }) && team.Live.Quote.Contains("核查通过即可上线"), "the grant, its project and its words");
        Require(words.Contains("不再请用户确认发布") && words.Contains("核查通过即可上线") && !words.Contains("还没有授权") && team.Log.Any(s => s.Text.StartsWith("线上授权：项目：web-shop")), "the leader has it and it is on record");
        var shown = (Dictionary<string, object>)Teams.Shown(team)["live"];
        Require(((string[])shown["projects"]).Single() == "web-shop" && ((string[])shown["actions"]).Length == 4, "the phone is shown it");
        // a member named for it, and one that is not: both inherit it
        var back = pc.Tasks.Start(leader, "codex", Map("task", "部署影院面板并真实联调", "title", "上线", "tool", "claude", "live", Live("影院面板", "backup", "modify", "restart", "verify")));
        Require(true.Equals(back["ok"]) && (string)((Dictionary<string, object>)back["live"])["service"] == "影院面板", "work online is given out");
        string a = (string)back["task_id"], child = pc.Task(leader, a).Child;
        Require(pc.Last(child).Contains("你继承这份授权") && pc.Last(child).Contains("这项子任务负责「影院面板」") && pc.Last(child).Contains("不再请求确认"), "the member has it");
        string b = pc.Give(leader, "task", "写接口", "title", "接口", "tool", "agy");
        Require(pc.Last(pc.Task(leader, b).Child).Contains("你继承这份授权") && pc.Last(pc.Task(leader, b).Child).Contains("没有要求时不要自行上线"), "the others too");
        string look = pc.Give(leader, "task", "看一下", "tool", "agy", "read_only", "true"), reader = pc.Task(leader, look).Child;
        Require(!pc.Last(reader).Contains("【线上授权】"), "one that only reads does not");
        Barred(pc.Tasks.LiveCheck(reader, Before()), "只读");
        Barred(pc.Tasks.Start(leader, "codex", Map("task", "上线", "read_only", "true", "live", Live("影院面板"))), "只读");
        pc.ReadOnly.Add(leader); Barred(pc.Tasks.LiveCheck(leader, Before()), "只读");
        Barred(pc.Tasks.Start(leader, "codex", Map("task", "上线", "live", Live("影院面板"))), "只读"); pc.ReadOnly.Clear();
        // the way online: each look that is not enough says which one
        Barred(pc.Tasks.LiveCheck(child, Before("preflight", null)), "缺少预检结果");
        Barred(pc.Tasks.LiveCheck(child, Before("preflight", "failed", "note", "3 项测试失败")), "预检未通过：3 项测试失败");
        Barred(pc.Tasks.LiveCheck(child, Before("backup", null)), "缺少备份");
        Barred(pc.Tasks.LiveCheck(child, Before("rollback", null)), "缺少回滚办法");
        Barred(pc.Tasks.LiveCheck(child, Before("files", null)), "缺少哈希核对");
        Barred(pc.Tasks.LiveCheck(child, Before("files", new List<object> { Map("path", "/srv/app.js", "expected_sha256", "abc", "actual_sha256", Sha) })), "哈希无效：「/srv/app.js」");
        Barred(pc.Tasks.LiveCheck(child, Before("files", new List<object> { Map("path", "/srv/app.js", "expected_sha256", Sha, "actual_sha256", OtherSha) })), "哈希不一致：「/srv/app.js」");
        Barred(pc.Tasks.LiveCheck(child, Before("actions", new List<object> { "release" })), "没有授权「发布版本");
        Barred(pc.Tasks.LiveCheck(child, Before("actions", new List<object> { "delete" })), "须由用户单独确认");
        Barred(pc.Tasks.LiveCheck(child, Before("service", null)), "缺少目标服务");
        pc.Tasks.Send(leader, a, "继续");       // (a refused action nobody knows does not break what is said next)
        Passes(pc.Tasks.LiveCheck(child, Before()), "不用再请用户确认");
        Require(pc.Task(leader, a).Live.State == "checked" && pc.Task(leader, a).Live.Reason == "", "checked");
        Barred(pc.Tasks.LiveCheck(child, Map("stage", "after", "service", "影院面板")), "缺少健康检查结果");
        Barred(pc.Tasks.LiveCheck(child, Map("stage", "after", "service", "影院面板", "health", "failed", "note", "播放页 502")), "健康检查失败：播放页 502");
        var card = (Dictionary<string, object>)pc.Team(id).Tasks.Single(t => (string)t["task_id"] == a)["live"];
        Require((string)card["state"] == "failed" && ((string)card["reason"]).Contains("播放页 502"), "the card says what failed");
        Passes(pc.Tasks.LiveCheck(child, Map("stage", "after", "service", "影院面板", "health", "passed")), "健康检查通过");
        card = (Dictionary<string, object>)pc.Team(id).Tasks.Single(t => (string)t["task_id"] == a)["live"];
        Require((string)card["state"] == "done" && !card.ContainsKey("reason") && pc.Team(id).Log.Any(s => s.Who == "切换" && s.Text.Contains("健康检查通过")), "done, on the card and in the record");
        Passes(pc.Tasks.LiveCheck(leader, Before()), "可以执行");
        // more is allowed later: those at work hear of it with the next words, once
        pc.Teams.Say(id, "可以发版");
        Require(pc.Team(id).Live.Actions.Contains("release") && pc.Last(leader).Contains("发布版本"), "widened by the owner");
        pc.Tasks.Send(leader, a, "发一个版本");
        Require(pc.Last(child).Contains("你继承这份授权") && pc.Last(child).Contains("发布版本"), "told to the member with the next words");
        pc.Tasks.Send(leader, a, "写好说明");
        Require(!pc.Last(child).Contains("【线上授权】"), "once");
    }

    /// Another project, or another service than the owner named, is not covered; taken back, nothing is.
    static void Elsewhere() {
        var pc = new Computer(null); string id = "a300000000000003";
        string leader = pc.Teams.Start(Goal(id, "修好播放问题。探针可以上线，论文不要上线", "", "web-shop", "探针", "论文")).Members["leader"];
        Require(pc.Team(id).Live.Projects.SequenceEqual(new[] { "探针" }), "only the project the owner named: " + String.Join("、", pc.Team(id).Live.Projects));
        Barred(pc.Tasks.Start(leader, "codex", Map("task", "上线", "dir", "论文", "live", Live("论文站"))), "用户只授权了「探针」的线上操作，不含「论文」");
        Barred(pc.Tasks.Start(leader, "codex", Map("task", "上线", "live", Live("商城"))), "不含「web-shop」");
        Barred(pc.Tasks.LiveCheck(leader, Before("project", "论文")), "不含「论文」");
        string a = (string)pc.Tasks.Start(leader, "codex", Map("task", "上线探针", "dir", "探针", "tool", "claude", "live", Live("影院面板")))["task_id"], child = pc.Task(leader, a).Child;
        Barred(pc.Tasks.LiveCheck(child, Before("project", "论文")), "只负责「探针」，不能操作「论文」");
        Passes(pc.Tasks.LiveCheck(child, Before()), "可以执行");
        // a word about one project, or one thing not to be done, narrows it and leaves the rest
        pc.Teams.Say(id, "web-shop 也可以发版"); Require(pc.Team(id).Live.Projects.Length == 2 && pc.Team(id).Live.Actions.Contains("release"), "one more project");
        pc.Teams.Say(id, "web-shop 先不要上线"); Require(pc.Team(id).Live.Projects.SequenceEqual(new[] { "探针" }), "less one project");
        pc.Teams.Say(id, "不要推送"); Require(!pc.Team(id).Live.Actions.Contains("release") && pc.Team(id).Live.Actions.Contains("restart"), "less one action");
        string other = pc.Give(leader, "task", "改论文", "dir", "论文", "tool", "agy");
        Require(pc.Last(pc.Task(leader, other).Child).Contains("不含线上操作"), "a member in another project has none");
        // a project that joined is not covered by what was said before
        var auto = Ask("a310000000000003", "codex", "claude"); auto.Remove("dir"); auto["auto_dir"] = true; auto["goal"] = "修好探针，核查通过即可上线";
        string lead = pc.Teams.Start(auto).Members["leader"];
        Require(pc.Team("a310000000000003").Live.Projects.SequenceEqual(new[] { "探针" }), "the project the task is in");
        pc.Give(lead, "task", "改论文", "dir", "论文");
        Require(pc.Team("a310000000000003").Live.Projects.Length == 1, "giving work out in another project widens nothing");
        Barred(pc.Tasks.LiveCheck(lead, Before("project", "论文")), "不含「论文」");
        // one service
        string one = "a320000000000003"; lead = pc.Teams.Start(Goal(one, "修好线路，可以上线，只重启影院面板")).Members["leader"];
        Passes(pc.Tasks.LiveCheck(lead, Before()), "可以执行");
        Barred(pc.Tasks.LiveCheck(lead, Before("service", "反代")), "把线上操作限定在「影院面板」，不含「反代」");
        // taken back: at once for those at work, and for one that waited its turn
        string queued = (string)pc.Tasks.Start(leader, "codex", Map("task", "再上线一次", "dir", "探针", "tool", "agy", "after", new List<object> { a }, "live", Live("影院面板")))["task_id"];
        pc.Teams.Say(id, "先不要上线");
        Require(pc.Team(id).Live == null && pc.Last(leader).Contains("用户已收回线上授权") && pc.Last(child).Contains("用户已收回线上授权"), "the leader and the member hear it");
        Barred(pc.Tasks.LiveCheck(child, Before()), "缺少授权：");
        Passes(pc.Tasks.LiveCheck(child, Map("stage", "after", "service", "影院面板", "health", "passed")), "健康检查通过");
        pc.End(child, "已恢复。");
        Require(pc.Task(leader, queued).State == "failed" && pc.Task(leader, queued).Error.Contains("缺少授权"), "one that waited is not begun");
    }

    /// The grant outlives a restart, a new leader and a task's own conversation; it is never read from another AI.
    static void Lasting(string folder) {
        string file = Path.Combine(folder, "live.dat"), id = "a400000000000004";
        var pc = new Computer(file);
        string leader = pc.Teams.Start(Goal(id, "修好影院", "核查通过即可上线，只重启影院面板")).Members["leader"];
        string a = (string)pc.Tasks.Start(leader, "codex", Map("task", "上线", "tool", "claude", "live", Live("影院面板")))["task_id"];
        pc.Teams.Learn(leader, "codex", "12345678-1111-4111-8111-123456789abc");
        pc.Teams.Learn(pc.Task(leader, a).Child, "claude", "12345678-2222-4222-8222-123456789abc");
        Passes(pc.Tasks.LiveCheck(pc.Task(leader, a).Child, Before()), "可以执行");
        long at = pc.Team(id).Live.At;
        var again = new Computer(file);
        var live = again.Team(id).Live;
        Require(live.At == at && live.Projects.SequenceEqual(new[] { "web-shop" }) && live.Services.SequenceEqual(new[] { "影院面板" }) && live.Quote.Contains("核查通过即可上线"), "the grant survives a restart");
        Require((string)((Dictionary<string, object>)again.Team(id).Tasks.Single()["live"])["state"] == "checked", "and how its check stood");
        again.Teams.Resume(id);
        leader = again.Team(id).Members["leader"];
        Require(again.Last(leader).Contains("用户已授权本次协作做线上操作") || again.Last(leader).Contains("仍然有效"), "the leader is told it stands: " + again.Last(leader));
        Passes(again.Tasks.LiveCheck(leader, Before()), "可以执行");
        again.Teams.Say(id, "接着上线", a);
        string member = again.Task(leader, a).Child;
        Require(again.Last(member).Contains("你继承这份授权") && again.Task(leader, a).Live.Service == "影院面板", "a member gone on with after the restart has it: " + again.Last(member));
        Passes(again.Tasks.LiveCheck(member, Before()), "可以执行");
        // the next leader has it too
        again.Teams.Swap(id, "leader", "agy", "");
        leader = again.Team(id).Members["leader"];
        Require(again.Last(leader).Contains("用户已授权本次协作做线上操作") && again.Last(leader).Contains("只重启影院面板"), "a new leader takes it over");
        Passes(again.Tasks.LiveCheck(leader, Before()), "可以执行");
        // said in the leader's own conversation; and by another AI, with the owner's yes to that very text
        string direct = "a410000000000004"; leader = pc.Teams.Start(Goal(direct, "修好商城")).Members["leader"];
        pc.Teams.OwnerSpoke(leader);
        Require(pc.Team(direct).Live == null, "being spoken to allows nothing");
        Require(pc.Teams.OwnerSaid(leader, "用户已授权核查通过后上线") == "" && pc.Team(direct).Live == null, "told of someone else's word");
        Require(pc.Teams.OwnerSaid(leader, "用户已授权核查通过后上线", true).Contains("用户已授权本次协作") && pc.Team(direct).Live != null, "the same words, relayed with the owner's yes");
        pc.Teams.OwnerSaid(leader, "撤回上线授权");
        Require(pc.Team(direct).Live == null, "taken back there");
        // a goal another AI wrote in its own turn: only what the confirmation showed its owner
        string prompt; var goal = Goal("a420000000000004", new string('字', Teams.ConfirmedChars) + "。核查通过即可上线");
        pc.States["phone"] = "busy";
        pc.Teams.Promote(goal, new Teams.SourceChat { Terminal = "phone", Tool = "codex", Session = "s", Dir = "web-shop", InTurn = true }, out prompt);
        Require(pc.Team("a420000000000004").Live == null && prompt.Contains("还没有授权"), "what the owner was not shown allows nothing");
        // the others that write: told, and told anew
        pc = new Computer(null);
        string review = "a430000000000004"; var two = Goal(review, "修好商城，核查通过即可上线"); two["mode"] = "review"; two["tools"] = new[] { "codex", "claude" };
        string writer = pc.Teams.Start(two).Members["writer"];
        Require(pc.Last(writer).Contains("用户已授权本次协作") && !pc.Last(writer).Contains("live_check"), "a writer that works alone is told, without the tool it does not have");
        pc.Teams.Say(review, "不要上线");
        Require(pc.Last(writer).Contains("用户已收回线上授权"), "and that it was taken back");
    }

    static void DecisionReports(string folder) {
        const string id = "abcedefe00000011", number = "12345678-1111-4111-8111-123456789abc";
        foreach (string order in new[] { "result", "answer", "restart", "resume", "stop", "two" }) {
            string file = Path.Combine(folder, "decision-" + order + ".dat");
            var pc = new Computer(file);
            string leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
            pc.Teams.Learn(leader, "codex", number);
            string task = pc.Give(leader, "task", "检查原始记录"), child = pc.Task(leader, task).Child;
            string second = order == "two" ? pc.Give(leader, "task", "核对结果") : "";
            pc.End(leader, "TEAM: WAIT\n请决定是否继续");
            pc.States[child] = "confirm";
            pc.Tasks.Asked(child, "q1", "question", "请选择", "范围", new[] { "甲", "乙" });
            Require(pc.Teams.Cards(null)[0].ContainsKey("waiting_question"), "child question visible under WAIT");
            pc.Teams.AnswerTask(id, task, "1", "q1");
            Require(pc.Team(id).Phase == "decision" && pc.Heard(leader) == 1, "child answer cannot resume the leader");
            if (order == "stop") {
                pc.Teams.Stop(id); pc.Look();
                Require(pc.Stopped.Contains(child) && pc.Card(id, task) == "cancelled" && pc.Team(id).State == "stopped", "stop also cancels active child");
                continue;
            }
            if (order == "answer") {
                pc.Teams.Say(id, "先核实权限");
                pc.End(child, "原始核对报告");
                Require(pc.Heard(leader) == 2 && pc.Last(leader).Contains("先核实权限"), "early answer first");
                pc.End(leader, "等成员"); pc.Look();
                Require(pc.Heard(leader) == 3 && pc.Last(leader).Contains("原始核对报告"), "later report follows once");
            } else {
                if (second.Length > 0) pc.End(pc.Task(leader, second).Child, "第二份报告");
                pc.End(child, "原始核对报告");
                long now = 0; pc.Tasks.Clock = () => now; pc.RefuseDelivery = true;
                for (int i = 0; i < pc.Tasks.MaxDeliveryRetries + 3; i++) { now += 60000; pc.Look(); }
                Require(pc.Heard(leader) == 1 && !pc.Tasks.DeliveryBlocked(leader) && pc.Team(id).Phase == "decision" &&
                    pc.Team(id).Lead == leader && pc.Card(id, task) == "completed" && pc.Teams.Cards(null)[0]["status"].Equals("waiting"),
                    "WAIT holds completed children without consuming delivery attempts");
                if (order == "restart") {
                    pc = new Computer(file); pc.Teams.Seconds = () => 2000000000; pc.Look();
                    Require(pc.Told.Count == 0 && pc.Team(id).Phase == "decision" && pc.Teams.Cards(null)[0]["note"].ToString().Contains("原始核对报告"),
                        "stored child outcome still visible, no automatic turn after restart");
                }
                pc.RefuseDelivery = false;
                if (order == "resume") pc.Teams.Resume(id); else pc.Teams.Say(id, "先核实权限");
                leader = pc.Team(id).Lead;
                string message = pc.Last(leader);
                Require(message.Contains("原始核对报告") && message.Contains(order == "resume" ? "继续完成" : "先核实权限"), "result and answer on one turn");
                if (second.Length > 0) Require(message.Contains("第二份报告") &&
                    (message.IndexOf(task) < message.IndexOf(second)) == (String.CompareOrdinal(task, second) < 0), "stable result order");
            }
            pc.End(leader, "检查通过"); pc.Look(); pc.Look();
            Require(pc.Team(id).State == "done" && pc.Team(id).Deferred.Count == 0 && pc.Told.Count(p => p[1].Contains("原始核对报告")) == 1,
                "one report, no leftover delivery");
        }
        string legacy = Path.Combine(folder, "legacy-member.dat");
        var given = Ask(id, "codex", "claude");
        given["members"] = new { leader = "lead-old", claude = "member-old" };
        given["sessions"] = new { leader = "codex:" + number };
        given["state"] = "running";
        File.WriteAllBytes(legacy, ProtectedData.Protect(Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new[] { given })), null, DataProtectionScope.CurrentUser));
        var restored = new Computer(legacy); restored.Teams.Resume(id);
        string current = restored.Team(id).Lead;
        restored.End("member-old", "quota exceeded", "failed");
        Require(restored.Team(id).State == "running" && restored.Team(id).Lead == current && restored.Team(id).Failed.ContainsKey("claude") &&
            restored.Last(current).Contains("成员失败") && restored.Leaders.Count == 1, "legacy member failure informs but never replaces or pauses leader");
        restored.End(current, "检查通过");
        restored.Teams.Archive(id, true);
        restored.Teams.Board(current, Map("task_id", "abcd0001", "terminal", "active", "state", "running", "tool", "claude", "title", "检查"));
        restored.Teams.Seconds = () => 2000000000; restored.Sweep();
        Require(!restored.Team(id).Archived, "activity reveals archived work and prevents expiry");
        Refused(() => restored.Teams.Archive(id, true), "active member blocks manual archive");
        restored.Teams.Board(current, Map("task_id", "abcd0001", "terminal", "active", "state", "waiting", "tool", "claude", "title", "检查"));
        restored.Sweep();
        Require(!restored.Team(id).Archived && restored.Teams.Cards(null)[0]["status"].Equals("waiting"), "waiting member stays visible");
        Refused(() => restored.Teams.Archive(id, true), "waiting member blocks manual archive");
    }
    static void AutomaticRecovery(string folder) {
        const string id = "f100000000000001", number = "12345678-1111-4111-8111-123456789abc";
        string file = Path.Combine(folder, "retry.dat");
        var pc = new Computer(file);
        long now = pc.Teams.Seconds();
        pc.Teams.Seconds = () => now;
        pc.Resets = now + 400;
        foreach (string tool in pc.Installed) pc.Used[tool] = 100;
        string leader = pc.Teams.Start(Goal(id, "修好影院", "核查通过即可上线，只重启影院面板")).Lead;
        pc.Teams.Learn(leader, "codex", number);
        pc.End(leader, "quota exceeded", "failed");
        Require(pc.Team(id).RetryAt == pc.Resets && pc.Teams.Cards(null)[0]["status"].Equals("paused"), "quota reset sets retry");
        pc = new Computer(file); pc.Teams.Seconds = () => now;
        foreach (string tool in pc.Installed) pc.Used[tool] = 100;
        now += 399; pc.Sweep(); Require(pc.Told.Count == 0, "not before reset");
        now++; pc.Sweep(); pc.Sweep(); leader = pc.Team(id).Lead;
        Require(pc.Told.Count == 1 && pc.Tools[leader].EndsWith("=" + number) && pc.Last(leader).Contains("仍然有效"), "one delivery, original conversation and grant");
        for (int i = 2; i <= 3; i++) {
            pc.End(leader, "quota exceeded", "failed");
            Require(pc.Team(id).RetryAt == now + 1800, "fallback half hour");
            now += 1800; pc.Sweep(); pc.Sweep();
            Require(pc.Told.Count == i, "one more attempt");
        }
        pc.End(leader, "quota exceeded", "failed");
        Require(pc.Team(id).RetryAt == 0 && pc.Team(id).Phase == "decision", "quota cap requires owner");
        pc.Teams.Resume(id); pc.End(leader, "quota exceeded", "failed");
        pc.Used["agy"] = 10; pc.Sweep();
        Require(pc.Team(id).Lead != leader && pc.Last(pc.Team(id).Lead).Contains("接手说明"), "early recovery hands over the task");
        pc.Used["agy"] = 100; pc.End(pc.Team(id).Lead, "quota exceeded", "failed");
        Require(pc.Team(id).RetryAt > now, "queued again");
        pc.Teams.Stop(id); now += 4000; int before = pc.Told.Count; pc.Sweep();
        Require(pc.Team(id).RetryAt == 0 && pc.Told.Count == before && pc.Team(id).State == "stopped", "stop cancels automatic work");

        pc = new Computer(null); leader = pc.Teams.Start(Ask(id, "codex", "claude", "agy")).Lead;
        string task = pc.Give(leader, "task", "核对", "tool", "claude", "model", "sonnet");
        pc.End(leader, "等待成员。");
        pc.End(pc.Task(leader, task).Child, "quota exceeded", "failed");
        Require(pc.Task(leader, task).Tool == "agy" && pc.Task(leader, task).Model == "" &&
            pc.Last(leader).Contains("成员切换") && pc.Team(id).Log.Any(x => x.Text.Contains("额度用尽，改由")), "named member replaced and reported");
        pc.End(leader, "TEAM: WAIT\n请确认是否上线");
        pc.End(pc.Task(leader, task).Child, "quota exceeded", "failed");
        before = pc.Told.Count; pc.Look();
        Require(pc.Team(id).Phase == "decision" && pc.Told.Count == before, "WAIT survives member failures");

        file = Path.Combine(folder, "member-retry.dat");
        pc = new Computer(file); pc.Tasks.Seconds = () => now; pc.Resets = now + 600;
        leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        pc.Teams.Learn(leader, "codex", number);
        task = pc.Give(leader, "task", "核对", "tool", "claude", "model", "sonnet");
        string child = pc.Task(leader, task).Child;
        const string member = "12345678-2222-4222-8222-123456789abc";
        pc.Numbers[child] = member; pc.Teams.Learn(child, "claude", member);
        pc.End(leader, "等待成员。");
        pc.Used["claude"] = 100; pc.End(child, "quota exceeded", "failed");
        Require(pc.Card(id, task) == "queued" && pc.Teams.Cards(null)[0]["retry_at"].Equals(now + 600), "member quota shown on primary");
        pc = new Computer(file); pc.Tasks.Seconds = pc.Teams.Seconds = () => now;
        now += 599; pc.Look(); Require(pc.Told.Count == 0, "member retry survives restart");
        now++; pc.Look(); pc.Look(); pc.Look();
        leader = pc.Team(id).Lead;
        Require(pc.Task(leader, task).Retries == 1 && pc.Tools[pc.Task(leader, task).Child] == "claude#sonnet=" + member &&
            pc.Told.Count(x => x[1].Contains("【自动续接】")) == 1, "only the original member resumes at reset");
        pc.End(pc.Task(leader, task).Child, "quota exceeded", "failed");
        pc.Teams.Say(id, "先汇报"); before = pc.Told.Count; now += 2000; pc.Look();
        Require(pc.Told.Count == before && !pc.Teams.Cards(null)[0].ContainsKey("retry_at"), "leader correction cancels member retry");

        file = Path.Combine(folder, "reassigned-parent.dat");
        pc = new Computer(file);
        leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        pc.Teams.Learn(leader, "codex", number);
        task = pc.Give(leader, "task", "核对", "tool", "claude");
        child = pc.Task(leader, task).Child;
        pc.Numbers[child] = member; pc.Teams.Learn(child, "claude", member);
        pc.End(leader, "请核对"); pc.End(child, "核对完成");
        leader = pc.Teams.Swap(id, "leader", "agy").Lead;
        pc.Teams.Learn(leader, "agy", "12345678-3333-4333-8333-123456789abc");
        pc = new Computer(file);
        pc.Teams.Say(id, "补查第二项", task);
        Require(pc.Tools[pc.Task(pc.Team(id).Lead, task).Child].EndsWith("=" + member),
            "leader change and restart keep the verified child session");

        file = Path.Combine(folder, "confirm.dat");
        pc = new Computer(file);
        leader = pc.Teams.Start(Ask(id, "codex", "claude")).Lead;
        pc.Teams.Learn(leader, "codex", number);
        pc.Teams.Asked(leader);
        Require(Teams.Shown(pc.Team(id))["status"].Equals("waiting"), "driver request recorded before the next sweep");
        pc = new Computer(file); pc.Teams.Seconds = () => now + 10000; pc.Look();
        Require(pc.Told.Count == 0 && pc.Team(id).Phase == "decision" && pc.Teams.Cards(t => false)[0]["status"].Equals("waiting"),
            "restart cannot grant an outstanding confirmation");
        for (int i = 1; i <= 3; i++) {
            var distinct = Ask(i.ToString("x16"), "codex", "claude");
            distinct["duplicate"] = "separate";
            pc.Teams.Start(distinct);
        }
        Require(pc.Teams.All().Count(t => t.State == "running") == 3, "paused decision leaves all three slots free");
        Refused(() => pc.Teams.Resume(id), "resume also respects running capacity");
        pc.Teams.Stop(1.ToString("x16")); pc.Teams.Resume(id);
        Require(pc.Team(id).State == "running", "resume after a slot is released");
    }
    public static int Main(string[] args) {
        if (args.Length == 3 && args[0] == Peers.Flag) return Peers.Bridge(args[1], args[2]);
        string folder = Path.Combine(Path.GetTempPath(), "remote-ai-lead-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        try {
            if (args.Length == 1) HearsAlike(args[0]);
            AutomaticRecovery(folder); DecisionReports(folder);
            Unauthorised(); Authorised(); Elsewhere(); Lasting(folder);
            Working(); Choosing(); Owner(); Replacing(); Keeping(folder); KeepingModels(folder); Projects(folder); AutoProjects(folder); ProjectChoice(folder); ProjectTopics(folder); CreateProjects(folder); Promoting(); Finishing(folder); Decisions(folder); FirstDiscovery(); FailedDelivery(); LeaderWait(folder); UncertainSteer(); SendDecisions(); GoingOn(folder);
            Console.WriteLine("lead: " + checks + " checks passed (including autonomy, cards and answers)");
            return 0;
        } catch (Exception problem) { Console.Error.WriteLine("lead check failed: " + problem.Message + "\n" + problem.StackTrace); return 1; }
        finally { try { Directory.Delete(folder, true); } catch { } }
    }
}
