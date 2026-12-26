using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using RemoteCli;

public static class CodexDesktopControlCheck {
    const string Session = "12345678-1234-1234-1234-123456789abc";
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static void Require(bool condition, string message) { if (!condition) throw new Exception(message); }
    static void Fails<T>(Action action) where T : Exception { try { action(); } catch (T) { return; } throw new Exception("Expected " + typeof(T).Name); }
    static Dictionary<string, object> Object(object value) { return (Dictionary<string, object>)value; }
    sealed class Conversation : IDesktopConversation {
        public string Folder; public int Sends, Stops;
        public readonly ManualResetEvent Inspected = new ManualResetEvent(false), Release = new ManualResetEvent(true);
        public Dictionary<string, object> Inspect(string id) { Inspected.Set(); Release.WaitOne(3000); return new Dictionary<string, object> { { "cwd", Folder } }; }
        public Dictionary<string, object> Send(string id, string text) { Sends++; return new Dictionary<string, object> { { "status", "accepted" }, { "sent", true }, { "turn", "turn-1" } }; }
        public Dictionary<string, object> Interrupt(string expectedTurn) { Stops++; return new Dictionary<string, object> { { "status", "confirmed" }, { "turn", expectedTurn } }; }
        public void Dispose() { }
    }
    static object Field(object value, string name) { return value.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(value); }
    sealed class AgyHub {
        public int Sends, Stops, Answers;
        public bool Asking;
        public string FolderOverride = "";
        public AntigravityDesktopClient Client(string root) {
            string dir = Directory.CreateDirectory(Path.Combine(root, "daemon")).FullName;
            File.WriteAllText(Path.Combine(dir, "hub_test.json"), Json.Serialize(new { pid = 1, httpPort = 1, csrfToken = Guid.NewGuid().ToString("N") }));
            return new AntigravityDesktopClient(root, pid => pid == 1, (endpoint, method, body, timeout) => {
                if (method == "SendUserCascadeMessage") Sends++;
                if (method == "CancelCascadeInvocation") Stops++;
                if (method == "HandleCascadeUserInteraction") { Answers++; Asking = false; }
                if (method != "GetCascadeTrajectory") return new Dictionary<string, object>();
                string folder = FolderOverride.Length > 0 ? FolderOverride : root;
                var step = new { type = "CORTEX_STEP_TYPE_ASK_QUESTION", status = "CORTEX_STEP_STATUS_WAITING",
                    askQuestion = new { questions = new[] { new { id = "q", options = new[] { new { id = "a" }, new { id = "b" } } } } } };
                return Json.Deserialize<Dictionary<string, object>>(Json.Serialize(new {
                    status = "CASCADE_RUN_STATUS_RUNNING", trajectory = new { trajectoryId = Session,
                        steps = Asking ? new object[] { step } : new object[0], metadata = new { workspaceUris = new[] { AntigravityDesktopClient.ToFileUri(folder) } } }
                }));
            });
        }
    }
    static void Agent(string root) {
        Directory.CreateDirectory(root);
        var conversation = new Conversation { Folder = root };
        var hub = new AgyHub();
        var agy = hub.Client(root);
        var agent = new TerminalAgent(root, () => conversation, agy);
        var sessions = (List<TerminalAgent.SessionInfo>)Field(agent, "sessions");
        sessions.Add(new TerminalAgent.SessionInfo { Id = Session, Tool = "codex", Dir = "demo", ControlFolder = root, Live = true });
        var prefs = new Dictionary<string, object> { { "RemoteEnabled", true }, { "RemoteDirs", new[] { "demo=" + root } } };
        Action save = () => File.WriteAllText(Path.Combine(root, "config.json"), Json.Serialize(prefs)); save();
        var execute = typeof(TerminalAgent).GetMethod("Execute", BindingFlags.Instance | BindingFlags.NonPublic);
        Func<Dictionary<string, object>, Dictionary<string, object>> run = op => {
            execute.Invoke(agent, new object[] { op, prefs });
            for (int n = 0; n < 150; n++) {
                lock (Field(agent, "work")) {
                    var done = (Dictionary<string, Dictionary<string, object>>)Field(agent, "completed");
                    if (done.ContainsKey((string)op["id"]) && !((HashSet<string>)Field(agent, "relaying")).Contains((string)op["id"])) return done[(string)op["id"]];
                }
                Thread.Sleep(20);
            }
            throw new Exception("native agent timed out");
        };
        Func<Dictionary<string, object>> request = () => new Dictionary<string, object> {
            { "id", Guid.NewGuid().ToString("N") }, { "action", "session_say" }, { "tool", "codex" }, { "session", Session },
            { "dir", "demo" }, { "transport", "codex-desktop" }, { "text", "test" }, { "at", (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds }
        };
        var first = request(); Require((string)Object(run(first)["result"])["status"] == "accepted" && conversation.Sends == 1, "agent native dispatch");
        sessions.Add(new TerminalAgent.SessionInfo { Id = Session, Tool = "agy", Dir = "demo", ControlFolder = root, Kind = Ways.AgyDesktop, Live = true });
        var app = request(); app.Remove("transport"); app["tool"] = "agy";
        Require("accepted".Equals(Object(run(app)["result"])["status"]) && hub.Sends == 1, "default desktop send");
        app["receipt"] = true; app["transport"] = Ways.AgyApp;
        Require("accepted".Equals(Object(run(app)["result"])["status"]) && hub.Sends == 1, "explicit receipt for default route");
        app["id"] = Guid.NewGuid().ToString("N"); app["action"] = "session_stop"; app.Remove("text"); app.Remove("receipt");
        Require("confirmed".Equals(Object(run(app)["result"])["status"]) && hub.Stops == 1, "stop targets desktop invocation");
        hub.Asking = true;
        app["id"] = Guid.NewGuid().ToString("N"); app["action"] = "session_answer"; app["allow"] = true;
        app["ask"] = agy.Inspect(Session).AskId; app["choice"] = "choice:2";
        Require(((string)run(app)["error"]).Length > 0 && hub.Answers == 0, "stale choice refused before dispatch");
        app["id"] = Guid.NewGuid().ToString("N"); app["choice"] = "choice:1";
        Require("accepted".Equals(Object(run(app)["result"])["status"]) && hub.Answers == 1, "agent answers current question");
        app["receipt"] = true;
        Require("accepted".Equals(Object(run(app)["result"])["status"]) && hub.Answers == 1, "answered question receipt after resolution");
        // Live Antigravity Desktop conversation whose external workspace folder no longer exists on disk remains controllable.
        string goneWorkspace = Path.Combine(root, "gone-workspace");
        hub.FolderOverride = goneWorkspace;
        sessions[1].Dir = ""; sessions[1].Folder = goneWorkspace; sessions[1].ControlFolder = goneWorkspace;
        var goneSend = request(); goneSend["tool"] = "agy"; goneSend["dir"] = ""; goneSend["transport"] = Ways.AgyApp;
        Require("accepted".Equals(Object(run(goneSend)["result"])["status"]) && hub.Sends == 2, "live Antigravity Desktop session with deleted external folder must still accept messages");
        hub.FolderOverride = "";
        sessions.RemoveAt(1);
        Console.WriteLine("Antigravity agent: default send, explicit receipt, stop, choice validation, answer replay and deleted-folder send passed");
        first["receipt"] = true; run(first); Require(conversation.Sends == 1, "agent queries durable result");
        first["text"] = "changed"; Require(((string)run(first)["error"]).Length > 0 && conversation.Sends == 1, "completed id cannot mask changed payload");
        var missing = request(); missing["dir"] = "other"; Require(((string)run(missing)["error"]).Length > 0, "native project allowlist");
        conversation.Folder = root + "-other"; Require(((string)run(request())["error"]).Length > 0 && conversation.Sends == 1, "snapshot cwd mismatch"); conversation.Folder = root;
        var query = request(); query["receipt"] = true; Require((string)Object(run(query)["result"])["status"] == "unknown" && conversation.Sends == 1, "unknown query cannot send");
        var stop = request(); stop["action"] = "session_stop"; stop["turn"] = "turn-1"; stop.Remove("text");
        Require((string)Object(run(stop)["result"])["status"] == "confirmed" && conversation.Stops == 1, "stop uses adapter, not process kill");
        conversation.Inspected.Reset(); conversation.Release.Reset(); var blocked = request();
        var task = Task.Run(() => run(blocked)); Require(conversation.Inspected.WaitOne(1000), "inspect started asynchronously");
        prefs["RemoteEnabled"] = false; save(); conversation.Release.Set();
        Require(((string)task.Result["error"]).Length > 0 && conversation.Sends == 1, "remote disable during inspect prevents dispatch");
        prefs["RemoteEnabled"] = true; save();
        var list = typeof(TerminalAgent).GetMethod("Listed", BindingFlags.Instance | BindingFlags.NonPublic);
        // A command-line queue alone cannot wake an idle desktop conversation.
        sessions[0].Tool = "codex"; sessions[0].Origin = "Codex 桌面版"; sessions[0].Wakes = true;
        var shown = list.Invoke(agent, new object[] { sessions[0] });
        Require(!true.Equals(shown.GetType().GetProperty("wake").GetValue(shown, null)), "no ordinary CLI wake on desktop");
        var fallback = request(); fallback["tool"] = "codex"; fallback.Remove("transport");
        Require(((string)run(fallback)["error"]).Contains("暂时无法连接 Codex 原对话") && conversation.Sends == 1, "and without its channel nothing is dispatched to one that sits idle");
        sessions[0].DesktopQueue = true;
        shown = list.Invoke(agent, new object[] { sessions[0] });
        Require((string)shown.GetType().GetProperty("transport").GetValue(shown, null) == Ways.App, "desktop queue uses native receipts");
        var stale = request();
        Require(((string)run(stale)["error"]).Contains("原对话已关闭") && conversation.Sends == 1, "cached desktop capability cannot dispatch without the current writer");
        sessions[0].DesktopQueue = false;
        stale["receipt"] = true;
        Require(((string)run(stale)["error"]).Contains("原对话已关闭") && conversation.Sends == 1, "same operation cannot fall through to a new turn after a route change");
        sessions[0].Tool = "claude"; sessions[0].Origin = "Claude 桌面版"; sessions[0].Wakes = true;
        shown = list.Invoke(agent, new object[] { sessions[0] });
        Require(true.Equals(shown.GetType().GetProperty("wake").GetValue(shown, null)) && ((string[])shown.GetType().GetProperty("reach").GetValue(shown, null)).Contains("say") && (string)shown.GetType().GetProperty("transport").GetValue(shown, null) == "", "Claude's desktop app is told where it sits idle, by Claude Code's own way");
        sessions[0].Tool = "codex"; sessions[0].Origin = "Codex 桌面版";
        // While the application works, its channel takes no message: what is said is left for the conversation
        // through its hooks, as for any conversation at work, whether the phone asked by the channel's name or not.
        // The listing says the way of each thing, and why for what cannot be done.
        var states = (Dictionary<string, CodexDesktopSessions.State>)Field(Field(agent, "NativeDesktop"), "states");
        states[Session] = new CodexDesktopSessions.State { Folder = root, Busy = true, Ready = false, Turn = "turn-9", At = DateTime.UtcNow };
        var heard = (Dictionary<string, Reach.Open>)Field(agent.Reach, "open");
        heard["codex " + Session.ToLowerInvariant()] = new Reach.Open { Tool = "codex", Session = Session, Status = "busy", Seen = DateTime.UtcNow };
        shown = list.Invoke(agent, new object[] { sessions[0] });
        var ways = (Dictionary<string, object>)shown.GetType().GetProperty("ways").GetValue(shown, null);
        var why = (Dictionary<string, string>)shown.GetType().GetProperty("why").GetValue(shown, null);
        Require((string)ways["say"] == "hook" && (string)ways["stop"] == "codex-desktop" && (string)ways["end"] == "" && !why.ContainsKey("say") && !why.ContainsKey("stop") && why["end"].Length > 0 && (string)shown.GetType().GetProperty("transport").GetValue(shown, null) == "codex-desktop",
            "at work: said through its hooks, stopped by the application's channel: " + Json.Serialize(ways) + Json.Serialize(why));
        first["text"] = "test"; first["receipt"] = false;
        run(first);
        Require(agent.Reach.Outbox.Of("codex", Session).Length == 0 && conversation.Sends == 1, "retry of an accepted native send must not enqueue again when busy");
        Dictionary<string, object> switched = null;
        foreach (bool named in new[] { true, false }) {
            var left = request(); if (!named) left.Remove("transport");
            var answer = Object(run(left)["result"]);
            Require((string)answer["status"] == "accepted" && true.Equals(answer["sent"]) && false.Equals(answer["now"]) && (string)answer["way"] == "hook" && conversation.Sends == 1, "left for it through its hooks, the channel not asked: " + Json.Serialize(answer));
            // (each is an item of its own under its operation's number, waiting for the conversation)
            Require(agent.Reach.Outbox.Find((string)left["id"]) != null && agent.Reach.Outbox.Find((string)left["id"]).State == Outbox.Queued && (string)answer["message"] == (string)left["id"], "it waits under its number");
            if (named) {
                switched = left;
                left["receipt"] = true;
                Require((string)Object(run(left)["result"])["status"] == "accepted", "fallback receipt must be queryable while busy");
            }
        }
        states[Session].Busy = false; states[Session].Ready = true; states[Session].Turn = ""; heard.Clear();
        shown = list.Invoke(agent, new object[] { sessions[0] });
        Require((string)((Dictionary<string, object>)shown.GetType().GetProperty("ways").GetValue(shown, null))["say"] == "codex-desktop", "ready again: by the application's channel");
        var unnamed = request(); unnamed.Remove("transport");
        Require(((string)run(unnamed)["error"]).Contains("再发一次") && conversation.Sends == 1, "the channel is only used where it was asked for by name, with a receipt");
        switched["receipt"] = false;
        Require((string)Object(run(switched)["result"])["way"] == "hook" && conversation.Sends == 1, "retry after becoming idle must replay the hook receipt, never send again");
        states.Clear();
        typeof(TerminalAgent).GetField("Desktop", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(agent, new DesktopOperations(root));
        switched["receipt"] = true;
        Require((string)Object(run(switched)["result"])["way"] == "hook" && conversation.Sends == 1, "fallback receipt survives restart and channel loss");
        // A desktop conversation found in a folder that is not a phone project keeps its own verified folder as
        // the control boundary. It must not become controllable by supplying a different phone path.
        sessions[0].Dir = ""; sessions[0].Folder = root; sessions[0].ControlFolder = root;
        prefs["RemoteDirs"] = new string[0]; save();
        var outside = request(); outside["dir"] = ""; outside["transport"] = "codex-desktop";
        Require((string)Object(run(outside)["result"])["status"] == "accepted" && conversation.Sends == 2, "native control works outside a project");
        var wrongFolder = request(); wrongFolder["dir"] = "other"; wrongFolder["transport"] = "codex-desktop";
        Require(((string)run(wrongFolder)["error"]).Length > 0 && conversation.Sends == 2, "outside conversation cannot be redirected by a phone path");
        states[Session] = new CodexDesktopSessions.State { Folder = root, Ready = true, At = DateTime.UtcNow };
        shown = list.Invoke(agent, new object[] { sessions[0] });
        Require((string)((Dictionary<string, object>)shown.GetType().GetProperty("ways").GetValue(shown, null))["say"] == Ways.App, "outside session advertises the native send route");
        var outsideStop = request(); outsideStop["dir"] = ""; outsideStop["action"] = "session_stop"; outsideStop["turn"] = "turn-1"; outsideStop.Remove("text");
        Require((string)Object(run(outsideStop)["result"])["status"] == "confirmed" && conversation.Stops == 2, "outside native stop retains the application");
        conversation.Folder = root + "-other";
        outside["id"] = Guid.NewGuid().ToString("N");
        Require(((string)run(outside)["error"]).Length > 0 && conversation.Sends == 2, "outside native snapshot must still match the discovered folder");
        conversation.Folder = root;
        sessions[0].Folder = sessions[0].ControlFolder = Path.Combine(root, "missing");
        outside["id"] = Guid.NewGuid().ToString("N");
        Require(((string)run(outside)["error"]).Length > 0 && conversation.Sends == 2, "a deleted outside folder cannot authorize dispatch");
        sessions[0].Folder = sessions[0].ControlFolder = root;
        sessions[0].Tool = "claude"; sessions[0].Origin = Ways.ClaudeDesktop;
        heard["claude " + Session] = new Reach.Open { Tool = "claude", Session = Session, Status = "busy", Steps = true, Seen = DateTime.UtcNow };
        var outsideClaude = request(); outsideClaude["dir"] = ""; outsideClaude["tool"] = "claude"; outsideClaude.Remove("transport");
        Require((string)Object(run(outsideClaude)["result"])["way"] == Ways.Hook && agent.Reach.Outbox.Find((string)outsideClaude["id"]) != null, "outside Claude receives messages through its own hook");
        outsideClaude["id"] = Guid.NewGuid().ToString("N"); outsideClaude["action"] = "session_stop"; outsideClaude.Remove("text");
        Require((string)Object(run(outsideClaude)["result"])["transport"] == Ways.Hook, "outside Claude stops through its own hook");
        // Waking an idle conversation is not blocked by 4 unrelated in-flight async operations.
        heard.Clear();
        sessions[0].Wakes = true;
        var inflight = (HashSet<string>)Field(agent, "relaying");
        var placeholders = new[] { "0000000000000001", "0000000000000002", "0000000000000003", "0000000000000004" };
        foreach (string p in placeholders) inflight.Add(p);
        try {
            var wakeOp = request(); wakeOp["dir"] = ""; wakeOp["tool"] = "claude"; wakeOp.Remove("transport");
            string wakeErr = (string)run(wakeOp)["error"];
            Require(!wakeErr.Contains("其它操作"), "idle wake send must not hit the 4-op throttle: " + wakeErr);
        } finally { foreach (string p in placeholders) inflight.Remove(p); }
        // CodexDesktopSessions pushes Changed only when a probed state actually changes.
        int notifications = 0; var changedEvent = new ManualResetEventSlim();
        var probe = new CodexDesktopSessions(() => new Conversation { Folder = root });
        probe.Changed += () => { Interlocked.Increment(ref notifications); changedEvent.Set(); };
        probe.Refresh(new[] { Session });
        Require(changedEvent.Wait(2000) && notifications == 1 && probe.Get(Session) != null, "initial native probe fires Changed");
        changedEvent.Reset();
        probe.Refresh(new[] { Session });
        Require(!changedEvent.Wait(200) && notifications == 1, "unchanged native probe does not spam Changed");
        changedEvent.Reset();
        probe.Refresh(new string[0]);
        Require(changedEvent.Wait(2000) && notifications == 2 && probe.Get(Session) == null, "removed desktop session fires Changed");
        Console.WriteLine("native agent: async dispatch, receipt identity, project/cwd checks and permission revocation passed");
    }
    sealed class Peer : Stream {
        readonly Queue<byte> received = new Queue<byte>();
        public readonly List<Dictionary<string, object>> Sent = new List<Dictionary<string, object>>();
        public bool Busy, Asking, WrongOwner, WrongThread, WrongVersion, NativeError, Disconnect, BadReceipt, Stall;
        public int InvalidLength;
        public bool Closed;
        public void Frame(object value) { byte[] body = Encoding.UTF8.GetBytes(Json.Serialize(value)); foreach (byte b in BitConverter.GetBytes(body.Length).Concat(body)) received.Enqueue(b); }
        public override void Write(byte[] buffer, int offset, int count) {
            int size = BitConverter.ToInt32(buffer, offset);
            Require(count == size + 4, "single complete outgoing frame");
            var request = Json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(buffer, offset + 4, size)); Sent.Add(request);
            if (Stall) return;
            if (InvalidLength != 0) { foreach (byte b in BitConverter.GetBytes(InvalidLength)) received.Enqueue(b); return; }
            string method = request.ContainsKey("method") ? (string)request["method"] : "";
            if (method == "thread-stream-following-changed") {
                Frame(new { type = "client-discovery-request", requestId = "discovery" });
                Frame(new { type = "broadcast", method = "thread-stream-state-changed", version = WrongVersion ? 12 : 11, sourceClientId = WrongOwner ? "wrong" : "owner", @params = new {
                    conversationId = Session, hostId = "local", change = new { type = "snapshot", revision = 1, conversationState = new {
                        id = WrongThread ? "other" : Session, hostId = "local", cwd = @"E:\中文项目", resumeState = "resumed",
                        threadRuntimeStatus = new { type = Busy ? "active" : "idle", activeFlags = new string[0] },
                        requests = Asking ? new object[] { new { id = "r1", method = "item/commandExecution/requestApproval" } } : new object[0],
                        turnHistory = new { kind = "canonical", history = new { turns = new[] { new { turnId = "turn-1", status = Busy ? "inProgress" : "completed" } } } }
                    } }
                } }); return;
            }
            if ((string)request["type"] != "request") return;
            bool mutation = method == "thread-follower-start-turn" || method == "thread-follower-steer-turn" || method == "thread-follower-interrupt-turn";
            if (mutation && Disconnect) return;
            object result = method == "initialize" ? (object)new { clientId = "client" } : method == "thread-owner-discovery" ? (object)new { supportsUntrustedAppInput = true } :
                method == "thread-follower-start-turn" ? (object)new { result = new { turn = new { id = BadReceipt ? "" : "turn-2" } } } :
                method == "thread-follower-steer-turn" ? (object)new { result = new { turnId = BadReceipt ? "" : "turn-1" } } : (object)new { ok = true, interruptedTurnId = BadReceipt ? "other" : "turn-1" };
            Frame(new { type = "response", requestId = "unrelated", method = "ignored" });
            Frame(new { type = "response", requestId = request["requestId"], method = method, handledByClientId = "owner", resultType = NativeError && mutation ? "error" : "success", result = result });
        }
        public override int Read(byte[] buffer, int offset, int count) {
            int take = Math.Min(Math.Min(count, 3), received.Count); // split both length headers and multibyte text
            for (int i = 0; i < take; i++) buffer[offset + i] = received.Dequeue(); return take;
        }
        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellation) {
            return Stall ? new TaskCompletionSource<int>().Task : Task.FromResult(Read(buffer, offset, count));
        }
        public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellation) { Write(buffer, offset, count); return Task.FromResult(0); }
        protected override void Dispose(bool disposing) { Closed = true; base.Dispose(disposing); }
        public override bool CanRead { get { return true; } } public override bool CanWrite { get { return true; } } public override bool CanSeek { get { return false; } }
        public override long Length { get { throw new NotSupportedException(); } } public override long Position { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public override void Flush() {} public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); } public override void SetLength(long length) { throw new NotSupportedException(); }
    }
    static void RouterIdentity() {
        const string installed = @"C:\Program Files\WindowsApps\OpenAI.Codex_26.1117.4957.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe";
        Require(CodexDesktopControl.IsSupportedExecutable("chatgpt", installed), "current router identity");
        Require(CodexDesktopControl.IsSupportedExecutable("ChatGPT", installed.Replace(@"C:\Program Files", "D:").Replace("26.1117.4957.0", "26.1007.2314.0")), "oldest supported router on a secondary drive");
        foreach (string invalid in new[] { installed.Replace("26.1117.4957.0", "26.1007.2313.9"),
            installed.Replace("26.1117.4957.0", "26.1117.4957.0.1"), installed.Replace("2p2nqsd0c76g0", "other"),
            installed.Replace("x64", "x86"), installed.Replace("ChatGPT.exe", "helper.exe"), installed.Replace("Program Files", "Temp") })
            Require(!CodexDesktopControl.IsSupportedExecutable("ChatGPT", invalid), "invalid router executable: " + invalid);
        Require(!CodexDesktopControl.IsSupportedExecutable("codex", installed), "wrong router process name");
        string current = installed.Replace("26.1117.4957.0", "26.1218.5643.0");
        Require(CodexDesktopAdapter.SupportsWake(current) && !CodexDesktopAdapter.SupportsWake(installed) &&
            !CodexDesktopAdapter.SupportsWake(current.Replace("ChatGPT.exe", "other.exe")), "only verified desktop packages with the wake link");
        Require(CodexDesktopAdapter.WakeLink(Session) == "codex://threads/wake/" + Session, "wake only this conversation");
        Fails<ArgumentException>(() => CodexDesktopAdapter.WakeLink(Session + "?prompt=bad"));
        string receipt = "Queued message 01a2b36e-9aa8-7013-9bc7-3d44295b26ec for thread " + Session + ".";
        Require(CodexQueue.Confirmed(receipt + "\r\n", Session) && !CodexQueue.Confirmed(receipt, Guid.NewGuid().ToString()) &&
            !CodexQueue.Confirmed("Queued message for thread " + Session + ".", Session), "only a queue receipt for this thread can trigger wake");

        string name = "remote-ai-router-check-" + Guid.NewGuid().ToString("N"), path = @"\\.\pipe\" + name;
        Require(CodexDesktopControl.PipeMissing(path), "missing router detected");
        using (var server = new NamedPipeServerStream(name))
        using (var client = new NamedPipeClientStream(".", name, PipeDirection.InOut)) {
            Require(!CodexDesktopControl.PipeMissing(path), "idle listener exists");
            client.Connect(1000);
            server.WaitForConnection();
            Require(!CodexDesktopControl.PipeMissing(path), "occupied listener is not missing");
        }
        Console.WriteLine("Codex router: package versions, process identity, absent and busy pipes passed");
    }
    public static void Run(string root) {
        RouterIdentity();
        var peer = new Peer();
        using (var control = new CodexDesktopControl(peer, 1000)) {
            var state = control.Inspect(Session); Require(CodexDesktopControl.Folder(state) == @"E:\中文项目" && CodexDesktopControl.Ready(state) && CodexDesktopControl.CompletionReady(state), "fragmented UTF8 snapshot");
            state["threadGoal"] = new Dictionary<string, object> { { "status", "active" } };
            Require(!CodexDesktopControl.CompletionReady(state), "idle between goal turns is not completion"); state.Remove("threadGoal");
            var result = control.Send(new string('a', 32), "中文消息"); Require((string)result["turn"] == "turn-2" && true.Equals(result["sent"]), "native turn receipt");
            var request = peer.Sent.Single(r => r.ContainsKey("method") && (string)r["method"] == "thread-follower-start-turn");
            Require((int)request["version"] == 2 && (string)request["targetClientId"] == "owner", "owner-targeted version");
            var start = Object(Object(request["params"])["turnStart"]);
            Require(true.Equals(Object(start["context"])["inheritThreadSettings"]), "inherit desktop settings");
            Require((string)Object(start["request"])["clientUserMessageId"] == new string('a', 32), "operation identity");
            Require(peer.Sent.Any(r => (string)r["type"] == "client-discovery-response"), "discovery must not stall other clients");
            Fails<InvalidOperationException>(() => control.Inspect(Session));
        }
        // At work it takes a message into the turn that runs (as the real app does); not while it asks something itself.
        peer = new Peer { Busy = true };
        using (var control = new CodexDesktopControl(peer, 1000)) {
            var state = control.Inspect(Session);
            Require(CodexDesktopControl.TakesAtWork(state) && !CodexDesktopControl.Ready(state), "at work, and takes a message");
            var steered = control.Send(new string('b', 32), "into the running turn");
            var carried = peer.Sent.Single(r => r.ContainsKey("targetClientId"));
            var given = (Dictionary<string, object>)carried["params"]; var restore = (Dictionary<string, object>)given["restoreMessage"];
            Require((string)steered["status"] == "accepted" && (string)steered["turn"] == "turn-1" && (string)carried["method"] == "thread-follower-steer-turn" && Convert.ToInt32(carried["version"]) == 1, "by the application's message for a turn in progress, into that turn");
            Require((string)restore["text"] == "into the running turn" && Json.Serialize(((Dictionary<string, object>)restore["context"])["workspaceRoots"]).Contains("中文项目") && (string)given["clientUserMessageId"] == new string('b', 32), "with the message as the application's own box would restore it: " + Json.Serialize(restore));
        }
        peer = new Peer { Busy = true, Asking = true };
        using (var control = new CodexDesktopControl(peer, 1000)) {
            var state = control.Inspect(Session); Require(CodexDesktopControl.ActiveTurn(state) == "turn-1" && !CodexDesktopControl.TakesAtWork(state), "active canonical turn; it asks, and takes no message meanwhile");
            state["threadGoal"] = new Dictionary<string, object> { { "status", "active" } };
            Require(CodexDesktopControl.ActiveTurn(state) == "", "do not advertise incomplete stop of active goal"); state.Remove("threadGoal");
            Fails<InvalidOperationException>(() => control.Send(new string('a', 32), "busy"));
            Fails<InvalidOperationException>(() => control.Interrupt("older-turn"));
            Require(!peer.Sent.Any(r => r.ContainsKey("targetClientId")), "busy send and stale stop never dispatched");
            Require((string)control.Interrupt("turn-1")["status"] == "confirmed", "stop only expected turn");
        }
        foreach (var broken in new[] { new Peer { WrongOwner = true }, new Peer { WrongThread = true }, new Peer { WrongVersion = true }, new Peer { InvalidLength = -1 } })
            using (var control = new CodexDesktopControl(broken, 1000)) Fails<IOException>(() => control.Inspect(Session));
        peer = new Peer { Stall = true };
        using (var control = new CodexDesktopControl(peer, 40)) Fails<TimeoutException>(() => control.Inspect(Session));
        Require(peer.Closed, "timeout closes stream");
        foreach (var broken in new[] { new Peer { NativeError = true }, new Peer { Disconnect = true }, new Peer { BadReceipt = true } }) {
            string id = Guid.NewGuid().ToString("N"); int called = 0;
            Func<Dictionary<string, object>> send = () => { called++; using (var control = new CodexDesktopControl(broken, 1000)) { control.Inspect(Session); return control.Send(id, "test"); } };
            var ledger = new DesktopOperations(root);
            var identity = new[] { "say", Session, "test" };
            Require((string)ledger.Run(id, identity, send)["status"] == "unknown", "ambiguous dispatch remains unknown");
            Require((string)new DesktopOperations(root).Run(id, identity, send)["status"] == "unknown" && called == 1, "restart cannot resend");
            Fails<InvalidOperationException>(() => ledger.Run(id, new[] { "changed" }, send));
        }
        int calls = 0;
        var absent = new DesktopOperations(root).Run(Guid.NewGuid().ToString("N"), new[] { "query" }, () => { calls++; return null; }, true, true);
        Require((string)absent["status"] == "unknown" && calls == 0, "receipt query never executes absent operation");
        Console.WriteLine("Codex native control: framing, owner/version isolation, busy/stale turn, timeout, ambiguous receipts and restart replay passed");
        Agent(Path.Combine(root, "agent"));
    }
}
