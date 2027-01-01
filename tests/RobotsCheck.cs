// Robots that work by themselves at their time (Robots.cs): when a run begins and when it is let pass, what the AI is
// told, how a run ends, and what is kept. The conversations are made up here; the time is given.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using RemoteCli;

static class RobotsCheck {
    static int checks;
    static void Require(bool ok, string what) { checks++; if (!ok) throw new Exception("FAILED: " + what); }
    static string Refused(Action act) { try { act(); return ""; } catch (ArgumentException e) { return e.Message; } catch (InvalidOperationException e) { return e.Message; } }

    /// The agent as a robot sees it: what it was asked to do, and how the conversations stand.
    sealed class Stand {
        public readonly List<Robots.Opening> Begun = new List<Robots.Opening>();
        public readonly List<string> Said = new List<string>(), Closed = new List<string>(), Stopped = new List<string>();
        public readonly Dictionary<string, string> States = new Dictionary<string, string>();
        public readonly HashSet<string> Owing = new HashSet<string>();
        public string Refuses = "", Held = "";
        public Robots.Hands Hands() {
            return new Robots.Hands {
                Begin = one => { if (Refuses.Length > 0) throw new InvalidOperationException(Refuses); Begun.Add(one); States[one.Terminal] = "busy"; },
                Holding = (tool, session) => Held, Say = (terminal, words) => { Said.Add(terminal + "|" + words); States[terminal] = "busy"; },
                StateOf = t => { string s; return States.TryGetValue(t ?? "", out s) ? s : ""; }, SessionOf = t => "session-of-" + t.Substring(0, 4),
                Pending = t => Owing.Contains(t), Stop = t => Stopped.Add(t), Close = t => { Closed.Add(t); States.Remove(t); } };
        }
    }
    static Dictionary<string, object> Item(string id, params object[] more) {
        var item = new Dictionary<string, object> { { "id", new string(id[0], 32) }, { "name", "晨检" }, { "tool", "codex" }, { "dir", "shop" }, { "text", "检查昨天的提交" }, { "kind", "daily" }, { "time", "09:00" }, { "on", true } };
        for (int i = 0; i < more.Length; i += 2) item[(string)more[i]] = more[i + 1];
        return item;
    }
    static Dictionary<string, object> Of(Robots robots, string id) { return robots.All().First(r => (string)r["id"] == new string(id[0], 32)); }
    static Dictionary<string, object> Last(Robots robots, string id) { return (Dictionary<string, object>)Of(robots, id)["last"]; }

    static readonly DateTime day = new DateTime(2026, 12, 30, 8, 0, 0, DateTimeKind.Local);       // a Wednesday
    static DateTime clock;
    static Robots Made(string file, Stand stand) { clock = day; return new Robots(file, stand.Hands()) { Clock = () => clock }; }
    static void Step(Robots robots, DateTime at) { clock = at; robots.Step(); }

    static void Projects(string folder) {
        string file = Path.Combine(folder, "projects.dat"), id = new string('c', 32);
        var stand = new Stand(); var hands = stand.Hands();
        var dirs = new[] { "shop", "探针", "论文" };
        hands.Workspaces = () => dirs;
        var robots = new Robots(file, hands) { Clock = () => day };
        foreach (var invalid in new object[] { null, "shop", new string[0], new[] { "shop", " " }, new[] { "shop", "shop" },
                new object[] { "shop", 2 }, new[] { "shop", "other" }, new[] { "论文", "shop" }, Enumerable.Range(1, 9).Select(i => i.ToString()).ToArray() })
            Require(Refused(() => robots.Set(Item(id, "dirs", invalid))).Contains("项目"), "invalid project selection");
        var item = Item(id, "dirs", dirs, "crew", new[] { "claude" });
        item.Remove("dir");
        var saved = robots.Set(item);
        Require((string)saved["dir"] == "shop" && ((string[])saved["dirs"]).SequenceEqual(dirs), "primary project derived from dirs");
        robots = new Robots(file, hands) { Clock = () => day };
        Require(((string[])Of(robots, id)["dirs"]).SequenceEqual(dirs), "all projects survive restart");
        var edit = Item(id, "name", "夜检", "crew", new[] { "claude" });
        Require(((string[])robots.Set(edit)["dirs"]).SequenceEqual(dirs), "legacy edits preserve other projects");
        robots.RunNow(id);
        var first = stand.Begun.Single();
        Require(new[] { "list_conversations", "read_conversation", "send_to_conversation" }.All(first.Words.Contains), "robot coordination instructions");
        Require(first.Dir == "shop" && first.Words.Contains("覆盖项目：shop、探针、论文") && first.Words.Contains("delegate_task") && first.Words.Contains("dir") && first.Words.Contains("按项目"), "separate project assignments and report");
        Require(robots.DirsOf(first.Terminal).SequenceEqual(dirs) && robots.DirsOf("other") == null, "only the robot terminal has the grant");
        edit["dir"] = "论文";
        Require(((string[])robots.Set(edit)["dirs"]).SequenceEqual(new[] { "论文" }), "changing only dir selects one project");
        Require(robots.DirsOf(first.Terminal).SequenceEqual(dirs), "editing a schedule does not retarget a running job");
        robots.Turned(first.Terminal, "done", "检查完成");
        Require(robots.DirsOf(first.Terminal) == null, "grant expires with the run");
        edit["dir"] = "shop"; edit["dirs"] = dirs;
        robots.Set(edit); edit["dirs"] = new[] { "shop" };
        Require(((string[])robots.Set(edit)["dirs"]).SequenceEqual(new[] { "shop" }), "explicitly reduce the scope without changing dir");
    }

