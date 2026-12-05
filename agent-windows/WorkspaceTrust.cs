using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Pre-writes workspace trust records for supported CLI tools before spawning a terminal in a project folder
/// explicitly authorized by the user. Prevents first-launch "Do you trust this folder?" menus from swallowing
/// initial prompts while preserving each tool's approval and sandbox policies.
public static class WorkspaceTrust {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
    static readonly object WriteGate = new object();

    /// Best-effort preflight workspace trust grant. Never throws on missing or unreadable configs.
    public static bool EnsureTrusted(string tool, string folder, string homeOverride = null) {
        if (String.IsNullOrWhiteSpace(tool) || String.IsNullOrWhiteSpace(folder)) return false;
        string abs;
        try { abs = Path.GetFullPath(folder).TrimEnd('\\', '/'); }
        catch (Exception) { return false; }
        if (abs.Length == 0) return false;
        string home = !String.IsNullOrWhiteSpace(homeOverride) ? homeOverride : Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        if (String.IsNullOrWhiteSpace(home)) return false;

        try {
            lock (WriteGate) {
                switch (tool) {
                    case "agy": return TrustAntigravity(abs, home);
                    case "cursor": return TrustCursor(abs, home);
                    case "copilot": return TrustCopilot(abs, home);
                    case "kimi": return TrustKimi(abs, home);
                    case "codex": return TrustCodex(abs, homeOverride);
                    case "claude": return TrustClaude(abs, home);
                    default: return false;
                }
            }
        } catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (ArgumentException) { return false; }
        catch (InvalidOperationException) { return false; }
    }

    static bool TrustAntigravity(string absPath, string home) {
        string dir = Path.Combine(home, ".gemini", "antigravity-cli");
        string file = Path.Combine(dir, "settings.json");
        var cfg = ReadJsonObject(file);
        if (cfg == null) return false;
        var list = ToStringList(cfg, "trustedWorkspaces");
        if (list.Any(e => SamePath(e, absPath))) return false;
        list.Add(absPath);
        cfg["trustedWorkspaces"] = list.ToArray();
        WriteAtomic(file, Json.Serialize(cfg) + "\n");
        return true;
    }

    static bool TrustCursor(string absPath, string home) {
        string slug = CursorSlug(absPath);
        if (slug.Length == 0) return false;
        string file = Path.Combine(home, ".cursor", "projects", slug, ".workspace-trusted");
        if (File.Exists(file)) return false;
        var payload = new Dictionary<string, object> {
            { "trustedAt", DateTime.UtcNow.ToString("o") },
            { "workspacePath", absPath }
        };
        WriteAtomic(file, Json.Serialize(payload) + "\n");
        return true;
    }

    static bool TrustCopilot(string absPath, string home) {
        string envHome = Environment.GetEnvironmentVariable("COPILOT_HOME");
        string dir = !String.IsNullOrWhiteSpace(envHome) && Path.IsPathRooted(envHome.Trim()) ? envHome.Trim() : Path.Combine(home, ".copilot");
        string file = Path.Combine(dir, "config.json");
        var cfg = ReadJsonObject(file);
        if (cfg == null) return false;
        var list = ToStringList(cfg, "trustedFolders");
        if (list.Any(e => SamePath(e, absPath))) return false;
        list.Add(absPath);
        cfg["trustedFolders"] = list.ToArray();
        WriteAtomic(file, Json.Serialize(cfg) + "\n");
        return true;
    }

    static bool TrustKimi(string absPath, string home) {
        string envHome = Environment.GetEnvironmentVariable("KIMI_CODE_HOME");
        string dir = !String.IsNullOrWhiteSpace(envHome) && Path.IsPathRooted(envHome.Trim()) ? envHome.Trim() : Path.Combine(home, ".kimi-code");
        string key = KimiTrustKey(absPath);
        string file = Path.Combine(dir, "workspace-trust", key);
        if (File.Exists(file)) return false;
        long ms = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        var payload = new Dictionary<string, object> { { "root", absPath }, { "trustedAt", ms } };
        WriteAtomic(file, Json.Serialize(payload));
        return true;
    }

