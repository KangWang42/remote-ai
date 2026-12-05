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
/// Isolated read-only SQLite query runner for third-party tool databases (OpenCode, Cursor, etc.).
/// Runs each query in a short-lived external subprocess with a strict deadline, in-flight deduplication and a
/// consecutive-failure circuit breaker so foreign SQLite WAL rebuilds never stall the main agent loop.
public sealed class ForeignSqlite {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    readonly object gate = new object();
    readonly Dictionary<string, Task<List<Dictionary<string, object>>>> inFlight = new Dictionary<string, Task<List<Dictionary<string, object>>>>(StringComparer.Ordinal);
    readonly Dictionary<string, int> failures = new Dictionary<string, int>(StringComparer.Ordinal);
    readonly Dictionary<string, DateTime> circuitUntil = new Dictionary<string, DateTime>(StringComparer.Ordinal);
    readonly Func<string, string, int, string> runner;
    readonly int maxConsecutiveFailures;
    readonly TimeSpan cooldown;

    public ForeignSqlite(Func<string, string, int, string> runner = null, int maxConsecutiveFailures = 2, int cooldownSeconds = 60) {
        this.runner = runner ?? RunReadOnlySubprocess;
        this.maxConsecutiveFailures = Math.Max(1, maxConsecutiveFailures);
        this.cooldown = TimeSpan.FromSeconds(Math.Max(5, cooldownSeconds));
    }

    /// Executes a read-only SQL query against `dbPath` with strict timeout and in-flight deduplication.
    /// Returns an empty list when the database is missing, timed out, or circuit-broken (never blocks main thread).
    public List<Dictionary<string, object>> Query(string dbPath, string sql, int timeoutMs = 4000) {
        if (String.IsNullOrWhiteSpace(dbPath) || String.IsNullOrWhiteSpace(sql) || !File.Exists(dbPath))
            return new List<Dictionary<string, object>>();

        string key = dbPath.ToLowerInvariant() + "\0" + sql;
        Task<List<Dictionary<string, object>>> task;
        lock (gate) {
            DateTime until;
            if (circuitUntil.TryGetValue(dbPath, out until) && DateTime.UtcNow < until)
                return new List<Dictionary<string, object>>();
            if (!inFlight.TryGetValue(key, out task)) {
                task = Task.Run(() => ExecuteOnce(dbPath, sql, timeoutMs));
                inFlight[key] = task;
                task.ContinueWith(_ => { lock (gate) inFlight.Remove(key); });
            }
        }
        try {
            return task.Wait(timeoutMs + 500) ? task.Result : new List<Dictionary<string, object>>();
        } catch (AggregateException) {
            return new List<Dictionary<string, object>>();
        }
    }

    List<Dictionary<string, object>> ExecuteOnce(string dbPath, string sql, int timeoutMs) {
        try {
            string raw = runner(dbPath, sql, timeoutMs);
            if (raw == null) { RecordFailure(dbPath); return new List<Dictionary<string, object>>(); }
            RecordSuccess(dbPath);
            if (String.IsNullOrWhiteSpace(raw)) return new List<Dictionary<string, object>>();
            var parsed = Json.DeserializeObject(raw) as object[];
            if (parsed == null) return new List<Dictionary<string, object>>();
            return parsed.OfType<Dictionary<string, object>>().ToList();
        } catch (Exception) {
            RecordFailure(dbPath);
            return new List<Dictionary<string, object>>();
        }
    }

    void RecordFailure(string dbPath) {
        lock (gate) {
            int n; failures.TryGetValue(dbPath, out n);
            n++;
            failures[dbPath] = n;
            if (n >= maxConsecutiveFailures) {
                circuitUntil[dbPath] = DateTime.UtcNow.Add(cooldown);
                failures[dbPath] = 0;
            }
        }
    }

    void RecordSuccess(string dbPath) {
        lock (gate) { failures.Remove(dbPath); circuitUntil.Remove(dbPath); }
    }

    /// Runs `python` (bundled or on PATH) in isolated read-only URI mode (`mode=ro`) with `immutable=0` and
    /// `busy_timeout`, returning JSON rows or null on error/timeout.
    static string RunReadOnlySubprocess(string dbPath, string sql, int timeoutMs) {
        string py = FindPython();
        if (py == null) return null;
        string script = "import json,sqlite3,sys; "
            + "p=sys.argv[1].replace('\\\\','/'); "
            + "c=sqlite3.connect('file:'+p+'?mode=ro',uri=True,timeout=2); "
            + "c.row_factory=sqlite3.Row; "
            + "rows=[dict(r) for r in c.execute(sys.argv[2]).fetchall()]; "
            + "c.close(); print(json.dumps(rows))";
        var info = new ProcessStartInfo {
            FileName = py,
            Arguments = "-c " + Quote(script) + " " + Quote(dbPath) + " " + Quote(sql),
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
        };
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        using (var proc = Process.Start(info)) {
            try {
                var stdout = proc.StandardOutput.ReadToEndAsync();
                proc.ErrorDataReceived += (s, e) => { };
                proc.BeginErrorReadLine();
                if (!proc.WaitForExit(Math.Max(500, timeoutMs)) || proc.ExitCode != 0 || !stdout.Wait(1000)) return null;
                return stdout.Result;
            } finally {
                if (!proc.HasExited) try { proc.Kill(); } catch (InvalidOperationException) { }
            }
        }
    }

    static string FindPython() {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string bundled = Path.Combine(baseDir, "python", "python.exe");
        if (File.Exists(bundled)) return bundled;
        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in pathEnv.Split(Path.PathSeparator)) {
            if (String.IsNullOrWhiteSpace(dir)) continue;
            string candidate = Path.Combine(dir.Trim(), "python.exe");
            if (File.Exists(candidate)) return candidate;
        }
        return null;
    }

    static string Quote(string arg) { return "\"" + (arg ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"") + "\""; }
}
}