    static void AutoProjects(string folder) {
        string file = Path.Combine(folder, "auto.dat"), id = new string('a', 32);
        var stand = new Stand(); var hands = stand.Hands();
        string[] dirs = { "shop", "探针", "其他" };
        hands.Workspaces = () => dirs;
        hands.ProjectPaths = () => new Dictionary<string, string> { { "探针", @"E:\work\Monitor" } };
        var robots = new Robots(file, hands) { Clock = () => day };
        var item = Item(id, "text", "检查MONITOR", "auto_dir", true, "crew", new[] { "claude" }, "check", "echo test", "keep", true);
        Require(Refused(() => robots.Set(item)).Contains("自动选项目"), "conflicting project selection");
        item.Remove("dir");
        var saved = robots.Set(item);
        Require(saved["auto_dir"].Equals(true) && saved["dir"].Equals("") && ((string[])saved["dirs"]).Length == 0, "automatic schedule has no fixed selection");
        robots = new Robots(file, hands) { Clock = () => day };
        Require(Of(robots, id)["auto_dir"].Equals(true), "automatic schedule survives reload");
        item.Remove("auto_dir");
        Require(robots.Set(item)["auto_dir"].Equals(true), "a legacy edit without either field preserves automatic dispatch");
        string checkedDir = "";
        hands.Precheck = (dir, cmd, token) => { checkedDir = dir; return new Robots.PrecheckResult { Output = "通过" }; };
        robots.RunNow(id);
        var first = stand.Begun.Single();
        Require(checkedDir == "探针" && first.Dir == checkedDir && dirs.All(first.Words.Contains) && first.Words.Contains(@"E:\work\Monitor")
            && first.Words.Contains("create_project") && first.Words.Contains("通过"), "selection, check and prompt agree");
        Require(robots.AutoDirOf(first.Terminal) == "探针", "automatic grant for this run");
        item["text"] = "查看结果";
        item["autonomy"] = "semi";
        robots.Set(item);
        Require(robots.RunAutonomy(first.Terminal) == "auto", "editing a schedule does not change the running grant");
        robots.Turned(first.Terminal, "done", "已完成");
        Require(robots.RunAutonomy(first.Terminal) == null, "finished robot has no authority");
        Require(robots.AutoDirOf(first.Terminal) == null, "automatic grant expires");
        Require(robots.RunSessions().Contains("codex:session-of-" + first.Terminal.Substring(0, 4)), "exclude scheduled sessions from project clues");
        checkedDir = "";
        foreach (string text in new[] { "查看结果", "检查探针和shop", "新建项目" }) {
            item["text"] = text; robots.Set(item);
            Require(Refused(() => robots.RunNow(id)).Contains("选择项目") && checkedDir == "" && stand.Begun.Count == 1,
                "no first-project fallback, even for prechecks: " + text);
        }
        item["text"] = "查看shop结果"; robots.Set(item);
        robots.RunNow(id);
        var next = stand.Begun.Last();
        Require(next.Dir == "shop" && checkedDir == "shop" && next.Session == "", "explicit change and no reuse of a session in another project");
        var tasks = new Delegations(new Delegations.Hands(new ToolPolicy(folder, t => "fake")) {
            AutoDirOf = robots.AutoDirOf, DirsOf = robots.DirsOf, Workspaces = hands.Workspaces, StateOf = hands.StateOf
        });
        hands.Adopt = tasks.Adopt;
        hands.PickFallback = (tool, tried) => "agy";
        robots.Turned(next.Terminal, "failed", "quota exceeded");
        var replacement = stand.Begun.Last();
        Require(robots.RunAutonomy(next.Terminal) == null && robots.RunAutonomy(replacement.Terminal) == "semi", "robot handover moves the original autonomy");
        Require(replacement.Tool == "agy" && !tasks.IsAutoDir(next.Terminal) && tasks.DirsOf(replacement.Terminal).SequenceEqual(dirs),
            "robot handover moves the automatic grant even with no children");
        item["dir"] = "其他";
        Require(!robots.Set(item).ContainsKey("auto_dir") && robots.AutoDirOf(replacement.Terminal) == "shop", "explicit legacy edit affects only future runs");
        robots.Turned(replacement.Terminal, "done", "已完成");
        item.Remove("dir"); item["auto_dir"] = true; item["read"] = true;
        Require(Refused(() => robots.Set(item)).Contains("预检"), "automatic selection cannot bypass read-only check restrictions");
        item["read"] = false; robots.Set(item);
        hands.Precheck = (dir, cmd, token) => { robots.Stop(id); token.ThrowIfCancellationRequested(); return new Robots.PrecheckResult(); };
        robots.RunNow(id);
        Require(Last(robots, id)["state"].Equals("stopped") && stand.Begun.Count == 3, "cancellation before opening");
        dirs = new string[0];
        Require(Refused(() => robots.RunNow(id)).Contains("至少一个项目"), "no project at run time");
    }

