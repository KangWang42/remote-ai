using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// What runs one of the phone's terminals: a pseudo console (PseudoTerminal), or a conversation this computer runs
/// through its tool's structured mode (Chat). The agent numbers, keeps and relays what either gives in the same way.
public interface IRunning : IDisposable {
    int Id { get; }
    bool Closed { get; }
    bool Drained { get; }
    int? ExitCode { get; }
    int Cols { get; }
    int Rows { get; }
    void Write(string text);
    void Resize(int cols, int rows);
}

/// A conversation of Claude Code or Codex that this computer runs for the phone through the tool's own structured
/// mode: Claude Code's `stream-json` (what its SDK uses) and Codex's `app-server` (what its editor extension and desktop
/// app use). The phone sees it as a terminal whose output is not a screen but the conversation's events, one JSON
/// object a line (docs/PROTOCOL.md, "Chats"): what is said as it is written, each step as it starts, what it prints
/// and how it ended, what it asks and how that was answered, and how the conversation stands. What is said to it, a
/// stop and an answer go straight to the tool. The conversation is the tool's own, saved where its other windows
/// find it, and can be gone on with in a terminal or a desktop app once this has closed.
public abstract class Chat : IRunning {
    public const int OutputMost = 60000;       // of one step's output, what is passed on; the rest is only counted
    public static readonly string[] Decisions = { "allow", "always", "deny" };
    protected readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
    protected readonly object gate = new object();
    readonly Action<string> emit;
    Process process;
    Stream input;
    volatile bool disposed;
    int? exit;
    bool closingProcess;
    readonly Timer flusher;
    // a run of pieces of one text, gathered so that a fast writer gives a few lines a second rather than one a word
    string gatherKind = "", gatherId = "";
    readonly StringBuilder gathered = new StringBuilder();
    readonly Dictionary<string, int> printed = new Dictionary<string, int>();     // step -> how much of its output was passed on
    protected readonly Dictionary<string, Asked> asks = new Dictionary<string, Asked>();
    protected bool stopping;
    /// Where what the tool tells of its account's usage limits is kept (Quotas.cs); none where nobody keeps it.
    protected Quotas quotas;
    /// Optional local MCP server attached to this conversation (Peers.cs); disposed when the conversation ends.
    protected McpServer mcp;
    /// The model it is started with (Models.cs), "" for its tool's own default.
    protected string model = "";
    /// The reasoning effort tier it is started with (Models.cs), "" for its tool's own default.
    protected string effort = "";
    /// Optional callback invoked when a live chat discovers its tool's offered models, so `InSession` tools
    /// populate the model catalog without spawning throwaway listing sessions.
    public Action<string, Models.Choice[]> ModelsObserved;
    /// Started only to read which models its tool offers (`Models`): it opens no conversation where it need not.
    protected bool listing;
    Models.Choice[] offered;
    readonly ManualResetEvent offeredSeen = new ManualResetEvent(false);

    public sealed class McpServer : IDisposable {
        readonly Action onDispose, onStopped;
        int disposed;
        public string Name { get; private set; }
        public string Command { get; private set; }
        public string[] Args { get; private set; }
        public string ConfigFile { get; private set; }
        public bool CanDelegate { get; internal set; }
        public McpServer(string name, string command, string[] args, string configFile, Action onDispose = null, Action onStopped = null) {
            Name = name ?? ""; Command = command ?? ""; Args = args ?? new string[0]; ConfigFile = configFile ?? ""; this.onDispose = onDispose; this.onStopped = onStopped;
        }
        /// The conversation was stopped by its person: what it had begun through this server ends too.
        public void Stopped() { if (onStopped != null) try { onStopped(); } catch (Exception) { } }
        public void Dispose() {
            if (Interlocked.Exchange(ref disposed, 1) == 0 && onDispose != null) try { onDispose(); } catch (Exception) { }
        }
    }

    public string Tool { get; private set; }
    public string Folder { get; private set; }
    /// The conversation's id in its tool, once it is known.
    public string Session { get; protected set; }
    public bool IsEmpty { get; private set; }
    internal bool Closing { get { lock (gate) return disposed || Closed || Status == "ended"; } }
    // Starting a process is not enough to release an empty chat. Wait for the driver's handshake.
    readonly TaskCompletionSource<bool> opened = new TaskCompletionSource<bool>();
    internal bool HandshakeComplete { get { return opened.Task.IsCompleted && opened.Task.Result; } }
    protected void Opened(bool ok) {
        if (opened.TrySetResult(ok) && ok && IsEmpty)
            Event(new Dictionary<string, object> { { "t", "ready" } });
    }
    internal bool ReadyForReplacement(CancellationToken cancel) {
        return opened.Task.Wait(15000, cancel) && opened.Task.Result && !Closed && Status == "idle";
    }
    readonly List<Dictionary<string, object>> recent = new List<Dictionary<string, object>>();
    void Remember(string role, string text) {
        if (String.IsNullOrWhiteSpace(text)) return;
        recent.Add(new Dictionary<string, object> { { "role", role }, { "text", ProcessText.FoldHeadTail(text, 8000) } });
        if (recent.Count > 32) recent.RemoveAt(0);
    }
    internal List<Dictionary<string, object>> RecentMessages() {
        lock (gate) return recent.ToList();
    }
    /// starting, busy (at work), idle, confirm (it asks), ended.
    public string Status { get; private set; }
    /// Sub-mode while busy: "monitoring" for background tasks, "compacting" for context compression.
    public string WorkingMode { get; protected set; }
    /// Outcome of the most recently completed turn: "done", "stopped", "failed", or "" before any turn ended.
    public string LastOutcome { get; private set; }
    /// What it said last, one line, for the lists.
    public string Said { get; private set; }
    // Some tools have no readable transcript. Keep the last accepted request for an in-place collaboration.
    internal string LastRequest { get; private set; }
    internal string FirstRequest = "", LastOutput = "";
    internal int RequestNumber;
    internal volatile bool HandoverEnded, LimitFailure;
    // Only provisional drivers wait. Protocol traffic renews the silence deadline but cannot commit.
    readonly TaskCompletionSource<bool> firstOutput = new TaskCompletionSource<bool>();
    protected volatile int lastEvent;
    string thoughtId, thoughtPrefix = "";
    internal bool WaitForHandover(int silenceMs, CancellationToken cancel) {
        lastEvent = Environment.TickCount;
        while (!firstOutput.Task.IsCompleted) {
            int remaining = silenceMs - unchecked(Environment.TickCount - lastEvent);
            if (remaining <= 0) throw new TimeoutException();
            firstOutput.Task.Wait(remaining, cancel);
        }
        return firstOutput.Task.Result;
    }
    protected void Progress(string text, bool complete = false) {
        if (firstOutput.Task.IsCompleted || String.IsNullOrWhiteSpace(text)) return;
        if (complete ? !LimitRecovery.Exhausted("done", text) : LimitRecovery.BodyStarted(text))
            firstOutput.TrySetResult(true);
    }
    /// What went wrong in the last failed turn, or "" when it did not fail.
    public string LastError { get; private set; }
    /// What it asks now, for the lists: its words, or "" when it asks nothing.
    public string Asking { get { lock (gate) return asks.Count == 0 ? "" : asks.Values.First().Text; } }
    public object QuickApproval {
        get {
            lock (gate) {
                var first = asks.Values.FirstOrDefault();
                if (first == null || first.Choices.Count != 0 || first.HighRisk || first.Text.Length > 160) return null;
                return new { id = first.Id, text = first.Text };
            }
        }
    }

    public int Id { get { try { return process.Id; } catch { return 0; } } }
    public bool Closed { get; private set; }
    public bool Drained { get; private set; }
    public int? ExitCode { get { return exit; } }
    public int Cols { get { return 80; } }
    public int Rows { get { return 24; } }

    protected sealed class Asked {
        public bool HighRisk;
        public string Id, Text; public object Request; public string Kind = ""; public bool Always;
        public List<string> Choices = new List<string>();
        public Action<string> OnReply;
    }

    protected Chat(string tool, string folder, Action<string> emit) {
        Tool = tool; Folder = folder; this.emit = emit; Status = "starting"; WorkingMode = ""; LastOutcome = ""; Said = ""; Session = ""; LastError = "";
        flusher = new Timer(_ => { lock (gate) Flush(); }, null, 120, 120);
    }

