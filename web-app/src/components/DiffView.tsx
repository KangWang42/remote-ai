import { useEffect, useRef, useState } from 'preact/hooks';
import { gitFileDiff } from '../runtime/api';
import { formatDiffComments, type DiffReviewComment } from '../runtime/composerHelpers';
import { diffPool } from '../runtime/diffPool';
import type { ParsedDiff } from '../runtime/diffWorker';
import type { DiffTarget } from './ChangesPanel';

interface Props {
  target: DiffTarget;
  onClose: () => void;
  /** Sends formatted inline review comments straight into the active conversation's composer. */
  onSendReview?: (formatted: string) => void;
}

/** One changed file, in the middle of the window where it has room: line by line, or side by side, with inline review notes. */
export function DiffView({ target, onClose, onSendReview }: Props) {
  const { project, worktree, file } = target;
  const [parsed, setParsed] = useState<ParsedDiff | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [binary, setBinary] = useState(false);
  const [problem, setProblem] = useState('');
  const [comments, setComments] = useState<DiffReviewComment[]>([]);
  const [draftLine, setDraftLine] = useState<number | null>(null);
  const [draftBody, setDraftBody] = useState('');
  const draftInput = useRef<HTMLTextAreaElement | null>(null);
  const [split, setSplit] = useState(() => {
    try {
      return localStorage.getItem('rcli-diff-split') === '1';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    let alive = true;
    setParsed(null);
    setProblem('');
    setComments([]);
    setDraftLine(null);
    setDraftBody('');
    gitFileDiff(project, file.path, 'working', worktree)
      .then(async (res) => {
        if (!alive) return;
        setTruncated(res.truncated);
        setBinary(res.binary);
        if (res.binary || !res.diff) {
          setParsed({ unified: [], split: [], additions: res.additions, deletions: res.deletions });
          return;
        }
        const out = await diffPool.parse(`${project}:${worktree}:${file.path}`, res.diff);
        if (alive) setParsed(out);
      })
      .catch((err: any) => alive && setProblem(err?.message || '读不到这个文件的改动'));
    return () => {
      alive = false;
    };
  }, [project, worktree, file.path, file.additions, file.deletions]);

  const setView = (v: boolean) => {
    setSplit(v);
    try {
      localStorage.setItem('rcli-diff-split', v ? '1' : '0');
    } catch {
      // the choice lasts as long as the page
    }
  };

  const openComment = (lineNo: number) => {
    if (!onSendReview) return;
    setDraftLine(lineNo);
    setDraftBody('');
    window.setTimeout(() => draftInput.current?.focus(), 20);
  };

  const saveComment = () => {
    const body = draftBody.trim();
    if (draftLine === null || !body) return;
    setComments((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, filePath: file.path, lineNumber: draftLine, body },
    ]);
    setDraftLine(null);
    setDraftBody('');
  };

  const removeComment = (id: string) => {
    setComments((prev) => prev.filter((c) => c.id !== id));
  };

  const dispatchReview = () => {
    if (!onSendReview || comments.length === 0) return;
    onSendReview(formatDiffComments(comments));
    setComments([]);
  };

  const commentsAt = (lineNo: number | null | undefined) =>
    lineNo ? comments.filter((c) => c.lineNumber === lineNo) : [];

  return (
    <main class="diff-view">
      <header class="thread-head">
        <div class="head-main">
          <span class={`fc-st st-${file.status === '?' ? 'U' : file.status}`}>{file.status === '?' ? 'U' : file.status}</span>
          <h1 class="head-title mono" title={file.path}>
            {file.path}
          </h1>
          <span class="add">+{file.additions}</span>
          <span class="del">−{file.deletions}</span>
        </div>
        <div class="head-actions">
          {onSendReview && (
            <button
              type="button"
              class="btn quiet small"
              onClick={() => openComment(0)}
              title="对整个文件添加审查批注"
            >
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
      {onSendReview && comments.length > 0 && (
        <div class="diff-review-bar">
          <span>已批注 {comments.length} 条审查意见</span>
          <div class="diff-review-acts">
            <button type="button" class="btn small" onClick={() => setComments([])}>
              清空
            </button>
            <button type="button" class="primary-btn compact" onClick={dispatchReview}>
              发给当前对话
            </button>
          </div>
        </div>
      )}
      {draftLine === 0 && (
        <div class="diff-comment-box is-file">
          <div class="diff-comment-meta">文件级批注 · {file.path}</div>
          <textarea
            ref={draftInput}
            rows={2}
            value={draftBody}
            placeholder="写下你的修改意见，Enter 保存（Shift+Enter 换行）"
            onInput={(e) => setDraftBody((e.target as HTMLTextAreaElement).value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                e.preventDefault();
                saveComment();
              } else if (e.key === 'Escape') {
                setDraftLine(null);
              }
            }}
          />
          <div class="diff-comment-acts">
            <button type="button" class="btn quiet small" onClick={() => setDraftLine(null)}>
              取消
            </button>
            <button type="button" class="primary-btn compact" disabled={!draftBody.trim()} onClick={saveComment}>
              添加批注
            </button>
          </div>
        </div>
      )}
      {commentsAt(0).length > 0 && (
        <div class="diff-comment-list is-file">
          {commentsAt(0).map((c) => (
            <div key={c.id} class="diff-comment-pill">
              <span class="diff-comment-loc">文件</span>
              <span class="diff-comment-text">{c.body}</span>
              <button type="button" class="pending-del" aria-label="删除批注" onClick={() => removeComment(c.id)}>
                ×
              </button>
            </div>
          ))}
        </div>
      )}
      <div class="diff-body">
        {problem ? (
          <div class="pane-empty">{problem}</div>
        ) : !parsed ? (
          <div class="pane-empty">正在读取…</div>
        ) : binary ? (
          <div class="pane-empty">二进制文件，无法逐行比较。</div>
        ) : parsed.unified.length === 0 ? (
          <div class="pane-empty">没有文字改动。</div>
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
              const lineComments = commentsAt(lineNo);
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
                            title={`在第 ${lineNo} 行添加审查批注`}
                            onClick={() => openComment(lineNo)}
                          >
                            +
                          </button>
                        ) : null}
                        {row.right?.newLine ?? ''}
                      </span>
                      <span class="d-code">{row.right?.text ?? ''}</span>
                    </div>
                  </div>
                  {lineComments.map((c) => (
                    <div key={c.id} class="diff-comment-pill">
                      <span class="diff-comment-loc">L{c.lineNumber}</span>
                      <span class="diff-comment-text">{c.body}</span>
                      <button type="button" class="pending-del" aria-label="删除批注" onClick={() => removeComment(c.id)}>
                        ×
                      </button>
                    </div>
                  ))}
                  {draftLine !== null && draftLine === lineNo && (
                    <div class="diff-comment-box">
                      <div class="diff-comment-meta">第 {lineNo} 行批注</div>
                      <textarea
                        ref={draftInput}
                        rows={2}
                        value={draftBody}
                        placeholder="写下你的修改意见，Enter 保存（Shift+Enter 换行）"
                        onInput={(e) => setDraftBody((e.target as HTMLTextAreaElement).value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                            e.preventDefault();
                            saveComment();
                          } else if (e.key === 'Escape') {
                            setDraftLine(null);
                          }
                        }}
                      />
                      <div class="diff-comment-acts">
                        <button type="button" class="btn quiet small" onClick={() => setDraftLine(null)}>
                          取消
                        </button>
                        <button type="button" class="primary-btn compact" disabled={!draftBody.trim()} onClick={saveComment}>
                          添加批注
                        </button>
                      </div>
                    </div>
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
              const lineComments = commentsAt(lineNo);
              return (
                <div key={i} class="d-row-wrap">
                  <div class={`d-line k-${line.kind}`}>
                    <span class="d-n">{line.oldLine ?? ''}</span>
                    <span class="d-n">
                      {onSendReview && lineNo ? (
                        <button
                          type="button"
                          class="d-add-note"
                          title={`在第 ${lineNo} 行添加审查批注`}
                          onClick={() => openComment(lineNo)}
                        >
                          +
                        </button>
                      ) : null}
                      {line.newLine ?? ''}
                    </span>
                    <span class="d-sig">{line.kind === 'add' ? '+' : line.kind === 'del' ? '−' : ''}</span>
                    <span class="d-code">{line.text}</span>
                  </div>
                  {lineComments.map((c) => (
                    <div key={c.id} class="diff-comment-pill">
                      <span class="diff-comment-loc">L{c.lineNumber}</span>
                      <span class="diff-comment-text">{c.body}</span>
                      <button type="button" class="pending-del" aria-label="删除批注" onClick={() => removeComment(c.id)}>
                        ×
                      </button>
                    </div>
                  ))}
                  {draftLine !== null && draftLine === lineNo && (
                    <div class="diff-comment-box">
                      <div class="diff-comment-meta">第 {lineNo} 行批注</div>
                      <textarea
                        ref={draftInput}
                        rows={2}
                        value={draftBody}
                        placeholder="写下你的修改意见，Enter 保存（Shift+Enter 换行）"
                        onInput={(e) => setDraftBody((e.target as HTMLTextAreaElement).value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                            e.preventDefault();
                            saveComment();
                          } else if (e.key === 'Escape') {
                            setDraftLine(null);
                          }
                        }}
                      />
                      <div class="diff-comment-acts">
                        <button type="button" class="btn quiet small" onClick={() => setDraftLine(null)}>
                          取消
                        </button>
                        <button type="button" class="primary-btn compact" disabled={!draftBody.trim()} onClick={saveComment}>
                          添加批注
                        </button>
                      </div>
                    </div>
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
