import { useEffect, useRef, useState } from 'preact/hooks';
import {
  formatLineLabel,
  formatReviewNotesForAgent,
  type DiffScope,
  type ReviewNote,
  type ReviewNoteIntent,
} from '@remote-ai/contracts';
import {
  gitFileDiff,
  reviewNotesDelete,
  reviewNotesList,
  reviewNotesMarkSent,
  reviewNotesUpsert,
} from '../runtime/api';
import { diffPool } from '../runtime/diffPool';
import type { ParsedDiff } from '../runtime/diffWorker';
import type { DiffTarget } from './ChangesPanel';

const SCOPES: Array<{ id: DiffScope; label: string; title: string }> = [
  { id: 'working', label: '工作区', title: '未提交的工作区改动' },
  { id: 'turn', label: '本轮', title: '相对于最近快照的本轮改动' },
  { id: 'staged', label: '暂存区', title: '已暂存（git add）的改动' },
  { id: 'base', label: '分支基准', title: '相对主分支的完整改动' },
];

const INTENT_LABELS: Record<ReviewNoteIntent, string> = {
  fix: '需修复',
  change: '需调整',
  question: '疑问',
  approve: '确认',
};

interface Props {
  target: DiffTarget;
  /** Optional active thread context key. */
  threadKey?: string;
  onClose: () => void;
  /** Sends formatted inline review comments straight into the active conversation's composer. */
  onSendReview?: (formatted: string) => void;
}

/**
 * One changed file, with:
 * - 4-scope selector (`working` / `turn` / `staged` / `base`)
 * - Host-persisted review notes surviving file switches (line, Shift+Click range, or whole-file)
 * - Send lock + `sentAt` tracking (editing a sent note clears `sentAt` automatically)
 */
