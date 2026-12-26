using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using RemoteCli;

class IdleBackendCheck {
    static void Require(bool passed, string message) { if (!passed) throw new Exception(message); }

    static void Routes() {
        int lan = 0, ts = 0;
        var now = DateTime.UtcNow;
        var routes = new RouteCatalog(() => "192.168.1." + ++lan, () => new TailscaleDiscovery.Status(),
            () => "100.64.0." + ++ts, () => now);
        for (int i = 0; i < 500; i++) routes.Build(8000, true);
        Require(lan == 1 && ts == 1, "500 builds should read each interface provider once");
        now = now.AddSeconds(13);
        Require(routes.Build(8000, true)[0].Url.Contains("192.168.1.2:"), "LAN TTL");
        routes.RefreshAsync(true);
        routes.Build(8000, true);
        Require(lan == 3 && ts == 3, "refresh invalidates both providers");
    }

    static void Database(string root) {
        int queries = 0;
        var db = Path.Combine(root, "opencode.db");
        File.WriteAllText(db, "fixture");
        var sessions = new ExternalSessions(new ForeignSqlite((path, sql, timeout) => { queries++; return "[]"; }));
        var start = DateTime.UtcNow;
        for (int i = 0; i < 100; i++) sessions.OpenCodeRows(db, false, start.AddSeconds(i));
        Require(queries == 1, "unchanged empty DB after 100 scans");
        File.WriteAllText(db + "-wal", "a");
        sessions.OpenCodeRows(db, false, start.AddSeconds(101));
        File.AppendAllText(db + "-wal", "b");
        sessions.OpenCodeRows(db, false, start.AddSeconds(105));
        Require(queries == 2, "WAL creation queried, later write throttled");
        sessions.OpenCodeRows(db, false, start.AddSeconds(116));
        File.Delete(db + "-wal");
        sessions.OpenCodeRows(db, false, start.AddSeconds(132));
        sessions.OpenCodeRows(db, true, start.AddSeconds(133));
        Require(queries == 5, "pending WAL write, deletion and forced refresh");
        File.Delete(db);
        Require(sessions.OpenCodeRows(db, false, start.AddSeconds(134)) == null, "deleted database");
    }

    static void Commands() {
        int self = Process.GetCurrentProcess().Id, reads = 0, batches = 0;
        var cache = new ProcessCommands(pids => {
            batches++;
            if (pids.Contains(self)) reads++;
            return new Dictionary<int, string> { { self, "example" } };
        });
        var first = ProcessSnapshot.Capture(cache).Entries.Single(p => p.Pid == self);
        Require(batches == 1 && first.Started > 0 && first.Name == "node" && first.CommandLine == "example",
            "one query for the native process snapshot");
        ProcessSnapshot.Capture(cache);
        Require(reads == 1, "stable process command queried once across captures");
        Require(cache.Read(self, first.Started + 1) == "", "recheck identity after querying a reused PID");
        cache.Retain(new HashSet<int>());
        Require(cache.Read(self, first.Started) == "example" && reads == 3, "exit clears the cached identity");
    }

    static void CommandBatches() {
        var entries = new[] {
            new ProcessSnapshot.Entry { Pid = 1, Started = 10 },
            new ProcessSnapshot.Entry { Pid = 2, Started = 20 },
            new ProcessSnapshot.Entry { Pid = 3, Started = 30 },
            new ProcessSnapshot.Entry { Pid = 4, Started = 0 }
        };
        var calls = new List<int[]>();
        long firstStart = 10;
        var cache = new ProcessCommands(pids => {
            calls.Add(pids);
            if (calls.Count == 1) return new Dictionary<int, string> { { 1, "first" } };
            if (calls.Count == 2) throw new System.Management.ManagementException();
            if (calls.Count == 3) return new Dictionary<int, string> { { 3, "third" }, { 2, "second" } };
            if (calls.Count == 4) firstStart++;
            return new Dictionary<int, string> { { 1, "replacement" } };
        }, pid => pid == 1 ? firstStart : pid * 10);
        cache.Read(entries);
        Require(calls.Count == 1 && calls[0].SequenceEqual(new[] { 1, 2, 3 }), "one batch for all verifiable PIDs");
        Require(entries.Select(e => e.CommandLine).SequenceEqual(new[] { "first", "", "", "" }), "partial rows");
        cache.Read(entries);
        Require(calls.Count == 2 && calls[1].SequenceEqual(new[] { 2, 3 }) &&
            entries.Select(e => e.CommandLine).SequenceEqual(new[] { "first", "", "", "" }), "failure preserves hits");
        cache.Read(entries);
        cache.Read(entries);
        Require(calls.Count == 3 && calls[2].SequenceEqual(new[] { 2, 3 }) &&
            entries.Select(e => e.CommandLine).SequenceEqual(new[] { "first", "second", "third", "" }), "retry and cache by PID");
        entries[0].Started = ++firstStart;
        cache.Read(entries);
        Require(calls.Count == 4 && calls[3].SequenceEqual(new[] { 1 }) && entries[0].CommandLine == "", "PID reused during query");
        Require(cache.Read(1, firstStart) == "replacement" && calls.Count == 5, "new process gets its own command");
    }