    /// Starts the conversation: the saved one `session` gone on with (`resume`), else a new one (named `session`
    /// where the tool lets its id be chosen). `mode` is the computer's widest allowed way of working (full, edit,
    /// read), as for its terminals. `model` is the tool's name of a model it offers (Models.cs), "" for its default.
    /// `effort` is an optional reasoning effort tier advertised by the tool (Models.cs), "" for its default.
    public static Chat Open(string tool, string launcher, string folder, string session, bool resume, string mode, Action<string> emit, Quotas quotas = null, McpServer mcp = null, string model = "", string effort = "", SharedServerPool sharedPool = null) {
        Tool kind = RemoteCli.Tool.Of(tool);
        model = model ?? "";
        effort = (effort ?? "").Trim().ToLowerInvariant();
        if (kind == null || !kind.Chats || (model.Length > 0 && !Models.Valid(model)) || (effort.Length > 0 && !Models.ValidEffort(effort))) {
            if (mcp != null) mcp.Dispose();
            throw new ArgumentException(kind == null || !kind.Chats ? "这个工具不支持对话" : effort.Length > 0 && !Models.ValidEffort(effort) ? "思考深度无效" : "模型名称无效");
        }
        Chat chat = kind.CreateChat(folder, emit);
        var rpc = chat as JsonRpcChat;
        if (rpc != null && sharedPool != null) rpc.AttachSharedPool(sharedPool);
        chat.quotas = quotas;
        chat.mcp = mcp;
        chat.model = model;
        chat.effort = effort;
        chat.IsEmpty = !resume;
        try { chat.Begin(launcher, session ?? "", resume, mode ?? ""); }
        catch { chat.Dispose(); throw; }
        return chat;
    }
    /// The models a chat tool offers, as it lists them itself: started in `folder` read only, asked, and ended. Null
    /// where it said nothing within `ms`. Respects ACP model-discovery policy (command / isolated / in-session).
    public static Models.Choice[] ListModels(string tool, string launcher, string folder, int ms) {
        Tool kind = RemoteCli.Tool.Of(tool);
        if (kind == null || !kind.Chats) throw new ArgumentException("这个工具不支持对话");
        var spec = AcpSpecs.Of(tool);
        if (spec != null) {
            if (spec.ModelDiscovery == AcpModelDiscovery.InSession) return new Models.Choice[0];
            if (spec.ModelDiscovery == AcpModelDiscovery.Command && !String.IsNullOrEmpty(spec.ModelListArgs) && spec.ParseModelList != null) {
                return ListModelsByCommand(launcher, spec.ModelListArgs, folder, spec.ExtraEnv, spec.ScrubEnv, spec.ParseModelList, ms);
            }
        }
        Chat chat = kind.CreateChat(folder, _ => { });
        chat.listing = true;
        try {
            chat.Begin(launcher, "", false, "read");
            return chat.offeredSeen.WaitOne(ms) ? chat.offered : null;
        } finally { chat.Dispose(); }
    }
    static Models.Choice[] ListModelsByCommand(string launcher, string args, string folder, IDictionary<string, string> extraEnv, IEnumerable<string> scrubEnv, Func<string, Models.Choice[]> parse, int ms) {
        var info = new ProcessStartInfo {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            WorkingDirectory = folder, StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
        };
        if (launcher.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase) || launcher.EndsWith(".bat", StringComparison.OrdinalIgnoreCase)) {
            info.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "cmd.exe");
            info.Arguments = "/d /s /c \"\"" + launcher + "\" " + args + "\"";
        } else { info.FileName = launcher; info.Arguments = args; }
        foreach (string key in new[] { "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT" }) info.EnvironmentVariables.Remove(key);
        if (scrubEnv != null) foreach (string key in scrubEnv) info.EnvironmentVariables.Remove(key);
        if (extraEnv != null) foreach (var pair in extraEnv) info.EnvironmentVariables[pair.Key] = pair.Value;
        using (var proc = Process.Start(info)) {
            try {
                proc.StandardInput.Close();
                var stdout = proc.StandardOutput.ReadToEndAsync();
                proc.ErrorDataReceived += (s, e) => { };
                proc.BeginErrorReadLine();
                if (!proc.WaitForExit(Math.Max(1000, ms)) || proc.ExitCode != 0 || !stdout.Wait(2000)) return null;
                return parse(stdout.Result);
            } finally {
                if (!proc.HasExited) try { proc.Kill(); } catch (InvalidOperationException) { }
            }
        }
    }
    /// Reports models learned during a live session so callers can cache them without extra probes.
    protected void NotifyModelsObserved(IEnumerable<Models.Choice> choices) {
        var cb = ModelsObserved;
        if (cb == null || choices == null) return;
        var list = choices.ToArray();
        if (list.Length == 0) return;
        ThreadPool.QueueUserWorkItem(_ => { try { cb(Tool, list); } catch (Exception) { } });
    }
    /// What its tool said it offers (once; a tool that lists none gives an empty list).
    protected void Offer(IEnumerable<Models.Choice> choices) {
        if (offered != null) return;
        offered = (choices ?? new Models.Choice[0]).ToArray();
        offeredSeen.Set();
    }
    /// The conversation could not be opened: said, and a turn that was waiting for it ends failed, so that whoever
    /// waits for that turn (Teams.cs) is told.
    protected void Unopened(string why, bool waited) {
        Note(why);
        if (waited) TurnEnded("failed", why);
        State("ended");
        Closed = true;
        if (listing) offeredSeen.Set();     // (nothing known: asked again later)
    }

    protected abstract void Begin(string launcher, string session, bool resume, string mode);
    /// Hands what was written on the phone to the conversation: at once when it waits, else as soon as the tool takes
    /// it while it works. `id` is the phone's number for it, given back with the message once the tool has it.
    public void Say(string text, string id, IList<Attachment> attachments = null) {
        Submit(text, id, attachments);
    }
    // A driver with a background stdin writer returns its write completion to the relay.
    // An operation queued behind a stop retains its existing acceptance semantics.
    protected Task<bool> pendingWrite;
    internal static void RequireMessage(string text, IList<Attachment> attachments = null) {
        if (String.IsNullOrWhiteSpace(text) && (attachments == null || attachments.Count == 0))
            throw new ArgumentException("要说的话是空的，没有发出");
    }
    internal Task<bool> Submit(string text, string id, IList<Attachment> attachments) {
        RequireMessage(text, attachments);
        lock (gate) {
            pendingWrite = null;
            SayCore(text, id, attachments);
            IsEmpty = false;
            string files = attachments == null ? "" : String.Join("\n", attachments.Select(a => a.RelativePath));
            string request = (files + "\n" + Delegations.WithoutNotice(text)).Trim();
            LastRequest = ProcessText.FoldHeadTail(request, 1400);
            RequestNumber++;
            LimitFailure = false;
            if (FirstRequest.Length == 0) FirstRequest = Handovers.StripAsk(request);
            Remember("user", Handovers.StripAsk(request));
            return pendingWrite;
        }
    }
    protected abstract void SayCore(string text, string id, IList<Attachment> attachments);
    /// Stops what it is at now. The conversation stays, and is told the next thing as before.
    public abstract void Stop();
    /// Answers what it asks: allow, always (allow, and from now on the same without asking), deny; or, where it
    /// asks a question with choices, "choice:<n>".
    public void Answer(string ask, string decision) {
        Asked asked;
        lock (gate) {
            if (!asks.TryGetValue(ask, out asked)) throw new InvalidOperationException("这个确认请求已经处理过了");
            int choice;
            bool chosen = decision.StartsWith("choice:", StringComparison.Ordinal) && Int32.TryParse(decision.Substring(7), out choice) && choice >= 0 && choice < asked.Choices.Count;
            if (!chosen && Array.IndexOf(Decisions, decision) < 0) throw new ArgumentException("回答无效");
            if (decision == "always" && !asked.Always) throw new ArgumentException("这个请求不能设为总是允许");
            asks.Remove(ask);
            Event(new Dictionary<string, object> { { "t", "answered" }, { "id", ask }, { "decision", decision } });
            if (asks.Count == 0 && Status == "confirm") State("busy");
        }
        if (asked.OnReply != null) asked.OnReply(decision);
        else Reply(asked, decision);
    }
    protected abstract void Reply(Asked asked, string decision);
    /// Asks the phone to confirm an in-chat action initiated by Remote AI itself (e.g. promoting the conversation to
    /// a collaboration task) and waits until the user answers, the call is cancelled, the chat stops, or the timeout
    /// expires. Always shows allow/deny without "always" so collaboration is never silently auto-started.
    public bool Confirm(string kind, string title, string text, CancellationToken cancel, int timeoutSeconds = 240) {
        var done = new ManualResetEventSlim(false);
        string decision = "";
        string askId;
        lock (gate) {
            if (Closed || disposed || Status == "ended") return false;
            askId = Ask(null, kind, title, text, false, null, d => { decision = d ?? ""; done.Set(); });
        }
        try {
            DateTime deadline = DateTime.UtcNow.AddSeconds(Math.Max(5, timeoutSeconds));
            while (!done.Wait(150)) {
                if (cancel.IsCancellationRequested || Closed || disposed || DateTime.UtcNow >= deadline) {
                    WithdrawInternal(askId);
                    return false;
                }
            }
            return decision == "allow";
        } finally {
            done.Dispose();
        }
    }
    /// Emits a lightweight system note inside this conversation stream (thread-safe).
    public void Notice(string text) {
        if (String.IsNullOrWhiteSpace(text)) return;
        lock (gate) { if (!Closed && !disposed) Note(text); }
    }
    /// Shows the card of a task this conversation gave out (Delegations.cs) in its stream: a `task` event, the same
    /// id again bringing it up to date.
    public void Card(Dictionary<string, object> card) {
        lock (gate) { if (!Closed && !disposed) Event(card); }
    }
    /// The choices of what it asks now, by the request's id; none where it asks for a decision, not a choice.
    public IList<string> ChoicesOf(string ask) {
        lock (gate) { Asked asked; return asks.TryGetValue(ask ?? "", out asked) ? asked.Choices.ToList() : new List<string>(); }
    }
    void WithdrawInternal(string askId) {
        Action<string> notify = null;
        lock (gate) {
            Asked asked;
            if (!asks.TryGetValue(askId, out asked)) return;
            asks.Remove(askId);
            Event(new Dictionary<string, object> { { "t", "answered" }, { "id", askId }, { "decision", "gone" } });
            if (asks.Count == 0 && Status == "confirm") State("busy");
            notify = asked.OnReply;
        }
        if (notify != null) try { notify("gone"); } catch (Exception) { }
    }
    protected void CancelConfirmations() {
        var callbacks = new List<Action<string>>();
        lock (gate) {
            foreach (var one in asks.Values.Where(a => a.OnReply != null).ToArray()) {
                asks.Remove(one.Id);
                Event(new Dictionary<string, object> { { "t", "answered" }, { "id", one.Id }, { "decision", "gone" } });
                callbacks.Add(one.OnReply);
            }
            if (asks.Count == 0 && Status == "confirm") State("busy");
        }
        foreach (var cb in callbacks) try { cb("gone"); } catch (Exception) { }
    }
    /// Withdraws every pending ask (both tool permission prompts and internal confirmations) when a turn is
    /// cancelled, so an interrupted conversation never remains stuck in `confirm`.
    protected void WithdrawPendingAsks() {
        var callbacks = new List<Action<string>>();
        lock (gate) {
            foreach (var one in asks.Values.ToArray()) {
                asks.Remove(one.Id);
                Event(new Dictionary<string, object> { { "t", "answered" }, { "id", one.Id }, { "decision", "gone" } });
                if (one.OnReply != null) callbacks.Add(one.OnReply);
            }
            if (asks.Count == 0 && Status == "confirm") State("busy");
        }
        foreach (var cb in callbacks) try { cb("gone"); } catch (Exception) { }
    }

    // ---- the tool's program
    protected void Run(string launcher, string args, IDictionary<string, string> extraEnv = null, IEnumerable<string> scrubEnv = null) {
        var info = new ProcessStartInfo { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, WorkingDirectory = Folder, StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false) };
        if (launcher.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase) || launcher.EndsWith(".bat", StringComparison.OrdinalIgnoreCase)) {
            info.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "cmd.exe");
            info.Arguments = "/d /s /c \"\"" + launcher + "\" " + args + "\"";
        } else { info.FileName = launcher; info.Arguments = args; }
        // the owner's setup, but never a coding session this program itself may have been started from
        foreach (string key in new[] { "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT" }) info.EnvironmentVariables.Remove(key);
        if (scrubEnv != null) foreach (string key in scrubEnv) info.EnvironmentVariables.Remove(key);
        if (extraEnv != null) foreach (var pair in extraEnv) info.EnvironmentVariables[pair.Key] = pair.Value;
        // In .NET Framework 4.x under a UTF-8 console (CP 65001), Process.Start creates StandardInput with
        // Console.InputEncoding (which carries a 3-byte UTF-8 BOM) and flushes that BOM onto stdin before our first
        // JSON line, corrupting `initialize`. Ensure a BOM-less encoding before starting the child.
        try { if (Console.InputEncoding.GetPreamble().Length > 0) Console.InputEncoding = new UTF8Encoding(false); } catch (IOException) { }
        process = Process.Start(info);
        input = process.StandardInput.BaseStream;       // (written as UTF-8 here, whatever the console's code page)
        Task.Run(() => {
            try { string line; while ((line = process.StandardOutput.ReadLine()) != null) { if (line.StartsWith("{", StringComparison.Ordinal)) Take(line); } }
            catch (IOException) { } catch (ObjectDisposedException) { }
            finally { Ended(); }
        });
        Task.Run(() => { try { string line; var last = new Queue<string>(); while ((line = process.StandardError.ReadLine()) != null) { last.Enqueue(line); if (last.Count > 6) last.Dequeue(); } lock (gate) lastErrors = String.Join("\n", last); } catch { } });
    }
    string lastErrors = "";
    protected virtual void OnMalformedLine(string line) { }
    void Take(string line) {
        Dictionary<string, object> message;
        try { message = json.Deserialize<Dictionary<string, object>>(line); }
        catch (ArgumentException) { try { lock (gate) OnMalformedLine(line); } catch { } return; }
        catch (InvalidOperationException) { try { lock (gate) OnMalformedLine(line); } catch { } return; }
        if (message == null) return;
        // a message of a shape not known here is passed over, not the end of the conversation
        try { lock (gate) { lastEvent = Environment.TickCount; Received(message); } }
        catch (InvalidCastException) { } catch (KeyNotFoundException) { } catch (NullReferenceException) { } catch (FormatException) { } catch (OverflowException) { }
    }
    /// One message of the tool, under the gate.
    protected abstract void Received(Dictionary<string, object> message);
    protected void Send(object message) {
        WriteInput(Encoding.UTF8.GetBytes(json.Serialize(message) + "\n"));
    }
    protected void WriteInput(byte[] bytes) {
        lock (input) { if (Closed || disposed) throw new IOException("对话已结束"); input.Write(bytes, 0, bytes.Length); input.Flush(); }
    }
    protected virtual void OnEnded() { }
    void Ended() {
        int? processExit = null;
        try { process.WaitForExit(5000); processExit = process.ExitCode; } catch { }
        Action<string, string> notify = null;
        string crashNote = "", outcome = "failed";
        var droppedReplies = new List<Action<string>>();
        lock (gate) {
            exit = closingProcess ? 0 : processExit;
            OnEnded();
            foreach (var one in asks.Values.ToArray()) {
                Event(new Dictionary<string, object> { { "t", "answered" }, { "id", one.Id }, { "decision", "gone" } });
                if (one.OnReply != null) droppedReplies.Add(one.OnReply);
            }
            asks.Clear();
            bool midTurn = !disposed && (Status == "busy" || Status == "confirm");
            if (stopping || closingProcess) outcome = "stopped";
            if (!disposed && outcome == "failed" && exit.HasValue && exit.Value != 0) {
                string err = TurnFailures.FormatTurnError(lastErrors, exit.Value);
                if (String.IsNullOrEmpty(err)) err = "工具已退出（代码 " + exit.Value + "）";
                LastError = err;
                var note = new Dictionary<string, object> { { "t", "note" }, { "text", err }, { "at", Now() } };
                if (!String.IsNullOrWhiteSpace(lastErrors)) note["error_detail"] = TurnFailures.Redact(lastErrors, 400);
                Event(note);
            }
            if (midTurn) {
                notify = Turned;
                var observed = TurnObserved;
                if (observed != null) notify += (how, said) => observed(how, said, RequestNumber, false);
                crashNote = "工具进程意外退出 " + TurnFailures.Redact(lastErrors, 400);
                string partial = words.ToString().Trim();
                if (partial.Length > 0 && partial.IndexOf(crashNote, StringComparison.OrdinalIgnoreCase) < 0) crashNote = partial + "\n" + crashNote;
            }
            State("ended");
            Flush();
            Closed = true; Drained = true;
            if (listing) offeredSeen.Set();
        }
        var seat = Interlocked.Exchange(ref mcp, null);
        if (seat != null) seat.Dispose();
        foreach (var cb in droppedReplies) try { cb("gone"); } catch (Exception) { }
        if (notify != null) ThreadPool.QueueUserWorkItem(_ => { try { notify(outcome, outcome == "stopped" ? "" : crashNote); } catch (Exception) { } });
    }
    public void Write(string text) { throw new InvalidOperationException("对话不接受终端输入"); }
    public void Resize(int cols, int rows) { }
    public void Dispose() {
        lock (gate) {
            // (asked again where the program did not go: it is ended again)
            if (disposed && (Closed || process == null)) return;
            disposed = true;
            firstOutput.TrySetResult(false);
            closingProcess = process != null && !process.HasExited;
            Flush();
        }
        flusher.Dispose();
        var seat = Interlocked.Exchange(ref mcp, null);
        if (seat != null) seat.Dispose();
        try { if (closingProcess) ProcessText.KillProcessTree(process.Id, 10000); } catch { }
        if (process == null) { lock (gate) OnEnded(); Closed = true; Drained = true; }
    }

    // ---- what goes to the phone
    protected void Event(Dictionary<string, object> what) { Flush(); emit(json.Serialize(what) + "\n"); }
    void Flush() {
        if (gathered.Length == 0) return;
        string text = gathered.ToString(); gathered.Clear();
        emit(json.Serialize(new Dictionary<string, object> { { "t", gatherKind }, { "id", gatherId }, { "text", text } }) + "\n");
    }
    protected static long Now() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalMilliseconds; }
    protected void State(string now, string workingMode = "") {
        string nextMode = now == "busy" ? (workingMode ?? "") : "";
        if (Status == now && WorkingMode == nextMode) return;
        Status = now;
        if (now == "ended") { Opened(false); firstOutput.TrySetResult(false); }
        WorkingMode = nextMode;
        var ev = new Dictionary<string, object> { { "t", "state" }, { "state", now }, { "at", Now() }, { "empty", IsEmpty && now == "idle" } };
        if (nextMode.Length > 0) ev["working_mode"] = nextMode;
        Event(ev);
    }
    protected void Known(string session) {
        if (String.IsNullOrEmpty(session) || session == Session) return;
        Session = session;
        Event(new Dictionary<string, object> { { "t", "session" }, { "session", session } });
    }
    /// What was said before, where an earlier conversation is gone on with: in the shape of a conversation's window
    /// (TerminalAgent.Said), so that the phone shows it above what follows.
    public void Before(List<Dictionary<string, object>> messages, bool more) {
        lock (gate) Event(new Dictionary<string, object> { { "t", "history" }, { "messages", messages }, { "more", more } });
    }
    protected static Dictionary<string, object> Receipt(IEnumerable<string> ids) {
        var ops = ids.Where(id => !String.IsNullOrEmpty(id)).ToArray();
        if (ops.Length == 0) return null;
        var extra = new Dictionary<string, object> { { "op", ops[0] } };
        if (ops.Length > 1) extra["ops"] = ops;
        return extra;
    }
    protected void Item(string id, string kind, string text, Dictionary<string, object> more = null) {
        if (kind == "text") Progress(text);
        if (kind == "step") firstOutput.TrySetResult(true);
        if (kind == "thought" && !firstOutput.Task.IsCompleted) {
            thoughtId = id;
            thoughtPrefix = text ?? "";
            Progress(thoughtPrefix);
        }
        if (kind == "text") { wordsId = id; words.Clear().Append(text ?? ""); }
        else if (kind == "user") { text = Delegations.WithoutNotice(text); wordsId = ""; words.Clear(); }
        var item = new Dictionary<string, object> { { "t", "item" }, { "id", id }, { "kind", kind }, { "text", text ?? "" }, { "at", Now() } };
        if (more != null) foreach (var pair in more) item[pair.Key] = pair.Value;
        Event(item);
        if (kind == "text") Spoken(text);
    }
    /// More of a text as it is written ("more"), or more of what a step prints ("out").
    protected void Append(string kind, string id, string text) {
        if (String.IsNullOrEmpty(text)) return;
        if (kind == "out") {
            LastOutput = ProcessText.FoldHeadTail(text, 800);
            int had; printed.TryGetValue(id, out had);
            if (had >= OutputMost) return;
            if (had + text.Length > OutputMost) text = ProcessText.SliceSafeChars(text, OutputMost - had) + "\n…";
            printed[id] = had + text.Length;
        }
        if (kind == "more" && id == wordsId) {
            words.Append(text);
            if (!firstOutput.Task.IsCompleted) Progress(words.ToString());
        } else if (kind == "more" && id == thoughtId && !firstOutput.Task.IsCompleted) {
            thoughtPrefix += text;
            Progress(thoughtPrefix);
        }
        if (gathered.Length > 0 && (gatherKind != kind || gatherId != id)) Flush();
        gatherKind = kind; gatherId = id; gathered.Append(text);
        if (gathered.Length > 8000) Flush();
        if (kind == "more") Spoken(null, text);
    }
    protected bool Printed(string id) { return printed.ContainsKey(id); }
    protected void Done(string id, bool ok, string result) {
        if (!String.IsNullOrWhiteSpace(result)) LastOutput = ProcessText.FoldHeadTail(result, 800);
        var done = new Dictionary<string, object> { { "t", "done" }, { "id", id }, { "ok", ok } };
        if (!Printed(id) && !String.IsNullOrEmpty(result)) done["result"] = Shown(result);
        Event(done);
    }
    /// The whole of a text once it is written, where the tool says it: it replaces what came in pieces.
    protected void Settled(string id, string text) {
        Progress(text, true);
        if (id == wordsId || !String.IsNullOrEmpty(text)) { wordsId = id; words.Clear().Append(text ?? ""); }
        Event(new Dictionary<string, object> { { "t", "set" }, { "id", id }, { "text", text } }); Spoken(text);
    }
    // what it said last in this turn, whole: given with the end of the turn to whoever listens (Teams.cs)
    string wordsId = "";
    readonly StringBuilder words = new StringBuilder();
    /// A turn has ended: how ("done", "stopped", "failed"), and what it said last in it. Told on a thread of its own,
    /// outside the conversation's lock, so that whoever listens may tell this or another conversation something.
    /// A turn that ends while commands it started still run in the background is not told: the tool goes on by
    /// itself when they end, and what it says at the end of that is the turn's outcome ("I am running the tests,
    /// I will report" is not).
    public event Action<string, string> Turned;
    internal event Action<string, string, int, bool> TurnObserved;
    /// A permission request arrived (id, kind, title, text); told on a thread of its own outside the lock so an
    /// automated listener (such as a read-only peer consultant) can call Answer immediately.
    public event Action<string, string, string, string> AskedFor;
    /// Whether the owner has a request of this kind answered with yes by itself (AutoApprove.cs).
    internal Func<string, bool> Approves;
    protected void Note(string text) { Event(new Dictionary<string, object> { { "t", "note" }, { "text", text }, { "at", Now() } }); }
    protected void TurnEndedQuiet(string how, string error) {
        if (quotas != null) quotas.Policy.Observe(Tool, how, error);
        string shownError = error ?? "";
        string failureKind = "";
        if (how == "failed" && !String.IsNullOrEmpty(shownError)) {
            var info = TurnFailures.Classify(shownError);
            failureKind = info.Kind ?? "";
            string formatted = TurnFailures.FormatTurnError(shownError);
            if (!String.IsNullOrEmpty(formatted)) shownError = formatted;
        }
        LastError = shownError;
        LastOutcome = how ?? "";
        var turn = new Dictionary<string, object> { { "t", "turn" }, { "end", how }, { "at", Now() } };
        if (!String.IsNullOrEmpty(shownError)) turn["error"] = shownError;
        if (how == "failed" && shownError != error && !String.IsNullOrWhiteSpace(error)) turn["error_detail"] = TurnFailures.Redact(error, 400);
        if (!String.IsNullOrEmpty(failureKind) && failureKind != "unknown") turn["failure_kind"] = failureKind;
        Event(turn);
        stopping = false;
    }
    /// A turn is over and what the user said meanwhile starts the next one at once: shown and kept like any other end,
    /// but not told as the outcome, which is the next turn's. False, and nothing done, where the turn really failed for
    /// want of allowance: that is told.
    protected bool TurnPassedOn(string how) {
        if (how == "done" && OutOfAllowance) return false;
        Remember("assistant", words.ToString());
        TurnEndedQuiet(how, "");
        return true;
    }
    /// What was said last in the turn is that the allowance is used up.
    protected bool OutOfAllowance { get { return LimitRecovery.Exhausted("done", words.ToString()); } }
    protected void TurnEnded(string how, string error) {
        if (how == "done") Progress(words.ToString(), true);
        Remember("assistant", words.ToString());
        bool exhausted = LimitFailure = LimitRecovery.Exhausted(how, how == "failed" ? error : words.ToString());
        if (exhausted && how == "done") { how = "failed"; error = "额度已用完"; }
        TurnEndedQuiet(how, error);
        HandoverEnded = true;
        firstOutput.TrySetResult(false);
        var server = mcp;
        if (how == "stopped" && server != null) server.Stopped();
        var turned = Turned;
        var observed = TurnObserved;
        int number = RequestNumber;
        if (turned != null || observed != null) {
            string said = words.ToString();
            if (how == "failed" && !String.IsNullOrEmpty(error)) {
                if (String.IsNullOrWhiteSpace(said)) said = error;
                else if (said.IndexOf(error, StringComparison.OrdinalIgnoreCase) < 0) said = said + "\n" + error;
            }
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    if (turned != null) turned(how, said);
                    if (observed != null) observed(how, said, number, exhausted);
                } catch (Exception) { }
            });
        }
    }
    protected string Ask(object request, string kind, string title, string text, bool always, IList<string> choices = null, Action<string> onReply = null) {
        var detail = ApprovalDetail.Inspect(kind, title, text);
        string body = detail.Full;
        var asked = new Asked { Id = Guid.NewGuid().ToString("N").Substring(0, 16), Request = request, Kind = kind, Text = (title + (body.Length > 0 ? "\n" + body : "")).Trim(), Always = always, OnReply = onReply };
        // (what this program itself asks has no request of the tool's behind it)
        var approves = Approves;
        if (request != null && asked.Choices.Count == 0 && (choices == null || choices.Count == 0) && approves != null && approves(kind)) { Reply(asked, "allow"); return asked.Id; }
        var options = new List<object>();
        if (choices != null && choices.Count > 0) {
            asked.Choices.AddRange(choices);
            for (int i = 0; i < choices.Count; i++) options.Add(new Dictionary<string, object> { { "id", "choice:" + i }, { "label", choices[i] } });
        } else {
            options.Add(new Dictionary<string, object> { { "id", "allow" }, { "label", "允许" } });
            if (always) options.Add(new Dictionary<string, object> { { "id", "always" }, { "label", "总是允许" } });
        }
        options.Add(new Dictionary<string, object> { { "id", "deny" }, { "label", choices != null && choices.Count > 0 ? "不回答" : "拒绝" } });
        asked.HighRisk = detail.Risk == "high";
        asks[asked.Id] = asked;
        var ev = new Dictionary<string, object> { { "t", "ask" }, { "id", asked.Id }, { "kind", kind }, { "title", title }, { "text", Cut(body, 4000) }, { "options", options } };
        if (detail.Risk == "high") {
            ev["risk"] = "high";
            if (!String.IsNullOrEmpty(detail.RiskReason)) ev["risk_reason"] = detail.RiskReason;
        }
        if (!String.IsNullOrEmpty(detail.Command)) ev["command"] = detail.Command;
        if (!String.IsNullOrEmpty(detail.Preview)) ev["preview"] = detail.Preview;
        Event(ev);
        State("confirm");
        firstOutput.TrySetResult(true);
        var askedFor = AskedFor;
        if (askedFor != null) { string aid = asked.Id, ak = kind ?? "", at = title ?? "", ax = body ?? ""; ThreadPool.QueueUserWorkItem(_ => { try { askedFor(aid, ak, at, ax); } catch (Exception) { } }); }
        return asked.Id;
    }
    void Spoken(string whole, string more = null) {
        string text = whole ?? (Said + more);
        string line = text.Split('\n').Select(one => one.Trim()).LastOrDefault(one => one.Length > 0) ?? "";
        if (whole != null || line.Length > 0) Said = line.Length > 200 ? line.Substring(0, 200) : line;
    }
    /// What a step gave back, for a step whose output was not passed on as it came: normalized terminal output
    /// with head-tail folding so both the initial root-cause lines and the trailing summary stay visible.
    public static string Shown(string back) {
        back = ProcessText.NormalizeTerminal(back ?? "").Trim('\n', '\r');
        if (back.Length == 0) return "";
        if (back.Length > 6000) back = ProcessText.FoldHeadTail(back, 6000);
        var lines = back.Split('\n');
        if (lines.Length > 48) {
            int head = 16, tail = 30;
            int omitted = lines.Length - head - tail;
            back = String.Join("\n", lines.Take(head))
                + "\n…（已折叠中间 " + omitted + " 行，共 " + lines.Length + " 行）…\n"
                + String.Join("\n", lines.Skip(lines.Length - tail));
        }
        return back;
    }
    protected static string Cut(string text, int most) { return ProcessText.TruncateSafe(text, most, "…"); }
    /// A step named as the tools' windows name it: what it is, and what for, where the tool says it.
    public static string Brief(object name, object given) {
        var input = given as Dictionary<string, object>; string about = "";
        foreach (string key in new[] { "description", "command", "file_path", "path", "pattern", "query", "url" }) { about = At(input, key) as string ?? ""; if (about.Length > 0) break; }
        return (Convert.ToString(name) + (about.Length > 0 ? "：" + (about.Length > 160 ? about.Substring(0, 160) : about) : "")).Trim();
    }
    protected static object At(object from, string key) { var d = from as Dictionary<string, object>; object v; return d != null && d.TryGetValue(key, out v) ? v : null; }
    protected static string Text(object from, string key) { return At(from, key) as string ?? ""; }
    protected static IEnumerable<object> Many(object from, string key) { var v = At(from, key) as IEnumerable; return v == null || v is string ? new object[0] : v.Cast<object>(); }
}

