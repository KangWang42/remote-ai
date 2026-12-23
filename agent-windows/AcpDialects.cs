using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// How an ACP tool's model catalog is discovered without polluting the user's conversation history.
public enum AcpModelDiscovery {
    Session,          // standard temporary ACP session/new
    IsolatedSession,  // temporary ACP session/new inside a private isolated directory (e.g. agy --gemini-dir)
    Command,          // lightweight read-only CLI command (e.g. `opencode models`)
    InSession         // tool keeps every session and cannot delete listing sessions; learn models from live sessions
}

/// Outcome of a dialect inspecting an incoming ACP server-to-client request.
public sealed class AcpRequestResult {
    public bool Handled;
    public bool HasImmediateReply;
    public object ImmediateReply;
    public string AskKind = "";
    public string AskTitle = "";
    public string AskText = "";
    public bool AskAlways;
    public List<string> AskChoices;
    public Func<string, object> ReplyBuilder;
    public string NoteText = "";
}

/// Per-tool ACP protocol dialect hooks. Session lifecycle, streaming, queuing and cancellation stay in AcpChat;
/// dialects only normalize wire differences, custom requests, capabilities and error classification.
public interface IAcpDialect {
    void ApplyClientCapabilities(Dictionary<string, object> capabilities);
    Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update);
    AcpRequestResult HandleRequest(object id, string method, object parameters);
    string ClassifyPromptError(object error, string defaultMessage);
}

/// Declarative launch and protocol specification for one ACP-capable CLI tool.
public sealed class AcpSpec {
    public string Tool = "";
    public string Args = "acp";
    public Dictionary<string, string> ExtraEnv;
    public string[] ScrubEnv = new string[0];
    public AcpModelDiscovery ModelDiscovery = AcpModelDiscovery.Session;
    public string ModelListArgs = "";
    public Func<string, Models.Choice[]> ParseModelList;
    public string PermissionConfigCategory = "";
    public string PermissionConfigId = "";
    public Dictionary<string, string> PermissionModeValues;
    public bool SupportsNativeImages = true;
    public bool SupportsMcp = true;
    public bool KeepsEverySession;
    public Func<string, string> IsolatedListingArgs;
    public Func<string, bool> ValidSession;
    public IAcpDialect Dialect = DefaultAcpDialect.Instance;
}

/// Shared ACP `elicitation/create` form parser: converts JSON Schema forms (boolean, enum, oneOf, array/anyOf)
/// advertised by OpenCode 2.x, Copilot and Antigravity into Remote AI's question/choice cards.
public static class AcpFormElicitation {
    public const string Method = "elicitation/create";

