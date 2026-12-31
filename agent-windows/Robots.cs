using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Robots: a standing piece of work given to one AI in one project, done by itself at its time (Timing.cs) or when its
/// owner says so. Unlike a question asked at a time (Schedules.cs), which needs a conversation that is open, a robot
/// begins its own. This keeps the robots and what came of each run (one file of the data folder, encrypted for the
/// Windows account), says what is due, words what the AI is told, and follows a run until its turn is over; beginning
/// and ending conversations is the agent's (Hands). It may be allowed to give work to other AIs: that is
/// Delegations.cs, which asks `CrewOf` whom this one may give work to.
public sealed class Robots {
    public const int Most = 20, MostAtOnce = 3, MostRuns = 20, WordChars = 4000, ResultChars = 4000, NameChars = 40;
    /// How late one with an hour is still begun (the computer was off or asleep at its time); later it is let pass.
    static readonly TimeSpan Grace = TimeSpan.FromHours(12);
    /// How long the conversation of a run that had something to say stays open for an answer.
    static readonly TimeSpan Lingers = TimeSpan.FromMinutes(30);
    const int MostNudges = 2;
    /// What the AI answers with, and nothing else, where there is nothing its owner needs to know.
    public const string Nothing = "NO_REPLY";

    /// One run. State: running, done, quiet (nothing to tell), failed, stopped, skipped (it did not begin).
    public sealed class Run {
        public string State = "running", Trigger = "time", Tool = "", Session = "", Terminal = "", Note = "", Result = "";
        public long At, Ended;
        public int Times = 1;           // skipped again and again for the same reason: kept as one
        internal int Nudged;
        internal bool Cut;              // it was at work when this program stopped
        internal Run Copy() { return (Run)MemberwiseClone(); }
    }
    public sealed class Robot : Timing {
        public string Id = "", Name = "", Tool = "", Model = "", Effort = "", Dir = "", Text = "";
        /// Read: it changes nothing. Quiet: it may say that there is nothing to tell. Keep: every run goes on in the same conversation.
        public bool Read, Quiet, Keep;
        public string[] Crew = new string[0];       // the AIs it may give work to
        public string Session = "";                 // its last conversation, gone on with where `Keep`
        public string Left = "";                    // the terminal of its last run, while that is still open for an answer
        public int Count;
        public List<Run> Runs = new List<Run>();    // the newest first
        internal Run Working { get { return Runs.FirstOrDefault(r => r.State == "running"); } }
        internal Robot Copy() { var copy = (Robot)MemberwiseClone(); copy.Days = (int[])Days.Clone(); copy.Crew = (string[])Crew.Clone(); copy.Runs = Runs.Select(r => r.Copy()).ToList(); return copy; }
    }
    public sealed class Opening { public string Terminal = "", Tool = "", Model = "", Effort = "", Dir = "", Session = "", Title = "", Words = ""; public bool Read, Commands; }
    /// What the agent does for a robot. What it refuses is thrown with words for the owner.
    public sealed class Hands {
        public Action<Opening> Begin;                       // a conversation under the terminal number given
        public Func<string, string, string> Holding;        // tool, session -> the phone's idle terminal that has it, "" where nothing has; refuses where it is in use
        public Action<string, string> Say;                  // terminal, words
        public Func<string, string> StateOf, SessionOf;     // terminal -> idle, busy, confirm, "" for gone; its conversation
        public Func<string, bool> Pending;                  // terminal -> work it gave out is not over
        public Action<string> Stop, Close;
    }
    readonly string file;
    readonly Hands hands;
    readonly object gate = new object();                    // (never held while a hand is used: the agent has a lock of its own)
    readonly List<Robot> items = new List<Robot>();
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
    public event Action Changed;
    /// The time, by this computer's clock.
    public Func<DateTime> Clock = () => DateTime.Now;
    long Now { get { return Timing.Ms(Clock().ToUniversalTime()); } }