/// Claude Code in `--print` mode with JSON lines both ways, as its SDK drives it. It is told what to say on its
/// standard input, a stop as a control request (`interrupt`), and it asks this program, not a person at the
/// computer, whether a step may run (`--permission-prompt-tool stdio`: a `can_use_tool` request, answered with the
/// decision). Run on Claude Code 2.1.283 (docs/PROTOCOL.md, "Chats").
public sealed class ClaudeChat : Chat {
    bool backgroundWork;
    public ClaudeChat(string folder, Action<string> emit) : base("claude", folder, emit) { }
    string messageId = "";
    readonly HashSet<string> streamed = new HashSet<string>();       // messages whose text came in pieces
    readonly Dictionary<int, string> blocks = new Dictionary<int, string>();     // block index -> item, in the message being written
    readonly Dictionary<string, string> steps = new Dictionary<string, string>();   // tool_use id -> item
    readonly List<KeyValuePair<string, string[]>> said = new List<KeyValuePair<string, string[]>>();
    sealed class Queued { public string Text, Id; public IList<Attachment> Attachments; }
    readonly Queue<Queued> afterStop = new Queue<Queued>();
    int requests;

    // A resumed Claude may write startup events before it consumes a large image. Never
    // wait on its pipe with the chat or agent locked: stdout must still be drained.
    sealed class Packet {
        public byte[] Bytes;
        public readonly TaskCompletionSource<bool> Written = new TaskCompletionSource<bool>();
    }
    readonly Queue<Packet> writes = new Queue<Packet>();
    long queuedBytes;
    bool inputFailed;
    Task<bool> Enqueue(object message, bool prompt = false) {
        lock (gate) {
            if (Closing || inputFailed) throw new IOException("对话已结束");
            var packet = new Packet { Bytes = Encoding.UTF8.GetBytes(json.Serialize(message) + "\n") };
            // Leave room for control replies and interrupts even under backpressure.
            if (prompt && (writes.Count >= 64 || queuedBytes + packet.Bytes.Length > 128L * 1024 * 1024))
                throw new InvalidOperationException("Claude Code 正在接收之前的消息，请稍后再试");
            writes.Enqueue(packet);
            queuedBytes += packet.Bytes.Length;
            if (writes.Count == 1) Task.Run((Action)DrainInput);
            return packet.Written.Task;
        }
    }
    void DrainInput() {
        while (true) {
            Packet packet;
            lock (gate) {
                if (writes.Count == 0) return;
                packet = writes.Peek();
            }
            try { WriteInput(packet.Bytes); }
            catch (IOException) { InputFailed(); return; }
            catch (ObjectDisposedException) { InputFailed(); return; }
            lock (gate) {
                writes.Dequeue();
                queuedBytes -= packet.Bytes.Length;
                packet.Written.TrySetResult(true);
                if (writes.Count == 0) return;
            }
        }
    }
    void InputFailed() {
        lock (gate) {
            inputFailed = true;
            while (writes.Count > 0) writes.Dequeue().Written.TrySetResult(false);
            queuedBytes = 0;
            if (Closing) return;
            const string reason = "Claude Code 的输入通道已关闭，请检查对话后再继续";
            if (Status == "busy" || Status == "confirm") TurnEnded("failed", reason);
            else Note(reason);
            State("ended");
        }
        Dispose();
    }

