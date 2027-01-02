using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace RemoteCli {
/// Work a conversation the phone runs hands to other AIs on this computer (`delegate_task`, offered to it by Peers.cs);
/// the leader of a team (Teams.cs) works by the same. Each task is a conversation of its own, begun by this program,
/// that the phone can open; it runs while the conversation that gave it out goes on. When it ends its result is told
/// to that conversation: at once where it waits, else as soon as its turn ends, the results of several that ended
/// meanwhile in one message. Nobody waits for a whole batch.
/// - Who does it: a named tool, else the one best placed for the `kind` of work (Crew.cs). A tool chosen that way
///   whose account has run out is replaced by the next; one that was named is not, its failure is told.
/// - When: at once, unless it needs the result of other tasks (`after`, given to it with its first words), or would
///   change files another task at work in the same folder has (`files`), or too many are at work.
/// - Afterwards: `task_send` steers a task at work, or gives one that ended more to do in the same conversation.
/// - Once it completed and its result was told, its conversation is closed (Closer.cs); one that failed, was stopped on
///   the phone or asks for a decision stays open.
/// A question a task asks with choices is told too, and may be answered by that conversation (`task_answer`) or on the
/// phone. Stopping the conversation that gave the work out stops its tasks; so does its end.
public sealed class Delegations {
    public sealed class TerminalCapacityException : InvalidOperationException {
        public TerminalCapacityException(string message) : base(message) { }
    }
    /// Tasks of one conversation at work at once (more wait their turn), and tasks not over yet.
    public const int MostRunning = 6, MostOpen = 16;
    /// Of the results told in one message, how much is given in full; the rest is read with `task_status`.
    public const int ResultChars = 12000;
    internal const string ReferenceGuide = "有参考截图、页面或说明时，先确认文件在成员的项目或工作树中可读，把项目相对路径写入 references。只传路径，不传凭证、聊天正文或文件内容。";
    const int TaskChars = 20000, TitleChars = 40, StatusChars = 24000, HandedChars = 6000, MostKept = 60;
    /// A giver that is not there for the moment (a team whose leader is being replaced): its tasks go on, and what is
    /// owed is kept until `Adopt` names the conversation that takes them over.
    public const string Absent = "team:";

    public sealed class Hands {
        public Models Models;
        /// Begins the task's conversation, or goes on with it (`Opening.Session`), and says its words; throws
        /// ArgumentException or InvalidOperationException with words for the AI that gave the work out.
        public Func<Opening, Began> Begin;
        /// Whether another terminal can be created now. Checked before any worktree or process is created.
        public Func<bool> HasTerminalSlot;
        /// True while the desktop is restoring/reconnecting terminals after a restart.
        public Func<bool> IsReconnecting;
        /// How a conversation the phone runs stands: starting, busy, confirm, idle; "" where it has ended or is gone.
        public Func<string, string> StateOf;
        /// Whether an idle conversation may be woken to receive queued results or questions (false when stopped or
        /// waiting for user confirmation); null allows any idle conversation.
        public Func<string, bool> CanRetryDelivery;
        // null for an independent chat, false for a team that must not advance by itself.
        public Func<string, bool?> AutoTeam;
        public Func<string, string, long, bool> ClaimRetry;
        public Action<string, string> Say;
        public Action<string> Stop;
        public Action<string> Close;
        /// The number a conversation has in its tool, "" where it is not known: it can be gone on with by that.
        public Func<string, string> SessionOf;
        /// Answers what a conversation asks (Chat.Answer); false where that is no longer asked.
        public Func<string, string, string, bool> Answer;
        /// Shows a task's card in the conversation that gave it out (a `task` event of its stream).
        public Action<string, Dictionary<string, object>> Card;
        /// Whom a conversation may give work to; null for every AI installed here.
        public Func<string, Crew.Seat[]> CrewOf;
        public Func<string, string[]> DirsOf;
        // Current leader -> its initial workspace. The owning team/run changes this binding before Adopt.
        public Func<string, string> AutoDirOf;
        public Func<ICollection<string>> Workspaces;
        public readonly ToolPolicy Policy;
        public Hands(ToolPolicy policy) { Policy = policy; }
        public Func<string[]> Available;
        /// How much of a tool's limits is used, as its account says it (Quotas.cs).
        public Func<string, Quotas.Window[]> Limits;
        /// What the owner allowed a conversation that leads a team to do online; null where it leads none.
        public Func<string, Online> LiveOf;
        /// Whether a conversation may only read.
        public Func<string, bool> ReadsOnly;
        /// Keeps a line about work online in the record of the team a conversation leads.
        public Action<string, string> LiveNoted;
    }
    public sealed class Online {
        public LiveGrant Grant;
        /// The project work is given out in where none is named.
        public string Home = "";
    }
    public sealed class Opening {
        public string Dir = "";
        public string Parent = "", ParentTool = "", Tool = "", Model = "", Effort = "", Words = "", Title = "";
        /// The conversation's terminal, chosen beforehand so that its first turn is known for the task's.
        public string Terminal = "";
        /// The conversation of the tool to go on with; "" for a new one.
        public string Session = "";
        public bool Worktree, Read;
        /// The worktree the task has already, where it goes on or is taken over.
        public string WorktreePath = "", WorktreeId = "", Branch = "";
    }
    public sealed class Began {
        public string Terminal = "", Worktree = "", WorktreeId = "", Branch = "";
        public string Project = "", Root = "", Folder = "", Mode = "";
    }
    // Private launch evidence, separate from the presentation card. Never serialize a Task or Opening.
    internal sealed class Binding {
        public string Team, ParentTool, ParentSession, Id, Terminal, Tool, Session, Project, Root, Folder, Mode;
        public string Model, Effort, Worktree, WorktreeId, Branch;
        public string[] Files, References, After;
        public bool? Read, Isolated;
        public long Started;
        public long RetryAt;
        public int Retries;
        public string Words;
    }
    public sealed class Task {
        internal Began LaunchInfo;
        internal Binding Restore;
        public string Dir = "";
        internal string FileScope = ""; // Both omitted dir and explicit first project mean the parent's folder.
        public string Id = "", Parent = "", ParentTool = "", Child = "", Tool = "", Model = "", Effort = "", DefaultModel = "", Title = "", Kind = "";
        public string Worktree = "", WorktreeId = "", Branch = "";
        /// queued, running, waiting (it asks a question), completed, failed, cancelled
        public string State = "running";
        public string Result = "", Error = "", Note = "";
        public long Started, Ended, LastActivity;
        internal int StallNudges;
        /// The model is this program's default (Models.Default), not one that was asked for: where it alone cannot be used,
        /// the task goes on with the tool's own. `ModelNote` says so, with the result too.
        internal bool Assumed;
        public string ModelNote = "";
        /// What it was given to do, what it is told when it begins (or goes on), and its conversation in the tool.
        public string Words = "", Next = "", Session = "";
        public bool Read, Isolated;
        /// The tool was chosen here (Crew), so that another may take over; those that were tried.
        public bool Chosen;
        internal long RetryAt;
        internal int Retries;
        internal string SwitchNote = "";
        public readonly List<string> Tried = new List<string>();
        public string[] After = new string[0], Files = new string[0], References = new string[0];
        /// What it is to do online and how its last check stood; null for none. Whether it may is the team's grant alone,
        /// asked anew each time. `LiveTold`: which grant its conversation knows of (LiveGrant.At), 0 for none.
        public LiveGrant.Work Live;
        internal long LiveTold;
        /// What it asks while `waiting`: the request, its words and its choices.
        public string Ask = "", Question = "";
        public List<string> Choices = new List<string>();
        /// How often it was given more to do after a result, and sent back because it handed in a note of progress.
        public int Turns; internal int Nudged;
        /// Incremented whenever the task ends, is reopened, or is restarted so an in-flight delivery only settles its own turn.
        internal int Generation;
        /// Its result was told to the conversation that gave it out, or read by it.
        public bool Delivered;
        /// Its result did reach that conversation (`Delivered` is also set where nothing is told any more): only then is
        /// its own conversation closed by itself, unless the result asks for a decision or the owner wrote into it since.
        internal bool Returned, Undecided, Theirs, Closing;
        /// Its conversation is seen to be closed; else, where it should be, why it is not.
        public bool Closed;
        public string CloseError = "";
        /// Its cards still to be handed over, oldest first, and whether one is being handed over now (`Show`).
        internal readonly Queue<Dictionary<string, object>> Cards = new Queue<Dictionary<string, object>>();
        internal bool Showing;
    }

    sealed class DeliveryItem {
        public Task Task;
        public int Generation;
    }
    sealed class QuestionItem {
        public Task Task;
        public string Ask;
    }
    sealed class InFlight {
        public Dictionary<Task, string> Switched;
        public bool Cancelled, Adopted;
        public Action AfterDelivery;
        public List<DeliveryItem> Done;
        public List<QuestionItem> Waiting;
        public List<Task> Stalled;
    }
    sealed class RetryState {
        public int Failures;
        public long NextAt;
    }

    readonly Hands hands;
    readonly object gate = new object();
    readonly Dictionary<string, Task> tasks = new Dictionary<string, Task>();
    /// Per conversation that gave work out: what is to be told to it once its turn ends (task ids, in order).
    readonly Dictionary<string, List<string>> owed = new Dictionary<string, List<string>>();
    readonly Dictionary<string, List<string>> asked = new Dictionary<string, List<string>>();
    readonly Dictionary<string, InFlight> delivering = new Dictionary<string, InFlight>();
    readonly Dictionary<string, RetryState> retries = new Dictionary<string, RetryState>();
    /// Tools whose account said it has run out, and until when they are passed over (their limits may not say it yet).
    readonly Dictionary<string, long> spent = new Dictionary<string, long>();
    const long SpentFor = 20 * 60 * 1000;
    internal Func<long> Seconds = () => Now() / 1000;
    public long StallAfterMs = 10 * 60 * 1000;
    public long DeliveryRetryMs = 2000;
    public long DeliveryRetryMaxMs = 30000;
    public int MaxDeliveryRetries = 6;
    internal Func<long> Clock = Now;
    public event Action Changed;

    readonly Models models;
    internal readonly Closer Closer;
    public Delegations(Hands hands) { this.hands = hands; models = hands.Models ?? new Models(hands.Policy, null); Closer = new Closer(t => hands.Close(t)); }

    public static readonly string[] Isolations = { "shared", "worktree" };
    public bool IsAutoDir(string parent) { return hands.AutoDirOf != null && hands.AutoDirOf(parent) != null; }
    public string[] DirsOf(string parent) {
        string primary;
        return DirsOf(parent, out primary);
    }
    string[] DirsOf(string parent, out string primary) {
        string home = hands.AutoDirOf == null ? null : hands.AutoDirOf(parent);
        if (home == null) {
            var dirs = hands.DirsOf == null ? null : hands.DirsOf(parent);
            primary = dirs == null ? null : dirs.FirstOrDefault();
            return dirs;
        }
        // Removing the original folder must not make another project share its file queue.
        primary = home;
        var names = hands.Workspaces == null ? null : hands.Workspaces();
        return names == null ? new string[0] : names.OrderByDescending(name => name == home).ToArray();
    }

    // ---- what the AI that gives work out asks for (Peers.cs)
    public Dictionary<string, object> Start(string parent, string parentTool, IDictionary<string, object> args) {
        string tool = Word(args, "tool").ToLowerInvariant(), kind = Word(args, "kind").ToLowerInvariant(), words = Word(args, "task"), title = Line(Word(args, "title")), model = Word(args, "model");
        string isolation = Word(args, "isolation").ToLowerInvariant(), reads = Word(args, "read_only").ToLowerInvariant();
        if (isolation.Length == 0) isolation = "shared";
        if (words.Length == 0) return Fail("请在 task 里写清子任务：背景、范围、负责的文件和要交回的验收证据");
        if (words.Length > TaskChars) return Fail("子任务说明太长（最多 " + TaskChars + " 字），请精简或改为指向项目里的文件");
        // Resolve an explicit follow-up before choosing a worker or allocating a task. Never
        // infer identity from a similar brief, title or overlapping file list.
        if (args.ContainsKey("team_id")) return Fail("请跟进原协作的领队，不能将协作编号用作新子任务");
        if (args.ContainsKey("task_id") || args.ContainsKey("session")) {
            string id = Word(args, "task_id"), session = Word(args, "session");
            if (args.Keys.Except(new[] { "task", "task_id", "session", "tool", "title" }).Any())
                return Fail("续派沿用原任务的范围、权限和依赖，请用 task_send 补充要求");
            if (args.ContainsKey("task_id") && id.Length == 0 || args.ContainsKey("session") && session.Length == 0)
                return Fail("请提供原任务或会话编号");
            var matches = Given(parent).Where(t => (id.Length == 0 || t.Id == id) && (tool.Length == 0 || t.Tool == tool)
                && (session.Length == 0 || String.Equals(t.Session.Length > 0 ? t.Session :
                    t.Child.Length > 0 && hands.SessionOf != null ? hands.SessionOf(t.Child) : "", session, StringComparison.OrdinalIgnoreCase))).ToArray();
            if (matches.Length != 1) return Fail("无法唯一定位本对话派出的子任务，请核对原任务编号，不要另派");
            return Send(parent, matches[0].Id, words);
        }
        if (Array.IndexOf(Isolations, isolation) < 0) return Fail("isolation 只能是 shared 或 worktree");
        if (kind.Length > 0 && Array.IndexOf(Crew.Kinds, kind) < 0) return Fail("kind 只能是 " + String.Join("、", Crew.Kinds));
        object rawReferences;
        var references = args.TryGetValue("references", out rawReferences) ? ReferencePaths(rawReferences) : new string[0];
        if (references == null) return Fail("references 只接受项目内的参考文件相对路径数组，最多 40 项");
        var task = new Task { Id = NewId(), Parent = parent, ParentTool = parentTool ?? "", Kind = kind, Words = words, Isolated = isolation == "worktree",
            Read = reads.Length > 0 ? reads == "true" : Crew.Reads(kind), Files = Many(args, "files").Select(CleanPath).Where(f => f.Length > 0).Distinct(StringComparer.OrdinalIgnoreCase).ToArray(),
            References = references, After = Many(args, "after").Distinct().ToArray(), Started = Now() };
        object rawDir;
        if (args.TryGetValue("dir", out rawDir)) {
            string primary;
            var allowed = DirsOf(parent, out primary);
            var dir = rawDir as string;
            if (String.IsNullOrWhiteSpace(dir) || allowed == null || !allowed.Contains(dir))
                return Fail("只允许派往本次代理任务授权的项目。未指定项目时请省略 dir。");
            task.Dir = dir;
            task.FileScope = String.Equals(dir, primary, StringComparison.OrdinalIgnoreCase) ? "" : dir;
        }
        object rawLive;
        if (args.TryGetValue("live", out rawLive) && rawLive != null) {
            string wrong;
            task.Live = LiveGrant.Asked(rawLive, out wrong);
            if (task.Live == null) return Fail(wrong);
            string barred = LiveBarred(task);
            if (barred.Length > 0) return Fail(barred);
        }
        lock (gate) {
            foreach (string id in task.After) {
                Task before;
                if (!tasks.TryGetValue(id, out before) || before.Parent != parent) return Fail("after 里没有找到这个子任务：" + id);
                if (before.State == "failed" || before.State == "cancelled") return Fail("前置子任务 " + id + " 没有完成（" + States[before.State] + "），请先处理它");
            }
            if (tasks.Values.Count(t => t.Parent == parent && Open(t)) >= MostOpen)
                return Fail("这段对话已有 " + MostOpen + " 个未结束的子任务，请等其中一些完成或用 task_cancel 取消后再派");
        }
        // named, or chosen for the kind of work among those this conversation may give work to
        var crew = hands.CrewOf == null ? null : hands.CrewOf(parent);
        Crew.Seat seat;
        if (tool.Length == 0 || tool == "auto") {
            seat = Pick(task, crew);
            if (seat == null) return Fail("没有可用的自动成员，请由当前 AI 继续处理");
            tool = seat.Tool; task.Chosen = true;
        } else {
            if (!hands.Policy.Allows(tool, crew == null)) return Fail(hands.Policy.Refusal(tool, crew == null));
            seat = crew == null ? new Crew.Seat { Tool = tool } : crew.FirstOrDefault(s => s.Tool == tool);
            if (seat == null) return Fail("用户为这次协作指定的成员里没有 " + tool + "，可派：" + String.Join("、", crew.Select(s => s.Tool).Distinct()));
        }
        string label, effort = Word(args, "effort"), error;
        if (model.Length == 0) { model = seat.Model; if (effort.Length == 0) effort = seat.Effort; }
        if (!models.Resolve(tool, model, out model, out label, out error)) return Fail(error);
        task.Tool = tool; SetModel(task, model);
        if (!models.ResolveEffort(tool, task.Model, effort, out effort, out error)) return Fail(error);
        if (title.Length == 0) title = Line(words);
        if (title.Length > TitleChars) title = title.Substring(0, TitleChars - 1) + "…";
        task.Effort = effort; task.Title = title;
        lock (gate) {
            tasks[task.Id] = task;
            Activity(task);
            task.Note = Waits(task);
            task.State = task.Note.Length > 0 ? "queued" : "running";
        }
        if (task.State == "running") {
            bool capacity;
            string refused = TryLaunch(task, out capacity);
            if (refused != null) { lock (gate) tasks.Remove(task.Id); return Fail(refused); }
        }
        Show(task);
        var back = Shown(task);
        back["next"] = "完成后结果会自动作为一条消息送回这段对话。不要查询或等待它；继续做其它事，没有其它事就结束本轮回答。";
        return Ok(back);
    }

    /// The model a task is begun with: the one that was named, else this program's default for its tool. Set once, so that
    /// going on with the task, also after a restart, keeps it.
    void SetModel(Task task, string named) {
        task.Assumed = named.Length == 0;
        task.Model = task.Assumed ? models.Default(task.Tool) : named;
        task.DefaultModel = task.Model.Length > 0 ? "" : models.Cached(task.Tool).Where(c => c.IsDefault).Select(c => c.Id).FirstOrDefault() ?? "";
        task.ModelNote = task.Assumed ? models.DefaultNote(task.Tool) : "";
    }

    public Dictionary<string, object> Status(string parent, string id) {
        Task task = Mine(parent, id);
        if (task == null) return Fail("没有找到这个子任务：" + id);
        if (Settle(task)) Show(task);
        Dictionary<string, object> back;
        lock (gate) {
            back = Shown(task);
            if (task.State == "completed" || task.State == "failed") {
                if (task.Result.Length > 0) back["result"] = ProcessText.FoldHeadTail(task.Result, StatusChars);
                task.Delivered = true; task.Returned = true;
                RemoveFrom(owed, parent, task.Id);
                if (!HasDeliverableLocked(parent)) retries.Remove(parent);
            }
            if (Open(task) && task.State != "waiting") back["next"] = "子任务还没有结束，完成后结果会自动送回，不必再查询。";
        }
        Tidy();
        return Ok(back);
    }

    public Dictionary<string, object> Cancel(string parent, string id, string reason) {
        Task task = Mine(parent, id);
        if (task == null) return Fail("没有找到这个子任务：" + id);
        bool stopping;
        lock (gate) {
            stopping = Open(task);
            if (stopping) End(task, "cancelled", Line(reason), true);
        }
        if (stopping) { Halt(task); Show(task); Advance(parent); }
        return Ok(Shown(task));
    }

    /// Says something to a task. At work, it hears it now (or at its next step); not begun, it is begun with it; over,
    /// it takes it up in the same conversation and reports again.
    public Dictionary<string, object> Send(string parent, string id, string message, bool fromUser = false) {
        Task task = Mine(parent, id);
        message = (message ?? "").Trim();
        if (task == null) return Fail("没有找到这个子任务：" + id);
        if (message.Length == 0) return Fail("请在 message 里写要对子任务说的话");
        if (message.Length > TaskChars) return Fail("要说的话太长（最多 " + TaskChars + " 字）");
        // Query the terminal outside the task lock, then recheck its identity and state before reopening.
        string recoverFor, still;
        lock (gate) { still = Open(task) ? "" : task.Child; recoverFor = task.Session.Length == 0 ? still : ""; }
        if (InUse(still)) return Fail(InUseNow);
        string recovered = recoverFor.Length == 0 || hands.SessionOf == null ? "" : hands.SessionOf(recoverFor);
        string words = (fromUser ? "【用户补充】\n" : "【派工方补充】\n") + message, child, how;
        lock (gate) {
            child = task.Child;
            if (task.RetryAt > 0) {
                if (task.Session.Length == 0) return Fail("原子任务没有可核验的会话编号，不能安全续接");
                task.RetryAt = 0; task.Retries = 0; task.Tried.Clear();
                task.Next = words; task.Note = Waits(task);
                task.State = task.Note.Length == 0 ? "running" : "queued";
                how = task.State == "running" ? "reopened" : "queued";
            }
            else if (task.State == "queued") { if (task.Next.Length > 0) task.Next += "\n\n" + words; else task.Words += "\n\n" + words; how = "queued"; }
            else if (Open(task)) how = "told";
            else {
                if (task.Session.Length == 0 && child == recoverFor && !String.IsNullOrEmpty(recovered)) task.Session = recovered;
                if (task.Session.Length == 0) return Fail("原子任务没有可核验的会话编号，不能安全续接；请先核对原任务，不要另派");
                if (tasks.Values.Count(t => t.Parent == parent && Open(t)) >= MostOpen) return Fail("未结束的子任务太多，请等其中一些完成后再续派");
                task.Next = words + "\n\n请在原来的范围内继续，做完后写清这次的结果、改动的文件和验证证据。";
                task.Generation++; task.Turns++; task.Nudged = 0; task.Delivered = false; task.Returned = false; task.Theirs = false; task.Error = ""; task.Ended = 0; task.Started = Now();
                // (one that never began still wants the results it was to be given; those that were lost are not waited for)
                task.After = task.Child.Length > 0 ? new string[0] : task.After.Where(b => tasks.ContainsKey(b) && (Open(tasks[b]) || tasks[b].State == "completed")).ToArray();
                Forget(task);
                task.Note = Waits(task);
                task.State = task.Note.Length > 0 ? "queued" : "running";
                how = task.State == "running" ? "reopened" : "queued";
            }
            Activity(task);
        }
        if (how == "told") {
            try { hands.Say(child, words + LiveNews(task)); }
            catch (InvalidOperationException ex) { return Fail(ex.Message); }
        }
        if (how == "reopened") {
            bool capacity;
            string refused = TryLaunch(task, out capacity);
            if (capacity) how = "queued";
            else if (refused != null) { lock (gate) End(task, "failed", refused, true); Show(task); return Fail(refused); }
        }
        Show(task);
        var back = Shown(task);
        back["how"] = how;
        if (how != "told") back["next"] = "完成后结果会自动送回，不要查询或等待。";
        return Ok(back);
    }

    /// Gives a task to another AI (or the same one anew): the owner's word, on the phone. What it did so far stays in
    /// the folder; the new one is told so.
    public Dictionary<string, object> Swap(string parent, string id, string tool, string model, string effort, string note) {
        Task task = Mine(parent, id);
        if (task == null) return Fail("没有找到这个子任务：" + id);
        if (!hands.Policy.Allows(tool)) return Fail(hands.Policy.Refusal(tool, false));
        string label, error;
        // the same tool keeps the model it had, unless one is given ("" for the tool's own default)
        bool same = tool == task.Tool, keeps = same && model == null;
        if (keeps) { model = task.Model; if (effort == null) effort = task.Effort; }
        if (!models.Resolve(tool, model ?? "", out model, out label, out error)) return Fail(error);
        string begins = model.Length == 0 && !same ? models.Default(tool) : model;
        if (!models.ResolveEffort(tool, begins, effort ?? "", out effort, out error)) return Fail(error);
        string before = Tool.LabelOf(task.Tool);
        bool begun;
        lock (gate) {
            begun = task.Child.Length > 0;
            if (Open(task)) End(task, "cancelled", "", true);
        }
        Halt(task);
        lock (gate) {
            Forget(task);
            task.RetryAt = 0; task.Retries = 0; task.Tried.Clear();
            task.Tool = tool; task.Effort = effort; task.Chosen = false;
            if (!same) SetModel(task, model);
            else if (!keeps) { task.Model = model; task.Assumed = false; task.DefaultModel = ""; task.ModelNote = ""; }
            Again(task, begun ? "用户把这项工作从 " + before + " 转交给你" : "", note);
        }
        bool capacity = false;
        string refused = task.State == "running" ? TryLaunch(task, out capacity) : null;
        if (refused != null) lock (gate) End(task, "failed", refused, false);
        Show(task);
        if (refused != null) return Fail(refused);
        return Ok(Shown(task));
    }

    /// Answers the question a task asks, by the number of a choice (from 1) or its words.
    public Dictionary<string, object> Answer(string parent, string id, string answer, string expectedAsk = "") {
        Task task = Mine(parent, id);
        if (task == null) return Fail("没有找到这个子任务：" + id);
        if (Settle(task)) Show(task);
        string ask, child, chosen;
        int index;
        lock (gate) {
            if (!String.IsNullOrEmpty(expectedAsk) && expectedAsk != task.Ask) return Fail("这个问题已过期或已被处理，请刷新");
            if (task.State != "waiting" || task.Ask.Length == 0) return Fail("这个子任务现在没有在等回答");
            ask = task.Ask; child = task.Child;
            string given = (answer ?? "").Trim();
            int number;
            index = Int32.TryParse(given, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) && number >= 1 && number <= task.Choices.Count
                ? number - 1 : task.Choices.FindIndex(c => String.Equals(c.Trim(), given, StringComparison.OrdinalIgnoreCase));
            if (index < 0) return Fail("answer 要写选项的序号（1 至 " + task.Choices.Count + "）或选项原文：" + Choices(task));
            chosen = task.Choices[index];
        }
        if (!hands.Answer(child, ask, "choice:" + index)) {
            if (Settle(task)) Show(task);
            return Fail("这个问题已经回答过或不再需要回答");
        }
        // An immediate reply may already have finished the task or asked a new question.
        Dictionary<string, object> back;
        lock (gate) {
            if (task.Child == child && task.State == "waiting" && task.Ask == ask) Unask(task);
            back = Shown(task);
            back["chosen_text"] = chosen;
        }
        Show(task);
        return Ok(back);
    }

    // ---- what the conversations do (RemoteCliAgent.Heard)
    /// A turn of a conversation the phone runs ended. A task's: its result is kept and told, and what waited for it
    /// begins. One that gave work out: what is owed to it is told now; stopped, its tasks are stopped too.
    public void Turned(string terminal, string how, string said) {
        Task ended = null; bool parent, again = false, nudge = false;
        said = (said ?? "").Trim();
        // a tool that has run out says so as its answer and ends the turn as if it were done
        bool out_ = how != "stopped" && (Teams.QuotaStop(said) || how != "done" && Teams.IsQuotaError(said));
        if (out_ && how == "done") how = "failed";
        string session = "";
        bool child;
        lock (gate) child = tasks.Values.Any(t => t.Child == terminal && Open(t));
        if (child && hands.SessionOf != null) session = hands.SessionOf(terminal) ?? "";
        Crew.Seat next = null; bool plain = false, auto = false;
        long due = 0;
        if (child && (out_ || how == "failed")) {
            Task failing;
            lock (gate) {
                failing = tasks.Values.FirstOrDefault(t => t.Child == terminal && Open(t));
                // only the default model is out: the same tool goes on with its own, before another tool takes over
                plain = failing != null && how == "failed" && failing.Assumed && failing.Model.Length > 0 && Models.DefaultRefused(failing.Tool, said);
                if (failing != null && out_ && !plain) { spent[failing.Tool] = Now() + SpentFor; if (!failing.Tried.Contains(failing.Tool)) failing.Tried.Add(failing.Tool); }
            }
            if (failing != null && out_) {
                bool? allowed = hands.AutoTeam == null ? null : hands.AutoTeam(failing.Parent);
                auto = allowed == true;
                if (allowed == false) plain = false;
                if (!plain && (auto || allowed == null && failing.Chosen))
                    next = Pick(failing, hands.CrewOf == null ? null : hands.CrewOf(failing.Parent));
                if (auto && !plain && next == null && failing.Retries < 3) {
                    Quotas.Window[] windows = null;
                    try { if (hands.Limits != null) windows = hands.Limits(failing.Tool); } catch (Exception) { }
                    due = Teams.RetryTime(windows, Seconds());
                }
            }
        }
        lock (gate) {
            ended = tasks.Values.FirstOrDefault(t => t.Child == terminal && Open(t) && t.RetryAt == 0);
            if (ended != null) {
                if (session.Length > 0) {
                    ended.Session = session;
                    if (ended.Restore != null) ended.Restore.Session = session;
                }
                if (how == "done" && Progress(said) && ended.Nudged < MostNudges) { Activity(ended); ended.Nudged++; nudge = true; }
                else if (next != null || plain) again = true;
                else if (due > 0) {
                    ended.State = "queued"; ended.RetryAt = due;
                    ended.Note = Tool.LabelOf(ended.Tool) + " 额度已用尽，等待重置后自动继续";
                }
                else {
                    End(ended, how == "done" ? "completed" : how == "stopped" ? "cancelled" : "failed",
                        how == "done" ? "" : how == "stopped" ? "在手机上被停止" : said.Length > 0 ? Line(said) : "子任务出错", false);
                    ended.Result = said; ended.Undecided = Undecided(said);
                    Owe(ended.Parent, ended.Id, false);
                }
            }
            parent = tasks.Values.Any(t => t.Parent == terminal);
        }
        if (nudge) {
            try { hands.Say(terminal, KeepAtIt); } catch (Exception) { }
        } else if (again) {
            string before = Tool.LabelOf(ended.Tool), left;
            lock (gate) {
                if (!Open(ended) || ended.Child != terminal) return;
                left = ended.Child; ended.Child = "";
            }
            Retire(ended, left, ended.Session);
            lock (gate) {
                if (!Open(ended)) return;
                if (plain) {
                    string refusedModel = ended.Model, kept = ended.Turns > 0 ? ended.Session : "";
                    ended.Model = ""; ended.DefaultModel = ""; ended.Assumed = false;
                    ended.ModelNote = "默认模型 " + refusedModel + " 不可用或额度已用完，已改用工具自己的默认模型";
                    Again(ended, "默认模型 " + refusedModel + " 不可用或额度已用完，这项工作由你接着做", "");
                    // (a conversation that had handed in before is there to go on with, what it was last asked in it)
                    if (kept.Length > 0) { ended.Session = kept; ended.Next = "【继续】默认模型不可用，已换用另一个模型。请接着完成上一条要求，正确的部分不要重做。"; }
                    ended.Note = ended.ModelNote;
                } else {
                    ended.Tool = next.Tool; ended.Effort = next.Effort; SetModel(ended, next.Model);
                    Again(ended, before + " 的额度用尽，这项工作由你接手", "");
                    ended.Note = before + " 额度用尽，改由 " + Tool.LabelOf(ended.Tool) + " 接手";
                    if (auto) { ended.SwitchNote = ended.Note; Owe(ended.Parent, ended.Id, false); }
                }
                ended.State = "running";
            }
            bool capacity;
            string refused = TryLaunch(ended, out capacity);
            if (refused != null) { lock (gate) { End(ended, "failed", refused, false); Owe(ended.Parent, ended.Id, false); } }
            Show(ended);
            if ((refused != null || ended.SwitchNote.Length > 0) && CanDeliver(ended.Parent, true)) Deliver(ended.Parent);
        } else if (ended != null) {
            Show(ended);
            Advance(ended.Parent);
            if (CanDeliver(ended.Parent, true)) Deliver(ended.Parent);
        }
        if (!parent) return;
        if (how == "stopped") { StopAll(terminal, "原对话被停止"); return; }
        if (CanDeliver(terminal, false)) Deliver(terminal, how == "done");
    }

    /// A conversation asks something. A task's question with choices is told to the one that gave it out.
    public void Asked(string terminal, string ask, string kind, string title, string text, IList<string> choices) {
        Task task;
        lock (gate) {
            task = tasks.Values.FirstOrDefault(t => t.Child == terminal && Open(t));
            if (task == null || kind != "question" || choices == null || choices.Count == 0) return;
            task.State = "waiting"; task.Ask = ask; task.Question = Line((title ?? "") + " " + (text ?? ""), 600);
            Activity(task);
            task.Choices = choices.ToList();
            Owe(task.Parent, task.Id, true);
        }
        Show(task);
        if (CanDeliver(task.Parent, true)) Deliver(task.Parent);
    }

    // ---- the conversations of tasks that are over
    const string InUseNow = "原对话正在使用，请等它空闲后再续派", NoSession = "对话没有可核验的会话编号，没有自动关闭";
    bool InUse(string child) { string state; return child.Length > 0 && (state = StateOf(child)).Length > 0 && state != "idle"; }
    /// The owner wrote into the conversation of a task that is over: it is theirs now, and stays.
    public void OwnerSpoke(string terminal) {
        lock (gate) { var task = tasks.Values.FirstOrDefault(t => t.Child == terminal && !Open(t)); if (task != null) task.Theirs = true; }
    }
    bool Finished(Task t) {
        return t.State == "completed" && t.Returned && !t.Undecided && !t.Theirs && !t.Closed && !t.Closing && hadChild.Contains(t.Child);
    }
    /// Closes the conversations of the tasks that completed and whose result was told: each can be opened, and gone on
    /// with (`task_send`), again. One that failed, was stopped, asks for a decision or is being written into stays.
    void Tidy() {
        Task[] over;
        lock (gate) over = tasks.Values.Where(Finished).ToArray();
        foreach (var task in over) {
            string child = task.Child, state = StateOf(child);
            if (state.Length > 0 && state != "idle") continue;
            string session = hands.SessionOf == null ? "" : hands.SessionOf(child) ?? "";
            lock (gate) {
                if (!Finished(task) || task.Child != child) continue;
                if (session.Length > 0) task.Session = session;
            }
            Retire(task, child, task.Session);
        }
    }
    /// Closes a conversation a task no longer needs, where its number in its tool is known to open it again by. That it
    /// did not close is kept with the task and shown.
    void Retire(Task task, string child, string session) {
        if (child.Length == 0) return;
        if (session.Length == 0 && StateOf(child).Length > 0) { Left(task, child, NoSession); return; }
        lock (gate) { if (task.Child == child) { if (task.Closed || task.Closing) return; task.Closing = true; } }
        Closer.Close(child, StateOf, problem => Left(task, child, problem.Length == 0 ? "" : "对话未能关闭：" + Line(problem, 80)));
    }
    /// What became of closing a task's conversation: "" where it is gone.
    void Left(Task task, string child, string problem) {
        bool tell;
        lock (gate) {
            tell = task.CloseError != problem;
            task.CloseError = problem;
            if (task.Child == child && problem.Length == 0) { tell |= !task.Closed; task.Closed = true; task.Closing = false; }
            tell &= problem.Length > 0 || !Open(task);
        }
        if (tell) Show(task);
    }
    /// A task goes on in the conversation it had: what is still open of it is closed first, so that no two programs write
    /// one conversation and what is allowed is asked anew. Null, or why it cannot be.
    string Freed(Task task) {
        string child;
        lock (gate) { child = task.Child; if (task.Closed || !hadChild.Contains(child)) return null; }
        if (InUse(child)) return InUseNow;
        Retire(task, child, task.Session);
        for (int waited = 0; StateOf(child).Length > 0; waited += 50) {
            if (waited >= CloseWaitMs) return "原对话还没有关闭，请稍后再续派";
            Thread.Sleep(50);
        }
        return null;
    }
    internal int CloseWaitMs = 3000;

    static void Activity(Task task) {
        task.LastActivity = Now();
        if (task.StallNudges > 0) { task.Note = ""; task.StallNudges = 0; }
    }
    // Output within a long turn moves the deadline too. A follow-up can itself produce chat events.
    public void Printed(string terminal) {
        lock (gate) {
            var task = tasks.Values.FirstOrDefault(t => t.Child == terminal && t.State == "running");
            if (task != null) task.LastActivity = Now();
        }
    }

    /// Now and then: a task whose conversation ended by itself failed; the tasks of a conversation that ended stop;
    /// a question answered on the phone is no longer waited for; queued results or questions retry once their giver is idle.
    public void Sweep() {
        Task[] due;
        lock (gate) due = tasks.Values.Where(t => t.RetryAt > 0 && t.RetryAt <= Seconds() && t.State == "queued").ToArray();
        foreach (var task in due) {
            if (hands.AutoTeam == null || hands.AutoTeam(task.Parent) != true || StateOf(task.Parent) == "confirm") continue;
            long dueAt;
            lock (gate) {
                if (task.RetryAt <= 0 || task.RetryAt > Seconds() || task.State != "queued" || Waits(task).Length > 0) continue;
                dueAt = task.RetryAt;
            }
            if (hands.ClaimRetry != null && !hands.ClaimRetry(task.Parent, task.Id, dueAt)) continue;
            lock (gate) {
                if (task.RetryAt != dueAt || task.State != "queued") continue;
                task.RetryAt = 0; task.Retries++; task.Tried.Clear(); task.State = "running";
                task.Note = "额度到点，自动重试第 " + task.Retries + " 次";
                task.Next = "【自动续接】请接着完成上次的工作，正确的部分不要重做。";
            }
            bool capacity;
            string problem = task.Session.Length == 0 ? "原子任务没有可核验的会话编号，不能安全续接" : TryLaunch(task, out capacity);
            if (problem != null) lock (gate) { End(task, "failed", problem, false); Owe(task.Parent, task.Id, false); }
            Show(task);
        }
        string[] terminalWaitParents;
        lock (gate) terminalWaitParents = tasks.Values
            .Where(t => t.State == "queued" && t.RetryAt == 0 && t.Note == "等空闲终端")
            .Select(t => t.Parent).Distinct().ToArray();
        foreach (string parent in terminalWaitParents) Advance(parent);
        var gone = new List<Task>(); var parents = new HashSet<string>(); var moved = new List<Task>();
        var follow = new Dictionary<string, Task>(); var alerts = new HashSet<string>();
        var retryParents = new List<string>();
        Closer.Sweep(StateOf);
        Tidy();
        // how the conversations stand is asked outside the gate: the agent answers it under its own lock
        string[] terminals;
        lock (gate) {
            terminals = tasks.Values.SelectMany(t => new[] { t.Parent, t.Child })
                .Concat(owed.Keys).Concat(asked.Keys)
                .Where(t => t.Length > 0).Distinct().ToArray();
        }
        var states = new Dictionary<string, string>();
        foreach (string terminal in terminals) states[terminal] = StateOf(terminal);
        Func<string, string> stateOf = terminal => { string s; return states.TryGetValue(terminal, out s) ? s : ""; };
        lock (gate) {
            foreach (var task in tasks.Values.Where(t => Open(t) && states.ContainsKey(t.Parent)).ToArray()) {
                if (stateOf(task.Parent).Length == 0) {
                    if (!task.Parent.StartsWith(Absent, StringComparison.Ordinal)) parents.Add(task.Parent);
                    continue;
                }
                // (one that waits its turn or is just being begun has no conversation yet)
                if (task.State == "queued" || !hadChild.Contains(task.Child) || !states.ContainsKey(task.Child)) continue;
                string state = stateOf(task.Child);
                if (state.Length == 0 && hands.IsReconnecting != null && hands.IsReconnecting()) {
                    continue;
                } else if (state.Length == 0) {
                    End(task, "failed", "子任务的对话已经结束", false);
                    Owe(task.Parent, task.Id, false); gone.Add(task);
                } else if (task.State == "waiting" && state != "confirm") { Unask(task); moved.Add(task); }
                else if (task.State == "running" && state != "confirm" && task.StallNudges < 2 && Now() - task.LastActivity >= StallAfterMs) {
                    task.LastActivity = Now();
                    if (++task.StallNudges == 1) {
                        task.Note = "长时间无进展，已自动跟进";
                        follow[task.Child] = task;
                    } else {
                        task.Note = "持续无进展，已通知领队介入";
                        Owe(task.Parent, task.Id, false);
                        alerts.Add(task.Parent);
                    }
                    moved.Add(task);
                }
            }
            // what is owed to a conversation that ended is dropped with its tasks once they are over
            foreach (var done in tasks.Values.Where(t => !Open(t) && states.ContainsKey(t.Parent) && stateOf(t.Parent).Length == 0).Select(t => t.Id).ToArray()) Drop(tasks[done]);
            long now = NowMs();
            foreach (string parent in owed.Keys.Concat(asked.Keys).Distinct().ToArray()) {
                if (states.ContainsKey(parent) && stateOf(parent).Length == 0) {
                    owed.Remove(parent); asked.Remove(parent); retries.Remove(parent);
                    continue;
                }
                if (!PruneAndHasDeliverableLocked(parent)) {
                    retries.Remove(parent);
                    continue;
                }
                if (delivering.ContainsKey(parent) || alerts.Contains(parent) || parents.Contains(parent)
                    || parent.StartsWith(Absent, StringComparison.Ordinal)) continue;
                if (RetryDueLocked(parent, now)) retryParents.Add(parent);
            }
        }
        foreach (string parent in parents) StopAll(parent, "原对话已结束");
        foreach (var task in gone.Concat(moved)) Show(task);
        foreach (var pair in follow) {
            try { hands.Say(pair.Key, "【自动跟进】你已静默一段时间，请汇报当前进展、卡点或直接交回已完成部分；若受阻请明确写明阻塞原因。"); }
            catch (Exception) { RetryNudge(pair.Value, pair.Key, 1); }
        }
        var tried = new HashSet<string>();
        foreach (string parent in alerts) if (tried.Add(parent) && CanDeliver(parent, true)) Deliver(parent);
        foreach (string parent in gone.Select(t => t.Parent).Distinct()) { Advance(parent); if (tried.Add(parent) && CanDeliver(parent, true)) Deliver(parent); }
        foreach (string parent in retryParents) if (tried.Add(parent) && CanDeliver(parent, true)) Deliver(parent);
    }

    /// The tasks of one conversation go over to another that takes its place, with what is owed (a team whose leader is
    /// replaced; `Absent` + a number while there is none). AutoDirOf follows the owner, including when there
    /// are no tasks yet. Do not cache grants here: ended runs and replaced leaders must lose them immediately.
    public void Adopt(string from, string to, string tool) {
        if (String.IsNullOrEmpty(from) || String.IsNullOrEmpty(to) || from == to) return;
        lock (gate) {
            foreach (var task in tasks.Values.Where(t => t.Parent == from)) { task.Parent = to; if (!String.IsNullOrEmpty(tool)) task.ParentTool = tool; }
            InFlight flight;
            if (delivering.TryGetValue(from, out flight)) {
                flight.Adopted = true;
                foreach (var task in flight.Switched.Keys) if (OwedReady(to, task.Id)) Owe(to, task.Id, false);
                foreach (var item in flight.Done) {
                    if (SameEnded(item, to) && !item.Task.Delivered) Owe(to, item.Task.Id, false);
                }
                foreach (var item in flight.Waiting) {
                    if (tasks.ContainsKey(item.Task.Id) && item.Task.Parent == to && item.Task.State == "waiting" && item.Task.Ask == item.Ask)
                        Owe(to, item.Task.Id, true);
                }
                foreach (var task in flight.Stalled) {
                    if (tasks.ContainsKey(task.Id) && task.Parent == to && task.State == "running" && task.StallNudges >= 2 && !task.Delivered)
                        Owe(to, task.Id, false);
                }
            }
            foreach (var into in new[] { owed, asked }) {
                List<string> list;
                if (!into.TryGetValue(from, out list)) continue;
                into.Remove(from);
                foreach (string id in list) Owe(to, id, into == asked);
            }
            retries.Remove(from);
            retries.Remove(to);
        }
        Advance(to);
        if (CanDeliver(to, true)) Deliver(to);
    }

    // A fast leader can finish its reply inside Say, before Told and the delivery receipt.
    // Keep Pending true for other observers and run the reply outside the task lock.
    internal bool DeferReply(string parent, Action reply) {
        lock (gate) {
            InFlight flight;
            if (String.IsNullOrEmpty(parent) || !delivering.TryGetValue(parent, out flight)
                || flight.Cancelled || flight.Adopted) return false;
            flight.AfterDelivery += reply;
            return true;
        }
    }
    /// Whether a conversation has tasks that are not over, or results it was not told yet.
    public bool Pending(string parent) {
        lock (gate) {
            List<string> list;
            InFlight flight;
            return tasks.Values.Any(t => t.Parent == parent && Open(t))
                || (owed.TryGetValue(parent, out list) && list.Any(id => tasks.ContainsKey(id) && tasks[id].Parent == parent && !tasks[id].Delivered))
                || (delivering.TryGetValue(parent, out flight) && !flight.Cancelled && !flight.Adopted
                    && flight.Done.Any(item => SameEnded(item, parent) && !item.Task.Delivered));
        }
    }

    // A leader awaiting its owner must not be woken by a report. Use the normal result format
    // so a saved reply can include the same evidence even after the driver and queue are gone.
    internal Dictionary<string, string> PendingReports(string parent) {
        lock (gate) {
            List<string> ids;
            if (!owed.TryGetValue(parent, out ids)) return new Dictionary<string, string>();
            return ids.Where(tasks.ContainsKey).Select(id => tasks[id])
                .Where(t => t.Parent == parent && !t.Delivered && !Open(t)).ToDictionary(t => t.Id, Report);
        }
    }
    static string Report(Task task) { return Told(new List<Task> { task }, new List<Task>(), 0); }
    internal void ReportsSent(string parent, Dictionary<string, string> sent) {
        lock (gate) {
            foreach (var pair in sent) {
                Task task;
                if (!tasks.TryGetValue(pair.Key, out task) || task.Parent != parent || Open(task) || Report(task) != pair.Value) continue;
                task.Delivered = task.Returned = true;
                Forget(task);
            }
        }
    }

    /// Whether queued results or questions for `parent` hit the automatic retry cap and are not currently in flight.
    internal bool DeliveryBlocked(string parent) {
        if (String.IsNullOrEmpty(parent)) return false;
        lock (gate) {
            RetryState state;
            return MaxDeliveryRetries > 0 && !delivering.ContainsKey(parent)
                && retries.TryGetValue(parent, out state) && state.Failures >= MaxDeliveryRetries
                && HasDeliverableLocked(parent);
        }
    }

    // ---- what the phone lists
    /// The task a conversation runs, where it is one: shown in the lists under the one that gave it out.
    public Task Of(string terminal) {
        if (String.IsNullOrEmpty(terminal)) return null;
        lock (gate) return tasks.Values.FirstOrDefault(t => t.Child == terminal);
    }
    public Task[] Given(string parent) {
        lock (gate) return tasks.Values.Where(t => t.Parent == parent).OrderBy(t => t.Started).ToArray();
    }

    internal Binding Capture(string parent, string id, string terminal) {
        lock (gate) {
            Task t;
            if (!tasks.TryGetValue(id, out t) || t.Parent != parent || t.Child != terminal || t.LaunchInfo == null) return null;
            var opened = t.LaunchInfo;
            if (opened.Terminal != terminal || opened.Root.Length == 0 || opened.Folder.Length == 0) return null;
            return new Binding { ParentTool = t.ParentTool, Id = id, Terminal = terminal, Tool = t.Tool, Session = t.Session,
                Project = opened.Project, Root = opened.Root, Folder = opened.Folder, Mode = opened.Mode, Started = t.Started,
                RetryAt = t.RetryAt, Retries = t.Retries, Words = t.RetryAt > 0 ? t.Words : null,
                Read = t.Read, Model = t.Model, Effort = t.Effort, Isolated = t.Isolated, Worktree = t.Worktree,
                WorktreeId = t.WorktreeId, Branch = t.Branch, Files = t.Files, References = t.References, After = t.After };
        }
    }

    // A timed quota retry also needs the original verified binding. Never restore approvals or deliveries.
    internal void Restore(Teams.Team team, string parent, string tool) {
        Teams.Seat leader;
        if (!team.Sessions.TryGetValue("leader", out leader) || leader.Tool != tool || team.Lead != parent) return;
        foreach (var card in team.Tasks) {
            string id = Word(card, "task_id"), state = Word(card, "state"), dir = Word(card, "dir");
            Binding b;
            if (!team.Bindings.TryGetValue(id, out b) || b == null || b.Team != team.Id || b.Id != id ||
                b.ParentTool != tool || b.ParentSession != leader.Id || !Regex.IsMatch(id, @"\A[a-f0-9]{8}\z") ||
                b.Terminal != Word(card, "terminal") || !team.Opened.Contains(b.Terminal) ||
                b.Tool != Word(card, "tool") || String.IsNullOrEmpty(b.Session) || b.Session != Word(card, "session") ||
                Tool.Of(b.Tool) == null || !Tool.Of(b.Tool).ValidSession(b.Session) ||
                !team.Past.Any(s => s.Tool == b.Tool && s.Id == b.Session) ||
                team.Tasks.Count(t => Word(t, "task_id") == id || (Word(t, "session") == b.Session && Word(t, "tool") == b.Tool)) != 1 ||
                b.Started.ToString(CultureInfo.InvariantCulture) != Word(card, "started") || !Fresh(b) ||
                (state != "completed" && state != "failed" && state != "cancelled" &&
                    !(state == "queued" && b.RetryAt > 0 && b.Retries < 3 && b.RetryAt.ToString(CultureInfo.InvariantCulture) == Word(card, "retry_at"))) ||
                b.Project != (dir.Length > 0 ? dir : team.Dir) || !team.Dirs.Contains(b.Project) ||
                String.IsNullOrEmpty(b.Root) || String.IsNullOrEmpty(b.Folder) ||
                !new[] { "read", "edit", "full" }.Contains(b.Mode) || b.Read != card.ContainsKey("read") ||
                (b.Read == true && (b.Mode != "read" || !true.Equals(card["read"]))) ||
                b.Model != Word(card, "model") || b.Effort != Word(card, "effort") ||
                b.Isolated != card.ContainsKey("worktree") || b.Worktree != Word(card, "worktree") || b.Branch != Word(card, "branch") ||
                (b.Isolated == true ? String.IsNullOrEmpty(b.WorktreeId) || b.Worktree != b.Folder || b.Branch.Length == 0 : b.Folder != b.Root) ||
                b.Files == null || !b.Files.SequenceEqual(Many(card, "files")) || b.After == null || !b.After.SequenceEqual(Many(card, "after")) ||
                b.References == null || ReferencePaths(b.References) == null || !b.References.SequenceEqual(Many(card, "references"))) continue;
            string title = Word(card, "title"), suffix = Selection(b.Model, b.Effort, Word(card, "default_model"));
            if (suffix.Length > 0 && title.EndsWith(suffix)) title = title.Substring(0, title.Length - suffix.Length);
            var task = new Task { Id = id, Parent = parent, ParentTool = tool, Tool = b.Tool, Session = b.Session,
                State = state, Started = b.Started, Ended = state == "queued" ? 0 : b.Started, Delivered = state != "queued", Title = title, Kind = Word(card, "kind"),
                RetryAt = state == "queued" ? b.RetryAt : 0, Retries = b.Retries, Words = b.Words ?? "",
                Dir = dir, FileScope = b.Project == team.Dir ? "" : b.Project, Model = b.Model, Effort = b.Effort,
                DefaultModel = Word(card, "default_model"), ModelNote = Word(card, "model_note"), Read = b.Read.Value, Isolated = b.Isolated.Value, Worktree = b.Worktree,
                WorktreeId = b.WorktreeId, Branch = b.Branch, Files = b.Files, References = b.References, After = b.After, Restore = b,
                Live = LiveGrant.Kept(card.ContainsKey("live") ? card["live"] : null) };
            // (a conversation that came back with this program is the task's still: it is not opened a second time)
            bool open = StateOf(b.Terminal).Length > 0 && hands.SessionOf != null && hands.SessionOf(b.Terminal) == b.Session;
            lock (gate) if (!tasks.ContainsKey(id)) {
                if (open) { task.Child = b.Terminal; hadChild.Add(b.Terminal); }
                tasks.Add(id, task);
            }
        }
    }
    static bool Fresh(Binding b) { long age = Now() - b.Started; return age >= 0 && age <= 30L * 86400000; }

    // ---- when a task begins
    /// Why a task cannot begin yet, in words; "" where it can. (Inside the gate.)
    string Waits(Task task) {
        Func<Task, string> name = t => "「" + t.Title + "」";
        var before = task.After.Where(tasks.ContainsKey).Select(id => tasks[id]).Where(Open).ToArray();
        if (before.Length > 0) return "等 " + String.Join("、", before.Select(name)) + " 完成";
        // two that change the same files in one folder do not work at once; the earlier one goes first
        var others = tasks.Values.Where(t => t != task && t.Parent == task.Parent && t.State != "queued" && Open(t)).ToArray();
        if (!task.Read && !task.Isolated) {
            var clash = others.FirstOrDefault(t => !t.Read && !t.Isolated && SameProject(t, task) && t.Files.Any(a => task.Files.Any(b => Overlap(a, b))));
            if (clash != null) return name(clash) + " 正在改同样的文件，等它完成";
        }
        return others.Length >= MostRunning ? "同时进行的子任务已满，等空位" : "";
    }
    static bool SameProject(Task a, Task b) { return String.Equals(a.FileScope, b.FileScope, StringComparison.OrdinalIgnoreCase); }
    static bool Overlap(string a, string b) {
        return String.Equals(a, b, StringComparison.OrdinalIgnoreCase) || a.StartsWith(b + "/", StringComparison.OrdinalIgnoreCase) || b.StartsWith(a + "/", StringComparison.OrdinalIgnoreCase);
    }
    /// Begins what no longer has to wait; a task that needed one that did not complete is not begun, and that is told.
    void Advance(string parent) {
        if (String.IsNullOrEmpty(parent) || parent.StartsWith(Absent, StringComparison.Ordinal)) return;
        while (true) {
            Task next = null; string refused = null; bool blocked = false;
            lock (gate) {
                foreach (var task in tasks.Values.Where(t => t.Parent == parent && t.State == "queued").OrderBy(t => t.Started)) {
                    if (task.RetryAt > 0) continue;
                    var lost = task.After.Where(tasks.ContainsKey).Select(id => tasks[id]).FirstOrDefault(t => t.State == "failed" || t.State == "cancelled");
                    if (lost != null) { next = task; blocked = true; refused = "前置子任务「" + lost.Title + "」没有完成"; break; }
                    string why = Waits(task);
                    task.Note = why.Length > 0 ? why : "";
                    if (why.Length == 0) { next = task; task.State = "running"; task.Started = Now(); break; }
                }
            }
            if (next == null) return;
            bool capacity = false;
            if (!blocked) refused = TryLaunch(next, out capacity);
            if (capacity) { Show(next); return; }
            if (refused != null) lock (gate) { End(next, "failed", refused, false); Owe(parent, next.Id, false); }
            Show(next);
        }
    }
    // ---- work online (LiveGrant.cs)
    Online LiveOf(string parent) { return hands.LiveOf == null || String.IsNullOrEmpty(parent) ? null : hands.LiveOf(parent); }
    bool ReadsOnly(string terminal) { return hands.ReadsOnly != null && !String.IsNullOrEmpty(terminal) && hands.ReadsOnly(terminal); }
    /// Whether a conversation leads a team or works for one: only these are offered `live_check`.
    public bool MayCheck(string terminal) { var task = Of(terminal); return LiveOf(task == null ? terminal : task.Parent) != null; }
    /// Why a task may not do online what it was given to; "" where it may.
    string LiveBarred(Task task) {
        var online = LiveOf(task.Parent);
        if (online == null) return "缺少授权：只有协作任务可以派出线上工作。普通对话里由当前 AI 按用户的要求处理。";
        return LiveGrant.Refusal(online.Grant, task.Dir.Length > 0 ? task.Dir : online.Home, task.Live.Service, task.Live.Actions, task.Read || ReadsOnly(task.Parent));
    }
    /// What a task of a team is told of work online: always with its first words, later where that changed since.
    string LiveNews(Task task, bool first = false) {
        var online = task.Read ? null : LiveOf(task.Parent);
        if (online == null) return "";
        string project = task.Dir.Length > 0 ? task.Dir : online.Home;
        long now = online.Grant != null && online.Grant.Projects.Contains(project) ? online.Grant.At : 0;
        lock (gate) { if (!first && task.LiveTold == now) return ""; task.LiveTold = now; return LiveGrant.Member(online.Grant, project, task.Live); }
    }
    /// The owner took the grant back: those at work hear it at once, the others when they begin or go on.
    public void Withdrawn(string parent) {
        Task[] told;
        lock (gate) {
            told = tasks.Values.Where(t => t.Parent == parent && Open(t) && t.Child.Length > 0 && t.LiveTold != 0).ToArray();
            foreach (var task in told) task.LiveTold = 0;
        }
        foreach (var task in told) try { hands.Say(task.Child, LiveGrant.Withdrawn.Trim()); } catch (Exception) { }
    }
    /// `live_check`: the look before and after a change online, by the leader or by the member that makes it. What came
    /// of it stands on the member's card and in the team's record.
    public Dictionary<string, object> LiveCheck(string terminal, IDictionary<string, object> args) {
        var task = Of(terminal);
        var online = LiveOf(task == null ? terminal : task.Parent);
        if (online == null) return Fail("缺少授权：只有协作任务可以使用 live_check");
        string own = task != null && task.Dir.Length > 0 ? task.Dir : online.Home, project = Word(args, "project");
        if (project.Length == 0) project = own;
        var found = task != null && project != own
            ? new LiveGrant.Verdict { Words = "缺少授权：这项子任务只负责「" + own + "」，不能操作「" + project + "」的线上服务。请由派工方另派。", State = "refused" }
            : LiveGrant.Check(online.Grant, project, args, task != null && task.Read || ReadsOnly(terminal));
        if (found.State.Length > 0) {
            if (task != null) {
                lock (gate) {
                    var work = found.Work ?? task.Live;
                    if (work != null) task.Live = new LiveGrant.Work { Service = work.Service, Actions = work.Actions, State = found.State, Reason = found.Allowed ? "" : found.Words };
                }
                Show(task);
            }
            if (hands.LiveNoted != null) hands.LiveNoted(task == null ? terminal : task.Parent, "线上检查" + (task == null ? "" : "（" + task.Title + "）") + "：" + found.Words);
        }
        return found.Allowed ? Ok(new Dictionary<string, object> { { "text", found.Words } }) : Fail(found.Words);
    }

    string TryLaunch(Task task, out bool capacity) {
        capacity = false;
        try { return Launch(task); }
        catch (TerminalCapacityException) {
            capacity = true;
            lock (gate) {
                task.State = "queued";
                task.Note = "等空闲终端";
                Activity(task);
            }
            return null;
        }
    }
    /// Begins a task's conversation, or goes on with the one it had; null, or why it did not begin.
    string Launch(Task task) {
        Opening one; bool goesOn;
        if (hands.HasTerminalSlot != null && !hands.HasTerminalSlot())
            throw new TerminalCapacityException("最多同时运行 16 个终端");
        lock (gate) goesOn = task.Next.Length > 0 && task.Session.Length > 0;
        string held = goesOn ? Freed(task) : null;
        if (held != null) return held;
        // (one that waited its turn may begin after the owner took the grant back)
        if (!goesOn && task.Live != null && (held = LiveBarred(task)).Length > 0) return held;
        string online = LiveNews(task, !goesOn);
        lock (gate) {
            Activity(task);
            if (goesOn) task.CloseError = "";
            task.Closed = false; task.Closing = false; task.Undecided = false;
            string words = goesOn ? task.Next : Brief(task, task.Words, task.Isolated) + (task.Next.Length > 0 ? "\n\n" + task.Next : "");
            words += online;
            task.Next = "";
            task.Child = Guid.NewGuid().ToString("N");
            one = new Opening { Terminal = task.Child, Parent = task.Parent, ParentTool = task.ParentTool, Tool = task.Tool, Model = task.Model, Effort = task.Effort, Title = task.Title,
                Words = words, Dir = task.Dir, Session = goesOn ? task.Session : "", Read = task.Read, Worktree = task.Isolated,
                WorktreePath = task.Worktree, WorktreeId = task.WorktreeId, Branch = task.Branch };
        }
        Began began;
        try { began = hands.Begin(one); }
        catch (TerminalCapacityException) { throw; }
        catch (ArgumentException ex) { return ex.Message; }
        catch (InvalidOperationException ex) { return ex.Message; }
        lock (gate) {
            task.Child = began.Terminal; hadChild.Add(began.Terminal);
            task.LaunchInfo = began;
            task.Restore = new Binding { Id = task.Id, Terminal = began.Terminal, Tool = task.Tool, Session = task.Session,
                Project = began.Project, Root = began.Root, Folder = began.Folder, Mode = began.Mode,
                Model = task.Model, Effort = task.Effort, Files = task.Files, References = task.References, After = task.After,
                Read = task.Read, Isolated = task.Isolated, Worktree = task.Worktree, WorktreeId = task.WorktreeId,
                Branch = task.Branch, Started = task.Started };
            if (task.Isolated) { task.Worktree = began.Worktree ?? ""; task.WorktreeId = began.WorktreeId ?? ""; task.Branch = began.Branch ?? ""; }
            task.Restore.Worktree = task.Worktree; task.Restore.WorktreeId = task.WorktreeId; task.Restore.Branch = task.Branch;
        }
        return null;
    }
    /// Conversations that were begun: only of these it can be said that they are gone.
    readonly HashSet<string> hadChild = new HashSet<string>();
    /// A task is begun from the start by another conversation. (Inside the gate.)
    void Again(Task task, string why, string note) {
        Activity(task);
        task.Generation++;
        task.Session = ""; task.Result = ""; task.Error = ""; task.Ended = 0; task.Started = Now(); task.Delivered = false; task.Returned = false; task.Theirs = false; task.Nudged = 0;
        task.Next = (why.Length > 0 ? "【接手】" + why + "。前一位可能已经改了一部分，先看 git diff 和相关文件，在已有改动上接着做，正确的部分不要重做。" : "")
            + (String.IsNullOrEmpty(note) ? "" : "\n【用户补充】" + note);
        task.Note = Waits(task);
        task.State = task.Note.Length > 0 ? "queued" : "running";
    }
    public string[] Candidates(string parent, out bool automatic) {
        var crew = hands.CrewOf == null ? null : hands.CrewOf(parent);
        automatic = crew == null;
        return automatic ? hands.Policy.Chats(true)
            : crew.Where(s => hands.Policy.Allows(s.Tool)).Select(s => s.Tool).Distinct().ToArray();
    }
    Crew.Seat Pick(Task task, Crew.Seat[] crew) {
        var seats = crew ?? (hands.Available == null ? new string[0] : hands.Available() ?? new string[0]).Select(t => new Crew.Seat { Tool = t }).ToArray();
        string[] passed; Dictionary<string, int> busy;
        lock (gate) {
            passed = task.Tried.Concat(spent.Where(p => p.Value > Now()).Select(p => p.Key)).ToArray();
            busy = tasks.Values.Where(t => t.Parent == task.Parent && t != task && Open(t)).GroupBy(t => t.Tool).ToDictionary(g => g.Key, g => g.Count());
        }
        return Crew.Pick(task.Kind, task.ParentTool, seats.Where(s => !passed.Contains(s.Tool) && hands.Policy.Allows(s.Tool, crew == null)), Used, tool => busy.ContainsKey(tool) ? busy[tool] : 0);
    }
    double Used(string tool) {
        try { return ToolPolicy.Usage(hands.Limits == null ? null : hands.Limits(tool)); }
        catch (Exception) { return Double.NaN; }
    }

    // ---- a turn that ended while what it waits for still runs
    /// What a task that handed in a note of progress is sent back with.
    public const string KeepAtIt = "【子任务】请等到当前操作返回，继续核对、修复并复测，完成后交回结果。确实无法继续时，写明阻塞原因和需要决定的事项。";
    const int MostNudges = 2;
    static readonly Regex Underway = new Regex(
        @"(?:正在|还在|仍在)(?:运行|执行|跑|等待|等(?!待)|进行|测试|构建|编译|生成|检查|核对|验证|查看)(?!的)|待.{0,24}(?:返回|完成|结束|出来|跑完)后|等.{0,24}(?:结果|完成|结束|跑完|返回)(?:后|再)|稍后(?:回报|汇报|继续|再)"
        + @"|\b(?<!was )(?<!were )(?<!had been )(?<!no longer )(?:still running|in progress|waiting for)\b"
        + @"|\b(?:will|['’]ll) (?:report|continue)\b|\b(?:once|as soon as) (?:it|they|the \w+) (?:finish(?:es)?|completes?|ends?|returns?)\b"
        // "I'm checking … now", a sentence that begins "Checking … now" with no one named, and "Now checking …"
        + @"|\b(?:I['’]m|I am|we['’]re|we are) (?:still |currently )?" + Doing + @" [^.!?\r\n]+\bnow\b"
        + @"|(?:^|(?<=[.!?;:\n]\s*))" + Doing + @" [^.!?\r\n]+\bnow\b|(?:^|(?<=[.!?;:\n]\s*))now " + Doing + @"\b", RegexOptions.IgnoreCase);
    const string Doing = @"(?:generating|running|building|testing|compiling|checking|verifying|reviewing|inspecting|looking (?:at|into)|working on)";
    static readonly Regex Blocked = new Regex(
        @"^[ \t>*_`#-]*(?:(?:阻塞|受阻|Blocked)[*_`]*[ \t]*[:：][*_` \t]*[^\s*_`]|\b(?:I|we) (?:cannot|can['’]t) (?:continue|proceed)\b|(?:我(?:们)?)?(?:目前|暂时)?无法继续)",
        RegexOptions.IgnoreCase | RegexOptions.Multiline);
    static readonly Regex CompletedWork = new Regex(
        @"已(?:经)?(?:全部|均|都)?(?:通过|完成|跑完)|(?:核对|查验|验证|检查|复核)了|(?:测试|检查)(?:全部|均|都)?通过"
        + @"|\b(?:I|we) (?:inspected|confirmed|verified)\b|\b(?<!not )(?:passed|succeeded)\b", RegexOptions.IgnoreCase);
    public static bool Progress(string said) {
        if (Blocked.IsMatch(said ?? "")) return false;
        var paragraphs = Regex.Split((said ?? "").Trim(), @"\n\s*\n");
        string last = paragraphs[paragraphs.Length - 1];
        if (last.Length > 400) last = last.Substring(last.Length - 400);
        var pending = Underway.Matches(last).Cast<Match>().LastOrDefault();
        return pending != null && !CompletedWork.IsMatch(last, pending.Index + pending.Length);
    }
    /// Whether a result leaves something to its giver or the owner: it is blocked, asks, or names what is to be decided
    /// ("需要用户决定：…", but not "无需用户确认" or "需要用户决定的事：无").
    public static bool Undecided(string said) {
        said = (said ?? "").Trim();
        if (Asking.IsMatch(said)) return true;
        return Blocked.Matches(said).Cast<Match>().Concat(Deciding.Matches(said).Cast<Match>()).Any(m => {
            string before = said.Substring(Math.Max(0, m.Index - 10), Math.Min(10, m.Index));
            return !Denied.IsMatch(before) && !Nothing.IsMatch(said.Substring(m.Index + m.Length - (m.Value.EndsWith("无") ? 1 : 0)));
        });
    }
    static readonly Regex Asking = new Regex(@"^[ \t>*_`#-]*(?:TEAM|PANEL)\s*[:：]\s*WAIT\b|[?？][\s*_`）)」”]*\z", RegexOptions.IgnoreCase | RegexOptions.Multiline);
    static readonly Regex Deciding = new Regex(@"(?:需要?|待|等待?|请)(?:用户|你|您|派工方|领队)[^。！!；;\n]{0,12}?(?:决定|确认|批准|授权|选择|拍板|答复|回答)");
    static readonly Regex Denied = new Regex(@"(?:无|没|不|未)[^。！!；;，,\n]*\z");
    static readonly Regex Nothing = new Regex(@"\A[^。！!；;，,：:\n]{0,8}[:：]?[\s*_`-]*(?:没有|(?:无|暂无|不涉及|none)(?=[\s。.，,；;！!*_`]|\z))", RegexOptions.IgnoreCase);
    // ---- inside
    static bool Open(Task t) { return t.State == "running" || t.State == "waiting" || t.State == "queued"; }
    Task Mine(string parent, string id) {
        lock (gate) { Task task; return tasks.TryGetValue((id ?? "").Trim(), out task) && task.Parent == parent ? task : null; }
    }
    bool Settle(Task task) {
        string child, ask;
        lock (gate) {
            if (task.State != "waiting") return false;
            child = task.Child; ask = task.Ask;
        }
        if (StateOf(child) == "confirm") return false;
        lock (gate) {
            if (task.State != "waiting" || task.Child != child || task.Ask != ask) return false;
            Unask(task);
            return true;
        }
    }
    void Unask(Task task) {
        Activity(task);
        task.State = "running"; task.Ask = ""; task.Question = ""; task.Choices.Clear();
        RemoveFrom(asked, task.Parent, task.Id);
        if (!HasDeliverableLocked(task.Parent)) retries.Remove(task.Parent);
    }
    /// A task is over. (Inside the gate.)
    void End(Task task, string state, string error, bool told) {
        Activity(task);
        task.RetryAt = 0;
        task.Generation++;
        task.State = state; task.Error = error ?? ""; task.Note = ""; task.Next = ""; task.Ended = Now(); task.Delivered = told;
        task.Ask = ""; task.Question = ""; task.Choices.Clear();
        if (told) Forget(task);
        else RemoveFrom(asked, task.Parent, task.Id);
        // the oldest that are over and told are forgotten, so that a long conversation does not gather them for ever
        var over = tasks.Values.Where(t => t.Parent == task.Parent && t != task && !Open(t) && t.Delivered).OrderBy(t => t.Ended).ToArray();
        for (int i = 0; i < over.Length - MostKept; i++) Drop(over[i]);
    }
    void Drop(Task task) { Forget(task); tasks.Remove(task.Id); hadChild.Remove(task.Child); }
    string StateOf(string terminal) {
        return String.IsNullOrEmpty(terminal) ? "" : terminal.StartsWith(Absent, StringComparison.Ordinal) ? "busy" : hands.StateOf(terminal) ?? "";
    }
    /// Whether `parent` may be woken right now; always called outside `gate` because callbacks may take agent/team locks.
    bool CanDeliver(string parent, bool requireIdle) {
        if (String.IsNullOrEmpty(parent) || parent.StartsWith(Absent, StringComparison.Ordinal)) return false;
        string state = StateOf(parent);
        if (requireIdle ? state != "idle" : state.Length == 0 || state == "confirm") return false;
        return hands.CanRetryDelivery == null || hands.CanRetryDelivery(parent);
    }
    void Owe(string parent, string id, bool question) {
        var into = question ? asked : owed;
        List<string> list;
        if (!into.TryGetValue(parent, out list)) into[parent] = list = new List<string>();
        if (!list.Contains(id)) {
            list.Add(id);
            retries.Remove(parent);
        }
    }
    void PrependOwed(string parent, List<string> ids, bool question) {
        var into = question ? asked : owed;
        List<string> existing;
        if (!into.TryGetValue(parent, out existing)) {
            into[parent] = new List<string>(ids);
            return;
        }
        var merged = new List<string>(ids.Count + existing.Count);
        foreach (string id in ids) if (!merged.Contains(id)) merged.Add(id);
        foreach (string id in existing) if (!merged.Contains(id)) merged.Add(id);
        into[parent] = merged;
    }
    static void RemoveFrom(Dictionary<string, List<string>> map, string parent, string id) {
        List<string> list;
        if (!map.TryGetValue(parent, out list)) return;
        list.Remove(id);
        if (list.Count == 0) map.Remove(parent);
    }
    void Forget(Task task) {
        RemoveFrom(owed, task.Parent, task.Id);
        RemoveFrom(asked, task.Parent, task.Id);
        if (!HasDeliverableLocked(task.Parent)) retries.Remove(task.Parent);
    }
    bool SameEnded(DeliveryItem item, string expectedParent) {
        Task current;
        return tasks.TryGetValue(item.Task.Id, out current) && ReferenceEquals(current, item.Task)
            && current.Parent == expectedParent && !Open(current) && current.Generation == item.Generation;
    }
    bool OwedReady(string parent, string id) {
        Task t;
        return tasks.TryGetValue(id, out t) && t.Parent == parent && !t.Delivered && (!Open(t) || t.SwitchNote.Length > 0 || (t.State == "running" && t.StallNudges >= 2));
    }
    bool AskedReady(string parent, string id) {
        Task t;
        return tasks.TryGetValue(id, out t) && t.Parent == parent && t.State == "waiting";
    }
    bool HasDeliverableLocked(string parent) {
        List<string> list;
        return (owed.TryGetValue(parent, out list) && list.Any(id => OwedReady(parent, id)))
            || (asked.TryGetValue(parent, out list) && list.Any(id => AskedReady(parent, id)));
    }
    bool PruneAndHasDeliverableLocked(string parent) {
        List<string> list;
        if (owed.TryGetValue(parent, out list)) { list.RemoveAll(id => !OwedReady(parent, id)); if (list.Count == 0) owed.Remove(parent); }
        if (asked.TryGetValue(parent, out list)) { list.RemoveAll(id => !AskedReady(parent, id)); if (list.Count == 0) asked.Remove(parent); }
        return owed.ContainsKey(parent) || asked.ContainsKey(parent);
    }
    bool RetryDueLocked(string parent, long now) {
        RetryState state;
        if (!retries.TryGetValue(parent, out state)) return true;
        if (MaxDeliveryRetries > 0 && state.Failures >= MaxDeliveryRetries) return false;
        return now >= state.NextAt;
    }
    void RecordDeliveryFailure(string parent) {
        RetryState state;
        if (!retries.TryGetValue(parent, out state)) retries[parent] = state = new RetryState();
        state.Failures++;
        long baseMs = DeliveryRetryMs > 0 ? DeliveryRetryMs : 0;
        long maxMs = DeliveryRetryMaxMs > 0 ? Math.Max(baseMs, DeliveryRetryMaxMs) : baseMs;
        long delay = baseMs;
        if (delay > 0) {
            int shift = Math.Min(state.Failures - 1, 20);
            long factor = 1L << shift;
            delay = delay > maxMs / factor ? maxMs : delay * factor;
        }
        state.NextAt = NowMs() + delay;
    }
    public void StopAll(string parent, string why) {
        Task[] stopping;
        lock (gate) {
            InFlight flight;
            if (delivering.TryGetValue(parent, out flight)) flight.Cancelled = true;
            owed.Remove(parent);
            asked.Remove(parent);
            retries.Remove(parent);
            stopping = tasks.Values.Where(t => t.Parent == parent && Open(t)).ToArray();
            foreach (var task in stopping) End(task, "cancelled", why, true);
            foreach (var ended in tasks.Values.Where(t => t.Parent == parent && !Open(t) && !t.Delivered)) ended.Delivered = true;
        }
        foreach (var task in stopping) { Halt(task); Show(task); }
    }
    void Halt(Task task) {
        string child = task.Child;
        if (child.Length == 0) return;
        // Cancellation marks the task ended before Turned can record its session.
        string session = hands.SessionOf == null ? "" : hands.SessionOf(child);
        lock (gate) if (task.Child == child && !String.IsNullOrEmpty(session)) task.Session = session;
        try { hands.Stop(child); } catch (Exception) { }
        Retire(task, child, task.Session);
    }
    void RetryNudge(Task task, string terminal, int step) {
        lock (gate) {
            if (task.State != "running" || task.StallNudges != step || (step == 1 ? task.Child : task.Parent) != terminal) return;
            task.StallNudges--;
            task.Note = step == 1 ? "自动跟进发送失败，稍后重试" : "通知领队失败，稍后重试";
            task.LastActivity = Now();
        }
        Show(task);
    }
    /// Tells a conversation what is owed to it: the results of its tasks that ended and the questions they ask.
    void Deliver(string parent, bool resetCap = false) {
        string words;
        InFlight flight;
        lock (gate) {
            if (delivering.ContainsKey(parent)) return;
            List<string> results, questions;
            owed.TryGetValue(parent, out results); asked.TryGetValue(parent, out questions);
            var pending = (results ?? new List<string>()).Where(tasks.ContainsKey).Select(id => tasks[id]).Where(t => t.Parent == parent && !t.Delivered).ToList();
            var done = pending.Where(t => !Open(t)).Select(t => new DeliveryItem { Task = t, Generation = t.Generation }).ToList();
            var stalled = pending.Where(t => t.State == "running" && t.StallNudges >= 2).ToList();
            var waiting = (questions ?? new List<string>()).Where(tasks.ContainsKey).Select(id => tasks[id]).Where(t => t.Parent == parent && t.State == "waiting").Select(t => new QuestionItem { Task = t, Ask = t.Ask }).ToList();
            owed.Remove(parent); asked.Remove(parent);
            var switched = pending.Where(t => t.SwitchNote.Length > 0).ToList();
            if (done.Count == 0 && waiting.Count == 0 && stalled.Count == 0 && switched.Count == 0) {
                retries.Remove(parent);
                return;
            }
            RetryState retry;
            if (resetCap && MaxDeliveryRetries > 0 && retries.TryGetValue(parent, out retry) && retry.Failures >= MaxDeliveryRetries)
                retries.Remove(parent);
            int still = tasks.Values.Count(t => t.Parent == parent && (t.State == "running" || t.State == "queued"));
            var doneTasks = done.Select(d => d.Task).ToList();
            var waitingTasks = waiting.Select(w => w.Task).ToList();
            words = doneTasks.Count + waitingTasks.Count > 0 ? Told(doneTasks, waitingTasks, still) : "";
            foreach (var task in switched)
                words += (words.Length > 0 ? "\n\n" : "") + "【成员切换】子任务 " + task.Id + "：" + task.SwitchNote + "。";
            foreach (var task in stalled)
                words += (words.Length > 0 ? "\n\n" : "") + "【自动跟进】子任务 " + task.Id + "（" + Who(task) + "）跟进后仍无进展，请决定纠偏、取消或换人。";
            flight = new InFlight { Done = done, Waiting = waiting, Stalled = stalled };
            flight.Switched = switched.ToDictionary(t => t, t => t.SwitchNote);
            delivering[parent] = flight;
        }
        bool sent = false;
        try {
            hands.Say(parent, words);
            sent = true;
        } catch (Exception) {
            sent = false;
        } finally {
            List<Task> retryStalled = null;
            lock (gate) {
                InFlight active;
                if (delivering.TryGetValue(parent, out active) && ReferenceEquals(active, flight)) delivering.Remove(parent);
                if (sent) {
                    if (!flight.Cancelled && !flight.Adopted) {
                        foreach (var pair in flight.Switched) if (pair.Key.SwitchNote == pair.Value) pair.Key.SwitchNote = "";
                        foreach (var item in flight.Done) {
                            if (SameEnded(item, parent)) { item.Task.Delivered = true; item.Task.Returned = true; }
                        }
                        retries.Remove(parent);
                    }
                } else {
                    if (!flight.Cancelled && !flight.Adopted) {
                        bool requeued = false;
                        var restoreDone = new List<string>();
                        foreach (var task in flight.Switched.Keys) if (OwedReady(parent, task.Id)) restoreDone.Add(task.Id);
                        foreach (var item in flight.Done) {
                            if (SameEnded(item, parent) && !item.Task.Delivered) restoreDone.Add(item.Task.Id);
                        }
                        if (restoreDone.Count > 0) {
                            PrependOwed(parent, restoreDone, false);
                            requeued = true;
                        }
                        var restoreWaiting = new List<string>();
                        foreach (var item in flight.Waiting) {
                            if (tasks.ContainsKey(item.Task.Id) && item.Task.Parent == parent && item.Task.State == "waiting" && item.Task.Ask == item.Ask)
                                restoreWaiting.Add(item.Task.Id);
                        }
                        if (restoreWaiting.Count > 0) {
                            PrependOwed(parent, restoreWaiting, true);
                            requeued = true;
                        }
                        if (requeued) RecordDeliveryFailure(parent);
                        else if (!HasDeliverableLocked(parent)) retries.Remove(parent);
                    }
                    if (!flight.Cancelled && !flight.Adopted && flight.Stalled.Count > 0) retryStalled = flight.Stalled;
                }
            }
            if (retryStalled != null) foreach (var task in retryStalled) RetryNudge(task, parent, 2);
        }
        if (sent) {
            if (!flight.Cancelled && !flight.Adopted && flight.AfterDelivery != null) flight.AfterDelivery();
            Tidy();
        }
    }
    /// The message that brings results and questions back. It says whose they are, so that it is not taken for the
    /// user's own words.
    static string Told(List<Task> done, List<Task> waiting, int still) {
        var text = new StringBuilder(done.Count > 0 ? "【子任务结果】以下是你派出的子任务的结果，由 Remote AI 送回，不是用户的新要求。" : "【子任务提问】你派出的子任务在等回答，由 Remote AI 转来，不是用户的新要求。");
        int room = ResultChars;
        foreach (var task in done) {
            text.Append("\n\n## 子任务 " + task.Id + "（" + Who(task) + "）" + Ending(task));
            if (task.Worktree.Length > 0) text.Append("\n改动在独立工作树 " + task.Worktree + (task.Branch.Length > 0 ? "（分支 " + task.Branch + "）" : "") + "，主目录未改动；是否合入由你检查后决定。");
            if (task.ModelNote.Length > 0) text.Append("\n" + task.ModelNote + "。");
            string result = task.Result.Trim();
            if (result.Length == 0) continue;
            if (result.Length <= room) { text.Append("\n" + result); room -= result.Length; }
            else if (room == ResultChars) { text.Append("\n" + ProcessText.FoldHeadTail(result, room) + "\n（中间已省略，全文用 task_status 读取，task_id: " + task.Id + "）"); room = 0; }
            else text.Append("\n结果较长，用 task_status 读取（task_id: " + task.Id + "）。");
        }
        foreach (var task in waiting) {
            text.Append("\n\n## 子任务 " + task.Id + "（" + Who(task) + "）在等回答\n" + task.Question + "\n选项：" + Choices(task));
        }
        if (waiting.Count > 0)
            text.Append("\n\n答案能从任务和用户的要求推出时，用 task_answer 回答（task_id 和选项序号）；推不出时先问用户。用户也可以在手机上直接回答。");
        if (still > 0) text.Append("\n\n还有 " + still + " 个子任务没有结束，完成后会再送来，不必等待或查询。");
        if (done.Count > 0) text.Append("\n\n请据此继续原来的工作。同一项工作要补充或返工，用 task_send 交给原来的子任务。");
        return text.ToString();
    }
    static string Selection(string model, string effort, string defaultModel) {
        string display = model.Length > 0 ? model : defaultModel.Length > 0 ? "工具默认 " + defaultModel : "";
        return (display.Length > 0 ? " · " + display : "") + (effort.Length > 0 ? " · " + effort : "");
    }
    static string Who(Task task) { return (task.Dir.Length > 0 ? "【" + task.Dir + "】" : "") + Tool.LabelOf(task.Tool) + " · " + task.Title + Selection(task.Model, task.Effort, task.DefaultModel); }
    static string Ending(Task task) {
        string took = Took(task);
        if (task.State == "completed") return "已完成" + (took.Length > 0 ? "，用时 " + took : "");
        if (task.State == "cancelled") return "已停止" + (task.Error.Length > 0 ? "：" + task.Error : "");
        return "失败" + (task.Error.Length > 0 ? "：" + task.Error : "");
    }
    static string Took(Task task) {
        if (task.Ended <= task.Started) return "";
        long seconds = (task.Ended - task.Started) / 1000;
        return seconds < 60 ? seconds + " 秒" : seconds / 60 + " 分 " + seconds % 60 + " 秒";
    }
    static string Choices(Task task) {
        return String.Join("；", task.Choices.Select((c, i) => (i + 1) + ". " + c));
    }
    static readonly Dictionary<string, string> States = new Dictionary<string, string> {
        { "queued", "排队中" }, { "running", "进行中" }, { "waiting", "在等回答" }, { "completed", "已完成" }, { "failed", "失败" }, { "cancelled", "已停止" } };
    public static string StateWord(string state) { string word; return States.TryGetValue(state ?? "", out word) ? word : state; }
    /// What a task tool (`delegate_task`, `task_status`, `task_cancel`, `task_answer`) answers, in words the AI reads.
    public static string Said(string tool, Dictionary<string, object> back) {
        Func<string, string> word = key => back.ContainsKey(key) && back[key] != null ? Convert.ToString(back[key], CultureInfo.InvariantCulture) : "";
        string id = word("task_id"), state = word("state"), who = Tool.LabelOf(word("tool")) + " · " + word("title") + Selection(word("model"), word("effort"), word("default_model"));
        if (word("dir").Length > 0) who = "【" + word("dir") + "】" + who;
        string stateWords = States.ContainsKey(state) ? States[state] : state;
        var text = new StringBuilder();
        if (tool == Peers.DelegateToolName && word("how").Length == 0) {
            text.Append((state == "queued" ? "子任务已排队 " : "已派出子任务 ") + id + "（" + who + "）。");
            if (state == "queued") text.Append(word("note") + "，之后自动开始。");
            if (word("worktree").Length > 0) text.Append("它在独立工作树 " + word("worktree") + "（分支 " + word("branch") + "）里工作。");
        } else if (tool == Peers.SendToolName || tool == Peers.DelegateToolName) {
            string how = word("how");
            text.Append(how == "told" ? "已转告子任务 " + id + "（" + who + "）。" : how == "queued" ? "子任务 " + id + "（" + who + "）还在排队，开始时会一并看到。" : "子任务 " + id + "（" + who + "）已在原来的对话里接着做。");
        } else if (tool == Peers.AnswerToolName) {
            text.Append("已回答子任务 " + id + " 的问题，它会接着做。");
        } else {
            text.Append("子任务 " + id + "（" + who + "）：" + stateWords + (word("error").Length > 0 ? "（" + word("error") + "）" : "") + "。");
            if (state == "waiting") text.Append("\n问题：" + word("question") + "\n选项：" + String.Join("；", ((IEnumerable<string>)back["choices"]).Select((c, i) => (i + 1) + ". " + c)));
            if (word("close_error").Length > 0) text.Append("\n" + word("close_error") + "。");
            if (word("result").Length > 0) text.Append("\n\n" + word("result"));
        }
        if ((tool == Peers.DelegateToolName || tool == Peers.StatusToolName) && back.ContainsKey("references"))
            text.Append("\n只读参考文件：" + String.Join("、", (string[])back["references"]));
        if ((tool == Peers.DelegateToolName || tool == Peers.StatusToolName) && word("model_note").Length > 0) text.Append("\n" + word("model_note") + "。");
        if (word("next").Length > 0) text.Append("\n" + word("next"));
        return text.ToString();
    }
    /// What the AI and the phone are shown of a task.
    static Dictionary<string, object> Shown(Task task) {
        var shown = new Dictionary<string, object> {
            { "task_id", task.Id }, { "tool", task.Tool }, { "title", task.Title }, { "state", task.State }, { "terminal", task.Child },
            { "started", task.Started } };
        if (task.Dir.Length > 0) shown["dir"] = task.Dir;
        if (task.Kind.Length > 0) shown["kind"] = task.Kind;
        if (task.Note.Length > 0) shown["note"] = task.Note;
        if (task.RetryAt > 0) shown["retry_at"] = task.RetryAt;
        if (task.Closed) shown["closed"] = true;
        if (task.CloseError.Length > 0) shown["close_error"] = task.CloseError;
        if (task.After.Length > 0) shown["after"] = task.After;
        if (task.Files.Length > 0) shown["files"] = task.Files;
        if (task.References.Length > 0) shown["references"] = task.References;
        if (task.Turns > 0) shown["turns"] = task.Turns;
        if (task.Read) shown["read"] = true;
        if (task.Live != null) shown["live"] = task.Live.Shown();
        if (task.Model.Length > 0) shown["model"] = task.Model;
        if (task.DefaultModel.Length > 0) shown["default_model"] = task.DefaultModel;
        if (task.ModelNote.Length > 0) shown["model_note"] = task.ModelNote;
        if (task.Effort.Length > 0) shown["effort"] = task.Effort;
        if (task.Ended > 0) shown["ended"] = task.Ended;
        if (task.Error.Length > 0) shown["error"] = task.Error;
        if (task.Worktree.Length > 0) { shown["worktree"] = task.Worktree; shown["branch"] = task.Branch; }
        if (task.State == "waiting") {
            shown["question"] = task.Question; shown["choices"] = task.Choices.ToArray();
            if (task.Ask.Length > 0) shown["ask_id"] = task.Ask;
        }
        return shown;
    }
    /// Hands the task's card over as it is now. Cards are made under the gate and handed over outside it, by one thread
    /// at a time: a task that is over can be told of and closed on another thread while its card is still on its way,
    /// and who keeps the cards keeps the last one.
    void Show(Task task) {
        lock (gate) {
            var card = Shown(task);
            card["title"] = task.Title + Selection(task.Model, task.Effort, task.DefaultModel);
            card["t"] = "task";
            card["id"] = "task-" + task.Id;
            string said = task.State == "completed" ? Line(task.Result, 200) : "";
            if (said.Length > 0) card["said"] = said;
            task.Cards.Enqueue(card);
            if (task.Showing) return;
            task.Showing = true;
        }
        while (true) {
            Dictionary<string, object> next;
            lock (gate) {
                if (task.Cards.Count == 0) { task.Showing = false; break; }
                next = task.Cards.Dequeue();
            }
            try { hands.Card(task.Parent, next); } catch (Exception) { }
        }
        var changed = Changed;
        if (changed != null) try { changed(); } catch (Exception) { }
    }
    /// The first words the task's conversation is given: the task, and how it is to work and report.
    string Brief(Task task, string words, bool worktree) {
        // the others at work beside it, and what the ones it waited for handed in
        var before = task.After.Where(tasks.ContainsKey).Select(id => tasks[id]).Where(t => t.State == "completed").ToArray();
        int each = before.Length == 0 ? 0 : HandedChars / before.Length;
        string handed = String.Join("", before.Select(t => "\n\n## 前置工作的结果：" + t.Title + "（" + Tool.LabelOf(t.Tool) + "）"
            + (t.Worktree.Length > 0 ? "\n改动在工作树 " + t.Worktree + "（分支 " + t.Branch + "）" : "") + "\n" + ProcessText.FoldHeadTail(t.Result, each)));
        var beside = task.Isolated ? new Task[0] : tasks.Values.Where(t => t != task && t.Parent == task.Parent && SameProject(t, task) && Open(t) && !t.Read && !t.Isolated).ToArray();
        string others = beside.Length == 0 ? "" : "\n\n## 同一文件夹里同时在做的工作\n" + String.Join("\n", beside.Select(t => "- " + t.Title + (t.Files.Length > 0 ? "（" + String.Join("、", t.Files.Take(8)) + "）" : "")))
            + "\n不要改它们负责的文件，也不要回退不是你做的改动。";
        return "【子任务】" + Tool.LabelOf(task.ParentTool) + " 在另一段对话里把这项工作派给你。下面就是核心要求。若需核对文件路径、前文口径或用户原话，可调用 read_parent_context 按需查看父对话最近几轮或按关键词检索，不要盲猜。\n\n" + words
            + (task.References.Length == 0 ? "" : "\n\n## 只读参考文件（相对项目目录）\n先逐一打开查看，不要修改。无法读取时向派工方说明，不要猜测。\n- " + String.Join("\n- ", task.References))
            + handed + (task.Files.Length > 0 && !task.Read ? "\n\n你负责的文件：" + String.Join("、", task.Files) : "") + others
            + (task.Read ? "\n\n只做检查和建议，不要修改任何文件。" : "")
            + (worktree ? "\n\n你在这个项目的独立 Git 工作树里工作，改动不会影响主目录；不要合并到其它分支。" : "")
            + "\n\n请自己完成，不要再派出子任务。做完后，在回答的最后写清结果、改动的文件和验证证据；需要用户决定的事写明后结束本轮。";
    }
    static string Word(IDictionary<string, object> args, string key) {
        object value; return args != null && args.TryGetValue(key, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture).Trim() : "";
    }
    static string[] Many(IDictionary<string, object> args, string key) {
        object value;
        if (args == null || !args.TryGetValue(key, out value) || value == null) return new string[0];
        var list = value as string == null ? value as IEnumerable : null;
        return (list == null ? Convert.ToString(value, CultureInfo.InvariantCulture).Split(',') : list.Cast<object>().Select(one => Convert.ToString(one, CultureInfo.InvariantCulture)))
            .Select(one => (one ?? "").Trim()).Where(one => one.Length > 0).Take(40).ToArray();
    }
    // Only pass path names. Do not read or copy the referenced data into prompts or task cards.
    static string[] ReferencePaths(object value) {
        var items = value as IList;
        if (items == null || items.Count > 40) return null;
        var paths = new List<string>();
        foreach (object item in items) {
            string path = item as string;
            if (path == null || path.Length > 512 || Regex.IsMatch(path, @"[\p{Cc}\u2028\u2029<>:""|?*#=]")) return null;
            path = path.Replace('\\', '/');
            while (path.StartsWith("./", StringComparison.Ordinal)) path = path.Substring(2);
            if (path.StartsWith("~") || path.Split('/').Any(part => part.TrimEnd(' ', '.').Length == 0)
                || !Regex.IsMatch(path, @"[^/]\.[a-zA-Z0-9_-]+$")
                || Regex.IsMatch(path, @"(^|/)(\.env|credentials?|secrets?|auth)(\.|/|$)|\.(key|pem|pfx|p12)$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)) return null;
            paths.Add(path);
        }
        return paths.Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
    }
    static string CleanPath(string path) {
        path = path.Replace('\\', '/').TrimEnd('/', '*');
        while (path.StartsWith("./", StringComparison.Ordinal)) path = path.Substring(2);
        return path.TrimEnd('/');
    }
    static string Line(string text, int most = 200) {
        string first = (text ?? "").Replace("\r\n", "\n").Split('\n').Select(l => l.Trim().TrimStart('#', '-', '*', ' ')).FirstOrDefault(l => l.Length > 0) ?? "";
        return first.Length > most ? first.Substring(0, most - 1) + "…" : first;
    }
    static string NewId() { return Guid.NewGuid().ToString("N").Substring(0, 8); }
    static long Now() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalMilliseconds; }
    long NowMs() { return (Clock ?? Now)(); }
    static Dictionary<string, object> Ok(Dictionary<string, object> back) { back["ok"] = true; return back; }
    static Dictionary<string, object> Fail(string error) { return new Dictionary<string, object> { { "ok", false }, { "error", error } }; }
}
}
