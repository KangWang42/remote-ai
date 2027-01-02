"""What a conversation's ask and its failures say to the phone, checked before they are sent.

The Windows program inspects every approval prompt (agent-windows/ApprovalDetail.cs) and every
failed turn (agent-windows/TurnFailures.cs) so that a phone shows a dangerous command as such,
never shows a long payload whole, and never prints credentials or terminal escapes it was given.
This is the same work with the same thresholds, names and wordings, standard library only, so a
Linux conversation reports the same `risk` / `risk_reason` / `command` / `preview` and
`failure_kind` fields as the Windows one, and the relay and the phone need to know nothing new.
"""
import json
import re

# Terminal escapes: colour and cursor codes, a title set, and the two-character sequences.
ANSI = re.compile(r"\x1B(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1B]*(?:\x07|\x1B\\)|[@-Z\\-_])")
# Credentials a provider or a tool may print: a bearer header, an API key in any of its usual shapes.
SECRET = re.compile(
    r"(?i)(?:Bearer\s+[A-Za-z0-9\-._~+/]+=*"
    r"|\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{12,}\b"
    r"|\bAIza[0-9A-Za-z_\-]{20,}\b"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|\bxox[baprs]-[A-Za-z0-9\-]{12,}\b)")
# Commands that are high risk whichever tool asked for them (the Windows patterns, unchanged).
FORCE_RM = re.compile(r"(?i)(?:^|[;&|]\s*|\s)(?:rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|"
                      r"rm\s+--recursive\b.*--force|remove-item\b[^\r\n]*-(?:recurse|r)\b[^\r\n]*-(?:force|fo)|"
                      r"rd\s+/s\s+/q|rmdir\s+/s\s+/q|del\s+/f\s+/s\s+/q)")
GIT_FORCE = re.compile(r"(?i)\bgit\s+(?:push\b[^\r\n]*(?:--force(?:-with-lease)?|\s-f(?:\s|$))|"
                       r"reset\s+--hard\b|clean\s+-[a-z]*f[a-z]*d|clean\s+-[a-z]*d[a-z]*f)")
PIPE_EXEC = re.compile(r"(?i)\b(?:curl|wget|irm|invoke-restmethod|invoke-webrequest)\b[^\r\n]*\|"
                       r"\s*(?:sh|bash|zsh|pwsh|powershell|iex|invoke-expression)\b")
ELEVATED = re.compile(r"(?i)(?:^|[;&|]\s*)\s*(?:sudo|runas)\s+|\bchmod\s+-R\s+777\b|"
                      r"\b(?:mkfs|fdisk|diskpart|format\s+[a-z]:)\b|\bdd\s+if=")
DROP_SQL = re.compile(r"(?i)\bdrop\s+(?:database|table|schema)\b|\btruncate\s+table\b")
RISKS = ((FORCE_RM, "包含强制递归删除命令"),
         (GIT_FORCE, "包含会覆盖或清空历史的 Git 操作"),
         (PIPE_EXEC, "包含从网络下载并直接执行的管道命令"),
         (ELEVATED, "包含提权、磁盘或高危权限变更命令"),
         (DROP_SQL, "包含删库或删表操作"))


def _cut(text, most, suffix="…"):
    """`text` shortened to at most `most` characters, the suffix included, as the Windows
    ProcessText.TruncateSafe does; longer input never comes back longer than `most`."""
    if most <= 0:
        return ""
    text = _utf8(text)
    if len(text) <= most:
        return text
    if most <= len(suffix):
        return text[:most]
    return text[:most - len(suffix)] + suffix


def _utf8(text):
    """The text as UTF-8 will carry it: a lone surrogate, which JSON cannot send, becomes a
    question mark rather than an exception in the report."""
    return str(text).encode("utf-8", "replace").decode("utf-8")


