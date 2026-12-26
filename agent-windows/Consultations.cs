using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// The questions one conversation has put to other AIs (`ask_ai` and `ask_result` of Peers.cs). Each is worked on by a
/// thread of its own for as long as the AI asked needs; a call only waits for it. A call that has waited as long as its
/// tool lets it (Antigravity CLI ends an MCP call at 180 seconds) returns the question's number, and the answer is
/// fetched with that number later. What ends a question early: the conversation that asked is stopped or closed, it
/// gives the question up, or the AI asked shows no sign of life for `quiet`.
public sealed class Consultations : IDisposable {
    /// Opens the read-only conversation a question is put to; its events go to the given listener.
    public delegate Chat Opener(string tool, string launcher, string folder, string model, string effort, Action<string> heard);

    /// How long without any event from the AI asked before it is taken to be stuck.
    public static readonly TimeSpan DefaultQuiet = TimeSpan.FromMinutes(30);
    /// How many answered questions are kept, so that an answer lost on its way can be fetched again.
    const int KeptAnswers = 20;
    const int PartialBytes = 3000;
    static readonly TimeSpan StopPatience = TimeSpan.FromSeconds(10);

    /// One read-only conversation, kept for follow-ups. Its questions are answered in the order they were asked.
    sealed class Context {
        public readonly List<Question> Line = new List<Question>();
        public Chat Chat;
        public int Turns;
        public volatile Question Current;
        public void Heard(string line) { var question = Current; if (question != null) question.Heard(line); }
    }

    public sealed class Question {
        internal string Tool = "", Launcher = "", Text = "", Model = "", Effort = "";
        internal bool Fresh;
        internal int WaitSeconds;
        internal readonly ManualResetEventSlim Ended = new ManualResetEventSlim(false);
        internal volatile string StopWhy = "";
        internal bool Ok;
        internal string Result = "";
        readonly object gate = new object();
        readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
        readonly List<string> order = new List<string>();
        readonly Dictionary<string, StringBuilder> texts = new Dictionary<string, StringBuilder>();
        readonly DateTime asked = DateTime.UtcNow;
        DateTime alive = DateTime.UtcNow;
        int steps; string step = "";

        public string Id { get; internal set; }
        public string Label { get { return RemoteCli.Tool.LabelOf(Tool); } }
        internal bool Stopping { get { return StopWhy.Length > 0; } }

        /// An event of the conversation that answers: what it has written so far, and the step it is at.
        internal void Heard(string line) {
            Dictionary<string, object> e;
            lock (gate) {
                alive = DateTime.UtcNow;
                try { e = json.Deserialize<Dictionary<string, object>>(line); } catch (ArgumentException) { return; } catch (InvalidOperationException) { return; }
                if (e == null) return;
                string kind = Word(e, "t"), id = Word(e, "id"), text = Word(e, "text");
                if (kind == "item" && Word(e, "kind") == "step") { steps++; step = text; }
                else if ((kind == "item" && Word(e, "kind") == "text") || kind == "set") {
                    if (!texts.ContainsKey(id)) { order.Add(id); texts[id] = new StringBuilder(); }
                    texts[id].Clear().Append(text);
                } else if (kind == "more" && texts.ContainsKey(id)) texts[id].Append(text);
            }
        }
        static string Word(Dictionary<string, object> from, string key) { object v; return from.TryGetValue(key, out v) ? v as string ?? "" : ""; }

        internal void Touch() { lock (gate) alive = DateTime.UtcNow; }
        internal int Steps { get { lock (gate) return steps; } }
        internal Dictionary<string, object> Card(string state) {
            lock (gate) {
                var card = new Dictionary<string, object> {
                    { "t", "task" }, { "kind", "consult" }, { "id", "consult-" + Id }, { "task_id", Id },
                    { "tool", Tool }, { "title", "只读请教" }, { "terminal", "" }, { "state", state },
                    { "started", new DateTimeOffset(asked).ToUnixTimeMilliseconds() },
                    { "question", ProcessText.TruncateSafe(Text, 500) }
                };
                if (Ended.IsSet) {
                    card["ended"] = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    card[Ok ? "said" : "error"] = ProcessText.TruncateSafe(Result, 500);
                } else card["note"] = state == "queued" ? "等待上一条请教结束" : steps == 0 ? "正在查看问题"
                    : "第 " + steps + " 步 · " + ProcessText.TruncateSafe(step.Replace('\n', ' '), 120);
                return card;
            }
        }
        internal TimeSpan Silence { get { lock (gate) return DateTime.UtcNow - alive; } }
        internal string Partial { get { lock (gate) return String.Join("\n\n", order.Select(id => texts[id].ToString().Trim()).Where(t => t.Length > 0)); } }
        internal string Progress {
            get {
                lock (gate) {
                    int spent = (int)(DateTime.UtcNow - asked).TotalSeconds;
                    return "已用 " + (spent >= 60 ? spent / 60 + " 分 " : "") + spent % 60 + " 秒"
                        + (steps > 0 ? "，已做 " + steps + " 步，最近一步：" + ProcessText.TruncateSafe(step.Replace('\n', ' '), 120) : "");
                }
            }
        }
        internal void End(bool ok, string result) {
            lock (gate) {
                if (Ended.IsSet) return;
                Ok = ok; Result = result;
                Ended.Set();
            }
        }
        /// An end without an answer: why, and what had been written until then.
        internal void Fail(string why) {
            string partial = Partial;
            End(false, why + (partial.Length > 0 ? "\n\n中断前已写出的部分：\n" + partial : ""));
        }
    }

