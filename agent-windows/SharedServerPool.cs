using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Reusable stdio JSON-RPC server process supporting multiplexed sessions (Codex `app-server` and ACP servers).
/// Routes responses by unique wire request ID and routes server notifications/requests to registered session handlers.
public sealed class SharedRpcServer : IDisposable {
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
    readonly object gate = new object();
    readonly Process process;
    readonly Stream input;
    readonly bool useJsonRpcVersion;
    int nextId;
    internal int RequestHoldMs = 5000;      // how long a request waits for the conversation of its thread to register
    int activeLeases;
    bool disposed;
    bool draining;
    readonly Dictionary<int, Action<Dictionary<string, object>>> waiting = new Dictionary<int, Action<Dictionary<string, object>>>();
    readonly Dictionary<string, Action<Dictionary<string, object>>> routes = new Dictionary<string, Action<Dictionary<string, object>>>(StringComparer.Ordinal);
    readonly List<KeyValuePair<string, Dictionary<string, object>>> held = new List<KeyValuePair<string, Dictionary<string, object>>>();   // requests by session, until it is registered
    readonly List<Action<Dictionary<string, object>>> fallbackRoutes = new List<Action<Dictionary<string, object>>>();

    public string Key { get; private set; }
    public bool Closed { get; private set; }
    public bool Draining { get { lock (gate) return draining; } }
    public int ActiveLeases { get { lock (gate) return activeLeases; } }
    public int Pid { get { try { return process.Id; } catch { return 0; } } }
    public event Action<SharedRpcServer> Exited;

    public SharedRpcServer(string key, Process process, bool useJsonRpcVersion) {
        Key = key ?? "";
        this.process = process;
        this.useJsonRpcVersion = useJsonRpcVersion;
        input = process.StandardInput.BaseStream;
        Task.Run(() => ReadLoop());
        Task.Run(() => { try { string line; while ((line = process.StandardError.ReadLine()) != null) { } } catch { } });
    }