def build_preview(detail, most_chars=512, most_lines=4):
    """The first `most_lines` lines and at most `most_chars` characters of `detail`, ending in
    an ellipsis, or "" when the whole already fits: what a phone shows before it expands."""
    if not detail:
        return ""
    lines = detail.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    by_lines = len(lines) > most_lines
    head = "\n".join(lines[:most_lines]) if by_lines else detail
    by_chars = len(head) > most_chars
    if not by_lines and not by_chars:
        return ""
    sliced = head[:most_chars] if by_chars else head
    return sliced.rstrip() + "…"


def _shell_title(title):
    lower = (title or "").lower()
    return lower in ("bash", "shell", "terminal", "powershell") or "运行命令" in lower or "execute" in lower


def inspect(kind, title, text):
    """What an approval prompt should say: the command alone where it was sent as JSON, whether
    it is high risk and why, a bounded command and preview, and the full prompt to show."""
    raw = _utf8(text or "")
    command, sandbox, display = "", False, raw
    if raw.strip().startswith("{"):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            given = parsed.get("command")
            if isinstance(given, str) and given.strip():
                command = given.strip()
                sandbox = parsed.get("dangerouslyDisableSandbox") is True
                extras = ["已请求关闭沙箱保护"] if sandbox else []
                about = parsed.get("description")
                if isinstance(about, str):
                    about = about.strip()
                    if about and about not in (title or ""):
                        extras.append(about)
                display = "\n".join(extras + [command]) if extras else command
    elif kind == "command" or _shell_title(title):
        command = raw.strip()
    risk, reason = "normal", ""
    target = command or raw
    if sandbox:
        risk, reason = "high", "该命令请求关闭沙箱保护"
    elif kind == "command" or command or _shell_title(title):
        for pattern, why in RISKS:
            if pattern.search(target):
                risk, reason = "high", why
                break
    full = _cut(display, 4000)
    return {"command": _cut(command, 1000), "risk": risk, "risk_reason": reason,
            "preview": build_preview(full), "full": full}


def redact(text, most=512):
    """`text` without terminal escapes, with credentials replaced by [REDACTED], its line
    breaks and control characters collapsed to single spaces, and its length bounded."""
    if not text:
        return ""
    cleaned = SECRET.sub("[REDACTED]", ANSI.sub("", _utf8(text)))
    shown, spaced = [], False
    for one in cleaned:
        if one in "\r\n\t ":
            if not spaced and shown:
                shown.append(" ")
                spaced = True
            continue
        if ord(one) < 32 or 0x7f <= ord(one) <= 0x9f:
            continue
        shown.append(one)
        spaced = False
    result = "".join(shown).strip()
    return _cut(result, most) if most > 0 else result


def _make(kind, summary, hint, detail):
    return {"kind": kind, "summary": summary, "hint": hint, "detail": detail}


AUTH = ("unauthorized", "invalid api key", "invalid_api_key", "authentication failed", "not authenticated",
        "login required", "please log in", "sign in", "session expired", "token expired", "http 401",
        "status 401", "status_code=401", "401 ")
QUOTA = ("quota", "insufficient_quota", "billing", "credit balance", "usage limit", "limit reached",
         "out of credits", "额度", "配额")
RATE = ("rate limit", "rate_limit", "too many requests", "http 429", "status 429", "429 ", "overloaded",
        "try again later", "throttl")
CONTEXT = ("context length", "context_length", "maximum context", "too many tokens", "token limit",
           "prompt is too long", "context window", "长度上限")
MODEL = ("model not found", "model_not_found", "unknown model", "unsupported model", "does not exist",
         "没有提供模型", "不能使用模型")
NETWORK = ("econnrefused", "econnreset", "etimedout", "enotfound", "network error", "fetch failed",
           "connection refused", "connection reset", "socket hang up", "tls", "ssl", "proxy", "dns",
           "timed out", "无法连接")
MISSING = ("enoent", "command not found", "is not recognized", "找不到", "not found")