    static void LargeCommandBatch() {
        var entries = Enumerable.Range(1, 1200).Select(pid => new ProcessSnapshot.Entry { Pid = pid, Started = 10 }).ToArray();
        int calls = 0;
        var cache = new ProcessCommands(pids => {
            calls++;
            Require(pids.OrderBy(pid => pid).SequenceEqual(Enumerable.Range(1, 1200)), "all missing PIDs in one request");
            var rows = pids.Reverse().ToDictionary(pid => pid, pid => "command-" + pid);
            rows[1] = "";
            rows[2] = null;
            return rows;
        }, pid => 10);
        cache.Read(entries);
        Require(calls == 1 && entries.All(e => e.CommandLine == (e.Pid <= 2 ? "" : "command-" + e.Pid)),
            "large batch matches rows by PID, including empty values");
        cache.Read(entries);
        Require(calls == 1 && entries[0].CommandLine == "" && entries[1].CommandLine == "",
            "verified empty and null command lines need no second query");
    }

    static void CommandLock() {
        ProcessCommands cache = null;
        cache = new ProcessCommands(pids => {
            if (pids.Single() == 1) return new Dictionary<int, string> { { 1, "cached" } };
            var hit = System.Threading.Tasks.Task.Run(() => cache.Read(1, 10));
            Require(hit.Wait(2000) && hit.Result == "cached", "pending query must not block cache hits");
            throw new UnauthorizedAccessException();
        }, pid => 10);
        Require(cache.Read(1, 10) == "cached" && cache.Read(2, 10) == "", "access denied leaves the command empty");
    }