    public static SharedRpcServer Spawn(string key, string launcher, string args, string cwd, bool useJsonRpcVersion, IDictionary<string, string> extraEnv = null, IEnumerable<string> scrubEnv = null) {
        var info = new ProcessStartInfo {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            WorkingDirectory = cwd, StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
        };
        if (launcher.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase) || launcher.EndsWith(".bat", StringComparison.OrdinalIgnoreCase)) {
            info.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "cmd.exe");
            info.Arguments = "/d /s /c \"\"" + launcher + "\" " + args + "\"";
        } else { info.FileName = launcher; info.Arguments = args; }
        foreach (string k in new[] { "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT" }) info.EnvironmentVariables.Remove(k);
        if (scrubEnv != null) foreach (string k in scrubEnv) info.EnvironmentVariables.Remove(k);
        if (extraEnv != null) foreach (var pair in extraEnv) info.EnvironmentVariables[pair.Key] = pair.Value;
        try { if (Console.InputEncoding.GetPreamble().Length > 0) Console.InputEncoding = new UTF8Encoding(false); } catch (IOException) { }
        return new SharedRpcServer(key, Process.Start(info), useJsonRpcVersion);
    }

    internal int Retain() { lock (gate) return ++activeLeases; }
    internal int Release() { lock (gate) return activeLeases > 0 ? --activeLeases : 0; }
    internal void MarkDraining() { lock (gate) draining = true; }

    public void RegisterSession(string sessionId, Action<Dictionary<string, object>> handler) {
        if (String.IsNullOrEmpty(sessionId) || handler == null) return;
        lock (gate) routes[sessionId] = handler;
        DeliverHeld(sessionId, handler);
    }
    /// Takes a session's messages only where nobody has them yet: for one that may be open on its own (a subagent's).
    public bool TryRegisterSession(string sessionId, Action<Dictionary<string, object>> handler) {
        if (String.IsNullOrEmpty(sessionId) || handler == null) return false;
        lock (gate) {
            Action<Dictionary<string, object>> owner;
            if (routes.TryGetValue(sessionId, out owner)) return owner == handler;
            routes[sessionId] = handler;
        }
        DeliverHeld(sessionId, handler);
        return true;
    }
    /// Gives a session up, where it is still this handler's: another may have taken it over since.
    public void UnregisterSession(string sessionId, Action<Dictionary<string, object>> handler) {
        if (String.IsNullOrEmpty(sessionId)) return;
        lock (gate) {
            Action<Dictionary<string, object>> owner;
            if (routes.TryGetValue(sessionId, out owner) && owner == handler) routes.Remove(sessionId);
        }
    }
    /// A request for a session nobody has registered yet (a subagent may ask before its parent's thread names it): kept
    /// for a while and given to its owner alone, else refused, so that the tool does not wait for ever. Under the gate.
    void Hold(string sessionId, Dictionary<string, object> request) {
        var entry = new KeyValuePair<string, Dictionary<string, object>>(sessionId, request);
        held.Add(entry);
        Task.Delay(RequestHoldMs).ContinueWith(_ => {
            lock (gate) if (held.RemoveAll(one => one.Value == request) == 0) return;
            try { RespondError(request["id"], "没有对话处理这个请求"); } catch (IOException) { } catch (ObjectDisposedException) { }
        });
    }
    void DeliverHeld(string sessionId, Action<Dictionary<string, object>> handler) {
        List<Dictionary<string, object>> mine;
        lock (gate) {
            mine = held.Where(one => one.Key == sessionId).Select(one => one.Value).ToList();
            held.RemoveAll(one => one.Key == sessionId);
        }
        foreach (var request in mine) try { handler(request); } catch { }
    }
    public void AddFallbackListener(Action<Dictionary<string, object>> handler) {
        if (handler == null) return;
        lock (gate) fallbackRoutes.Add(handler);
    }
    public void RemoveFallbackListener(Action<Dictionary<string, object>> handler) {
        if (handler == null) return;
        lock (gate) fallbackRoutes.Remove(handler);
    }

    public void Call(string method, object parameters, Action<Dictionary<string, object>> callback) {
        int id;
        lock (gate) {
            if (Closed || disposed) throw new IOException("共享服务已退出");
            id = ++nextId;
            if (callback != null) waiting[id] = callback;
        }
        var msg = new Dictionary<string, object> { { "id", id }, { "method", method }, { "params", parameters } };
        if (useJsonRpcVersion) msg["jsonrpc"] = "2.0";
        try { SendRaw(msg); }
        catch { lock (gate) waiting.Remove(id); throw; }
    }

    public void Notify(string method, object parameters) {
        var msg = new Dictionary<string, object> { { "method", method }, { "params", parameters } };
        if (useJsonRpcVersion) msg["jsonrpc"] = "2.0";
        SendRaw(msg);
    }

    public void RespondResult(object id, object result) {
        var msg = new Dictionary<string, object> { { "id", id }, { "result", result } };
        if (useJsonRpcVersion) msg["jsonrpc"] = "2.0";
        SendRaw(msg);
    }

    void RespondError(object id, string why) {
        var msg = new Dictionary<string, object> { { "id", id }, { "error", new Dictionary<string, object> { { "code", -32601 }, { "message", why } } } };
        if (useJsonRpcVersion) msg["jsonrpc"] = "2.0";
        SendRaw(msg);
    }

    void SendRaw(object message) {
        byte[] bytes = new UTF8Encoding(false).GetBytes(json.Serialize(message) + "\n");
        lock (input) {
            if (Closed || disposed) throw new IOException("共享服务已退出");
            input.Write(bytes, 0, bytes.Length);
            input.Flush();
        }
    }

    void ReadLoop() {
        try {
            string line;
            while ((line = process.StandardOutput.ReadLine()) != null) {
                if (!line.StartsWith("{", StringComparison.Ordinal)) continue;
                Dictionary<string, object> msg;
                try { msg = json.Deserialize<Dictionary<string, object>>(line); } catch { continue; }
                if (msg != null) Dispatch(msg);
            }
        } catch (IOException) { } catch (ObjectDisposedException) { }
        finally {
            List<Action<Dictionary<string, object>>> dropped;
            lock (gate) {
                Closed = true;
                dropped = waiting.Values.ToList();
                waiting.Clear();
            }
            var errMsg = new Dictionary<string, object> { { "error", new Dictionary<string, object> { { "message", "共享服务已退出" } } } };
            foreach (var cb in dropped) try { cb(errMsg); } catch { }
            var exited = Exited;
            if (exited != null) try { exited(this); } catch { }
        }
    }

    void Dispatch(Dictionary<string, object> msg) {
        object idObj, methodObj;
        bool hasId = msg.TryGetValue("id", out idObj) && idObj != null;
        string method = msg.TryGetValue("method", out methodObj) ? Convert.ToString(methodObj ?? "") : "";
        if (hasId && method.Length == 0) {
            int reqId;
            Action<Dictionary<string, object>> cb = null;
            if (Int32.TryParse(Convert.ToString(idObj), out reqId)) {
                lock (gate) {
                    if (waiting.TryGetValue(reqId, out cb)) waiting.Remove(reqId);
                }
            }
            if (cb != null) try { cb(msg); } catch { }
            return;
        }
        string targetSession = ExtractSessionId(msg);
        Action<Dictionary<string, object>> target = null;
        Action<Dictionary<string, object>>[] fallbacks = null;
        lock (gate) {
            if (targetSession.Length > 0) routes.TryGetValue(targetSession, out target);
            // a request that names its session is for that session alone; conversations still opening only hear the rest
            if (target == null && hasId && targetSession.Length > 0) { Hold(targetSession, msg); return; }
            if (target == null && targetSession.Length > 0 && method == "serverRequest/resolved") {
                var p = msg["params"] as Dictionary<string, object>;
                object settled;
                if (p != null && p.TryGetValue("requestId", out settled)) held.RemoveAll(one => one.Key == targetSession && Convert.ToString(one.Value["id"]) == Convert.ToString(settled));
            }
            if (target == null && fallbackRoutes.Count > 0) fallbacks = fallbackRoutes.ToArray();
        }
        if (target != null) { try { target(msg); } catch { } return; }
        if (fallbacks != null) foreach (var listener in fallbacks) try { listener(msg); } catch { }
    }

    static string ExtractSessionId(Dictionary<string, object> msg) {
        object pObj;
        var p = msg.TryGetValue("params", out pObj) ? pObj as Dictionary<string, object> : null;
        if (p == null) return "";
        object v;
        if (p.TryGetValue("sessionId", out v) && v is string && ((string)v).Length > 0) return (string)v;
        if (p.TryGetValue("threadId", out v) && v is string && ((string)v).Length > 0) return (string)v;
        if (p.TryGetValue("conversationId", out v) && v is string && ((string)v).Length > 0) return (string)v;     // (Codex's older approvals)
        return "";
    }

    public void Dispose() {
        bool kill = false;
        lock (gate) {
            if (disposed) return;
            disposed = true;
            Closed = true;
            try { kill = process != null && !process.HasExited; } catch { }
        }
        if (kill) try { ProcessText.KillProcessTree(process.Id, 5000); } catch { }
    }
}

