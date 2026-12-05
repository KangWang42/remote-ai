using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace RemoteCli {
/// Declarative per-tool TUI and Windows ConPTY adaptation rules (derived from Orca's live-verified TUI catalog):
/// composer readiness markers, Windows console input-record newline encoding, paste pacing, post-paste settle
/// delays, and OSC 10/11 color-query reply suppression.
public sealed class TuiProfile {
    public string Tool = "";
    /// Newline sequence for Windows TUIs that read Console Input Records instead of VT paste frames (e.g. Codex: "\x1b\r").
    public string WindowsPasteNewline = "";
    /// Milliseconds to wait between paste-end and Enter so the TUI attaches the paste before submitting (e.g. Claude: 50ms).
    public int PostPasteSubmitDelayMs;
    /// Extra settle milliseconds per logical line for TUIs that expand multiline pastes slowly (e.g. agy: 45ms/line).
    public int SubmitSettleMsPerLine;
    /// Extra milliseconds per character for Windows input-record TUIs (e.g. Codex: 3ms/char).
    public int InputRecordMsPerChar;
    /// Suppresses OSC 10/11 color query replies that some TUIs paint literally into their composer (e.g. agy).
    public bool SuppressOscColorReplies;
    /// Composer readiness signal kind (`claude`, `agy`, `copilot`, `opencode`, `quiet`).
    public string ReadySignal = "quiet";
}

public static class TuiAdaptation {
    /// Win11 bundled ConPTY ingest budget (~64 bytes/ms with safety margin).
    public const int WindowsConPtyBytesPerMs = 64;
    public const int ConPtyChunkBytes = 4096;
    const string PasteStart = "\x1b[200~";
    const string PasteEnd = "\x1b[201~";

    static readonly Dictionary<string, TuiProfile> Profiles = new Dictionary<string, TuiProfile>(StringComparer.Ordinal) {
        { "claude", new TuiProfile { Tool = "claude", PostPasteSubmitDelayMs = 50, ReadySignal = "claude" } },
        { "codex", new TuiProfile { Tool = "codex", WindowsPasteNewline = "\x1b\r", InputRecordMsPerChar = 3, PostPasteSubmitDelayMs = 80, ReadySignal = "quiet" } },
        { "agy", new TuiProfile { Tool = "agy", SubmitSettleMsPerLine = 45, SuppressOscColorReplies = true, PostPasteSubmitDelayMs = 50, ReadySignal = "agy" } },
        { "opencode", new TuiProfile { Tool = "opencode", PostPasteSubmitDelayMs = 80, ReadySignal = "opencode" } },
        { "copilot", new TuiProfile { Tool = "copilot", PostPasteSubmitDelayMs = 80, ReadySignal = "copilot" } },
        { "pi", new TuiProfile { Tool = "pi", PostPasteSubmitDelayMs = 60, ReadySignal = "quiet" } },
        { "cursor", new TuiProfile { Tool = "cursor", PostPasteSubmitDelayMs = 50, ReadySignal = "quiet" } },
        { "gemini", new TuiProfile { Tool = "gemini", PostPasteSubmitDelayMs = 50, ReadySignal = "quiet" } },
        { "cline", new TuiProfile { Tool = "cline", PostPasteSubmitDelayMs = 50, ReadySignal = "quiet" } },
        { "kiro", new TuiProfile { Tool = "kiro", PostPasteSubmitDelayMs = 50, ReadySignal = "quiet" } },
        { "qoder", new TuiProfile { Tool = "qoder", PostPasteSubmitDelayMs = 50, ReadySignal = "quiet" } }
    };

    public static TuiProfile ForTool(string tool) {
        TuiProfile found;
        return tool != null && Profiles.TryGetValue(tool, out found) ? found : new TuiProfile { Tool = tool ?? "" };
    }

    /// Formats a multiline prompt for delivery to a Windows ConPTY TUI, replacing bare newlines with the tool's
    /// input-record newline sequence (e.g. Alt+Enter for Codex) when required, or wrapping in bracketed paste.
    public static string FormatPastePayload(string tool, string text, bool bracketedPaste) {
        string normalized = (text ?? "").Replace("\r\n", "\n").Replace("\r", "\n");
        var profile = ForTool(tool);
        if (!String.IsNullOrEmpty(profile.WindowsPasteNewline)) {
            return normalized.Replace("\n", profile.WindowsPasteNewline);
        }
        if (bracketedPaste) return PasteStart + normalized + PasteEnd;
        return normalized.Replace("\n", " ");
    }

    /// Computes bounded settle wait (ms) between paste payload and submit Enter on Windows ConPTY.
    public static int ComputeSubmitDelayMs(string tool, string payload, int lineCount) {
        var profile = ForTool(tool);
        int byteCount = Encoding.UTF8.GetByteCount(payload ?? "");
        int ingestMs = byteCount > 0 ? (int)Math.Ceiling((double)byteCount / WindowsConPtyBytesPerMs) : 0;
        int inputRecordMs = profile.InputRecordMsPerChar > 0 ? Math.Min(4000, (payload ?? "").Length * profile.InputRecordMsPerChar) : 0;
        int lineSettleMs = profile.SubmitSettleMsPerLine > 0 ? Math.Min(3000, Math.Max(0, lineCount - 1) * profile.SubmitSettleMsPerLine) : 0;
        return Math.Min(5000, Math.Max(profile.PostPasteSubmitDelayMs, ingestMs + Math.Max(inputRecordMs, lineSettleMs)));
    }

    /// Writes a prompt payload to a PTY with ConPTY chunk pacing and separated submit Enter when needed.
    public static void SendPrompt(string tool, Action<string> write, string text, bool bracketedPaste, bool submit) {
        if (write == null || String.IsNullOrEmpty(text)) return;
        string payload = FormatPastePayload(tool, text, bracketedPaste);
        int lines = 1;
        foreach (char c in text) if (c == '\n') lines++;

        // Chunk large writes to avoid overflowing ConPTY's input pipe buffer.
        if (payload.Length <= ConPtyChunkBytes) {
            write(payload);
        } else {
            for (int offset = 0; offset < payload.Length; offset += ConPtyChunkBytes) {
                int len = Math.Min(ConPtyChunkBytes, payload.Length - offset);
                if (offset + len < payload.Length && Char.IsHighSurrogate(payload[offset + len - 1])) len--;
                write(payload.Substring(offset, len));
                if (offset + len < payload.Length) Thread.Sleep(15);
            }
        }
        if (submit) {
            int delay = ComputeSubmitDelayMs(tool, payload, lines);
            if (delay > 0) Thread.Sleep(delay);
            write("\r");
        }
    }

    /// Strips OSC 10/11 color-query reply sequences from input destined for TUIs that print them literally.
    static readonly Regex OscColorReply = new Regex(@"\x1b\]1[01];rgb:[0-9a-fA-F/]+(?:\x07|\x1b\\)");
    public static string SanitizeInput(string tool, string data) {
        if (String.IsNullOrEmpty(data) || !ForTool(tool).SuppressOscColorReplies) return data;
        return data.IndexOf("\x1b]1", StringComparison.Ordinal) >= 0 ? OscColorReply.Replace(data, "") : data;
    }

    /// Bounded incremental scanner that detects when a launched TUI's composer is ready for input,
    /// anchored by terminal mode switches so shell prompts cannot trigger false positives.
    public sealed class ComposerReadyScanner {
        const string DecsetPaste = "\x1b[?2004h";
        const string DecrstPaste = "\x1b[?2004l";
        const string DecsetAlt = "\x1b[?1049h";
        const string DecrstAlt = "\x1b[?1049l";
        const string DecsetPalette = "\x1b[?2031h";
        const string DecrstPalette = "\x1b[?2031l";
        const string ShowCursor = "\x1b[?25h";
        const string Sgr = @"(?:\x1b\[[0-9;:]*m)*";

        static readonly Regex AgyPrompt = new Regex(@"\? for shortcuts|─{8}" + Sgr + @"\r?\n" + Sgr + @">(?:\s+[A-Za-z][A-Za-z-]*\s+mode:[^\n]*)?" + Sgr + @"\r?\n" + Sgr + @"─{8}");
        static readonly Regex CopilotPrompt = new Regex(@"─{8}" + Sgr + @"\r*\n" + Sgr + @"❯");

        readonly string signal;
        readonly StringBuilder window = new StringBuilder(512);
        bool armed;
        public bool Ready { get; private set; }
        public bool BracketedPaste { get; private set; }

        public ComposerReadyScanner(string tool) { signal = ForTool(tool).ReadySignal; }

        public bool Observe(string chunk) {
            if (String.IsNullOrEmpty(chunk)) return Ready;
            if (chunk.IndexOf(DecsetPaste, StringComparison.Ordinal) >= 0) BracketedPaste = true;
            if (chunk.IndexOf(DecrstPaste, StringComparison.Ordinal) >= 0) BracketedPaste = false;
            if (Ready) return true;

            string enter = signal == "claude" ? DecsetPalette : signal == "copilot" ? DecsetAlt : DecsetPaste;
            string exit = signal == "claude" ? DecrstPalette : signal == "copilot" ? DecrstAlt : DecrstPaste;
            if (chunk.IndexOf(enter, StringComparison.Ordinal) >= 0) armed = true;
            if (chunk.IndexOf(exit, StringComparison.Ordinal) >= 0) armed = false;

            window.Append(chunk);
            if (window.Length > 4096) window.Remove(0, window.Length - 2048);
            if (!armed) return false;

            string text = window.ToString();
            if (signal == "claude") Ready = text.IndexOf("❯\u00a0", StringComparison.Ordinal) >= 0;
            else if (signal == "agy") Ready = AgyPrompt.IsMatch(text);
            else if (signal == "copilot") Ready = CopilotPrompt.IsMatch(text);
            else if (signal == "opencode") Ready = text.IndexOf(ShowCursor, StringComparison.Ordinal) >= 0;
            else Ready = BracketedPaste;
            return Ready;
        }
    }
}
}