    static void Prechecks(string folder) {
        var actual = TerminalAgent.RunPrecheck(folder, "echo %CD% & echo diagnostic 1>&2 & exit /b 7");
        Require(actual.ExitCode == 7 && actual.Output.Contains(folder) && actual.Output.Contains("diagnostic"), "cmd in the project with both output streams");
        actual = TerminalAgent.RunPrecheck(folder, "for /L %i in (1,1,2000) do @echo abcdefghijklmnop");
        Require(actual.ExitCode == 0 && actual.Output.Length == 2000, "long output is drained and bounded");
        Require(Refused(() => TerminalAgent.RunPrecheck(folder, "ping -n 5 127.0.0.1 >nul", timeoutMs: 250)).Contains("超时"), "precheck timeout");
        string id = new string('a', 32), file = Path.Combine(folder, "checked.dat");
        var stand = new Stand(); var hands = stand.Hands();
        var old = Encoding.UTF8.GetBytes("[{\"id\":\"" + id + "\",\"name\":\"晨检\",\"tool\":\"codex\",\"dir\":\"shop\",\"text\":\"检查\",\"kind\":\"daily\",\"time\":\"09:00\"}]");
        File.WriteAllBytes(file, ProtectedData.Protect(old, null, DataProtectionScope.CurrentUser));
        var loaded = new Robots(file, hands).All().Single();
        Require(((string[])loaded["dirs"]).SequenceEqual(new[] { "shop" }), "legacy robots use dir");
        Require(loaded["autonomy"].Equals("auto") && loaded["check"].Equals("") && loaded["failover"].Equals(true), "legacy robots default to auto and failover");
        clock = day;
        var robots = new Robots(file, hands) { Clock = () => clock };
        Require(Refused(() => robots.Set(Item(id, "check", new string('x', 401)))).Contains("预检"), "check length");
        Require(Refused(() => robots.Set(Item(id, "failover", "false"))).Contains("换 AI"), "boolean only");
        Require(Refused(() => robots.Set(Item(id, "autonomy", "other"))).Contains("自治"), "invalid autonomy");
        Require(Refused(() => robots.Set(Item(id, "read", true, "check", "echo bad"))) == "只读自动任务不能设置预检命令", "no precheck for read-only");
        var defaults = robots.Set(Item(id));
        Require(defaults["check"].Equals("") && defaults["failover"].Equals(true) && defaults["autonomy"].Equals("auto"), "compatible defaults");
        robots.Set(Item(id, "check", "git diff", "autonomy", "semi", "failover", false));
        robots.Set(Item(id, "name", "旧客户端改名"));
        Require(Refused(() => robots.Set(Item(id, "read", true))).Contains("只读自动任务"), "inherited check is validated after merging");
        robots = new Robots(file, hands) { Clock = () => clock };
        var saved = Of(robots, id);
        Require(saved["check"].Equals("git diff") && saved["autonomy"].Equals("semi") && saved["failover"].Equals(false), "precheck settings persisted");
        int calls = 0;
        hands.Precheck = (dir, command, ct) => {
            calls++;
            if (dir != "shop" || command != "git diff") throw new Exception("wrong project or check");
            return new Robots.PrecheckResult { ExitCode = calls < 4 ? 1 : 0, Output = "命中内容" };
        };
        Step(robots, day.AddHours(1));
        robots.RunNow(id);
        Require(calls == 2 && stand.Begun.Count == 0 && stand.Said.Count == 0 && Last(robots, id)["state"].Equals("quiet")
            && Last(robots, id)["note"].Equals("预检未命中，未消耗 AI 额度") && Of(robots, id)["state"].Equals("idle"), "scheduled and manual miss consume no AI");
        robots.RunNow(id);
        Require(robots.History(id).Length == 2 && Last(robots, id)["times"].Equals(2), "consecutive misses of the same trigger are combined");
        robots.RunNow(id);
        var opening = stand.Begun.Single();
        Require(opening.Words.Contains("【预检命中输出】\n命中内容") && opening.Words.Contains("半托管") && opening.Words.Contains("【回滚点】"), "matching excerpt and rules");
        Require(robots.Owns(opening.Terminal) && !robots.Owns("outside"), "running without a crew is still owned");
        hands.PickFallback = (tool, tried) => "claude";
        robots.Turned(opening.Terminal, "done", "quota exceeded");
        Require(!robots.Owns(opening.Terminal) && Last(robots, id)["state"].Equals("failed") && stand.Begun.Count == 1, "disabled failover");
        hands.Precheck = (dir, command, ct) => { robots.Step(); robots.Stop(id); return new Robots.PrecheckResult(); };
        robots.RunNow(id);
        Require(Last(robots, id)["state"].Equals("stopped") && stand.Begun.Count == 1, "sweep and stop during precheck");
        hands.Precheck = (dir, command, ct) => { throw new InvalidOperationException("预检超时"); };
        Require(Refused(() => robots.RunNow(id)).Contains("超时") && Last(robots, id)["state"].Equals("failed") && Last(robots, id)["terminal"].Equals("") && stand.Begun.Count == 1, "a timeout is not a match");
        var cleared = robots.Set(Item(id, "check", "", "read", true));
        Require(cleared["check"].Equals("") && cleared["autonomy"].Equals("semi") && cleared["failover"].Equals(false), "only explicit fields are reset");
        var reset = robots.Set(Item(id, "autonomy", "auto", "failover", true));
        Require(reset["autonomy"].Equals("auto") && reset["failover"].Equals(true), "explicit defaults replace previous settings");
        var mixed = Encoding.UTF8.GetBytes("[{\"id\":\"aaaaaaaaaaaaaaaa\",\"autonomy\":\"future\"},{\"id\":\"bad\"},{\"id\":\"bbbbbbbbbbbbbbbb\",\"autonomy\":\"manual\"}]");
        File.WriteAllBytes(file, ProtectedData.Protect(mixed, null, DataProtectionScope.CurrentUser));
        Require(new Robots(file, hands).All().Select(r => (string)r["autonomy"]).SequenceEqual(new[] { "auto", "manual" }), "unknown saved autonomy does not hide later robots");
    }