/// Deterministic launch-key pool of SharedRpcServer instances with reference-counted leases,
/// configurable idle eviction and graceful retirement (multi-instance, no global state).
public sealed class SharedServerPool : IDisposable {
    public sealed class Lease : IDisposable {
        readonly SharedServerPool pool;
        int released;
        public SharedRpcServer Server { get; private set; }
        internal Lease(SharedServerPool pool, SharedRpcServer server) { this.pool = pool; Server = server; }
        public void Dispose() {
            if (Interlocked.Exchange(ref released, 1) == 0) pool.Release(Server);
        }
    }

    readonly object gate = new object();
    readonly Dictionary<string, SharedRpcServer> servers = new Dictionary<string, SharedRpcServer>(StringComparer.Ordinal);
    readonly Dictionary<string, Timer> idleTimers = new Dictionary<string, Timer>(StringComparer.Ordinal);
    readonly int idleTimeoutMs;
    bool disposed;

    public SharedServerPool(int idleTimeoutMs = 60000) {
        this.idleTimeoutMs = Math.Max(50, idleTimeoutMs);
    }

    public int Count { get { lock (gate) return servers.Count; } }

    public static string MakeKey(string tool, string launcher, string args, string envStamp = "") {
        return (tool ?? "") + "\0" + (launcher ?? "").ToLowerInvariant() + "\0" + (args ?? "") + "\0" + (envStamp ?? "");
    }