    // ---- what is kept
    public Robots(string file, Hands hands) {
        this.file = file; this.hands = hands;
        if (file == null || !File.Exists(file)) return;
        try {
            string text = Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(file), null, DataProtectionScope.CurrentUser));
            foreach (var kept in ((IEnumerable)json.DeserializeObject(text)).OfType<Dictionary<string, object>>()) {
                var robot = Read(kept);
                if (robot != null) items.Add(robot);
            }
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (CryptographicException) { } catch (ArgumentException) { } catch (InvalidOperationException) { } catch (InvalidCastException) { } catch (NullReferenceException) { }
    }
    static string Word(IDictionary<string, object> from, string name) { object value; return from.TryGetValue(name, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : ""; }
    static long Number(IDictionary<string, object> from, string name) { long value; return Int64.TryParse(Word(from, name), out value) ? value : 0; }
    static bool Flag(IDictionary<string, object> from, string name) { return Word(from, name) == "True"; }
    static IEnumerable<object> Many(IDictionary<string, object> from, string name) { object value; return from.TryGetValue(name, out value) && value is IEnumerable && !(value is string) ? ((IEnumerable)value).Cast<object>() : new object[0]; }
    static Robot Read(Dictionary<string, object> kept) {
        object days;
        var robot = new Robot { Id = Word(kept, "id"), Name = Word(kept, "name"), Tool = Word(kept, "tool"), Model = Word(kept, "model"), Effort = Word(kept, "effort"), Dir = Word(kept, "dir"), Text = Word(kept, "text"),
            Read = Flag(kept, "read"), Quiet = Flag(kept, "quiet"), Keep = Flag(kept, "keep"), Crew = Many(kept, "crew").Select(Convert.ToString).ToArray(), Session = Word(kept, "session"), Left = Word(kept, "left"), Count = (int)Number(kept, "runs"),
            Kind = Word(kept, "kind"), Time = Word(kept, "time"), At = Number(kept, "at"), Next = Number(kept, "next"), Minutes = (int)Number(kept, "minutes"), On = Flag(kept, "on"),
            Days = Timing.WeekDays(kept.TryGetValue("days", out days) ? days : null) ?? new int[0] };
        foreach (var one in Many(kept, "history").OfType<Dictionary<string, object>>())
            robot.Runs.Add(new Run { State = Word(one, "state"), Trigger = Word(one, "trigger"), Tool = Word(one, "tool"), Session = Word(one, "session"), Terminal = Word(one, "terminal"), Note = Word(one, "note"), Result = Word(one, "result"),
                At = Number(one, "at"), Ended = Number(one, "ended"), Times = Math.Max(1, (int)Number(one, "times")), Cut = Word(one, "state") == "running" });
        return ValidId(robot.Id) ? robot : null;
    }
    static bool ValidId(string id) { return Regex.IsMatch(id ?? "", @"\A[a-f0-9]{16,32}\z"); }
    void Save() {
        if (file == null) return;
        var all = items.Select(r => { var one = Plain(r); one["session"] = r.Session; one["left"] = r.Left; one["history"] = r.Runs.Select(run => Told(run, true)).ToArray(); return one; }).ToArray();
        string fresh = file + ".new";
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(file));
            File.WriteAllBytes(fresh, ProtectedData.Protect(Encoding.UTF8.GetBytes(json.Serialize(all)), null, DataProtectionScope.CurrentUser));
            if (File.Exists(file)) File.Replace(fresh, file, null); else File.Move(fresh, file);
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (CryptographicException) { }
    }
    void Tell() { var told = Changed; if (told != null) { try { told(); } catch { } } }

    // ---- what the phone is told
    static Dictionary<string, object> Plain(Robot r) {
        var one = new Dictionary<string, object> { { "id", r.Id }, { "name", r.Name }, { "tool", r.Tool }, { "model", r.Model }, { "effort", r.Effort }, { "dir", r.Dir }, { "text", r.Text },
            { "read", r.Read }, { "quiet", r.Quiet }, { "keep", r.Keep }, { "crew", r.Crew.Clone() }, { "runs", r.Count } };
        r.Write(one);
        return one;
    }
    static Dictionary<string, object> Told(Run run, bool whole) {
        var one = new Dictionary<string, object> { { "at", run.At }, { "ended", run.Ended }, { "state", run.State }, { "trigger", run.Trigger }, { "tool", run.Tool }, { "session", run.Session }, { "terminal", run.Terminal }, { "note", run.Note }, { "times", run.Times } };
        if (whole) one["result"] = run.Result;
        return one;
    }
    /// One with how it stands: `state` idle, running or confirm (its run waits for the owner's word); `last` its newest run.
    Dictionary<string, object> Shown(Robot r) {
        var run = r.Working;
        var one = Plain(r);
        one["state"] = run == null ? "idle" : hands.StateOf(run.Terminal) == "confirm" ? "confirm" : "running";
        one["last"] = r.Runs.Count == 0 ? null : Told(r.Runs[0], false);
        return one;
    }
    public Dictionary<string, object>[] All() {
        Robot[] all;
        lock (gate) all = items.Select(r => r.Copy()).ToArray();
        return all.Select(Shown).ToArray();
    }
    /// The runs of one, the newest first, each with its whole answer.
    public Dictionary<string, object>[] History(string id) { return Find(id).Runs.Select(run => Told(run, true)).ToArray(); }
    Robot Find(string id) {
        lock (gate) {
            var robot = items.FirstOrDefault(r => r.Id == id);
            if (robot == null) throw new ArgumentException("没有找到这个自动任务");
            return robot.Copy();
        }
    }
    /// Whom the conversation of a run may give work to; null where a terminal is no robot's.
    public Crew.Seat[] CrewOf(string terminal) {
        lock (gate) {
            var robot = items.FirstOrDefault(r => r.Working != null && r.Working.Terminal == terminal);
            return robot == null ? null : robot.Crew.Select(tool => new Crew.Seat { Tool = tool }).ToArray();
        }
    }
    /// Whether one is at work, or due within `ms`.
    public bool Soon(long ms) { lock (gate) return items.Any(r => r.Working != null || r.On && r.Next > 0 && r.Next - Now < ms); }

    // ---- what the phone does
    /// Sets one: a new one under a new number, or the one of that number anew. Says in words what is wrong with it.
    public Dictionary<string, object> Set(IDictionary<string, object> given) {
        var robot = new Robot { Id = Word(given, "id"), Name = Regex.Replace(Word(given, "name"), @"\s+", " ").Trim(), Tool = Word(given, "tool"), Model = Word(given, "model").Trim(), Dir = Word(given, "dir"), Text = Word(given, "text").Trim(),
            Read = Flag(given, "read"), Quiet = Flag(given, "quiet"), Keep = Flag(given, "keep"), Effort = Models.CleanEffort(Word(given, "effort")),
            Crew = Many(given, "crew").Select(Convert.ToString).Distinct().ToArray() };
        if (!ValidId(robot.Id)) throw new ArgumentException("编号无效");
        if (robot.Name.Length == 0 || robot.Name.Length > NameChars) throw new ArgumentException("名称需为 1 至 " + NameChars + " 字");
        if (robot.Text.Length == 0 || robot.Text.Length > WordChars) throw new ArgumentException("要做的事需为 1 至 " + WordChars + " 字");
        if (robot.Dir.Length == 0) throw new ArgumentException("请选择项目");
        foreach (string tool in new[] { robot.Tool }.Concat(robot.Crew)) { var kind = Tool.Of(tool); if (kind == null || !kind.Chats) throw new ArgumentException("工具无效"); }
        if (robot.Model.Length > 0 && !Models.Valid(robot.Model)) throw new ArgumentException("模型名称无效");
        if (robot.Read && robot.Crew.Length > 0) throw new ArgumentException("只读的自动任务不能指挥其他 AI");
        robot.Take(given, Clock());
        lock (gate) {
            int known = items.FindIndex(r => r.Id == robot.Id);
            if (known < 0 && items.Count >= Most) throw new InvalidOperationException("最多保存 " + Most + " 个自动任务");
            if (known < 0) items.Add(robot);
            else {
                var before = items[known];
                robot.Runs = before.Runs; robot.Count = before.Count; robot.Left = before.Left;
                if (robot.Tool == before.Tool && robot.Dir == before.Dir && robot.Read == before.Read) robot.Session = before.Session;       // (else its next run begins anew)
                items[known] = robot;
            }
            Save();
            robot = robot.Copy();
        }
        Tell();
        return Shown(robot);
    }
    public void Remove(string id) {
        string left;
        lock (gate) {
            var robot = items.FirstOrDefault(r => r.Id == id);
            if (robot == null) throw new ArgumentException("没有找到这个自动任务");
            if (robot.Working != null) throw new InvalidOperationException("自动任务正在执行，请先停止");
            left = robot.Left;
            items.Remove(robot); Save();
        }
        if (left.Length > 0) try { hands.Close(left); } catch (Exception) { }
        Tell();
    }
    /// Begun by its owner, whatever its time says.
    public Dictionary<string, object> RunNow(string id) {
        if (Find(id).Working != null) throw new InvalidOperationException("自动任务正在执行");
        string refused = Launch(id, "hand");
        if (refused != null) throw new InvalidOperationException(refused);
        return Shown(Find(id));
    }
    public void Stop(string id) {
        var run = Find(id).Working;
        if (run == null) throw new InvalidOperationException("自动任务没有在执行");
        hands.Stop(run.Terminal);       // (the turn that ends then ends the run)
    }

    // ---- when it is time
    /// Begins what is due, and sees to runs whose conversation is gone and to conversations left open long enough.
    public void Step() {
        var begin = new List<string>(); bool changed = false;
        long at = Now;
        lock (gate) {
            int working = items.Count(r => r.Working != null);
            foreach (var robot in items.Where(r => r.On && r.Next > 0 && r.Next <= at)) {
                if (robot.Working != null) Skip(robot, at, "上一次还没有结束");
                else if (robot.Kind != Timing.Every && at - robot.Next > Grace.TotalMilliseconds) Skip(robot, at, "电脑当时没有运行，已错过");
                else if (working >= MostAtOnce) continue;       // it stays due until another is done
                else { begin.Add(robot.Id); working++; }
                robot.Pass(Clock()); changed = true;
            }
            if (changed) Save();
        }
        foreach (string id in begin) Launch(id, "time");
        if (changed) Tell();
        Sweep();
    }
    static void Skip(Robot robot, long at, string why) {
        var last = robot.Runs.FirstOrDefault(r => r.State != "running");
        if (last != null && last.State == "skipped" && last.Note == why && robot.Runs.IndexOf(last) <= 1) { last.Times++; last.Ended = at; return; }
        Add(robot, new Run { State = "skipped", Note = why, Tool = robot.Tool, At = at, Ended = at });
    }
    static void Add(Robot robot, Run run) {
        robot.Runs.Insert(robot.Working == null || run.State == "running" ? 0 : 1, run);        // (the one at work stays in front)
        if (robot.Runs.Count > MostRuns) robot.Runs.RemoveRange(MostRuns, robot.Runs.Count - MostRuns);
    }
    /// Begins a run. Returns why it could not, in words, or null.
    string Launch(string id, string trigger) {
        Robot robot; Run run; string left, before;
        lock (gate) {
            var kept = items.First(r => r.Id == id);
            before = kept.Runs.Where(r => r.State == "done").Select(r => When(r.At) + "：\n" + r.Result).FirstOrDefault() ?? "";
            run = new Run { Trigger = trigger, Tool = kept.Tool, At = Now, Terminal = Guid.NewGuid().ToString("N") };
            left = kept.Left; kept.Left = ""; kept.Count++;
            Add(kept, run); Save();
            robot = kept.Copy();
        }
        try {
            string session = robot.Keep ? robot.Session : "", held = session.Length > 0 ? hands.Holding(robot.Tool, session) : "";
            if (left.Length > 0 && left != held) hands.Close(left);
            string words = Words(robot, trigger, Clock(), session.Length > 0 ? "" : before);
            if (held.Length > 0) { lock (gate) { run.Terminal = held; Save(); } hands.Say(held, words); }
            else hands.Begin(new Opening { Terminal = run.Terminal, Tool = robot.Tool, Model = robot.Model, Effort = robot.Effort, Dir = robot.Dir, Session = session, Title = robot.Name, Words = words, Read = robot.Read, Commands = robot.Crew.Length > 0 });
            Tell();
            return null;
        } catch (Exception problem) {
            string why = problem is ArgumentException || problem is InvalidOperationException ? problem.Message : "没有启动";
            End(run.Terminal, "failed", why, "", "");
            return why;
        }
    }
    static string When(long ms) { return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddMilliseconds(ms).ToLocalTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture); }
    /// What the AI is told: its work as its owner wrote it, that nobody sits there, what came of the last run, and how to end.
    public static string Words(Robot robot, string trigger, DateTime now, string before) {
        var said = new StringBuilder("【自动任务】这是自动任务“" + robot.Name + "”，现在是 " + now.ToLocalTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture) + "，" + (trigger == "time" ? "按设定的时间自动执行。" : "由我手动启动。") + "\n\n我的要求：\n" + robot.Text + "\n");
        if (before.Length > 0) said.Append("\n上一次执行的结果，供对照，不必重复其中没有变化的内容：\n" + ProcessText.FoldHeadTail(before, 1600) + "\n");
        if (robot.Crew.Length > 0) said.Append("\n你可以用 Remote AI 的 delegate_task 把适合的部分交给下列 AI，结果会自动送回，由你核对后汇总：\n" + String.Join("\n", robot.Crew.Select(tool => "- " + tool + "（" + Tool.LabelOf(tool) + "）" + Strength(tool))) + "\n");
        said.Append("\n执行方式：\n- 我不在电脑旁，直接做完，不要中途反问。需要我决定的事写进结果。\n- " + (robot.Read ? "这次只读，不修改任何文件。" : "只做要求里的事，不提交、不推送、不发布，除非要求里写明。") + "\n- 最后一条回复就是结果，先写结论，再写依据，方便在手机上看。");
        if (robot.Quiet) said.Append("\n- 如果检查后没有需要我知道的内容，最后一条回复只写 " + Nothing + "，不写其他文字。");
        return said.ToString();
    }
    static string Strength(string tool) { string said = Crew.StrengthOf(tool); return said.Length > 0 ? "：" + said : ""; }

    // ---- how a run goes
    /// A turn of a conversation ended (RemoteCliAgent.Heard, before the tasks hear of it: what is owed to it is not told yet).
    public void Turned(string terminal, string how, string said) {
        Run run; bool quiet;
        lock (gate) {
            var robot = items.FirstOrDefault(r => r.Working != null && r.Working.Terminal == terminal);
            if (robot == null) return;
            run = robot.Working; quiet = robot.Quiet;
        }
        said = (said ?? "").Trim();
        if (how == "done" && hands.Pending(terminal)) return;           // the results of what it gave out come yet
        if (how == "done" && Teams.QuotaStop(said)) how = "failed";
        if (how == "done" && Delegations.Progress(said) && run.Nudged < MostNudges) {
            run.Nudged++;
            try { hands.Say(terminal, "【自动任务】请等当前操作返回，做完后给出最终结果。确实无法继续时，写明原因。"); return; } catch (Exception) { }
        }
        string session = "";
        try { session = hands.SessionOf(terminal) ?? ""; } catch (Exception) { }
        // (a conversation that failed for another reason than its account may not open again: the next run begins anew)
        if (how == "failed" && !Teams.IsQuotaError(said)) lock (gate) { var robot = items.FirstOrDefault(r => r.Working == run); if (robot != null) robot.Session = ""; session = ""; }
        if (how != "done") { End(terminal, how == "stopped" ? "stopped" : "failed", how == "stopped" ? "已停止" : said.Length > 0 ? Line(said) : "执行出错", said, session); return; }
        if (quiet && IsNothing(said)) { End(terminal, "quiet", "没有新情况", "", session); return; }
        End(terminal, "done", Line(said), said, session);
    }
    /// Whether an answer is only the word for "nothing to tell", with whatever Markdown it was dressed in.
    public static bool IsNothing(string said) { return Regex.IsMatch(said ?? "", @"\A[\s`*_""“”]*" + Nothing + @"[\s`*_""“”.。!！]*\z"); }
    /// The first line that says something, plain, for a list.
    static string Line(string said) {
        string line = said.Split('\n').Select(l => Regex.Replace(l, @"^[\s#>*-]+|[*`]+", "").Trim()).FirstOrDefault(l => l.Length > 0) ?? "没有文字结果";
        return line.Length > 120 ? line.Substring(0, 119) + "…" : line;
    }
    void End(string terminal, string state, string note, string result, string session) {
        bool close;
        lock (gate) {
            var robot = items.FirstOrDefault(r => r.Working != null && r.Working.Terminal == terminal);
            if (robot == null) return;
            var run = robot.Working;
            run.State = state; run.Note = note; run.Result = ProcessText.FoldHeadTail(result, ResultChars); run.Ended = Now;
            if (session.Length > 0) run.Session = session;
            if (session.Length > 0) robot.Session = session;
            close = state == "quiet";           // nothing to read: its conversation closes, and the phone is not told
            robot.Left = close ? "" : terminal;
            Save();
        }
        if (close) try { hands.Close(terminal); } catch (Exception) { }
        Tell();
    }
    /// The owner wrote into the conversation a run left open: it is theirs now, and stays.
    public void OwnerSpoke(string terminal) {
        lock (gate) { var robot = items.FirstOrDefault(r => r.Left == terminal); if (robot == null) return; robot.Left = ""; Save(); }
    }
    /// The owner ended a conversation on the phone.
    public void Closed(string terminal) { End(terminal, "stopped", "对话已被结束", "", ""); }
    void Sweep() {
        Robot[] all;
        lock (gate) all = items.Where(r => r.Working != null || r.Left.Length > 0).Select(r => r.Copy()).ToArray();
        foreach (var robot in all) {
            var run = robot.Working;
            if (run != null) {
                string state = hands.StateOf(run.Terminal);
                if (state.Length == 0) End(run.Terminal, "failed", run.Cut ? "电脑端中途退出，执行中断" : "对话已经结束", "", "");
                else if (run.Cut && state == "idle") End(run.Terminal, "failed", "电脑端更新，执行中断", "", "");
                continue;
            }
            string left = hands.StateOf(robot.Left);
            bool over = left == "idle" && Now - robot.Runs.Select(r => r.Ended).FirstOrDefault() > Lingers.TotalMilliseconds;
            if (left.Length > 0 && !over) continue;
            lock (gate) { var kept = items.FirstOrDefault(r => r.Id == robot.Id); if (kept == null || kept.Left != robot.Left) continue; kept.Left = ""; Save(); }
            if (over) try { hands.Close(robot.Left); } catch (Exception) { }
        }
    }
}
}
