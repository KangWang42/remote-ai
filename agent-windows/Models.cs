using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace RemoteCli {
/// The models a team's member can be started with, as each chat tool lists them through its own structured mode
/// (`Chat.ListModels`): Claude Code's `initialize` answer (`models`), Codex's `model/list`, and what an ACP server such as
/// `agy acp` offers with a new session (`models.availableModels`, or a `configOptions` entry of category `model`).
/// Nothing is made up: a tool that lists nothing is offered with its own default only. A list is kept a while, so
/// that a phone that opens the form again does not start the tools again.
public sealed class Models {
    public sealed class Choice {
        public string Id = "", Label = "", DefaultEffort = "";
        public string[] Efforts = new string[0];
        public bool IsDefault;
    }
    public static string[] Tools {
        get {
            var ordered = new List<string> { "codex", "claude", "agy" };
            foreach (var one in Tool.All) {
                if (one.Chats && !ordered.Contains(one.Name)) ordered.Add(one.Name);
            }
            return ordered.ToArray();
        }
    }
    public const int Most = 200, MostEfforts = 16;
    static readonly TimeSpan Fresh = TimeSpan.FromMinutes(10), Retry = TimeSpan.FromMinutes(1);
    const int Patience = 15000;     // (a phone's request is held about 25 s by the relay)
    // what a model's name may be: letters, digits and the few marks the tools' names use ("gpt-5.1-codex",
    // "sonnet[1m]", "models/gemini-3-pro"); it is put on a command line and into requests as it is
    static readonly Regex Safe = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}\z");
    static readonly Regex SafeEffort = new Regex(@"\A[a-z0-9][a-z0-9_-]{0,31}\z");
    public static bool Valid(string id) { return id != null && Safe.IsMatch(id); }
    public static bool ValidEffort(string level) { return level != null && SafeEffort.IsMatch(level); }
    public static string CleanEffort(string level) {
        string clean = (level ?? "").Trim().ToLowerInvariant();
        return ValidEffort(clean) ? clean : "";
    }
    public static string[] CleanEfforts(IEnumerable<string> found) {
        var seen = new HashSet<string>();
        var clean = new List<string>();
        foreach (string one in found ?? new string[0]) {
            string level = CleanEffort(one);
            if (level.Length == 0 || !seen.Add(level)) continue;
            clean.Add(level);
            if (clean.Count >= MostEfforts) break;
        }
        return clean.ToArray();
    }

    readonly Func<string, string, int, Choice[]> read;                  // tool, program, milliseconds -> its list, null where not known
    readonly Func<string, string> fingerprint;                          // tool -> config/catalog stamp; a change invalidates cache
    readonly object gate = new object();
    readonly Dictionary<string, Choice[]> kept = new Dictionary<string, Choice[]>();
    readonly Dictionary<string, DateTime> asked = new Dictionary<string, DateTime>();
    readonly Dictionary<string, string> stamps = new Dictionary<string, string>();
    readonly Dictionary<string, Task> reading = new Dictionary<string, Task>();
    readonly Dictionary<string, string> readingStamps = new Dictionary<string, string>();

    readonly ToolPolicy policy;
    public Models(ToolPolicy policy, Func<string, string, int, Choice[]> read, Func<string, string> fingerprint = null) {
        this.policy = policy;
        this.read = read; this.fingerprint = fingerprint;
    }

    public static string DefaultFingerprint(string tool) {
        if (tool == "codex") return CodexModels.ConfigFingerprint(CodexSessions.Home);
        if (tool == "claude") return CodexModels.ClaudeConfigFingerprint(ClaudeSessions.Home);
        return "";
    }

    /// The model family this program begins a tool with where nobody named a model, whatever the tool's own default is.
    /// A tool that is not here keeps its own default. (Linux: agent-linux/crew.py DEFAULT_MODELS.)
    static readonly Dictionary<string, string> Favoured = new Dictionary<string, string> { { "claude", "opus" } };
    /// Of a tool's list, the model it is begun with by default: the family's plain alias, else its newest version, one
    /// with a variant mark ("opus[1m]") only where there is no other. Null where the family is not offered.
    static Choice Favourite(string tool, IEnumerable<Choice> list) {
        string family;
        if (!Favoured.TryGetValue(tool ?? "", out family)) return null;
        return list.Where(c => Regex.Split(c.Id + " " + c.Label, @"[^a-zA-Z0-9]+").Contains(family, StringComparer.OrdinalIgnoreCase))
            .OrderByDescending(c => String.Equals(c.Id, family, StringComparison.OrdinalIgnoreCase)).ThenBy(c => c.Id.Contains("["))
            .ThenByDescending(c => ModelVersion(c.Id)).FirstOrDefault();
    }
    /// What a new conversation of `tool` is begun with where no model was named; "" for the tool's own default, also where
    /// its list does not have the favoured family. Before a list is known the family's name is used, which Claude Code takes.
    public string Default(string tool) {
        string family;
        if (!Favoured.TryGetValue(tool ?? "", out family)) return "";
        var list = Cached(tool);
        var found = Favourite(tool, list);
        return found != null ? found.Id : list.Length == 0 ? family : "";
    }
    /// Why `Default` leaves a favoured tool to its own default, in words; "" where it does not.
    public string DefaultNote(string tool) {
        return Favoured.ContainsKey(tool ?? "") && Default(tool).Length == 0 ? "电脑上的 " + Tool.LabelOf(tool) + " 没有提供 Opus，已使用工具自己的默认模型" : "";
    }
    static readonly Regex ModelRefused = new Regex(@"issue with the selected model|model[_ ]not[_ ]found|unknown model|unsupported model|当前所选模型不可用", RegexOptions.IgnoreCase);
    /// Whether a failed turn says that only the favoured model cannot be used (its own limit, or the account does not have
    /// it), so that the tool's other models still may.
    public static bool DefaultRefused(string tool, string said) {
        string family, text = (said ?? "").Trim();
        if (!Favoured.TryGetValue(tool ?? "", out family) || text.Length == 0 || text.Length > 600) return false;
        return ModelRefused.IsMatch(text) || Regex.IsMatch(text, @"\b" + family + @"\b[^.\n]{0,24}(?:limit|not available|unavailable)", RegexOptions.IgnoreCase);
    }
    /// The list as it is offered, its default marked as this program begins the tool.
    static Choice[] Marked(string tool, IEnumerable<Choice> found) {
        var clean = Clean(found);
        var favourite = Favourite(tool, clean);
        if (favourite != null) foreach (var one in clean) one.IsDefault = one == favourite;
        return clean;
    }

    public Choice[] Cached(string tool) {
        Choice[] list;
        lock (gate) return kept.TryGetValue(tool, out list) ? list : new Choice[0];
    }

    public void WarmAsync(params string[] only) {
        Task.Run(() => {
            if (only == null || only.Length == 0) Listed(0);
            else foreach (string tool in only) Listed(0, tool, automatic: true);
        });
    }

    static bool ChatModel(Choice c) {
        return !Regex.IsMatch(c.Id, @"(?:^|[^a-z0-9])(image|audio|realtime|tts|whisper)(?:$|[^a-z0-9])", RegexOptions.IgnoreCase);
    }

    public string Summary(string tool) {
        var list = Cached(tool);
        var preferred = list.FirstOrDefault(c => c.IsDefault);
        string ids = String.Join("、", list.Where(c => ChatModel(c) && c != preferred).Take(8).Select(c => c.Id));
        return (preferred == null ? "" : "默认模型 " + preferred.Id + "。")
            + (ids.Length == 0 ? "" : "可选模型 " + ids + "。") + "用 list_models 查看模型与思考深度。";
    }

    Choice[] ForSelection(string tool) {
        string stamp = fingerprint != null ? (fingerprint(tool) ?? "") : "";
        Choice[] list;
        bool stale;
        lock (gate) {
            list = kept.TryGetValue(tool, out list) && list != null ? list : new Choice[0];
            string prevStamp;
            stale = list.Length == 0 || !stamps.TryGetValue(tool, out prevStamp) || prevStamp != stamp;
        }
        if (!stale) return list;
        Listed(6000, tool);
        return Cached(tool);
    }

    static Version ModelVersion(string id) {
        // Ignore date suffixes (-20251001 / -2026-03-05) so hyphenated versions like claude-opus-4-8 parse as 4.8.
        string clean = Regex.Replace(id ?? "", @"(?:^|[-_.])(?:20\d{6}|20\d{2}-\d{2}-\d{2})(?=$|[-_.])", "");
        string number = Regex.Match(clean, @"\d+(?:[.-]\d+){0,3}").Value.Replace('-', '.');
        Version version;
        return number.Length > 0 && Version.TryParse(number.Contains(".") ? number : number + ".0", out version) ? version : new Version();
    }

    public bool Resolve(string tool, string requested, out string resolved, out string label, out string error) {
        resolved = label = error = "";
        string name = (requested ?? "").Trim();
        if (name.Length == 0) return true;
        var list = ForSelection(tool);
        if (list.Length == 0) {
            if (!Valid(name)) { error = "模型名称无效"; return false; }
            resolved = label = name;
            return true;
        }
        var exact = list.FirstOrDefault(c => String.Equals(c.Id, name, StringComparison.OrdinalIgnoreCase));
        if (exact == null) {
            var matches = list.Where(c => String.Equals(c.Label, name, StringComparison.OrdinalIgnoreCase)).ToArray();
            if (matches.Length == 0) {
                matches = list.Where(c => ChatModel(c) && Regex.Split(c.Id + " " + c.Label, @"[^a-zA-Z0-9]+")
                    .Contains(name, StringComparer.OrdinalIgnoreCase)).ToArray();
            }
            if (matches.Length == 0) {
                error = tool + " 没有模型“" + name + "”。可用模型：" + String.Join("、", list.OrderByDescending(ChatModel).Take(8).Select(c => c.Id));
                return false;
            }
            // Strip numeric versions (dotted or hyphenated) only. Distinct variants (e.g. Sol and Astra) require an explicit choice.
            if (matches.Select(c => Regex.Replace(c.Id.ToLowerInvariant(), @"\d+(?:[.-]\d+)*", "#")).Distinct().Count() > 1) {
                error = "模型简称“" + name + "”匹配多个系列，请指定模型 ID：" + String.Join("、", matches.Select(c => c.Id));
                return false;
            }
            exact = matches.OrderByDescending(c => ModelVersion(c.Id)).First();
        }
        resolved = exact.Id;
        label = exact.Label;
        return true;
    }

    public bool ResolveEffort(string tool, string modelId, string requested, out string resolved, out string error) {
        resolved = (requested ?? "").Trim().ToLowerInvariant();
        error = "";
        if (resolved.Length == 0) return true;
        if (!ValidEffort(resolved)) { error = "思考深度无效"; return false; }
        var model = ForSelection(tool).FirstOrDefault(c => String.IsNullOrEmpty(modelId) ? c.IsDefault : c.Id == modelId);
        if (model != null && model.Efforts.Length > 0 && !model.Efforts.Contains(resolved)) {
            error = model.Id + " 不支持思考深度 " + resolved + "。支持的档位：" + String.Join("、", model.Efforts);
            return false;
        }
        return true;
    }

    /// Records models learned from a live conversation (especially `InSession` ACP tools that keep every session).
    public void RecordLive(string tool, IEnumerable<Choice> choices) {
        if (String.IsNullOrEmpty(tool) || choices == null) return;
        var cleaned = Marked(tool, choices);
        if (cleaned.Length == 0) return;
        string stamp = fingerprint != null ? (fingerprint(tool) ?? "") : "";
        lock (gate) {
            kept[tool] = cleaned;
            asked[tool] = DateTime.UtcNow;
            stamps[tool] = stamp;
        }
    }

    /// Each installed chat tool's models (`team_models`): those known, read again where they are old, config changed,
    /// or `force` is requested, waiting for a reading at most `wait` milliseconds. A tool that is not installed is not listed.
    public Dictionary<string, object> Listed(int wait = Patience, string only = null, bool force = false, bool automatic = false) {
        automatic = automatic || only == null;
        var tasks = new List<Task>();
        var tools = Tools.Where(tool => only == null || tool == only)
            .Where(tool => policy.Allows(tool, automatic))
            .Select(tool => new { tool, launcher = policy.Require(tool, automatic), stamp = fingerprint != null ? (fingerprint(tool) ?? "") : "" })
            .Where(x => x.launcher != null).ToArray();
        lock (gate) {
            foreach (var one in tools) {
                Task running;
                string inFlightStamp;
                if (!force && reading.TryGetValue(one.tool, out running)
                    && readingStamps.TryGetValue(one.tool, out inFlightStamp) && inFlightStamp == one.stamp) {
                    tasks.Add(running);
                    continue;
                }
                string prevStamp;
                bool changed = !stamps.TryGetValue(one.tool, out prevStamp) || prevStamp != one.stamp;
                DateTime at;
                bool known = kept.ContainsKey(one.tool) && kept[one.tool] != null;
                if (!force && !changed && asked.TryGetValue(one.tool, out at) && DateTime.UtcNow - at < (known ? Fresh : Retry)) continue;
                asked[one.tool] = DateTime.UtcNow;
                stamps[one.tool] = one.stamp;
                string tool = one.tool, launcher = one.launcher, stamp = one.stamp;
                Task task = null;
                task = Task.Run(() => {
                    Choice[] found = null;
                    try { if (read != null && policy.Allows(tool, automatic)) found = read(tool, launcher, Patience); } catch (Exception) { }
                    lock (gate) {
                        Task current;
                        bool isLatest = !reading.TryGetValue(tool, out current) || ReferenceEquals(current, task);
                        if (found != null && isLatest) {
                            kept[tool] = Marked(tool, found);
                            stamps[tool] = stamp;
                        }
                        if (isLatest) {
                            reading.Remove(tool);
                            readingStamps.Remove(tool);
                        }
                    }
                });
                reading[tool] = task;
                readingStamps[tool] = stamp;
                tasks.Add(task);
            }
        }
        if (tasks.Count > 0) try { Task.WaitAll(tasks.ToArray(), wait); } catch (AggregateException) { }
        var models = new Dictionary<string, object>();
        lock (gate) {
            foreach (var one in tools) {
                Choice[] list;
                models[one.tool] = (kept.TryGetValue(one.tool, out list) && list != null ? list : new Choice[0])
                    .Select(c => {
                        var shown = new Dictionary<string, object> { { "id", c.Id }, { "label", c.Label } };
                        if (c.Efforts != null && c.Efforts.Length > 0) shown["efforts"] = c.Efforts;
                        if (!String.IsNullOrEmpty(c.DefaultEffort)) shown["default_effort"] = c.DefaultEffort;
                        if (c.IsDefault) shown["is_default"] = true;
                        return shown;
                    }).ToArray();
            }
        }
        return new Dictionary<string, object> { { "models", models } };
    }

    /// A tool's list as it is offered: safe names only, each once, with a short name to show and any reasoning
    /// effort tiers the tool advertised for that model.
    public static Choice[] Clean(IEnumerable<Choice> found) {
        var seen = new HashSet<string>();
        var clean = new List<Choice>();
        bool defaultSeen = false;
        foreach (var one in found ?? new Choice[0]) {
            if (one == null || !Valid(one.Id) || !seen.Add(one.Id)) continue;
            string label = Regex.Replace((one.Label ?? "").Trim(), @"\s+", " ");
            string[] efforts = CleanEfforts(one.Efforts);
            string defaultEffort = CleanEffort(one.DefaultEffort);
            if (efforts.Length > 0 && defaultEffort.Length > 0 && Array.IndexOf(efforts, defaultEffort) < 0) defaultEffort = "";
            bool isDefault = one.IsDefault && !defaultSeen;
            if (isDefault) defaultSeen = true;
            clean.Add(new Choice {
                Id = one.Id,
                Label = label.Length == 0 ? one.Id : label.Length > 60 ? label.Substring(0, 60) : label,
                Efforts = efforts,
                DefaultEffort = defaultEffort,
                IsDefault = isDefault
            });
            if (clean.Count >= Most) break;
        }
        return clean.ToArray();
    }

    /// The models a team gives its members by tool, from what the phone sent: a known tool's safe name; an empty
    /// one is the tool's own default and is left out.
    public static Dictionary<string, string> Chosen(object given, IEnumerable<string> tools) {
        var chosen = new Dictionary<string, string>();
        var map = given as Dictionary<string, object>;
        if (given != null && map == null) throw new ArgumentException("模型选择无效");
        if (map == null) return chosen;
        var known = new HashSet<string>(tools);
        foreach (var pair in map) {
            string id = pair.Value == null ? "" : Convert.ToString(pair.Value).Trim();
            if (!known.Contains(pair.Key)) throw new ArgumentException("模型选择里有不在队伍中的 AI");
            if (id.Length == 0) continue;
            if (!Valid(id)) throw new ArgumentException("模型名称无效");
            chosen[pair.Key] = id;
        }
        return chosen;
    }

    /// The reasoning efforts a team gives its members by tool, from what the phone sent: a known tool's safe tier;
    /// an empty one is the tool's own default and is left out.
    public static Dictionary<string, string> ChosenEfforts(object given, IEnumerable<string> tools) {
        var chosen = new Dictionary<string, string>();
        var map = given as Dictionary<string, object>;
        if (given != null && map == null) throw new ArgumentException("思考深度选择无效");
        if (map == null) return chosen;
        var known = new HashSet<string>(tools);
        foreach (var pair in map) {
            string level = pair.Value == null ? "" : Convert.ToString(pair.Value).Trim().ToLowerInvariant();
            if (!known.Contains(pair.Key)) throw new ArgumentException("思考深度选择里有不在队伍中的 AI");
            if (level.Length == 0) continue;
            if (!ValidEffort(level)) throw new ArgumentException("思考深度无效");
            chosen[pair.Key] = level;
        }
        return chosen;
    }
}
}
