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
        int self = Process.GetCurrentProcess().Id, reads = 0;
        var cache = new ProcessCommands(pid => { if (pid == self) reads++; return "example"; });
        var first = ProcessSnapshot.Capture(cache).Entries.Single(p => p.Pid == self);
        Require(first.Started > 0 && first.Name == "node" && first.CommandLine == "example", "native process selection");
        ProcessSnapshot.Capture(cache);
        Require(reads == 1, "stable process command queried once across captures");
        cache.Read(self, first.Started + 1);
        cache.Retain(new HashSet<int>());
        cache.Read(self, first.Started + 1);
        Require(reads == 3, "PID reuse and exit clear the cached identity");
    }

    static void Quota(string root) {
        var q = new Quotas(root);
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
        using (var index = new TranscriptDirectories("rollout-*.jsonl")) {
            index.Watch(history.FullName);
            var first = index.Recent(history, 2).ToArray();
            Require(first.Length == 2 && first[0].Name == "rollout-flat.jsonl", "flat plus date buckets");
            var again = index.Recent(new DirectoryInfo(history.FullName), 2).ToArray();
            Require(Object.ReferenceEquals(first[1], again[1]), "unchanged day list reused");
            File.AppendAllText(old, "new turn");
            File.SetLastWriteTimeUtc(old, DateTime.UtcNow.AddSeconds(1));
            Require(SpinWait.SpinUntil(() => index.Recent(new DirectoryInfo(history.FullName), 1).First().FullName == old, 3000),
                "append to a historical day updates rank");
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
            TerminalAgent.CheckListed(true, false, TimeSpan.Zero), "listed cadence and invalidation");
        Routes(); Database(root); Commands(); Quota(root); Directories(root); Summaries(root); Headers(root);
        Console.WriteLine("Idle backend checks passed: routes, SQLite/WAL, native processes, quotas, transcript directories, summaries, headers, LRU and scheduling.");
    }
}
