using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace RemoteCli {
internal sealed partial class TaskLinks {
    // Keep hashes of launch arguments. Never open a shell-supplied path.
    sealed class ExecTrace {
        public Dictionary<string, long> Pending = new Dictionary<string, long>();
        public Dictionary<string, long[]> Receipts = new Dictionary<string, long[]>();
        public Dictionary<string, string[]> Hints = new Dictionary<string, string[]>();
        public Dictionary<string, long[]> Redirects = new Dictionary<string, long[]>();
        public string DirectoryHash = "", Signature = "";
        public long Start, End;
        public string Folder = "", Said = "", State = "history";
        [ScriptIgnore] public bool Changed;
        internal bool Valid() {
            return Pending != null && Pending.Count <= 100 && Receipts != null && Receipts.Count <= 100
                && Hints != null && Hints.Count <= 100 && Hints.Values.All(v => v != null && v.Length <= 16 && v.All(s => !String.IsNullOrEmpty(s)))
                && Redirects != null && Redirects.Count <= 100 && Redirects.Values.All(v => v != null && v.Length == 2)
                && DirectoryHash != null && Signature != null
                && Receipts.Values.All(v => v != null && v.Length == 2) && Folder != null && Said != null
                && (State == "completed" || State == "history" || State == "interrupted");
        }
        internal ExecTrace Copy() {
            return new ExecTrace { Pending = new Dictionary<string,long>(Pending),
                Hints = new Dictionary<string,string[]>(Hints), Redirects = new Dictionary<string,long[]>(Redirects),
                DirectoryHash = DirectoryHash, Signature = Signature,
                Receipts = new Dictionary<string,long[]>(Receipts), Start = Start, End = End,
                Folder = Folder, Said = Said, State = State };
        }
    }
    readonly Dictionary<string, string> executions = new Dictionary<string, string>();
    static long EventTime(Map row, string field = "timestamp") {
        DateTimeOffset time;
        return DateTimeOffset.TryParse(Text(row, field), CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal, out time) ? (time.UtcTicks - 621355968000000000L) / 10000L : 0;
    }
    static readonly Regex Launch = new Regex(@"(?:^|[;&|(\n])\s*(?:nohup\s+)?codex(?:\.exe|\.cmd)?\s+exec(?=\s|$)", RegexOptions.IgnoreCase);
    static string DirectoryHash(string path) {
        return Regex.IsMatch(path, @"^[A-Za-z]:[\\/]") && path.IndexOfAny(new[] {'$', '`', '%'}) < 0
            ? Digest(path.Replace('/', '\\').TrimEnd('\\').ToUpperInvariant()) : "";
    }
    // Only literal, quoted prompts, with optional expansion of a simple Bash for-loop.
    // All three must agree: directory, first user request and launch window.
    static IEnumerable<string> RedirectHints(string command, string cwd, bool bash) {
        if (command.Length > 65536) yield break;
        foreach (Match launch in Launch.Matches(command).Cast<Match>().Take(16)) {
            int at = launch.Index + launch.Length;
            string args = command.Substring(at, Math.Min(8192, command.Length - at)).Split('\n',';','&','|')[0];
            var prompt = Regex.Match(args, @"\s(?:""([^""`\r\n]{1,4096})""|'([^'\r\n]{1,4096})')\s*(?:<\s*/dev/null\s*)?(?:[12]?>{1,2})\s*[^>\s]");
            if (!prompt.Success) continue;
            string options = args.Substring(0, prompt.Index);
            var dir = Regex.Match(options, @"(?:^|\s)(?:-C|--cd)(?:\s+|=)(?:""([^""]+)""|'([^']+)'|([^\s""']+))(?=\s|$)");
            if (!dir.Success && Regex.IsMatch(command, @"(?:^|[;&|(\n])\s*cd\s|(?:-C|--cd)[\s=]")) continue;
            string hash = DirectoryHash(dir.Success ? dir.Groups[1].Value + dir.Groups[2].Value + dir.Groups[3].Value : cwd);
            if (hash.Length == 0) continue;
            string text = prompt.Groups[1].Value + prompt.Groups[2].Value;
            if (prompt.Groups[2].Success || !text.Contains("$")) {
                yield return Digest(hash + "\n" + text.Trim());
                continue;
            }
            if (!bash) continue;
            var loop = Regex.Match(command.Substring(0, launch.Index), @"\bfor\s+([A-Za-z_]\w*)\s+in\s+([A-Za-z0-9_. -]{1,256});\s*do\s*$");
            if (!loop.Success) continue;
            string variable = loop.Groups[1].Value;
            foreach (string item in loop.Groups[2].Value.Split(new[] {' '}, StringSplitOptions.RemoveEmptyEntries).Take(16)) {
                string expanded = Regex.Replace(text, @"\$(?:\{" + variable + @"\}|" + variable + @"(?!\w))", item);
                if (!expanded.Contains("$")) yield return Digest(hash + "\n" + expanded.Trim());
            }
        }
    }
    static IEnumerable<string> SessionIds(string output) {
        foreach (string line in output.Split('\n')) {
            string s = line.Trim();
            if (s.StartsWith("session id:", StringComparison.OrdinalIgnoreCase)) s = s.Substring(11).Trim();
            else if (s.StartsWith("{") && s.Contains("\"thread.started\"")) {
                if (!Regex.IsMatch(s, @"""type""\s*:\s*""thread\.started""")) continue;
                s = Transcripts.JsonText(s, @"""thread_id""\s*:\s*", false);
            } else continue;
            Guid id;
            if (Guid.TryParseExact(s, "D", out id)) yield return id.ToString();
        }
    }
    static void TraceExecution(string key, string line, JavaScriptSerializer reader, Entry cursor) {
        bool parent = key.StartsWith("claude:");
        if (parent ? !(line.Contains("\"tool_use\"") && (line.IndexOf("codex", StringComparison.OrdinalIgnoreCase) >= 0 || line.IndexOf("agy", StringComparison.OrdinalIgnoreCase) >= 0)
                    || cursor.Exec != null && cursor.Exec.Pending.Count > 0 && line.Contains("\"tool_result\""))
                : !(line.Contains("\"session_meta\"") || cursor.Exec != null && (cursor.Exec.Signature.Length == 0 && line.Contains("\"user\"")
                    || line.Contains("\"event_msg\"") && (line.Contains("\"task_started\"") || line.Contains("\"task_complete\"") || line.Contains("\"turn_aborted\""))))) return;
        try {
            var row = reader.Deserialize<Map>(line);
            object obj;
            long time = EventTime(row);
            string type = Text(row, "type");
            var trace = cursor.Exec ?? new ExecTrace();
            if (!parent && type == "response_item" && trace.DirectoryHash.Length > 0 && trace.Signature.Length == 0) {
                string request = Transcripts.FirstRequest(line, "codex");
                if (request.Length == 0 || request.StartsWith("<")) return;
                trace.Signature = Digest(trace.DirectoryHash + "\n" + request);
                var task = Regex.Match(request, @"\bTASK[_-][A-Za-z0-9_-]{1,40}\.md\b", RegexOptions.IgnoreCase);
                if (task.Success) trace.Folder = task.Value;
                trace.Changed = true;
                return;
            }
            if (time <= 0) return;
            if (!parent) {
                var p = row.TryGetValue("payload", out obj) ? obj as Map : null;
                if (type == "session_meta" && p != null && key == "codex:" + Text(p, "id") &&
                    Text(p, "source") == "exec" && Text(p, "originator") == "codex_exec" && !p.ContainsKey("parent_thread_id")) {
                    trace.Start = EventTime(p);
                    if (trace.Start <= 0) trace.Start = time;
                    trace.Folder = Transcripts.Tidy(Path.GetFileName(Text(p, "cwd").TrimEnd('\\','/')));
                    trace.DirectoryHash = DirectoryHash(Text(p, "cwd"));
                } else if (type == "event_msg" && trace.Start > 0 && time >= trace.Start) {
                    string ev = Text(p, "type");
                    if (ev != "task_complete" && ev != "turn_aborted" && ev != "task_started") return;
                    trace.End = ev == "task_started" ? 0 : time;
                    trace.State = ev == "task_complete" ? "completed" : ev == "turn_aborted" ? "interrupted" : "history";
                } else return;
                trace.Changed = true;
            } else {
                var m = row.TryGetValue("message", out obj) ? obj as Map : null;
                if (m == null || !m.TryGetValue("content", out obj) || !(obj is IEnumerable) || obj is string) return;
                foreach (var b in ((IEnumerable)obj).OfType<Map>()) {
                    if (type == "assistant" && Text(b, "type") == "tool_use" &&
                            (Text(b,"name") == "Bash" || Text(b,"name") == "PowerShell") &&
                            b.TryGetValue("input", out obj)) {
                        string id = Text(b, "id");
                        if (id.Length == 0 || id.Length > 160 || trace.Pending.Count >= 100) continue;
                        string command = Text(obj as Map, "command");
                        var agy = AgyHints(command, Text(row, "cwd")).ToArray();
                        if (!Launch.IsMatch(command) && agy.Length == 0) continue;
                        trace.Pending[id] = time;
                        var hints = agy.Concat(RedirectHints(command, Text(row, "cwd"), Text(b,"name") == "Bash")).Take(16).ToArray();
                        if (hints.Length > 0) trace.Hints[id] = hints;
                        trace.Changed = true;
                    } else if (type == "user" && Text(b, "type") == "tool_result") {
                        string id = Text(b, "tool_use_id");
                        long start;
                        if (!trace.Pending.TryGetValue(id, out start)) continue;
                        trace.Pending.Remove(id);
                        string[] hints;
                        trace.Hints.TryGetValue(id, out hints);
                        trace.Hints.Remove(id);
                        trace.Changed = true;
                        if (time < start || Text(b, "is_error") == "True" || !b.TryGetValue("content", out obj)) continue;
                        string output = obj as string ?? String.Join("\n", (obj as IEnumerable ?? new object[0]).OfType<Map>().Select(x => Text(x, "text")));
                        var sessions = SessionIds(output).Take(100).ToArray();
                        if (hints != null) RememberHints(trace, hints, start, time, sessions.Length > 0);
                        foreach (string session in sessions) {
                            // A later `exec resume` reports the same id, long after session_meta.
                            if (trace.Receipts.ContainsKey(session)) continue;
                            if (trace.Receipts.Count >= 100) trace.Receipts.Remove(trace.Receipts.OrderBy(x => x.Value[1]).First().Key);
                            trace.Receipts[session] = new[] { start, time };
                        }
                    }
                }
            }
            if (trace.Changed) cursor.Exec = trace;
        } catch (ArgumentException) { } catch (InvalidOperationException) { } catch (FormatException) { }
    }
    void MatchExecutions() {
        executions.Clear();
        var candidates = entries.Where(x => x.Value.Exec != null && x.Value.Exec.Signature.Length > 0)
            .ToLookup(x => x.Value.Exec.Signature);
        var inferred = new Dictionary<string,string>();
        foreach (var p in entries.Where(x => x.Value.Exec != null && (x.Key.StartsWith("claude:") || x.Key.StartsWith("codex:")))) {
            foreach (var hint in p.Value.Exec.Redirects) {
                var hits = candidates[hint.Key].Where(x => x.Value.Exec.Start >= hint.Value[0] && x.Value.Exec.Start <= hint.Value[1]).Take(2).ToArray();
                if (hits.Length != 1) continue;
                string child = hits[0].Key;
                inferred[child] = inferred.ContainsKey(child) ? "" : p.Key;
            }
            foreach (var receipt in p.Value.Exec.Receipts) {
                string key = "codex:" + receipt.Key;
                Entry worker;
                var window = receipt.Value;
                if (!entries.TryGetValue(key, out worker) || worker.Exec == null || worker.Exec.Start <= 0 ||
                    window == null || window.Length != 2 || worker.Exec.Start < window[0] || worker.Exec.Start > window[1]) continue;
                executions[key] = executions.ContainsKey(key) ? "" : p.Key;
            }
        }
        foreach (var pair in inferred) if (!executions.ContainsKey(pair.Key)) executions[pair.Key] = pair.Value;
    }
    Link Execution(string key, bool live) {
        string parent;
        if (!executions.TryGetValue(key, out parent) || parent.Length == 0) return null;
        var trace = entries[key].Exec;
        if (trace == null) return null;
        int split = parent.IndexOf(':');
        return new Link { task_id = key.Substring(key.IndexOf(':') + 1), parent_tool = parent.Substring(0, split), parent_session = parent.Substring(split + 1),
            title = String.IsNullOrEmpty(trace.Folder) ? "命令行任务" : trace.Folder,
            started = trace.Start, ended = live && key.StartsWith("agy:") ? 0 : trace.End, said = trace.Said,
            state = live && (trace.End == 0 || key.StartsWith("agy:")) ? "running" : trace.State };
    }
}
}