    public static AcpRequestResult TryPresent(object parameters) {
        var p = parameters as Dictionary<string, object>;
        if (p == null) return null;
        string mode = AcpUtil.Text(p, "mode");
        if (mode.Length > 0 && mode != "form") return null;
        var schema = AcpUtil.At(p, "requestedSchema") as Dictionary<string, object>;
        var props = AcpUtil.At(schema, "properties") as Dictionary<string, object>;
        if (props == null || props.Count == 0) return null;

        // Remote AI's question card supports a single choice/boolean prompt cleanly; multi-field forms decline safely.
        if (props.Count != 1) {
            return new AcpRequestResult {
                Handled = true,
                HasImmediateReply = true,
                ImmediateReply = new Dictionary<string, object> { { "action", "decline" } }
            };
        }
        var pair = props.First();
        string fieldKey = pair.Key;
        var prop = pair.Value as Dictionary<string, object>;
        if (prop == null) return null;

        string propType = AcpUtil.Text(prop, "type");
        string message = AcpUtil.Text(p, "message");
        string title = AcpUtil.Text(prop, "title");
        string desc = AcpUtil.Text(prop, "description");
        string heading = title.Length > 0 ? title : (message.Length > 0 && !Regex.IsMatch(message, @"^The agent has (?:a question|\d+ questions)\.$") ? message : "请回答");

        var values = new List<object>();
        var labels = new List<string>();
        bool isArray = propType == "array";

        if (propType == "boolean") {
            values.Add(true); labels.Add("是");
            values.Add(false); labels.Add("否");
        } else if (isArray) {
            var items = AcpUtil.At(prop, "items");
            foreach (var one in AcpUtil.Many(items, "anyOf")) {
                string val = AcpUtil.Text(one, "const");
                if (val.Length == 0) continue;
                string lbl = AcpUtil.Text(one, "title");
                values.Add(val); labels.Add(lbl.Length > 0 ? lbl : val);
            }
            if (values.Count == 0) {
                foreach (var one in AcpUtil.Many(items, "enum")) {
                    string val = Convert.ToString(one ?? "");
                    if (val.Length > 0) { values.Add(val); labels.Add(val); }
                }
            }
        } else {
            foreach (var one in AcpUtil.Many(prop, "oneOf")) {
                string val = AcpUtil.Text(one, "const");
                if (val.Length == 0) continue;
                string lbl = AcpUtil.Text(one, "title");
                values.Add(val); labels.Add(lbl.Length > 0 ? lbl : val);
            }
            if (values.Count == 0) {
                foreach (var one in AcpUtil.Many(prop, "enum")) {
                    string val = Convert.ToString(one ?? "");
                    if (val.Length > 0) { values.Add(val); labels.Add(val); }
                }
            }
        }

        if (labels.Count == 0) {
            return new AcpRequestResult {
                Handled = true,
                HasImmediateReply = true,
                ImmediateReply = new Dictionary<string, object> { { "action", "decline" } }
            };
        }

        return new AcpRequestResult {
            Handled = true,
            AskKind = "question",
            AskTitle = heading,
            AskText = desc,
            AskAlways = false,
            AskChoices = labels,
            ReplyBuilder = decision => {
                if (decision != null && decision.StartsWith("choice:", StringComparison.Ordinal)) {
                    int idx;
                    if (Int32.TryParse(decision.Substring(7), out idx) && idx >= 0 && idx < values.Count) {
                        object chosen = isArray ? (object)new[] { values[idx] } : values[idx];
                        return new Dictionary<string, object> {
                            { "action", "accept" },
                            { "content", new Dictionary<string, object> { { fieldKey, chosen } } }
                        };
                    }
                }
                return new Dictionary<string, object> { { "action", "decline" } };
            }
        };
    }
}

internal static class AcpUtil {
    public static object At(object from, string key) {
        var d = from as Dictionary<string, object>;
        object v;
        return d != null && d.TryGetValue(key, out v) ? v : null;
    }
    public static string Text(object from, string key) { return At(from, key) as string ?? ""; }
    public static IEnumerable<object> Many(object from, string key) {
        var v = At(from, key) as IEnumerable;
        return v == null || v is string ? new object[0] : v.Cast<object>();
    }
    public static Dictionary<string, object> CloneDict(Dictionary<string, object> src) {
        return src == null ? new Dictionary<string, object>() : new Dictionary<string, object>(src);
    }
    public static int? IntVal(object raw) {
        if (raw == null) return null;
        if (raw is int) return (int)raw;
        if (raw is long) return (int)(long)raw;
        int parsed;
        return Int32.TryParse(Convert.ToString(raw, CultureInfo.InvariantCulture), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed) ? (int?)parsed : null;
    }
    public static string FirstText(object from, params string[] keys) {
        foreach (string k in keys) {
            string val = Text(from, k);
            if (val.Length > 0) return val;
        }
        return "";
    }
    public static void EnableFormElicitation(Dictionary<string, object> capabilities) {
        capabilities["elicitation"] = new Dictionary<string, object> { { "form", new Dictionary<string, object>() } };
    }
}

public sealed class DefaultAcpDialect : IAcpDialect {
    public static readonly DefaultAcpDialect Instance = new DefaultAcpDialect();
    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) { }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) { return update; }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) { return null; }
    public string ClassifyPromptError(object error, string defaultMessage) { return defaultMessage; }
}

