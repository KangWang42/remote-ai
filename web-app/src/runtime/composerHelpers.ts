import type { ChatMessageItem } from './types';

export interface SlashCommandItem {
  name: string;
  label: string;
  description: string;
  /** Text inserted when selected (defaults to `/<name> `). */
  insertText?: string;
}

export const DEFAULT_SLASH_COMMANDS: readonly SlashCommandItem[] = [
  { name: 'compact', label: '/compact', description: '压缩当前对话上下文' },
  { name: 'clear', label: '/clear', description: '清空当前上下文重新开始' },
  { name: 'review', label: '/review', description: '审查当前改动并指出风险与问题', insertText: '请审查当前项目的代码改动，重点指出潜在 bug、边界条件和可改进处。' },
  { name: 'test', label: '/test', description: '运行测试并修复失败用例', insertText: '请运行项目测试并修复所有失败的用例。' },
  { name: 'fix', label: '/fix', description: '定位并修复刚才的问题', insertText: '请定位根因并直接修复这个问题。' },
  { name: 'explain', label: '/explain', description: '解释当前代码逻辑与结构', insertText: '请简明解释相关代码的设计逻辑与调用路径。' },
];

export type AutocompleteItem =
  | { kind: 'command'; key: string; label: string; detail: string; insert: string }
  | { kind: 'file'; key: string; label: string; detail: string; insert: string };

export type ComposerAutocomplete =
  | { mode: 'none' }
  | { mode: 'slash'; query: string; triggerStart: number; triggerKey: string; items: AutocompleteItem[] }
  | { mode: 'mention'; query: string; triggerStart: number; triggerKey: string; items: AutocompleteItem[] };

