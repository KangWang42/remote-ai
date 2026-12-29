using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace RemoteCli {
internal sealed partial class TaskLinks {
    // A CLI workspace can arrive in the summary database after the transcript.
    static string TraceVersion(string tool, bool exec, string workspace) {
        if (tool == "agy") return "agy1:" + DirectoryHash(workspace) + ":";
        if (tool == "codex" && !exec) return "shell1:";
        return tool == "claude" || tool == "codex" ? "exec3:" : "";
    }

    static readonly Regex AgyPrint = new Regex(
        @"(?:^|[;&|(\n])\s*(?:timeout\s+\d+s?\s+)?(?:nohup\s+)?agy(?:\.exe|\.cmd)?\s+(?:--print|--prompt|-p)\s+(?:""([^""`$\r\n]{1,4096})""|'([^'\r\n]{1,4096})')(?=\s|$|[;&|)])",
        RegexOptions.IgnoreCase);
    static readonly Regex ChangeDirectory = new Regex(
        @"(?:^|[;&(\n])\s*cd\s+(?:""([^""]+)""|'([^']+)'|([^\s;&|]+))\s*(?=[;&\n]|$)", RegexOptions.IgnoreCase);

    // Resolve only simple literal cd statements, without touching the filesystem.
    static string ShellDirectory(string prefix, string cwd) {
        foreach (Match cd in ChangeDirectory.Matches(prefix)) {
            string dir = cd.Groups[1].Value + cd.Groups[2].Value + cd.Groups[3].Value;
            dir = Regex.Replace(dir, @"^/([a-zA-Z])/", "$1:/");
            if (DirectoryHash(dir).Length > 0) cwd = dir;
            else if (Regex.IsMatch(dir, @"^[\w.-]+$") && dir != "." && dir != "..") cwd = Path.Combine(cwd, dir);
            else return "";
        }
        return DirectoryHash(cwd);
    }
    static IEnumerable<string> AgyHints(string command, string cwd) {
        if (command.Length > 65536) yield break;
        foreach (Match call in AgyPrint.Matches(command).Cast<Match>().Take(16)) {
            string folder = ShellDirectory(command.Substring(0, call.Index + 1), cwd);
            string request = (call.Groups[1].Value + call.Groups[2].Value).Trim();
            if (folder.Length > 0 && request.Length > 0) yield return "agy:" + Digest(folder + "\n" + request);
        }
    }
    static void RememberHints(ExecTrace trace, string[] hints, long start, long end, bool hasCodexIds) {
        foreach (string hint in hints) {
            bool agy = hint.StartsWith("agy:");
            if (!agy && hasCodexIds) continue;
            if (trace.Redirects.Count >= 100) trace.Redirects.Remove(trace.Redirects.OrderBy(x => x.Value[1]).First().Key);
            // AGY timestamps have second precision. Background shells may return before startup.
            trace.Redirects[hint] = new[] { agy ? start / 1000 * 1000 : start, Math.Min(start + 120000, end + 10000) };
        }
    }
    static void TraceCodexShell(string line, JavaScriptSerializer reader, Entry cursor) {
        if (!line.Contains("\"response_item\"") || !(line.Contains("\"exec_command\"") && line.IndexOf("agy", StringComparison.OrdinalIgnoreCase) >= 0
                || cursor.Exec != null && cursor.Exec.Pending.Count > 0 && line.Contains("\"function_call_output\""))) return;
        try {
            var row = reader.Deserialize<Map>(line);
            object obj;
            if (Text(row, "type") != "response_item" || !row.TryGetValue("payload", out obj)) return;
            var p = obj as Map;
            string id = Text(p, "call_id");
            long at = EventTime(row), start;
            if (at <= 0 || id.Length == 0 || id.Length > 160) return;
            var trace = cursor.Exec ?? new ExecTrace();
            if (Text(p, "type") == "function_call" && Text(p, "name") == "exec_command" && trace.Pending.Count < 100) {
                var args = reader.Deserialize<Map>(Text(p, "arguments"));
                var hints = AgyHints(Text(args, "cmd"), Text(args, "workdir")).ToArray();
                if (hints.Length == 0) return;
                trace.Pending[id] = at;
                trace.Hints[id] = hints;
            } else if (Text(p, "type") == "function_call_output" && trace.Pending.TryGetValue(id, out start)) {
                string[] hints;
                if (at >= start && trace.Hints.TryGetValue(id, out hints)
                        && Regex.IsMatch(Text(p, "output"), @"(?m)^(?:Process exited with code 0|Process running with session ID \d+|Exit code: 0)\s*$"))
                    RememberHints(trace, hints, start, at, false);
                trace.Pending.Remove(id);
                trace.Hints.Remove(id);
            } else return;
            trace.Changed = true;
            cursor.Exec = trace;
        } catch (ArgumentException) { } catch (InvalidOperationException) { } catch (FormatException) { }
    }
    static void TraceAgy(string workspace, string line, JavaScriptSerializer reader, Entry cursor) {
        if (String.IsNullOrEmpty(workspace) || !(line.Contains("\"USER_INPUT\"") || line.Contains("\"PLANNER_RESPONSE\""))) return;
        try {
            var row = reader.Deserialize<Map>(line);
            string type = Text(row, "type");
            long at = EventTime(row, "created_at");
            if (at <= 0) return;
            var trace = cursor.Exec;
            if (trace == null) {
                if (type != "USER_INPUT" || Text(row, "source") != "USER_EXPLICIT" || Text(row, "step_index") != "0") return;
                string folder = DirectoryHash(workspace), request = Antigravity.ExtractUserRequest(Text(row, "content"));
                if (folder.Length == 0 || request.Length == 0 || request.Length > 4096) return;
                cursor.Exec = trace = new ExecTrace { Start = at, Folder = Transcripts.Tidy(Path.GetFileName(workspace.TrimEnd('\\','/'))),
                    Signature = "agy:" + Digest(folder + "\n" + request) };
            }
            if (at < trace.Start) return;
            object calls;
            bool final = type == "PLANNER_RESPONSE" && Text(row, "status") == "DONE" && Text(row, "content").Trim().Length > 0
                && (!row.TryGetValue("tool_calls", out calls) || calls is ICollection && ((ICollection)calls).Count == 0);
            trace.End = final ? at : 0;
            trace.State = final ? "completed" : "history";
            trace.Changed = true;
        } catch (ArgumentException) { } catch (InvalidOperationException) { } catch (FormatException) { }
    }
}
}