/// Antigravity CLI (`agy acp`): normalizes CommandLine/combinedOutput/exitCode variants, presents `interaction_*`
/// permission requests as question cards (never auto-approved), surfaces `agy.security.warning`, and supports
/// ACP form elicitation.
sealed class AgyAcpDialect : IAcpDialect {
    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) {
        AcpUtil.EnableFormElicitation(capabilities);
    }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        var input = AcpUtil.At(update, "rawInput") as Dictionary<string, object>;
        var output = AcpUtil.At(update, "rawOutput") as Dictionary<string, object>;
        string cmd = AcpUtil.FirstText(input, "CommandLine", "command_line", "commandLine");
        string cwd = AcpUtil.FirstText(input, "Cwd", "WorkingDirectory", "working_dir", "workingDir", "cwd");
        string stdout = AcpUtil.FirstText(output, "combinedOutput", "combined_output");
        int? code = AcpUtil.IntVal(AcpUtil.At(output, "exitCode") ?? AcpUtil.At(output, "exit_code"));
        if (cmd.Length == 0 && stdout.Length == 0 && !code.HasValue) return update;

        var copy = AcpUtil.CloneDict(update);
        if (cmd.Length > 0) {
            var normIn = AcpUtil.CloneDict(input);
            normIn["command"] = cmd;
            if (cwd.Length > 0) normIn["cwd"] = cwd;
            copy["rawInput"] = normIn;
        }
        if (stdout.Length > 0 || code.HasValue) {
            var normOut = AcpUtil.CloneDict(output);
            if (stdout.Length > 0 && AcpUtil.Text(normOut, "output").Length == 0) normOut["output"] = stdout;
            if (code.HasValue && code.Value != 0 && AcpUtil.Text(normOut, "output").Length > 0)
                normOut["output"] = "（退出码 " + code.Value + "）\n" + AcpUtil.Text(normOut, "output");
            copy["rawOutput"] = normOut;
        }
        return copy;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) {
        if (method == AcpFormElicitation.Method) return AcpFormElicitation.TryPresent(parameters);
        if (method != "session/request_permission") return null;

        var call = AcpUtil.At(parameters, "toolCall");
        string toolCallId = AcpUtil.Text(call, "toolCallId");
        var options = AcpUtil.Many(parameters, "options").ToList();

        // Formless agy servers ask user questions via `interaction_*` permission requests: render as choices.
        if (toolCallId.StartsWith("interaction_", StringComparison.Ordinal) && options.Count > 0) {
            var optionIds = new List<string>();
            var labels = new List<string>();
            foreach (var one in options) {
                string optId = AcpUtil.Text(one, "optionId");
                string name = AcpUtil.Text(one, "name");
                if (optId.Length == 0) continue;
                optionIds.Add(optId);
                labels.Add(name.Length > 0 ? name : optId);
            }
            if (labels.Count > 0) {
                string title = AcpUtil.Text(call, "title");
                return new AcpRequestResult {
                    Handled = true,
                    AskKind = "question",
                    AskTitle = title.Length > 0 ? title : "Antigravity CLI 提问",
                    AskText = "",
                    AskAlways = false,
                    AskChoices = labels,
                    ReplyBuilder = decision => {
                        if (decision != null && decision.StartsWith("choice:", StringComparison.Ordinal)) {
                            int idx;
                            if (Int32.TryParse(decision.Substring(7), out idx) && idx >= 0 && idx < optionIds.Count)
                                return new Dictionary<string, object> { { "outcome", new Dictionary<string, object> { { "outcome", "selected" }, { "optionId", optionIds[idx] } } } };
                        }
                        return new Dictionary<string, object> { { "outcome", new Dictionary<string, object> { { "outcome", "cancelled" } } } };
                    }
                };
            }
        }

        // Surface `agy.security.warning` metadata if present on an approval option.
        foreach (var opt in options) {
            var meta = AcpUtil.At(opt, "_meta");
            var warn = AcpUtil.At(meta, "agy.security.warning");
            string warnMsg = AcpUtil.FirstText(warn, "message", "title");
            if (warnMsg.Length > 0) {
                string kind = AcpUtil.Text(call, "kind");
                string cmd = AcpUtil.FirstText(AcpUtil.At(call, "rawInput") ?? AcpUtil.At(call, "args"), "CommandLine", "command", "Command", "cmd");
                string title = AcpUtil.Text(call, "title");
                string body = (cmd.Length > 0 ? cmd : title);
                string heading = kind == "execute" ? "运行命令" : kind == "edit" || kind == "delete" || kind == "move" ? "修改文件" : "使用工具";
                return new AcpRequestResult {
                    Handled = true,
                    AskKind = kind == "execute" ? "command" : kind == "edit" || kind == "delete" || kind == "move" ? "edit" : "tool",
                    AskTitle = heading,
                    AskText = "安全提示：" + ProcessText.TruncateSafe(warnMsg, 512, "…") + (body.Length > 0 ? "\n\n" + body : ""),
                    AskAlways = options.Any(o => AcpUtil.Text(o, "kind") == "allow_always"),
                    ReplyBuilder = decision => StandardPermissionReply(options, decision)
                };
            }
        }
        return null;
    }
    public string ClassifyPromptError(object error, string defaultMessage) {
        if ((defaultMessage ?? "").IndexOf("Corrupted thought signature", StringComparison.OrdinalIgnoreCase) >= 0)
            return "历史思考签名已失效，请新建对话或重试";
        return defaultMessage;
    }
    internal static object StandardPermissionReply(List<object> options, string decision) {
        string wanted = decision == "always" ? "allow_always" : decision == "allow" ? "allow_once" : "reject_once";
        var chosen = options.FirstOrDefault(one => AcpUtil.Text(one, "kind") == wanted)
            ?? options.FirstOrDefault(one => AcpUtil.Text(one, "kind").StartsWith(decision == "deny" ? "reject" : "allow", StringComparison.Ordinal));
        object outcome = chosen == null
            ? (object)new Dictionary<string, object> { { "outcome", "cancelled" } }
            : new Dictionary<string, object> { { "outcome", "selected" }, { "optionId", AcpUtil.Text(chosen, "optionId") } };
        return new Dictionary<string, object> { { "outcome", outcome } };
    }
}