const LONE_CONVERSATION_COMMAND = /^\/(?:compact|clear|new)\s*$/i;
const LEADING_SLASH = /^\/([A-Za-z0-9_-]*)$/;
const MENTION_TRIGGER = /(?:^|[\s([{"'，。！？；：])@([^\s@]*)$/;

/**
 * Appends recalled draft text without clobbering typed content or duplicating an existing suffix.
 * Replaces lone `/compact`, `/clear`, or `/new` commands so trailing text does not become their arguments.
 */
export function appendReturnedDraftText(draft: string, returnedText: string): string {
  const returned = returnedText.trimEnd();
  if (returned.trim() === '') return draft;
  const kept = draft.trimEnd();
  if (kept === '' || LONE_CONVERSATION_COMMAND.test(kept)) return returnedText;
  if (kept === returned || kept.endsWith(`\n\n${returned}`)) return draft;
  return `${kept}\n\n${returnedText}`;
}

/**
 * Derives active `/` command or `@` file-mention autocomplete state from composer text and caret position.
 */
export function deriveComposerAutocomplete(
  draft: string,
  caret: number,
  files: readonly string[],
  dismissedTriggerKey: string | null = null,
  commands: readonly SlashCommandItem[] = DEFAULT_SLASH_COMMANDS,
): ComposerAutocomplete {
  const pos = Math.max(0, Math.min(caret, draft.length));
  const before = draft.slice(0, pos);

  const slashMatch = before.match(LEADING_SLASH);
  if (slashMatch) {
    const query = slashMatch[1].toLowerCase();
    const triggerKey = '/:0';
    if (dismissedTriggerKey === triggerKey) return { mode: 'none' };
    const items: AutocompleteItem[] = commands
      .filter((c) => !query || c.name.toLowerCase().includes(query) || c.description.toLowerCase().includes(query))
      .slice(0, 8)
      .map((c) => ({
        kind: 'command',
        key: c.name,
        label: c.label,
        detail: c.description,
        insert: c.insertText ?? `${c.label} `,
      }));
    if (items.length === 0) return { mode: 'none' };
    return { mode: 'slash', query, triggerStart: 0, triggerKey, items };
  }

  const mentionMatch = before.match(MENTION_TRIGGER);
  if (mentionMatch) {
    const rawQuery = mentionMatch[1];
    const triggerStart = before.length - rawQuery.length - 1;
    const triggerKey = `@:${triggerStart}`;
    if (dismissedTriggerKey === triggerKey) return { mode: 'none' };
    const q = rawQuery.toLowerCase();
    const scored: Array<{ path: string; score: number }> = [];
    for (const file of files) {
      const norm = file.replace(/\\/g, '/');
      const lower = norm.toLowerCase();
      const base = lower.split('/').pop() || lower;
      if (!q) {
        scored.push({ path: norm, score: 1 });
      } else if (base.startsWith(q)) {
        scored.push({ path: norm, score: 3 });
      } else if (lower.includes(q)) {
        scored.push({ path: norm, score: 2 });
      } else if (fuzzyMatch(lower, q)) {
        scored.push({ path: norm, score: 1 });
      }
    }
    scored.sort((a, b) => b.score - a.score || a.path.length - b.path.length || a.path.localeCompare(b.path));
    const items: AutocompleteItem[] = scored.slice(0, 10).map(({ path }) => {
      const parts = path.split('/');
      const name = parts.pop() || path;
      return {
        kind: 'file',
        key: path,
        label: name,
        detail: parts.length ? parts.join('/') : '',
        insert: `@${path} `,
      };
    });
    if (items.length === 0) return { mode: 'none' };
    return { mode: 'mention', query: rawQuery, triggerStart, triggerKey, items };
  }

  return { mode: 'none' };
}

function fuzzyMatch(haystack: string, needle: string): boolean {
  let hi = 0;
  for (let ni = 0; ni < needle.length; ni++) {
    const at = haystack.indexOf(needle[ni], hi);
    if (at < 0) return false;
    hi = at + 1;
  }
  return true;
}

/** Replaces the active trigger span `[triggerStart, caret)` with `choice.insert` and returns the new text & caret. */
export function applyAutocompleteChoice(
  draft: string,
  caret: number,
  triggerStart: number,
  choice: AutocompleteItem,
): { text: string; caret: number } {
  const pos = Math.max(triggerStart, Math.min(caret, draft.length));
  const before = draft.slice(0, triggerStart);
  const after = draft.slice(pos);
  const next = before + choice.insert + after;
  return { text: next, caret: before.length + choice.insert.length };
}

/** Cuts on a UTF-16 code-point boundary so a clipped emoji never leaves a lone high surrogate. */
export function truncateSafe(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text;
  const last = text.charCodeAt(maxChars - 1);
  const end = last >= 0xd800 && last <= 0xdbff ? maxChars - 1 : maxChars;
  return text.slice(0, end).trimEnd();
}

/** Returns a clamped 4-line / 512-char preview when `detail` is long; otherwise returns `detail` unchanged. */
export function approvalDetailPreview(detail: string, maxChars = 512, maxLines = 4): string {
  const normalized = detail.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const lines = normalized.split('\n');
  const byLines = lines.length > maxLines;
  const head = byLines ? lines.slice(0, maxLines).join('\n') : normalized;
  const byChars = head.length > maxChars;
  if (!byLines && !byChars) return detail;
  return `${truncateSafe(head, maxChars)}…`;
}

export interface DiffReviewComment {
  id: string;
  filePath: string;
  lineNumber: number;
  startLine?: number;
  body: string;
}

/** Formats one diff review comment into a deterministic, quote-safe instruction block for any AI CLI. */
export function formatDiffComment(c: DiffReviewComment): string {
  const escaped = c.body
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"')
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n');
  const location =
    c.lineNumber <= 0
      ? 'Scope: file'
      : c.startLine !== undefined && c.startLine !== c.lineNumber
        ? `Lines: ${Math.min(c.startLine, c.lineNumber)}-${Math.max(c.startLine, c.lineNumber)}`
        : `Line: ${c.lineNumber}`;
  return [`File: ${c.filePath}`, location, `User comment: "${escaped}"`].join('\n');
}

export function formatDiffComments(comments: readonly DiffReviewComment[]): string {
  return comments.map(formatDiffComment).join('\n\n');
}

export interface ConversationOutlineEntry {
  index: number;
  id: string;
  preview: string;
  reply?: string;
}

/** Extracts plain prose from an assistant reply, skipping fenced code blocks and markdown markers. */
export function assistantReplyProse(markdown: string, maxChars = 120): string {
  const lines = String(markdown || '').split(/\r?\n/);
  const kept: string[] = [];
  let len = 0;
  let inFence = false;
  for (const raw of lines) {
    const trimmed = raw.trim();
    if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
      inFence = !inFence;
      continue;
    }
    if (inFence || !trimmed) continue;
    const plain = trimmed
      .replace(/^(?:[#>]+|[-*+]|\d+[.)])\s+/, '')
      .replace(/\*\*|__|`/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    if (!plain || /^[-=_*]+$/.test(plain)) continue;
    kept.push(plain);
    len += plain.length + 1;
    if (len >= maxChars) break;
  }
  const joined = kept.join(' ');
  return joined.length > maxChars ? `${truncateSafe(joined, maxChars)}…` : joined;
}

/** Projects every user turn and its last assistant reply snippet for quick-jump outline navigation. */
export function buildConversationOutline(messages: readonly ChatMessageItem[]): ConversationOutlineEntry[] {
  const entries: ConversationOutlineEntry[] = [];
  for (let i = 0; i < messages.length; i++) {
    const m = messages[i];
    if (m.role !== 'user') continue;
    const collapsed = String(m.text || '').replace(/\s+/g, ' ').trim();
    if (!collapsed) continue;
    entries.push({
      index: i,
      id: m.id,
      preview: collapsed.length > 96 ? `${truncateSafe(collapsed, 96)}…` : collapsed,
    });
  }
  for (let e = 0; e < entries.length; e++) {
    const start = entries[e].index + 1;
    const end = e + 1 < entries.length ? entries[e + 1].index : messages.length;
    for (let i = end - 1; i >= start; i--) {
      if (messages[i].role === 'assistant') {
        const prose = assistantReplyProse(messages[i].text, 100);
        if (prose) {
          entries[e].reply = prose;
          break;
        }
      }
    }
  }
  return entries;
}