    const string DelegateHint = "跟进已有对话或协作时先查找 mcp__remote_ai__list_conversations。新工作才查找 mcp__remote_ai__delegate_task。" + Peers.Dispatch;
    public static string Arguments(string session, bool resume, string mode, string mcpConfig = null, string model = "", string effort = "", bool canDelegate = false) {
        return "-p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --replay-user-messages --permission-prompt-tool stdio"
            + (resume ? " --resume " : " --session-id ") + session
            + (mode == "read" ? " --permission-mode plan" : mode == "edit" ? " --permission-mode acceptEdits" : "")
            + (canDelegate && mode != "read" && !String.IsNullOrEmpty(mcpConfig) ? " --append-system-prompt \"" + DelegateHint + "\"" : "")
            + (!String.IsNullOrEmpty(mcpConfig) ? " --mcp-config \"" + mcpConfig + "\"" : "")
            + (!String.IsNullOrEmpty(model) ? " --model " + model : "")      // (a safe name, Models.Valid)
            + (!String.IsNullOrEmpty(effort) ? " --effort " + effort : "");  // (a safe tier, Models.ValidEffort)
    }
    protected override void Begin(string launcher, string session, bool resume, string mode) {
        if (session.Length == 0) { if (resume) throw new ArgumentException("对话编号无效"); session = Guid.NewGuid().ToString(); }
        if (!Regex.IsMatch(session, @"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\z")) throw new ArgumentException("对话编号无效");
        lock (gate) Known(session);
        string cfg = mcp != null && !String.IsNullOrEmpty(mcp.ConfigFile) ? mcp.ConfigFile : null;
        var extraEnv = cfg != null ? new Dictionary<string, string> { { "MCP_TOOL_TIMEOUT", "300000" } } : null;
        Run(launcher, Arguments(session, resume, mode, cfg, model, effort, mcp != null && mcp.CanDelegate), extraEnv);
        lock (gate) {
            Enqueue(new Dictionary<string, object> { { "type", "control_request" }, { "request_id", "init-" + (++requests) }, { "request", new Dictionary<string, object> { { "subtype", "initialize" } } } });
            State("idle");
        }
    }
    protected override void SayCore(string text, string id, IList<Attachment> attachments) {
        string shown = Attachments.WithText(text, attachments);
        lock (gate) {
            if (Closed || Status == "ended") throw new InvalidOperationException("对话已结束");
            if (stopping) {
                afterStop.Enqueue(new Queued { Text = text, Id = id ?? "", Attachments = attachments });
                if (Status != "confirm") State("busy");
                return;
            }
            pendingWrite = SendUser(shown, attachments, new[] { id });
            if (Status != "confirm" && WorkingMode != "compacting") State("busy");
        }
    }
    Task<bool> SendUser(string shown, IList<Attachment> attachments, string[] ids) {
        object content = attachments != null && attachments.Count > 0 ? (object)Attachments.ClaudeContent(shown, attachments) : shown;
        var written = Enqueue(new Dictionary<string, object> { { "type", "user" }, { "message", new Dictionary<string, object> { { "role", "user" }, { "content", content } } } }, true);
        said.Add(new KeyValuePair<string, string[]>(shown.Trim(), ids));
        return written;
    }
    public override void Stop() {
        lock (gate) {
            if (stopping) return;
            if (Status != "busy" && Status != "confirm") throw new InvalidOperationException("它现在没有在执行");
            Enqueue(new Dictionary<string, object> { { "type", "control_request" }, { "request_id", "stop-" + (++requests) }, { "request", new Dictionary<string, object> { { "subtype", "interrupt" } } } });
            stopping = true;
        }
        CancelConfirmations();
    }
    protected override void Received(Dictionary<string, object> m) {
        string type = Text(m, "type");
        if (type == "system") {
            if (Text(m, "subtype") == "init") Known(Text(m, "session_id"));
            // Claude can spend minutes compacting before --replay-user-messages echoes the prompt.
            else if (Text(m, "subtype") == "status" && m.ContainsKey("status")) {
                string status = Text(m, "status");
                if (status == "compacting" && (Status == "busy" || Status == "idle")) State("busy", "compacting");
                else if ((status == "requesting" && Status == "idle") ||
                         (WorkingMode == "compacting" && (status == "requesting" || status == ""))) State("busy");
            }
            else if (Text(m, "subtype") == "compact_boundary" && WorkingMode == "compacting") State("busy");
            // the commands it runs in the background (Claude Code 2.1.322: the whole list, each time it changes); when
            // one ends it goes on by itself, in a turn of its own
            else if (Text(m, "subtype") == "background_tasks_changed") {
                // Watchers stay alive across turns. An awaited agent reports into its tool
                // call. Neither produces a later turn for the collaboration to wait for.
                backgroundWork = Many(m, "tasks").Any(task => !true.Equals(At(task, "ambient")) && !true.Equals(At(task, "awaited")));
            }
            return;
        }
        if (type == "stream_event") { Streamed(At(m, "event")); return; }
        if (type == "assistant") { Whole(At(m, "message")); return; }
        if (type == "user") { Came(m); return; }
        if (type == "control_request") { Permission(m); return; }
        // the answer to `initialize` names the models it offers (`models`: value, displayName, supportedEffortLevels), as its SDK reads them
        if (type == "control_response") {
            var response = At(m, "response");
            if (Text(response, "request_id").StartsWith("init-", StringComparison.Ordinal))
                Opened(Text(response, "subtype") == "success");
            if (Text(response, "request_id").StartsWith("init-", StringComparison.Ordinal) && At(At(response, "response"), "models") != null) {
                var rawModels = Many(At(response, "response"), "models").ToList();
                var defaultEntry = rawModels.FirstOrDefault(one => Text(one, "value") == "default");
                string defaultResolved = defaultEntry != null ? Text(defaultEntry, "resolvedModel") : "";
                bool markedDefault = false;
                var choices = new List<Models.Choice>();
                foreach (var one in rawModels) {
                    string val = Text(one, "value");
                    if (val == "default") continue;
                    bool supportsEffort = !false.Equals(At(one, "supportsEffort"));
                    var efforts = supportsEffort ? Many(one, "supportedEffortLevels").Select(Convert.ToString).ToArray() : new string[0];
                    bool isDefault = !markedDefault && defaultResolved.Length > 0 && Text(one, "resolvedModel") == defaultResolved;
                    if (isDefault) markedDefault = true;
                    choices.Add(new Models.Choice { Id = val, Label = Text(one, "displayName"), Efforts = efforts, IsDefault = isDefault });
                }
                Offer(choices);
            }
            else if (listing && Text(response, "request_id").StartsWith("init-", StringComparison.Ordinal)) Offer(null);
            return;
        }
        if (type == "control_cancel_request") { Withdrawn(Text(m, "request_id")); return; }
        // with each turn, how much of the account's limits is used (Claude Code 2.1.322)
        if (type == "rate_limit_event") { if (quotas != null) quotas.Note("claude", Quotas.FromClaudeEvent(At(m, "rate_limit_info"))); return; }
        if (type == "result") {
            string subtype = Text(m, "subtype");
            bool ok = subtype == "success" && !true.Equals(At(m, "is_error"));
            if (stopping && afterStop.Count > 0) {
                TurnEndedQuiet("stopped", "");
                blocks.Clear();
                var texts = new List<string>();
                var allAttachments = new List<Attachment>();
                var ids = new List<string>();
                while (afterStop.Count > 0) {
                    var next = afterStop.Dequeue();
                    string piece = Attachments.WithText(next.Text, next.Attachments);
                    if (piece.Length > 0) texts.Add(piece);
                    if (next.Attachments != null) allAttachments.AddRange(next.Attachments);
                    ids.Add(next.Id);
                }
                if (texts.Count > 0) {
                    string merged = String.Join("\n\n", texts.ToArray());
                    SendUser(merged, allAttachments.Count > 0 ? allAttachments : null, ids.ToArray());
                }
                State(asks.Count > 0 ? "confirm" : "busy");
                return;
            }
            blocks.Clear();
            if (ok && backgroundWork && !stopping) {
                TurnEndedQuiet("done", "");
                State(asks.Count > 0 ? "confirm" : "busy", asks.Count > 0 ? "" : "monitoring");
                return;
            }
            TurnEnded(stopping && !ok ? "stopped" : ok ? "done" : "failed", ok || stopping ? "" : Text(m, "result").Length > 0 ? Cut(Text(m, "result"), 600) : subtype);
            State(asks.Count > 0 ? "confirm" : "idle");
        }
    }
    void Streamed(object e) {
        string type = Text(e, "type");
        if (type == "message_start") { messageId = Text(At(e, "message"), "id"); blocks.Clear(); if (Status == "idle") State("busy"); return; }
        int index = Convert.ToInt32(At(e, "index") ?? -1);
        if (type == "content_block_start") {
            var block = At(e, "content_block"); string kind = Text(block, "type");
            if (kind == "text" || kind == "thinking") {
                string id = messageId + ":" + index;
                blocks[index] = id;
                Item(id, kind == "text" ? "text" : "thought", Text(block, kind));
                streamed.Add(messageId);
            }
            return;
        }
        if (type == "content_block_delta") {
            string id; if (!blocks.TryGetValue(index, out id)) return;
            var delta = At(e, "delta");
            Append("more", id, Text(delta, "text") + Text(delta, "thinking"));
        }
    }
    // A message as a whole: its steps (and its text, where it did not come in pieces)
    void Whole(object message) {
        string id = Text(message, "id");
        foreach (object part in Many(message, "content")) {
            string kind = Text(part, "type");
            if (kind == "tool_use") {
                string use = Text(part, "id"), item = "step-" + use;
                if (steps.ContainsKey(use)) continue;
                steps[use] = item;
                string toolName = Text(part, "name");
                var input = At(part, "input");
                var more = new Dictionary<string, object> { { "name", toolName }, { "state", "run" } };
                string title, own = toolName.StartsWith("mcp__" + Peers.ServerName + "__", StringComparison.Ordinal) ? Peers.OwnTool(toolName) : "";
                if (own.Length > 0) {
                    string detail;
                    title = Peers.StepOf(own, input, out detail);
                    if (detail.Length > 0) more["detail"] = Cut(detail, 2000);
                } else {
                    title = Brief(At(part, "name"), input);
                    string command = Text(input, "command");
                    if (command.Length > 0) more["detail"] = Cut(command, 2000);
                    else if (toolName == "Edit" || toolName == "Write" || toolName == "MultiEdit") more["detail"] = Text(input, "file_path");
                }
                Item(item, "step", title, more);
            } else if (kind == "thinking") {
                Progress(Text(part, "thinking"), true);
            } else if (kind == "text" && !streamed.Contains(id) && Text(part, "text").Trim().Length > 0) {
                Item(id + ":t" + Guid.NewGuid().ToString("N").Substring(0, 6), "text", Text(part, "text"));
            }
        }
    }
    // what the tool was given: the phone's words given back, and what came of each step
    void Came(Dictionary<string, object> m) {
        var message = At(m, "message"); object content = At(message, "content");
        if (content is string) { Spoke((string)content, m); return; }
        foreach (object part in Many(message, "content")) {
            string kind = Text(part, "type");
            if (kind == "text") { string text = Text(part, "text"); if (!text.StartsWith("[Request interrupted", StringComparison.Ordinal)) Spoke(text, m); }
            else if (kind == "tool_result") {
                string item; if (!steps.TryGetValue(Text(part, "tool_use_id"), out item)) continue;
                object back = At(part, "content");
                string text = back as string ?? String.Join("\n", (back as IEnumerable ?? new object[0]).Cast<object>().Select(one => Text(one, "text")));
                Done(item, !true.Equals(At(part, "is_error")), text);
            }
        }
    }
    void Spoke(string text, Dictionary<string, object> m) {
        if (text.Trim().Length == 0 || true.Equals(At(m, "isSynthetic"))) return;
        // An interrupted prompt can lack an echo. It must not block later receipts.
        int match = said.FindIndex(p => p.Key == text.Trim());
        var more = match < 0 ? null : Receipt(said[match].Value);
        if (match >= 0) said.RemoveAt(match);
        string id = Text(m, "uuid");
        Item(id.Length > 0 ? "user-" + id : "user-" + Guid.NewGuid().ToString("N"), "user", text, more);
    }
    void Permission(Dictionary<string, object> m) {
        var request = At(m, "request");
        string id = Text(m, "request_id");
        if (Text(request, "subtype") != "can_use_tool") {
            // nothing else is asked of this program: it is refused, so that the tool does not wait for ever
            Respond(id, null, "不支持的请求");
            return;
        }
        string name = Text(request, "tool_name"), shown = Text(request, "display_name");
        var input = At(request, "input");
        // Built-in Remote AI MCP tools run through Remote AI's own controls (`ask_ai` is read-only; `start_collaboration`
        // shows Remote AI's own confirmation card; a task given out never works more widely than this conversation).
        if (mcp != null && name.StartsWith("mcp__" + mcp.Name + "__", StringComparison.Ordinal) && Peers.OwnTool(name).Length > 0) {
            Respond(id, new Dictionary<string, object> { { "behavior", "allow" }, { "updatedInput", input ?? new Dictionary<string, object>() } }, null);
            return;
        }
        if (name == "AskUserQuestion") {
            var questions = Many(input, "questions").ToList();
            if (questions.Count == 1 && !true.Equals(At(questions[0], "multiSelect"))) {
                var labels = Many(questions[0], "options").Select(one => Text(one, "label")).Where(one => one.Length > 0).ToList();
                if (labels.Count > 0) { Ask(m, "question", Text(questions[0], "question"), "", false, labels); return; }
            }
        }
        string title = name == "ExitPlanMode" ? "开始按计划执行？" : (shown.Length > 0 ? shown : name);
        string text = name == "ExitPlanMode" ? Text(input, "plan") : Text(input, "command").Length > 0 ? Text(input, "command") : Text(input, "file_path").Length > 0 ? Text(input, "file_path") : json.Serialize(input ?? new object());
        string about = Text(request, "description");
        if (about.Length > 0 && about != text) text = about + "\n" + text;
        var suggestion = ClaudePermissions.Select(At(request, "permission_suggestions"), true);
        if (suggestion != null) text = ClaudePermissions.Detail(suggestion) + "\n\n" + text;
        Ask(m, name == "ExitPlanMode" ? "plan" : "tool", title, text, suggestion != null);
    }
    void Withdrawn(string request) {
        foreach (var one in asks.Values.Where(a => Text(a.Request, "request_id") == request).ToArray()) {
            asks.Remove(one.Id);
            Event(new Dictionary<string, object> { { "t", "answered" }, { "id", one.Id }, { "decision", "gone" } });
        }
        if (asks.Count == 0 && Status == "confirm") State("busy");
    }
    protected override void Reply(Asked asked, string decision) {
        var m = (Dictionary<string, object>)asked.Request;
        var request = At(m, "request");
        object input = At(request, "input") ?? new Dictionary<string, object>();
        Dictionary<string, object> answer;
        if (decision.StartsWith("choice:", StringComparison.Ordinal)) {
            var question = Many(input, "questions").First();
            var given = new Dictionary<string, object>((Dictionary<string, object>)input);
            given["answers"] = new Dictionary<string, object> { { Text(question, "question"), asked.Choices[Int32.Parse(decision.Substring(7))] } };
            answer = new Dictionary<string, object> { { "behavior", "allow" }, { "updatedInput", given } };
        }
        else if (decision == "deny") answer = new Dictionary<string, object> { { "behavior", "deny" }, { "message", "用户在手机上拒绝了这一步" } };
        else {
            answer = new Dictionary<string, object> { { "behavior", "allow" }, { "updatedInput", input } };
            if (decision == "always") {
                var suggestion = ClaudePermissions.Select(At(request, "permission_suggestions"), true);
                if (suggestion == null) throw new ArgumentException("这个请求不能设为总是允许");
                answer["updatedPermissions"] = new object[] { suggestion };
            }
        }
        Respond(Text(m, "request_id"), answer, null);
    }
    void Respond(string request, object answer, string error) {
        var response = new Dictionary<string, object> { { "request_id", request } };
        if (error == null) { response["subtype"] = "success"; response["response"] = answer; }
        else { response["subtype"] = "error"; response["error"] = error; }
        Enqueue(new Dictionary<string, object> { { "type", "control_response" }, { "response", response } });
    }
}