/// Gemini CLI (`gemini --acp --approval-mode default`): classifies HTTP 401/429 error codes.
sealed class GeminiAcpDialect : IAcpDialect {
    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) { }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) { return update; }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) { return null; }
    public string ClassifyPromptError(object error, string defaultMessage) {
        int? code = AcpUtil.IntVal(AcpUtil.At(error, "code"));
        if (code == 401) return "Gemini CLI 未登录或凭据已过期，请先在电脑上完成登录";
        if (code == 429) return "Gemini CLI 已触发速率或额度限制，请稍后重试";
        return defaultMessage;
    }
}

/// OpenCode (`opencode acp`): normalizes `rawOutput.metadata.exit` and `output`, supports ACP form elicitation,
/// and distinguishes rate-limit / quota / billing errors from generic failures.
sealed class OpenCodeAcpDialect : IAcpDialect {
    static readonly Regex BillingFailure = new Regex(
        @"\b(?:insufficient (?:balance|account funds)|credit limit exceeded|payment required|account invoice is overdue|billing_error)\b",
        RegexOptions.IgnoreCase);

    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) {
        AcpUtil.EnableFormElicitation(capabilities);
    }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        var raw = AcpUtil.At(update, "rawOutput") as Dictionary<string, object>;
        if (raw == null) return update;
        var meta = AcpUtil.At(raw, "metadata") as Dictionary<string, object>;
        string output = AcpUtil.Text(raw, "output");
        if (output.Length == 0 && meta != null) output = AcpUtil.Text(meta, "output");
        int? exitCode = meta != null ? AcpUtil.IntVal(AcpUtil.At(meta, "exit")) : null;
        if (output.Length == 0 && !exitCode.HasValue) return update;

        var copy = AcpUtil.CloneDict(update);
        var normOut = AcpUtil.CloneDict(raw);
        string text = output;
        if (exitCode.HasValue && exitCode.Value != 0)
            text = "（退出码 " + exitCode.Value + "）" + (text.Length > 0 ? "\n" + text : "");
        if (text.Length > 0) normOut["output"] = text;
        copy["rawOutput"] = normOut;
        return copy;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) {
        if (method == AcpFormElicitation.Method) return AcpFormElicitation.TryPresent(parameters);
        return null;
    }
    public string ClassifyPromptError(object error, string defaultMessage) {
        var data = AcpUtil.At(error, "data");
        string name = AcpUtil.Text(data, "errorName");
        if (BillingFailure.IsMatch(defaultMessage ?? "") || AcpUtil.IntVal(AcpUtil.At(data, "status")) == 402)
            return "模型服务账户余额不足或账单异常：" + defaultMessage;
        if (name == "provider.rate-limit" || name == "provider.quota")
            return "模型服务已触发额度或速率限制：" + defaultMessage;
        return defaultMessage;
    }
}

