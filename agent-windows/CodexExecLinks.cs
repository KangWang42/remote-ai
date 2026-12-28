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
    // A shell invocation can start several workers. Preserve only identifiers and times,
    // never the command, environment or console output.
    sealed class ExecTrace {
        public Dictionary<string, long> Pending = new Dictionary<string, long>();
        public Dictionary<string, long[]> Receipts = new Dictionary<string, long[]>();
        public long Start, End;
        public string Folder = "", Said = "", State = "history";
        [ScriptIgnore] public bool Changed;
        internal bool Valid() {
            return Pending != null && Pending.Count <= 100 && Receipts != null && Receipts.Count <= 100
                && Receipts.Values.All(v => v != null && v.Length == 2) && Folder != null && Said != null
                && (State == "completed" || State == "history" || State == "interrupted");
        }
        internal ExecTrace Copy() {
            return new ExecTrace { Pending = new Dictionary<string,long>(Pending),
                Receipts = new Dictionary<string,long[]>(Receipts), Start = Start, End = End,
                Folder = Folder, Said = Said, State = State };
        }
    }
    readonly Dictionary<string, string> executions = new Dictionary<string, string>();
    static long EventTime(Map row) {
        DateTimeOffset time;
        return DateTimeOffset.TryParse(Text(row, "timestamp"), CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal, out time) ? (time.UtcTicks - 621355968000000000L) / 10000L : 0;
    }
    static bool Launch(string command) {
        return Regex.IsMatch(command, @"(?:^|[;&|(\n])\s*(?:nohup\s+)?codex(?:\.exe|\.cmd)?\s+exec(?=\s|$)", RegexOptions.IgnoreCase);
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
        if (parent ? !(line.Contains("\"tool_use\"") && line.IndexOf("codex", StringComparison.OrdinalIgnoreCase) >= 0
                    || cursor.Exec != null && cursor.Exec.Pending.Count > 0 && line.Contains("\"tool_result\""))
                : !(line.Contains("\"session_meta\"") || cursor.Exec != null && line.Contains("\"event_msg\"")
                    && (line.Contains("\"task_started\"") || line.Contains("\"task_complete\"") || line.Contains("\"turn_aborted\"")))) return;
        try {
            var row = reader.Deserialize<Map>(line);
            object obj;
            long time = EventTime(row);
            if (time <= 0) return;
            string type = Text(row, "type");
            var trace = cursor.Exec ?? new ExecTrace();
            if (!parent) {
                var p = row.TryGetValue("payload", out obj) ? obj as Map : null;
                if (type == "session_meta" && p != null && key == "codex:" + Text(p, "id") &&
                    Text(p, "source") == "exec" && Text(p, "originator") == "codex_exec" && !p.ContainsKey("parent_thread_id")) {
                    trace.Start = EventTime(p);
                    if (trace.Start <= 0) trace.Start = time;
                    trace.Folder = Transcripts.Tidy(Path.GetFileName(Text(p, "cwd").TrimEnd('\\','/')));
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
                            b.TryGetValue("input", out obj) && Launch(Text(obj as Map, "command"))) {
                        string id = Text(b, "id");
                        if (id.Length == 0 || id.Length > 160 || trace.Pending.Count >= 100) continue;
                        trace.Pending[id] = time;
                        trace.Changed = true;
                    } else if (type == "user" && Text(b, "type") == "tool_result") {
                        string id = Text(b, "tool_use_id");
                        long start;
                        if (!trace.Pending.TryGetValue(id, out start)) continue;
                        trace.Pending.Remove(id);
                        trace.Changed = true;
                        if (time < start || Text(b, "is_error") == "True" || !b.TryGetValue("content", out obj)) continue;
                        string output = obj as string ?? String.Join("\n", (obj as IEnumerable ?? new object[0]).OfType<Map>().Select(x => Text(x, "text")));
                        foreach (string session in SessionIds(output).Take(100)) {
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
        foreach (var p in entries.Where(x => x.Key.StartsWith("claude:") && x.Value.Exec != null)) {
            foreach (var receipt in p.Value.Exec.Receipts) {
                string key = "codex:" + receipt.Key;
                Entry worker;
                var window = receipt.Value;
                if (!entries.TryGetValue(key, out worker) || worker.Exec == null || worker.Exec.Start <= 0 ||
                    window == null || window.Length != 2 || worker.Exec.Start < window[0] || worker.Exec.Start > window[1]) continue;
                executions[key] = executions.ContainsKey(key) ? "" : p.Key.Substring("claude:".Length);
            }
        }
    }
    Link Execution(string key, bool live) {
        string parent;
        if (!executions.TryGetValue(key, out parent) || parent.Length == 0) return null;
        var trace = entries[key].Exec;
        if (trace == null) return null;
        return new Link { task_id = key.Substring("codex:".Length), parent_tool = "claude", parent_session = parent,
            title = String.IsNullOrEmpty(trace.Folder) ? "Codex 命令行任务" : trace.Folder,
            started = trace.Start, ended = trace.End, said = trace.Said,
            state = live && trace.End == 0 ? "running" : trace.State };
    }
}
}
