import type { ComponentChildren } from 'preact';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { findProjectFiles, listFiles, uploadAttachment } from '../runtime/api';
import { UnknownDelivery } from '../runtime/chatOutbox';
import {
  appendReturnedDraftText,
  applyAutocompleteChoice,
  deriveComposerAutocomplete,
  type AutocompleteItem,
} from '../runtime/composerHelpers';
import {
  consoleDraftStore,
  consoleTypingGuard,
  loadPromptStash,
  savePromptStash,
  stripUnsafeBidiAndZeroWidth,
} from '../runtime/uiPrimitives';

const projectFilesCache = new Map<string, string[]>();
const LARGE_PASTE_BYTES = 32 * 1024;
const MAX_ATTACHMENTS = 4;

async function loadShallowProjectFiles(project: string): Promise<string[]> {
  const cached = projectFilesCache.get(project);
  if (cached) return cached;
  const out: string[] = [];
  const root = await listFiles(project, '');
  const dirs: string[] = [];
  for (const e of root.entries) {
    if (!e.name || e.hidden || e.name === 'node_modules' || e.name === '.git' || e.name === 'dist' || e.name === 'build') continue;
    if (e.dir) dirs.push(e.name);
    else out.push(e.name);
  }
  const subDirs = dirs.slice(0, 12);
  await Promise.all(
    subDirs.map(async (dir) => {
      try {
        const sub = await listFiles(project, dir);
        for (const e of sub.entries) {
          if (!e.name || e.hidden) continue;
          if (!e.dir) out.push(`${dir}/${e.name}`);
        }
      } catch {
        // ignore unreadable subdirectory
      }
    }),
  );
  projectFilesCache.set(project, out);
  return out;
}