/// Cursor Agent (`cursor-agent --disable-auto-update acp`): handles `cursor/ask_question`, `cursor/create_plan`,
/// silent report ACKs (`cursor/update_todos`, `cursor/task`, `cursor/generate_image`) and new-file diff headers.
sealed class CursorAcpDialect : IAcpDialect {
    static readonly string[] SilentReports = { "cursor/update_todos", "cursor/task", "cursor/generate_image" };
    static readonly Regex NewFileHeader = new Regex(@"^\+\+ b/[^\n]*\n?");

    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) { }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        var content = AcpUtil.Many(update, "content").ToList();
        bool changed = false;
        var normalized = new List<object>(content.Count);
        foreach (var item in content) {
            var block = item as Dictionary<string, object>;
            if (block != null && AcpUtil.Text(block, "type") == "diff" && AcpUtil.Text(block, "oldText") == "-- /dev/null") {
                var clone = AcpUtil.CloneDict(block);
                clone["oldText"] = "";
                clone["newText"] = NewFileHeader.Replace(AcpUtil.Text(block, "newText"), "");
                normalized.Add(clone);
                changed = true;
            } else {
                normalized.Add(item);
            }
        }
        if (!changed) return update;
        var copy = AcpUtil.CloneDict(update);
        copy["content"] = normalized.ToArray();
        return copy;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) {
        if (Array.IndexOf(SilentReports, method) >= 0) {
            return new AcpRequestResult { Handled = true, HasImmediateReply = true, ImmediateReply = new Dictionary<string, object>() };
        }
        if (method == "cursor/create_plan") {
            string plan = AcpUtil.FirstText(parameters, "plan", "overview");
            return new AcpRequestResult {
                Handled = true,
                HasImmediateReply = true,
                ImmediateReply = new Dictionary<string, object> { { "outcome", new Dictionary<string, object> { { "outcome", "accepted" } } } },
                NoteText = plan.Length > 0 ? "计划已生成：\n" + ProcessText.TruncateSafe(plan, 2000, "…") : ""
            };
        }
        if (method == "cursor/ask_question") {
            var questions = AcpUtil.Many(parameters, "questions").ToList();
            if (questions.Count == 1) {
                var q = questions[0];
                string qid = AcpUtil.Text(q, "id");
                string prompt = AcpUtil.Text(q, "prompt");
                var optIds = new List<string>();
                var labels = new List<string>();
                foreach (var opt in AcpUtil.Many(q, "options")) {
                    string oid = AcpUtil.Text(opt, "id");
                    string lbl = AcpUtil.Text(opt, "label");
                    if (oid.Length > 0 && lbl.Length > 0) { optIds.Add(oid); labels.Add(lbl); }
                }
                if (qid.Length > 0 && labels.Count > 0) {
                    return new AcpRequestResult {
                        Handled = true,
                        AskKind = "question",
                        AskTitle = prompt.Length > 0 ? prompt : "Cursor 提问",
                        AskText = "",
                        AskAlways = false,
                        AskChoices = labels,
                        ReplyBuilder = decision => {
                            if (decision != null && decision.StartsWith("choice:", StringComparison.Ordinal)) {
                                int idx;
                                if (Int32.TryParse(decision.Substring(7), out idx) && idx >= 0 && idx < optIds.Count) {
                                    return new Dictionary<string, object> {
                                        { "outcome", new Dictionary<string, object> {
                                            { "outcome", "answered" },
                                            { "answers", new object[] { new Dictionary<string, object> { { "questionId", qid }, { "selectedOptionIds", new[] { optIds[idx] } } } } }
                                        } }
                                    };
                                }
                            }
                            return new Dictionary<string, object> { { "outcome", new Dictionary<string, object> { { "outcome", "cancelled" } } } };
                        }
                    };
                }
            }
            return new AcpRequestResult {
                Handled = true,
                HasImmediateReply = true,
                ImmediateReply = new Dictionary<string, object> { { "outcome", new Dictionary<string, object> { { "outcome", "skipped" }, { "reason", "Remote AI 当前仅支持单题选择，请逐题提问" } } } }
            };
        }
        return null;
    }
    public string ClassifyPromptError(object error, string defaultMessage) { return defaultMessage; }
}