    static void Failover() {
        string id = new string('b', 32);
        var stand = new Stand(); var hands = stand.Hands();
        var robots = new Robots(null, hands) { Clock = () => day };
        var attempts = new List<string>(); int checksRun = 0;
        hands.Precheck = (dir, check, ct) => { checksRun++; return new Robots.PrecheckResult { Output = "变更摘要" }; };
        hands.PickFallback = (tool, tried) => {
            attempts.Add(tool + ":" + String.Join(",", tried));
            return tool == "codex" ? "claude" : tool == "claude" ? "agy" : "";
        };
        robots.Set(Item(id, "check", "echo ok", "keep", true, "model", "gpt-test", "effort", "high"));
        robots.RunNow(id);
        string first = stand.Begun.Single().Terminal;
        stand.Owing.Add(first);
        robots.Turned(first, "done", "You've hit your usage limit.");
        var second = stand.Begun.Last();
        Require(stand.Closed.Contains(first) && !robots.Owns(first) && robots.Owns(second.Terminal) && second.Tool == "claude" && !second.Read, "quota before pending, new owner");
        Require(second.Words.Contains("git diff") && second.Words.Contains("变更摘要") && second.Words.Contains("全托管") && second.Words.Contains("绑卡")
            && second.Words.Contains("【改动与证据】") && second.Model == "" && second.Effort == "" && second.Session == "", "original work, new tool defaults");
        Require(((string)Last(robots, id)["note"]).Contains("已自动由 Claude Code 接手"), "handover note");
        robots.Closed(first);
        robots.Turned(second.Terminal, "failed", "HTTP 429");
        var third = stand.Begun.Last();
        Require(third.Tool == "agy" && attempts.SequenceEqual(new[] { "codex:codex", "claude:codex,claude" }) && checksRun == 1, "tried tools passed once without rerunning check");
        robots.Turned(third.Terminal, "done", "已完成");
        Require(robots.History(id).Length == 1 && Last(robots, id)["state"].Equals("done") && Last(robots, id)["tool"].Equals("agy")
            && Of(robots, id)["runs"].Equals(1) && !robots.Owns(third.Terminal), "one completed run");
        robots.RunNow(id);
        Require(stand.Begun.Last().Tool == "codex" && stand.Begun.Last().Session == "", "no cross-tool session reuse");
        foreach (string tool in new[] { "codex", "claude", "agy" }) robots.Turned(stand.Begun.Last().Terminal, "failed", "quota exceeded");
        Require(stand.Begun.Count == 6 && Last(robots, id)["state"].Equals("failed") && attempts.Last() == "agy:codex,claude,agy", "no fallback left");
        hands.PickFallback = (tool, tried) => tool;
        robots.RunNow(id); robots.Turned(stand.Begun.Last().Terminal, "failed", "quota exceeded");
        Require(stand.Begun.Count == 7 && Last(robots, id)["state"].Equals("failed"), "a repeated candidate is not retried");

        robots.Set(Item(id, "crew", new[] { "agy" }, "autonomy", "manual"));
        hands.PickFallback = (tool, tried) => "claude";
        var changes = new List<string>();
        hands.Adopt = (from, to, tool) => changes.Add(from + "|" + to);
        robots.RunNow(id);
        first = stand.Begun.Last().Terminal;
        robots.Turned(first, "failed", "quota exceeded");
        second = stand.Begun.Last();
        string parked = Delegations.Absent + second.Terminal;
        Require(changes.SequenceEqual(new[] { first + "|" + parked, parked + "|" + second.Terminal }) && second.Commands
            && second.Words.Contains("等待用户明确指令"), "pending delegations follow the new owner with autonomy intact");
        stand.Refuses = "启动被拒绝"; hands.PickFallback = (tool, tried) => "agy";
        robots.Turned(second.Terminal, "failed", "HTTP 429");
        Require(Last(robots, id)["state"].Equals("failed") && !robots.Owns(second.Terminal) && changes.Last().EndsWith("|" + second.Terminal), "failed start leaves no parked children");
    }