    readonly string folder, callerTool;
    readonly Opener open;
    readonly Action<Dictionary<string, object>> show;
    readonly TimeSpan quiet;
    readonly object gate = new object();
    readonly Dictionary<string, Context> contexts = new Dictionary<string, Context>();
    readonly List<Question> questions = new List<Question>();
    bool closed;

    public Consultations(string folder, string callerTool, Opener open, TimeSpan? quiet = null, Action<Dictionary<string, object>> show = null) {
        this.folder = folder; this.callerTool = callerTool; this.open = open; this.quiet = quiet ?? DefaultQuiet; this.show = show;
    }

    /// Puts a question to an AI and returns at once; null when the conversation that asks has ended. The same tool, model
    /// and effort go on with the same conversation unless `fresh`. `waitSeconds`: how long one call of the asker waits.
    public Question Begin(string tool, string launcher, string text, bool fresh, string model, string effort, int waitSeconds) {
        var question = new Question { Id = tool + "-" + Guid.NewGuid().ToString("N").Substring(0, 8), Tool = tool, Launcher = launcher, Text = text, Fresh = fresh, Model = model, Effort = effort, WaitSeconds = waitSeconds };
        Context context; bool queued;
        lock (gate) {
            if (closed) return null;
            string key = tool + "|" + model + "|" + effort;
            if (!contexts.TryGetValue(key, out context)) contexts[key] = context = new Context();
            foreach (var old in questions.Where(q => q.Ended.IsSet).Take(Math.Max(0, questions.Count(q => q.Ended.IsSet) - KeptAnswers + 1)).ToArray()) questions.Remove(old);
            questions.Add(question);
            lock (context.Line) { queued = context.Line.Count > 0; context.Line.Add(question); }
        }
        if (queued) Show(question, "queued");
        new Thread(() => Run(context, question)) { IsBackground = true, Name = "consultation" }.Start();
        return question;
    }

    public Question Of(string id) {
        id = (id ?? "").Trim();
        lock (gate) return questions.FirstOrDefault(q => String.Equals(q.Id, id, StringComparison.OrdinalIgnoreCase));
    }

    /// Gives a question up: the AI asked is stopped, what it has written is kept.
    public void Stop(Question question, string why) { if (!question.Ended.IsSet) question.StopWhy = why; }
    /// Gives up every question still open.
    public void StopAll(string why) {
        Question[] open;
        lock (gate) open = questions.Where(q => !q.Ended.IsSet).ToArray();
        foreach (var question in open) Stop(question, why);
    }

    public void Dispose() {
        Chat[] chats;
        lock (gate) {
            if (closed) return;
            closed = true;
            chats = contexts.Values.Select(c => c.Chat).Where(c => c != null).ToArray();
        }
        StopAll("原对话已结束");
        foreach (var chat in chats) { try { chat.Dispose(); } catch (Exception) { } }
    }

    void Show(Question question, string state) {
        if (show != null) show(question.Card(state));
    }

    void Run(Context context, Question question) {
        try {
            if (Turn(context, question)) {
                Show(question, "running");
                Consult(context, question);
            }
        } catch (Exception ex) {
            question.Fail(question.Label + " 未能完成回答：" + ex.Message);
        } finally {
            if (context.Current == question) context.Current = null;
            lock (context.Line) { context.Line.Remove(question); Monitor.PulseAll(context.Line); }
            question.Fail("请教已取消" + (question.Stopping ? "：" + question.StopWhy : ""));
            Show(question, question.Ok ? "completed" : question.Stopping ? "cancelled" : "failed");
        }
    }
    /// Waits for the questions asked before it in the same conversation; false when it is given up meanwhile.
    static bool Turn(Context context, Question question) {
        lock (context.Line) {
            while (context.Line[0] != question) {
                if (question.Stopping) return false;
                Monitor.Wait(context.Line, 200);
            }
        }
        return !question.Stopping;
    }

