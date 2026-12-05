using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// Structured conversation driver for Pi (`pi --mode rpc`): newline-delimited JSON-RPC over stdio.
/// Handles streaming text/thinking deltas, tool execution lifecycle, in-turn steering, extension UI dialogs
/// (`confirm`, `select`, `input`, `editor`) and oversized-frame prefix recovery so large outputs never stall turns.
public sealed class PiChat : Chat {
    static readonly Regex SkippedToolEnd = new Regex(@"^\{\""type\"":\""tool_execution_end\"",\""toolCallId\"":\""([^\""\\]+)\"",\""toolName\"":\""([^\""\\]+)\""");
    static readonly Regex SkippedLifecycle = new Regex(@"^\{\""type\"":\""(turn_end|agent_end|compaction_end|auto_compaction_end)\""");

    int nextId;
    bool streaming;
    string activeTextId = "", activeThoughtId = "";
    readonly HashSet<string> steps = new HashSet<string>();
    sealed class Queued { public string Text, Id; public IList<Attachment> Attachments; }
    readonly Queue<Queued> pending = new Queue<Queued>();

    public PiChat(string folder, Action<string> emit) : base("pi", folder, emit) { }

    public static string Arguments(string session, bool resume, string model, string effort) {
        string args = "--mode rpc";
        if (resume && !String.IsNullOrEmpty(session)) args += " --session " + session;
        if (!String.IsNullOrEmpty(model)) args += " --model " + model;
        if (!String.IsNullOrEmpty(effort)) args += " --thinking " + effort;
        return args;
    }

    protected override void Begin(string launcher, string session, bool resume, string mode) {
        if (!resume) session = "";
        if (session.Length > 0 && !RemoteCli.Tool.Pi.ValidSession(session)) throw new ArgumentException("对话编号无效");
        Run(launcher, Arguments(session, resume, model, effort));
        if (listing) {
            SendCommand("get_available_models", null);
            return;
        }
        SendCommand("get_state", null);
        lock (gate) State("idle");
    }

    string SendCommand(string type, Dictionary<string, object> fields) {
        string cid = "r" + (++nextId);
        var msg = fields != null ? new Dictionary<string, object>(fields) : new Dictionary<string, object>();
        msg["id"] = cid;
        msg["type"] = type;
        Send(msg);
        return cid;
    }

    public override void Say(string text, string id, IList<Attachment> attachments = null) {
        string shown = Attachments.WithText(text, attachments);
        lock (gate) {
            if (Closed || Status == "ended") throw new InvalidOperationException("对话已结束");
            if (stopping) {
                pending.Enqueue(new Queued { Text = text, Id = id ?? "", Attachments = attachments });
                State("busy");
                return;
            }
            var extra = !String.IsNullOrEmpty(id) ? new Dictionary<string, object> { { "op", id } } : null;
            Item("u" + Guid.NewGuid().ToString("N").Substring(0, 12), "user", shown, extra);
            bool steerNow = streaming;
            streaming = true;
            activeTextId = activeThoughtId = "";
            if (Status != "confirm") State("busy");
            SendCommand(steerNow ? "steer" : "prompt", new Dictionary<string, object> { { "message", shown } });
        }
    }

    public override void Stop() {
        lock (gate) {
            if (!streaming && Status != "busy" && Status != "confirm") throw new InvalidOperationException("它现在没有在执行");
            stopping = true;
            pending.Clear();
        }
        CancelConfirmations();
        SendCommand("abort", null);
    }

    protected override void Received(Dictionary<string, object> m) {
        string type = Text(m, "type");
        if (type == "response") {
            HandleResponse(m);
            return;
        }
        if (type == "message_start" || type == "message_update" || type == "message_end") {
            HandleMessageEvent(type, m);
            return;
        }
        if (type == "tool_execution_start" || type == "tool_execution_update" || type == "tool_execution_end") {
            HandleToolEvent(type, m);
            return;
        }
        if (type == "extension_ui_request") {
            HandleDialog(m);
            return;
        }
        if (type == "agent_end" || type == "turn_end") {
            FinishTurn(type == "agent_end", m);
            return;
        }
        if (type == "auto_retry_start") {
            string reason = Text(m, "errorMessage");
            if (reason.Length > 0) Note("正在重试：" + Cut(reason, 200));
            return;
        }
        if (type == "auto_retry_end" && false.Equals(At(m, "success"))) {
            string reason = Text(m, "finalError");
            if (reason.Length > 0) Note("重试失败：" + Cut(reason, 400));
        }
    }

    void HandleResponse(Dictionary<string, object> m) {
        string cmd = Text(m, "command");
        bool ok = true.Equals(At(m, "success"));
        var data = At(m, "data");
        if (cmd == "get_available_models") {
            var choices = new List<Models.Choice>();
            foreach (var one in Many(data, "models")) {
                string id = Text(one, "id");
                string provider = Text(one, "provider");
                string full = provider.Length > 0 && id.Length > 0 && id.IndexOf('/') < 0 ? provider + "/" + id : id;
                string label = Text(one, "name");
                if (full.Length > 0) choices.Add(new Models.Choice { Id = full, Label = label.Length > 0 ? label : full });
            }
            if (listing) Offer(choices);
            else NotifyModelsObserved(choices);
            return;
        }
        if (cmd == "get_state" && ok && data != null) {
            string sid = Text(data, "sessionId");
            if (sid.Length > 0) Known(sid);
            bool busy = true.Equals(At(data, "isStreaming"));
            streaming = busy;
            State(busy ? "busy" : "idle");
            return;
        }
        if ((cmd == "prompt" || cmd == "steer") && !ok) {
            string err = Text(m, "error");
            streaming = false;
            Note("Pi 没有收下消息：" + (err.Length > 0 ? err : "请求失败"));
            TurnEnded("failed", err);
            State("idle");
        }
    }

    void HandleMessageEvent(string type, Dictionary<string, object> m) {
        var msg = At(m, "message");
        string role = Text(msg, "role");
        if (type == "message_start") {
            if (role == "assistant") {
                activeTextId = activeThoughtId = "";
                if (Status == "idle") State("busy");
            }
            return;
        }
        if (type == "message_update") {
            var ev = At(m, "assistantMessageEvent");
            string evType = Text(ev, "type");
            string delta = Text(ev, "delta");
            if (delta.Length == 0) return;
            if (evType == "text_delta") {
                if (activeTextId.Length == 0) { activeTextId = "m" + Guid.NewGuid().ToString("N").Substring(0, 12); activeThoughtId = ""; Item(activeTextId, "text", ""); }
                Append("more", activeTextId, delta);
            } else if (evType == "thinking_delta") {
                if (activeThoughtId.Length == 0) { activeThoughtId = "t" + Guid.NewGuid().ToString("N").Substring(0, 12); activeTextId = ""; Item(activeThoughtId, "thought", ""); }
                Append("more", activeThoughtId, delta);
            }
            return;
        }
        if (type == "message_end" && role == "assistant") {
            string stopReason = Text(msg, "stopReason");
            string errMsg = Text(msg, "errorMessage");
            // If no streaming deltas arrived, emit full content blocks cleanly.
            if (activeTextId.Length == 0) {
                var content = At(msg, "content");
                string plain = content as string;
                if (!String.IsNullOrWhiteSpace(plain)) {
                    activeTextId = "m" + Guid.NewGuid().ToString("N").Substring(0, 12);
                    Item(activeTextId, "text", plain);
                } else {
                    foreach (var part in Many(msg, "content")) {
                        string pt = Text(part, "type");
                        if (pt == "thinking" && activeThoughtId.Length == 0) {
                            string th = Text(part, "thinking");
                            if (!String.IsNullOrWhiteSpace(th)) { activeThoughtId = "t" + Guid.NewGuid().ToString("N").Substring(0, 12); Item(activeThoughtId, "thought", th); }
                        } else if (pt == "text") {
                            string tx = Text(part, "text");
                            if (!String.IsNullOrWhiteSpace(tx)) { activeTextId = "m" + Guid.NewGuid().ToString("N").Substring(0, 12); Item(activeTextId, "text", tx); }
                        }
                    }
                }
            }
            if ((stopReason == "error" || !String.IsNullOrEmpty(errMsg)) && !stopping) {
                Note(errMsg.Length > 0 ? errMsg : "Pi 执行出错");
            }
        }
    }

    void HandleToolEvent(string type, Dictionary<string, object> m) {
        string id = Text(m, "toolCallId");
        if (id.Length == 0) return;
        string name = Text(m, "toolName");
        activeTextId = activeThoughtId = "";
        if (type == "tool_execution_start" || !steps.Contains(id)) {
            steps.Add(id);
            var args = At(m, "args");
            string title = Brief(name, args);
            string detail = Text(args, "command");
            if (detail.Length == 0) detail = Text(args, "path");
            var more = new Dictionary<string, object> { { "name", name.Length > 0 ? name : "tool" }, { "state", "run" } };
            if (detail.Length > 0) more["detail"] = Cut(detail, 2000);
            Item(id, "step", Cut(title, 200), more);
        }
        if (type == "tool_execution_update") {
            string chunk = ExtractToolText(At(m, "partialResult"));
            if (chunk.Length > 0) Append("out", id, chunk);
        } else if (type == "tool_execution_end") {
            bool ok = !true.Equals(At(m, "isError"));
            string result = ExtractToolText(At(m, "result"));
            Done(id, ok, result);
        }
    }

    string ExtractToolText(object raw) {
        if (raw == null) return "";
        if (raw is string) return (string)raw;
        var parts = Many(raw, "content").Select(one => Text(one, "text")).Where(s => s.Length > 0).ToList();
        if (parts.Count > 0) return String.Join("\n", parts);
        string direct = Text(raw, "output");
        if (direct.Length > 0) return direct;
        return Text(raw, "text");
    }

    void HandleDialog(Dictionary<string, object> m) {
        object reqId = At(m, "id");
        string method = Text(m, "method");
        string title = Text(m, "title");
        string message = Text(m, "message");
        var req = new Dictionary<string, object> { { "id", reqId }, { "method", method } };
        if (method == "confirm") {
            Ask(req, "tool", title.Length > 0 ? title : "确认操作", message, false);
            return;
        }
        if (method == "select") {
            var opts = Many(m, "options").Select(Convert.ToString).Where(s => !String.IsNullOrEmpty(s)).ToList();
            if (opts.Count > 0) {
                Ask(req, "question", title.Length > 0 ? title : "请选择", message, false, opts);
                return;
            }
        }
        // Unsupported free-text input/editor dialogs cancel gracefully so Pi does not block forever.
        Send(new Dictionary<string, object> { { "type", "extension_ui_response" }, { "id", reqId }, { "cancelled", true } });
    }

    protected override void Reply(Asked asked, string decision) {
        var req = (Dictionary<string, object>)asked.Request;
        object reqId = At(req, "id");
        string method = Text(req, "method");
        var resp = new Dictionary<string, object> { { "type", "extension_ui_response" }, { "id", reqId } };
        if (method == "confirm") {
            resp["confirmed"] = decision == "allow" || decision == "always";
        } else if (method == "select" && decision != null && decision.StartsWith("choice:", StringComparison.Ordinal)) {
            int idx;
            if (Int32.TryParse(decision.Substring(7), out idx) && idx >= 0 && idx < asked.Choices.Count)
                resp["value"] = asked.Choices[idx];
            else resp["cancelled"] = true;
        } else {
            resp["cancelled"] = true;
        }
        Send(resp);
    }

    void FinishTurn(bool agentEnded, Dictionary<string, object> m) {
        if (!agentEnded && !streaming) return;
        streaming = false;
        activeTextId = activeThoughtId = "";
        if (stopping && pending.Count > 0) {
            TurnEndedQuiet("stopped", "");
            var batch = new List<Queued>();
            while (pending.Count > 0) batch.Add(pending.Dequeue());
            var texts = new List<string>();
            string firstId = "";
            foreach (var one in batch) {
                string piece = Attachments.WithText(one.Text, one.Attachments);
                if (piece.Length > 0) texts.Add(piece);
                if (firstId.Length == 0 && one.Id.Length > 0) firstId = one.Id;
            }
            if (texts.Count > 0) {
                string merged = String.Join("\n\n", texts.ToArray());
                var extra = firstId.Length > 0 ? new Dictionary<string, object> { { "op", firstId } } : null;
                Item("u" + Guid.NewGuid().ToString("N").Substring(0, 12), "user", merged, extra);
                streaming = true;
                State("busy");
                SendCommand("prompt", new Dictionary<string, object> { { "message", merged } });
                return;
            }
        }
        string how = stopping ? "stopped" : "done";
        TurnEnded(how, "");
        State(asks.Count > 0 ? "confirm" : "idle");
    }

    /// Recovers lifecycle transitions from oversized JSONL lines that exceeded parser bounds so turns never stall.
    protected override void OnMalformedLine(string line) {
        if (String.IsNullOrEmpty(line)) return;
        string prefix = line.Length > 512 ? line.Substring(0, 512) : line;
        var toolEnd = SkippedToolEnd.Match(prefix);
        if (toolEnd.Success) {
            Done(toolEnd.Groups[1].Value, true, "（输出过大，已省略）");
            return;
        }
        var life = SkippedLifecycle.Match(prefix);
        if (life.Success && (life.Groups[1].Value == "agent_end" || life.Groups[1].Value == "turn_end")) {
            FinishTurn(life.Groups[1].Value == "agent_end", new Dictionary<string, object>());
        }
    }
}
}