def classify(raw, exit_code=None):
    """A failed turn's stable kind (auth / quota / rate_limit / context_limit / model_unavailable /
    network / not_found / process_crash / unknown), a Chinese summary and how to recover."""
    detail = redact(raw or "", 400)
    lower = detail.lower()
    for needles, made in ((AUTH, ("auth", "登录凭据已失效或未认证", "请在电脑端重新登录该工具后再试")),
                          (QUOTA, ("quota", "账号额度或配额已用尽", "可切换到其它可用 AI 或等待额度重置")),
                          (RATE, ("rate_limit", "请求过于频繁或服务端繁忙", "请稍候片刻再重试")),
                          (CONTEXT, ("context_limit", "上下文长度超出限制", "建议压缩上下文或新开一段对话继续")),
                          (MODEL, ("model_unavailable", "当前所选模型不可用", "请切换模型或恢复为工具默认模型")),
                          (NETWORK, ("network", "网络连接异常", "请检查电脑网络或代理设置后重试")),
                          (MISSING, ("not_found", "未找到工具或依赖命令", "请确认该 CLI 已正确安装并在 PATH 中"))):
        if any(one in lower for one in needles):
            return _make(made[0], made[1], made[2], detail)
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        return _make("process_crash", "工具进程意外退出（代码 %d）" % exit_code, "可以重试或重新打开对话", detail)
    return _make("unknown", "", "", detail)


_TRANSIENT = (
    (re.compile(r"empty prompt"), "内容是空的，没有发出"),
    (re.compile(r"tim(?:ed?[ -]?)out|deadline exceeded|超时"), "等了太久，工具没有回应"),
    (re.compile(r"econn|disconnected|connection (?:lost|closed|reset|aborted|refused|dropped|terminated)|socket|stream (?:closed|ended|disconnected)|fetch failed|unexpected eof|broken pipe|连接断开|连接中断"), "和工具的连接断开了"),
    (re.compile(r"process .{0,30}exit|exited|crash|进程退出|意外退出|工具已退出|子任务的对话已经结束"), "工具意外退出了"),
    (re.compile(r"temporar(?:y|ily)|transient|service unavailable|try again|overloaded|\b5\d\d\b|临时错误|暂时不可用"), "工具的服务暂时繁忙"),
)


def _temporary(lower):
    return next((message for pattern, message in _TRANSIENT if pattern.search(lower)), "")


def interrupted(raw):
    lower = (raw or "").lower()
    if re.search(r"permission|denied|forbidden|unauthori[sz]ed|not logged in|access rejected|\b40[13]\b|cancelled|canceled|interrupted by user|model.{0,30}(?:unavailable|invalid|not found|not supported)|权限|拒绝|用户停止|已停止|模型不可用|登录|额度|配额", lower):
        return False
    kind = classify(raw)["kind"]
    return kind in ("network", "rate_limit") or kind == "unknown" and bool(_temporary(lower))


def format_error(raw, exit_code=None):
    """A failed turn's error as the phone should see it: the summary, the redacted detail and
    the recovery hint, without any credential or terminal escape, at most 560 characters."""
    info = classify(raw, exit_code)
    summary, hint, detail = info["summary"], info["hint"], info["detail"]
    if info["kind"] not in ("quota", "rate_limit"):
        lower = detail.lower()
        if re.search(r"(?:session|conversation|thread).{0,30}(?:not found|does not exist|missing)|no (?:saved )?(?:session|conversation|thread) found", lower):
            return "找不到原来的对话"
        if info["kind"] in ("network", "unknown"):
            if re.search(r"[\u3400-\u9fff]", lower):
                return detail
            temporary = _temporary(lower)
            if temporary:
                return temporary
            if not summary:
                return "工具出错，没有完成这一轮"
        return summary + ("（%s）" % hint if hint else "")
    if not detail:
        return summary + ("（%s）" % hint if hint else "")
    head = detail if summary.lower() in detail.lower() else summary + "：" + detail
    if hint and hint.lower() not in head.lower():
        head = head + "（%s）" % hint
    return _cut(head, 560)
