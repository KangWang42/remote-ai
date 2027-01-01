using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using RemoteCli;

/// When a conversation the phone runs tells that its turn is over (Chat.Turned, which Teams.cs passes on): once a
/// turn has really ended, and not while commands it started still run in the background, with what it said at the
/// very end. The tool is the stand-in (tests/chat_standin.py), run as the computer runs the real one.
///     ChatTurnsCheck.exe <tool> <stand-in launcher, a .cmd> <empty folder>
public static class ChatTurnsCheck {
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }

    /// Codex sends what its built-in subagents do on the connection of the conversation that started them, each
    /// message naming its thread. Only the conversation's own thread may begin, write or end its turn.
    ///     ChatTurnsCheck.exe codex-subagents <launcher> <folder> <own | shared>
    static int Subagents(string launcher, string folder, bool shared) {
        if (shared) foreach (string name in new[] { "STANDIN_FOREIGN_THREAD", "STANDIN_INDEPENDENT_THREAD" }) Environment.SetEnvironmentVariable(name, "1");
        var json = new System.Web.Script.Serialization.JavaScriptSerializer();
        var events = new List<Dictionary<string, object>>();
        var turned = new List<string>();
        Func<string, string, int> count = (key, value) => { lock (events) return events.Count(e => e.ContainsKey(key) && Convert.ToString(e[key]) == value); };
        Func<string> all = () => { lock (events) return String.Join("\n", events.Select(e => json.Serialize(e))) + "\nturned: " + String.Join(" | ", turned); };
        Action<Func<bool>, string> wait = (ready, why) => Require(SpinWait.SpinUntil(ready, 12000), why + "\n" + all());
        Func<int, string> ask = n => { lock (events) return Convert.ToString(events.Where(e => (string)e["t"] == "ask").ElementAt(n)["id"]); };
        using (var pool = shared ? new SharedServerPool() : null)
        using (var independent = shared ? Independent(pool, launcher, folder) : null) {
        int heard = 0;
        if (shared) independent.Server.RequestHoldMs = 1500;
        if (shared) independent.Server.RegisterSession("independent-thread", m => Interlocked.Increment(ref heard));
        using (var chat = Chat.Open("codex", launcher, folder, "", false, "full", lines => {
            lock (events) foreach (string line in lines.Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries)) events.Add(json.Deserialize<Dictionary<string, object>>(line));
        }, sharedPool: pool)) {
            chat.Turned += (how, said) => { lock (events) turned.Add(how + ":" + said); };
            chat.Say("启动内置子代理", "s1");
            wait(() => count("t", "ask") == 1, "the subagent's request is asked of the user");
            chat.Answer(ask(0), "allow");
            wait(() => count("text", "等待跟进") == 1, "the turn goes on");
            Require(chat.Status == "busy" && count("t", "turn") == 0, "a subagent's end is not the turn's end\n" + all());
            chat.Say("补充要求", "s2");
            wait(() => count("t", "turn") == 1 && count("t", "ask") == 2, "the turn ends, and the subagent asks again");
            lock (events) Require(turned.Count == 1 && turned[0] == "done:子审批 accept，跟进 补充要求", "the follow-up joined the main turn, whose own words are told\n" + all());
            Require(chat.Status == "confirm", "a request still waits: " + chat.Status);
            chat.Answer(ask(1), "deny");
            Require(chat.Status == "idle", "answered after the turn, it waits for the user again: " + chat.Status);
            chat.Say("内置子代理运行时停止", "s3");
            wait(() => count("text", "可以停止了") == 1, "the third turn runs");
            chat.Stop();
            wait(() => count("end", "stopped") == 1, "a stop reaches the main turn");
            chat.Say("内置子代理完成后主轮失败", "s4");
            wait(() => count("end", "failed") == 1 && chat.Status == "idle", "the main turn's failure is told");
            wait(() => { lock (events) return turned.Count == 3; }, "each turn is told once");
            Require(count("t", "turn") == 3 && !all().Contains("子线程") && !all().Contains("外来线程"), "nothing of another thread is shown\n" + all());
        }
        if (shared) {
            // a conversation open on its own keeps its messages, while another one talks to it and after that one is closed
            string foreign = "";
            for (int i = 0; i < 40 && foreign == ""; i++) { Thread.Sleep(100); foreign = Ask(independent.Server, "standin/replies", "id", "foreign"); }
            Require(foreign == "error", "another thread's request, which nobody owns, is refused once: " + foreign);
            Require(heard == 3, "the independent conversation hears its own thread: " + heard);
            independent.Server.Call("standin/independent", new Dictionary<string, object>(), null);
            Require(SpinWait.SpinUntil(() => heard == 4, 5000), "and still does after the other is closed: " + heard);
        }
        }
        Console.WriteLine("codex: a subagent's thread leaves the turn alone (" + (shared ? "shared server" : "own server") + ")");
        return 0;
    }

    /// The server the conversations of this launcher share, held as another open conversation holds it.
    static SharedServerPool.Lease Independent(SharedServerPool pool, string launcher, string folder) {
        string key = SharedServerPool.MakeKey("codex", launcher, CodexChat.Arguments(null), CodexModels.ConfigFingerprint(CodexSessions.Home));
        return pool.Acquire(key, () => SharedRpcServer.Spawn(key, launcher, CodexChat.Arguments(null), folder, false));
    }

    static string Ask(SharedRpcServer server, string method, params string[] given) {
        var fields = new Dictionary<string, object>();
        for (int i = 0; i < given.Length; i += 2) fields[given[i]] = given[i + 1];
        string replies = null;
        server.Call(method, fields, m => { var r = m["result"] as Dictionary<string, object>; replies = r.ContainsKey("replies") ? (string)r["replies"] : ""; });
        Require(SpinWait.SpinUntil(() => replies != null, 5000), method + " is answered");
        return replies;
    }

    /// A request names its thread: only the conversation of that thread hears it, if need be once it has registered;
    /// one that nobody owns is refused once. Conversations still opening (the fallback listeners) never hear it.
    static int Routes(string launcher, string folder) {
        using (var pool = new SharedServerPool())
        using (var lease = Independent(pool, launcher, folder)) {
            var server = lease.Server;
            server.RequestHoldMs = 600;
            int openers = 0, owner = 0, late = 0;
            server.AddFallbackListener(m => { Interlocked.Increment(ref openers); server.RespondResult(m["id"], new Dictionary<string, object>()); });
            server.AddFallbackListener(m => { Interlocked.Increment(ref openers); server.RespondResult(m["id"], new Dictionary<string, object>()); });
            Func<string, string> replies = id => Ask(server, "standin/replies", "id", id);
            foreach (string key in new[] { "threadId", "conversationId" }) Ask(server, "standin/request", "id", "r-" + key, "key", key, "thread", key + "-child");
            foreach (string key in new[] { "threadId", "conversationId" }) {
                Action<Dictionary<string, object>> hears = m => { Interlocked.Increment(ref owner); server.RespondResult(m["id"], new Dictionary<string, object>()); };
                Require(openers == 0 && replies("r-" + key) == "", "kept, and given to nobody else: " + openers);
                Require(server.TryRegisterSession(key + "-child", hears), "its owner registers");
            }
            Require(owner == 2, "each is given to its owner: " + owner);
            Ask(server, "standin/request", "id", "lost", "key", "threadId", "thread", "nobody");
            Ask(server, "standin/request", "id", "settled", "key", "threadId", "thread", "nobody");
            Ask(server, "standin/resolved", "id", "settled", "thread", "nobody");
            openers = 0;            // (that notification was heard, as any)
            Thread.Sleep(1100);
            server.RegisterSession("nobody", m => Interlocked.Increment(ref late));
            Require(replies("lost") == "error" && late == 0 && openers == 0, "one that nobody owns is refused once, and not given out later: " + replies("lost") + " " + late + " " + openers);
            Require(replies("settled") == "", "one settled meanwhile is forgotten: " + replies("settled"));
            Require(replies("r-threadId") == "result" && replies("r-conversationId") == "result", "each is answered once");
        }
        Console.WriteLine("codex: a request on a shared server goes to its thread's conversation only");
        return 0;
    }

    /// What is said into a turn that is done but never answered, or answered too late: whether it was taken is not
    /// known, which is told once and never as a success; it is not said again by itself, and the next turn is its own.
    static void Late(string launcher, string folder, string words, string followUp, string queued, string stopWhen, string next, int wait, params string[] expected) {
        var turned = new List<string>();
        string stream = "";
        Func<string> all = () => { lock (turned) return words + "\n" + stream + "turned: " + String.Join(" | ", turned); };
        using (var chat = (CodexChat)Chat.Open("codex", launcher, folder, "", false, "full", lines => { lock (turned) stream += lines; })) {
            chat.SteerWait = wait;
            chat.Turned += (how, text) => { lock (turned) turned.Add(how + ":" + text); };
            Func<int, bool> told = n => SpinWait.SpinUntil(() => { lock (turned) return turned.Count >= n; }, 8000);
            chat.Say(words, "l1");
            string first = words.Contains("额度") ? "额度已用完" : "前文结论";
            Require(SpinWait.SpinUntil(() => all().Contains(first), 12000), "the first turn speaks\n" + all());
            chat.Say(followUp, "l2");
            Thread.Sleep(200);
            if (queued != "") chat.Say(queued, "l3");
            if (stopWhen == "stop") chat.Stop();
            if (next != "") { Require(told(1), "the first turn's end is told\n" + all()); chat.Say(next, "l4"); }
            Require(told(expected.Length), "told: " + String.Join(" | ", expected) + "\n" + all());
            Thread.Sleep(words.Contains("迟到拒绝") ? 1900 : 500);      // (past the late answer, and nothing more comes)
            lock (turned) Require(turned.SequenceEqual(expected), "told: " + String.Join(" | ", expected) + "\n" + all());
            Require(chat.Status == "idle", "waits for the user: " + chat.Status + "\n" + all());
            if (words.Contains("迟到拒绝") || words.Contains("先停止")) Require(all().Contains("插话没有送达") && !all().Contains("已处理：" + followUp), "words refused too late are told, not said again\n" + all());
        }
        Console.WriteLine("codex: " + words + (stopWhen == "" ? "" : " + " + stopWhen) + (queued + next == "" ? "" : " + " + queued + next) + " -> " + expected.Length + " told");
    }
    static int AllLate(string launcher, string folder) {
        string unknown = "failed:前文结论\n" + CodexChat.SteerTimeoutError, stopped = "stopped:前文结论";
        var runs = new List<Action> {
            () => Late(launcher, folder, "正要结束，不答复，迟到拒绝", "跟进要求", "", "", "", 300, unknown),
            () => Late(launcher, folder, "正要结束，不答复，迟到拒绝", "跟进要求", "", "", "跟进很久", 300, unknown, "done:已处理：跟进很久"),
            () => Late(launcher, folder, "正要结束，不答复", "跟进要求", "跟进排队", "", "", 600, unknown, "done:已处理：跟进排队"),
            () => Late(launcher, folder, "正要结束，不答复，迟到拒绝", "跟进要求", "", "stop", "", 30000, stopped),
            () => Late(launcher, folder, "正要结束，不答复，迟到拒绝", "跟进要求", "", "stop", "跟进很久", 300, stopped, "done:已处理：跟进很久"),
            () => Late(launcher, folder, "正要结束，先停止", "跟进要求", "", "stop", "", 300, stopped),
            () => Late(launcher, folder, "正要结束，拒绝晚到", "跟进很久", "", "", "", 1200, "done:已处理：跟进很久"),
            () => Late(launcher, folder, "正要结束，额度，不答复，迟到拒绝", "跟进要求", "", "", "", 30000, "failed:额度已用完"),
            () => Late(launcher, folder, "正要结束，拒绝晚到，失败，迟到拒绝", "跟进要求", "", "", "", 300, "failed:前文结论\n主轮出错"),
            () => Late(launcher, folder, "正要结束，拒绝晚到，停止，迟到拒绝", "跟进要求", "", "", "", 300, stopped),
        };
        System.Threading.Tasks.Task.WaitAll(runs.Select(run => System.Threading.Tasks.Task.Factory.StartNew(run, System.Threading.Tasks.TaskCreationOptions.LongRunning)).ToArray());
        return 0;
    }

    /// The turn is done, but what was said into it is never answered: a stop ends the wait, and so does the end of the
    /// server; either way the outcome is told once.
    static int Unanswered(string launcher, string folder, bool exits, bool shared) {
        var turned = new List<string>();
        string stream = "";
        string what = (exits ? "server gone" : "stopped") + (shared ? ", shared" : "");
        Func<string> all = () => { lock (turned) return what + "\n" + stream + "turned: " + String.Join(" | ", turned); };
        using (var pool = shared ? new SharedServerPool() : null)
        using (var chat = Chat.Open("codex", launcher, folder, "", false, "full", lines => { lock (turned) stream += lines; }, sharedPool: pool)) {
            Func<int, bool> told = n => SpinWait.SpinUntil(() => { lock (turned) return turned.Count >= n; }, 6000);
            chat.Turned += (how, text) => { lock (turned) turned.Add(how + ":" + text); };
            chat.Say(exits ? "正要结束，退出" : "正要结束，不答复", "c1");
            Require(SpinWait.SpinUntil(() => all().Contains("前文结论"), 12000), "the first turn speaks\n" + all());
            chat.Say("跟进要求", "c2");
            if (!exits) {
                Thread.Sleep(500);
                lock (turned) Require(turned.Count == 0 && chat.Status == "busy", "waits for the answer\n" + all());
                chat.Stop();
                Require(told(1) && turned[0] == "stopped:前文结论" && chat.Status == "idle", "a stop ends the wait\n" + all());
                chat.Say("跟进下一句", "c3");
                Require(told(2) && turned[1] == "done:已处理：跟进下一句", "the next turn is not held by the lost answer\n" + all());
            }
            else Require(told(1) && turned[0].StartsWith("failed:", StringComparison.Ordinal), "the failure is told\n" + all());
            Thread.Sleep(500);
            lock (turned) Require(turned.Count == (exits ? 1 : 2), "told once\n" + all());
        }
        Console.WriteLine("codex: words never answered, " + what + ": told once");
        return 0;
    }

    /// What is said into a turn that is just closing is refused and starts the next one. Whoever waits for the result
    /// (Teams.cs takes "done" as the end of the work) is told once that next turn is over, not before; a failure is told.
    static int Closing(string launcher, string folder, string words, string[] expectedTurned, string[] expectedEnds) {
        var json = new System.Web.Script.Serialization.JavaScriptSerializer();
        var events = new List<Dictionary<string, object>>();
        var turned = new List<string>();
        Func<string> all = () => { lock (events) return words + "\n" + String.Join("\n", events.Select(e => json.Serialize(e))) + "\nturned: " + String.Join(" | ", turned); };
        Func<string, int> said = text => { lock (events) return events.Count(e => e.ContainsKey("text") && Convert.ToString(e["text"]) == text); };
        using (var chat = Chat.Open("codex", launcher, folder, "", false, "full", lines => {
            lock (events) foreach (string line in lines.Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries)) events.Add(json.Deserialize<Dictionary<string, object>>(line));
        })) {
            chat.Turned += (how, text) => { lock (events) turned.Add(how + ":" + text); };
            chat.Say(words, "c1");
            string first = words.Contains("额度") ? "额度已用完" : "前文结论";
            Require(SpinWait.SpinUntil(() => said(first) == 1, 12000), "the first turn speaks\n" + all());
            chat.Say("跟进要求", "c2");
            SpinWait.SpinUntil(() => { lock (events) return turned.Count >= expectedTurned.Length && chat.Status == "idle"; }, 12000);
            Thread.Sleep(700);          // (nothing more comes)
            lock (events) {
                Require(turned.OrderBy(t => t).SequenceEqual(expectedTurned.OrderBy(t => t)), "told: " + String.Join(" | ", expectedTurned) + "\n" + all());
                var ends = events.Where(e => (string)e["t"] == "turn").Select(e => (string)e["end"]).ToArray();
                Require(ends.SequenceEqual(expectedEnds), "the phone is shown each end: " + String.Join(",", ends) + "\n" + all());
                int until = events.FindIndex(e => (string)e["t"] == "turn"), last = events.FindLastIndex(e => (string)e["t"] == "turn");
                Require(!events.Skip(until).Take(last - until).Any(e => (string)e["t"] == "state" && (string)e["state"] == "idle"), "at work between the turns\n" + all());
            }
            Require(chat.Status == "idle", "waits for the user at the end: " + chat.Status);
            if (!words.Contains("已收下")) {
                Require(said("跟进要求") == 1, "the follow-up is given once\n" + all());
                string recent = String.Join("\n", chat.RecentMessages().Select(m => Convert.ToString(m["text"])));
                Require(recent.Contains(first) && recent.Contains("已处理：跟进要求"), "both turns' words are kept for a handover: " + recent);
            }
        }
        Console.WriteLine("codex: " + words + " -> " + String.Join(" | ", expectedTurned));
        return 0;
    }

    public static int Main(string[] args) {
        try { return Check(args); }
        catch (Exception why) {
            var all = why as AggregateException;
            foreach (var one in all != null ? all.Flatten().InnerExceptions.ToArray() : new[] { why }) Console.Error.WriteLine("FAILED " + String.Join(" ", args[0], args.Length > 3 ? args[3] : "") + ": " + one.Message + "\n" + one.StackTrace);
            return 1;
        }
    }
    static int Check(string[] args) {
        string tool = args[0], launcher = args[1], folder = args[2];
        const string next = "done:已处理：跟进要求";
        if (tool == "codex-routes") return Routes(launcher, folder);
        if (tool == "codex-late") return AllLate(launcher, folder);
        if (tool == "codex-unanswered") return Unanswered(launcher, folder, args[3] == "exits", args[4] == "shared");
        if (tool == "codex-closing") return Closing(launcher, folder, "正要结束", new[] { next }, new[] { "done", "done" })
            + Closing(launcher, folder, "正要结束，拒绝晚到", new[] { next }, new[] { "done", "done" })
            + Closing(launcher, folder, "正要结束，已收下，答复晚到", new[] { "done:前文结论" }, new[] { "done" })
            + Closing(launcher, folder, "正要结束，停止", new[] { next }, new[] { "stopped", "done" })
            + Closing(launcher, folder, "正要结束，失败", new[] { "failed:前文结论\n主轮出错", next }, new[] { "failed", "done" })
            + Closing(launcher, folder, "正要结束，额度用完", new[] { "failed:额度已用完", next }, new[] { "failed", "done" });
        if (tool == "codex-subagents") return Subagents(launcher, folder, args[3] == "shared");
        var turned = new List<string[]>();
        var events = new List<string>();
        using (var chat = Chat.Open(tool, launcher, folder, "", false, "full", lines => { lock (events) events.Add(lines); })) {
            chat.Turned += (how, said) => { lock (turned) { turned.Add(new[] { how, said }); Monitor.PulseAll(turned); } };
            Func<int, bool> await = count => {
                var end = DateTime.UtcNow.AddSeconds(30);
                lock (turned) while (turned.Count < count && DateTime.UtcNow < end) Monitor.Wait(turned, 200);
                return turned.Count >= count;
            };
            chat.Say("在后台跑测试", "b1");
            Require(await(1), "the turn was told at last: " + String.Join("", events));
            Thread.Sleep(1500);         // (nothing more comes)
            lock (turned) {
                Require(turned.Count == 1, "told once, not at the turn that left the tests in the background: " + turned.Count + " " + String.Join(" | ", turned.ConvertAll(t => t[0] + ":" + t[1])));
                Require(turned[0][0] == "done" && turned[0][1] == "测试全部通过，改了 checkout.js。", "with what it said at the end: " + turned[0][0] + " " + turned[0][1]);
            }
            lock (events) Require(String.Join("", events).Split(new[] { "\"t\":\"turn\"" }, StringSplitOptions.None).Length == 3, "the phone is shown both ends as they came");
            lock (events) {
                string stream = String.Join("", events);
                int first = stream.IndexOf("\"t\":\"turn\"", StringComparison.Ordinal);
                int last = stream.LastIndexOf("\"t\":\"turn\"", StringComparison.Ordinal);
                Require(!stream.Substring(first, last - first).Contains("\"state\":\"idle\""), "background work must remain busy between the two results");
                Require(stream.Substring(last).Contains("\"state\":\"idle\""), "the final result returns to idle");
            }
            chat.Dispose();
            Require(SpinWait.SpinUntil(() => chat.Closed, 5000) && chat.ExitCode == 0, "closing a live chat is an expected exit");
        }
        using (var chat = Chat.Open(tool, launcher, folder, "", false, "full", lines => {})) {
            chat.Say("standin-exit-1", "exit");
            Require(SpinWait.SpinUntil(() => chat.Closed, 5000), "tool exited");
            chat.Dispose();
            Require(chat.ExitCode == 1, "cleanup preserves the tool's own failure");
        }
        var shell = Path.Combine(Environment.SystemDirectory, "cmd.exe");
        foreach (bool close in new[] { true, false }) {
            using (var terminal = new PseudoTerminal(shell + " /d /q", folder, 80, 24, lines => {})) {
                if (close) terminal.Dispose(); else terminal.Write("exit 1\r");
                if (!SpinWait.SpinUntil(() => terminal.ExitCode.HasValue, 8000) || terminal.ExitCode != (close ? 0 : 1)) {
                    Console.Error.WriteLine("ConPTY close={0}, code={1}, closed={2}", close, terminal.ExitCode, terminal.Closed);
                    return 1;
                }
            }
        }
        Console.WriteLine(tool + ": a turn that leaves commands in the background is told when the tool has gone on and ended");
        return 0;
    }
}
