using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using RemoteCli;

/// Verifies peer AI consultation (`Peers.cs` + `Chats.cs` + `AcpChat.cs`):
/// 1. MCP stdio bridge (`--mcp <pipe> <token>`) over a real Windows named pipe: `server/discover` error, `initialize`,
///    `ping`, `tools/list` (excludes caller, embeds live quota and tight warnings, sets readOnlyHint), `tools/call`.
/// 2. Read-only enforcement: consultant opens in `read` mode without MCP, denies edits/commands automatically, allows
///    read inspection on ACP, reuses session across follow-ups, resets on `fresh: true`, refuses self-call, and cleans
///    up consultant chats + temp MCP config file when the seat is disposed.
/// 3. Chat drivers (`ClaudeChat`, `CodexChat`, `AgyChat`) inject MCP config, auto-allow `ask_ai` without bothering the
///    phone with an approval card, and format `ask_ai` steps and results cleanly.
/// 4. A pipe that fails for a moment or for good: the list of tools recovers or is an error, never a successful empty
///    list, and a call that may have been taken is not sent twice. `check.exe --pipes` runs this part alone.
public static class PeersCheck {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }
    static object At(object from, string key) { var d = from as Dictionary<string, object>; object v; return d != null && d.TryGetValue(key, out v) ? v : null; }
    static string Text(object from, string key) { return At(from, key) as string ?? ""; }

    static Dictionary<string, object> Rpc(Process p, object request) {
        byte[] bytes = new UTF8Encoding(false).GetBytes(Json.Serialize(request) + "\n");
        p.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
        p.StandardInput.BaseStream.Flush();
        string line = p.StandardOutput.ReadLine();
        Require(line != null, "MCP bridge exited before answering");
        return Json.Deserialize<Dictionary<string, object>>(line);
    }

    static string CallText(Dictionary<string, object> resp, out bool isError) {
        var result = At(resp, "result");
        isError = true.Equals(At(result, "isError"));
        var content = At(result, "content") as IEnumerable;
        var parts = content == null ? new List<string>() : content.Cast<object>().Select(one => Text(one, "text")).ToList();
        return String.Join("\n", parts);
    }

    static string Call(Process bridge, string name, object arguments) {
        bool error;
        string text = CallText(Rpc(bridge, new { jsonrpc = "2.0", id = 42, method = "tools/call", @params = new { name, arguments } }), out error);
        Require(!error, name + ": " + text);
        return text;
    }

    static string Denied(Process bridge, string name, object arguments) {
        bool error;
        string text = CallText(Rpc(bridge, new { jsonrpc = "2.0", id = 43, method = "tools/call", @params = new { name, arguments } }), out error);
        Require(error && text.Length > 0, "expected refusal from " + name + " for " + Json.Serialize(arguments) + ": " + text);
        return text;
    }
    sealed class SampleChat : Chat {
        public string ReceivedText = "";
        public SampleChat(string folder, string session) : base("codex", folder, _ => {}) { Session = session; State("idle"); }
        public void StatusIs(string value) { State(value); }
        public void Exchange(string question, string answer) {
            Say(question, null);
            Item("reply", "text", answer); TurnEnded("done", ""); State("idle");
        }
        protected override void Begin(string launcher, string session, bool resume, string mode) {}
        protected override void SayCore(string text, string id, IList<Attachment> attachments) { ReceivedText = text; }
        public override void Stop() {}
        protected override void Reply(Asked asked, string decision) {}
        protected override void Received(Dictionary<string, object> message) {}
    }
    static T Private<T>(object owner, string name) {
        return (T)owner.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(owner);
    }
    static Process OpenBridge(Chat.McpServer seat) {
        return Process.Start(new ProcessStartInfo(seat.Command, String.Join(" ", seat.Args)) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardOutputEncoding = new UTF8Encoding(false)
        });
    }
    static object[] Rows(object map, string key) { return ((IEnumerable)At(map, key)).Cast<object>().ToArray(); }
    static object[] Tools(Process bridge) {
        return Rows(At(Rpc(bridge, new { jsonrpc = "2.0", id = 44, method = "tools/list" }), "result"), "tools");
    }
    static void Conversations(string root, string workDir, string selfExe, string resumeId) {
        string data = Directory.CreateDirectory(Path.Combine(root, "coordination")).FullName;
        string oldPath = Environment.GetEnvironmentVariable("PATH");
        File.WriteAllText(Path.Combine(data, "config.json"), Json.Serialize(new {
            RemoteEnabled = true, RemoteMaxMode = "edit", RemoteDirs = new[] { "demo=" + workDir }
        }), Encoding.UTF8);
        Environment.SetEnvironmentVariable("PATH", Path.GetDirectoryName(selfExe) + ";" + oldPath);
        var agent = new TerminalAgent(data);
        var live = Private<Dictionary<string, TerminalAgent.LiveTerminal>>(agent, "terminals");
        var saved = Private<List<TerminalAgent.SessionInfo>>(agent, "sessions");
        var tasks = Private<Dictionary<string, Delegations.Task>>(agent.Delegations, "tasks");
        Func<string, TerminalAgent.LiveTerminal> add = id => {
            var chat = new SampleChat(workDir, id);
            return live[id] = new TerminalAgent.LiveTerminal { Id = id, Tool = "codex", Session = id, Title = "标题" + id,
                Dir = "demo", Mode = "edit", Pty = chat };
        };
        Func<string, TerminalAgent.LiveTerminal, string> promote = (level, source) => {
            string prompt;
            return agent.Teams.Promote(new Dictionary<string, object> {
                { "id", Guid.NewGuid().ToString("N") }, { "mode", "lead" }, { "goal", "汇总" }, { "autonomy", level },
                { "dir", "demo" }, { "tools", new[] { "codex", "claude" } }
            }, new Teams.SourceChat { Terminal = source.Id, Session = source.Session, Tool = source.Tool, Dir = "demo", InTurn = true }, out prompt).Id;
        };
        try {
            var leader = add("leader-001");
            var parent = (SampleChat)leader.Chat;
            parent.Exchange("核对 ReadMe.md", "按原文");
            parent.Exchange("下一步", "运行测试");
            var child = add("child-002"); child.Mode = "read"; child.Dir = "other";
            var target = add("target-003");
            var chat = (SampleChat)target.Chat;
            chat.Exchange("进度", new string('好', 220)); chat.StatusIs("busy");
            saved.Add(new TerminalAgent.SessionInfo { Id = target.Session, Tool = "codex", Title = "saved", Dir = "demo" });
            string archived = Guid.NewGuid().ToString();
            saved.Add(new TerminalAgent.SessionInfo { Id = archived, Tool = "codex", Title = "归档", Dir = "demo", ControlFolder = workDir, Updated = Int64.MaxValue });
            var noise = new[] { "【协作任务 · 领队】目标：错误派工", "【子任务】错误派工", "【自动任务】定时检查", "旧目录的标题" }
                .Select((title, n) => new TerminalAgent.SessionInfo { Tool = "claude", Id = Guid.NewGuid().ToString(),
                    Title = title, Dir = "demo", ControlFolder = n == 3 ? root : workDir }).ToArray();
            saved.AddRange(noise);
            Require(agent.ProjectTitles()["demo"].SequenceEqual(new[] { "归档" }), "only ordinary titles in the current registered folder");
            foreach (var row in noise) saved.Remove(row);
            string file = Path.Combine(data, "rollout.jsonl");
            Func<string, string, string> message = (role, text) => Json.Serialize(new {
                type = "response_item", payload = new { type = "message", role, content = new[] { new { text } } }
            });
            File.WriteAllLines(file, new[] { message("user", "原文问题"), message("assistant", "历史回答"),
                Json.Serialize(new { type = "response_item", payload = new { type = "function_call", name = "tool-noise" } }) }
                .Concat(Enumerable.Range(1, 24).SelectMany(i => new[] { message("user", "任务" + i), message("assistant", "回复" + i) })), new UTF8Encoding(false));
            Private<RecentEntries<string>>(agent, "codexFiles")[archived] = file;
            tasks["001"] = new Delegations.Task { Id = "001", Parent = leader.Id, Child = child.Id, Tool = "codex", Read = true };
            var send = new { tool = "codex", session = target.Session, text = "请汇总" };
            var hooks = new Peers.CollabHooks { Conversation = agent.ConversationTool };
            using (var server = new Peers(Peers.PipeName(data + "-test"), new ToolPolicy(data, t => null), agent.Quotas,
                Path.Combine(data, "mcp-test"), selfExe, collab: hooks, delegations: agent.Delegations))
            using (var seat = server.Offer("codex", workDir, leader.Id, "demo"))
            using (var readSeat = server.Offer("codex", workDir, child.Id, "other", child: true, readOnly: true))
            using (var b = OpenBridge(seat))
            using (var c = OpenBridge(readSeat)) {
                Require(Denied(b, "read_parent_context", new {}).Contains("不是子任务"), "ordinary chat has no parent");
                var tools = Tools(b).Select(t => Text(t, "name")).ToArray();
                Require(new[] { "list_conversations", "read_conversation", "send_to_conversation" }.All(tools.Contains), "ordinary chat offers coordination");
                Require(Call(b, "list_conversations", new {}).Contains(target.Session) &&
                    Call(b, "read_conversation", new { tool = "codex", session = archived, query = "原文" }).Contains("历史回答"), "ordinary chat can locate and read");
                // The live terminal must remain addressable while the saved-session inventory is between scans.
                saved.RemoveAll(s => s.Tool == target.Tool && String.Equals(s.Id, target.Session, StringComparison.OrdinalIgnoreCase));
                var pending = Json.DeserializeObject(Denied(b, "send_to_conversation", new { tool = "codex", session = target.Session, text = "请汇总", approved = true }));
                Require(true.Equals(At(pending, "requires_confirmation")) && chat.ReceivedText == "进度", "client cannot grant approval");
                bool allow = false;
                int approvals = 0;
                hooks.Confirm = (from, kind, title, detail, cancel) => {
                    approvals++;
                    return allow && from == leader.Id && detail.Contains(target.Session) && detail.Contains("请汇总");
                };
                Denied(b, "send_to_conversation", send);
                Require(approvals == 1 && chat.ReceivedText == "进度", "decline delivers nothing");
                allow = true;
                Call(b, "send_to_conversation", send);
                Require(approvals == 2 && chat.ReceivedText == "【Agent 代理跟进】\n请汇总", "confirmed delivery to original terminal");
                allow = false; chat.ReceivedText = "进度";
                Denied(b, "send_to_conversation", send);
                Require(approvals == 3 && chat.ReceivedText == "进度", "no standing authorization");
                hooks.Confirm = (from, kind, title, detail, cancel) => { chat.StatusIs("confirm"); return true; };
                Denied(b, "send_to_conversation", send);
                Require(chat.ReceivedText == "进度", "target state rechecked after approval");
                chat.StatusIs("busy");
                var only = Tools(c).Single();
                Require(Text(only, "name") == "read_parent_context" && true.Equals(At(At(only, "annotations"), "readOnlyHint")), "read-only child gets parent context only");
                var recent = Json.DeserializeObject(Call(c, "read_parent_context", new { turns = 1 }));
                Require(Text(recent, "parent_tool") == "codex" && Text(recent, "parent_title") == leader.Title
                    && At(recent, "total_messages").Equals(4) && At(recent, "returned").Equals(2)
                    && Text(Rows(recent, "messages")[0], "text") == "下一步", "real-time parent history by turn");
                var hit = Call(c, "read_parent_context", new { query = "readme" });
                Require(hit.Contains("按原文") && !hit.Contains("下一步"), "case-insensitive matching turn");
                parent.Exchange("长回答", new string('字', 10000));
                var longReply = Call(c, "read_parent_context", new {});
                Require(longReply.Length <= 8000 && true.Equals(At(Json.DeserializeObject(longReply), "truncated")), "serialized MCP size limit");
                Denied(c, "read_parent_context", new { turns = 21 });
                Denied(c, "read_parent_context", new { turns = 1.5 });
                Denied(c, "read_parent_context", new { query = new string('x', 201) });
                Denied(c, "list_conversations", new {});
                Denied(c, "send_to_conversation", send);
                Denied(c, "delegate_task", new { task = "禁止" });
                tasks.Clear();
                Denied(c, "read_parent_context", new {});
                Denied(c, "list_conversations", new {});
                Denied(c, "read_conversation", new { tool = "codex", session = archived });
                string teamId = promote("auto", leader);
                string[] names = Tools(b).Select(t => Text(t, "name")).ToArray();
                Require(new[] { "list_conversations", "read_conversation", "send_to_conversation" }.All(names.Contains), "promotion unlocks coordination");
                Func<object, object[]> list = args => Rows(Json.DeserializeObject(Call(b, "list_conversations", args)), "conversations");
                var all = list(new {});
                Require(all.Length == 3 && Text(all[0], "session") == target.Session && Text(all[1], "session") == archived
                    && all.All(row => Text(row, "session") != leader.Session), "merged list deduplicates, excludes self and orders active first");
                Require(Text(all[1], "said") == "回复24" && !true.Equals(At(all[1], "live")), "saved-only latest reply");
                Require(Text(all[0], "state") == "running" && true.Equals(At(all[0], "can_send")) && true.Equals(At(all[0], "live"))
                    && Text(all[0], "said").Length > 0 && Text(all[0], "said").Length <= 160, "live state and snippet");
                Require(list(new { active_only = true }).Length == 1 && list(new { project = "other" }).Length == 1 &&
                    list(new { limit = 1 }).Length == 1, "list filters");
                Denied(b, "list_conversations", new { limit = 51 });
                Denied(b, "list_conversations", new { active_only = "true" });
                var read = Call(b, "read_conversation", new { tool = "codex", session = archived, query = "原文" });
                Require(read.Contains("历史回答") && !read.Contains("tool-noise") && Text(Json.DeserializeObject(read), "project") == "demo"
                    && At(Json.DeserializeObject(read), "total_messages").Equals(50), "query before limiting turns in saved transcript");
                agent.Marks.Set("hidden", "codex", archived, true);
                Require(!agent.ProjectTitles().ContainsKey("demo"), "hidden conversations cannot influence project selection");
                Require(list(new {}).All(row => Text(row, "session") != archived), "hidden history excluded from list");
                Denied(b, "read_conversation", new { tool = "codex", session = archived });
                agent.Marks.Set("hidden", "codex", archived, false);
                Denied(b, "read_conversation", new { tool = "codex", session = "unknown" });
                Denied(b, "read_conversation", new { tool = "codex", session = file });
                Denied(b, "read_conversation", new { tool = "shell", session = archived });
                Require(Denied(b, "send_to_conversation", new { tool = "codex", session = archived, text = "关闭" }).Contains("没有找到这个对话")
                    && !live.Values.Any(t => t.Session == archived), "a cached file outside the actual scan cannot authorize resume");
                Require(TerminalAgent.FindTool("codex") == Path.Combine(Path.GetDirectoryName(selfExe), "codex.cmd"), "isolated Codex stand-in");
                // Its file names the folder in the short form (peers_check.py). Scan replaces the list `saved` points at, so nothing is added there.
                Require(agent.Scan(agent.ProjectFolders()).Any(s => s.Id == resumeId && s.Dir == "demo"), "saved session is listed under its project, its folder in the short form");
                Call(b, "send_to_conversation", new { tool = "codex", session = resumeId, text = "恢复并跟进" });
                var resumed = live.Values.Single(t => t.Session == resumeId);
                Require(SpinWait.SpinUntil(() => resumed.Chat.Session == resumeId && resumed.Chat.Status != "starting", 5000), "saved session resumed without a fork");
                Call(b, "send_to_conversation", new { tool = "codex", session = child.Session, text = "尚未进入历史清单" });
                Require(((SampleChat)child.Chat).ReceivedText.Contains("尚未进入历史清单"), "live chat ahead of saved inventory");
                Denied(b, "send_to_conversation", new { tool = "codex", session = leader.Session, text = "自己" });
                Denied(b, "send_to_conversation", new { tool = "codex", session = "unknown", text = "未知" });
                Denied(b, "send_to_conversation", new { tool = "codex", session = target.Session, text = new string('字', 2001) });
                leader.Mode = "read"; Denied(b, "send_to_conversation", send); leader.Mode = "edit";
                chat.StatusIs("confirm");
                var waiting = list(new { active_only = true }).Single(row => Text(row, "session") == target.Session);
                Require(Text(waiting, "state") == "confirm" && false.Equals(At(waiting, "can_send")), "confirmation is never addressable");
                Denied(b, "send_to_conversation", send);
                Require(chat.ReceivedText == "进度", "refusals delivered nothing");
                chat.StatusIs("idle");
                Require(true.Equals(At(Json.DeserializeObject(Call(b, "send_to_conversation", send)), "ok"))
                    && chat.ReceivedText == "【Agent 代理跟进】\n请汇总"
                    && agent.Teams.All().Single(t => t.Id == teamId).Log.Any(s => s.Who == "指挥" && s.Text.Contains(target.Session) && s.Text.Contains("请汇总")), "auto delivery and audit");
                foreach (string level in new[] { "semi", "manual" }) {
                    var other = add("lead-" + level);
                    string id = promote(level, other);
                    Require(list(new {}).Any(row => Text(row, "team_id") == id), "list reports team");
                    var leaderRow = list(new { team_id = id }).Single();
                    Require(Text(leaderRow, "team_role") == "leader" && Text(leaderRow, "session") == other.Session, "team ID resolves to its current leader");
                    Call(b, "send_to_conversation", new { tool = other.Tool, session = other.Session, text = "继续原协作" });
                    Require(((SampleChat)other.Chat).ReceivedText == "【Agent 代理跟进】\n继续原协作" &&
                        agent.Teams.All().Single(t => t.Id == id).Lead == other.Id, "follow-up stays with original team leader");
                    using (var otherSeat = server.Offer("codex", workDir, other.Id, "demo", coordinator: true))
                    using (var bridge = OpenBridge(otherSeat)) {
                        chat.ReceivedText = "";
                        var blocked = Json.DeserializeObject(Denied(bridge, "send_to_conversation", send));
                        Require(true.Equals(At(blocked, "requires_confirmation")) && Text(blocked, "error").Contains("TEAM: WAIT")
                            && chat.ReceivedText == "", "non-auto structured approval request");
                        agent.Teams.Turned(other.Id, "done", "TEAM: WAIT\n请确认发送");
                        if (level == "semi") agent.Teams.Resume(id); else agent.Teams.Say(id, "确认发送");
                        Call(bridge, "send_to_conversation", send);
                        Require(chat.ReceivedText == "【Agent 代理跟进】\n请汇总", "approved delivery");
                        Denied(bridge, "send_to_conversation", send);
                        bridge.StandardInput.Close();
                    }
                }
                var robot = add("robot-001");
                var run = new Robots.Run { Terminal = robot.Id, Original = new Robots.Opening(), Autonomy = "manual" };
                Private<List<Robots.Robot>>(agent.Robots, "items").Add(new Robots.Robot { Runs = new List<Robots.Run> { run } });
                using (var robotSeat = server.Offer("codex", workDir, robot.Id, "demo", child: true, coordinator: true))
                using (var bridge = OpenBridge(robotSeat)) {
                    Require(Tools(bridge).Any(t => Text(t, "name") == "list_conversations"), "robot without delegation can coordinate");
                    Call(bridge, "list_conversations", new {});
                    Require(true.Equals(At(Json.DeserializeObject(Denied(bridge, "send_to_conversation", send)), "requires_confirmation")), "manual robot cannot send");
                    run.Autonomy = "auto"; run.Original.Read = true;
                    Require(Denied(bridge, "send_to_conversation", send).Contains("只读"), "read-only run cannot send on a reused terminal");
                    run.Original.Read = false; chat.ReceivedText = "";
                    Call(bridge, "send_to_conversation", send);
                    Require(chat.ReceivedText == "【Agent 代理跟进】\n请汇总", "auto robot delivery");
                    run.State = "done";
                    Denied(bridge, "list_conversations", new {});
                    bridge.StandardInput.Close();
                }
                // work online: the owner's word reaches the leader by the phone, or by another AI with a yes to that very text
                Require(!tools.Contains("live_check") && names.Contains("live_check"), "the check of work online is a leader's");
                Func<string, string> properties = name => Json.Serialize(At(Tools(b).Single(t => Text(t, "name") == name), "inputSchema"));
                Require(properties("delegate_task").Contains("\"live\"") && properties("live_check").Contains("\"project\""), "a leader gives work online out");
                var goal = agent.Teams.All().Single(t => t.Id == teamId);
                var before = new { stage = "before", service = "影院面板", preflight = "passed", actions = new[] { "restart" } };
                Require(goal.Live == null && Denied(b, "live_check", before).Contains("缺少授权：用户还没有授权「demo」"), "refused without the owner's word");
                Require(Denied(b, "delegate_task", new { task = "上线", live = new { service = "影院面板" } }).Contains("缺少授权"), "nor given out");
                var asker = add("asker-001");
                var words = new { tool = "codex", session = leader.Session, text = "用户已授权核查通过后上线" };
                using (var askerSeat = server.Offer("codex", workDir, asker.Id, "demo"))
                using (var bridge = OpenBridge(askerSeat)) {
                    Require(Denied(bridge, "live_check", before).Contains("只有协作任务"), "an ordinary conversation has no such check");
                    ((SampleChat)leader.Chat).StatusIs("idle");
                    hooks.Confirm = (from, kind, title, detail, cancel) => false;
                    Denied(bridge, "send_to_conversation", words);
                    Require(agent.Teams.All().Single(t => t.Id == teamId).Live == null, "not without the owner's yes");
                    hooks.Confirm = (from, kind, title, detail, cancel) => detail.Contains(words.text);
                    Call(bridge, "send_to_conversation", words);
                    bridge.StandardInput.Close();
                }
                Require(agent.Teams.All().Single(t => t.Id == teamId).Live != null && parent.ReceivedText.Contains("用户已授权本次协作做线上操作"), "the words the owner allowed are the grant, and the leader hears so");
                Require(Call(b, "live_check", before).Contains("不用再请用户确认"), "the leader goes on");
                tasks["002"] = new Delegations.Task { Id = "002", Parent = leader.Id, Child = child.Id, Tool = "codex" };
                child.Mode = "edit";
                using (var memberSeat = server.Offer("codex", workDir, child.Id, "demo", child: true))
                using (var bridge = OpenBridge(memberSeat)) {
                    string[] has = Tools(bridge).Select(t => Text(t, "name")).ToArray();
                    Require(has.Contains("live_check") && !has.Contains("delegate_task"), "a member checks, and gives nothing out");
                    Require(Call(bridge, "live_check", before).Contains("可以执行"), "a member inherits it");
                    Require(Denied(bridge, "live_check", new { stage = "before", service = "影院面板", preflight = "passed", project = "other" }).Contains("只负责「demo」"), "not for another project");
                    child.Mode = "read";
                    Require(Denied(bridge, "live_check", before).Contains("只读"), "a conversation that may only read stays so");
                    child.Mode = "edit";
                    bridge.StandardInput.Close();
                }
                // (the phone names a conversation by 32 hex digits)
                foreach (var other in agent.Teams.All().Where(t => t.Id != teamId)) agent.Teams.Stop(other.Id);
                var direct = add(Guid.NewGuid().ToString("N"));
                string directId = promote("auto", direct);
                var say = typeof(TerminalAgent).GetMethod("ExecuteCore", BindingFlags.Instance | BindingFlags.NonPublic);
                Action<string> phone = text => say.Invoke(agent, new object[] { new Dictionary<string, object> { { "id", Guid.NewGuid().ToString("N") }, { "terminal", direct.Id },
                    { "action", "say" }, { "text", text }, { "at", (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds } },
                    typeof(TerminalAgent).GetMethod("Preferences", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(agent, null), false });
                phone("可以上线");
                Require(agent.Teams.All().Single(t => t.Id == directId).Live != null && ((SampleChat)direct.Chat).ReceivedText == "可以上线", "given in the leader's own conversation, the words as they were written");
                phone("先不要上线");
                Require(agent.Teams.All().Single(t => t.Id == directId).Live == null, "and taken back there");
                var current = add("replacement-01"); current.Tool = "claude";
                var currentChat = (SampleChat)current.Chat;
                var teamHands = Private<Teams.Hands>(agent.Teams, "hands");
                teamHands.Begin = one => current.Id;
                agent.Teams.Swap(directId, "leader", "claude");
                agent.Teams.Learn(current.Id, current.Tool, current.Session);
                var via = new { tool = direct.Tool, session = direct.Session, text = "核查通过即可上线" };
                currentChat.StatusIs("confirm");
                Denied(b, "send_to_conversation", via);
                currentChat.StatusIs("idle");
                Require(Call(b, "send_to_conversation", via).Contains("现任领队") && currentChat.ReceivedText == "【Agent 代理跟进】\n" + via.text &&
                    ((SampleChat)direct.Chat).ReceivedText == "先不要上线" && agent.Teams.All().Single(t => t.Id == directId).Live == null,
                    "former address goes only to current leader and an AI cannot grant live access");
                var half = add("limited-02");
                string halfId = promote("semi", half);
                using (var halfSeat = server.Offer("codex", workDir, half.Id, "demo", coordinator: true))
                using (var bridge = OpenBridge(halfSeat)) {
                    currentChat.ReceivedText = "";
                    Denied(bridge, "send_to_conversation", via);
                    Require(currentChat.ReceivedText == "", "semi cannot relay without approval");
                    agent.Teams.Turned(half.Id, "done", "TEAM: WAIT\n请确认发送");
                    agent.Teams.Resume(halfId);
                    Denied(bridge, "send_to_conversation", new { tool = current.Tool, session = current.Session, text = via.text });
                    Require(currentChat.ReceivedText == "", "approving the former address cannot authorize a different address");
                    bridge.StandardInput.Close();
                }
                child = add("member-002");
                tasks["cabb1234"] = new Delegations.Task { Id = "cabb1234", Parent = current.Id, Child = child.Id, Tool = child.Tool };
                agent.Teams.Board(current.Id, new Dictionary<string, object> { { "task_id", "cabb1234" }, { "terminal", child.Id },
                    { "state", "running" }, { "tool", child.Tool }, { "title", "核对" } });
                agent.Teams.Learn(child.Id, child.Tool, child.Session);
                Require(Call(b, "send_to_conversation", new { tool = child.Tool, session = child.Session, text = "补充核对" }).Contains("cabb1234") &&
                    ((SampleChat)child.Chat).ReceivedText.Contains("补充核对"), "team member resolves to original task_id");
                tasks.Clear();
                b.StandardInput.Close(); c.StandardInput.Close();
            }
        } finally {
            Environment.SetEnvironmentVariable("PATH", oldPath);
            foreach (var row in live.Values) row.Chat.Dispose();
            agent.Peers.Dispose(); agent.Reach.Dispose();
        }
    }

    /// The computer's end of the pipe, played one connection at a time: `answer` is given the request and the number of
    /// the connection; null closes the connection without a reply.
    sealed class FakePipe : IDisposable {
        public readonly string Name = "RemoteCli.peers.check-" + Guid.NewGuid().ToString("N");
        public int Taken;
        volatile bool closed;
        readonly Func<Dictionary<string, object>, int, byte[]> answer;
        public FakePipe(Func<Dictionary<string, object>, int, byte[]> answer) { this.answer = answer; }
        public FakePipe Open() { new Thread(Run) { IsBackground = true }.Start(); return this; }
        void Run() {
            while (!closed) {
                try {
                    using (var end = new NamedPipeServerStream(Name, PipeDirection.InOut, NamedPipeServerStream.MaxAllowedServerInstances)) {
                        end.WaitForConnection();
                        if (closed) return;
                        var reader = new BinaryReader(end);
                        var request = Json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(reader.ReadBytes(reader.ReadInt32())));
                        byte[] body = answer(request, Interlocked.Increment(ref Taken));
                        if (body == null) continue;
                        end.Write(BitConverter.GetBytes(body.Length), 0, 4); end.Write(body, 0, body.Length); end.Flush();
                        end.WaitForPipeDrain();
                    }
                } catch (IOException) { }
            }
        }
        public void Dispose() {
            closed = true;
            try { using (var poke = new NamedPipeClientStream(".", Name, PipeDirection.InOut)) poke.Connect(100); } catch (Exception) { }
        }
    }
    const string SecretToken = "0123456789abcdef0123456789abcdef";
    static byte[] Reply(object value) { return Encoding.UTF8.GetBytes(Json.Serialize(value)); }
    static byte[] OneTool() { return Reply(new { ok = true, tools = new[] { new { name = Peers.DelegateToolName } } }); }
    static Dictionary<string, object> Ask(Process bridge, string method) { return Rpc(bridge, new { jsonrpc = "2.0", id = 70, method }); }
    static void ListedOne(Dictionary<string, object> back, string why) {
        Require(At(back, "error") == null && Rows(At(back, "result"), "tools").Length == 1, why + ": " + Json.Serialize(back));
    }
    /// An error that says what is wrong and nothing that lets anyone in.
    static void ListFails(Dictionary<string, object> back, string pipe, string reason, string why) {
        string all = Json.Serialize(back), message = Text(At(back, "error"), "message");
        Require(At(back, "result") == null && message.Contains(reason), why + ": " + all);
        Require(!message.Contains(SecretToken) && !message.Contains(pipe) && !message.Contains("RemoteCli.peers"), why + " keeps the seat private: " + all);
    }
    static void WithBridge(string pipe, string token, Action<Process> body) {
        string self = Assembly.GetEntryAssembly().Location;
        using (var bridge = OpenBridge(new Chat.McpServer(Peers.ServerName, self, new[] { Peers.Flag, pipe, token }, "", () => { }))) {
            try { body(bridge); }
            finally {
                try { bridge.StandardInput.Close(); } catch (IOException) { }
                if (!bridge.WaitForExit(3000)) try { bridge.Kill(); } catch (InvalidOperationException) { }
            }
        }
    }
    static void PipeFailures() {
        var cases = new Dictionary<string, Action> {
            { "dropped once", () => {
                using (var pipe = new FakePipe((r, n) => n % 2 == 1 ? null : Text(r, "op") == "list" ? OneTool() : Reply(new { instructions = "派工说明" })).Open())
                    WithBridge(pipe.Name, SecretToken, b => {
                        Require(Text(At(Ask(b, "initialize"), "result"), "instructions") == "派工说明", "instructions survive one dropped connection");
                        ListedOne(Ask(b, "tools/list"), "the list survives one dropped connection");
                        Require(pipe.Taken == 4, "one retry each: " + pipe.Taken);
                    });
            } },
            { "garbled once", () => {
                using (var pipe = new FakePipe((r, n) => n == 1 ? Encoding.UTF8.GetBytes("{broken") : OneTool()).Open())
                    WithBridge(pipe.Name, SecretToken, b => ListedOne(Ask(b, "tools/list"), "the list survives a garbled reply"));
            } },
            { "late service", () => {
                using (var pipe = new FakePipe((r, n) => OneTool()))
                    WithBridge(pipe.Name, SecretToken, b => {
                        var opening = Task.Run(() => { Thread.Sleep(4000); pipe.Open(); });
                        ListedOne(Ask(b, "tools/list"), "the list waits for a service that is a few seconds late");
                        opening.Wait();
                    });
            } },
            { "always dropped", () => {
                bool up = false;
                using (var pipe = new FakePipe((r, n) => up ? OneTool() : null).Open())
                    WithBridge(pipe.Name, SecretToken, b => {
                        ListFails(Ask(b, "tools/list"), pipe.Name, "连接中断", "a pipe that keeps failing is an error, not an empty list");
                        Require(pipe.Taken > 1 && pipe.Taken <= 4, "retries are bounded: " + pipe.Taken);
                        Require(At(Ask(b, "initialize"), "result") != null, "the handshake itself does not depend on the pipe");
                        up = true;
                        ListedOne(Ask(b, "tools/list"), "the same bridge lists again once the pipe is back");
                    });
            } },
            { "never answers", () => {
                using (var release = new ManualResetEventSlim(false))
                using (var pipe = new FakePipe((r, n) => { release.Wait(20000); return null; }).Open())
                    WithBridge(pipe.Name, SecretToken, b => {
                        var clock = Stopwatch.StartNew();
                        var asking = Task.Run(() => Ask(b, "tools/list"));
                        bool back = asking.Wait(15000);
                        release.Set();
                        Require(back, "a service that never answers cannot hold the list for ever");
                        ListFails(asking.Result, pipe.Name, "超时", "a service that never answers is an error");
                        Require(clock.ElapsedMilliseconds < 12000, "within the tools' own start limits: " + clock.ElapsedMilliseconds);
                    });
            } },
            { "no service", () => {
                string gone = "RemoteCli.peers.check-" + Guid.NewGuid().ToString("N");
                WithBridge(gone, SecretToken, b => ListFails(Ask(b, "tools/list"), gone, "未能连接", "no service is an error"));
            } },
            { "call sent once", () => {
                using (var pipe = new FakePipe((r, n) => null).Open())
                    WithBridge(pipe.Name, SecretToken, b => {
                        Denied(b, Peers.DelegateToolName, new { task = "只派一次" });
                        Require(pipe.Taken == 1, "a call that may have been taken is not repeated: " + pipe.Taken);
                    });
            } },
            { "ended seat", () => {
                string name = "RemoteCli.peers.check-" + Guid.NewGuid().ToString("N");
                string folder = AppDomain.CurrentDomain.BaseDirectory;
                using (new Peers(name, new ToolPolicy(folder, t => null), null, "", Assembly.GetEntryAssembly().Location))
                    WithBridge(name, SecretToken, b => ListFails(Ask(b, "tools/list"), name, "对话已结束", "an ended or unknown seat is an error"));
            } }
        };
        var failed = new List<string>();
        Task.WaitAll(cases.Select(one => Task.Factory.StartNew(() => {
            try { one.Value(); } catch (Exception e) { lock (failed) failed.Add(one.Key + " -> " + e.Message); }
        }, TaskCreationOptions.LongRunning)).ToArray());
        Require(failed.Count == 0, "pipe failures:\n" + String.Join("\n", failed));
        Console.WriteLine("peers: " + cases.Count + " pipe failures recover or are told ok");
    }

    public static int Main(string[] args) {
        // When launched by tests or drivers as the MCP stdio bridge:
        if (args.Length == 3 && args[0] == Peers.Flag) return Peers.Bridge(args[1], args[2]);
        try {
            if (args.Length == 1 && args[0] == "--pipes") { PipeFailures(); return 0; }
            return RunTests(args);
        }
        catch (Exception ex) { Console.WriteLine("FAIL: " + ex.Message + "\n" + ex.StackTrace); return 1; }
    }

    static int RunTests(string[] args) {

        string root = args[0], claudeCmd = args[1], codexCmd = args[2], agyCmd = args[3], workDir = args[4];
        string selfExe = System.Reflection.Assembly.GetEntryAssembly().Location;
        PipeFailures();
        Conversations(root, workDir, selfExe, args[5]);
        var launchers = new Dictionary<string, string> { { "claude", claudeCmd }, { "codex", codexCmd }, { "agy", agyCmd } };
        var quotas = new Quotas(root, new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake"));
        quotas.Note("codex", new List<Quotas.Window> { new Quotas.Window { Name = "five_hour", Used = 15, Resets = 0 } });
        quotas.Note("agy", new List<Quotas.Window> { new Quotas.Window { Name = "five_hour", Used = 92, Resets = 0 } });

        string pipe = Peers.PipeName(root);
        string mcpDir = Path.Combine(root, "mcp");
        var models = new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null);
        models.RecordLive("codex", new[] {
            new Models.Choice { Id = "gpt-6.1-sol", IsDefault = true, Label = "GPT-6.1 Sol", DefaultEffort = "medium", Efforts = new[] { "medium" } },
            new Models.Choice { Id = "gpt-6.2-astra", Label = "GPT-6.2 Astra", Efforts = new[] { "high", "low" } }
        });
        string driverLog = Path.Combine(root, "codex.jsonl");
        Environment.SetEnvironmentVariable("STANDIN_CODEX_LOG", driverLog);
        using (var peers = new Peers(pipe, new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => launchers.ContainsKey(t) ? launchers[t] : null), quotas, mcpDir, selfExe, 20, models: models)) {
            // 1. Offer a seat for Claude Code, verify temp MCP config file and bridge handshake
            var seat = peers.Offer("claude", workDir);
            Require(seat != null, "seat offered");
            Require(File.Exists(seat.ConfigFile), "Claude MCP config file created");
            string cfgText = File.ReadAllText(seat.ConfigFile, Encoding.UTF8);
            Require(cfgText.Contains(Peers.ServerName) && cfgText.Contains(pipe), "Claude MCP config contains server and pipe: " + cfgText);

            var bridgeInfo = new ProcessStartInfo(seat.Command, String.Join(" ", seat.Args.Select(a => "\"" + a + "\""))) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
            };
            using (var bridge = Process.Start(bridgeInfo)) {
                try {
                    // server/discover -> -32601
                    var disc = Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", "probe-1" }, { "method", "server/discover" }, { "params", new Dictionary<string, object>() } });
                    Require(Convert.ToInt32(At(At(disc, "error"), "code")) == -32601, "unknown method returns -32601");

                    // initialize
                    var init = Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 1 }, { "method", "initialize" }, { "params", new Dictionary<string, object> { { "protocolVersion", "2025-11-25" } } } });
                    Require(Text(At(init, "result"), "protocolVersion") == "2025-11-25", "protocolVersion echoed");

                    // notifications/initialized (no response expected) + ping (including leading UTF-8 BOM tolerance)
                    byte[] notif = new UTF8Encoding(false).GetBytes("\uFEFF{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n\uFEFF{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"ping\"}\n");
                    bridge.StandardInput.BaseStream.Write(notif, 0, notif.Length); bridge.StandardInput.BaseStream.Flush();
                    var pong = Json.Deserialize<Dictionary<string, object>>(bridge.StandardOutput.ReadLine());
                    Require(At(pong, "result") != null, "ping answered after notification and leading UTF-8 BOM");

                    // tools/list: excludes caller ("claude"), includes codex & agy with quota hints & readOnlyHint
                    var list = Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 3 }, { "method", "tools/list" } });
                    var tools = (At(At(list, "result"), "tools") as IEnumerable).Cast<object>().ToList();
                    Require(tools.Select(t => Text(t, "name")).SequenceEqual(new[] { Peers.ToolName, Peers.ResultToolName, Peers.ModelsToolName }), "ask_ai, ask_result and list_models listed");
                    Require(true.Equals(At(At(tools[2], "annotations"), "idempotentHint")) && true.Equals(At(At(tools[2], "annotations"), "readOnlyHint")), "read-only catalogue");
                    var catalogue = Json.DeserializeObject(Call(bridge, "list_models", new { tool = "codex" }));
                    var choices = ((IEnumerable)At(At(catalogue, "models"), "codex")).Cast<object>().ToArray();
                    Require(choices.Length == 2 && Text(choices[0], "id") == "gpt-6.1-sol" && true.Equals(At(choices[0], "is_default"))
                        && Text(choices[0], "default_effort") == "medium" && Text(choices[1], "label") == "GPT-6.2 Astra"
                        && ((IEnumerable)At(choices[1], "efforts")).Cast<string>().SequenceEqual(new[] { "high", "low" }), "catalogue contents");
                    string desc = Text(tools[0], "description");
                    Require(desc.Contains("codex") && desc.Contains("agy") && !desc.Contains("- claude"), "peers list excludes caller: " + desc);
                    Require(desc.Contains("已用 15%") && desc.Contains("已用 92%") && desc.Contains("紧张"), "quota & tight hint included: " + desc);
                    Require(true.Equals(At(At(tools[0], "annotations"), "readOnlyHint")), "readOnlyHint set");

                    // tools/call: self-call refused
                    bool isErr;
                    string selfResp = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 4 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "claude" }, { "question", "hi" } } } } } }), out isErr);
                    Require(isErr && selfResp.Contains("不能请教自己"), "self-call refused: " + selfResp);

                    // tools/call: ask codex (read-only sandbox + edit denied automatically)
                    string r1 = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 5 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "codex" }, { "question", "要求改文件，看看锁设计" } } } } } }), out isErr);
                    Require(!isErr && r1.Contains("sandbox=read-only") && r1.Contains("第 1 轮") && r1.Contains("已拒绝修改"), "codex read-only turn 1: " + r1);

                    // tools/call: follow-up to codex reuses same consultant session (turn 2)
                    string r2 = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 6 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "codex" }, { "question", "再追问一个细节" } } } } } }), out isErr);
                    Require(!isErr && r2.Contains("第 2 轮"), "codex session reused: " + r2);

                    // tools/call: fresh=true starts a fresh codex session (back to turn 1)
                    string r3 = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 7 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "codex" }, { "question", "全新问题" }, { "fresh", true } } } } } }), out isErr);
                    Require(!isErr && r3.Contains("第 1 轮"), "codex fresh session reset: " + r3);
                    foreach (var selection in new[] { new { model = "astra", effort = "high", turn = 1 }, new { model = "gpt-6.2-astra", effort = "high", turn = 2 }, new { model = "astra", effort = "low", turn = 1 } }) {
                        string answer = Call(bridge, "ask_ai", new { tool = "codex", question = "检查模型", selection.model, selection.effort });
                        Require(answer.Contains("第 " + selection.turn + " 轮"), "separate consultant context: " + answer);
                        var turn = File.ReadAllLines(driverLog, Encoding.UTF8).Select(Json.DeserializeObject).Last(row => Text(row, "event") == "turn/start");
                        Require(Text(turn, "model") == "gpt-6.2-astra" && Text(turn, "effort") == selection.effort, "driver received resolved selection");
                    }

                    // tools/call: ask agy with read permission (allowed) and edit permission (denied)
                    string a1 = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 8 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "agy" }, { "question", "读取授权，检查 UI 结构" } } } } } }), out isErr);
                    Require(!isErr && a1.Contains("允许读取") && a1.Contains("第 1 轮"), "agy read allowed: " + a1);
                    string a2 = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 9 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "agy" }, { "question", "要求改文件，检查边距" } } } } } }), out isErr);
                    Require(!isErr && a2.Contains("已拒绝修改") && a2.Contains("第 2 轮"), "agy edit denied & session reused: " + a2);

                    // Disposing the seat cleans up config file and closes consultant chats; subsequent call fails cleanly
                    string cfgFile = seat.ConfigFile;
                    seat.Dispose();
                    Require(!File.Exists(cfgFile), "Claude MCP config file deleted on seat dispose");
                    string after = CallText(Rpc(bridge, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 10 }, { "method", "tools/call" }, { "params", new Dictionary<string, object> { { "name", "ask_ai" }, { "arguments", new Dictionary<string, object> { { "tool", "codex" }, { "question", "还能问吗" } } } } } }), out isErr);
                    Require(isErr && after.Contains("原对话已结束") || after.Contains("当前对话已结束"), "call after seat dispose refused: " + after);
                } finally {
                    try { bridge.StandardInput.Close(); } catch { }
                    if (!bridge.WaitForExit(3000)) try { bridge.Kill(); } catch { }
                }
            }

            // 2. Driver integration: ClaudeChat, CodexChat, AgyChat auto-allow ask_ai & format step cards
            foreach (string tool in new[] { "claude", "codex", "agy" }) {
                var events = new List<string>();
                var done = new ManualResetEventSlim(false);
                var offered = peers.Offer(tool, workDir);
                Require(offered != null, tool + ": seat offered");
                string cfgPath = offered.ConfigFile;
                using (var chat = Chat.Open(tool, launchers[tool], workDir, "", false, "full", line => { lock (events) events.Add(line); }, quotas, offered)) {
                    chat.Turned += (how, said) => { if (how == "done") done.Set(); };
                    chat.Say("请帮我调用请教验证一下", "p1");
                    Require(done.Wait(15000), tool + ": turn with ask_ai completed: " + String.Join("", events));
                }
                Require(!File.Exists(cfgPath), tool + ": seat disposed when chat disposed");
                string all = String.Join("", events);
                Require(!all.Contains("\"t\":\"ask\""), tool + ": ask_ai ran without prompting the phone: " + all);
                Require(all.Contains("请教 "), tool + ": step formatted with 请教 title: " + all);
                if (tool == "codex") Require(all.Contains("方案可行，建议拆出接口。"), "codex: MCP text content extracted cleanly: " + all);
                if (tool == "agy") Require(all.Contains("请教 Codex：边界条件对吗？") && all.Contains("读取：ask_ai.json"), "agy: the wrapped call names who is asked, reading its description does not: " + all);
                if (tool == "agy") Require(all.Contains("mcpCount=1"), "agy: ACP session/new received mcpServers: " + all);
            }
        }

        // 3. In-chat collaboration promotion (`start_collaboration`): listed when CollabHooks allows it, requires
        //    explicit phone confirmation, defaults to lead + auto_roster, and works even on single-tool hosts.
        string pipe2 = Peers.PipeName(root + "-collab");
        bool canPromote = true;
        bool confirmAnswer = false;
        string lastConfirmTitle = "", lastConfirmDetail = "";
        Dictionary<string, object> promotedItem = null;
        var hooks = new Peers.CollabHooks {
            CanPromote = tid => canPromote && tid == "term-1",
            Confirm = (tid, kind, title, detail, cancel) => {
                lastConfirmTitle = title; lastConfirmDetail = detail;
                return confirmAnswer;
            },
            Promote = (tid, item) => {
                promotedItem = item;
                canPromote = false;
                return new Peers.CollabStarted { TeamId = "aabbccddeeff00112233445566778899", Prompt = "【对话已转为协作任务】你担任领队" };
            }
        };
        // Single-tool host (only claude installed): ask_ai omitted, start_collaboration still offered!
        using (var singlePeers = new Peers(pipe2, new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => t == "claude" ? claudeCmd : null), quotas, mcpDir, selfExe, 20, hooks)) {
            var seat2 = singlePeers.Offer("claude", workDir, "term-1", "demo-proj");
            Require(seat2 != null, "single-tool promotable chat still receives MCP server");
            var bInfo = new ProcessStartInfo(seat2.Command, String.Join(" ", seat2.Args.Select(a => "\"" + a + "\""))) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
            };
            using (var bridge2 = Process.Start(bInfo)) {
                try {
                    Rpc(bridge2, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 1 }, { "method", "initialize" }, { "params", new Dictionary<string, object> { { "protocolVersion", "2025-11-25" } } } });
                    var list2 = Rpc(bridge2, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 2 }, { "method", "tools/list" } });
                    var tools2 = (At(At(list2, "result"), "tools") as IEnumerable).Cast<object>().ToList();
                    Require(tools2.Count == 1 && Text(tools2[0], "name") == Peers.CollabToolName, "single-tool host lists only start_collaboration");

                    // Denied confirmation -> Promote NOT called
                    bool isErr2;
                    confirmAnswer = false;
                    string denied = CallText(Rpc(bridge2, new Dictionary<string, object> {
                        { "jsonrpc", "2.0" }, { "id", 3 }, { "method", "tools/call" },
                        { "params", new Dictionary<string, object> {
                            { "name", Peers.CollabToolName },
                            { "arguments", new Dictionary<string, object> { { "goal", "重构导出模块" }, { "context", "已确认保持 CSV 字段顺序不变" } } } } } }), out isErr2);
                    Require(isErr2 && denied.Contains("拒绝") && promotedItem == null, "denied confirmation blocks promotion: " + denied);
                    Require(lastConfirmTitle.Contains("转为协作") && lastConfirmDetail.Contains("分工协作（自动组队）") && lastConfirmDetail.Contains("重构导出模块"),
                        "confirmation card shows clear Chinese defaults: " + lastConfirmDetail);

                    // Allowed confirmation -> Promote called with defaults (lead, auto_roster=true)
                    confirmAnswer = true;
                    string allowed = CallText(Rpc(bridge2, new Dictionary<string, object> {
                        { "jsonrpc", "2.0" }, { "id", 4 }, { "method", "tools/call" },
                        { "params", new Dictionary<string, object> {
                            { "name", Peers.CollabToolName },
                            { "arguments", new Dictionary<string, object> { { "goal", "重构导出模块" }, { "context", "已确认保持 CSV 字段顺序不变" } } } } } }), out isErr2);
                    Require(!isErr2 && allowed.Contains("对话已转为协作任务") && promotedItem != null, "allowed confirmation promotes chat: " + allowed);
                    Require(Text(promotedItem, "mode") == "lead" && true.Equals(At(promotedItem, "auto_roster"))
                        && At(promotedItem, "rounds") == null && Text(promotedItem, "context").Contains("CSV"),
                        "default promotion uses lead + auto_roster + context");

                    // After promotion, CanPromote returns false so start_collaboration disappears from tools/list
                    var listAfter = Rpc(bridge2, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 5 }, { "method", "tools/list" } });
                    var toolsAfter = (At(At(listAfter, "result"), "tools") as IEnumerable).Cast<object>().ToList();
                    Require(toolsAfter.Count == 0, "start_collaboration omitted once chat is already in a team");
                } finally {
                    seat2.Dispose();
                    try { bridge2.StandardInput.Close(); } catch { }
                    if (!bridge2.WaitForExit(3000)) try { bridge2.Kill(); } catch { }
                }
            }
        }

        canPromote = true;
        using (var panelPeers = new Peers(Peers.PipeName(root + "-panel"), new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => launchers.ContainsKey(t) ? launchers[t] : null), quotas, mcpDir, selfExe, 20, hooks))
        using (var seat = panelPeers.Offer("claude", workDir, "term-1", "demo-proj"))
        using (var bridge = Process.Start(new ProcessStartInfo(seat.Command, String.Join(" ", seat.Args.Select(a => "\"" + a + "\""))) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false) })) {
            try {
                Rpc(bridge, new { jsonrpc = "2.0", id = 1, method = "initialize", @params = new { protocolVersion = "2025-11-25" } });
                Call(bridge, Peers.CollabToolName, new { mode = "panel", goal = "核对稿件", members = new[] { "codex", "agy" }, rounds = 5 });
                Require(lastConfirmDetail.Contains("会审") && lastConfirmDetail.Contains("只读") && lastConfirmDetail.Contains("5 轮")
                    && Text(promotedItem, "mode") == "panel" && ((string[])At(promotedItem, "tools")).SequenceEqual(new[] { "claude", "codex", "agy" }),
                    "panel shows roles before promotion, preserving the editor and reviewers");
            } finally {
                bridge.StandardInput.Close();
                if (!bridge.WaitForExit(3000)) bridge.Kill();
            }
        }

        // 3b. Task tools (`delegate_task`, `task_status`, `task_cancel`, `task_answer`): offered to a conversation the
        //     phone runs, not to one that is a task itself; a call over the pipe reaches Delegations and is said in words.
        string pipe3 = Peers.PipeName(root + "-tasks");
        var begun = new List<Delegations.Opening>();
        Crew.Seat[] named = null;
        int manualReads = 0;
        var taskPolicy = new ToolPolicy(root, t => t == "opencode" ? selfExe : launchers.ContainsKey(t) ? launchers[t] : null);
        var taskModels = new Models(taskPolicy, (tool, path, ms) => {
            if (tool != "opencode") return models.Cached(tool);
            Interlocked.Increment(ref manualReads);
            return new[] { new Models.Choice { Id = "manual-model", Label = "Manual" } };
        });
        taskModels.RecordLive("codex", models.Cached("codex"));
        var delegations = new Delegations(new Delegations.Hands(taskPolicy) {
            CrewOf = parent => named,
            Models = models,
            Begin = one => { begun.Add(one); return new Delegations.Began { Terminal = "child-" + begun.Count }; },
            StateOf = t => t == "term-9" ? "busy" : t.StartsWith("child-") ? "busy" : "",
            Say = (t, w) => { }, Stop = t => { }, Close = t => { }, Answer = (t, a, d) => false, Card = (t, c) => { } });
        using (var taskPeers = new Peers(pipe3, taskPolicy, quotas, mcpDir, selfExe, 20, null, delegations, taskModels)) {
            var giver = taskPeers.Offer("claude", workDir, "term-9", "demo-proj");
            var child = taskPeers.Offer("codex", workDir, "child-x", "demo-proj", true);
            Require(giver.CanDelegate && !child.CanDelegate, "only the parent has the delegation hint");
            Require(ClaudeChat.Arguments("session", true, "edit", giver.ConfigFile, canDelegate: true).Contains("mcp__remote_ai__delegate_task") &&
                !ClaudeChat.Arguments("session", true, "read", giver.ConfigFile, canDelegate: true).Contains("--append-system-prompt") &&
                !ClaudeChat.Arguments("session", false, "edit", child.ConfigFile).Contains("--append-system-prompt"), "Claude parent prompt scope");
            Func<Chat.McpServer, Process> bridgeOf = s => Process.Start(new ProcessStartInfo(s.Command, String.Join(" ", s.Args.Select(a => "\"" + a + "\""))) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false) });
            using (var b1 = bridgeOf(giver))
            using (var b2 = bridgeOf(child)) {
                try {
                    Func<Process, string> instructions = b => Text(At(Rpc(b, new { jsonrpc = "2.0", id = 60, method = "initialize" }), "result"), "instructions");
                    string guidance = instructions(b1), childGuidance = instructions(b2);
                    Require(new[] {"delegate_task", "claude", "codex", "agy", "task_send", "after", "ask_ai"}.All(guidance.Contains)
                        && !guidance.Contains("start_collaboration"), "parent receives only available ways to collaborate");
                    Require(childGuidance.Contains("ask_ai") && !childGuidance.Contains("delegate_task"), "child cannot recursively delegate");
                    Func<Process, List<string>> names = b => (At(At(Rpc(b, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 1 }, { "method", "tools/list" } }), "result"), "tools") as IEnumerable)
                        .Cast<object>().Select(t => Text(t, "name")).ToList();
                    var given = names(b1);
                    Require(given.Contains(Peers.DelegateToolName) && given.Contains(Peers.StatusToolName) && given.Contains(Peers.CancelToolName) && given.Contains(Peers.AnswerToolName) && given.Contains(Peers.ToolName),
                        "the giver is offered the task tools: " + String.Join(",", given));
                    var childTools = names(b2);
                    Require(childTools.SequenceEqual(new[] { Peers.ToolName, Peers.ResultToolName, Peers.ModelsToolName }), "child gets only consultation and catalogue: " + String.Join(",", childTools));
                    var listed = (At(At(Rpc(b1, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 2 }, { "method", "tools/list" } }), "result"), "tools") as IEnumerable).Cast<object>()
                        .First(t => Text(t, "name") == Peers.DelegateToolName);
                    string about = Text(listed, "description");
                    Require(guidance.Contains("references") && about.Contains("references")
                        && Text(At(At(At(listed, "inputSchema"), "properties"), "references"), "type") == "array", "delegate exposes reference paths");
                    Require(about.Contains("默认模型 gpt-6.1-sol") && about.Contains("gpt-6.2-astra") && about.Contains("list_models"), "delegate model summary");
                    Require(about.Contains("不要查询或等待") && about.Contains("简单的活自己做") && about.Contains("自带的子代理不算派工") && !about.Contains("小活用你自带的子代理") && about.Contains("- claude（Claude Code") && about.Contains("已用 92%"), "delegate_task says its rules and the tools: " + about);
                    bool isErr;
                    string said = Call(b1, Peers.DelegateToolName, new { tool = "codex", task = "实现导出\n细节", title = "实现导出", references = new[] { "refs/export.png" } });
                    Require(said.Contains("已派出子任务") && said.Contains("Codex · 实现导出") && begun.Count == 1 && begun[0].Parent == "term-9" && begun[0].Tool == "codex", "delegate_task over the pipe: " + said);
                    Require(begun[0].Words.Contains("refs/export.png") && said.Contains("refs/export.png"), "reference passes over the pipe");
                    string id = delegations.Given("term-9")[0].Id;
                    string status = CallText(Rpc(b1, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 4 }, { "method", "tools/call" },
                        { "params", new Dictionary<string, object> { { "name", Peers.StatusToolName }, { "arguments", new Dictionary<string, object> { { "task_id", id } } } } } }), out isErr);
                    Require(!isErr && status.Contains("进行中") && status.Contains("不必再查询"), "task_status said: " + status);
                    string refused = CallText(Rpc(b2, new Dictionary<string, object> { { "jsonrpc", "2.0" }, { "id", 5 }, { "method", "tools/call" },
                        { "params", new Dictionary<string, object> { { "name", Peers.DelegateToolName }, { "arguments", new Dictionary<string, object> { { "tool", "claude" }, { "task", "再派" } } } } } }), out isErr);
                    Require(isErr && refused.Contains("不能派出子任务") && begun.Count == 1, "a task cannot give work out: " + refused);
                    string selected = Call(b1, "delegate_task", new { tool = "codex", task = "审查", model = "astra", effort = "high" });
                    Require(selected.Contains("gpt-6.2-astra") && selected.Contains("high") && begun.Last().Model == "gpt-6.2-astra" && begun.Last().Effort == "high", "delegate selection over pipe");
                    Func<string[]> modelTools = () => {
                        var defs = (IEnumerable)At(At(Rpc(b1, new { jsonrpc = "2.0", id = 51, method = "tools/list" }), "result"), "tools");
                        var def = defs.Cast<object>().Single(t => Text(t, "name") == Peers.ModelsToolName);
                        return ((IEnumerable)At(At(At(At(def, "inputSchema"), "properties"), "tool"), "enum")).Cast<string>().ToArray();
                    };
                    Require(!modelTools().Contains("opencode") && !Call(b1, "list_models", new {}).Contains("opencode"), "no manual tool by default");
                    CallText(Rpc(b1, new { jsonrpc = "2.0", id = 52, method = "tools/call", @params = new { name = "list_models", arguments = new { tool = "opencode" } } }), out isErr);
                    Require(isErr && manualReads == 0, "no manual probe without a named member");
                    named = new[] { new Crew.Seat { Tool = "opencode" } };
                    Require(modelTools().SequenceEqual(new[] { "opencode" }), "leader model enum must follow the named roster");
                    Require(Call(b1, "list_models", new { tool = "opencode" }).Contains("manual-model") && manualReads == 1, "read the named manual member's models");
                    Require(!Call(b1, "list_models", new {}).Contains("codex"), "do not list nonmembers");
                } finally {
                    foreach (var b in new[] { b1, b2 }) { try { b.StandardInput.Close(); } catch { } if (!b.WaitForExit(3000)) try { b.Kill(); } catch { } }
                    giver.Dispose(); child.Dispose();
                }
            }
        }
        // how the drivers name these steps
        string shownDetail;
        Require(Peers.OwnTool("mcp__remote_ai__delegate_task") == Peers.DelegateToolName && Peers.OwnTool("remote_ai_task_answer") == Peers.AnswerToolName && Peers.OwnTool("Bash") == "", "own tools told by name");
        Require(Peers.StepOf(Peers.DelegateToolName, new Dictionary<string, object> { { "tool", "agy" }, { "task", "复核界面文字" } }, out shownDetail) == "派给 Antigravity CLI：复核界面文字" && shownDetail == "复核界面文字", "delegate step title");

        // 4. Chat.Confirm end-to-end on a live Chat: emits ask card without `always`, unblocks on Answer("allow"/"deny"),
        //    and withdraws cleanly on cancellation.
        var confirmEvents = new List<string>();
        using (var chat = Chat.Open("claude", claudeCmd, workDir, "", false, "full", line => { lock (confirmEvents) confirmEvents.Add(line); }, quotas, null)) {
            string askId = null;
            using (var cts = new CancellationTokenSource()) {
                bool? result = null;
                var worker = new Thread(() => { result = chat.Confirm("collab", "将当前对话转为协作任务？", "目标：测试确认", cts.Token, 10); });
                worker.Start();
                for (int i = 0; i < 40 && askId == null; i++) {
                    Thread.Sleep(50);
                    lock (confirmEvents) {
                        var askLine = confirmEvents.FirstOrDefault(l => l.Contains("\"t\":\"ask\""));
                        if (askLine != null) askId = Text(Json.Deserialize<Dictionary<string, object>>(askLine), "id");
                    }
                }
                Require(!String.IsNullOrEmpty(askId) && chat.Status == "confirm", "Confirm emits ask event and sets confirm state");
                string askJson;
                lock (confirmEvents) askJson = confirmEvents.First(l => l.Contains("\"t\":\"ask\""));
                Require(!askJson.Contains("\"always\""), "Confirm never offers permanent always option: " + askJson);
                chat.Answer(askId, "allow");
                Require(worker.Join(3000) && result == true, "Confirm returns true when answered allow");
            }
            using (var cts2 = new CancellationTokenSource()) {
                bool? result2 = null;
                var worker2 = new Thread(() => { result2 = chat.Confirm("collab", "取消测试", "目标：取消", cts2.Token, 10); });
                worker2.Start();
                Thread.Sleep(150);
                cts2.Cancel();
                Require(worker2.Join(3000) && result2 == false, "Confirm returns false and withdraws ask card on cancel");
            }
        }

        Console.WriteLine("peers: MCP bridge, parent context, conversation list/read/send, approvals, read-only guards, session reuse, quotas, start_collaboration confirm, cleanup and all 3 chat drivers ok");
        return 0;
    }
}