    static bool TrustClaude(string absPath, string home) {
        string envDir = Environment.GetEnvironmentVariable("CLAUDE_CONFIG_DIR");
        string file = !String.IsNullOrWhiteSpace(envDir) && Path.IsPathRooted(envDir.Trim())
            ? Path.Combine(envDir.Trim(), ".claude.json")
            : Path.Combine(home, ".claude.json");
        var cfg = ReadJsonObject(file);
        if (cfg == null) return false;
        object rawProjects;
        Dictionary<string, object> projects = cfg.TryGetValue("projects", out rawProjects) ? rawProjects as Dictionary<string, object> : null;
        if (projects == null) { projects = new Dictionary<string, object>(); cfg["projects"] = projects; }
        object rawEntry;
        Dictionary<string, object> entry = projects.TryGetValue(absPath, out rawEntry) ? rawEntry as Dictionary<string, object> : null;
        if (entry != null && true.Equals(entry.ContainsKey("hasTrustDialogAccepted") ? entry["hasTrustDialogAccepted"] : null)) return false;
        if (entry == null) { entry = new Dictionary<string, object>(); projects[absPath] = entry; }
        entry["hasTrustDialogAccepted"] = true;
        WriteAtomic(file, Json.Serialize(cfg) + "\n");
        return true;
    }

    static bool TrustCodex(string absPath, string homeOverride) {
        string codexHome = !String.IsNullOrWhiteSpace(homeOverride) ? Path.Combine(homeOverride, ".codex") : CodexSessions.Home;
        string file = Path.Combine(codexHome, "config.toml");
        string existing = File.Exists(file) ? File.ReadAllText(file, Encoding.UTF8) : "";
        string escaped = absPath.Replace("\\", "\\\\").Replace("\"", "\\\"");
        string header = "[projects.\"" + escaped + "\"]";
        if (existing.IndexOf(header, StringComparison.OrdinalIgnoreCase) >= 0) return false;
        string block = (existing.Length > 0 && !existing.EndsWith("\n", StringComparison.Ordinal) ? "\n" : "")
            + (existing.Length > 0 ? "\n" : "")
            + header + "\ntrust_level = \"trusted\"\n";
        WriteAtomic(file, existing + block);
        return true;
    }

    public static string CursorSlug(string absPath) {
        string cleaned = (absPath ?? "").Replace('\\', '/').TrimEnd('/');
        if (cleaned.Length == 0) return "";
        cleaned = Regex.Replace(cleaned, @"^([A-Za-z]):/", m => m.Groups[1].Value.ToLowerInvariant() + "-");
        cleaned = Regex.Replace(cleaned.TrimStart('/'), @"[^A-Za-z0-9._-]+", "-").Trim('-');
        return cleaned;
    }

    public static string KimiTrustKey(string absPath) {
        string slashed = (absPath ?? "").Replace('\\', '/').TrimEnd('/');
        string normalized = Regex.IsMatch(slashed, @"^(?:[A-Za-z]:/|//)") ? slashed.ToLowerInvariant() : slashed;
        string last = normalized.Split('/').LastOrDefault() ?? "";
        string slug = Regex.Replace(last.ToLowerInvariant(), @"[^a-z0-9._-]+", "-").Trim('-');
        if (slug.Length > 40) slug = slug.Substring(0, 40).Trim('-');
        if (slug.Length == 0 || slug == "." || slug == "..") slug = "workspace";
        using (var sha = SHA256.Create()) {
            byte[] hash = sha.ComputeHash(Utf8NoBom.GetBytes(normalized));
            string hex = BitConverter.ToString(hash).Replace("-", "").ToLowerInvariant().Substring(0, 12);
            return "wd_" + slug + "_" + hex;
        }
    }

    static bool SamePath(string a, string b) {
        try { return String.Equals(Path.GetFullPath(a ?? "").TrimEnd('\\', '/'), Path.GetFullPath(b ?? "").TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase); }
        catch (Exception) { return String.Equals((a ?? "").TrimEnd('\\', '/'), (b ?? "").TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase); }
    }

    static Dictionary<string, object> ReadJsonObject(string path) {
        if (!File.Exists(path)) return new Dictionary<string, object>();
        string raw = File.ReadAllText(path, Encoding.UTF8).TrimStart('\uFEFF');
        if (raw.Trim().Length == 0) return new Dictionary<string, object>();
        try { return Json.Deserialize<Dictionary<string, object>>(raw); }
        catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }
    }

    static List<string> ToStringList(Dictionary<string, object> obj, string key) {
        var list = new List<string>();
        object raw;
        var items = obj.TryGetValue(key, out raw) ? raw as IEnumerable : null;
        if (items == null || raw is string) return list;
        foreach (object one in items) {
            string s = one as string;
            if (!String.IsNullOrEmpty(s)) list.Add(s);
        }
        return list;
    }

    static void WriteAtomic(string path, string content) {
        string dir = Path.GetDirectoryName(path);
        if (!String.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        string tmp = path + "." + Guid.NewGuid().ToString("N").Substring(0, 8) + ".tmp";
        File.WriteAllText(tmp, content, Utf8NoBom);
        try {
            if (File.Exists(path)) File.Replace(tmp, path, null);
            else File.Move(tmp, path);
        } finally {
            if (File.Exists(tmp)) try { File.Delete(tmp); } catch (IOException) { }
        }
    }
}
}