export function DiffView({ target, onClose, onSendReview }: Props) {
  const { project, worktree, file } = target;
  const [scope, setScope] = useState<DiffScope>('working');
  const [parsed, setParsed] = useState<ParsedDiff | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [binary, setBinary] = useState(false);
  const [problem, setProblem] = useState('');
  const [notes, setNotes] = useState<ReviewNote[]>([]);
  const [draftRange, setDraftRange] = useState<{ start: number; end: number; editId?: string } | null>(null);
  const [draftIntent, setDraftIntent] = useState<ReviewNoteIntent>('fix');
  const [draftBody, setDraftBody] = useState('');
  const [sendingReview, setSendingReview] = useState(false);
  const lastClickedLineRef = useRef<number | null>(null);
  const draftInput = useRef<HTMLTextAreaElement | null>(null);
  const [split, setSplit] = useState(() => {
    try {
      return localStorage.getItem('rcli-diff-split') === '1';
    } catch {
      return false;
    }
  });

  // Load diff for current file + scope
  useEffect(() => {
    let alive = true;
    setParsed(null);
    setProblem('');
    setDraftRange(null);
    setDraftBody('');
    gitFileDiff(project, file.path, scope, worktree)
      .then(async (res) => {
        if (!alive) return;
        setTruncated(res.truncated);
        setBinary(res.binary);
        if (res.binary || !res.diff) {
          setParsed({ unified: [], split: [], additions: res.additions, deletions: res.deletions });
          return;
        }
        const out = await diffPool.parse(`${project}:${worktree}:${scope}:${file.path}`, res.diff);
        if (alive) setParsed(out);
      })
      .catch((err: any) => alive && setProblem(err?.message || '读不到这个文件的改动'));
    return () => {
      alive = false;
    };
  }, [project, worktree, file.path, file.additions, file.deletions, scope]);

  // Hydrate persistent host-stored review notes for this project/worktree/file (survives file switching!)
  useEffect(() => {
    let alive = true;
    reviewNotesList(project, worktree, file.path).then((list) => {
      if (alive) setNotes(list);
    });
    return () => {
      alive = false;
    };
  }, [project, worktree, file.path]);

  const setView = (v: boolean) => {
    setSplit(v);
    try {
      localStorage.setItem('rcli-diff-split', v ? '1' : '0');
    } catch {
      // the choice lasts as long as the page
    }
  };

  const openComment = (lineNo: number, shiftRange = false) => {
    if (!onSendReview) return;
    let start = lineNo;
    let end = lineNo;
    if (shiftRange && lineNo > 0 && lastClickedLineRef.current && lastClickedLineRef.current > 0) {
      start = Math.min(lastClickedLineRef.current, lineNo);
      end = Math.max(lastClickedLineRef.current, lineNo);
    }
    if (lineNo > 0) lastClickedLineRef.current = lineNo;
    setDraftRange({ start, end });
    setDraftIntent('fix');
    setDraftBody('');
    window.setTimeout(() => draftInput.current?.focus(), 20);
  };

  const editExistingNote = (note: ReviewNote) => {
    const start = note.startLine || note.lineNumber || 0;
    const end = note.lineNumber || 0;
    setDraftRange({ start, end, editId: note.id });
    setDraftIntent(note.intent || 'fix');
    setDraftBody(note.body);
    window.setTimeout(() => draftInput.current?.focus(), 20);
  };

  const saveComment = async () => {
    const body = draftBody.trim();
    if (!draftRange || !body) return;
    const now = Date.now();
    const localNote: ReviewNote = {
      id: draftRange.editId || `rn-${now}-${Math.random().toString(36).slice(2, 7)}`,
      project,
      worktree,
      source: 'diff',
      filePath: file.path,
      lineNumber: draftRange.end,
      startLine: draftRange.start !== draftRange.end && draftRange.start > 0 ? draftRange.start : undefined,
      intent: draftIntent,
      body,
      createdAt: now,
      // Omitting `sentAt` marks new or edited notes as unsent so they re-enter the next Send batch.
      sentAt: undefined,
    };
    setDraftRange(null);
    setDraftBody('');
    setNotes((prev) => {
      const idx = prev.findIndex((n) => n.id === localNote.id);
      if (idx >= 0) {
        const next = prev.slice();
        next[idx] = { ...prev[idx], ...localNote, createdAt: prev[idx].createdAt, sentAt: undefined };
        return next;
      }
      return [...prev, localNote];
    });
    const persisted = await reviewNotesUpsert(localNote);
    if (persisted) {
      setNotes((prev) => prev.map((n) => (n.id === localNote.id ? persisted : n)));
    }
  };

  const removeComment = async (id: string) => {
    setNotes((prev) => prev.filter((c) => c.id !== id));
    await reviewNotesDelete(id);
  };

  const unsentNotes = notes.filter((n) => !n.sentAt);

  const dispatchReview = async () => {
    if (!onSendReview || sendingReview || unsentNotes.length === 0) return;
    setSendingReview(true);
    try {
      const ids = unsentNotes.map((n) => n.id);
      const formatted = formatReviewNotesForAgent(unsentNotes);
      const now = Date.now();
      setNotes((prev) => prev.map((n) => (ids.includes(n.id) ? { ...n, sentAt: now } : n)));
      await reviewNotesMarkSent(ids);
      onSendReview(formatted);
    } finally {
      setSendingReview(false);
    }
  };

  const notesAt = (lineNo: number | null | undefined) => {
    if (lineNo === 0) return notes.filter((n) => n.lineNumber === 0);
    if (!lineNo) return [];
    return notes.filter((n) => n.lineNumber === lineNo);
  };

  const renderNotePill = (c: ReviewNote) => (
    <div key={c.id} class={`diff-comment-pill${c.sentAt ? ' is-sent' : ''}`}>
      <span class="diff-comment-loc">{formatLineLabel(c)}</span>
      <span class={`diff-note-intent intent-${c.intent || 'fix'}`}>{INTENT_LABELS[c.intent || 'fix']}</span>
      <span class="diff-comment-text">{c.body}</span>
      {c.sentAt && <span class="diff-note-sent">已发</span>}
      <button type="button" class="link-btn" onClick={() => editExistingNote(c)}>
        改
      </button>
      <button type="button" class="pending-del" aria-label="删除批注" onClick={() => removeComment(c.id)}>
        ×
      </button>
    </div>
  );

  const renderDraftBox = (label: string, extraCls = '') => (
    <div class={`diff-comment-box ${extraCls}`}>
      <div class="diff-comment-meta">
        <span>{label}</span>
        <span class="diff-intent-pick">
          {(['fix', 'change', 'question'] as ReviewNoteIntent[]).map((intent) => (
            <button
              key={intent}
              type="button"
              class={`intent-chip${draftIntent === intent ? ' on' : ''}`}
              onClick={() => setDraftIntent(intent)}
            >
              {INTENT_LABELS[intent]}
            </button>
          ))}
        </span>
      </div>
      <textarea
        ref={draftInput}
        rows={2}
        value={draftBody}
        placeholder="写下你的修改意见，Enter 保存（Shift+Enter 换行；按住 Shift 点行号可选多行范围）"
        onInput={(e) => setDraftBody((e.target as HTMLTextAreaElement).value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
            e.preventDefault();
            saveComment();
          } else if (e.key === 'Escape') {
            setDraftRange(null);
          }
        }}
      />
      <div class="diff-comment-acts">
        <button type="button" class="btn quiet small" onClick={() => setDraftRange(null)}>
          取消
        </button>
        <button type="button" class="primary-btn compact" disabled={!draftBody.trim()} onClick={saveComment}>
          {draftRange?.editId ? '更新批注' : '添加批注'}
        </button>
      </div>
    </div>
  );

  return (
    <main class="diff-view">
      <header class="thread-head">
        <div class="head-main">
          <span class={`fc-st st-${file.status === '?' ? 'U' : file.status}`}>{file.status === '?' ? 'U' : file.status}</span>
          <h1 class="head-title mono" title={file.path}>
            {file.path}
          </h1>
          <span class="add">+{parsed?.additions ?? file.additions}</span>
          <span class="del">−{parsed?.deletions ?? file.deletions}</span>
        </div>
        <div class="head-actions">
          <div class="seg small diff-scope-seg" role="tablist" aria-label="比较范围">
            {SCOPES.map((s) => (
              <button
                key={s.id}
                type="button"
                role="tab"
                aria-selected={scope === s.id}
                class={scope === s.id ? 'on' : ''}
                title={s.title}
                onClick={() => setScope(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>
          {onSendReview && (
            <button type="button" class="btn quiet small" onClick={() => openComment(0)} title="对整个文件添加审查批注">
              + 文件批注
            </button>
          )}
          <div class="seg small">
            <button type="button" class={!split ? 'on' : ''} onClick={() => setView(false)}>
              逐行
            </button>
            <button type="button" class={split ? 'on' : ''} onClick={() => setView(true)}>
              并排
            </button>
          </div>
          <button type="button" class="btn quiet small" onClick={onClose}>
            关闭
          </button>
        </div>
      </header>
      {onSendReview && notes.length > 0 && (
        <div class="diff-review-bar">
          <span>
            本文件共 {notes.length} 条批注（待发送 {unsentNotes.length} 条）
          </span>
          <div class="diff-review-acts">
            <button
              type="button"
              class="primary-btn compact"
              disabled={sendingReview || unsentNotes.length === 0}
              onClick={dispatchReview}
            >
              {sendingReview ? '正在填入…' : `发给当前对话 (${unsentNotes.length})`}
            </button>
          </div>
        </div>
      )}
      {draftRange && draftRange.end === 0 && renderDraftBox(`文件级批注 · ${file.path}`, 'is-file')}
      {notesAt(0).length > 0 && <div class="diff-comment-list is-file">{notesAt(0).map(renderNotePill)}</div>}
      <div class="diff-body">
        {problem ? (
          <div class="pane-empty">{problem}</div>
        ) : !parsed ? (
          <div class="pane-empty">正在读取…</div>
        ) : binary ? (
          <div class="pane-empty">二进制文件，无法逐行比较。</div>
        ) : parsed.unified.length === 0 ? (
          <div class="pane-empty">
            {scope === 'turn' ? '当前本轮快照相比没有改动。' : '没有文字改动。'}
          </div>
        ) : split ? (
          <div class="diff-grid split">
            {parsed.split.map((row, i) => {
              if (row.kind === 'hunk') {
                return (
                  <div key={i} class="d-hunk">
                    {row.header}
                  </div>
                );
              }
              const lineNo = row.right?.newLine ?? row.left?.oldLine ?? null;
              const lineComments = notesAt(lineNo);
              return (
                <div key={i} class="d-row-wrap">
                  <div class="d-pair">
                    <div class={`d-line k-${row.left?.kind || 'none'}`}>
                      <span class="d-n">{row.left?.oldLine ?? ''}</span>
                      <span class="d-code">{row.left?.text ?? ''}</span>
                    </div>
                    <div class={`d-line k-${row.right?.kind || 'none'}`}>
                      <span class="d-n">
                        {onSendReview && lineNo ? (
                          <button
                            type="button"
                            class="d-add-note"
                            title={`在第 ${lineNo} 行添加审查批注（Shift+点击选范围）`}
                            onClick={(e) => openComment(lineNo, e.shiftKey)}
                          >
                            +
                          </button>
                        ) : null}
                        {row.right?.newLine ?? ''}
                      </span>
                      <span class="d-code">{row.right?.text ?? ''}</span>
                    </div>
                  </div>
                  {lineComments.map(renderNotePill)}
                  {draftRange &&
                    draftRange.end === lineNo &&
                    draftRange.end > 0 &&
                    renderDraftBox(
                      draftRange.start === draftRange.end
                        ? `第 ${draftRange.end} 行批注`
                        : `第 ${draftRange.start}-${draftRange.end} 行批注`,
                    )}
                </div>
              );
            })}
          </div>
        ) : (
          <div class="diff-grid">
            {parsed.unified.map((line, i) => {
              if (line.kind === 'hunk') {
                return (
                  <div key={i} class="d-hunk">
                    {line.text}
                  </div>
                );
              }
              const lineNo = line.newLine ?? line.oldLine ?? null;
              const lineComments = notesAt(lineNo);
              return (
                <div key={i} class="d-row-wrap">
                  <div class={`d-line k-${line.kind}`}>
                    <span class="d-n">{line.oldLine ?? ''}</span>
                    <span class="d-n">
                      {onSendReview && lineNo ? (
                        <button
                          type="button"
                          class="d-add-note"
                          title={`在第 ${lineNo} 行添加审查批注（Shift+点击选范围）`}
                          onClick={(e) => openComment(lineNo, e.shiftKey)}
                        >
                          +
                        </button>
                      ) : null}
                      {line.newLine ?? ''}
                    </span>
                    <span class="d-sig">{line.kind === 'add' ? '+' : line.kind === 'del' ? '−' : ''}</span>
                    <span class="d-code">{line.text}</span>
                  </div>
                  {lineComments.map(renderNotePill)}
                  {draftRange &&
                    draftRange.end === lineNo &&
                    draftRange.end > 0 &&
                    renderDraftBox(
                      draftRange.start === draftRange.end
                        ? `第 ${draftRange.end} 行批注`
                        : `第 ${draftRange.start}-${draftRange.end} 行批注`,
                    )}
                </div>
              );
            })}
          </div>
        )}
        {truncated && <div class="pane-empty">文件改动超过 256 KB，后面的部分没有显示。</div>}
      </div>
    </main>
  );
}
