"""Which AI is best placed for a kind of work, as the Windows program decides it (agent-windows/Crew.cs): what each tool
is good at, in what order the tools come for each kind, and the choice among those that can work now (installed,
allowed, account not used up). It decides nothing about the work itself: delegations.py asks it where the conversation
that gives work out names no tool, and again where a tool it chose has run out. And which model a tool is begun with
where nobody named one."""
import re

import tool_policy

# kind: what it is called, the tools in order of preference, whether it only reads, and whether another tool than the
# one that gives the work out comes first (it looks with other eyes). A tool that is not named comes after those that are.
_KINDS = {
    "build": ("实现、重构、补测试", ("codex", "claude", "agy", "opencode"), False, False),
    "debug": ("疑难排查", ("codex", "claude", "agy", "opencode"), False, False),
    "ui": ("界面、交互与界面文字", ("claude", "agy", "codex"), False, False),
    "write": ("文档与文字", ("claude", "agy", "codex"), False, False),
    "review": ("只读审查", ("codex", "claude", "agy"), True, True),
    "research": ("只读调查、读长材料", ("agy", "claude", "codex"), True, False)}
KINDS = tuple(_KINDS)

STRENGTHS = {
    "codex": "擅长实现、疑难排查、测试和代码审查；界面与文字较弱",
    "claude": "擅长界面与交互、复杂重构、文档文字和交叉审查",
    "agy": "擅长界面设计、长材料检索和交叉核对",
    "opencode": "终端里的开源编码代理，擅长直接改代码、跑命令与多模型切换",
    "qoder": "擅长任务拆解、多文件重构与按规范推进",
    "cline": "擅长逐步执行与编辑器联动，适合小步验证的改动",
    "pi": "轻量快速，适合小步修改、速查与交叉检查"}

# What a tool is begun with where nobody named a model, whatever its own default is (agent-windows/Models.cs Favoured).
# Claude Code takes the family's name for its newest version. A tool that is not here keeps its own default.
DEFAULT_MODELS = {"claude": "opus"}
_MODEL_REFUSED = re.compile(r"issue with the selected model|model[_ ]not[_ ]found|unknown model|unsupported model|当前所选模型不可用", re.IGNORECASE)


def default_model(tool):
    return DEFAULT_MODELS.get(tool, "")


def default_refused(tool, said):
    """Whether a failed turn says that only the default model cannot be used (its own limit, or the account does not
    have it), so that the tool's other models still may."""
    family, text = DEFAULT_MODELS.get(tool), str(said or "").strip()
    if not family or not text or len(text) > 600:
        return False
    return bool(_MODEL_REFUSED.search(text) or re.search(r"\b%s\b[^.\n]{0,24}(?:limit|not available|unavailable)" % family, text, re.IGNORECASE))


def reads(kind):
    return kind in _KINDS and _KINDS[kind][2]


def kinds_line():
    """The kinds in one line, for the AI that chooses one."""
    return "；".join("%s %s" % (kind, about[0]) for kind, about in _KINDS.items())


def pick(kind, giver, tools, used, busy):
    """The best placed of `tools` for `kind`; "" where none can work. A tool whose account is nearly used up, or that
    has work already, gives way to the next one; the order decides between equals."""
    _, order, _, other = _KINDS.get(kind) or _KINDS["build"]
    best, least, tier = "", None, 2
    for tool in tools:
        spent = used(tool)
        current_tier = 1 if spent is None else 0
        if tool_policy.exhausted(spent):
            continue
        cost = ((order.index(tool) if tool in order else len(order)) + (2.5 if spent is not None and spent >= 80 else 0) + busy(tool) * 0.6
                + (1.5 if other and tool == giver else 0))
        if current_tier < tier or (current_tier == tier and (least is None or cost < least)):
            best, least, tier = tool, cost, current_tier
    return best
