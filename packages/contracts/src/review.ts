/**
 * Host-persisted Diff / Markdown review notes, 4-scope Diff contract,
 * and PR Watch circuit-breaker definitions.
 */

export type DiffScope = 'turn' | 'working' | 'staged' | 'base' | 'commits';
export type ReviewNoteSource = 'diff' | 'markdown' | 'browser';
export type ReviewNoteIntent = 'fix' | 'change' | 'question' | 'approve';

export interface ReviewNote {
  id: string;
  project: string;
  worktree: string;
  filePath: string;
  /** 0 denotes a whole-file note rather than a line range. */
  lineNumber: number;
  startLine?: number;
  source: ReviewNoteSource;
  intent: ReviewNoteIntent;
  body: string;
  selectedText?: string;
  createdAt: number;
  /** Non-zero after confirmed delivery to an agent; cleared automatically if edited. */
  sentAt?: number;
}

export interface PrWatchCircuitBreaker {
  maxCommentWakes: number;
  maxConsecutiveFailures: number;
  pollIntervalMs: number;
}

export const DEFAULT_PR_WATCH_BREAKER: PrWatchCircuitBreaker = {
  maxCommentWakes: 10,
  maxConsecutiveFailures: 8,
  pollIntervalMs: 120_000,
};

export function formatLineLabel(note: Pick<ReviewNote, 'lineNumber' | 'startLine'>): string {
  if (note.lineNumber === 0) return '整文件';
  if (note.startLine && note.startLine !== note.lineNumber) {
    const a = Math.min(note.startLine, note.lineNumber);
    const b = Math.max(note.startLine, note.lineNumber);
    return `L${a}-L${b}`;
  }
  return `L${note.lineNumber}`;
}

/**
 * Formats pending review notes into a clean, quote-safe Markdown payload
 * ready to be delivered back to an AI agent.
 */
export function formatReviewNotesForAgent(notes: ReadonlyArray<ReviewNote>): string {
  const unsent = notes.filter((n) => !n.sentAt && n.body.trim().length > 0);
  if (unsent.length === 0) return '';

  const grouped = new Map<string, ReviewNote[]>();
  for (const note of unsent) {
    const list = grouped.get(note.filePath) ?? [];
    list.push(note);
    grouped.set(note.filePath, list);
  }

  const lines: string[] = ['请根据以下批注逐项核对并修改：', ''];
  for (const [filePath, list] of grouped) {
    list.sort((a, b) => a.lineNumber - b.lineNumber);
    lines.push(`### \`${filePath}\``);
    for (const note of list) {
      const loc = formatLineLabel(note);
      const tag = note.intent === 'fix' ? '修复' : note.intent === 'question' ? '说明' : note.intent === 'approve' ? '确认' : '调整';
      lines.push(`- **${loc} [${tag}]**：${note.body.trim()}`);
      if (note.selectedText && note.selectedText.trim()) {
        const snippet = note.selectedText.trim().slice(0, 240).replace(/\r?\n/g, ' ');
        lines.push(`  > 摘录：\`${snippet}\``);
      }
    }
    lines.push('');
  }
  return lines.join('\n').trim();
}
