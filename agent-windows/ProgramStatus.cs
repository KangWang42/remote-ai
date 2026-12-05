using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// Program Status Protocol (OSC 7501) parser and streaming PTY scanner.
/// Programs report `ESC ] 7501 ; state=<idle|working|done|blocked|error>[:kind=<permission|question|auth>][:progress=0..100][:app=<id>][:msg=<b64>][:title=<b64>] ST`
/// and probe terminal support with `ESC ] 7501 ; ? ST`.
/// Supported natively by Claude Code (2.1.295+), Codex (0.163.0+), Pi (1.3.0+), OMP, Grok, Kimi and Kiro.
public static class ProgramStatus {
    public const string OscPrefix = "\x1b]7501;";
    public const string QueryReply = "\x1b]7501;?:states=idle,working,done,blocked,error:kinds=permission,question,auth\x1b\\";
    public const int MaxBodyBytes = 4087;
    const int MaxKeyBytes = 16, MaxAppBytes = 32, MaxMsgEncoded = 2732, MaxMsgDecoded = 2048, MaxTitleEncoded = 256, MaxTitleDecoded = 192, MaxIdLength = 128, MaxIdDepth = 8;

    static readonly HashSet<string> ValidStates = new HashSet<string>(StringComparer.Ordinal) { "idle", "working", "done", "blocked", "error", "clear" };
    static readonly HashSet<string> ValidKinds = new HashSet<string>(StringComparer.Ordinal) { "permission", "question", "auth" };
    static readonly Regex KeyRe = new Regex(@"\A[a-z]+\z");
    static readonly Regex ValueRe = new Regex(@"\A[A-Za-z0-9_.,+/=-]*\z");
    static readonly Regex SegmentRe = new Regex(@"\A[A-Za-z0-9_.+-]{1,32}\z");
    static readonly Regex AppRe = new Regex(@"\A[A-Za-z0-9_.+-]+\z");
    static readonly Regex ProgressRe = new Regex(@"\A0*(\d{1,3})\z");
    static readonly Regex Base64Re = new Regex(@"\A[A-Za-z0-9+/]*={0,2}\z");
    static readonly Regex ControlRe = new Regex(@"[\u0000-\u001f\u007f-\u009f]");
    static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);

    public sealed class Report {
        public string Id;          // null for root record; non-null for child/subagent record
        public string State = "";  // idle, working, done, blocked, error, clear
        public string Kind = "";   // permission, question, auth (when blocked)
        public int? Progress;      // 0..100 (when working or blocked)
        public string App = "";
        public string Title = "";
        public string Msg = "";
        public DateTime At;
    }

    public sealed class Message {
        public bool IsQuery;
        public Report Report;
    }

    /// Maps a ProgramStatus root report into Remote AI's terminal status vocabulary (`busy`, `confirm`, `idle`, or "").
    public static string ToTerminalStatus(Report report) {
        if (report == null || report.State == "clear") return "";
        if (report.State == "working") return "busy";
        if (report.State == "blocked") return "confirm";
        if (report.State == "idle" || report.State == "done" || report.State == "error") return "idle";
        return "";
    }

    static bool ValidId(string id) {
        if (String.IsNullOrEmpty(id) || id.Length > MaxIdLength) return false;
        string[] segs = id.Split('/');
        if (segs.Length > MaxIdDepth) return false;
        foreach (string s in segs) if (!SegmentRe.IsMatch(s)) return false;
        return true;
    }

    static string DecodeText(string encoded, int maxDecoded) {
        if (!Base64Re.IsMatch(encoded)) return null;
        string unpadded = encoded.TrimEnd('=');
        if (unpadded.Length % 4 == 1) return null;
        int pad = (4 - (unpadded.Length % 4)) % 4;
        byte[] bytes;
        try { bytes = Convert.FromBase64String(unpadded + new string('=', pad)); }
        catch (FormatException) { return null; }
        if (bytes.Length > maxDecoded) return null;
        string text;
        try { text = StrictUtf8.GetString(bytes); }
        catch (DecoderFallbackException) { return null; }
        return ControlRe.IsMatch(text) ? null : text;
    }

    public static Message ParseBody(string body) {
        if (body == null || Encoding.UTF8.GetByteCount(body) > MaxBodyBytes) return null;
        if (body.Trim() == "?") return new Message { IsQuery = true };

        var pairs = new Dictionary<string, string>(StringComparer.Ordinal);
        string msg = "", title = "";
        foreach (string pair in body.Split(':')) {
            int eq = pair.IndexOf('=');
            if (eq < 0) continue;
            string key = pair.Substring(0, eq).Trim();
            string val = pair.Substring(eq + 1).Trim();
            if (Encoding.UTF8.GetByteCount(key) > MaxKeyBytes
                || (key == "app" && Encoding.UTF8.GetByteCount(val) > MaxAppBytes)
                || (key == "msg" && Encoding.UTF8.GetByteCount(val) > MaxMsgEncoded)
                || (key == "title" && Encoding.UTF8.GetByteCount(val) > MaxTitleEncoded)
                || (key == "id" && !ValidId(val))) return null;
            if (!KeyRe.IsMatch(key) || !ValueRe.IsMatch(val)) continue;
            if (key == "msg" || key == "title") {
                string decoded = DecodeText(val, key == "msg" ? MaxMsgDecoded : MaxTitleDecoded);
                if (decoded == null) return null;
                if (key == "msg") msg = decoded; else title = decoded;
                continue;
            }
            pairs[key] = val;
        }

        string state;
        if (!pairs.TryGetValue("state", out state) || !ValidStates.Contains(state)) return null;
        string rawId; pairs.TryGetValue("id", out rawId);
        var report = new Report { Id = rawId, State = state, Msg = msg, Title = title, At = DateTime.UtcNow };

        string kind;
        if (state == "blocked" && pairs.TryGetValue("kind", out kind) && ValidKinds.Contains(kind)) report.Kind = kind;
        string prog;
        if ((state == "working" || state == "blocked") && pairs.TryGetValue("progress", out prog)) {
            var m = ProgressRe.Match(prog);
            int p;
            if (m.Success && Int32.TryParse(m.Groups[1].Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out p) && p <= 100) report.Progress = p;
        }
        string app;
        if (pairs.TryGetValue("app", out app) && AppRe.IsMatch(app)) report.App = app;
        return new Message { IsQuery = false, Report = report };
    }

    /// Stateful per-terminal scanner that extracts OSC 7501 sequences across chunk boundaries, tracks the latest root
    /// status, and notifies when a probe `?` requires a reply written back to the PTY.
    public sealed class Scanner {
        enum Mode { Normal, Esc, OscIntro, OscBody, OscBodyEsc }
        Mode mode = Mode.Normal;
        readonly StringBuilder intro = new StringBuilder(16);
        readonly StringBuilder body = new StringBuilder(256);
        bool overflow;

        public Report Root { get; private set; }
        public string Status { get { return ToTerminalStatus(Root); } }
        public string Ask { get { return Root != null && Root.State == "blocked" ? (Root.Msg.Length > 0 ? Root.Msg : Root.Title) : ""; } }

        /// Feeds a chunk of PTY output; returns true if the chunk contained at least one OSC 7501 `?` probe.
        public bool Feed(string chunk, Action<Report> onReport = null) {
            if (String.IsNullOrEmpty(chunk)) return false;
            bool probed = false;
            for (int i = 0; i < chunk.Length; i++) {
                char c = chunk[i];
                switch (mode) {
                    case Mode.Normal:
                        if (c == '\x1b') mode = Mode.Esc;
                        break;
                    case Mode.Esc:
                        if (c == ']') { intro.Clear(); mode = Mode.OscIntro; }
                        else if (c != '\x1b') mode = Mode.Normal;
                        break;
                    case Mode.OscIntro:
                        if (c == ';') {
                            if (intro.ToString() == "7501") { body.Clear(); overflow = false; mode = Mode.OscBody; }
                            else mode = Mode.Normal;
                        } else if (c >= '0' && c <= '9' && intro.Length < 6) {
                            intro.Append(c);
                        } else if (c == '\x1b') {
                            mode = Mode.Esc;
                        } else {
                            mode = Mode.Normal;
                        }
                        break;
                    case Mode.OscBody:
                        if (c == '\x07') {
                            FinishBody(ref probed, onReport);
                            mode = Mode.Normal;
                        } else if (c == '\x1b') {
                            mode = Mode.OscBodyEsc;
                        } else if (!overflow) {
                            if (body.Length >= MaxBodyBytes) overflow = true;
                            else body.Append(c);
                        }
                        break;
                    case Mode.OscBodyEsc:
                        if (c == '\\') {
                            FinishBody(ref probed, onReport);
                            mode = Mode.Normal;
                        } else if (c == ']') {
                            intro.Clear(); mode = Mode.OscIntro;
                        } else {
                            mode = Mode.Normal;
                        }
                        break;
                }
            }
            return probed;
        }

        void FinishBody(ref bool probed, Action<Report> onReport) {
            if (overflow) return;
            var msg = ParseBody(body.ToString());
            if (msg == null) return;
            if (msg.IsQuery) { probed = true; return; }
            if (msg.Report != null) {
                if (msg.Report.Id == null) Root = msg.Report.State == "clear" ? null : msg.Report;
                if (onReport != null) onReport(msg.Report);
            }
        }
    }
}
}