    static void Cancellation(string folder) {
        string id = new string('c', 32);
        var stand = new Stand(); var hands = stand.Hands();
        var robots = new Robots(null, hands) { Clock = () => day };
        hands.Precheck = (dir, command, ct) => TerminalAgent.RunPrecheck(folder, command, ct);
        robots.Set(Item(id, "check", "echo started>started.txt & ping -n 12 127.0.0.1 >nul & echo finished>finished.txt"));
        var running = Task.Run(() => robots.RunNow(id));
        Require(SpinWait.SpinUntil(() => File.Exists(Path.Combine(folder, "started.txt")), 5000), "real precheck started");
        Require(Refused(() => robots.RunNow(id)).Contains("正在执行"), "no simultaneous prechecks");
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        robots.Stop(id);
        Require(running.Wait(4000) && elapsed.ElapsedMilliseconds < 5000 && Last(robots, id)["state"].Equals("stopped")
            && stand.Begun.Count == 0 && !File.Exists(Path.Combine(folder, "finished.txt")), "stop kills cmd and skips the AI");
        robots.Set(Item(id, "check", "", "read", true));
        robots.RunNow(id);
        hands.PickFallback = (tool, tried) => "claude";
        robots.Turned(stand.Begun.Last().Terminal, "failed", "quota exceeded");
        Require(stand.Begun.Count == 2 && stand.Begun.Last().Read, "a read-only handover remains read-only");
        var close = hands.Close;
        hands.PickFallback = (tool, tried) => "agy";
        hands.Close = t => { close(t); robots.Stop(id); };
        robots.Turned(stand.Begun.Last().Terminal, "failed", "quota exceeded");
        Require(stand.Begun.Count == 2 && Last(robots, id)["state"].Equals("stopped") && Last(robots, id)["terminal"].Equals("")
            && Last(robots, id)["note"].Equals("已停止") && Last(robots, id)["tool"].Equals("claude"), "no phantom handover after stop");
        hands.Close = close;
        robots.RunNow(id);
        hands.PickFallback = (tool, tried) => { robots.Stop(id); return "claude"; };
        robots.Turned(stand.Begun.Last().Terminal, "done", "quota exceeded");
        Require(stand.Begun.Count == 3 && Last(robots, id)["state"].Equals("stopped"), "stop while selecting fallback");
        hands.Close = t => { close(t); robots.Stop(id); };
        robots.RunNow(id);
        Require(stand.Begun.Count == 3 && Last(robots, id)["state"].Equals("stopped"), "stop just before first launch");
        hands.Close = close;
        robots.RunNow(id);
        var begin = hands.Begin;
        hands.PickFallback = (tool, tried) => "claude";
        hands.Begin = one => { begin(one); robots.Stop(id); };
        robots.Turned(stand.Begun.Last().Terminal, "failed", "quota exceeded");
        Require(stand.Begun.Last().Token.IsCancellationRequested && stand.Closed.Contains(stand.Begun.Last().Terminal)
            && Last(robots, id)["state"].Equals("stopped") && Of(robots, id)["state"].Equals("idle"), "stop crossing Begin closes the new terminal");
    }