function extractMentionQuery(text: string, caret: number): string | null {
  const before = text.slice(0, Math.max(0, Math.min(caret, text.length)));
  const m = before.match(/(?:^|[\s([{"'，。！？；：])@([^\s@]*)$/);
  return m ? m[1] : null;
}

interface Props {
  /** Drafts are kept per conversation under this key. */
  draftKey: string;
  terminalDraftKey?: string;
  /** Project name used for `@` file mention autocomplete. */
  project?: string;
  placeholder: string;
  /** Project receiving uploaded attachments. Empty when this conversation cannot take files. */
  attachmentDir: string;
  allowFiles: boolean;
  busy: boolean;
  canStop: boolean;
  /** True when submitting appends to the local pending batch instead of firing a separate turn now. */
  queueMode?: boolean;
  /** True while a stop request is in flight: new input dispatches right after stop. */
  stopping?: boolean;
  disabled?: string;
  /** Text to put into the box, e.g. a cited file or recalled queued prompt (changes when `nonce` does). */
  insert?: { nonce: number; text: string; mode?: 'cite' | 'return' } | null;
  onDraftDirtyChange?: (dirty: boolean) => void;
  delivered?: (operation: string) => boolean;
  onSend: (text: string, pictures: string[], queue: boolean) => Promise<void>;
  onStop: () => Promise<void>;
  onStopAndSend?: (text: string, pictures: string[]) => Promise<void>;
  /** What stands at the end of the box before the round button (the tool and its model). */
  tail?: (busy: boolean) => ComponentChildren;
}

/** The box a message is written in: the words take the whole width, what is done with them sits under them. */
export function Composer(p: Props) {
  const [text, setText] = useState('');
  const [caret, setCaret] = useState(0);
  const [pictures, setPictures] = useState<string[]>(() => {
    if (!p.terminalDraftKey) return [];
    try {
      const paths = JSON.parse(consoleDraftStore.get(`${p.terminalDraftKey}:attachments`) || '[]');
      if (!Array.isArray(paths)) return [];
      const folder = '.remote-ai/attachments/';
      const valid = paths.filter((path): path is string => typeof path === 'string' && path.startsWith(folder)
        && window.RemoteAttachmentNames.name.test(path.slice(folder.length)));
      return [...new Set(valid)].slice(0, MAX_ATTACHMENTS);
    } catch { return []; }
  });
  const [stashed, setStashed] = useState('');
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState('');
  const revision = useRef(0);
  const [uncertain, setUncertain] = useState<{ error: UnknownDelivery; version: number; files: string[] } | null>(null);
  const [projectFiles, setProjectFiles] = useState<string[]>([]);
  const [dismissedKey, setDismissedKey] = useState<string | null>(null);
  const [menuIdx, setMenuIdx] = useState(0);
  const box = useRef<HTMLTextAreaElement | null>(null);
  const picker = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    try {
      const fromCrossTab = consoleDraftStore.get(p.draftKey);
      let saved = fromCrossTab || sessionStorage.getItem(p.draftKey) || '';
      if (!saved && p.terminalDraftKey && p.terminalDraftKey !== p.draftKey) {
        saved = consoleDraftStore.get(p.terminalDraftKey) || '';
        if (saved) {
          consoleDraftStore.set(p.draftKey, saved);
          consoleDraftStore.set(p.terminalDraftKey, '');
        }
      }
      setText(saved);
      setCaret(saved.length);
    } catch {
      setText('');
      setCaret(0);
    }
    setStashed(loadPromptStash(p.draftKey));
    setNote('');
    setDismissedKey(null);
    setMenuIdx(0);
  }, [p.draftKey]);

  useEffect(() => {
    if (!p.terminalDraftKey) return;
    const key = `${p.terminalDraftKey}:attachments`;
    const value = pictures.length ? JSON.stringify(pictures) : '';
    if (consoleDraftStore.get(key) !== value) consoleDraftStore.set(key, value);
  }, [pictures]);

  const hasDraft = Boolean(text.trim() || pictures.length > 0);
  useEffect(() => {
    p.onDraftDirtyChange?.(hasDraft);
  }, [hasDraft]);

  const mentionQuery = useMemo(() => extractMentionQuery(text, caret), [text, caret]);

  // Prefer backend `file_find` fuzzy search for `@` mentions; fall back to shallow directory index on older hosts.
  useEffect(() => {
    if (!p.project) {
      setProjectFiles([]);
      return;
    }
    if (mentionQuery === null) return;
    let alive = true;
    const timer = window.setTimeout(async () => {
      const remote = await findProjectFiles(p.project!, mentionQuery, 24);
      if (!alive) return;
      if (remote !== null) {
        setProjectFiles(remote);
        return;
      }
      const cached = projectFilesCache.get(p.project!);
      if (cached) {
        setProjectFiles(cached);
        return;
      }
      loadShallowProjectFiles(p.project!)
        .then((files) => {
          if (alive) setProjectFiles(files);
        })
        .catch(() => {});
    }, 100);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [p.project, mentionQuery]);

  useEffect(() => {
    if (!p.insert) return;
    const next =
      p.insert.mode === 'return'
        ? appendReturnedDraftText(text, p.insert.text)
        : text
          ? `${text.trimEnd()} ${p.insert.text} `
          : `${p.insert.text} `;
    keep(next);
    setCaret(next.length);
    window.setTimeout(() => {
      box.current?.focus();
      box.current?.setSelectionRange(next.length, next.length);
    }, 30);
  }, [p.insert?.nonce]);

  const autocomplete = useMemo(
    () => deriveComposerAutocomplete(text, caret, projectFiles, dismissedKey),
    [text, caret, projectFiles, dismissedKey],
  );

  useEffect(() => {
    setMenuIdx(0);
  }, [autocomplete.mode === 'none' ? '' : autocomplete.triggerKey, autocomplete.mode === 'none' ? '' : autocomplete.query]);

  const openSuggestions = (trigger: '/' | '@') => {
    const field = box.current;
    if (!field) return;
    const at = field.selectionStart;
    const prefix = text.slice(0, at);
    const insert = prefix && !/\s$/.test(prefix) ? ` ${trigger}` : trigger;
    // Keep selected text and unsent drafts intact when opening the picker.
    keep(prefix + insert + text.slice(at));
    const next = at + insert.length;
    setCaret(next);
    setDismissedKey(null);
    field.focus();
    requestAnimationFrame(() => field.setSelectionRange(next, next));
  };

  const pickAutocomplete = (item: AutocompleteItem) => {
    if (autocomplete.mode === 'none') return;
    const applied = applyAutocompleteChoice(text, caret, autocomplete.triggerStart, item);
    keep(applied.text);
    setCaret(applied.caret);
    setDismissedKey(null);
    window.setTimeout(() => {
      box.current?.focus();
      box.current?.setSelectionRange(applied.caret, applied.caret);
    }, 10);
  };

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 260)}px`;
  }, [text]);

  const keep = (value: string) => {
    revision.current++;
    setText(value);
    consoleDraftStore.set(p.draftKey, value);
    try {
      if (value) sessionStorage.setItem(p.draftKey, value);
      else sessionStorage.removeItem(p.draftKey);
    } catch {
      // the draft lasts as long as the page
    }
  };

  const stashDraft = () => {
    const trimmed = text.trim();
    if (!trimmed) return;
    savePromptStash(p.draftKey, trimmed);
    setStashed(trimmed);
    keep('');
    setNote('已暂存当前草稿，随时可点上方恢复');
  };

  const restoreStash = () => {
    if (!stashed) return;
    const merged = text.trim() ? appendReturnedDraftText(text, stashed) : stashed;
    savePromptStash(p.draftKey, '');
    setStashed('');
    keep(merged);
    setCaret(merged.length);
    setNote('');
    window.setTimeout(() => box.current?.focus(), 10);
  };

  const clearStash = () => {
    savePromptStash(p.draftKey, '');
    setStashed('');
  };

  const addFiles = async (files: File[]) => {
    if (!p.attachmentDir || uploading || sending) return;
    const chosen = files.slice(0, MAX_ATTACHMENTS - pictures.length);
    if (chosen.length === 0) return;
    setUploading(true);
    setNote(files.length > chosen.length ? '最多添加 4 个附件' : '');
    const projectBox = box.current;
    try {
      for (const file of chosen) {
        const path = await uploadAttachment(p.attachmentDir, file, p.allowFiles);
        if (box.current !== projectBox) break;
        setPictures((prev) => [...prev, path]);
      }
    } catch (err: any) {
      setNote(err?.message || '附件上传失败');
    } finally {
      setUploading(false);
    }
  };

  // A receipt may arrive via the live conversation before the retry request returns.
  const delivered = uncertain && p.delivered?.(uncertain.error.operation);
  useLayoutEffect(() => {
    if (!delivered || !uncertain) return;
    setUncertain(null);
    if (revision.current === uncertain.version && pictures === uncertain.files) {
      keep('');
      setPictures([]);
    }
  }, [delivered, uncertain]);

  const send = async (queue = !!p.queueMode) => {
    const words = text.trim();
    if ((!words && pictures.length === 0) || sending || uploading || p.disabled) return;
    setSending(true);
    setNote('');
    setUncertain(null);
    const version = revision.current;
    try {
      await p.onSend(words, pictures, queue);
      if (box.current?.value === text) keep('');
      setPictures((current) => current.filter((path) => !pictures.includes(path)));
    } catch (err: any) {
      if (err instanceof UnknownDelivery) setUncertain({ error: err, version, files: pictures });
      else setNote(err?.message || '没有发出');
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    setNote('');
    try {
      await p.onStop();
    } catch (err: any) {
      setNote(err?.message || '停止失败');
    }
  };

  const stopAndSend = async () => {
    const words = text.trim();
    if ((!words && pictures.length === 0) || sending || uploading || p.disabled || !p.onStopAndSend) return;
    setSending(true);
    setNote('');
    try {
      await p.onStopAndSend(words, pictures);
      if (box.current?.value === text) keep('');
      setPictures((current) => current.filter((path) => !pictures.includes(path)));
    } catch (err: any) {
      setNote(err?.message || '停止并发送失败');
    } finally {
      setSending(false);
    }
  };

  const canSteerNow = Boolean(p.busy && p.canStop && p.onStopAndSend && hasDraft);
  const shortHint = uploading ? '上传中…' : p.stopping ? '已请求停止' : p.queueMode
    ? '本轮结束后发送' : p.busy ? '可以继续补充' : '';
  const feedback = note || uncertain?.error.message;
  const hintText = uploading
    ? '正在上传附件…'
    : p.stopping
      ? '正在停止当前轮…'
      : canSteerNow
        ? `${p.queueMode ? 'Enter 加入待发' : 'Enter 立即补充'} · Ctrl+Enter 停止并发送`
        : p.queueMode
          ? 'Enter 加入待发（本轮结束后合并一次发出）'
          : p.busy
            ? '可以继续补充'
            : 'Enter 发送 · Shift+Enter 换行 · Ctrl+S 暂存';

  return (
    <form
      class="composer"
      data-console-idle={uploading || sending ? 'busy' : hasDraft || stashed ? 'keep' : undefined}
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      {(feedback || p.disabled) && <div class={`composer-note${feedback && !feedback.startsWith('已暂存') && !feedback.startsWith('已自动') ? ' bad' : ''}`}>{feedback || p.disabled}</div>}
      {stashed && (
        <div class="composer-stash" role="status">
          <span class="stash-label">已暂存草稿：{stashed.slice(0, 64)}{stashed.length > 64 ? '…' : ''}</span>
          <span class="stash-acts">
            <button type="button" class="link-btn" onClick={restoreStash}>恢复</button>
            <button type="button" class="link-btn" onClick={clearStash}>清除</button>
          </span>
        </div>
      )}
      {pictures.length > 0 && (
        <div class="composer-pics">
          {pictures.map((path) => (
            <span key={path} class="pic-chip">
              {window.RemoteAttachmentNames.label(path.split('/').pop() || '') || path.split('/').pop()}
              <button type="button" aria-label="移除" onClick={() => setPictures((prev) => prev.filter((x) => x !== path))}>
                ×
              </button>
            </span>
          ))}
        </div>
      )}
      <div class="composer-box">
        {autocomplete.mode !== 'none' && (
          <div class="composer-ac" role="listbox" aria-label={autocomplete.mode === 'slash' ? '快捷命令' : '引用项目文件'}>
            <div class="composer-ac-head">
              <span>{autocomplete.mode === 'slash' ? '命令' : '引用项目文件'}</span>
              <span>↑↓ 选择 · Tab / Enter 插入 · Esc 关闭</span>
            </div>
            {autocomplete.items.map((item, idx) => (
              <button
                key={item.key}
                type="button"
                role="option"
                aria-selected={idx === menuIdx}
                class={`composer-ac-item${idx === menuIdx ? ' is-on' : ''}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pickAutocomplete(item);
                }}
              >
                <span class="composer-ac-label">{item.label}</span>
                {item.detail && <span class="composer-ac-detail">{item.detail}</span>}
              </button>
            ))}
          </div>
        )}
        <textarea
          ref={box}
          data-composer-input="1"
          rows={1}
          value={text}
          placeholder={p.placeholder}
          disabled={Boolean(p.disabled) && !text}
          onInput={(e) => {
            const el = e.target as HTMLTextAreaElement;
            consoleTypingGuard.markTyped();
            keep(el.value);
            setCaret(el.selectionStart ?? el.value.length);
            if (dismissedKey) setDismissedKey(null);
          }}
          onSelect={(e) => {
            const el = e.target as HTMLTextAreaElement;
            setCaret(el.selectionStart ?? el.value.length);
          }}
          onKeyDown={(e) => {
            if (!e.ctrlKey && !e.metaKey && !e.altKey) {
              consoleTypingGuard.markTyped();
            }
            if (e.isComposing || e.keyCode === 229) return;
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && !e.shiftKey && !e.altKey) {
              e.preventDefault();
              stashDraft();
              return;
            }
            if (autocomplete.mode !== 'none' && autocomplete.items.length) {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setMenuIdx((i) => (i + 1) % autocomplete.items.length);
                return;
              }
              if (e.key === 'ArrowUp') {
                e.preventDefault();
                setMenuIdx((i) => (i - 1 + autocomplete.items.length) % autocomplete.items.length);
                return;
              }
              if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey)) {
                e.preventDefault();
                pickAutocomplete(autocomplete.items[Math.min(menuIdx, autocomplete.items.length - 1)]);
                return;
              }
              if (e.key === 'Escape') {
                e.preventDefault();
                setDismissedKey(autocomplete.triggerKey);
                return;
              }
            }
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey || e.altKey) && canSteerNow) {
              e.preventDefault();
              stopAndSend();
              return;
            }
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData?.items || [])
              .filter((i) => i.type.startsWith('image/'))
              .map((i) => i.getAsFile())
              .filter(Boolean) as File[];
            if (files.length && p.attachmentDir) {
              e.preventDefault();
              addFiles(files);
              return;
            }
            const rawText = e.clipboardData?.getData('text/plain') || '';
            if (!rawText) return;
            const byteLen = new TextEncoder().encode(rawText).byteLength;
            // Convert >= 32 KiB pastes automatically into a text attachment chip when file uploads are supported.
            if (byteLen >= LARGE_PASTE_BYTES && p.attachmentDir && p.allowFiles && pictures.length < MAX_ATTACHMENTS) {
              e.preventDefault();
              const snippet = new File([rawText], `pasted-${Date.now()}.txt`, { type: 'text/plain' });
              addFiles([snippet]);
              setNote(`已自动将 ${(byteLen / 1024).toFixed(0)} KB 粘贴内容转为文本附件`);
              return;
            }
            const { clean, removed } = stripUnsafeBidiAndZeroWidth(rawText);
            if (removed > 0) {
              e.preventDefault();
              const el = box.current;
              const start = el?.selectionStart ?? text.length;
              const end = el?.selectionEnd ?? text.length;
              const next = text.slice(0, start) + clean + text.slice(end);
              keep(next);
              const nextCaret = start + clean.length;
              setCaret(nextCaret);
              setNote(`已自动过滤粘贴文本中的 ${removed} 个隐藏控制字符`);
              window.setTimeout(() => el?.setSelectionRange(nextCaret, nextCaret), 10);
            }
          }}
        />
        <div class="composer-row">
          <div class="composer-left">
            {p.attachmentDir && (
              <>
                <input
                  ref={picker}
                  type="file"
                  accept={p.allowFiles ? undefined : 'image/png,image/jpeg,image/webp,image/gif'}
                  multiple
                  hidden
                  onChange={(e) => {
                    const input = e.target as HTMLInputElement;
                    if (input.files) addFiles(Array.from(input.files));
                    input.value = '';
                  }}
                />
                <button
                  type="button"
                  class="icon-btn"
                  title={p.allowFiles ? '添加文件' : '添加图片（也可以直接粘贴）'}
                  disabled={sending || uploading || pictures.length >= MAX_ATTACHMENTS}
                  onClick={() => picker.current?.click()}
                >
                  <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
                    {p.allowFiles ? (
                      <path d="m7 11 6-6a2 2 0 0 1 3 3l-7 7a3.5 3.5 0 0 1-5-5l7-7" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none" />
                    ) : (
                      <>
                        <rect x="3" y="4.5" width="14" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.5" />
                        <circle cx="7.5" cy="8.5" r="1.3" fill="currentColor" />
                        <path d="m4 14 4-3.5 3 2.5 2.5-2 3 3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                      </>
                    )}
                  </svg>
                </button>
              </>
            )}
            {!p.disabled && !uploading && !sending && (
              <div class="compose-actions">
                {!text && <button type="button" aria-label="快捷命令" onClick={() => openSuggestions('/')}>/<span>命令</span></button>}
                {p.project && <button type="button" aria-label="引用项目文件" onClick={() => openSuggestions('@')}>@<span>文件</span></button>}
              </div>
            )}
            <span class="composer-hint" title={hintText}>
              <span class="hint-keys">{hintText}</span>
              <span class="hint-short">{shortHint}</span>
            </span>
          </div>
          <div class="composer-right">
            {p.tail?.(uploading || sending)}
            {canSteerNow && !p.queueMode && (
              <button type="button" class="link-btn queue-next" title="本轮结束后合并发送"
                disabled={sending || uploading || Boolean(p.disabled)} onClick={() => send(true)}>加入待发</button>
            )}
            {p.busy && p.canStop && p.onStopAndSend && hasDraft && (
              <button
                type="button"
                class="btn stop-send"
                disabled={sending || uploading || Boolean(p.disabled)}
                title="先停止当前这一轮，然后立即发送并运行这条新指令"
                onClick={stopAndSend}
              >
                停止并发送
              </button>
            )}
            {p.busy && p.canStop && (
              <button type="button" class="round-btn stop" title="停止" disabled={sending || p.stopping} onClick={stop}>
                <span class="stop-mark" aria-hidden="true" />
                <span class="vh">停止</span>
              </button>
            )}
            {(!p.busy || !p.canStop || hasDraft) && (
              <button
                type="submit"
                class={`round-btn send${hasDraft ? ' ready' : ''}${p.queueMode ? ' is-queue' : ''}`}
                title={p.queueMode ? '加入待发队列（本轮结束后自动合并发送）' : '立即发送'}
                aria-label={sending ? '发送中' : p.queueMode ? '加入待发' : '发送'}
                disabled={sending || uploading || Boolean(p.disabled) || !hasDraft}
              >
                {p.queueMode ? (
                  <>
                    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
                      <path d="M5 7h10M5 12h7M5 17h7M17 11v8M13 15h8" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                    <span class="send-mode-tag">{sending ? '发送中' : '加入待发'}</span>
                  </>
                ) : (
                  <>
                    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                      <path d="M12 19V5.5M6 11l6-6 6 6" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                    <span class="vh">{sending ? '发送中' : '发送'}</span>
                  </>
                )}
              </button>
            )}
          </div>
        </div>
      </div>
    </form>
  );
}
