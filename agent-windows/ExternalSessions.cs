using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Verified process ownership for an external CLI conversation (Qoder, OpenCode, Pi, Copilot, Gemini, Cursor, Cline, Kiro).
public sealed class ExternalOwner : LockOwner {
    public bool MultipleOwners;
    public string Status = "";
    public string Dir = "";
    public string Name = "";
}

/// A discovered conversation from a third-party CLI tool's storage or live process table.
public sealed class ExternalSession {
    public string Id = "";
    public string Tool = "";
    public string Folder = "";
    public string Title = "";
    public bool Named;
    public long Updated;
    public DateTime Created = DateTime.UtcNow;
    public string TranscriptPath = "";
    public string Same = "";
    public ExternalOwner Owner = new ExternalOwner { Known = true, Host = "", Reason = "" };
}

/// Custom storage root overrides for deterministic testing (all null in production).
public sealed class ExternalRoots {
    public string QoderHome;
    public string OpenCodeDb;
    public string PiSessionsDir;
    public string CopilotSessionsDir;
    public string GeminiTmpDir;
    public string ClineSessionsDir;
    public string KiroSessionsDir;
    public string CursorProjectsDir;
}

internal sealed class ProcessCommands {
    const int MaxFilteredPids = 200;
    readonly Dictionary<int, Tuple<long, string>> commands = new Dictionary<int, Tuple<long, string>>();
    readonly Func<int[], Dictionary<int, string>> query;
    readonly Func<int, long> startedUtc;
    internal ProcessCommands(Func<int[], Dictionary<int, string>> query = null, Func<int, long> startedUtc = null) {
        this.query = query ?? Query;
        this.startedUtc = startedUtc ?? ProcessSnapshot.StartedUtc;
    }
    static Dictionary<int, string> Query(int[] pids) {
        var result = new Dictionary<int, string>();
        var requested = new HashSet<int>(pids);
        string sql = "SELECT ProcessId, CommandLine FROM Win32_Process";
        // Long OR chains can exceed the WMI query quota.
        if (requested.Count <= MaxFilteredPids)
            sql += " WHERE " + String.Join(" OR ", requested.Select(pid => "ProcessId=" + pid));
        using (var search = new ManagementObjectSearcher(sql))
        using (var rows = search.Get()) foreach (ManagementObject row in rows) using (row) {
            try {
                int pid = Convert.ToInt32(row["ProcessId"]);
                if (requested.Contains(pid)) result[pid] = Convert.ToString(row["CommandLine"]);
            }
            catch (ManagementException) { }
            catch (UnauthorizedAccessException) { }
            catch (System.Runtime.InteropServices.COMException) { }
        }
        return result;
    }
    internal string Read(int pid, long started) {
        var entry = new ProcessSnapshot.Entry { Pid = pid, Started = started };
        Read(new[] { entry });
        return entry.CommandLine;
    }
    internal void Read(IList<ProcessSnapshot.Entry> entries) {
        var missing = new List<ProcessSnapshot.Entry>();
        lock (commands) {
            foreach (var entry in entries) {
                entry.CommandLine = "";
                if (entry.Started <= 0) continue;
                Tuple<long, string> saved;
                if (commands.TryGetValue(entry.Pid, out saved) && saved.Item1 == entry.Started)
                    entry.CommandLine = saved.Item2;
                else missing.Add(entry);
            }
        }
        if (missing.Count == 0) return;
        Dictionary<int, string> result;
        try { result = query(missing.Select(e => e.Pid).ToArray()); }
        catch (ManagementException) { return; }
        catch (UnauthorizedAccessException) { return; }
        catch (System.Runtime.InteropServices.COMException) { return; }
        foreach (var entry in missing) {
            string text;
            if (!result.TryGetValue(entry.Pid, out text)) continue;
            // The PID may have changed hands while WMI was reading the batch.
            if (startedUtc(entry.Pid) != entry.Started) continue;
            entry.CommandLine = text ?? "";
            lock (commands) commands[entry.Pid] = Tuple.Create(entry.Started, entry.CommandLine);
        }
    }
    internal void Retain(HashSet<int> live) {
        lock (commands) foreach (var pid in commands.Keys.Where(p => !live.Contains(p)).ToArray()) commands.Remove(pid);
    }
}

/// Immutable snapshot of relevant CLI processes captured once per scan or ownership check.
public sealed class ProcessSnapshot {
    public sealed class Entry {
        public int Pid;
        public int ParentPid;
        public string Name = "";
        public string CommandLine = "";
        public long Started;
    }

    static readonly HashSet<string> InterestingNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "opencode", "qoder", "qodercli", "pi", "copilot", "gemini", "cursor-agent", "agent", "cline", "kiro", "kiro-cli",
        "node", "bun", "deno"
    };

    readonly Entry[] entries;
    public IList<Entry> Entries { get { return entries; } }

    public ProcessSnapshot(IEnumerable<Entry> items) {
        entries = (items ?? new Entry[0]).ToArray();
    }

    public static ProcessSnapshot Capture() { return Capture(new ProcessCommands()); }
    internal static ProcessSnapshot Capture(ProcessCommands commands) {
        var list = new List<Entry>();
        SessionOrigin.Parents((pid, parent, file) => {
            string name = Path.GetFileNameWithoutExtension(file);
            if (InterestingNames.Contains(name)) list.Add(new Entry { Pid = pid, ParentPid = parent, Name = name });
        });
        commands.Retain(new HashSet<int>(list.Select(e => e.Pid)));
        foreach (var entry in list) ResolveStartedUtc(entry);
        commands.Read(list);
        return new ProcessSnapshot(list);
    }

    public static long ResolveStartedUtc(Entry entry) {
        if (entry == null) return 0;
        if (entry.Started <= 0) entry.Started = StartedUtc(entry.Pid);
        return entry.Started;
    }
    internal static long StartedUtc(int pid) {
        try {
            using (var proc = Process.GetProcessById(pid)) return proc.StartTime.ToUniversalTime().ToFileTimeUtc();
        } catch { return 0; }
    }
}

/// External session discovery, transcript reading (OpenCode SQLite), verified single-owner inspection, and
/// double-checked process takeover for all non-Claude/Codex/Agy CLI tools.
/// Holds per-instance state (isolated ForeignSqlite client) with no mutable global state.
public sealed class ExternalSessions {
    // The agent filters worker records before counting ordinary conversations.
    internal int ProjectLimit = 15;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    static readonly Regex SharedServerRe = new Regex(
        @"(?:^|\s)(?:acp|app-server|mcp-server|serve|daemon|web|headless|server)(?:\s|$)|--acp\b|--mcp\b|--mode\s+rpc\b",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);
    static readonly Regex InUseLockRe = new Regex(@"\Ainuse\.(\d+)\.lock\z", RegexOptions.IgnoreCase | RegexOptions.Compiled);
    static readonly Regex OpenCodeAutoTitleRe = new Regex(@"\ANew session - \d{4}-\d{2}-\d{2}T", RegexOptions.Compiled);

    readonly ForeignSqlite sqlite;
    readonly ExternalRoots roots;
    readonly ProcessCommands commands = new ProcessCommands();

    public ExternalSessions(ForeignSqlite sqlite = null, ExternalRoots roots = null) {
        this.sqlite = sqlite ?? new ForeignSqlite();
        this.roots = roots ?? new ExternalRoots();
    }

    public static string NormalizeFolder(string path) {
        string clean = (path ?? "").Trim().Replace('/', '\\').TrimEnd('\\');
        return clean.Length == 2 && clean[1] == ':' ? clean + "\\" : clean;
    }

    static bool SameFolder(string a, string b) {
        return String.Equals(NormalizeFolder(a), NormalizeFolder(b), StringComparison.OrdinalIgnoreCase);
    }

    static long Milliseconds(DateTime utc) {
        return (long)(utc - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
    }

    static DateTime FromMilliseconds(long ms) {
        if (ms <= 0) return DateTime.UtcNow;
        try { return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddMilliseconds(ms); }
        catch { return DateTime.UtcNow; }
    }

    static string GetStr(IDictionary<string, object> d, string key) {
        object v;
        return d != null && d.TryGetValue(key, out v) && v != null ? Convert.ToString(v) : "";
    }

    static long GetLong(IDictionary<string, object> d, string key) {
        object v;
        if (d == null || !d.TryGetValue(key, out v) || v == null) return 0;
        long n;
        if (v is long) return (long)v;
        if (v is int) return (int)v;
        if (v is double) return (long)(double)v;
        return Int64.TryParse(Convert.ToString(v, CultureInfo.InvariantCulture), out n) ? n : 0;
    }

    public string QoderHome {
        get {
            if (!String.IsNullOrWhiteSpace(roots.QoderHome)) return roots.QoderHome;
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".qoder");
        }
    }