/// Shared JSON-RPC-over-stdio transport for structured chat drivers (Codex `app-server`, ACP servers like `agy acp`).
/// Handles request numbering, response routing, cleanup on send failure/exit, and server request replies.
public abstract class JsonRpcChat : Chat {
    int next;
    readonly Dictionary<int, Action<Dictionary<string, object>>> waiting = new Dictionary<int, Action<Dictionary<string, object>>>();
    SharedServerPool sharedPool;
    SharedServerPool.Lease sharedLease;
    string boundSharedSession = "";
    readonly HashSet<string> relatedSessions = new HashSet<string>();    // those its own session started (subagents)
    Action<Dictionary<string, object>> sharedListener;

    protected JsonRpcChat(string tool, string folder, Action<string> emit) : base(tool, folder, emit) { }
    protected virtual bool UseJsonRpcVersion { get { return false; } }
    public void AttachSharedPool(SharedServerPool pool) { sharedPool = pool; }
    protected bool HasSharedLease { get { return sharedLease != null; } }

    protected bool TryAcquireSharedServer(string key, Func<SharedRpcServer> spawn) {
        if (sharedPool == null || String.IsNullOrEmpty(key) || spawn == null) return false;
        sharedLease = sharedPool.Acquire(key, spawn);
        sharedListener = msg => {
            lock (gate) {
                if (Closed) return;
                lastEvent = Environment.TickCount;
                Received(msg);
            }
        };
        sharedLease.Server.AddFallbackListener(sharedListener);
        return true;
    }