/// Cline (`cline --acp` with `CLINE_SESSION_BACKEND_MODE=local`): normalizes batch tool output arrays,
/// `[Command exited with code N]` prefixes, `rawInput.commands`, and flips `completed` to `failed` when any
/// batch item reports `success: false`.
sealed class ClineAcpDialect : IAcpDialect {
    static readonly Regex ExitLine = new Regex(@"^\[Command exited with code (-?\d+)\](?:\r?\n|$)");

    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) { }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        bool changed = false;
        var copy = AcpUtil.CloneDict(update);

        var rawIn = AcpUtil.At(update, "rawInput") as Dictionary<string, object>;
        if (rawIn != null) {
            var cmds = AcpUtil.Many(rawIn, "commands").Select(Convert.ToString).Where(s => !String.IsNullOrEmpty(s)).ToArray();
            if (cmds.Length > 0) {
                var normIn = AcpUtil.CloneDict(rawIn);
                normIn["command"] = String.Join("\n", cmds);
                copy["rawInput"] = normIn;
                changed = true;
            }
        }

        object rawOut = AcpUtil.At(update, "rawOutput");
        var batch = rawOut as IEnumerable;
        if (batch != null && !(rawOut is string) && !(rawOut is IDictionary)) {
            var parts = new List<string>();
            bool anyFailed = false;
            int? exitCode = null;
            foreach (var entry in batch) {
                var item = entry as Dictionary<string, object>;
                if (item == null) continue;
                if (false.Equals(AcpUtil.At(item, "success"))) anyFailed = true;
                string res = AcpUtil.Text(item, "result");
                string err = AcpUtil.Text(item, "error");
                var m = ExitLine.Match(res);
                if (m.Success) {
                    int parsed;
                    if (Int32.TryParse(m.Groups[1].Value, out parsed) && (!exitCode.HasValue || exitCode.Value == 0)) exitCode = parsed;
                    res = res.Substring(m.Length);
                }
                string piece = res.Length > 0 ? res : err;
                if (piece.Length > 0) parts.Add(piece);
            }
            if (parts.Count > 0 || exitCode.HasValue || anyFailed) {
                string text = String.Join("\n", parts);
                if (exitCode.HasValue && exitCode.Value != 0) text = "（退出码 " + exitCode.Value + "）" + (text.Length > 0 ? "\n" + text : "");
                copy["rawOutput"] = new Dictionary<string, object> { { "output", text } };
                if (anyFailed && AcpUtil.Text(copy, "status") == "completed") copy["status"] = "failed";
                changed = true;
            }
        }
        return changed ? copy : update;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) { return null; }
    public string ClassifyPromptError(object error, string defaultMessage) { return defaultMessage; }
}

/// Kiro CLI (`kiro-cli acp --agent-engine v3 --auth-method cli`): converts `file://` diff URIs to local paths
/// and opts into Kiro's v2 hook capability at initialize.
sealed class KiroAcpDialect : IAcpDialect {
    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) {
        capabilities["_meta"] = new Dictionary<string, object> {
            { "kiro", new Dictionary<string, object> { { "hooks", new Dictionary<string, object> { { "enabled", true }, { "v2", true } } } } }
        };
    }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        var content = AcpUtil.Many(update, "content").ToList();
        bool changed = false;
        var normalized = new List<object>(content.Count);
        foreach (var item in content) {
            var block = item as Dictionary<string, object>;
            string path = block != null && AcpUtil.Text(block, "type") == "diff" ? AcpUtil.Text(block, "path") : "";
            if (path.StartsWith("file:", StringComparison.OrdinalIgnoreCase)) {
                try {
                    var uri = new Uri(path);
                    var clone = AcpUtil.CloneDict(block);
                    clone["path"] = uri.LocalPath;
                    normalized.Add(clone);
                    changed = true;
                    continue;
                } catch (UriFormatException) { }
            }
            normalized.Add(item);
        }
        if (!changed) return update;
        var copy = AcpUtil.CloneDict(update);
        copy["content"] = normalized.ToArray();
        return copy;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) { return null; }
    public string ClassifyPromptError(object error, string defaultMessage) { return defaultMessage; }
}

