using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace RemoteCli {
/// The durable identity of a task is its transcript, never its short-lived terminal.
internal sealed partial class TaskLinks {
    internal sealed class Link {
        public string parent_tool = "", parent_session = "", task_id = "", title = "", state = "", said = "";
        public string[] references;
        public long started, ended;
    }
    sealed class Entry {
        public Link Child;
        public bool Recorded, Consultation;
        [ScriptIgnore] public string First = "";
        public string Stamp = "", Request = "";
        public Dictionary<string, string> Receipts = new Dictionary<string, string>();
        public string[] Calls = new string[0];
        public long Updated, Offset, Size;
        public string Head = "";
        public int HeadSize;
        public Dictionary<string, string> Waiting = new Dictionary<string, string>();
        public ExecTrace Exec;
        [ScriptIgnore] public DateTime Checked;
    }
    sealed class Source {
        public string Key, Path, Stamp, Workspace;
    }
    readonly object gate = new object();
    readonly string file;
    readonly Handovers chains;
    readonly Dictionary<string, Entry> entries = new Dictionary<string, Entry>();
    readonly Dictionary<string, Source> pending = new Dictionary<string, Source>();
    readonly Dictionary<string, Map> cards = new Dictionary<string, Map>();
    bool indexing;
    DateTime lastSaved;
    internal long ReadBytes { get; private set; }
    const int Max = 2000;
    static JavaScriptSerializer Json() { return new JavaScriptSerializer { MaxJsonLength = 16 << 20 }; }
    internal TaskLinks(string folder, Handovers chains) {
        this.chains = chains;
        file = Path.Combine(folder, "task-links.json");
        try {
            if (!File.Exists(file)) return;
            if (new FileInfo(file).Length > 16 << 20) throw new InvalidDataException();
            var prior = Json().Deserialize<Dictionary<string, Entry>>(File.ReadAllText(file));
            if (prior == null) throw new InvalidDataException();
            foreach (var pair in prior.Take(Max)) {
                var e = pair.Value;
                if (e == null || e.Stamp == null || e.Head == null || e.Calls == null || e.Receipts == null || e.Waiting == null || e.Request == null
                        || e.Exec != null && !e.Exec.Valid()
                        || e.Calls.Any(String.IsNullOrEmpty) || e.Waiting.Values.Any(String.IsNullOrEmpty)
                        || e.Receipts.Values.Any(String.IsNullOrEmpty) || e.HeadSize < 0 || e.HeadSize > 512 || e.Offset < 0 || !pair.Key.Contains(":")) throw new InvalidDataException();
                if (e.Child != null) {
                    if (String.IsNullOrEmpty(e.Child.task_id)) throw new InvalidDataException();
                    e.Child.title = e.Child.title ?? "子任务";
                    e.Child.said = e.Child.said ?? "";
                    e.Child.state = e.Child.state ?? "history";
                    e.Child.parent_session = e.Child.parent_session ?? "";
                    e.Child.parent_tool = e.Child.parent_tool ?? "";
                } else if (e.Recorded || e.Request.Length > 0) throw new InvalidDataException();
                if (e.Child != null && (e.Child.state == "running" || e.Child.state == "waiting" || e.Child.state == "queued"))
                    e.Child.state = "interrupted";
                entries[pair.Key] = e;
            }
            MatchExecutions();
        } catch (Exception) {
            entries.Clear();
            executions.Clear();
            try { File.Copy(file, file + ".bad", true); }
            catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }
    void Save() {
        try {
            // A snapshot may still reference a worker beyond the durable index budget.
            var saved = entries.Count <= Max ? entries : entries.OrderByDescending(p => p.Value.Updated)
                .Take(Max).ToDictionary(p => p.Key, p => p.Value);
            File.WriteAllText(file + ".tmp", Json().Serialize(saved));
            if (File.Exists(file)) File.Replace(file + ".tmp", file, null); else File.Move(file + ".tmp", file);
            lastSaved = DateTime.UtcNow;
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (InvalidOperationException) { }
    }
    static string Key(string tool, string session) { return tool + ":" + (session ?? "").ToLowerInvariant(); }
    static string Text(Map row, string key) {
        object value;
        return row != null && row.TryGetValue(key, out value) ? Convert.ToString(value) ?? "" : "";
    }
    internal void Card(string parent, Map card) {
        string id = Text(card, "terminal");
        if (id.Length == 0 || Text(card, "task_id").Length == 0 || Text(card, "kind") == "consult") return;
        lock (gate) cards[id] = new Map(card) { {"giver", parent} };
    }
    internal void Bind(string terminal, string tool, string session, Func<string, string> owner) {
        if (String.IsNullOrEmpty(session)) return;
        lock (gate) {
            Map card;
            if (!cards.TryGetValue(terminal, out card)) return;
            string parent = owner(Text(card, "giver"));

            string key = Key(tool, session);
            Entry entry;
            if (!entries.TryGetValue(key, out entry)) entries[key] = entry = new Entry();
            if (String.IsNullOrEmpty(parent)) {
                if (entry.Child == null || String.IsNullOrEmpty(entry.Child.parent_session)) return;
                parent = Key(entry.Child.parent_tool, entry.Child.parent_session);
            }
            cards.Remove(terminal);
            long began, end;
            long.TryParse(Text(card, "started"), out began); long.TryParse(Text(card, "ended"), out end);
            entry.Updated = DateTime.UtcNow.Ticks;
            entry.Recorded = true;
            entry.Child = new Link { task_id = Text(card, "task_id"), title = Text(card, "title"), state = Text(card, "state"),
                references = card.ContainsKey("references") ? card["references"] as string[] : null,
                started = began, ended = end, said = Text(card, card.ContainsKey("said") ? "said" : "error"),
                parent_tool = parent.Split(':')[0], parent_session = parent.Substring(parent.IndexOf(':') + 1) };
            Save();
        }
    }
    internal Link Of(string tool, string session, bool live = false) {
        if (String.IsNullOrEmpty(session)) return null;
        var turns = chains.TurnsOf(tool, session);
        Link link = null;
        lock (gate) {
            Entry e;
            if (entries.TryGetValue(Key(tool, session), out e)) link = e.Child;
            if (link == null) foreach (var t in turns)
                if (entries.TryGetValue(Key(t.Tool, t.Session), out e) && (link = e.Child) != null) break;
            if (link == null && (tool == "codex" || tool == "agy")) link = Execution(Key(tool, session), live);
        }
        if (link == null || String.IsNullOrEmpty(link.parent_session)) return link;
        var last = chains.TurnsOf(link.parent_tool, link.parent_session).LastOrDefault();
        if (last == null) return link;
        return new Link { parent_tool = last.Tool, parent_session = last.Session, task_id = link.task_id,
            title = link.title, state = link.state, said = link.said, started = link.started, ended = link.ended, references = link.references };
    }
    static string Digest(string words) {
        using (var hash = SHA256.Create())
            return Convert.ToBase64String(hash.ComputeHash(Encoding.UTF8.GetBytes(words.Replace("\r\n", "\n").Trim())));
    }
    internal static string Assignment(string first) {
        if (!Regex.IsMatch(first ?? "", @"^【子任务】[^\r\n]{1,64} 在另一段对话里把这项工作派给你。")) return "";
        var header = Regex.Match(first, @"^【子任务】[^\r\n]*?(?:要求：|下面就是核心要求。[^\r\n]*\r?\n\r?\n)");
        if (!header.Success) return "子任务";
        return Regex.Split(first.Substring(header.Length).Trim(), @"\r?\n\r?\n(?=## 只读参考文件|## 前置工作的结果|你负责的文件：|## 同一文件夹|只做检查和建议|你在这个项目的独立|请自己完成，不要再派出)")[0].Trim();
    }
    /// Only the bounded opening is needed to keep workers out of the main list.
    internal string Inspect(string tool, string id, string path, string fallback = "", bool exec = true, string workspace = "") {
        string key = Key(tool, id);
        var f = String.IsNullOrEmpty(path) ? null : new FileInfo(path);
        bool exists = f != null && f.Exists;
        string stamp = exists ? TraceVersion(tool, exec, workspace) + f.LastWriteTimeUtc.Ticks + ":" + f.Length : "";
        Entry e;
        lock (gate) {
            if (!entries.TryGetValue(key, out e)) entries[key] = e = new Entry();
            if (exists && e.Stamp != stamp && (DateTime.UtcNow - e.Checked).TotalSeconds >= 10)
                pending[key] = new Source { Key = key, Path = path, Stamp = stamp, Workspace = workspace };
            if (e.First.Length > 0 || e.Consultation) return e.Consultation ? null : e.First;
            if (e.Child != null) return e.Child.title;
        }
        string first = "";
        try {
            if (exists) first = Transcripts.FirstRequest(Transcripts.ReadPart(path, false, 256 * 1024), tool);
        } catch (IOException) { } catch (UnauthorizedAccessException) { }
        if (!String.IsNullOrEmpty(fallback) && first.Length == 0 && (fallback.StartsWith("【子任务】") || fallback.StartsWith("【只读请教】"))) first = fallback;
        string words = Assignment(first);
        lock (gate) {
            e.Updated = exists ? f.LastWriteTimeUtc.Ticks : DateTime.UtcNow.Ticks;
            e.Consultation = first.StartsWith(Consultations.FirstPrompt, StringComparison.Ordinal);
            if (e.Consultation) return null;
            e.First = Transcripts.Tidy(words.Length == 0 ? first : words);
            if (words.Length > 0 && e.Child == null) {
                e.Request = Digest(words);
                e.Child = new Link { title = e.First, task_id = id, state = "history" };
            }
            return e.First;
        }
    }
    // Parse actual tool invocations only. Quoted examples and tool output are not evidence of a parent.
    static IEnumerable<string> Calls(Map row, JavaScriptSerializer reader, Dictionary<string, string> ids) {
        object obj;
        if (row == null) yield break;
        var m = row.TryGetValue("message", out obj) ? obj as Map : null;
        var payload = row.TryGetValue("payload", out obj) ? obj as Map : null;
        IEnumerable blocks = null;
        if (Text(row, "type") == "assistant" && m != null && m.TryGetValue("content", out obj) && !(obj is string)) blocks = obj as IEnumerable;
        if (Text(row, "type") == "response_item" && Text(payload, "type") == "function_call") blocks = new[] {payload};
        if (Text(row, "type") == "PLANNER_RESPONSE" && row.TryGetValue("tool_calls", out obj)) blocks = obj as IEnumerable;
        if (blocks == null) yield break;
        foreach (object block in blocks) {
            var b = block as Map;
            if (!Text(b, "name").EndsWith("delegate_task", StringComparison.Ordinal)) continue;
            if (!b.TryGetValue("input", out obj) && !b.TryGetValue("arguments", out obj) && !b.TryGetValue("args", out obj)) continue;
            var args = obj is string ? reader.Deserialize<Map>((string)obj) : obj as Map;
            string task = Text(args, "task");
            if (task.Length == 0) continue;
            string id = Text(b, b.ContainsKey("call_id") ? "call_id" : "id");
            string hash = Digest(task);
            if (id.Length > 0) ids[id] = hash;
            yield return hash;
        }
    }
    // Only advance over complete UTF-8 lines. A writer may append the rest of a JSON object later.
    IEnumerable<string> Lines(FileStream input, Entry cursor, long size) {
        byte[] buffer = new byte[64 * 1024];
        input.Position = cursor.Offset;
        using (var line = new MemoryStream()) {
            bool skip = false;
            while (input.Position < size) {
                int got = input.Read(buffer, 0, (int)Math.Min(buffer.Length, size - input.Position));
                if (got == 0) break;
                ReadBytes += got;
                for (int i = 0; i < got;) {
                    int nl = Array.IndexOf(buffer, (byte)10, i, got - i);
                    int count = (nl < 0 ? got : nl) - i;
                    if (line.Length + count > 2 << 20) skip = true;
                    if (!skip) line.Write(buffer, i, count);
                    if (nl < 0) break;
                    cursor.Offset = input.Position - got + nl + 1;
                    if (!skip) yield return Encoding.UTF8.GetString(line.GetBuffer(), 0, (int)line.Length);
                    line.SetLength(0); skip = false; i = nl + 1;
                }
            }
        }
    }
    bool Index(Source source) {
        Entry e;
        lock (gate) {
            if (!entries.TryGetValue(source.Key, out e) || e.Stamp == source.Stamp) return false;
        }
        var reader = Json();
        var cursor = new Entry();
        var hashes = new HashSet<string>();
        var ids = cursor.Waiting;
        var receipts = cursor.Receipts;
        string tool = source.Key.Split(':')[0];
        bool resumed = false, traceExec = source.Stamp.StartsWith("exec3:", StringComparison.Ordinal);
        string version = TraceVersion(tool, traceExec, source.Workspace);
        using (var stream = new FileStream(source.Path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
            cursor.Size = stream.Length;
            var head = new byte[Math.Min(512, cursor.Size)];
            cursor.HeadSize = stream.Read(head, 0, head.Length);
            ReadBytes += cursor.HeadSize;
            using (var hash = SHA256.Create()) {
                cursor.Head = Convert.ToBase64String(hash.ComputeHash(head, 0, cursor.HeadSize));
                if (e.Stamp.StartsWith(version, StringComparison.Ordinal) &&
                        cursor.Size >= e.Size && e.Offset <= cursor.Size && cursor.HeadSize >= e.HeadSize
                        && e.Head == Convert.ToBase64String(hash.ComputeHash(head, 0, e.HeadSize))) {
                    resumed = true;
                    cursor.Offset = e.Offset;
                    hashes.UnionWith(e.Calls);
                    foreach (var pair in e.Waiting) ids[pair.Key] = pair.Value;
                    foreach (var pair in e.Receipts) receipts[pair.Key] = pair.Value;
                    if (e.Exec != null) cursor.Exec = e.Exec.Copy();
                }
            }
            foreach (string line in Lines(stream, cursor, cursor.Size)) {
                if (tool == "agy") TraceAgy(source.Workspace, line, reader, cursor);
                if (tool == "codex") TraceCodexShell(line, reader, cursor);
                if (traceExec) TraceExecution(source.Key, line, reader, cursor);
                if (line.Contains("已派出子任务 ") || line.Contains("子任务已排队 ")) {
                    var match = Regex.Match(line, @"(?:已派出子任务|子任务已排队) ([0-9a-f]{8})（");
                    string hash;
                    string id = Transcripts.JsonText(line, @"""(?:tool_use_id|call_id)""\s*:\s*", false);
                    if (match.Success && ids.TryGetValue(id, out hash)) { receipts[hash] = match.Groups[1].Value; ids.Remove(id); }
                }
                if (!line.Contains("delegate_task")) continue;
                try { hashes.UnionWith(Calls(reader.Deserialize<Map>(line), reader, ids)); }
                catch (Exception) { }  // an incomplete tool invocation at the live end of a log
            }
        }
        if (!resumed && e.Head.Length > 0) {
            lock (gate) {
                e.First = ""; e.Consultation = false;
                if (!e.Recorded) { e.Child = null; e.Request = ""; }
            }
            var parts = source.Key.Split(new[] { ':' }, 2);
            Inspect(parts[0], parts[1], source.Path, exec: traceExec, workspace: source.Workspace);
        }
        bool worker;
        lock (gate) worker = e.Child != null && !e.Recorded;
        bool executed = cursor.Exec != null && cursor.Exec.Start > 0;
        string summary = worker || executed ? Transcripts.LastReply(source.Path, source.Key.Split(':')[0]) : "";
        if (executed) cursor.Exec.Said = summary;
        lock (gate) {
            // Write task changes immediately. Checkpoint ordinary appends at most once a minute.
            bool dirty = !resumed || (cursor.Exec != null && cursor.Exec.Changed) || !hashes.SetEquals(e.Calls) || receipts.Count != e.Receipts.Count
                || ids.Count != e.Waiting.Count || worker && !e.Recorded && e.Child.said != summary
                || e.Offset != cursor.Offset && (DateTime.UtcNow - lastSaved).TotalMinutes >= 1;
            if (worker && !e.Recorded) e.Child.said = summary;
            e.Checked = DateTime.UtcNow;
            e.Exec = cursor.Exec;
            if (e.Offset != cursor.Offset && !e.Recorded) e.Updated = File.GetLastWriteTimeUtc(source.Path).Ticks;
            e.Offset = cursor.Offset; e.Head = cursor.Head; e.HeadSize = cursor.HeadSize; e.Size = cursor.Size;
            e.Waiting = ids.Take(100).ToDictionary(p => p.Key, p => p.Value);
            e.Receipts = receipts.Take(100).ToDictionary(p => p.Key, p => p.Value);
            e.Calls = hashes.Take(100).ToArray(); e.Stamp = source.Stamp;
            Source newer;
            if (pending.TryGetValue(source.Key, out newer) && newer.Stamp == source.Stamp) pending.Remove(source.Key);
            return dirty;
        }
    }
    internal bool Backfill(Action changed) {
        Source[] batch;
        lock (gate) {
            if (indexing || pending.Count == 0) return false;
            batch = pending.Values.ToArray(); pending.Clear(); indexing = true;
        }
        new Thread(() => {
            try {
                bool dirty = false;
                foreach (var s in batch) {
                    try { dirty |= Index(s); } catch (Exception) { }  // unreadable or malformed transcript
                }
                lock (gate) {
                    MatchExecutions();
                    var parents = entries.SelectMany(p => p.Value.Calls.Select(c => new { hash=c, key=p.Key })).ToLookup(x => x.hash, x => x.key);
                    foreach (var p in entries.Where(p => !p.Value.Recorded && p.Value.Child != null)) {
                        var hits = parents[p.Value.Request].Where(key => key != p.Key).Distinct().Take(2).ToArray();
                        string parent = hits.Length == 1 ? hits[0] : ":";
                        var old = p.Value.Child;
                        string task;
                        if (hits.Length != 1 || !entries[parent].Receipts.TryGetValue(p.Value.Request, out task))
                            task = p.Key.Substring(p.Key.IndexOf(':') + 1);
                        p.Value.Child = new Link { title=old.title, task_id=task, state="history", said=old.said,
                            parent_tool=parent.Split(':')[0], parent_session=parent.Substring(parent.IndexOf(':') + 1) };
                    }
                    if (dirty) Save();
                }
            } finally { lock (gate) indexing = false; changed(); }
        }) { IsBackground = true, Priority = ThreadPriority.BelowNormal }.Start();
        return true;
    }
}
}