    void Consult(Context context, Question question) {
        string label = question.Label;
        if (question.Fresh) Reset(context);
        if (context.Chat == null || context.Chat.Closed) {
            Reset(context);
            Chat opened;
            try { opened = open(question.Tool, question.Launcher, folder, question.Model, question.Effort, context.Heard); }
            catch (Exception ex) { question.Fail("未能启动 " + label + "：" + ex.Message); return; }
            lock (gate) context.Chat = opened;
        }
        // A conversation that closed while this one was being opened did not see it to end it.
        bool gone; lock (gate) gone = closed;
        if (gone) { Reset(context); return; }

        var chat = context.Chat;
        string prompt = Prompt(context, question);
        context.Turns++;
        question.Touch();
        context.Current = question;
        using (var done = new ManualResetEventSlim(false)) {
            string how = "", said = "";
            Action<string, string> turned = (h, s) => { how = h; said = s ?? ""; try { done.Set(); } catch (ObjectDisposedException) { } };
            chat.Turned += turned;
            try {
                try { chat.Say(prompt, null); }
                catch (Exception ex) { Reset(context); question.Fail(label + " 没有收下问题：" + ex.Message); return; }
                int shownSteps = 0;
                while (!done.Wait(200)) {
                    int steps = question.Steps;
                    if (steps != shownSteps) { shownSteps = steps; Show(question, "running"); }
                    if (question.Stopping) {
                        // The end of the stopped turn is waited for here, or the next question would take it for its own.
                        try { chat.Stop(); } catch (Exception) { }
                        if (chat.Closed || !done.Wait(StopPatience)) Reset(context);
                        return;
                    }
                    if (chat.Closed) {
                        Reset(context);
                        question.Fail(label + " 未能完成回答：" + (String.IsNullOrEmpty(chat.LastError) ? "已提前退出" : chat.LastError));
                        return;
                    }
                    if (question.Silence >= quiet) {
                        Reset(context);
                        question.Fail(label + " 连续 " + Math.Max(1, (int)quiet.TotalMinutes) + " 分钟没有任何动静，已停止");
                        return;
                    }
                }
            } finally { chat.Turned -= turned; }
            if (how != "done") {
                if (chat.Closed) Reset(context);
                question.Fail(label + " 未能完成回答：" + (!String.IsNullOrEmpty(chat.LastError) ? chat.LastError : how == "stopped" ? "被停止" : "执行出错"));
            } else if (said.Trim().Length == 0) question.Fail(label + " 没有给出文字回答");
            else question.End(true, said.Trim());
        }
    }

    string Prompt(Context context, Question question) {
        if (context.Turns > 0) return "【继续请教】\n" + question.Text;
        string snapshot = WorkspaceSnapshot.Build(folder);
        return FirstPrompt + RemoteCli.Tool.LabelOf(callerTool) + "）向你请教以下问题。请只读查看所需文件并直接给出简明、具体、可操作的意见；不要修改任何文件，不要执行会改动状态的命令，也不要等待额外确认。\n"
            + "时间安排：对方每次等待约 " + question.WaitSeconds + " 秒，简单的问题请在这之内答完。需要深入查看时可以继续，不会被打断：先写一两句初步判断，再接着查，最后一条消息给出完整回答。"
            + (snapshot.Length > 0 ? "\n\n【工作区快照（只读）】\n" + snapshot : "") + "\n\n" + question.Text;
    }
    internal const string FirstPrompt = "【只读请教】同一项目里的另一位 AI（";

    void Reset(Context context) {
        Chat chat;
        lock (gate) { chat = context.Chat; context.Chat = null; context.Turns = 0; }
        if (chat != null) { try { chat.Dispose(); } catch (Exception) { } }
    }

    // ---- what a call is told
    /// Waits for the end of a question, at most as long as one call may; false when it is still being worked on.
    public static bool Wait(Question question, CancellationToken cancel) {
        return question.Ended.Wait(TimeSpan.FromSeconds(question.WaitSeconds), cancel);
    }
    public static string StillWorking(Question question) {
        string partial = question.Partial;
        return "【对方仍在工作，没有被打断】" + question.Label + " 还没答完（" + question.Progress + "）。ask_id：" + question.Id + "\n"
            + "请调用 ask_result，ask_id 填 " + question.Id + "，它会等到对方答完再返回；仍未答完就再调用一次。不要重复提问，拿到完整回答前不要当作对方已经答复。"
            + (partial.Length > 0 ? "\n\n目前已写出的部分（未完）：\n" + ProcessText.FoldHeadTailUtf8(partial, PartialBytes) : "");
    }
    /// The result from `offset` on, as much of it as fits `maxBytes` of UTF-8, and how to fetch what follows.
    public static string Page(Question question, int offset, int maxBytes) {
        string text = question.Result;
        offset = Math.Max(0, Math.Min(offset, text.Length));
        if (offset > 0 && offset < text.Length && Char.IsLowSurrogate(text[offset])) offset--;
        string rest = text.Substring(offset);
        if (Encoding.UTF8.GetByteCount(rest) <= maxBytes) return rest;
        string part = ProcessText.SliceUtf8Bytes(rest, maxBytes - 300);
        int line = part.LastIndexOf('\n');
        if (line > part.Length / 2) part = part.Substring(0, line + 1);
        int next = offset + part.Length;
        return part.TrimEnd() + "\n\n…（全文 " + text.Length + " 字，以上到第 " + next + " 字。取后文：调用 ask_result，ask_id 填 " + question.Id + "，offset 填 " + next + "）";
    }
}
}