    static void Dependencies() {
        var stand = new Stand(); var hands = stand.Hands();
        var robots = new Robots(null, hands) { Clock = () => day };
        var starts = new List<Delegations.Opening>();
        var tasks = new Delegations(new Delegations.Hands(new ToolPolicy(AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
            StateOf = hands.StateOf, Say = hands.Say, Close = hands.Close, Stop = hands.Stop, CrewOf = robots.CrewOf,
            Begin = one => {
                starts.Add(one);
                if (!stand.States.ContainsKey(one.Parent)) throw new InvalidOperationException("absent parent");
                stand.States[one.Terminal] = "busy";
                return new Delegations.Began { Terminal = one.Terminal };
            }
        });
        hands.Adopt = tasks.Adopt; hands.Pending = tasks.Pending;
        hands.PickFallback = (tool, tried) => "claude";
        string id = new string('d', 32);
        robots.Set(Item(id, "crew", new[] { "agy" })); robots.RunNow(id);
        string parent = stand.Begun.Single().Terminal;
        var a = tasks.Start(parent, "codex", new Dictionary<string, object> { { "task", "A" }, { "tool", "agy" } });
        var b = tasks.Start(parent, "codex", new Dictionary<string, object> { { "task", "B" }, { "tool", "agy" }, { "after", new[] { a["task_id"] } } });
        Require(b["state"].Equals("queued") && starts.Count == 1, "B depends on A");
        var close = hands.Close;
        bool stayedQueued = false;
        hands.Close = t => {
            close(t);
            var first = tasks.Of(starts[0].Terminal);
            string parked = first.Parent;
            tasks.Turned(first.Child, "done", "A 的结果");
            tasks.Sweep();
            stayedQueued = parked.StartsWith(Delegations.Absent) && starts.Count == 1 && tasks.Status(parked, (string)b["task_id"])["state"].Equals("queued");
        };
        robots.Turned(parent, "failed", "HTTP 429");
        string fresh = stand.Begun.Last().Terminal;
        Require(stayedQueued && fresh != parent && starts.Count == 2 && starts[1].Parent == fresh
            && starts[1].Words.Contains("A 的结果") && tasks.Of(starts[1].Terminal).State == "running", "A completes while parked, B starts only under the replacement");
        tasks.Turned(starts[1].Terminal, "done", "B 的结果");
        tasks.Turned(fresh, "done", "接手");
        Require(stand.Said.Last().StartsWith(fresh + "|") && stand.Said.Last().Contains("A 的结果") && stand.Said.Last().Contains("B 的结果"), "both results delivered to new AI");
    }

    static int Main(string[] args) {
        Projects(args[0]); AutoProjects(args[0]); Prechecks(args[0]); Failover(); Cancellation(args[0]); Dependencies();
        string file = Path.Combine(args[0], "robots.dat");
        string a = new string('a', 32), b = new string('b', 32);

        // what is refused
        var stand = new Stand(); var robots = Made(file, stand);
        foreach (var wrong in new[] { new[] { "name", " ", "名称" }, new[] { "text", "", "要做的事" }, new[] { "dir", "", "项目" }, new[] { "tool", "shell", "工具" }, new[] { "kind", "x", "重复方式" }, new[] { "time", "9:00", "09:30" }, new[] { "model", "a b;c", "模型" } })
            Require(Refused(() => robots.Set(Item("a", wrong[0], wrong[1]))).Contains(wrong[2]), "refused with words: " + wrong[0]);
        Require(Refused(() => robots.Set(Item("a", "read", true, "crew", new object[] { "agy" }))).Contains("只读"), "one that only reads commands nobody");
        Require(robots.All().Length == 0, "nothing kept of what was refused");

        // begun at its time, once; its words; its result
        robots.Set(Item("a", "tool", "claude", "crew", new object[] { "codex", "agy" }));
        Step(robots, day.AddMinutes(59)); Require(stand.Begun.Count == 0, "not before its time");
        Step(robots, day.AddMinutes(60)); Step(robots, day.AddMinutes(61));
        Require(stand.Begun.Count == 1, "begun once at its time");
        var first = stand.Begun[0];
        Require(first.Tool == "claude" && first.Dir == "shop" && first.Title == "晨检" && first.Commands && !first.Read && first.Session == "", "begun as it was set");
        Require(first.Words.Contains("检查昨天的提交") && first.Words.Contains("codex（Codex）") && first.Words.Contains("agy（") && first.Words.Contains("delegate_task") && !first.Words.Contains(Robots.Nothing), "told its work and whom it may give work to");
        Require(robots.CrewOf(first.Terminal).Select(s => s.Tool).SequenceEqual(new[] { "codex", "agy" }) && robots.CrewOf("other") == null, "its crew is what it may command");
        Require((string)Of(robots, "a")["state"] == "running", "shown at work");
        stand.States[first.Terminal] = "confirm"; Require((string)Of(robots, "a")["state"] == "confirm", "shown waiting for its owner");
        stand.Owing.Add(first.Terminal); robots.Turned(first.Terminal, "done", "已交给 Codex。");
        Require((string)Of(robots, "a")["state"] != "idle", "not over while what it gave out is at work");
        stand.Owing.Clear(); robots.Turned(first.Terminal, "done", "测试正在运行，完成后汇报。");
        Require(stand.Said.Count == 1 && (string)Of(robots, "a")["state"] != "idle", "a note of progress is no result: sent back once more");
        robots.Turned(first.Terminal, "done", "## 结论：**3 处**需要修改\n\n细节");
        stand.States[first.Terminal] = "idle";
        Require((string)Last(robots, "a")["state"] == "done" && (string)Last(robots, "a")["note"] == "结论：3 处需要修改", "its first line in the list, plain");
        Require(((string)robots.History(a)[0]["result"]).Contains("细节") && (string)robots.History(a)[0]["session"] == "session-of-" + first.Terminal.Substring(0, 4), "its whole answer and its conversation in the history");
        Require(stand.Closed.Count == 0, "left open for an answer");
        Step(robots, clock.AddMinutes(10)); Require(stand.Closed.Count == 0, "still open after ten minutes");

        // the next day: the last result comes along, the old conversation closes
        Step(robots, day.AddDays(1).AddHours(2));
        Require(stand.Begun.Count == 2 && stand.Closed.Contains(first.Terminal) && stand.Begun[1].Words.Contains("上一次执行的结果") && stand.Begun[1].Words.Contains("3 处"), "late by an hour still begins, with the last result");
        // stopped by its owner
        robots.Stop(a); Require(stand.Stopped.Count == 1, "stop goes to its conversation");
        Require(Refused(() => robots.Remove(a)).Contains("先停止") && Refused(() => robots.RunNow(a)).Contains("正在执行"), "one at work is neither removed nor begun again");
        robots.Turned(stand.Begun[1].Terminal, "stopped", ""); Require((string)Last(robots, "a")["state"] == "stopped", "stopped");
        Step(robots, day.AddDays(2).AddHours(15));
        Require(stand.Begun.Count == 2 && (string)Last(robots, "a")["state"] == "skipped" && ((string)Last(robots, "a")["note"]).Contains("错过"), "later than half a day: let pass, and said so");
        Require(Convert.ToInt64(Of(robots, "a")["next"]) == Timing.Ms(day.AddDays(3).AddHours(1).ToUniversalTime()), "and due again at its next time");

        // nothing to tell; one that is still at work when it comes due again; a conversation gone on with
        stand = new Stand(); robots = Made(null, stand);
        robots.Set(Item("b", "kind", "every", "minutes", 5, "quiet", true, "keep", true, "read", true));
        Step(robots, day.AddMinutes(5)); Step(robots, day.AddMinutes(10)); Step(robots, day.AddMinutes(15));
        Require(stand.Begun.Count == 1 && stand.Begun[0].Read && stand.Begun[0].Words.Contains(Robots.Nothing) && stand.Begun[0].Words.Contains("不修改任何文件"), "read only, and may say nothing");
        Require(robots.History(b).Length == 2 && Convert.ToInt32(robots.History(b)[1]["times"]) == 2 && (string)Of(robots, "b")["state"] == "running", "skips while at work, kept as one");
        string quiet = stand.Begun[0].Terminal; robots.Turned(quiet, "done", "`NO_REPLY`\n");
        Require((string)Last(robots, "b")["state"] == "quiet" && stand.Closed.Contains(quiet), "nothing to tell: its conversation closes, so the phone is not told");
        Require(!Robots.IsNothing("NO_REPLY.md 已更新") && !Robots.IsNothing("") && Robots.IsNothing("**NO_REPLY**。"), "only the word itself");
        Step(robots, day.AddMinutes(20)); Require(stand.Begun[1].Session == "session-of-" + quiet.Substring(0, 4), "goes on with its conversation");
        robots.Turned(stand.Begun[1].Terminal, "done", "有一处变化"); stand.States[stand.Begun[1].Terminal] = "idle"; stand.Held = stand.Begun[1].Terminal;
        Step(robots, day.AddMinutes(25)); Require(stand.Begun.Count == 2 && stand.Said.Last().StartsWith(stand.Held) && !stand.Closed.Contains(stand.Held), "told in the terminal that is still open");
        robots.Turned(stand.Held, "failed", "Individual quota reached"); Require((string)Last(robots, "b")["state"] == "failed", "an account run out fails the run");

        // what could not begin; one whose conversation went away; an answer of the owner's keeps the conversation
        stand = new Stand(); robots = Made(null, stand); robots.Set(Item("a", "on", false));
        Step(robots, day.AddDays(1)); Require(stand.Begun.Count == 0, "switched off: not by itself");
        stand.Refuses = "没有空位"; Require(Refused(() => robots.RunNow(a)) == "没有空位" && (string)Last(robots, "a")["note"] == "没有空位", "why it did not begin");
        stand.Refuses = ""; robots.RunNow(a); Require(stand.Begun.Count == 1 && stand.Begun[0].Words.Contains("手动"), "by hand though it is off");
        stand.States.Clear(); Step(robots, day); Require((string)Last(robots, "a")["state"] == "failed", "its conversation gone: failed");
        robots.RunNow(a); string open = stand.Begun[1].Terminal; robots.Turned(open, "done", "好了"); stand.States[open] = "idle";
        Step(robots, clock.AddMinutes(31)); Require(stand.Closed.Contains(open), "left open for half an hour, then closed");
        robots.RunNow(a); open = stand.Begun[2].Terminal; robots.Turned(open, "done", "好了"); stand.States[open] = "idle"; robots.OwnerSpoke(open);
        Step(robots, clock.AddMinutes(31)); robots.RunNow(a); Require(!stand.Closed.Contains(open), "one its owner wrote in stays");

        // no more than three at once; the rest wait their turn
        stand = new Stand(); robots = Made(null, stand);
        foreach (string id in new[] { "a", "b", "c", "d" }) robots.Set(Item(id));
        Step(robots, day.AddHours(1)); Require(stand.Begun.Count == 3, "three at once");
        robots.Turned(stand.Begun[0].Terminal, "done", "好了"); Step(robots, day.AddHours(1).AddMinutes(5)); Require(stand.Begun.Count == 4, "the fourth when one is done");

        // kept on disk, unreadable to others; a run cut by the end of this program is said to be
        stand = new Stand(); robots = Made(file, stand); Require(robots.All().Length == 1 && robots.History(a).Length == 3, "robots and their runs are read anew");
        robots.RunNow(a); string cut = stand.Begun[0].Terminal;
        Require(!File.ReadAllText(file).Contains("检查昨天的提交"), "its words are not kept in the clear");
        var again = new Stand(); again.States[cut] = "idle"; robots = Made(file, again); Step(robots, day);
        Require((string)Last(robots, "a")["state"] == "failed" && ((string)Last(robots, "a")["note"]).Contains("中断"), "cut by a restart");
        robots.Remove(a); Require(again.Closed.Contains(cut) && new Robots(file, again.Hands()).All().Length == 0, "removed for good, with what it left open");
        Console.WriteLine("robots: " + checks + " checks passed");
        return 0;
    }
}