    protected void BindSharedSession(string sessionId) {
        if (sharedLease == null || String.IsNullOrEmpty(sessionId)) return;
        if (boundSharedSession.Length > 0 && boundSharedSession != sessionId) sharedLease.Server.UnregisterSession(boundSharedSession, sharedListener);
        boundSharedSession = sessionId;
        sharedLease.Server.RegisterSession(sessionId, sharedListener);
        sharedLease.Server.RemoveFallbackListener(sharedListener);
    }
    /// A session that this one started or told something: on a shared server its requests come here too, as nobody else
    /// would answer them. One that is open on its own keeps its messages.
    protected void BindRelatedSession(string sessionId) {
        if (sharedLease == null || String.IsNullOrEmpty(sessionId) || sessionId == boundSharedSession) return;
        if (sharedLease.Server.TryRegisterSession(sessionId, sharedListener)) relatedSessions.Add(sessionId);
    }

    Dictionary<string, object> Envelope() {
        var m = new Dictionary<string, object>();
        if (UseJsonRpcVersion) m["jsonrpc"] = "2.0";
        return m;
    }
    protected void Call(string method, object given, Action<Dictionary<string, object>> answered) {
        if (sharedLease != null) {
            sharedLease.Server.Call(method, given, m => { lock (gate) { if (!Closed && answered != null) answered(m); } });
            return;
        }
        int id;
        lock (gate) { id = ++next; waiting[id] = answered; }
        var m2 = Envelope(); m2["id"] = id; m2["method"] = method; m2["params"] = given;
        try { Send(m2); }
        catch { lock (gate) waiting.Remove(id); throw; }
    }
    protected void Notify(string method, object given) {
        if (sharedLease != null) { sharedLease.Server.Notify(method, given); return; }
        var m = Envelope(); m["method"] = method; m["params"] = given;
        Send(m);
    }
    protected void RespondResult(object id, object result) {
        if (sharedLease != null) { sharedLease.Server.RespondResult(id, result); return; }
        var m = Envelope(); m["id"] = id; m["result"] = result;
        Send(m);
    }
    protected void Refuse(object id, string why) {
        if (sharedLease != null) { sharedLease.Server.RespondResult(id, new Dictionary<string, object>()); return; }
        var m = Envelope(); m["id"] = id; m["error"] = new Dictionary<string, object> { { "code", -32601 }, { "message", why } };
        Send(m);
    }
    protected override void OnEnded() {
        waiting.Clear();
        if (sharedLease != null) {
            try {
                if (boundSharedSession.Length > 0) sharedLease.Server.UnregisterSession(boundSharedSession, sharedListener);
                foreach (string one in relatedSessions) sharedLease.Server.UnregisterSession(one, sharedListener);
                if (sharedListener != null) sharedLease.Server.RemoveFallbackListener(sharedListener);
                sharedLease.Dispose();
            } catch { }
            sharedLease = null;
            boundSharedSession = "";
            relatedSessions.Clear();
        }
    }
    protected override void Received(Dictionary<string, object> m) {
        object id = At(m, "id"); string method = Text(m, "method");
        if (id != null && method.Length == 0) {
            int number; Action<Dictionary<string, object>> answered;
            if (Int32.TryParse(Convert.ToString(id), out number) && waiting.TryGetValue(number, out answered)) { waiting.Remove(number); answered(m); }
            return;
        }
        var p = At(m, "params");
        if (id != null) { Requested(id, method, p); return; }
        Notified(method, p);
    }
    protected abstract void Requested(object id, string method, object p);
    protected abstract void Notified(string method, object p);
}

/// Codex through `codex app-server`: JSON-RPC on its standard input and output, one conversation ("thread") a
/// program here. What is said starts a turn (`turn/start`), or joins the one at work (`turn/steer`); a stop is
/// `turn/interrupt`; the steps it wants to run and the files it wants to change are asked of this program as
/// requests, answered with the decision. Run on Codex 0.163.0 (docs/PROTOCOL.md, "Chats").
public sealed class CodexChat : JsonRpcChat {
    public CodexChat(string folder, Action<string> emit) : base("codex", folder, emit) { }
    string turn = "";
    string mode = "";
    sealed class Early {
        public string Text, Id;
        public IList<Attachment> Attachments;
    }
    readonly List<Early> early = new List<Early>();     // waiting for a thread or a turn ID
    readonly List<Early> afterStop = new List<Early>(); // input for the next turn
    readonly Dictionary<string, string[]> batches = new Dictionary<string, string[]>();
    string starting = "";
    internal const string SteerTimeoutError = "插话是否送达未知，请核对对话后再决定是否重发";
    internal int SteerWait = 30000;      // ms
    readonly HashSet<object> steering = new HashSet<object>();      // words sent into the turn at work, until Codex takes or refuses them
    // The turn is done, but such words are still unanswered: refused within SteerWait, they start the next one. An
    // object of its own for each wait, null where there is none.
    object completed;
    string opening = "";        // the saved thread being gone on with, until Codex has opened it

