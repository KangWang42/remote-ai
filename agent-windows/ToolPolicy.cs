using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Per computer. Detection never runs the program or inspects account files.
public sealed class ToolPolicy {
    readonly object gate = new object();
    readonly string file;
    readonly Func<string, string> find;
    Dictionary<string, string> modes = new Dictionary<string, string>();
    readonly Dictionary<string, DateTime> signedOut = new Dictionary<string, DateTime>();
    public ToolPolicy(string folder, Func<string, string> find) {
        this.find = find;
        file = Path.Combine(folder, "tool-policy.json");
        if (!File.Exists(file)) return;
        try {
            var saved = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(file)) as Dictionary<string, object>;
            if (saved != null) foreach (var item in saved) {
                string mode = item.Value as string;
                if (Valid(item.Key, mode)) modes[item.Key] = mode;
            }
        } catch (ArgumentException) { }
          catch (InvalidOperationException) { }
          catch (IOException) { }
          catch (UnauthorizedAccessException) { }
    }
    static bool Valid(string tool, string mode) {
        Tool kind = Tool.Of(tool);
        return kind != null && kind.Converses && (mode == "auto" || mode == "manual" || mode == "off");
    }
    public static bool Installed(string path) {
        if (!File.Exists(path)) return false;
        if (!path.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase)) return true;
        // npm's node.exe need not be adjacent. Only the script under node_modules is required.
        try {
            foreach (string line in File.ReadLines(path)) {
                Match target = Regex.Match(line, @"%(?:dp0%|~dp0)[\\/]*(node_modules[\\/][^""\r\n]+)", RegexOptions.IgnoreCase);
                if (target.Success) return File.Exists(Path.Combine(Path.GetDirectoryName(path), target.Groups[1].Value));
            }
            return true;
        } catch (IOException) { return false; }
          catch (UnauthorizedAccessException) { return false; }
    }
    public static string DefaultMode(string tool) {
        return tool == "claude" || tool == "codex" || tool == "agy" ? "auto" : "manual";
    }
    public string Mode(string tool) {
        string mode;
        lock (gate) return modes.TryGetValue(tool, out mode) ? mode : DefaultMode(tool);
    }
    public void Change(string tool, string mode) {
        if (!Valid(tool, mode))
            throw new ArgumentException("请选择工具和使用方式");
        lock (gate) {
            var next = new Dictionary<string, string>(modes);
            next[tool] = mode;
            File.WriteAllText(file + ".tmp", new JavaScriptSerializer().Serialize(next));
            if (File.Exists(file)) File.Replace(file + ".tmp", file, null); else File.Move(file + ".tmp", file);
            modes = next;
        }
    }
    // Only a tool's own turn error is evidence. Neither quota failures nor a generic HTTP 401 qualify.
    public void Observe(string tool, string outcome, string error) {
        lock (gate) {
            if (outcome == "done") signedOut.Remove(tool);
            else if (outcome == "failed" && Regex.IsMatch(error ?? "", @"\b(?:not logged in|login required|please log in|not signed in|authentication_required)\b|未登录|请先登录", RegexOptions.IgnoreCase))
                signedOut[tool] = DateTime.UtcNow.AddMinutes(5);
        }
    }
    public string State(string tool) {
        if (Tool.Of(tool) == null || find(tool) == null) return "missing";
        DateTime until;
        lock (gate) return signedOut.TryGetValue(tool, out until) && until > DateTime.UtcNow ? "signed_out" : "ready";
    }
    public bool Allows(string tool, bool automatic = false) {
        string mode = Mode(tool);
        return automatic ? mode == "auto" && State(tool) == "ready" : mode != "off" && State(tool) != "missing";
    }
    public string Automatic(string tool) { return Allows(tool, true) ? find(tool) : null; }
    public string[] Chats(bool automatic) {
        return Tool.All.Where(t => t.Chats && Allows(t.Name, automatic)).Select(t => t.Name).ToArray();
    }
    public string Refusal(string tool, bool automatic) {
        string mode = Mode(tool), state = State(tool);
        string reason = mode == "off" ? "已停用，请先在设置中启用" : state == "missing" ? "未安装，请先安装" :
            automatic && state == "signed_out" ? "未登录，请先在电脑上登录" : automatic && mode != "auto" ? "仅限手动使用" : "";
        if (reason == "") return null;
        var others = Chats(automatic).Where(t => t != tool && State(t) == "ready").Select(Tool.LabelOf).ToArray();
        return (Tool.Of(tool) == null ? "该工具" : Tool.LabelOf(tool)) + reason + (others.Length > 0 ? "，或改用 " + String.Join("、", others) : "，请留在当前对话");
    }
    public string Require(string tool, bool automatic = false) {
        string why = Refusal(tool, automatic);
        if (why != null) throw new ArgumentException(why);
        return find(tool);
    }
    public Dictionary<string, object> Report() {
        return Tool.All.Where(t => t.Converses).ToDictionary(t => t.Name,
            t => (object)new { mode = Mode(t.Name), state = State(t.Name) });
    }
    // Known primary headroom first, missing readings last. Never let workload or specialty invert tiers.
    public static double Usage(Quotas.Window[] windows) {
        long now = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
        return (windows ?? new Quotas.Window[0]).Where(w => String.IsNullOrEmpty(w.Group) && (w.Resets <= 0 || w.Resets > now))
            .Select(w => w.Used).DefaultIfEmpty(Double.NaN).Max();
    }
    public static int Rank(double used) { return Double.IsNaN(used) ? 1 : used >= 99.5 ? 2 : 0; }
}
}