    public string OpenCodeDbPath {
        get {
            if (!String.IsNullOrWhiteSpace(roots.OpenCodeDb)) return roots.OpenCodeDb;
            string xdg = Environment.GetEnvironmentVariable("XDG_DATA_HOME");
            if (!String.IsNullOrWhiteSpace(xdg)) {
                string candidate = Path.Combine(xdg, "opencode", "opencode.db");
                if (File.Exists(candidate)) return candidate;
            }
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string primary = Path.Combine(home, ".local", "share", "opencode", "opencode.db");
            if (File.Exists(primary)) return primary;
            string local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "opencode", "opencode.db");
            return File.Exists(local) ? local : primary;
        }
    }

    public string PiSessionsDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.PiSessionsDir)) return roots.PiSessionsDir;
            string dir = Environment.GetEnvironmentVariable("PI_CODING_AGENT_DIR");
            if (String.IsNullOrWhiteSpace(dir)) dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".pi", "agent");
            return Path.Combine(dir, "sessions");
        }
    }

    public string CopilotSessionsDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.CopilotSessionsDir)) return roots.CopilotSessionsDir;
            string home = Environment.GetEnvironmentVariable("COPILOT_HOME");
            if (String.IsNullOrWhiteSpace(home)) home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".copilot");
            return Path.Combine(home, "session-state");
        }
    }

    public string GeminiTmpDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.GeminiTmpDir)) return roots.GeminiTmpDir;
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".gemini", "tmp");
        }
    }

    public string ClineSessionsDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.ClineSessionsDir)) return roots.ClineSessionsDir;
            string env = Environment.GetEnvironmentVariable("CLINE_SESSION_DATA_DIR");
            return !String.IsNullOrWhiteSpace(env) ? env : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".cline", "data", "sessions");
        }
    }

    public string KiroSessionsDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.KiroSessionsDir)) return roots.KiroSessionsDir;
            string env = Environment.GetEnvironmentVariable("KIRO_HOME");
            if (!String.IsNullOrWhiteSpace(env)) {
                string candidate = Path.Combine(env, "sessions");
                if (Directory.Exists(candidate)) return candidate;
            }
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".kiro", "sessions");
        }
    }

    public string CursorProjectsDir {
        get {
            if (!String.IsNullOrWhiteSpace(roots.CursorProjectsDir)) return roots.CursorProjectsDir;
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".cursor", "projects");
        }
    }

    public static string PiProjectSlug(string folder) {
        return "--" + Regex.Replace(Regex.Replace(folder ?? "", @"^[/\\]", ""), @"[/\\:]", "-") + "--";
    }

    public static string GeminiPathHash(string folder) {
        string clean = NormalizeFolder(folder);
        using (var sha = SHA256.Create()) {
            byte[] bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(clean));
            var sb = new StringBuilder(bytes.Length * 2);
            foreach (byte b in bytes) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }
    }

    public static string GeminiTranscriptPath(string session, string root, string geminiTmpDir = null) {
        if (String.IsNullOrWhiteSpace(session)) return null;
        string tmp = String.IsNullOrWhiteSpace(geminiTmpDir)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".gemini", "tmp")
            : geminiTmpDir;
        if (!Directory.Exists(tmp)) return null;
        var candidateDirs = new List<string>();
        if (!String.IsNullOrWhiteSpace(root)) {
            string hash = GeminiPathHash(root);
            string exact = Path.Combine(tmp, hash, "chats");
            if (Directory.Exists(exact)) candidateDirs.Add(exact);
            string lowerHash = GeminiPathHash(NormalizeFolder(root).ToLowerInvariant());
            if (!String.Equals(lowerHash, hash, StringComparison.OrdinalIgnoreCase)) {
                string exactLower = Path.Combine(tmp, lowerHash, "chats");
                if (Directory.Exists(exactLower)) candidateDirs.Add(exactLower);
            }
        }
        try {
            foreach (string dir in Directory.GetDirectories(tmp)) {
                string chats = Path.Combine(dir, "chats");
                if (Directory.Exists(chats) && !candidateDirs.Contains(chats, StringComparer.OrdinalIgnoreCase)) candidateDirs.Add(chats);
            }
        } catch { }
        foreach (string chats in candidateDirs) {
            try {
                foreach (string file in Directory.GetFiles(chats, "session-*.json*")) {
                    if (Path.GetFileName(file).IndexOf(session, StringComparison.OrdinalIgnoreCase) >= 0) return file;
                    try {
                        string head = Transcripts.ReadPart(file, false, 4096);
                        if (String.Equals(Transcripts.JsonText(head, @"""sessionId"":", false), session, StringComparison.OrdinalIgnoreCase)) return file;
                    } catch { }
                }
            } catch { }
        }
        return null;
    }

    public static bool IsSharedServerCommand(string commandLine) {
        return !String.IsNullOrWhiteSpace(commandLine) && SharedServerRe.IsMatch(commandLine);
    }

    public static bool MatchesToolProcess(string tool, string processName, string commandLine) {
        string name = (processName ?? "").Trim();
        if (name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) name = name.Substring(0, name.Length - 4);
        string cmd = commandLine ?? "";
        bool scriptRuntime = name.Equals("node", StringComparison.OrdinalIgnoreCase)
            || name.Equals("bun", StringComparison.OrdinalIgnoreCase)
            || name.Equals("deno", StringComparison.OrdinalIgnoreCase);

        if (tool == "qoder") return name.Equals("qodercli", StringComparison.OrdinalIgnoreCase) || name.Equals("qoder", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])qoder(?:cli)?(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "opencode") return name.Equals("opencode", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])opencode(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "pi") return name.Equals("pi", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])(?:pi|pi-coding-agent)(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "copilot") return name.Equals("copilot", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])copilot(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "gemini") return name.Equals("gemini", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])gemini(?:-cli)?(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "cursor") return name.Equals("cursor-agent", StringComparison.OrdinalIgnoreCase) || name.Equals("agent", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])cursor-agent(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "cline") return name.Equals("cline", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])cline(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        if (tool == "kiro") return name.Equals("kiro-cli", StringComparison.OrdinalIgnoreCase) || name.Equals("kiro", StringComparison.OrdinalIgnoreCase)
            || (scriptRuntime && Regex.IsMatch(cmd, @"(?:^|[\s""'\\/])kiro(?:-cli)?(?:\.cmd|\.js|\.mjs|\b)", RegexOptions.IgnoreCase));
        return false;
    }

    static readonly Dictionary<string, string[]> SessionFlags = new Dictionary<string, string[]>(StringComparer.Ordinal) {
        { "opencode", new[] { "--session", "-s" } },
        { "qoder", new[] { "--resume", "--session-id" } },
        { "pi", new[] { "--session" } },
        { "copilot", new[] { "--resume" } },
        { "gemini", new[] { "--resume", "-r" } },
        { "cursor", new[] { "--resume" } },
        { "cline", new[] { "--id", "--task-id", "--resume" } },
        { "kiro", new[] { "--resume-id", "--resume" } }
    };

    /// Tokenizes a Windows command line respecting double and single quotes.
    public static List<string> SplitCommandLine(string commandLine) {
        var tokens = new List<string>();
        if (String.IsNullOrWhiteSpace(commandLine)) return tokens;
        var current = new StringBuilder();
        char quote = '\0';
        for (int i = 0; i < commandLine.Length; i++) {
            char ch = commandLine[i];
            if (quote != '\0') {
                if (ch == quote) { quote = '\0'; continue; }
                current.Append(ch);
            } else if (ch == '"' || ch == '\'') {
                quote = ch;
            } else if (Char.IsWhiteSpace(ch)) {
                if (current.Length > 0) { tokens.Add(current.ToString()); current.Clear(); }
            } else {
                current.Append(ch);
            }
        }
        if (current.Length > 0) tokens.Add(current.ToString());
        return tokens;
    }

    /// Extracts an explicit session ID passed on a CLI command line, or "" when none or invalid.
    public static string ExtractCommandSession(string tool, string commandLine) {
        string[] flags;
        if (String.IsNullOrEmpty(tool) || !SessionFlags.TryGetValue(tool, out flags)) return "";
        Tool kind = Tool.Of(tool);
        if (kind == null) return "";
        var tokens = SplitCommandLine(commandLine);
        for (int i = 1; i < tokens.Count; i++) {
            string tok = tokens[i];
            string value = "";
            foreach (string flag in flags) {
                if (tok.Equals(flag, StringComparison.OrdinalIgnoreCase)) {
                    if (i + 1 < tokens.Count && !tokens[i + 1].StartsWith("-", StringComparison.Ordinal)) value = tokens[i + 1];
                    break;
                }
                if (tok.StartsWith(flag + "=", StringComparison.OrdinalIgnoreCase)) {
                    value = tok.Substring(flag.Length + 1);
                    break;
                }
            }
            if (value.Length == 0) continue;
            // Pi may pass a full transcript path to --session; normalize to the embedded session ID or stem.
            if (tool == "pi" && (value.IndexOf('\\') >= 0 || value.IndexOf('/') >= 0 || value.EndsWith(".jsonl", StringComparison.OrdinalIgnoreCase))) {
                string stem = Path.GetFileNameWithoutExtension(value);
                int idx = stem.LastIndexOf('_');
                string candidate = idx >= 0 && idx + 1 < stem.Length ? stem.Substring(idx + 1) : stem;
                if (kind.ValidSession(candidate)) return candidate;
            }
            if (kind.ValidSession(value)) return value;
        }
        return "";
    }

    /// Collapses ancestor-descendant wrapper pairs (e.g. `node` shim -> native CLI) into one owner per process tree.
    static List<ProcessSnapshot.Entry> CollapseProcessTrees(List<ProcessSnapshot.Entry> matched, Dictionary<int, int> parents) {
        if (matched.Count <= 1) return matched;
        var byPid = new Dictionary<int, ProcessSnapshot.Entry>();
        foreach (var e in matched) byPid[e.Pid] = e;
        var parentsMap = parents ?? new Dictionary<int, int>();

        // If process A is an ancestor of another matched process B, keep the leaf B (preserving shared-server detection).
        var ancestors = new HashSet<int>();
        foreach (var e in matched) {
            int cur = e.Pid;
            var seen = new HashSet<int> { cur };
            for (int depth = 0; depth < 16; depth++) {
                int p = 0;
                if (!parentsMap.TryGetValue(cur, out p) || p <= 0) {
                    ProcessSnapshot.Entry known;
                    if (byPid.TryGetValue(cur, out known) && known.ParentPid > 0) p = known.ParentPid;
                }
                if (p <= 0 || !seen.Add(p)) break;
                if (byPid.ContainsKey(p)) ancestors.Add(p);
                cur = p;
            }
        }
        var leaves = matched.Where(e => !ancestors.Contains(e.Pid)).ToList();
        return leaves.Count > 0 ? leaves : matched;
    }

    /// Inspects one Qoder session metadata JSON (`~/.qoder/sessions/*.json`), mirroring ClaudeSessions.Inspect.
    public static ExternalOwner InspectQoderRecord(string file, Dictionary<int, int> parents = null, Dictionary<string, object> preloaded = null) {
        var result = new ExternalOwner { Known = true, Reason = "无法核实 Qoder 会话，请先在原终端结束后重试" };
        try {
            var record = preloaded ?? Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(file, Encoding.UTF8));
            if (record == null) return result;
            int pid;
            if (!Int32.TryParse(GetStr(record, "pid"), out pid) || pid <= 0) return result;
            string sid = GetStr(record, "sessionId");
            if (!Tool.Qoder.ValidSession(sid)) return result;
            using (var process = Process.GetProcessById(pid)) {
                if (!MatchesToolProcess("qoder", process.ProcessName, "")) return result;
                long started = process.StartTime.ToUniversalTime().ToFileTimeUtc();
                long fingerprint;
                bool hasStamp = record.ContainsKey("procStart");
                bool exact = hasStamp && Int64.TryParse(GetStr(record, "procStart"), out fingerprint) && fingerprint == started;
                if (hasStamp && !exact) return result;
                if (!exact && File.GetCreationTimeUtc(file) < process.StartTime.ToUniversalTime()) return result;
                result.Pid = pid;
                result.Started = started;
                result.Live = true;
                result.Dir = NormalizeFolder(GetStr(record, "cwd"));
                result.Status = GetStr(record, "status");
                result.Name = GetStr(record, "name");
                var origin = SessionOrigin.Inspect(pid, parents);
                result.Origin = origin.Name;
                result.Host = origin.Remote ? "remote" : exact ? "cli" : "unknown";
                result.CanTakeover = exact && !origin.Remote;
                result.Reason = result.CanTakeover
                    ? "接管会结束原终端中的这段 Qoder 对话，再在手机恢复同一段历史"
                    : origin.Remote ? "此对话由其它远程终端管理，请先在原终端结束后再接管" : result.Reason;
            }
        } catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
        return result;
    }

    List<KeyValuePair<string, ExternalOwner>> LiveQoderRecords(string sessionFilter, Dictionary<int, int> parents) {
        var live = new List<KeyValuePair<string, ExternalOwner>>();
        string folder = Path.Combine(QoderHome, "sessions");
        if (!Directory.Exists(folder)) return live;
        try {
            foreach (string file in Directory.GetFiles(folder, "*.json")) {
                try {
                    string text = File.ReadAllText(file, Encoding.UTF8);
                    if (!String.IsNullOrEmpty(sessionFilter) && text.IndexOf(sessionFilter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    var rec = Json.Deserialize<Dictionary<string, object>>(text);
                    if (rec == null) continue;
                    string sid = GetStr(rec, "sessionId");
                    if (!String.IsNullOrEmpty(sessionFilter) && !String.Equals(sid, sessionFilter, StringComparison.OrdinalIgnoreCase)) continue;
                    var owner = InspectQoderRecord(file, parents, rec);
                    if (owner.Live) live.Add(new KeyValuePair<string, ExternalOwner>(sid, owner));
                } catch { }
            }
        } catch { }
        return live;
    }

    /// Checks Copilot's `inuse.<pid>.lock` file inside a session directory if present.
    ExternalOwner InspectCopilotLock(string sessionId, Dictionary<int, int> parents, ProcessSnapshot snapshot) {
        string dir = Path.Combine(CopilotSessionsDir, sessionId);
        if (!Directory.Exists(dir)) return null;
        string[] locks;
        try { locks = Directory.GetFiles(dir, "inuse.*.lock"); } catch { return null; }
        if (locks.Length == 0) return null;
        var liveEntries = new List<ProcessSnapshot.Entry>();
        foreach (string lockFile in locks) {
            Match m = InUseLockRe.Match(Path.GetFileName(lockFile));
            int pid;
            if (!m.Success || !Int32.TryParse(m.Groups[1].Value, out pid) || pid <= 0) continue;
            try {
                using (var proc = Process.GetProcessById(pid)) {
                    // Reject recycled PIDs started after the lock file was created.
                    if (proc.StartTime.ToUniversalTime() > File.GetCreationTimeUtc(lockFile).AddSeconds(2)) continue;
                    var snap = snapshot != null ? snapshot.Entries.FirstOrDefault(e => e.Pid == pid) : null;
                    string cmd = snap != null ? snap.CommandLine : "";
                    if (!MatchesToolProcess("copilot", proc.ProcessName, cmd)) continue;
                    liveEntries.Add(new ProcessSnapshot.Entry {
                        Pid = pid,
                        ParentPid = snap != null ? snap.ParentPid : 0,
                        Name = proc.ProcessName,
                        CommandLine = cmd,
                        Started = proc.StartTime.ToUniversalTime().ToFileTimeUtc()
                    });
                }
            } catch { }
        }
        if (liveEntries.Count == 0) return null;
        return EvaluateMatchedEntries("copilot", liveEntries, parents);
    }

    /// Verifies single-owner process status for `tool`/`sessionId` using session records, locks, and command-line flags.
    public ExternalOwner Inspect(string tool, string sessionId, string transcriptPath = null, Dictionary<int, int> parents = null, ProcessSnapshot snapshot = null) {
        string label = Tool.LabelOf(tool);
        Tool kind = Tool.Of(tool);
        if (kind == null || !kind.ValidSession(sessionId))
            return new ExternalOwner { Known = false, Reason = "会话编号无效" };

        var tree = parents ?? SessionOrigin.Parents();
        var snap = snapshot ?? ProcessSnapshot.Capture(commands);

        // 1. Qoder exact session record files (~/.qoder/sessions/*.json)
        if (tool == "qoder") {
            var qoderLive = LiveQoderRecords(sessionId, tree);
            if (qoderLive.Count > 1) {
                return new ExternalOwner {
                    Known = true, Live = true, MultipleOwners = true, Host = "unknown", CanTakeover = false,
                    Reason = "这段 Qoder 对话同时在多个终端打开，请先在电脑上关闭多余终端再接管或结束"
                };
            }
            if (qoderLive.Count == 1) return qoderLive[0].Value;
        }

        // 2. Copilot inuse.<pid>.lock verification
        if (tool == "copilot") {
            var lockOwner = InspectCopilotLock(sessionId, tree, snap);
            if (lockOwner != null) return lockOwner;
        }

        // 3. Exact command-line session ID match across live tool processes
        var matched = new List<ProcessSnapshot.Entry>();
        foreach (var entry in snap.Entries) {
            if (!MatchesToolProcess(tool, entry.Name, entry.CommandLine)) continue;
            string cmdSession = ExtractCommandSession(tool, entry.CommandLine);
            if (String.Equals(cmdSession, sessionId, StringComparison.OrdinalIgnoreCase)) matched.Add(entry);
        }
        if (matched.Count > 0) return EvaluateMatchedEntries(tool, matched, tree);

        // 4. Exclusive file-lock probe on transcript file via Restart Manager (for tools that hold transcript open exclusively)
        if (!String.IsNullOrEmpty(transcriptPath) && File.Exists(transcriptPath)) {
            bool? held = SessionLocks.Held(transcriptPath);
            if (held == true) {
                var holder = SessionLocks.SingleHolder(transcriptPath);
                if (holder == null) {
                    return new ExternalOwner {
                        Known = true, Live = true, Host = "unknown", CanTakeover = false,
                        Reason = "无法确认占用这段 " + label + " 对话的唯一进程，请先在原终端结束后重试"
                    };
                }
                var snapEntry = snap.Entries.FirstOrDefault(e => e.Pid == holder.Pid);
                string cmd = snapEntry != null ? snapEntry.CommandLine : "";
                if (!MatchesToolProcess(tool, holder.ProcessName, cmd)) {
                    return new ExternalOwner {
                        Known = true, Live = true, Host = "unknown", CanTakeover = false,
                        Reason = "对话文件被其它程序占用，请先关闭原程序后再接管"
                    };
                }
                return EvaluateMatchedEntries(tool, new List<ProcessSnapshot.Entry> {
                    new ProcessSnapshot.Entry { Pid = holder.Pid, ParentPid = snapEntry != null ? snapEntry.ParentPid : 0, Name = holder.ProcessName, CommandLine = cmd, Started = holder.Started }
                }, tree);
            }
        }

        return new ExternalOwner { Known = true, Live = false, Host = "", Reason = "" };
    }

    public static ExternalOwner EvaluateMatchedEntries(string tool, List<ProcessSnapshot.Entry> matched, Dictionary<int, int> parents, Func<int, SessionOrigin> originLookup = null) {
        string label = Tool.LabelOf(tool);
        var collapsed = CollapseProcessTrees(matched, parents);
        if (collapsed.Count > 1) {
            return new ExternalOwner {
                Known = true, Live = true, MultipleOwners = true, Host = "unknown", CanTakeover = false,
                Reason = "这段 " + label + " 对话同时在多个终端打开，请先在电脑上关闭多余终端再接管或结束"
            };
        }
        var target = collapsed[0];
        long started = ProcessSnapshot.ResolveStartedUtc(target);
        if (started <= 0) {
            return new ExternalOwner {
                Known = false, Live = true, Host = "unknown", CanTakeover = false,
                Reason = "无法核实 " + label + " 会话进程，请刷新后重试"
            };
        }
        bool shared = matched.Any(m => IsSharedServerCommand(m.CommandLine));
        var origin = originLookup != null ? originLookup(target.Pid) : SessionOrigin.Inspect(target.Pid, parents);
        if (origin.Remote) {
            return new ExternalOwner {
                Known = true, Live = true, Pid = target.Pid, Started = started,
                Host = "remote", Origin = origin.Name, CanTakeover = false,
                Reason = "此对话由其它远程终端管理，请先在原终端结束后再接管"
            };
        }
        if (shared) {
            return new ExternalOwner {
                Known = true, Live = true, Pid = target.Pid, Started = started,
                Host = "shared", Origin = origin.Name == SessionOrigin.CommandLine ? label + " 后台服务" : origin.Name,
                CanTakeover = false,
                Reason = "此对话由共享后台服务占用，请先在原应用中结束并关闭它，再接管同一段历史"
            };
        }
        return new ExternalOwner {
            Known = true, Live = true, Pid = target.Pid, Started = started,
            Host = "cli", Origin = origin.Name, CanTakeover = true,
            Reason = "接管会结束原终端中的这段 " + label + " 对话，再在手机恢复同一段历史"
        };
    }

    /// Double-checked verified termination of the single verified process owning `tool`/`sessionId`.
    /// Never uses name-based kills or unverified PIDs.
    public void Takeover(string tool, string sessionId, string transcriptPath, IEnumerable<int> protectedRoots, Dictionary<int, int> parents, Func<Dictionary<int, int>> parentsSource = null) {
        string label = Tool.LabelOf(tool);
        var tree = parents ?? (parentsSource != null ? parentsSource() : SessionOrigin.Parents());
        ExternalOwner owner = Inspect(tool, sessionId, transcriptPath, tree, null);
        if (!owner.Known) throw new InvalidOperationException(owner.Reason);
        if (!owner.Live) return;
        if (owner.MultipleOwners) throw new InvalidOperationException(owner.Reason);
        if (!owner.CanTakeover || SessionOrigin.Descends(owner.Pid, protectedRoots, tree))
            throw new InvalidOperationException(String.IsNullOrEmpty(owner.Reason) ? "无法安全结束这个 " + label + " 会话，请先在原终端结束后重试" : owner.Reason);

        using (var process = Process.GetProcessById(owner.Pid)) {
            if (process.StartTime.ToUniversalTime().ToFileTimeUtc() != owner.Started)
                throw new InvalidOperationException(label + " 会话进程已变化，请刷新后重试");
            var recheckTree = parentsSource != null ? parentsSource() : SessionOrigin.Parents();
            ExternalOwner current = Inspect(tool, sessionId, transcriptPath, recheckTree, null);
            if (!current.CanTakeover || current.MultipleOwners || current.Pid != owner.Pid || current.Started != owner.Started)
                throw new InvalidOperationException(label + " 会话归属已变化，请刷新后重试");
            process.Kill();
            if (!process.WaitForExit(5000))
                throw new InvalidOperationException("原 " + label + " 会话尚未结束，已取消接管");
        }
        if (!String.IsNullOrEmpty(transcriptPath) && File.Exists(transcriptPath)) {
            for (int i = 0; i < 40; i++) {
                if (SessionLocks.Held(transcriptPath) != true) return;
                Thread.Sleep(50);
            }
        }
    }

    /// Scans all supported external CLI tools (Qoder, OpenCode, Pi, Copilot, Gemini, plus live CLI processes for
    /// Cursor, Cline, Kiro) for saved and active conversations.
    public List<ExternalSession> Scan(Dictionary<string, string> projectDirs, Dictionary<int, int> parents = null, ProcessSnapshot snapshot = null, bool force = false) {
        var found = new List<ExternalSession>();
        var tree = parents ?? SessionOrigin.Parents();
        var snap = snapshot ?? ProcessSnapshot.Capture(commands);
        var dirs = projectDirs ?? new Dictionary<string, string>();

        ScanQoder(dirs, tree, snap, found);
        ScanOpenCode(dirs, tree, snap, found, force);
        ScanPi(dirs, tree, snap, found);
        ScanCopilot(dirs, tree, snap, found);
        ScanGemini(dirs, tree, snap, found);
        ScanCline(dirs, tree, snap, found);
        ScanKiro(dirs, tree, snap, found);
        ScanCursor(dirs, tree, snap, found);
        ScanLiveCommandLines(dirs, tree, snap, found);
        return found;
    }

    void ScanQoder(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        var openById = new Dictionary<string, List<ExternalOwner>>(StringComparer.OrdinalIgnoreCase);
        foreach (var pair in LiveQoderRecords(null, parents)) {
            List<ExternalOwner> list;
            if (!openById.TryGetValue(pair.Key, out list)) openById[pair.Key] = list = new List<ExternalOwner>();
            list.Add(pair.Value);
        }
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var dir in dirs) {
            try {
                var folder = new DirectoryInfo(Path.Combine(QoderHome, "projects", TerminalAgent.ProjectFolder(dir.Value)));
                if (!folder.Exists) continue;
                var recent = folder.GetFiles("*.jsonl").OrderByDescending(f => f.LastWriteTimeUtc).ToArray();
                var recentNames = new HashSet<string>(recent.Take(ProjectLimit).Select(f => f.Name));
                foreach (FileInfo file in recent.Where(f => recentNames.Contains(f.Name) || openById.ContainsKey(Path.GetFileNameWithoutExtension(f.Name)))) {
                    string id = Path.GetFileNameWithoutExtension(file.Name);
                    if (!Tool.Qoder.ValidSession(id)) continue;
                    string same; bool named;
                    string title = Transcripts.ClaudeTitleOf(file.FullName, out same, out named);
                    if (title.Length == 0) continue;
                    ExternalOwner owner = ResolveQoderOwner(id, file.FullName, openById, parents, snap);
                    seen.Add(id);
                    found.Add(new ExternalSession {
                        Id = id, Tool = "qoder", Folder = NormalizeFolder(dir.Value),
                        Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                        Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = same, Owner = owner
                    });
                }
            } catch { }
        }
        // Live Qoder session without a transcript file yet (or outside registered dirs)
        foreach (var kv in openById) {
            if (seen.Contains(kv.Key)) continue;
            ExternalOwner owner = CollapseQoderOwners(kv.Value);
            string where = owner.Dir;
            DateTime created = owner.Started > 0 ? DateTime.FromFileTimeUtc(owner.Started) : DateTime.UtcNow;
            string title = !String.IsNullOrWhiteSpace(owner.Name) ? owner.Name : "Qoder 对话 " + created.ToLocalTime().ToString("MM-dd HH:mm");
            found.Add(new ExternalSession {
                Id = kv.Key, Tool = "qoder", Folder = where,
                Title = title, Named = !String.IsNullOrWhiteSpace(owner.Name), Updated = Milliseconds(created),
                Created = created, Same = "", Owner = owner
            });
        }
    }

    ExternalOwner ResolveQoderOwner(string id, string path, Dictionary<string, List<ExternalOwner>> openById, Dictionary<int, int> parents, ProcessSnapshot snap) {
        List<ExternalOwner> list;
        if (openById.TryGetValue(id, out list) && list.Count > 0) return CollapseQoderOwners(list);
        return Inspect("qoder", id, path, parents, snap);
    }

    static ExternalOwner CollapseQoderOwners(List<ExternalOwner> list) {
        if (list.Count > 1) {
            return new ExternalOwner {
                Known = true, Live = true, MultipleOwners = true, Host = "unknown", CanTakeover = false,
                Dir = list[0].Dir, Started = list[0].Started,
                Reason = "这段 Qoder 对话同时在多个终端打开，请先在电脑上关闭多余终端再接管或结束"
            };
        }
        return list[0];
    }

    readonly object dbGate = new object();
    string openCodePath;
    FileStamp dbStamp, walStamp;
    DateTime nextQuery;
    List<Dictionary<string, object>> openCodeRows;
    internal List<Dictionary<string, object>> OpenCodeRows(string dbPath, bool force, DateTime now) {
        lock (dbGate) {
            var db = FileStamp.Of(dbPath);
            var wal = FileStamp.Of(dbPath + "-wal");
            bool samePath = String.Equals(dbPath, openCodePath, StringComparison.OrdinalIgnoreCase);
            if (!db.Exists) { openCodeRows = null; openCodePath = null; return null; }
            if (!force && samePath && (now < nextQuery ||
                openCodeRows != null && db.Equals(dbStamp) && wal.Equals(walStamp))) return openCodeRows;
            const string sql = "SELECT id, directory, title, time_created, time_updated FROM session WHERE parent_id IS NULL AND time_archived IS NULL ORDER BY time_updated DESC LIMIT 300";
            openCodeRows = sqlite.TryQuery(dbPath, sql, 3000);
            openCodePath = dbPath;
            dbStamp = db;
            walStamp = wal;
            nextQuery = now.AddSeconds(15);
            return openCodeRows;
        }
    }
    void ScanOpenCode(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found, bool force) {
        string dbPath = OpenCodeDbPath;
        var rows = OpenCodeRows(dbPath, force, DateTime.UtcNow);
        if (rows == null || rows.Count == 0) return;

        var countsByProject = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        foreach (var row in rows) {
            string id = GetStr(row, "id");
            if (!Tool.OpenCode.ValidSession(id)) continue;
            string folder = NormalizeFolder(GetStr(row, "directory"));
            if (folder.Length == 0) continue;
            string matchedProject = dirs.Where(d => SameFolder(d.Value, folder)).Select(d => d.Key).FirstOrDefault();
            var owner = Inspect("opencode", id, null, parents, snap);
            if (matchedProject == null && !owner.Live) continue;
            if (matchedProject != null && !owner.Live) {
                int count; countsByProject.TryGetValue(matchedProject, out count);
                if (count >= ProjectLimit) continue;
                countsByProject[matchedProject] = count + 1;
            }
            long createdMs = GetLong(row, "time_created");
            long updatedMs = GetLong(row, "time_updated");
            if (updatedMs <= 0) updatedMs = createdMs;
            DateTime created = FromMilliseconds(createdMs > 0 ? createdMs : updatedMs);
            string rawTitle = GetStr(row, "title");
            bool autoTitle = rawTitle.Length == 0 || OpenCodeAutoTitleRe.IsMatch(rawTitle);
            string title = autoTitle ? "OpenCode 对话 " + created.ToLocalTime().ToString("MM-dd HH:mm") : Transcripts.Tidy(rawTitle);
            found.Add(new ExternalSession {
                Id = id, Tool = "opencode", Folder = folder,
                Title = title, Named = !autoTitle, Updated = updatedMs > 0 ? updatedMs : Milliseconds(created),
                Created = created, Same = autoTitle ? "" : title, Owner = owner
            });
        }
    }

    /// Reads an OpenCode conversation from `opencode.db` via isolated read-only ForeignSqlite.
    public Dictionary<string, object> ReadOpenCodeTranscript(string sessionId, string since = "") {
        if (!Tool.OpenCode.ValidSession(sessionId)) throw new ArgumentException("对话编号无效");
        string dbPath = OpenCodeDbPath;
        if (!File.Exists(dbPath)) throw new FileNotFoundException("找不到 OpenCode 会话数据库", dbPath);

        string safeId = sessionId; // Validated strictly by OpenCode.ValidSession (alphanumeric/UUID only)
        var metaRows = sqlite.Query(dbPath, "SELECT title, time_updated FROM session WHERE id='" + safeId + "' LIMIT 1", 3000);
        if (metaRows.Count == 0) throw new FileNotFoundException("找不到 OpenCode 会话");
        long updatedMs = GetLong(metaRows[0], "time_updated");
        string stamp = updatedMs.ToString(CultureInfo.InvariantCulture);
        if (!String.IsNullOrEmpty(since) && since == stamp)
            return new Dictionary<string, object> { { "same", true }, { "stamp", stamp } };

        var msgRows = sqlite.Query(dbPath, "SELECT id, time_created, data FROM message WHERE session_id='" + safeId + "' ORDER BY time_created ASC LIMIT 200", 3500);
        var partRows = sqlite.Query(dbPath, "SELECT message_id, time_created, data FROM part WHERE session_id='" + safeId + "' ORDER BY time_created ASC LIMIT 800", 3500);

        var rolesByMsg = new Dictionary<string, string>(StringComparer.Ordinal);
        var msgTimeById = new Dictionary<string, long>(StringComparer.Ordinal);
        foreach (var row in msgRows) {
            string mid = GetStr(row, "id");
            if (mid.Length == 0) continue;
            msgTimeById[mid] = GetLong(row, "time_created");
            try {
                var data = Json.Deserialize<Dictionary<string, object>>(GetStr(row, "data"));
                string role = GetStr(data, "role");
                if (role == "user" || role == "assistant") rolesByMsg[mid] = role;
            } catch { }
        }

        var messages = new List<Dictionary<string, object>>();
        long lastUserAt = 0;
        foreach (var row in partRows) {
            string mid = GetStr(row, "message_id");
            string role;
            if (!rolesByMsg.TryGetValue(mid, out role)) continue;
            Dictionary<string, object> data;
            try { data = Json.Deserialize<Dictionary<string, object>>(GetStr(row, "data")); } catch { continue; }
            if (data == null) continue;
            string kind = GetStr(data, "type");
            if (kind == "text") {
                object synth;
                if (data.TryGetValue("synthetic", out synth) && true.Equals(synth)) continue;
                string text = GetStr(data, "text").Trim();
                if (text.Length == 0) continue;
                messages.Add(new Dictionary<string, object> { { "role", role }, { "text", text } });
                if (role == "user") { long mt; if (msgTimeById.TryGetValue(mid, out mt) && mt > 0) lastUserAt = mt; }
            } else if (kind == "reasoning" && role == "assistant") {
                string text = GetStr(data, "text").Trim();
                if (text.Length > 0) messages.Add(new Dictionary<string, object> { { "role", "thought" }, { "text", text } });
            } else if (kind == "tool" && role == "assistant") {
                string toolName = GetStr(data, "tool");
                object stateObj;
                var state = data.TryGetValue("state", out stateObj) ? stateObj as Dictionary<string, object> : null;
                object inputObj = null, outObj = null;
                if (state != null) { state.TryGetValue("input", out inputObj); state.TryGetValue("output", out outObj); }
                string brief = BriefTool(toolName, inputObj as Dictionary<string, object>);
                if (brief.Length > 0) {
                    var step = new Dictionary<string, object> { { "role", "tool" }, { "text", brief } };
                    string output = Transcripts.First(outObj as string ?? "");
                    if (output.Length > 0) step["result"] = output;
                    messages.Add(step);
                }
            }
        }
        var kept = Transcripts.Talk(messages, 40, 30);
        return new Dictionary<string, object> {
            { "messages", kept },
            { "more", kept.Count < messages.Count },
            { "updated", updatedMs },
            { "asked", lastUserAt },
            { "stamp", stamp }
        };
    }

    static string BriefTool(string name, Dictionary<string, object> input) {
        string about = "";
        if (input != null) {
            foreach (string key in new[] { "description", "command", "filePath", "file_path", "path", "pattern", "query", "url" }) {
                about = GetStr(input, key);
                if (about.Length > 0) break;
            }
        }
        if (about.Length > 160) about = about.Substring(0, 160);
        return ((name ?? "") + (about.Length > 0 ? "：" + about : "")).Trim();
    }

    void ScanPi(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string root = PiSessionsDir;
        if (!Directory.Exists(root)) return;
        foreach (var dir in dirs) {
            try {
                string slug = PiProjectSlug(dir.Value);
                var folder = new DirectoryInfo(Path.Combine(root, slug));
                if (!folder.Exists) continue;
                int count = 0;
                foreach (FileInfo file in folder.GetFiles("*.jsonl").OrderByDescending(f => f.LastWriteTimeUtc)) {
                    string head;
                    try { head = Transcripts.ReadPart(file.FullName, false, 32 * 1024); } catch { continue; }
                    string id = ExtractPiSessionId(head, file.Name);
                    if (!Tool.Pi.ValidSession(id)) continue;
                    var owner = Inspect("pi", id, file.FullName, parents, snap);
                    if (!owner.Live && count >= ProjectLimit) continue;
                    if (!owner.Live) count++;
                    string title = ExtractPiTitle(head);
                    bool named = title.Length > 0;
                    if (!named) title = "Pi 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                    found.Add(new ExternalSession {
                        Id = id, Tool = "pi", Folder = NormalizeFolder(dir.Value),
                        Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                        Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                    });
                }
            } catch { }
        }
    }

    static string ExtractPiSessionId(string head, string fileName) {
        foreach (string line in (head ?? "").Split('\n')) {
            if (!line.StartsWith("{", StringComparison.Ordinal)) continue;
            try {
                var row = Json.Deserialize<Dictionary<string, object>>(line);
                if (GetStr(row, "type") == "session") {
                    string id = GetStr(row, "id");
                    if (id.Length > 0) return id;
                }
            } catch { }
            break;
        }
        string stem = Path.GetFileNameWithoutExtension(fileName ?? "");
        int idx = stem.LastIndexOf('_');
        return idx >= 0 && idx + 1 < stem.Length ? stem.Substring(idx + 1) : stem;
    }

    static string ExtractPiTitle(string head) {
        foreach (string line in (head ?? "").Split('\n')) {
            if (!line.StartsWith("{", StringComparison.Ordinal)) continue;
            try {
                var row = Json.Deserialize<Dictionary<string, object>>(line);
                if (GetStr(row, "type") != "message") continue;
                object msgObj;
                var msg = row.TryGetValue("message", out msgObj) ? msgObj as Dictionary<string, object> : null;
                if (GetStr(msg, "role") != "user") continue;
                object content;
                if (!msg.TryGetValue("content", out content) || content == null) continue;
                if (content is string) return Transcripts.Tidy((string)content);
                var parts = content as IEnumerable;
                if (parts != null) {
                    foreach (object item in parts) {
                        var part = item as Dictionary<string, object>;
                        if (GetStr(part, "type") == "text") {
                            string t = Transcripts.Tidy(GetStr(part, "text"));
                            if (t.Length > 0) return t;
                        }
                    }
                }
            } catch { }
        }
        return "";
    }

    sealed class Header { internal string Id = "", Cwd = "", Title = ""; }
    readonly FileReadCache<Header> headers = new FileReadCache<Header>(1024);
    static Header CopilotHeader(FileInfo file) {
        string head = Transcripts.ReadPart(file.FullName, false, 64 * 1024);
        var header = new Header();
        foreach (string line in head.Split('\n')) {
            if (!line.StartsWith("{", StringComparison.Ordinal)) continue;
            Dictionary<string, object> row;
            try { row = Json.Deserialize<Dictionary<string, object>>(line); } catch { continue; }
            string type = GetStr(row, "type");
            object dataObj;
            var data = row != null && row.TryGetValue("data", out dataObj) ? dataObj as Dictionary<string, object> : null;
            if (type == "session.start" && data != null) {
                header.Id = GetStr(data, "sessionId");
                object ctxObj;
                var ctx = data.TryGetValue("context", out ctxObj) ? ctxObj as Dictionary<string, object> : null;
                header.Cwd = GetStr(ctx, "cwd");
                if (header.Cwd.Length == 0) header.Cwd = GetStr(ctx, "gitRoot");
            } else if (type == "user.message" && data != null && header.Title.Length == 0) {
                header.Title = Transcripts.Tidy(GetStr(data, "content"));
            }
            if (header.Id.Length > 0 && header.Cwd.Length > 0 && header.Title.Length > 0) break;
        }
        return header;
    }
    static Header GeminiHeader(FileInfo file) {
        var header = new Header();
        ParseGeminiHeader(Transcripts.ReadPart(file.FullName, false, 128 * 1024), out header.Id, out header.Title, out header.Cwd);
        return header;
    }
    void ScanCopilot(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string root = CopilotSessionsDir;
        if (!Directory.Exists(root)) return;
        FileInfo[] files;
        try {
            files = new DirectoryInfo(root).GetDirectories()
                .Select(d => new FileInfo(Path.Combine(d.FullName, "events.jsonl")))
                .Where(f => f.Exists)
                .OrderByDescending(f => f.LastWriteTimeUtc)
                .Take(150).ToArray();
        } catch { return; }

        var countsByProject = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        foreach (FileInfo file in files) {
            try {
                var header = headers.Read(file, () => CopilotHeader(file));
                string id = header.Id, cwd = header.Cwd, title = header.Title;
                if (id.Length == 0) id = file.Directory != null ? file.Directory.Name : "";
                if (!Tool.Copilot.ValidSession(id)) continue;
                string folder = NormalizeFolder(cwd);
                string matchedProject = folder.Length > 0 ? dirs.Where(d => SameFolder(d.Value, folder)).Select(d => d.Key).FirstOrDefault() : null;
                var owner = Inspect("copilot", id, file.FullName, parents, snap);
                if (matchedProject == null && !owner.Live) continue;
                if (matchedProject != null && !owner.Live) {
                    int count; countsByProject.TryGetValue(matchedProject, out count);
                    if (count >= ProjectLimit) continue;
                    countsByProject[matchedProject] = count + 1;
                }
                bool named = title.Length > 0;
                if (!named) title = "Copilot 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                found.Add(new ExternalSession {
                    Id = id, Tool = "copilot", Folder = folder,
                    Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                    Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                });
            } catch { }
        }
    }

    void ScanGemini(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string tmp = GeminiTmpDir;
        if (!Directory.Exists(tmp)) return;

        // Build hash -> project folder map so ~/.gemini/tmp/<sha256>/chats/ maps back cleanly to registered projects.
        var hashToDir = new Dictionary<string, KeyValuePair<string, string>>(StringComparer.OrdinalIgnoreCase);
        foreach (var d in dirs) {
            string norm = NormalizeFolder(d.Value);
            hashToDir[GeminiPathHash(norm)] = d;
            hashToDir[GeminiPathHash(norm.ToLowerInvariant())] = d;
            hashToDir[GeminiPathHash(norm.Replace('\\', '/'))] = d;
        }

        DirectoryInfo[] hashDirs;
        try { hashDirs = new DirectoryInfo(tmp).GetDirectories(); } catch { return; }

        var countsByProject = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        foreach (DirectoryInfo hashDir in hashDirs) {
            string chatsPath = Path.Combine(hashDir.FullName, "chats");
            if (!Directory.Exists(chatsPath)) continue;

            string folder = "";
            string matchedProject = null;
            KeyValuePair<string, string> mapped;
            if (hashToDir.TryGetValue(hashDir.Name, out mapped)) {
                matchedProject = mapped.Key;
                folder = NormalizeFolder(mapped.Value);
            } else {
                string rootHint = Path.Combine(hashDir.FullName, ".project_root");
                if (File.Exists(rootHint)) {
                    try {
                        folder = NormalizeFolder(File.ReadAllText(rootHint, Encoding.UTF8));
                        matchedProject = dirs.Where(d => SameFolder(d.Value, folder)).Select(d => d.Key).FirstOrDefault();
                    } catch { }
                }
            }

            FileInfo[] files;
            try {
                files = new DirectoryInfo(chatsPath).GetFiles("session-*.json*")
                    .OrderByDescending(f => f.LastWriteTimeUtc).Take(30).ToArray();
            } catch { continue; }

            foreach (FileInfo file in files) {
                try {
                    var header = headers.Read(file, () => GeminiHeader(file));
                    string id = header.Id, title = header.Title, embeddedFolder = header.Cwd;
                    if (id.Length == 0) id = Path.GetFileNameWithoutExtension(file.Name);
                    if (!Tool.Gemini.ValidSession(id)) continue;
                    string effectiveFolder = folder.Length > 0 ? folder : NormalizeFolder(embeddedFolder);
                    string effectiveProject = matchedProject ?? (effectiveFolder.Length > 0 ? dirs.Where(d => SameFolder(d.Value, effectiveFolder)).Select(d => d.Key).FirstOrDefault() : null);
                    var owner = Inspect("gemini", id, file.FullName, parents, snap);
                    if (effectiveProject == null && !owner.Live) continue;
                    if (effectiveProject != null && !owner.Live) {
                        int count; countsByProject.TryGetValue(effectiveProject, out count);
                        if (count >= ProjectLimit) continue;
                        countsByProject[effectiveProject] = count + 1;
                    }
                    bool named = title.Length > 0;
                    if (!named) title = "Gemini 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                    found.Add(new ExternalSession {
                        Id = id, Tool = "gemini", Folder = effectiveFolder,
                        Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                        Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                    });
                } catch { }
            }
        }
    }

    static void ParseGeminiHeader(string raw, out string sessionId, out string title, out string folder) {
        sessionId = ""; title = ""; folder = "";
        if (String.IsNullOrWhiteSpace(raw)) return;
        sessionId = Transcripts.JsonText(raw, @"""sessionId"":", false);
        folder = Transcripts.JsonText(raw, @"""projectRoot"":", false);
        if (folder.Length == 0) folder = Transcripts.JsonText(raw, @"""cwd"":", false);
        try {
            var doc = Json.Deserialize<Dictionary<string, object>>(raw);
            if (doc != null) {
                if (sessionId.Length == 0) sessionId = GetStr(doc, "sessionId");
                object msgsObj;
                var msgs = doc.TryGetValue("messages", out msgsObj) ? msgsObj as IEnumerable : null;
                if (msgs != null) {
                    foreach (object item in msgs) {
                        var msg = item as Dictionary<string, object>;
                        string kind = GetStr(msg, "type");
                        if (kind == "user" || GetStr(msg, "role") == "user") {
                            string text = ExtractGeminiText(msg);
                            if (text.Length > 0) { title = Transcripts.Tidy(text); break; }
                        }
                    }
                }
            }
        } catch {
            // JSONL or truncated JSON fallback
            foreach (string line in raw.Split('\n')) {
                if (!line.StartsWith("{", StringComparison.Ordinal)) continue;
                try {
                    var row = Json.Deserialize<Dictionary<string, object>>(line);
                    if (sessionId.Length == 0) sessionId = GetStr(row, "sessionId");
                    string kind = GetStr(row, "type");
                    if (title.Length == 0 && (kind == "user" || GetStr(row, "role") == "user")) {
                        string text = ExtractGeminiText(row);
                        if (text.Length > 0) title = Transcripts.Tidy(text);
                    }
                } catch { }
            }
        }
    }

    internal static string ExtractGeminiText(Dictionary<string, object> msg) {
        if (msg == null) return "";
        object content;
        if (msg.TryGetValue("content", out content) && content != null) {
            if (content is string) return (string)content;
            var list = content as IEnumerable;
            if (list != null) {
                var sb = new StringBuilder();
                foreach (object one in list) {
                    if (one is string) { if (sb.Length > 0) sb.Append("\n"); sb.Append((string)one); }
                    else {
                        string t = GetStr(one as Dictionary<string, object>, "text");
                        if (t.Length > 0) { if (sb.Length > 0) sb.Append("\n"); sb.Append(t); }
                    }
                }
                return sb.ToString();
            }
        }
        return GetStr(msg, "text");
    }

    void ScanCline(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string root = ClineSessionsDir;
        if (!Directory.Exists(root)) return;
        FileInfo[] metas;
        try {
            metas = new DirectoryInfo(root).GetDirectories()
                .Select(d => new FileInfo(Path.Combine(d.FullName, d.Name + ".json")))
                .Where(f => f.Exists)
                .OrderByDescending(f => f.LastWriteTimeUtc)
                .Take(150).ToArray();
        } catch { return; }

        var countsByProject = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        foreach (FileInfo file in metas) {
            try {
                var meta = Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(file.FullName, Encoding.UTF8));
                if (meta == null) continue;
                string id = GetStr(meta, "session_id");
                if (id.Length == 0) id = Path.GetFileNameWithoutExtension(file.Name);
                if (!Tool.Cline.ValidSession(id)) continue;
                string cwd = GetStr(meta, "cwd");
                if (cwd.Length == 0) cwd = GetStr(meta, "workspace_root");
                string folder = NormalizeFolder(cwd);
                string matchedProject = folder.Length > 0 ? dirs.Where(d => SameFolder(d.Value, folder)).Select(d => d.Key).FirstOrDefault() : null;
                var owner = Inspect("cline", id, file.FullName, parents, snap);
                if (matchedProject == null && !owner.Live) continue;
                if (matchedProject != null && !owner.Live) {
                    int count; countsByProject.TryGetValue(matchedProject, out count);
                    if (count >= ProjectLimit) continue;
                    countsByProject[matchedProject] = count + 1;
                }
                string prompt = Transcripts.Tidy(GetStr(meta, "prompt"));
                bool named = prompt.Length > 0;
                string title = named ? prompt : "Cline 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                found.Add(new ExternalSession {
                    Id = id, Tool = "cline", Folder = folder,
                    Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                    Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                });
            } catch { }
        }
    }

    void ScanKiro(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string root = KiroSessionsDir;
        if (!Directory.Exists(root)) return;
        var candidates = new List<FileInfo>();
        try {
            string v2 = Path.Combine(root, "cli");
            if (Directory.Exists(v2)) candidates.AddRange(new DirectoryInfo(v2).GetFiles("*.json"));
            foreach (DirectoryInfo hashDir in new DirectoryInfo(root).GetDirectories()) {
                if (hashDir.Name.Equals("cli", StringComparison.OrdinalIgnoreCase)) continue;
                try {
                    foreach (DirectoryInfo sessDir in hashDir.GetDirectories("sess_*")) {
                        var manifest = new FileInfo(Path.Combine(sessDir.FullName, "session.json"));
                        if (manifest.Exists) candidates.Add(manifest);
                    }
                } catch { }
            }
        } catch { return; }

        var countsByProject = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (FileInfo file in candidates.OrderByDescending(f => f.LastWriteTimeUtc).Take(150)) {
            try {
                var meta = Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(file.FullName, Encoding.UTF8));
                if (meta == null) continue;
                string id = GetStr(meta, "session_id");
                if (id.Length == 0) id = GetStr(meta, "id");
                if (id.Length == 0) id = file.Name.Equals("session.json", StringComparison.OrdinalIgnoreCase) && file.Directory != null ? file.Directory.Name : Path.GetFileNameWithoutExtension(file.Name);
                if (!Tool.Kiro.ValidSession(id) || !seen.Add(id)) continue;
                string cwd = GetStr(meta, "cwd");
                if (cwd.Length == 0) cwd = GetStr(meta, "working_directory");
                if (cwd.Length == 0) cwd = GetStr(meta, "directory");
                string folder = NormalizeFolder(cwd);
                string matchedProject = folder.Length > 0 ? dirs.Where(d => SameFolder(d.Value, folder)).Select(d => d.Key).FirstOrDefault() : null;
                var owner = Inspect("kiro", id, file.FullName, parents, snap);
                if (matchedProject == null && !owner.Live) continue;
                if (matchedProject != null && !owner.Live) {
                    int count; countsByProject.TryGetValue(matchedProject, out count);
                    if (count >= ProjectLimit) continue;
                    countsByProject[matchedProject] = count + 1;
                }
                string rawTitle = GetStr(meta, "title");
                if (rawTitle.Length == 0) rawTitle = GetStr(meta, "name");
                string title = Transcripts.Tidy(rawTitle);
                bool named = title.Length > 0;
                if (!named) title = "Kiro 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                found.Add(new ExternalSession {
                    Id = id, Tool = "kiro", Folder = folder,
                    Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                    Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                });
            } catch { }
        }
    }

    void ScanCursor(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        string root = CursorProjectsDir;
        if (!Directory.Exists(root)) return;
        foreach (var dir in dirs) {
            try {
                string bucket = Path.Combine(root, TerminalAgent.ProjectFolder(dir.Value), "agent-transcripts");
                if (!Directory.Exists(bucket)) {
                    // Cursor also encodes Windows drives without the leading dash (`E-01-...`)
                    string altSlug = Regex.Replace(dir.Value, "[^a-zA-Z0-9]+", "-").Trim('-');
                    bucket = Path.Combine(root, altSlug, "agent-transcripts");
                }
                if (!Directory.Exists(bucket)) continue;
                var files = new List<FileInfo>();
                files.AddRange(new DirectoryInfo(bucket).GetFiles("*.jsonl"));
                foreach (DirectoryInfo sub in new DirectoryInfo(bucket).GetDirectories()) {
                    var nested = new FileInfo(Path.Combine(sub.FullName, sub.Name + ".jsonl"));
                    if (nested.Exists) files.Add(nested);
                }
                int count = 0;
                foreach (FileInfo file in files.OrderByDescending(f => f.LastWriteTimeUtc)) {
                    string id = Path.GetFileNameWithoutExtension(file.Name);
                    if (!Tool.Cursor.ValidSession(id)) continue;
                    var owner = Inspect("cursor", id, file.FullName, parents, snap);
                    if (!owner.Live && count >= ProjectLimit) continue;
                    if (!owner.Live) count++;
                    string head = "";
                    try { head = Transcripts.ReadPart(file.FullName, false, 32 * 1024); } catch { }
                    string title = Transcripts.Tidy(Transcripts.JsonText(head, @"""text"":", false));
                    bool named = title.Length > 0;
                    if (!named) title = "Cursor 对话 " + file.CreationTime.ToString("MM-dd HH:mm");
                    found.Add(new ExternalSession {
                        Id = id, Tool = "cursor", Folder = NormalizeFolder(dir.Value),
                        Title = title, Named = named, Updated = Milliseconds(file.LastWriteTimeUtc),
                        Created = file.CreationTimeUtc, TranscriptPath = file.FullName, Same = named ? title : "", Owner = owner
                    });
                }
            } catch { }
        }
    }

    static readonly string[] LiveCommandTools = { "opencode", "qoder", "pi", "copilot", "gemini", "cursor", "cline", "kiro" };

    /// Discovers live standalone CLI sessions whose command lines carry an explicit valid session ID
    /// (covering Cursor, Cline, Kiro and any active external CLI not yet persisted to disk).
    void ScanLiveCommandLines(Dictionary<string, string> dirs, Dictionary<int, int> parents, ProcessSnapshot snap, List<ExternalSession> found) {
        var existing = new HashSet<string>(found.Select(s => s.Tool + "\0" + s.Id), StringComparer.OrdinalIgnoreCase);
        var discovered = new Dictionary<string, List<ProcessSnapshot.Entry>>(StringComparer.OrdinalIgnoreCase);

        foreach (var entry in snap.Entries) {
            foreach (string tool in LiveCommandTools) {
                if (!MatchesToolProcess(tool, entry.Name, entry.CommandLine)) continue;
                string sid = ExtractCommandSession(tool, entry.CommandLine);
                if (sid.Length == 0) continue;
                string key = tool + "\0" + sid;
                if (existing.Contains(key)) continue;
                List<ProcessSnapshot.Entry> list;
                if (!discovered.TryGetValue(key, out list)) discovered[key] = list = new List<ProcessSnapshot.Entry>();
                list.Add(entry);
                break;
            }
        }

        foreach (var kv in discovered) {
            int sep = kv.Key.IndexOf('\0');
            string tool = kv.Key.Substring(0, sep);
            string sid = kv.Key.Substring(sep + 1);
            var owner = EvaluateMatchedEntries(tool, kv.Value, parents);
            if (!owner.Live || owner.Host == "remote") continue;
            string folder = ExtractCommandFolder(kv.Value[0].CommandLine);
            if (folder.Length == 0 && dirs.Count == 1) folder = NormalizeFolder(dirs.Values.First());
            DateTime created = owner.Started > 0 ? DateTime.FromFileTimeUtc(owner.Started) : DateTime.UtcNow;
            found.Add(new ExternalSession {
                Id = sid, Tool = tool, Folder = folder,
                Title = Tool.LabelOf(tool) + " 对话 " + created.ToLocalTime().ToString("MM-dd HH:mm"),
                Named = false, Updated = Milliseconds(created), Created = created,
                Same = "", Owner = owner
            });
        }
    }

    static string ExtractCommandFolder(string commandLine) {
        var tokens = SplitCommandLine(commandLine);
        for (int i = 1; i < tokens.Count; i++) {
            string tok = tokens[i];
            foreach (string flag in new[] { "--cwd", "--dir", "--workspace", "-C" }) {
                string val = "";
                if (tok.Equals(flag, StringComparison.OrdinalIgnoreCase) && i + 1 < tokens.Count) val = tokens[i + 1];
                else if (tok.StartsWith(flag + "=", StringComparison.OrdinalIgnoreCase)) val = tok.Substring(flag.Length + 1);
                if (val.Length > 0 && Directory.Exists(val)) return NormalizeFolder(val);
            }
        }
        return "";
    }
}
}
