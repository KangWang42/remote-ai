using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using RemoteCli;

/// A consultation that outlasts one call (`Consultations.cs`, `ask_ai` and `ask_result` of `Peers.cs`), asked by
/// Antigravity CLI over the real bridge and named pipe, with Claude Code played by tests/chat_standin.py.
///     ConsultationsCheck.exe <folder> <claude launcher> <seconds one call waits> <seconds the AI asked works>
/// With the waiting time given as 240 the cap for Antigravity CLI applies (168 seconds), as in the released program.
public static class ConsultationsCheck {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    static string log;
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }
    static object At(object from, string key) { var d = from as Dictionary<string, object>; object v; return d != null && d.TryGetValue(key, out v) ? v : null; }
    static Dictionary<string, object>[] Log(string kind) {
        if (!File.Exists(log)) return new Dictionary<string, object>[0];
        using (var reader = new StreamReader(new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite), Encoding.UTF8))
            return reader.ReadToEnd().Split('\n').Where(l => l.Trim().Length > 0).Select(l => Json.Deserialize<Dictionary<string, object>>(l)).Where(e => (string)At(e, "event") == kind).ToArray();
    }
    static void Until(Func<bool> yes, string what, int seconds = 15) {
        var end = DateTime.UtcNow.AddSeconds(seconds);
        while (!yes()) { Require(DateTime.UtcNow < end, "waited in vain for " + what); Thread.Sleep(50); }
    }
    static bool Runs(int pid) { try { using (var p = Process.GetProcessById(pid)) return !p.HasExited; } catch (ArgumentException) { return false; } }

    sealed class Answer { public string Text; public bool Error; public double Seconds; }

    /// The caller's side of the bridge: calls may overlap, as Antigravity CLI makes them.
    sealed class Bridge : IDisposable {
        readonly Process process; readonly Dictionary<int, Dictionary<string, object>> back = new Dictionary<int, Dictionary<string, object>>();
        int next;
        public Bridge(Chat.McpServer seat) {
            process = Process.Start(new ProcessStartInfo(seat.Command, String.Join(" ", seat.Args.Select(a => "\"" + a + "\""))) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, StandardOutputEncoding = new UTF8Encoding(false) });
            new Thread(() => {
                string line;
                while ((line = process.StandardOutput.ReadLine()) != null) {
                    var one = Json.Deserialize<Dictionary<string, object>>(line);
                    lock (back) { back[Convert.ToInt32(one["id"])] = one; Monitor.PulseAll(back); }
                }
            }) { IsBackground = true }.Start();
        }
        void Send(object message) {
            byte[] bytes = new UTF8Encoding(false).GetBytes(Json.Serialize(message) + "\n");
            lock (process) { process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length); process.StandardInput.BaseStream.Flush(); }
        }
        public int Begin(string name, object arguments) {
            int id = Interlocked.Increment(ref next);
            Send(new { jsonrpc = "2.0", id, method = "tools/call", @params = new { name, arguments } });
            return id;
        }
        public void Cancel(int id) { Send(new { jsonrpc = "2.0", method = "notifications/cancelled", @params = new { requestId = id } }); }
        public Answer End(int id, int seconds) {
            var end = DateTime.UtcNow.AddSeconds(seconds);
            lock (back) {
                while (!back.ContainsKey(id)) { var left = end - DateTime.UtcNow; Require(left > TimeSpan.Zero, "no answer to call " + id); Monitor.Wait(back, left); }
                var result = At(back[id], "result");
                return new Answer { Error = true.Equals(At(result, "isError")), Text = String.Join("\n", ((IEnumerable)At(result, "content")).Cast<object>().Select(c => (string)At(c, "text"))) };
            }
        }
        public Answer Call(string name, object arguments, int seconds = 30) {
            var clock = Stopwatch.StartNew();
            var answer = End(Begin(name, arguments), seconds);
            answer.Seconds = clock.Elapsed.TotalSeconds;
            return answer;
        }
        public Answer Ask(string question, int seconds = 30) { return Call("ask_ai", new { tool = "claude", question }, seconds); }
        public void Dispose() { try { process.StandardInput.Close(); } catch (IOException) { } if (!process.WaitForExit(3000)) process.Kill(); }
    }

    static string IdIn(Answer answer) {
        var found = Regex.Match(answer.Text, "ask_id：(claude-[0-9a-f]{8})");
        Require(!answer.Error && answer.Text.Contains("仍在工作") && found.Success, "told that it is still at work, with its number: " + answer.Text);
        return found.Groups[1].Value;
    }

    public static int Main(string[] args) {
        if (args.Length == 3 && args[0] == Peers.Flag) return Peers.Bridge(args[1], args[2]);
        try { Run(args[0], args[1], Int32.Parse(args[2]), Int32.Parse(args[3])); return 0; }
        catch (Exception ex) { Console.WriteLine("FAIL: " + ex.Message + "\n" + ex.StackTrace); return 1; }
    }

    static void Run(string root, string claude, int wait, int work) {
        int limit = Math.Min(wait, Peers.AgyTimeoutSeconds);
        bool full = wait > Peers.AgyTimeoutSeconds;
        string folder = Path.Combine(root, "work"), self = System.Reflection.Assembly.GetEntryAssembly().Location;
        Directory.CreateDirectory(folder);
        log = Path.Combine(root, "peer.jsonl");
        Environment.SetEnvironmentVariable("STANDIN_PEER_LOG", log);
        string prompt = "【只读请教】同一项目里的另一位 AI（Claude Code）向你请教以下问题。";
        Func<string, string> request = text => Json.Serialize(new { type = "response_item", payload = new { type = "message", role = "user", content = new[] { new { type = "input_text", text } } } });
        string instructions = Json.Serialize(new { type = "response_item", metadata = new { history_sequence = 4 }, payload = new { type = "message", role = "user", content = new[] { new { text = "# AGENTS.md instructions" } } } });
        Require(Transcripts.ConsultationHead(instructions + "\n" + request(prompt), "codex") == true, "project instructions mistaken for a question");
        Require(Transcripts.ConsultationHead(request("<environment_context>") + "\n" + request(prompt), "codex") == true, "Codex peer mistaken for standalone");
        Require(Transcripts.ConsultationHead(request("独立问题") + "\n" + request(prompt), "codex") == false, "later quote hid independent chat");
        Require(Transcripts.ConsultationHead(request("<environment_context>"), "codex") == null, "empty history cached too soon");
        Require(Transcripts.ConsultationHead(Json.Serialize(new { type = "USER_INPUT", content = "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>" }), "agy") == true, "AGY peer mistaken for standalone");
        var cards = new List<Dictionary<string, object>>();
        var hooks = new Peers.CollabHooks { ConsultationCard = (parent, card) => { if (parent == "giver") lock (cards) cards.Add(card); } };
        Func<string, string, bool> hasCard = (ask, state) => { lock (cards) return cards.Any(c => (string)c["task_id"] == ask && (string)c["state"] == state && (string)c["kind"] == "consult" && (string)c["terminal"] == ""); };
        using (var peers = new Peers(Peers.PipeName(root), new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => t == "claude" ? claude : null), null, Path.Combine(root, "mcp"), self, wait, collab: hooks, models: new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null))) {
            var seat = peers.Offer("agy", folder, "giver");
            using (var bridge = new Bridge(seat)) {
                // Work that outlasts one call: told so in time, not stopped, and the whole answer fetched afterwards.
                var first = bridge.Ask("深读 " + work + " 秒，锁的边界", limit + 12);
                string id = IdIn(first);
                Require(hasCard(id, "running") && !hasCard(id, "completed"), "still working after the first call");
                lock (cards) Require(cards.Any(c => Convert.ToString(At(c, "note")).Contains("第 1 步")), "missing progress on parent");
                Require(first.Seconds >= limit - 1 && first.Seconds < limit + 8, "the call returned within its limit: " + first.Seconds);
                Require(first.Text.Contains("初步判断：锁的顺序可能有问题。") && first.Text.Contains("已做 1 步") && !first.Text.Contains("超时"), "what is written so far and the step: " + first.Text);
                Answer last; int fetched = 0;
                do { last = bridge.Call("ask_result", new { ask_id = id }, limit + 12); fetched++; } while (last.Text.Contains("仍在工作") && fetched < 10);
                Require(!last.Error && last.Text.StartsWith("claude只读回复（第 1 轮）") && last.Text.Contains("锁的边界"), "the whole answer: " + last.Text);
                Require(Log("stopped").Length == 0, "the AI asked was not stopped");
                Until(() => hasCard(id, "completed"), "consultation completed in place");
                Require(bridge.Call("ask_result", new { ask_id = id }).Text == last.Text, "an answer can be fetched again");
                int pid = Convert.ToInt32(At(Log("asked").Last(), "pid"));
                var follow = bridge.Ask("再问一句");
                Require(follow.Text.Contains("第 2 轮") && Convert.ToInt32(At(Log("asked").Last(), "pid")) == pid, "the same conversation goes on: " + follow.Text);
                Console.WriteLine("worked " + work + " s against a limit of " + limit + " s: told after " + first.Seconds.ToString("0.0") + " s, answered on fetch " + fetched);
                if (full) { seat.Dispose(); return; }

                // A long answer comes whole, a page at a time.
                var page = bridge.Ask("长回答");
                var whole = new StringBuilder(); int pages = 1;
                for (;; pages++) {
                    Require(Encoding.UTF8.GetByteCount(page.Text) <= Peers.AgyMaxAnswerBytes, "a page stays under Antigravity CLI's limit");
                    var more = Regex.Match(page.Text, "\n\n…（全文 .*ask_id 填 (claude-\\S+)，offset 填 (\\d+)）$");
                    whole.Append(more.Success ? page.Text.Substring(0, more.Index) + "\n" : page.Text);
                    if (!more.Success) break;
                    page = bridge.Call("ask_result", new { ask_id = more.Groups[1].Value, offset = Int32.Parse(more.Groups[2].Value) });
                }
                Require(pages > 2 && whole.ToString() == String.Join("\n", Enumerable.Range(1, 700).Select(n => "第 " + n + " 条：锁的边界说明🔒。")), "a long answer is put together from " + pages + " pages");

                // Two at once to the same AI: one after the other, each with its own answer.
                int a = bridge.Begin("ask_ai", new { tool = "claude", question = "深读 3 秒，甲" });
                Until(() => Log("asked").Any(e => ((string)At(e, "question")).EndsWith("甲")), "the first of two");
                var b = bridge.Ask("乙");
                string one = IdIn(bridge.End(a, 10)), two = b.Text.Contains("仍在工作") ? IdIn(b) : "";
                Require(bridge.Call("ask_result", new { ask_id = one }).Text.EndsWith("甲"), "the first keeps its answer");
                Require((two.Length > 0 ? bridge.Call("ask_result", new { ask_id = two }) : b).Text.EndsWith("乙"), "the second has its own");

                // Given up by the asker: stopped, what was written is kept, and the next question is not taken for stopped.
                id = IdIn(bridge.Ask("深读 60 秒，丙"));
                var given = bridge.Call("ask_result", new { ask_id = id, stop = true });
                Until(() => hasCard(id, "cancelled"), "consultation cancellation visible");
                Require(given.Error && given.Text.Contains("请教已取消") && given.Text.Contains("初步判断"), "given up with what was written: " + given.Text);
                Require(Log("stopped").Length == 1 && bridge.Ask("丁").Text.EndsWith("丁"), "stopped once, and the next one is answered");

                // A cancelled fetch leaves the work alone; a cancelled first call, whose number nobody has, ends it.
                id = IdIn(bridge.Ask("深读 4 秒，戊"));
                int fetch = bridge.Begin("ask_result", new { ask_id = id });
                Thread.Sleep(300); bridge.Cancel(fetch);
                do { last = bridge.Call("ask_result", new { ask_id = id }); } while (last.Text.Contains("仍在工作"));
                Require(!last.Error && last.Text.EndsWith("戊") && Log("stopped").Length == 1, "a cancelled fetch does not stop the work: " + last.Text);
                int cancelled = bridge.Begin("ask_ai", new { tool = "claude", question = "深读 60 秒，己" });
                Until(() => Log("asked").Any(e => ((string)At(e, "question")).EndsWith("己")), "the question to be cancelled");
                bridge.Cancel(cancelled);
                Until(() => Log("stopped").Length == 2, "a cancelled question to be stopped");

                // The asker's turn is stopped by its person.
                id = IdIn(bridge.Ask("深读 60 秒，庚"));
                seat.Stopped();
                Until(() => Log("stopped").Length == 3, "the question of a stopped conversation to be stopped");
                Require(bridge.Call("ask_result", new { ask_id = id }).Error, "and it is told as ended");

                // A real failure reads as one, with what was written.
                var crashed = bridge.Ask("深读 60 秒，中途退出");
                Require(crashed.Error && crashed.Text.Contains("未能完成回答") && !crashed.Text.Contains("仍在工作") && crashed.Text.Contains("初步判断"), "a failure is told as one: " + crashed.Text);
                Require(bridge.Call("ask_result", new { ask_id = "claude-00000000" }).Error, "an unknown number is refused");

                // The conversation that asked is closed: the one it asked ends with it.
                IdIn(bridge.Ask("深读 60 秒，辛"));
                pid = Convert.ToInt32(At(Log("asked").Last(), "pid"));
                Require(Runs(pid), "at work until then");
                seat.Dispose();
                Until(() => !Runs(pid), "the AI asked to end with the conversation");
            }
        }
        // No sign of life for long: taken to be stuck.
        using (var stuck = new Consultations(folder, "agy", (tool, launcher, dir, model, effort, heard) => Chat.Open(tool, launcher, dir, "", false, "read", heard), TimeSpan.FromSeconds(2))) {
            var question = stuck.Begin("claude", claude, "深读 60 秒，壬", false, "", "", 20);
            Require(Consultations.Wait(question, CancellationToken.None) && Consultations.Page(question, 0, 9000).Contains("没有任何动静"), "a stuck one is ended: " + Consultations.Page(question, 0, 9000));
        }
        string shown;
        Require(Peers.OwnTool("mcp__remote_ai__ask_result") == Peers.ResultToolName && Peers.StepOf(Peers.ResultToolName, new Dictionary<string, object> { { "ask_id", "claude-1a2b3c4d" } }, out shown) == "等待 Claude Code 的回答", "the step's title");
        Console.WriteLine("consultations: long work, pages, order, giving up, cancelling, stopping, failing, closing and stuck ones ok");
    }
}