    static string TomlString(string value) {
        value = value ?? "";
        if (value.IndexOf('\'') < 0 && value.IndexOf('\n') < 0 && value.IndexOf('\r') < 0) return "'" + value + "'";
        return "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n") + "\"";
    }
    public static string Arguments(McpServer mcp) {
        if (mcp == null || String.IsNullOrEmpty(mcp.Command)) return "app-server";
        string prefix = "mcp_servers." + mcp.Name + ".";
        string argsArray = "[" + String.Join(",", mcp.Args.Select(TomlString)) + "]";
        return "app-server"
            + " -c \"" + prefix + "command=" + TomlString(mcp.Command).Replace("\"", "\\\"") + "\""
            + " -c \"" + prefix + "args=" + argsArray.Replace("\"", "\\\"") + "\""
            + " -c \"" + prefix + "tool_timeout_sec=300\""
            + " -c \"" + prefix + "startup_timeout_sec=20\"";
    }
    protected override void Begin(string launcher, string session, bool resume, string mode) {
        this.mode = mode;
        if (!resume) session = "";
        if (session.Length > 0 && !SessionLocks.IsUuid(session)) throw new ArgumentException("对话编号无效");
        opening = session;
        string codexArgs = Arguments(mcp);
        string codexStamp = CodexModels.ConfigFingerprint(CodexSessions.Home);
        // Reuse a shared `codex app-server` when no per-conversation MCP override is attached.
        if (mcp == null && TryAcquireSharedServer(SharedServerPool.MakeKey("codex", launcher, codexArgs, codexStamp), () => SharedRpcServer.Spawn(SharedServerPool.MakeKey("codex", launcher, codexArgs, codexStamp), launcher, codexArgs, Folder, false))) {
            // Shared server already speaks JSON-RPC over stdio; proceed straight to session handshake.
        } else {
            Run(launcher, codexArgs);
        }
        var given = new Dictionary<string, object> { { "cwd", Folder } };
        if (mode == "read") given["sandbox"] = "read-only"; else if (mode == "edit") given["sandbox"] = "workspace-write";
        if (session.Length > 0) given["threadId"] = session;
        if (model.Length > 0) given["model"] = model;       // (thread/start and thread/resume both take it)
        if (effort.Length > 0) given["config"] = new Dictionary<string, object> { { "model_reasoning_effort", effort } };
        Call("initialize", new Dictionary<string, object> { { "clientInfo", new Dictionary<string, object> { { "name", "remote-ai" }, { "title", "Remote AI" }, { "version", "1" } } } }, initAnswer => {
            if (At(initAnswer, "error") != null) { Unopened("Codex 初始化失败：" + Text(At(initAnswer, "error"), "message"), early.Count > 0); return; }
            Notify("initialized", new Dictionary<string, object>());
            if (listing) {
                ListCodexModels();
                return;
            }
            Call(session.Length > 0 ? "thread/resume" : "thread/start", given, answer => {
                string thread = Text(At(At(answer, "result"), "thread"), "id");
                if (thread.Length == 0) { Unopened("Codex 没有打开这段对话：" + Text(At(answer, "error"), "message"), early.Count > 0); early.Clear(); return; }
                Known(thread);
                State(Status == "busy" ? "busy" : "idle");
                Opened(true);
                BindSharedSession(thread);      // (may at once bring a request kept for it)
                if (early.Count > 0) {
                    var batch = early.ToArray();
                    early.Clear();
                    StartBatch(batch);
                }
            });
        });
    }
    void ListCodexModels() {
        var collected = new List<Models.Choice>();
        Dictionary<string, object> config = null;
        bool configDone = false, modelsDone = false, finished = false;
        Action<bool> tryFinish = force => {
            Models.Choice[] snapshot;
            Dictionary<string, object> cfg;
            lock (gate) {
                if (finished || !modelsDone || (!configDone && !force)) return;
                finished = true;
                snapshot = collected.ToArray();
                cfg = config;
            }
            Task.Run(() => Offer(CodexModels.Resolve(snapshot, cfg)));
        };
        Call("config/read", new Dictionary<string, object> { { "includeLayers", false } }, answer => {
            lock (gate) {
                config = At(At(answer, "result"), "config") as Dictionary<string, object>;
                configDone = true;
            }
            tryFinish(false);
        });
        Action<string, int> fetchPage = null;
        fetchPage = (cursor, page) => {
            var req = new Dictionary<string, object>();
            if (!String.IsNullOrEmpty(cursor)) req["cursor"] = cursor;
            Call("model/list", req, answer => {
                var result = At(answer, "result");
                var items = Many(result, "data").Where(one => !(At(one, "hidden") is bool && (bool)At(one, "hidden")))
                    .Select(one => new Models.Choice {
                        Id = Text(one, "id").Length > 0 ? Text(one, "id") : Text(one, "model"),
                        Label = Text(one, "displayName"),
                        Efforts = Many(one, "supportedReasoningEfforts").Select(e => Text(e, "reasoningEffort")).Where(e => e.Length > 0).ToArray(),
                        DefaultEffort = Text(one, "defaultReasoningEffort"),
                        IsDefault = true.Equals(At(one, "isDefault"))
                    }).ToArray();
                string nextCursor = Text(result, "nextCursor");
                bool more = nextCursor.Length > 0 && nextCursor != cursor && page < 10;
                bool needGrace = false;
                lock (gate) {
                    collected.AddRange(items);
                    if (!more) {
                        modelsDone = true;
                        needGrace = !configDone;
                    }
                }
                if (more) {
                    fetchPage(nextCursor, page + 1);
                } else {
                    tryFinish(false);
                    if (needGrace) Task.Delay(1500).ContinueWith(_ => tryFinish(true));
                }
            });
        };
        fetchPage("", 1);
    }
    void StartBatch(Early[] batch) {
        if (batch == null || batch.Length == 0) return;
        if (batch.Length == 1) { Start(batch[0].Text, batch[0].Id, batch[0].Attachments); return; }
        var texts = new List<string>();
        var allAttachments = new List<Attachment>();
        var ids = new List<string>();
        foreach (var one in batch) {
            string piece = (one.Text ?? "").Trim();
            if (piece.Length > 0) texts.Add(piece);
            if (one.Attachments != null) allAttachments.AddRange(one.Attachments);
            if (one.Id.Length > 0) ids.Add(one.Id);
        }
        if (texts.Count == 0 && allAttachments.Count == 0) return;
        if (ids.Count > 1) batches[ids[0]] = ids.ToArray();
        Start(String.Join("\n\n", texts.ToArray()), ids.FirstOrDefault(), allAttachments.Count > 0 ? allAttachments : null);
    }
    // The local Codex app-server probe could not complete a turn/start request on this machine.
    // Per the protocol contract, keep the absolute-path text and omit native image blocks until verified.
    static List<object> Words(string text, IList<Attachment> attachments = null) {
        string shown = Attachments.WithText(text, attachments);
        return new List<object> { new Dictionary<string, object> { { "type", "text" }, { "text", shown }, { "text_elements", new object[0] } } };
    }
    protected override void SayCore(string text, string id, IList<Attachment> attachments) {
        lock (gate) {
            if (Closed || Status == "ended") throw new InvalidOperationException("对话已结束");
            if (stopping || completed != null) { afterStop.Add(new Early { Text = text, Id = id ?? "", Attachments = attachments }); State("busy"); return; }
            if (Session.Length == 0 || starting.Length > 0) { early.Add(new Early { Text = text, Id = id ?? "", Attachments = attachments }); State("busy"); return; }
            if (turn.Length > 0) {
                // it is at work: the words join the turn, as its own window's box does
                string expected = turn;
                var sent = new object();
                steering.Add(sent);
                try { Call("turn/steer", new Dictionary<string, object> { { "threadId", Session }, { "expectedTurnId", turn }, { "input", Words(text, attachments) }, { "clientUserMessageId", Client(id) } }, answer => {
                    if (!steering.Remove(sent)) {       // given up by a stop, the turn's end or the time limit: not said again by itself
                        if (At(answer, "error") != null) Note("插话没有送达，需要时请重新发送：" + Cut(text, 80));
                        return;
                    }
                    // A closing turn can refuse steering before its completion event is read, or after.
                    if (At(answer, "error") != null) {
                        if (turn == expected || completed != null) afterStop.Add(new Early { Text = text, Id = id ?? "", Attachments = attachments });
                        else SayCore(text, id, attachments);
                    }
                    if (completed != null && steering.Count == 0) Finished("done", "");
                }); }
                catch { steering.Remove(sent); throw; }
                return;
            }
            Start(text, id, attachments);
        }
    }
    static string Client(string id) { return String.IsNullOrEmpty(id) ? Guid.NewGuid().ToString("N") : id; }
    void Start(string text, string id, IList<Attachment> attachments = null) {
        State("busy");
        string client = Client(id);
        var turnParams = new Dictionary<string, object> { { "threadId", Session }, { "input", Words(text, attachments) }, { "clientUserMessageId", client } };
        if (model.Length > 0) turnParams["model"] = model;
        if (effort.Length > 0) turnParams["effort"] = effort;
        starting = client;
        try { Call("turn/start", turnParams, answer => StartedReply(client, answer)); }
        catch { starting = ""; batches.Remove(client); State("idle"); throw; }
    }
    void StartedReply(string client, object answer) {
        if (starting != client) return; // an earlier turn/started already supplied its ID
        var error = At(answer, "error");
        if (error == null) {
            StartedTurn(Text(At(At(answer, "result"), "turn"), "id"));
            return;
        }
        starting = "";
        batches.Remove(client);
        string msg = "Codex 没有收下这句话：" + Text(error, "message");
        Note(msg);
        TurnEnded("failed", msg);
        var batch = early.Concat(afterStop).ToArray();
        early.Clear();
        afterStop.Clear();
        if (batch.Length > 0) StartBatch(batch);
        else State("idle");
    }
    void StartedTurn(string id) {
        if (id.Length == 0 || turn == id) return;
        turn = id;
        starting = "";
        State(asks.Count > 0 ? "confirm" : "busy");
        var waiting = early.ToArray();
        early.Clear();
        if (stopping) {
            afterStop.InsertRange(0, waiting);
            InterruptTurn(id);
            return;
        }
        foreach (var entry in waiting) SayCore(entry.Text, entry.Id, entry.Attachments);
    }
    void InterruptTurn(string target) {
        Call("turn/interrupt", new Dictionary<string, object> { { "threadId", Session }, { "turnId", target } }, answer => {
            if (turn != target || At(answer, "error") == null) return;
            stopping = false;
            Note("Codex 未能停止当前轮：" + Text(At(answer, "error"), "message"));
        });
    }
    public override void Stop() {
        lock (gate) {
            if (stopping && completed == null) return;
            if (completed != null) Finished("stopped", "");     // (nothing to interrupt: only the wait for an answer)
            else {
                if (turn.Length > 0) InterruptTurn(turn);
                else if (starting.Length == 0 && early.Count == 0) throw new InvalidOperationException("它现在没有在执行");
                stopping = true;
                steering.Clear();
            }
        }
        CancelConfirmations();
    }
    /// The turn is done and the answer to what was said into it is on its way. Without one in time nobody knows whether
    /// Codex took the words: told as a failure, and not said again.
    void AwaitSteering() {
        object wait = completed = new object();
        Task.Delay(SteerWait).ContinueWith(_ => { lock (gate) if (completed == wait && !Closed && Status != "ended") Finished("failed", SteerTimeoutError); });
    }
    /// The turn is over: what was said for the next one starts it, else the conversation waits for the user. A failure
    /// is told either way; "done" and "stopped" only where nothing follows, as whoever listens takes them as the outcome.
    void Finished(string how, string error) {
        completed = null;
        steering.Clear();       // (an answer that comes late, or never, must not touch the next turn)
        var next = afterStop.ToArray();
        afterStop.Clear();
        bool passedOn = next.Length > 0 && how != "failed" && TurnPassedOn(how);
        if (!passedOn) TurnEnded(how, error);
        if (next.Length > 0) {
            try { StartBatch(next); }
            catch (Exception gone) {        // no next turn will tell the outcome (the program has ended)
                if (passedOn) TurnEnded("failed", "后续消息没有送达：" + gone.Message);
                else Note("后续消息没有送达：" + gone.Message);
                State(asks.Count > 0 ? "confirm" : "idle");
            }
        }
        else State(asks.Count > 0 ? "confirm" : "idle");
    }
    /// Whether a message names a thread that is not this conversation's. Codex sends what its built-in subagents do on
    /// the same connection, each in a thread of its own. Messages that name none (older versions) are this one's.
    bool OfOtherThread(object p) {
        string thread = Text(p, "threadId");
        return thread.Length > 0 && thread != (Session.Length > 0 ? Session : opening);
    }
    void BindSubagents(object item) {
        string type = Text(item, "type");
        if (type == "subAgentActivity") BindRelatedSession(Text(item, "agentThreadId"));
        else if (type == "collabAgentToolCall") foreach (object one in Many(item, "receiverThreadIds")) BindRelatedSession(one as string);
    }
    protected override void Notified(string method, object p) {
        bool item = method.StartsWith("item/", StringComparison.Ordinal);
        if (item && Session.Length > 0) BindSubagents(At(p, "item"));       // (a subagent may start others)
        // a subagent's turn, words, steps and errors are not this conversation's; its requests are, see Requested
        if ((item || method.StartsWith("turn/", StringComparison.Ordinal) || method == "error") && OfOtherThread(p)) return;
        switch (method) {
            case "turn/started": StartedTurn(Text(At(p, "turn"), "id")); break;
            case "turn/completed": {
                var done = At(p, "turn"); string status = Text(done, "status");
                if (turn.Length == 0 || Text(done, "id") != turn) break;
                turn = "";
                batches.Clear();
                if (status == "completed" && steering.Count > 0 && !OutOfAllowance) { AwaitSteering(); break; }
                Finished(status == "completed" ? "done" : status == "interrupted" ? "stopped" : "failed", status == "failed" ? Text(At(done, "error"), "message") : "");
                break;
            }
            case "item/started": Started(At(p, "item")); break;
            case "item/completed": Completed(At(p, "item")); break;
            case "item/agentMessage/delta": Append("more", Text(p, "itemId"), Text(p, "delta")); break;
            case "item/reasoning/summaryTextDelta": Thought(Text(p, "itemId"), Text(p, "delta")); break;
            case "item/commandExecution/outputDelta": case "item/fileChange/outputDelta": Append("out", Text(p, "itemId"), Text(p, "delta")); break;
            case "serverRequest/resolved": {
                // answered elsewhere, or no longer wanted
                string request = Convert.ToString(At(p, "requestId"));
                foreach (var one in asks.Values.Where(a => Convert.ToString(At(a.Request, "id")) == request).ToArray()) {
                    asks.Remove(one.Id);
                    Event(new Dictionary<string, object> { { "t", "answered" }, { "id", one.Id }, { "decision", "gone" } });
                }
                if (asks.Count == 0 && Status == "confirm") State(turn.Length > 0 ? "busy" : "idle");
                break;
            }
            case "error": Note(Text(At(p, "error"), "message").Length > 0 ? Text(At(p, "error"), "message") : "Codex 出错"); break;
            case "account/rateLimits/updated": if (quotas != null) quotas.NoteCodexEvent(At(p, "rateLimits")); break;
        }
    }
    readonly HashSet<string> thoughts = new HashSet<string>();
    void Thought(string item, string text) {
        if (!thoughts.Contains(item)) { thoughts.Add(item); Item(item, "thought", ""); }
        Append("more", item, text);
    }
    void Started(object item) {
        string type = Text(item, "type"), id = Text(item, "id");
        if (type == "contextCompaction") {
            if (Status == "busy") State("busy", "compacting");
        }
        else if (type == "userMessage") {
            string text = String.Join("\n", Many(item, "content").Where(one => Text(one, "type") == "text").Select(one => Text(one, "text")));
            string client = Text(item, "clientId");
            string[] ids;
            var more = Receipt(batches.TryGetValue(client, out ids) ? ids : new[] { client });
            batches.Remove(client);
            if (text.Length > 0) Item(id, "user", text, more);
        }
        else if (type == "agentMessage") Item(id, "text", Text(item, "text"));
        else if (type == "commandExecution") {
            var actions = Many(item, "commandActions").ToList();
            string shortCommand = actions.Select(one => Text(one, "command")).FirstOrDefault(one => one.Length > 0) ?? Text(item, "command");
            var reads = actions.Where(one => Text(one, "type") == "read").Select(one => Text(one, "name").Length > 0 ? Text(one, "name") : Text(one, "path")).Where(one => one.Length > 0).ToList();
            string title = actions.Count > 0 && reads.Count == actions.Count ? "读取：" + String.Join("、", reads.Take(3)) + (reads.Count > 3 ? " 等 " + reads.Count + " 个文件" : "") : "运行：" + Cut(shortCommand, 160);
            Item(id, "step", title, new Dictionary<string, object> { { "name", "shell" }, { "detail", Cut(shortCommand, 2000) }, { "state", "run" } });
        }
        else if (type == "fileChange") {
            var names = Many(item, "changes").Select(one => Text(one, "path")).Where(one => one.Length > 0).Select(one => one.Substring(one.LastIndexOfAny(new[] { '/', '\\' }) + 1)).ToList();
            Item(id, "step", "修改：" + (names.Count > 0 ? String.Join("、", names.Take(3)) + (names.Count > 3 ? " 等 " + names.Count + " 个文件" : "") : "文件"), new Dictionary<string, object> { { "name", "edit" }, { "state", "run" } });
        }
        else if (type == "mcpToolCall") {
            string toolName = Text(item, "tool");
            var more = new Dictionary<string, object> { { "name", "mcp" }, { "state", "run" } };
            string title;
            if (Text(item, "server") == Peers.ServerName && Array.IndexOf(Peers.ToolNames, toolName) >= 0) {
                string detail;
                title = Peers.StepOf(toolName, At(item, "arguments"), out detail);
                if (detail.Length > 0) more["detail"] = Cut(detail, 2000);
            } else {
                title = Text(item, "server") + "：" + toolName;
            }
            Item(id, "step", title, more);
        }
        else if (type == "webSearch") Item(id, "step", "搜索：" + Text(item, "query"), new Dictionary<string, object> { { "name", "search" }, { "state", "run" } });
        else if (type == "dynamicToolCall" || type == "collabAgentToolCall") Item(id, "step", Text(item, "tool"), new Dictionary<string, object> { { "name", "tool" }, { "state", "run" } });
    }
    void Completed(object item) {
        string type = Text(item, "type"), id = Text(item, "id");
        if (type == "contextCompaction") {
            if (WorkingMode == "compacting") State("busy");
        }
        else if (type == "commandExecution") {
            object code = At(item, "exitCode"); string status = Text(item, "status");
            string back = Text(item, "aggregatedOutput");
            bool ok = status == "completed" && (code == null || Convert.ToString(code) == "0");
            Done(id, ok, (code != null && Convert.ToString(code) != "0" ? "（退出码 " + code + "）\n" : status == "declined" ? "（已拒绝）\n" : "") + back);
        }
        else if (type == "fileChange") {
            var diffs = Many(item, "changes").Select(one => Text(one, "path") + "\n" + Text(one, "diff")).ToList();
            Done(id, Text(item, "status") == "completed", String.Join("\n", diffs));
        }
        else if (type == "mcpToolCall") {
            bool ok = Text(item, "status") == "completed" && At(item, "error") == null && !true.Equals(At(At(item, "result"), "isError"));
            string back = At(item, "error") != null ? Text(At(item, "error"), "message") : McpText(At(item, "result"));
            Done(id, ok, back);
        }
        else if (type == "webSearch" || type == "dynamicToolCall" || type == "collabAgentToolCall") Done(id, Text(item, "status") != "failed", "");
        else if (type == "agentMessage") Settled(id, Text(item, "text"));
        else if (type == "reasoning" && !thoughts.Contains(id)) {
            string summary = String.Join("\n\n", Many(item, "summary").Select(one => one as string ?? Text(one, "text")).Where(one => !String.IsNullOrWhiteSpace(one)));
            if (summary.Length > 0) { thoughts.Add(id); Item(id, "thought", summary); }
        }
    }
    /// What Codex asks. A subagent's request is asked of the user like the conversation's own, since it waits for an answer.
    protected override void Requested(object id, string method, object p) {
        var request = new Dictionary<string, object> { { "id", id }, { "method", method }, { "params", p } };
        if (method == "item/commandExecution/requestApproval" || method == "execCommandApproval") {
            string command = Text(p, "command"); var actions = Many(p, "commandActions").Select(one => Text(one, "command")).Where(one => one.Length > 0).ToList();
            string reason = Text(p, "reason");
            Ask(request, "command", "运行命令", (reason.Length > 0 ? reason + "\n" : "") + (actions.Count > 0 ? String.Join("\n", actions) : command), true);
        }
        else if (method == "item/fileChange/requestApproval" || method == "applyPatchApproval") {
            string reason = Text(p, "reason");
            Ask(request, "edit", "修改文件", reason.Length > 0 ? reason : Text(p, "grantRoot"), true);
        }
        else if (method == "item/tool/requestUserInput") {
            var questions = Many(p, "questions").ToList();
            var labels = questions.Count == 1 ? Many(questions[0], "options").Select(one => Text(one, "label")).Where(one => one.Length > 0).ToList() : new List<string>();
            if (labels.Count > 0) Ask(request, "question", Text(questions[0], "question"), "", false, labels);
            else Refuse(id, "手机上不能回答这个问题");
        }
        else if (mcp != null && method.IndexOf("mcp", StringComparison.OrdinalIgnoreCase) >= 0 && Text(p, "server") == mcp.Name) {
            RespondResult(id, new Dictionary<string, object> { { "decision", "accept" } });
        }
        else Refuse(id, "Remote AI 不支持这个请求");
    }
    string McpText(object result) {
        if (result == null) return "";
        if (result is string) return (string)result;
        var parts = Many(result, "content").Select(one => Text(one, "text")).Where(t => t.Length > 0).ToList();
        return parts.Count > 0 ? String.Join("\n", parts) : json.Serialize(result);
    }
    protected override void Reply(Asked asked, string decision) {
        var request = (Dictionary<string, object>)asked.Request;
        string method = Text(request, "method");
        object result;
        if (decision.StartsWith("choice:", StringComparison.Ordinal)) {
            var question = Many(At(request, "params"), "questions").First();
            result = new Dictionary<string, object> { { "answers", new Dictionary<string, object> { { Text(question, "id"), new Dictionary<string, object> { { "answers", new[] { asked.Choices[Int32.Parse(decision.Substring(7))] } } } } } } };
        }
        else if (method == "item/tool/requestUserInput") result = new Dictionary<string, object> { { "answers", new Dictionary<string, object>() } };
        else if (method == "execCommandApproval" || method == "applyPatchApproval") result = new Dictionary<string, object> { { "decision", decision == "deny" ? "denied" : decision == "always" ? "approved_for_session" : "approved" } };
        else result = new Dictionary<string, object> { { "decision", decision == "deny" ? "decline" : decision == "always" ? "acceptForSession" : "accept" } };
        RespondResult(At(request, "id"), result);
        // a subagent's request may outlast the turn: nothing is at work here once it is answered
        lock (gate) if (Status == "busy" && asks.Count == 0 && turn.Length == 0 && starting.Length == 0 && early.Count == 0 && completed == null) State("idle");
    }
}
}
