import type { ComponentChildren } from 'preact';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { listFiles, uploadAttachment } from '../runtime/api';
import {
  appendReturnedDraftText,
  applyAutocompleteChoice,
  deriveComposerAutocomplete,
  type AutocompleteItem,
} from '../runtime/composerHelpers';

const projectFilesCache = new Map<string, string[]>();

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

interface Props {
  /** Drafts are kept per conversation under this key. */
  draftKey: string;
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
  onSend: (text: string, pictures: string[]) => Promise<void>;
  onStop: () => Promise<void>;
  onStopAndSend?: (text: string, pictures: string[]) => Promise<void>;
  /** What stands at the end of the box before the round button (the tool and its model). */
  tail?: ComponentChildren;
}

const MAX_ATTACHMENTS = 4;

/** The box a message is written in: the words take the whole width, what is done with them sits under them. */
export function Composer(p: Props) {
  const [text, setText] = useState('');
  const [caret, setCaret] = useState(0);
  const [pictures, setPictures] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState('');
  const [projectFiles, setProjectFiles] = useState<string[]>([]);
  const [dismissedKey, setDismissedKey] = useState<string | null>(null);
  const [menuIdx, setMenuIdx] = useState(0);
  const box = useRef<HTMLTextAreaElement | null>(null);
  const picker = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(p.draftKey) || '';
      setText(saved);
      setCaret(saved.length);
    } catch {
      setText('');
      setCaret(0);
    }
    setPictures([]);
    setNote('');
    setDismissedKey(null);
    setMenuIdx(0);
  }, [p.draftKey]);

  // Lazily index shallow project files when the user types `@` in a project thread.
  useEffect(() => {
    if (!p.project) {
      setProjectFiles([]);
      return;
    }
    const cached = projectFilesCache.get(p.project);
    if (cached) {
      setProjectFiles(cached);
      return;
    }
    if (!text.includes('@')) return;
    let alive = true;
    loadShallowProjectFiles(p.project)
      .then((files) => {
        if (alive) setProjectFiles(files);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [p.project, text.includes('@')]);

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
    setText(value);
    try {
      if (value) sessionStorage.setItem(p.draftKey, value);
      else sessionStorage.removeItem(p.draftKey);
    } catch {
      // the draft lasts as long as the page
    }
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
        setPictures(prev => [...prev, path]);
      }
    } catch (err: any) {
      setNote(err?.message || '附件上传失败');
    } finally {
      setUploading(false);
    }
  };

  const send = async () => {
    const words = text.trim();
    if ((!words && pictures.length === 0) || sending || uploading || p.disabled) return;
    setSending(true);
    setNote('');
    try {
      await p.onSend(words, pictures);
      if (box.current?.value === text) keep('');
      setPictures((current) => current.filter((path) => !pictures.includes(path)));
    } catch (err: any) {
      setNote(err?.message || '没有发出');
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

  const hasDraft = Boolean(text.trim() || pictures.length > 0);
  const canSteerNow = Boolean(p.busy && p.canStop && p.onStopAndSend && hasDraft);
  const hintText = uploading
    ? '正在上传附件…'
    : p.stopping
      ? '已请求停止 · 现在发送将立即执行新指令'
      : canSteerNow
        ? 'Enter 加入待发 · Ctrl+Enter 停止并发送'
        : p.queueMode
          ? 'Enter 加入待发（本轮结束后合并一次发出）'
          : p.busy
            ? '可以继续补充'
            : 'Enter 发送 · Shift+Enter 换行 · / 命令 · @ 文件';

  return (
    <form
      class="composer"
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      {(note || p.disabled) && <div class={`composer-note${note ? ' bad' : ''}`}>{note || p.disabled}</div>}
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
          rows={1}
          value={text}
          placeholder={p.placeholder}
          disabled={Boolean(p.disabled) && !text}
          onInput={(e) => {
            const el = e.target as HTMLTextAreaElement;
            keep(el.value);
            setCaret(el.selectionStart ?? el.value.length);
            if (dismissedKey) setDismissedKey(null);
          }}
          onSelect={(e) => {
            const el = e.target as HTMLTextAreaElement;
            setCaret(el.selectionStart ?? el.value.length);
          }}
          onKeyDown={(e) => {
            if (autocomplete.mode !== 'none' && !e.isComposing) {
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
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey || e.altKey) && !e.isComposing && canSteerNow) {
              e.preventDefault();
              stopAndSend();
              return;
            }
            // (Enter that ends an input method's composition is the method's, not a send)
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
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
                  accept={p.allowFiles ? undefined : "image/png,image/jpeg,image/webp,image/gif"}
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
                  title={p.allowFiles ? "添加文件" : "添加图片（也可以直接粘贴）"}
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
            <span class="composer-hint">{hintText}</span>
          </div>
          <div class="composer-right">
            {p.tail}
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
              <button type="button" class="round-btn stop" title="停止" disabled={sending} onClick={stop}>
                <span class="stop-mark" aria-hidden="true" />
                <span class="vh">停止</span>
              </button>
            )}
            {(!p.busy || !p.canStop || hasDraft) && (
              <button
                type="submit"
                class={`round-btn send${hasDraft ? ' ready' : ''}`}
                title={p.queueMode ? '加入待发' : '发送'}
                disabled={sending || uploading || Boolean(p.disabled) || !hasDraft}
              >
                <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                  <path d="M12 19V5.5M6 11l6-6 6 6" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <span class="vh">{sending ? '发送中' : p.queueMode ? '加入待发' : '发送'}</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </form>
  );
}