    static void Quota(string root) {
        var q = new Quotas(root, new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake"));
        var window = new Quotas.Window { Name = "five_hour", Used = 57 };
        q.Note("codex", new[] { window });
        Require(q.Of("codex").Single().Used == 57, "first quota");
        string file = Path.Combine(root, "quotas", "codex.json");
        using (File.Open(file, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) {
            Thread.Sleep(2050);
            Require(q.Of("codex").Single().Used == 57, "unchanged metadata should not reopen the locked quota file");
        }
        window.Resets = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 1;
        q.Note("codex", new[] { window });
        Require(q.Of("codex").Single().Resets == window.Resets, "immediate writer invalidation");
        Thread.Sleep(1100);
        Require(q.Of("codex").Length == 0, "reset expiry during metadata throttle");
        File.Delete(file);
        Thread.Sleep(2050);
        Require(q.Report().Length == 0, "externally deleted quota");
    }

    static void Directories(string root) {
        string day = Path.Combine(root, "sessions", "2025", "12", "01");
        var dir = Directory.CreateDirectory(day);
        var history = dir.Parent.Parent.Parent;
        string old = Path.Combine(day, "rollout-old.jsonl");
        File.WriteAllText(old, "old");
        File.SetLastWriteTimeUtc(old, DateTime.UtcNow.AddDays(-10));
        File.WriteAllText(Path.Combine(history.FullName, "rollout-flat.jsonl"), "flat");
        int told = 0;
        using (var index = new TranscriptDirectories("rollout-*.jsonl", () => Interlocked.Increment(ref told))) {
            index.Watch(history.FullName);
            var first = index.Recent(history, 2).ToArray();
            Require(first.Length == 2 && first[0].Name == "rollout-flat.jsonl", "flat plus date buckets");
            var again = index.Recent(new DirectoryInfo(history.FullName), 2).ToArray();
            Require(Object.ReferenceEquals(first[1], again[1]), "unchanged day list reused");
            File.AppendAllText(old, "new turn");
            File.SetLastWriteTimeUtc(old, DateTime.UtcNow.AddSeconds(1));
            Require(SpinWait.SpinUntil(() => index.Recent(new DirectoryInfo(history.FullName), 1).First().FullName == old, 3000),
                "append to a historical day updates rank");
            Require(Volatile.Read(ref told) > 0, "a transcript written is told to the agent");
        }
    }

    static void Summaries(string root) {
        var cache = new Antigravity.SummaryCache();
        string home = Path.Combine(root, "first"), other = Path.Combine(root, "second");
        var first = Antigravity.Summaries(cache, home, null).Single();
        first.Title = "changed by caller";
        Require(Antigravity.Summaries(cache, other, null).Single().Title == "second", "separate homes");
        Require(Antigravity.Summaries(cache, home, null).Single().Title == "first", "copy cached DB rows before overlays");
        File.WriteAllText(Path.Combine(home, "history.jsonl"), "{\"conversationId\":\"" + first.Id + "\",\"workspace\":\"C:\\\\new\"}\n");
        Require(Antigravity.Summaries(cache, home, null).Single().Folder == @"C:\new", "history changed independently of DB");
    }

    static void Headers(string root) {
        var cache = new FileReadCache<string>(2);
        string file = Path.Combine(root, "header.jsonl");
        File.WriteAllText(file, "header");
        int reads = 0;
        Func<string> load = () => { reads++; return File.ReadAllText(file); };
        for (int i = 0; i < 100; i++) cache.Read(new FileInfo(file), load);
        Require(reads == 1, "100 unchanged headers parsed once");
        File.AppendAllText(file, "2");
        Require(cache.Read(new FileInfo(file), load) == "header2" && reads == 2, "changed header parsed");
        var entries = new RecentEntries<string>(2);
        entries["one"] = "1"; entries["two"] = "2";
        string value;
        entries.TryGetValue("one", out value); entries["three"] = "3";
        Require(entries.TryGetValue("one", out value) && !entries.TryGetValue("two", out value), "least recently used entry evicted");
    }

    // After the first look at the locks, a conversation without one is free without asking the disk again: locks made
    // afterwards stay unseen until the next look, which proves no File.Exists per listed conversation.
    static void Owners(string root) {
        string codexHome = Path.Combine(root, "codex"), agyHome = Path.Combine(root, "agy");
        Directory.CreateDirectory(Path.Combine(codexHome, "thread-writer-locks"));
        Directory.CreateDirectory(Path.Combine(agyHome, "presence"));
        string codexBefore = Environment.GetEnvironmentVariable("CODEX_HOME"), agyBefore = Environment.GetEnvironmentVariable("AGY_HOME");
        Environment.SetEnvironmentVariable("CODEX_HOME", codexHome);
        Environment.SetEnvironmentVariable("AGY_HOME", agyHome);
        try {
            string first = Guid.NewGuid().ToString();
            File.WriteAllText(CodexSessions.LockPath(first), "");
            File.WriteAllText(AgySessions.LockPath(first), "");
            var codex = new CodexSessions();
            var agy = new AgySessions();
            Require(!codex.Get(first).Known && !agy.Get(first).Known, "before the first look a lock leaves the owner unknown");
            codex.Refresh();
            agy.Refresh();
            Require(SpinWait.SpinUntil(() => codex.Get(first).Known, 5000), "Codex locks looked at");
            Require(agy.Get(first).Known && !agy.Get(first).Live, "agy locks looked at");
            var later = Enumerable.Range(0, 500).Select(n => Guid.NewGuid().ToString()).ToArray();
            foreach (string id in later) { File.WriteAllText(CodexSessions.LockPath(id), ""); File.WriteAllText(AgySessions.LockPath(id), ""); }
            foreach (string id in later) {
                var c = codex.Get(id); var a = agy.Get(id);
                Require(c.Known && !c.Live && c.Host == "" && a.Known && !a.Live && a.Host == "", "500 conversations without a lock in the last look, read from memory");
            }
        } finally {
            Environment.SetEnvironmentVariable("CODEX_HOME", codexBefore);
            Environment.SetEnvironmentVariable("AGY_HOME", agyBefore);
        }
    }

    static void Watching() {
        var now = DateTime.UtcNow;
        Func<RelayLink> link = () => new RelayLink(new RelayEndpoint { Origin = "http://127.0.0.1:1", Password = "x" });
        var old = link();
        Require(!RelayLink.AnyWatching(new RelayLink[0], now) && !RelayLink.AnyWatching(new[] { old }, now), "no link that works: nobody looks");
        old.RecordSuccess(now);
        Require(RelayLink.AnyWatching(new[] { old }, now) && !old.WatchingKnown, "a relay that never says counts as looked at");
        Require(!old.NoteWatching(true), "the first answer of someone looking is not a new arrival");
        var one = link();
        one.RecordSuccess(now);
        Require(!one.NoteWatching(false) && !RelayLink.AnyWatching(new[] { one }, now), "a relay that says nobody looks");
        Require(!RelayLink.AnyWatching(new[] { one }, now.AddSeconds(60)), "a relay not heard from lately");
        Require(one.NoteWatching(true) && RelayLink.AnyWatching(new[] { one }, now), "someone begins to look");
        Require(!one.NoteWatching(true), "someone keeps looking: no new arrival");
        one.NoteWatching(false);
        one.MarkSessionsSent("[]", now);
        Require(!one.NeedsSessions("[]", now.AddSeconds(30)) && one.NeedsSessions("[]", now.AddSeconds(61)) && one.NeedsSessions("[1]", now.AddSeconds(1)),
            "unwatched link resends unchanged sessions every 60 s and changed sessions immediately");
        var unknown = link(); unknown.RecordSuccess(now);
        Require(RelayLink.AnyWatching(new[] { one, unknown }, now), "an earlier relay beside one nobody looks at");
        unknown.Dispose();
        Require(!RelayLink.AnyWatching(new[] { one, unknown }, now), "a closed link does not count");
        one.Dispose(); old.Dispose();
    }

    static void Cadence() {
        var now = DateTime.UtcNow;
        var last = now.AddSeconds(-60);
        Require(!TerminalAgent.ScanDue(false, now, last.AddSeconds(18), last), "nobody looks: the 18-second turn is skipped");
        Require(TerminalAgent.ScanDue(false, now, last.AddSeconds(18), now.AddSeconds(-TerminalAgent.IdleScanSeconds)), "nobody looks: once in five minutes");
        Require(TerminalAgent.ScanDue(false, now, DateTime.MinValue, now.AddSeconds(-1)), "a reading asked for at once (hook, operation, someone arriving)");
        Require(TerminalAgent.ScanDue(true, now, last.AddSeconds(18), last) && !TerminalAgent.ScanDue(true, now, now.AddSeconds(1), last), "someone looks: the usual turn");
        Require(TerminalAgent.ToolSeconds(false, DateTime.MinValue) == 30 && TerminalAgent.ToolSeconds(false, now) == TerminalAgent.IdleToolSeconds &&
            TerminalAgent.ToolSeconds(true, now) == 30, "program checks: first at once, then 30 s while looked at, 5 min otherwise");
        Require(TerminalAgent.ReportPause(true, false, false, false, true) == 6000 && TerminalAgent.ReportPause(true, false, false, false, false) == 2500 &&
            TerminalAgent.ReportPause(true, false, false, true, true) == 900 && TerminalAgent.ReportPause(true, false, true, false, true) == 250 &&
            TerminalAgent.ReportPause(true, true, false, false, true) == 25 && TerminalAgent.ReportPause(false, false, false, false, true) == 1000, "report pauses");
        Require(TerminalAgent.TickPause(false, false, false, true) == 5000 && TerminalAgent.TickPause(false, false, false, false) == 2000 &&
            TerminalAgent.TickPause(false, false, true, true) == 700 && TerminalAgent.TickPause(true, false, false, true) == 20, "tick pauses");
    }

    static int Main(string[] args) {
        try { Run(args[0]); return 0; }
        catch (Exception error) { Console.Error.WriteLine(error.Message + "\n" + error.StackTrace); return 1; }
    }
    static void Run(string root) {
        var now = DateTime.UtcNow;
        Require(TerminalAgent.ScanSeconds(false, now, now.AddHours(-1), DateTime.MinValue) == 18 &&
            TerminalAgent.ScanSeconds(true, now, DateTime.MinValue, DateTime.MinValue) == 5 &&
            TerminalAgent.ScanSeconds(false, now, now, DateTime.MinValue) == 5 &&
            TerminalAgent.ScanSeconds(false, now, DateTime.MinValue, now) == 5, "idle and active scan cadence");
        Require(!TerminalAgent.CheckListed(false, false, TimeSpan.FromSeconds(2)) &&
            TerminalAgent.CheckListed(false, true, TimeSpan.FromSeconds(2)) &&
            TerminalAgent.CheckListed(false, false, TimeSpan.FromSeconds(10)) &&
            !TerminalAgent.CheckListed(false, false, TimeSpan.FromSeconds(30), true) &&
            TerminalAgent.CheckListed(false, false, TimeSpan.FromSeconds(60), true) &&
            TerminalAgent.CheckListed(true, false, TimeSpan.Zero), "listed cadence and invalidation");
        Cadence(); Watching(); Owners(root);
        Routes(); Database(root); Commands(); CommandBatches(); LargeCommandBatch(); CommandLock();
        Quota(root); Directories(root); Summaries(root); Headers(root);
        Console.WriteLine("Idle backend checks passed: idle cadence, watching relays, lock owners, routes, SQLite/WAL, native processes, quotas, transcript directories, summaries, headers, LRU and scheduling.");
    }
}