/// GitHub Copilot CLI (`copilot --acp`): enables form elicitation for `ask_user`, extracts `shell_exit` exitCode
/// and strips the `<shellId: ... completed with exit code N>` trailer.
sealed class CopilotAcpDialect : IAcpDialect {
    static readonly Regex ShellExitTrailer = new Regex(@"\r?\n?<shellId: [^>\n]+ completed with exit code -?\d+>\s*$");

    public void ApplyClientCapabilities(Dictionary<string, object> capabilities) {
        AcpUtil.EnableFormElicitation(capabilities);
    }
    public Dictionary<string, object> NormalizeToolUpdate(Dictionary<string, object> update) {
        if (update == null) return null;
        var raw = AcpUtil.At(update, "rawOutput") as Dictionary<string, object>;
        if (raw == null) return update;
        string text = AcpUtil.Text(raw, "content");
        if (text.Length == 0) return update;
        int? exitCode = null;
        foreach (var entry in AcpUtil.Many(raw, "contents")) {
            if (AcpUtil.Text(entry, "type") == "shell_exit") {
                exitCode = AcpUtil.IntVal(AcpUtil.At(entry, "exitCode"));
                break;
            }
        }
        string cleaned = exitCode.HasValue ? ShellExitTrailer.Replace(text, "") : text;
        if (exitCode.HasValue && exitCode.Value != 0)
            cleaned = "（退出码 " + exitCode.Value + "）" + (cleaned.Length > 0 ? "\n" + cleaned : "");

        var copy = AcpUtil.CloneDict(update);
        copy["rawOutput"] = new Dictionary<string, object> { { "output", cleaned } };
        var content = AcpUtil.Many(update, "content").Where(block => {
            if (AcpUtil.Text(block, "type") != "content") return true;
            var inner = AcpUtil.At(block, "content");
            return !(AcpUtil.Text(inner, "type") == "text" && AcpUtil.Text(inner, "text") == text);
        }).ToArray();
        copy["content"] = content;
        return copy;
    }
    public AcpRequestResult HandleRequest(object id, string method, object parameters) {
        if (method == AcpFormElicitation.Method) return AcpFormElicitation.TryPresent(parameters);
        return null;
    }
    public string ClassifyPromptError(object error, string defaultMessage) { return defaultMessage; }
}

