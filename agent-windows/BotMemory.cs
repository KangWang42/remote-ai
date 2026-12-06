using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// Persistent human-readable Bot / Team Leader memory store (`SOUL.md` + `MEMORY.md`)
/// with Orca-style silent-forget protection:
/// - `SOUL.md` and `MEMORY.md` live under `<dataDir>/memory/<scope>/` as plain UTF-8 Markdown.
/// - Facts stored as dated single lines (`- [YYYY-MM-DD] <fact>`) cannot be silently dropped
///   by an agent editing `MEMORY.md`; `ReconcileAfterTurn` restores any unapproved deletions
///   while preserving newly added facts. Explicit removal requires `Forget()`.
public sealed class BotMemory {
    readonly string rootDir;
    readonly object gate = new object();
    static readonly Regex SafeScope = new Regex(@"\A[A-Za-z0-9._-]{1,64}\z");
    static readonly Regex FactLine = new Regex(@"^\s*-\s*\[(\d{4}-\d{2}-\d{2})\]\s+(.+?)\s*$");

    public sealed class MemorySnapshot {
        public string Scope = "";
        public string Soul = "";
        public List<string> Facts = new List<string>();
        public int RestoredCount;
    }

    public BotMemory(string rootDir) {
        this.rootDir = rootDir;
    }

    string ScopeDir(string scope) {
        string clean = (scope ?? "").Trim();
        if (!SafeScope.IsMatch(clean)) throw new ArgumentException("记忆空间标识无效");
        return Path.Combine(rootDir, clean);
    }

    public MemorySnapshot EnsureInitialized(string scope, string defaultSoul = "") {
        lock (gate) {
            string dir = ScopeDir(scope);
            Directory.CreateDirectory(dir);
            string soulPath = Path.Combine(dir, "SOUL.md");
            string memPath = Path.Combine(dir, "MEMORY.md");
            if (!File.Exists(soulPath)) {
                string seed = String.IsNullOrWhiteSpace(defaultSoul)
                    ? "# Soul\n\n保持客观、严谨、可追溯，修改代码前先验证上下文与测试。\n"
                    : defaultSoul;
                File.WriteAllText(soulPath, seed, new UTF8Encoding(false));
            }
            if (!File.Exists(memPath)) {
                File.WriteAllText(memPath, "# Memory\n\n", new UTF8Encoding(false));
            }
            return ReadLocked(scope, dir);
        }
    }

    public List<string> Remember(string scope, string fact, DateTime? utcNow = null) {
        string text = (fact ?? "").Replace("\r", " ").Replace("\n", " ").Trim();
        if (text.Length == 0) throw new ArgumentException("记忆内容不能为空");
        if (text.Length > 500) text = text.Substring(0, 500);
        string date = (utcNow ?? DateTime.UtcNow).ToString("yyyy-MM-dd");
        string line = "- [" + date + "] " + text;

        lock (gate) {
            string dir = ScopeDir(scope);
            EnsureInitialized(scope);
            var existing = ReadFactsLocked(dir);
            if (!existing.Any(f => String.Equals(StripDate(f), text, StringComparison.Ordinal))) {
                existing.Add(line);
                WriteFactsAndLedgerLocked(dir, existing);
            }
            return existing;
        }
    }

    public bool Forget(string scope, string factOrSubstring) {
        string target = (factOrSubstring ?? "").Trim();
        if (target.Length == 0) return false;
        lock (gate) {
            string dir = ScopeDir(scope);
            if (!Directory.Exists(dir)) return false;
            var existing = ReadFactsLocked(dir);
            var kept = existing.Where(f =>
                !String.Equals(f, target, StringComparison.Ordinal)
                && !String.Equals(StripDate(f), target, StringComparison.Ordinal)
                && f.IndexOf(target, StringComparison.OrdinalIgnoreCase) < 0).ToList();
            if (kept.Count == existing.Count) return false;
            WriteFactsAndLedgerLocked(dir, kept);
            return true;
        }
    }

    /// Reconciles `MEMORY.md` against the protected ledger after an agent turn ends:
    /// restores any facts removed without calling `Forget()`, while accepting newly appended facts.
    public MemorySnapshot ReconcileAfterTurn(string scope) {
        lock (gate) {
            string dir = ScopeDir(scope);
            if (!Directory.Exists(dir)) return EnsureInitialized(scope);
            var ledger = ReadLedgerLocked(dir);
            var current = ReadFactsLocked(dir);
            var currentBodies = new HashSet<string>(current.Select(StripDate), StringComparer.Ordinal);
            int restored = 0;
            var merged = new List<string>(current);
            foreach (string protectedLine in ledger) {
                if (!currentBodies.Contains(StripDate(protectedLine))) {
                    merged.Add(protectedLine);
                    currentBodies.Add(StripDate(protectedLine));
                    restored++;
                }
            }
            if (restored > 0 || merged.Count != ledger.Count) {
                WriteFactsAndLedgerLocked(dir, merged);
            }
            var snap = ReadLocked(scope, dir);
            snap.RestoredCount = restored;
            return snap;
        }
    }

    MemorySnapshot ReadLocked(string scope, string dir) {
        string soulPath = Path.Combine(dir, "SOUL.md");
        string soul = File.Exists(soulPath) ? File.ReadAllText(soulPath, new UTF8Encoding(false)) : "";
        return new MemorySnapshot { Scope = scope, Soul = soul, Facts = ReadFactsLocked(dir) };
    }

    static List<string> ReadFactsLocked(string dir) {
        string memPath = Path.Combine(dir, "MEMORY.md");
        var facts = new List<string>();
        if (!File.Exists(memPath)) return facts;
        foreach (string raw in File.ReadAllLines(memPath, new UTF8Encoding(false))) {
            var m = FactLine.Match(raw);
            if (m.Success) facts.Add("- [" + m.Groups[1].Value + "] " + m.Groups[2].Value.Trim());
        }
        return facts;
    }

    static List<string> ReadLedgerLocked(string dir) {
        string ledgerPath = Path.Combine(dir, ".memory-ledger.txt");
        if (!File.Exists(ledgerPath)) return ReadFactsLocked(dir);
        return File.ReadAllLines(ledgerPath, new UTF8Encoding(false)).Where(l => FactLine.IsMatch(l)).ToList();
    }

    static void WriteFactsAndLedgerLocked(string dir, List<string> facts) {
        var utf8 = new UTF8Encoding(false);
        string content = "# Memory\n\n" + (facts.Count > 0 ? String.Join("\n", facts) + "\n" : "");
        string memPath = Path.Combine(dir, "MEMORY.md");
        string tmp = memPath + ".tmp";
        File.WriteAllText(tmp, content, utf8);
        if (File.Exists(memPath)) File.Replace(tmp, memPath, null);
        else File.Move(tmp, memPath);

        string ledgerPath = Path.Combine(dir, ".memory-ledger.txt");
        string ltmp = ledgerPath + ".tmp";
        File.WriteAllText(ltmp, String.Join("\n", facts) + (facts.Count > 0 ? "\n" : ""), utf8);
        if (File.Exists(ledgerPath)) File.Replace(ltmp, ledgerPath, null);
        else File.Move(ltmp, ledgerPath);
    }

    static string StripDate(string line) {
        var m = FactLine.Match(line ?? "");
        return m.Success ? m.Groups[2].Value.Trim() : (line ?? "").Trim();
    }
}
}
