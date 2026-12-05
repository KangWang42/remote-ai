using System;
using System.Text;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// Bounded streaming scanner for terminal window titles (OSC 0 / OSC 2) that infers busy / confirm / idle states
/// for TUI CLIs without native hooks or OSC 7501 support (Claude Braille/quarter-circle spinners & idle glyph,
/// Gemini glyph frames, and word-boundary status keywords).
public static class TerminalTitleStatus {
    const int MaxTitleLength = 512;

    static readonly Regex GeminiGlyph = new Regex(@"(?:^\s*|\s\|\s*|[\x22'\s](?=[\u270B\u2726\u23F2\u25C7]  ))([\u270B\u2726\u23F2\u25C7])", RegexOptions.Compiled);
    static readonly Regex PermissionKeywords = new Regex(@"(^|[^\w./\\-])(action required|permission|waiting)(?![\w-])", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    static readonly Regex WorkingKeywords = new Regex(@"(^|[^\w./\\-])(working|thinking|running)(?![\w-])", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    static readonly Regex IdleKeywords = new Regex(@"(^|[^\w./\\-])(ready|idle|done)(?![\w-])", RegexOptions.Compiled | RegexOptions.IgnoreCase);

    /// Classifies a single OSC 0/2 title string into "busy", "confirm", "idle", or "" (unknown).
    public static string Classify(string title) {
        if (String.IsNullOrWhiteSpace(title)) return "";
        string trimmed = title.Trim();

        // 1. Gemini CLI status glyphs (✋ confirm, ✦/⏲ busy, ◇ idle)
        Match gm = GeminiGlyph.Match(trimmed);
        if (gm.Success) {
            char g = gm.Groups[1].Value[0];
            if (g == '\u270B') return "confirm";
            if (g == '\u25C7') return "idle";
            return "busy";
        }

        // 2. Animated spinner glyphs: Braille (U+2800..U+28FF) or quarter-circle (U+25D0..U+25D3, Claude 2.1.228+)
        bool hasClaudeIdle = false;
        for (int i = 0; i < trimmed.Length; i++) {
            int cp = trimmed[i];
            if ((cp >= 0x2800 && cp <= 0x28FF) || (cp >= 0x25D0 && cp <= 0x25D3)) return "busy";
            if (cp == 0x2733) hasClaudeIdle = true; // ✳ Claude idle mark
        }
        if (hasClaudeIdle) return "idle";

        // 3. Word-boundary status keywords (rejects paths/hyphenated tokens such as reworking or permission-check)
        if (PermissionKeywords.IsMatch(trimmed)) return "confirm";
        if (WorkingKeywords.IsMatch(trimmed)) return "busy";
        if (IdleKeywords.IsMatch(trimmed)) return "idle";
        return "";
    }

    /// Stateful per-terminal scanner extracting OSC 0 (`ESC ] 0 ; ...`) and OSC 2 (`ESC ] 2 ; ...`) window titles.
    public sealed class Scanner {
        int mode; // 0=normal, 1=esc, 2=code, 3=body, 4=body_esc
        readonly StringBuilder code = new StringBuilder();
        readonly StringBuilder body = new StringBuilder();
        bool overflow;

        public string LastTitle { get; private set; }
        public string Status { get; private set; }

        public Scanner() {
            LastTitle = "";
            Status = "";
        }

        /// Feeds a PTY output chunk. Returns true if a classified status title was observed in this chunk.
        public bool Feed(string text) {
            if (String.IsNullOrEmpty(text)) return false;
            if (mode == 0 && text.IndexOf('\x1B') < 0) return false;
            bool observed = false;
            for (int i = 0; i < text.Length; i++) {
                char ch = text[i];
                if (mode == 0) {
                    if (ch == '\x1B') mode = 1;
                } else if (mode == 1) {
                    if (ch == ']') { code.Clear(); mode = 2; }
                    else if (ch != '\x1B') mode = 0;
                } else if (mode == 2) {
                    if (ch == ';') {
                        string c = code.ToString();
                        if (c == "0" || c == "2") { body.Clear(); overflow = false; mode = 3; }
                        else mode = 0;
                    } else if (ch >= '0' && ch <= '9' && code.Length < 4) {
                        code.Append(ch);
                    } else if (ch == '\x1B') {
                        mode = 1;
                    } else {
                        mode = 0;
                    }
                } else if (mode == 3) {
                    if (ch == '\x07') {
                        if (Finish()) observed = true;
                        mode = 0;
                    } else if (ch == '\x1B') {
                        mode = 4;
                    } else if (!overflow) {
                        if (body.Length >= MaxTitleLength) overflow = true;
                        else body.Append(ch);
                    }
                } else if (mode == 4) {
                    if (ch == '\\') {
                        if (Finish()) observed = true;
                        mode = 0;
                    } else if (ch == ']') {
                        code.Clear();
                        mode = 2;
                    } else {
                        mode = 0;
                    }
                }
            }
            return observed;
        }

        bool Finish() {
            if (overflow) return false;
            string title = body.ToString().Trim();
            if (title.Length == 0) return false;
            LastTitle = title;
            string cls = Classify(title);
            if (cls.Length == 0) return false;
            Status = cls;
            return true;
        }
    }
}
}