    public Lease Acquire(string key, Func<SharedRpcServer> factory) {
        if (String.IsNullOrEmpty(key) || factory == null) throw new ArgumentException("共享服务参数无效");
        lock (gate) {
            if (disposed) throw new ObjectDisposedException("SharedServerPool");
            SharedRpcServer existing;
            if (servers.TryGetValue(key, out existing) && !existing.Closed && !existing.Draining) {
                CancelIdleTimerLocked(key);
                existing.Retain();
                return new Lease(this, existing);
            }
            var created = factory();
            created.Exited += OnServerExited;
            created.Retain();
            servers[key] = created;
            return new Lease(this, created);
        }
    }

    void Release(SharedRpcServer server) {
        if (server == null) return;
        bool disposeNow = false;
        lock (gate) {
            int remaining = server.Release();
            if (remaining > 0) return;
            if (disposed || server.Draining || server.Closed) {
                SharedRpcServer current;
                if (servers.TryGetValue(server.Key, out current) && current == server) {
                    servers.Remove(server.Key);
                    CancelIdleTimerLocked(server.Key);
                }
                disposeNow = true;
            } else {
                ScheduleIdleEvictionLocked(server);
            }
        }
        if (disposeNow) server.Dispose();
    }

    void ScheduleIdleEvictionLocked(SharedRpcServer server) {
        CancelIdleTimerLocked(server.Key);
        string key = server.Key;
        idleTimers[key] = new Timer(_ => {
            SharedRpcServer toDispose = null;
            lock (gate) {
                SharedRpcServer current;
                if (servers.TryGetValue(key, out current) && current == server && current.ActiveLeases == 0) {
                    servers.Remove(key);
                    CancelIdleTimerLocked(key);
                    toDispose = current;
                }
            }
            if (toDispose != null) toDispose.Dispose();
        }, null, idleTimeoutMs, Timeout.Infinite);
    }

    void CancelIdleTimerLocked(string key) {
        Timer timer;
        if (idleTimers.TryGetValue(key, out timer)) {
            idleTimers.Remove(key);
            try { timer.Dispose(); } catch { }
        }
    }

    void OnServerExited(SharedRpcServer server) {
        lock (gate) {
            SharedRpcServer current;
            if (servers.TryGetValue(server.Key, out current) && current == server) {
                servers.Remove(server.Key);
                CancelIdleTimerLocked(server.Key);
            }
        }
    }

    /// Gracefully retires matching servers: idle ones stop immediately, active ones stop as soon as their last lease releases.
    public void Retire(Func<string, bool> match) {
        var immediate = new List<SharedRpcServer>();
        lock (gate) {
            foreach (var pair in servers.ToArray()) {
                if (match != null && !match(pair.Key)) continue;
                pair.Value.MarkDraining();
                if (pair.Value.ActiveLeases == 0) {
                    servers.Remove(pair.Key);
                    CancelIdleTimerLocked(pair.Key);
                    immediate.Add(pair.Value);
                }
            }
        }
        foreach (var s in immediate) s.Dispose();
    }

    public void Dispose() {
        List<SharedRpcServer> all;
        lock (gate) {
            if (disposed) return;
            disposed = true;
            all = servers.Values.ToList();
            servers.Clear();
            foreach (var t in idleTimers.Values) try { t.Dispose(); } catch { }
            idleTimers.Clear();
        }
        foreach (var s in all) s.Dispose();
    }
}
}