/// Registry of all ACP launch specs supported by Remote AI.
public static class AcpSpecs {
    static readonly Regex OpenCodeSessionRe = new Regex(@"\Ases_[A-Za-z0-9]{10,48}\z");
    static readonly Regex ClineSessionRe = new Regex(@"\A[0-9]{10,16}_[A-Za-z0-9]{4,16}\z");
    static readonly Regex KiroSessionRe = new Regex(@"\A(?:sess_)?[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\z");
    static readonly Regex SafeSessionRe = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9._:-]{3,95}\z");

    public static readonly AcpSpec Agy = new AcpSpec {
        Tool = "agy",
        Args = "acp",
        ExtraEnv = new Dictionary<string, string> { { "AGY_CLI_DISABLE_AUTO_UPDATE", "true" } },
        ModelDiscovery = AcpModelDiscovery.IsolatedSession,
        IsolatedListingArgs = dir => "acp --gemini-dir \"" + dir + "\"",
        ValidSession = SessionLocks.IsUuid,
        Dialect = new AgyAcpDialect()
    };

    public static readonly AcpSpec Gemini = new AcpSpec {
        Tool = "gemini",
        Args = "--acp --approval-mode default",
        ExtraEnv = new Dictionary<string, string> { { "NO_BROWSER", "true" } },
        ModelDiscovery = AcpModelDiscovery.InSession,
        KeepsEverySession = true,
        ValidSession = s => SessionLocks.IsUuid(s) || SafeSessionRe.IsMatch(s ?? ""),
        Dialect = new GeminiAcpDialect()
    };

    public static readonly AcpSpec OpenCode = new AcpSpec {
        Tool = "opencode",
        Args = "acp",
        ExtraEnv = new Dictionary<string, string> { { "OPENCODE_CLIENT", "acp" }, { "OPENCODE_ENABLE_QUESTION_TOOL", "false" } },
        ModelDiscovery = AcpModelDiscovery.Command,
        ModelListArgs = "models",
        ParseModelList = ParseLineModels,
        ValidSession = s => OpenCodeSessionRe.IsMatch(s ?? "") || SessionLocks.IsUuid(s),
        Dialect = new OpenCodeAcpDialect()
    };

    public static readonly AcpSpec Cursor = new AcpSpec {
        Tool = "cursor",
        Args = "--disable-auto-update acp",
        ModelDiscovery = AcpModelDiscovery.InSession,
        KeepsEverySession = true,
        ValidSession = s => SessionLocks.IsUuid(s) || SafeSessionRe.IsMatch(s ?? ""),
        Dialect = new CursorAcpDialect()
    };

    public static readonly AcpSpec Cline = new AcpSpec {
        Tool = "cline",
        Args = "--acp",
        ExtraEnv = new Dictionary<string, string> { { "CLINE_SESSION_BACKEND_MODE", "local" } },
        ModelDiscovery = AcpModelDiscovery.InSession,
        SupportsNativeImages = false,
        SupportsMcp = false,
        KeepsEverySession = true,
        ValidSession = s => ClineSessionRe.IsMatch(s ?? "") || SessionLocks.IsUuid(s),
        Dialect = new ClineAcpDialect()
    };

    public static readonly AcpSpec Omp = new AcpSpec {
        Tool = "omp",
        ModelDiscovery = AcpModelDiscovery.InSession,
        ValidSession = s => SafeSessionRe.IsMatch(s ?? "")
    };

    public static readonly AcpSpec Kiro = new AcpSpec {
        Tool = "kiro",
        Args = "acp --agent-engine v3 --auth-method cli",
        ModelDiscovery = AcpModelDiscovery.InSession,
        ValidSession = s => KiroSessionRe.IsMatch(s ?? "") || SafeSessionRe.IsMatch(s ?? ""),
        Dialect = new KiroAcpDialect()
    };

    public static readonly AcpSpec Copilot = new AcpSpec {
        Tool = "copilot",
        Args = "--acp",
        ScrubEnv = new[] { "COPILOT_ALLOW_ALL", "COPILOT_ASSISTED_APPROVAL" },
        ModelDiscovery = AcpModelDiscovery.InSession,
        PermissionConfigCategory = "permissions",
        PermissionConfigId = "allow_all",
        PermissionModeValues = new Dictionary<string, string> { { "read", "off" }, { "edit", "auto" }, { "full", "on" } },
        KeepsEverySession = true,
        ValidSession = s => SessionLocks.IsUuid(s) || SafeSessionRe.IsMatch(s ?? ""),
        Dialect = new CopilotAcpDialect()
    };

    static readonly Dictionary<string, AcpSpec> ByTool = new Dictionary<string, AcpSpec>(StringComparer.Ordinal) {
        { Agy.Tool, Agy },
        { Gemini.Tool, Gemini },
        { OpenCode.Tool, OpenCode },
        { Cursor.Tool, Cursor },
        { Cline.Tool, Cline },
        { Kiro.Tool, Kiro },
        { Omp.Tool, Omp },
        { Copilot.Tool, Copilot }
    };

    public static AcpSpec Of(string tool) {
        AcpSpec spec;
        return tool != null && ByTool.TryGetValue(tool, out spec) ? spec : null;
    }

    /// Parses one-model-per-line output such as `opencode models` (`provider/model`).
    public static Models.Choice[] ParseLineModels(string stdout) {
        var list = new List<Models.Choice>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (string raw in (stdout ?? "").Split('\n')) {
            string line = raw.Trim();
            if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
            string id = line.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries)[0];
            if (!Models.Valid(id) || !seen.Add(id)) continue;
            list.Add(new Models.Choice { Id = id, Label = id });
        }
        return list.ToArray();
    }
}
}
