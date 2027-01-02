import '../../../web/ui/attachment-names.js';
import type { DiffScope, ReviewNote } from '@remote-ai/contracts';
import { getConsoleRpcHub } from './rpcTransport';
import type {
  ChatChunk,
  FileEntry,
  GitBranchEntry,
  GitCheckpointEntry,
  GitFileDiffResponse,
  GitStatusResponse,
  OverviewSnapshot,
  ToolMode,
  ToolPolicy,
  ProjectScriptEntry,
  ToolModelOption,
} from './types';

function resolveBase(): string {
  try {
    return new URL('../', window.location.href).href.replace(/\/$/, '');
  } catch {
    return '';
  }
}

export const API_BASE = resolveBase();

export function opId(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(API_BASE + path, {
    credentials: 'same-origin',
    cache: 'no-store',
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers || {}),
    },
  });
  let data: any = {};
  try {
    data = await resp.json();
  } catch {
    data = {};
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, data?.error || `请求失败（HTTP ${resp.status}）`);
  }
  return data as T;
}

export async function checkSession(): Promise<{ signed_in: boolean; version?: string }> {
  return requestJson('/api/session');
}

export async function loginWithPassword(password: string): Promise<{ ok: boolean }> {
  return requestJson('/api/login', {
    method: 'POST',
    body: JSON.stringify({ password }),
  });
}

export async function loginWithTicket(ticket: string): Promise<{ ok: boolean }> {
  return requestJson('/api/login', {
    method: 'POST',
    body: JSON.stringify({ ticket }),
  });
}

/** Consumes #t=<ticket> or #p=<password> from URL hash and scrubs it from browser history immediately. */
export async function bootstrapAuthFromHash(): Promise<boolean> {
  const hash = window.location.hash.replace(/^#/, '');
  if (!hash) return false;
  const params = new URLSearchParams(hash);
  const ticket = params.get('t');
  const password = params.get('p');
  if (!ticket && !password) return false;
  try {
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
  } catch {
    // ignore
  }
  if (ticket) {
    await loginWithTicket(ticket);
    return true;
  }
  if (password) {
    await loginWithPassword(password);
    return true;
  }
  return false;
}

export async function fetchOverview(rev = 0, wait = 0, signal?: AbortSignal): Promise<OverviewSnapshot> {
  const qs = new URLSearchParams();
  if (rev > 0) qs.set('rev', String(rev));
  if (wait > 0) qs.set('wait', String(wait));
  const suffix = qs.toString() ? '?' + qs.toString() : '';
  return requestJson('/api/terminal' + suffix, { signal });
}

export async function fetchTerminalChunks(
  terminalId: string,
  after: number,
  wait = 15,
  signal?: AbortSignal,
): Promise<{ chunks: ChatChunk[]; after: number; reset?: boolean; terminal: any; device: any }> {
  const qs = new URLSearchParams({
    terminal: terminalId,
    after: String(after),
    wait: String(wait),
  });
  return requestJson('/api/terminal?' + qs.toString(), { signal });
}

/**
 * A terminal operation, asked again under the same number until the computer has carried it out: the relay first
 * answers "queued", and only the computer's answer says whether it worked. Resolves with the relay's last answer
 * (`terminal` is the new terminal of a `start`), rejects with the computer's reason.
 */
export async function terminalOp(payload: Record<string, unknown>): Promise<any> {
  const id = opId();
  let result = await getConsoleRpcHub(API_BASE).tryCall<any>('terminal.op', { id, ...payload }, 30_000);
  if (result === null) {
    const body = JSON.stringify({ id, ...payload });
    result = await requestJson('/api/terminal', { method: 'POST', body });
    for (let n = 0; n < 62 && result?.state === 'queued'; n++) {
      await new Promise((r) => window.setTimeout(r, n < 3 ? 150 : 400));
      result = await requestJson('/api/terminal', { method: 'POST', body });
    }
  }
  if (payload.replace_empty && (result?.state === 'queued' || result?.result?.unconfirmed))
    throw Object.assign(new ApiError(504, result.error || '切换结果尚未确认，请刷新查看'), { terminal: result.terminal });
  if (result?.error) throw new ApiError(400, result.error);
  if (result?.state === 'queued') throw new ApiError(504, '电脑没有响应，请确认电脑端程序在运行');
  return result;
}

/** Fire-and-forget read acknowledgement persisted on the relay (`action: "seen"`). */
export function markTerminalsSeen(targets: Array<{ id: string; at?: number }>): void {
  const valid = targets.filter((t) => /^[a-f0-9]{32}$/.test(t.id));
  if (!valid.length) return;
  const payload =
    valid.length === 1
      ? {
          id: opId(),
          action: 'seen',
          terminal: valid[0].id,
          ...(typeof valid[0].at === 'number' && valid[0].at > 0 ? { at: Math.floor(valid[0].at) } : {}),
        }
      : {
          id: opId(),
          action: 'seen',
          terminals: valid.slice(0, 200).map((t) => t.id),
        };
  fetch(API_BASE + '/api/terminal', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    keepalive: true,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).catch(() => {});
}

/** The owner's work on the computer (`/api/work`): hand-overs, collaboration tasks, schedules. */
export async function workAction<T = any>(action: string, more: Record<string, unknown> = {}): Promise<T> {
  return requestJson('/api/work', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action, ...more }),
  });
}

export async function readConversation(tool: string, session: string, dir: string, folder: string, since: string, signal: AbortSignal): Promise<any> {
  return requestJson('/api/conversation', {
    method: 'POST',
    signal,
    body: JSON.stringify({ id: opId(), action: 'read', tool, session, dir, folder, since: since || undefined }),
  });
}

export async function conversationAction(payload: Record<string, unknown>): Promise<any> {
  return requestJson('/api/conversation', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), ...payload }),
  });
}

export async function fetchComputerInfo(): Promise<any> {
  return requestJson('/api/computer', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'settings_read' }),
  });
}

export async function fetchRoutesInfo(): Promise<{ environment_id: string; routes: any[]; local_password?: string }> {
  return requestJson('/api/computer', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'routes_read' }),
  });
}

export async function setSwitch(name: 'limit_auto' | 'auto_approve', value: boolean) {
  const result = await requestJson<{ limit_auto?: boolean; auto_approve?: boolean }>('/api/computer', {
    method: 'POST', body: JSON.stringify({ id: opId(), action: 'settings_change', name, value }),
  });
  if (result[name] !== value) throw new Error('设置未保存，请更新电脑端和中转');
}

/** After how many days finished work is put away by itself; 0: never. */
export async function setAutoArchive(days: number) {
  const result = await requestJson<{ auto_archive?: number }>('/api/computer', {
    method: 'POST', body: JSON.stringify({ id: opId(), action: 'settings_change', name: 'auto_archive', value: String(days) }),
  });
  if (result.auto_archive !== days) throw new Error('设置未保存，请更新电脑端和中转');
}

export async function setToolMode(tool: string, value: ToolMode) {
  const result = await requestJson<{ tool_policy?: ToolPolicy }>('/api/computer', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'settings_change', name: `tool_${tool}`, value }),
  });
  if (result.tool_policy?.[tool]?.mode !== value) throw new Error('设置未保存，请更新电脑端和中转');
}

export async function fetchTeamModels(refresh = false, tool = ''): Promise<Record<string, ToolModelOption[]>> {
  const raw = await requestJson<any>('/api/work', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'team_models', ...(tool ? { tool } : {}), ...(refresh ? { refresh: true } : {}) }),
  });
  const out: Record<string, ToolModelOption[]> = {};
  const map = raw?.tools || raw?.models || raw || {};
  if (tool && !Array.isArray(map[tool])) throw new Error('请更新电脑端和中转后再读取模型');
  if (tool) out[tool] = [];
  for (const key of Object.keys(map)) {
    const val = map[key];
    const items = Array.isArray(val) ? val : Array.isArray(val?.models) ? val.models : [];
    if (items.length > 0) {
      out[key] = items.map((m: any) =>
        typeof m === 'string'
          ? { id: m, label: m }
          : {
              id: m.id || m.model || m.name || '',
              label: m.label || m.name || m.id || '',
              efforts: Array.isArray(m.efforts) ? m.efforts : undefined,
              defaultEffort: typeof m.default_effort === 'string' ? m.default_effort : undefined,
              isDefault: m.is_default === true,
            },
      );
    }
  }
  return out;
}

export async function gitStatus(dir: string, worktree = ''): Promise<GitStatusResponse> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_status', dir, ...(worktree ? { worktree } : {}) }),
  });
}

export async function gitFileDiff(
  dir: string,
  path: string,
  scope: DiffScope = 'working',
  worktree = '',
  base = '',
): Promise<GitFileDiffResponse> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({
      id: opId(),
      action: 'git_file_diff',
      dir,
      path,
      scope,
      ...(worktree ? { worktree } : {}),
      ...(base ? { base } : {}),
    }),
  });
}

/** Host-persisted review notes (`review.*` over WS RPC v2, with HTTP `/api/git` fallback). */
export async function reviewNotesList(project: string, worktree = '', filePath?: string): Promise<ReviewNote[]> {
  const params = { project, worktree };
  const filterByFile = (list: ReviewNote[]) => (filePath ? list.filter((n) => n.filePath === filePath) : list);
  const rpc = await getConsoleRpcHub(API_BASE).tryCall<{ notes?: ReviewNote[] }>('review.list', params, 10_000);
  if (rpc !== null) return filterByFile(Array.isArray(rpc.notes) ? rpc.notes : []);
  try {
    const res = await requestJson<{ notes?: ReviewNote[] }>('/api/git', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'review_notes_list', ...params }),
    });
    return filterByFile(Array.isArray(res.notes) ? res.notes : []);
  } catch {
    return [];
  }
}

export async function reviewNotesUpsert(note: ReviewNote): Promise<ReviewNote | null> {
  const rpc = await getConsoleRpcHub(API_BASE).tryCall<{ note?: ReviewNote }>('review.upsert', { note }, 10_000);
  if (rpc !== null) return rpc.note || null;
  try {
    const res = await requestJson<{ note?: ReviewNote }>('/api/git', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'review_note_upsert', note }),
    });
    return res.note || null;
  } catch {
    return null;
  }
}

export async function reviewNotesMarkSent(ids: string[]): Promise<number> {
  const params = { ids };
  const rpc = await getConsoleRpcHub(API_BASE).tryCall<{ updated?: number }>('review.markSent', params, 10_000);
  if (rpc !== null) return Number(rpc.updated) || 0;
  try {
    const res = await requestJson<{ updated?: number }>('/api/git', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'review_note_mark_sent', ...params }),
    });
    return Number(res.updated) || 0;
  } catch {
    return 0;
  }
}

export async function reviewNotesDelete(noteId: string): Promise<boolean> {
  const params = { ids: [noteId] };
  const rpc = await getConsoleRpcHub(API_BASE).tryCall<{ deleted?: number }>('review.delete', params, 10_000);
  if (rpc !== null) return Boolean(rpc.deleted);
  try {
    const res = await requestJson<{ deleted?: number }>('/api/git', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'review_note_delete', ...params }),
    });
    return Boolean(res.deleted);
  } catch {
    return false;
  }
}

/** Fast backend project fuzzy file search (`file_find`), returning `null` if the connected host does not support it. */
export async function findProjectFiles(dir: string, query: string, limit = 24): Promise<string[] | null> {
  try {
    const rpc = await getConsoleRpcHub(API_BASE).tryCall<{ files?: string[]; entries?: Array<{ path?: string; name?: string }> }>(
      'files.op',
      { id: opId(), action: 'file_find', dir, query, limit },
      8_000,
    );
    const res =
      rpc ??
      (await requestJson<{ files?: string[]; entries?: Array<{ path?: string; name?: string }> }>('/api/files', {
        method: 'POST',
        body: JSON.stringify({ id: opId(), action: 'file_find', dir, query, limit }),
      }));
    if (Array.isArray(res?.files)) return res.files.map(String);
    if (Array.isArray(res?.entries)) {
      return res.entries.map((e) => String(e?.path || e?.name || '')).filter(Boolean);
    }
    return null;
  } catch {
    return null;
  }
}

export async function fetchThreadHistoryWindow(
  terminalId: string,
  beforeSeq: number,
  limit = 60,
) {
  const res = await getConsoleRpcHub(API_BASE).tryCall<{
    items: ChatChunk[];
    has_more: boolean;
  }>('thread.history', { terminal: terminalId, limit, beforeSeq }, 12_000);
  if (!Array.isArray(res?.items)) throw new Error('暂时无法读取更早的对话记录');
  return res;
}

export async function gitCommit(dir: string, message: string, files?: string[], worktree = ''): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({
      id: opId(),
      action: 'git_commit',
      dir,
      message,
      ...(files && files.length ? { files } : {}),
      ...(worktree ? { worktree } : {}),
    }),
  });
}

export async function gitPush(dir: string, setUpstream = false, worktree = ''): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({
      id: opId(),
      action: 'git_push',
      dir,
      set_upstream: setUpstream,
      ...(worktree ? { worktree } : {}),
    }),
  });
}

export async function gitWorktreeApply(dir: string, worktree: string, removeAfter = false): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_worktree_apply', dir, worktree, remove_after: removeAfter }),
  });
}

export async function gitWorktreeRemove(dir: string, worktree: string): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_worktree_remove', dir, worktree }),
  });
}

export async function gitCheckpoint(dir: string, label = '', worktree = ''): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({
      id: opId(),
      action: 'git_checkpoint',
      dir,
      ...(label ? { label } : {}),
      ...(worktree ? { worktree } : {}),
    }),
  });
}

export async function gitBranches(dir: string, worktree = ''): Promise<{ current: string; branches: GitBranchEntry[] }> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_branches', dir, ...(worktree ? { worktree } : {}) }),
  });
}

export async function gitCheckout(dir: string, branch: string, create = false, worktree = ''): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({
      id: opId(),
      action: 'git_checkout',
      dir,
      branch,
      create,
      ...(worktree ? { worktree } : {}),
    }),
  });
}

export async function gitCheckpointsList(
  dir: string,
  worktree = '',
): Promise<{ checkpoints: GitCheckpointEntry[] }> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_checkpoints_list', dir, ...(worktree ? { worktree } : {}) }),
  });
}

export async function gitCheckpointRestore(dir: string, ref: string, worktree = ''): Promise<any> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'git_checkpoint_restore', dir, ref, ...(worktree ? { worktree } : {}) }),
  });
}

export async function fetchProjectScripts(
  dir: string,
  worktree = '',
): Promise<{ scripts: ProjectScriptEntry[] }> {
  return requestJson('/api/git', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'project_scripts', dir, ...(worktree ? { worktree } : {}) }),
  });
}

export function fileRequest(dir: string, action: string, path: string, offset = 0, extra = {}) {
  return requestJson<{ offset: number; data: string; size: number; modified: number; end: boolean }>('/api/files', {
    method: 'POST', body: JSON.stringify({ id: opId(), action, dir, path, offset, ...extra }),
  });
}

export async function downloadFile(dir: string, path: string, progress: (at: number, size: number) => void, signal: AbortSignal) {
  const parts: Blob[] = [];
  let at = 0;
  const first = await fileRequest(dir, 'file_read', path);
  if (first.size > 300 * 1024 * 1024) throw new Error('单个文件下载上限为 300 MB');
  for (;;) {
    const piece = at ? await fileRequest(dir, 'file_read', path, at) : first;
    if (signal.aborted) throw new Error('已取消下载');
    if (piece.offset !== at || piece.modified !== first.modified || piece.size !== first.size) throw new Error('文件已变化，请重新下载');
    const bytes = base64ToBytes(piece.data);
    parts.push(new Blob([new Uint8Array(bytes)]));
    at += bytes.length;
    progress(at, first.size);
    if (piece.end && at === first.size) break;
    if (piece.end || !bytes.length || at >= first.size) throw new Error('文件未完整下载，请重试');
  }
  const link = document.createElement('a');
  link.download = path.split('/').pop()!;
  link.href = URL.createObjectURL(new Blob(parts, { type: 'application/octet-stream' }));
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

export async function listFiles(dir: string, path = ''): Promise<{ path: string; entries: FileEntry[]; more?: boolean; manage: boolean; upload: boolean }> {
  const res = await requestJson<{ path?: string; entries?: any[]; more?: boolean; manage?: boolean; upload?: boolean }>('/api/files', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'file_list', dir, path }),
  });
  const entries: FileEntry[] = (res.entries || []).map((e) => ({
    name: String(e?.name || ''),
    dir: typeof e?.dir === 'boolean' ? e.dir : e?.kind === 'dir',
    size: typeof e?.size === 'number' ? e.size : undefined,
    modified: typeof e?.modified === 'number' ? e.modified : undefined,
    hidden: !!e?.hidden,
  }));
  return { path: res.path || path, entries, more: !!res.more, manage: !!res.manage, upload: res.upload !== false };
}

function base64ToBytes(b64: string): Uint8Array {
  const raw = atob(b64 || '');
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** Reads a project file chunk-by-chunk via /api/files file_read up to maxBytes (default 512 KB for text, 4 MB for images). */
export async function readFileBytes(
  dir: string,
  path: string,
  maxBytes = 512 * 1024,
  signal?: AbortSignal,
): Promise<{ bytes: Uint8Array; size: number; modified?: number; truncated: boolean }> {
  const chunks: Uint8Array[] = [];
  let offset = 0;
  let totalSize = 0;
  let modified: number | undefined;
  let truncated = false;

  for (;;) {
    const piece = await requestJson<{
      size?: number;
      modified?: number;
      offset?: number;
      data?: string;
      end?: boolean;
    }>('/api/files', {
      method: 'POST',
      signal,
      body: JSON.stringify({ id: opId(), action: 'file_read', dir, path, offset }),
    });
    if (piece.offset !== offset || (offset && (piece.size !== totalSize || piece.modified !== modified))) {
      throw new Error('文件内容已变化，请重新打开');
    }
    totalSize = typeof piece.size === 'number' ? piece.size : totalSize;
    modified = typeof piece.modified === 'number' ? piece.modified : modified;
    const part = base64ToBytes(piece.data || '');
    if (part.byteLength > 0) {
      const room = maxBytes - offset;
      if (part.byteLength >= room) {
        chunks.push(part.subarray(0, Math.max(0, room)));
        offset += Math.max(0, room);
        truncated = totalSize > maxBytes || !piece.end;
        break;
      }
      chunks.push(part);
      offset += part.byteLength;
    }
    if (piece.end && offset === totalSize) break;
    if (piece.end || part.byteLength === 0 || offset >= totalSize) throw new Error('文件未完整读取，请重试');
  }

  const merged = new Uint8Array(offset);
  let pos = 0;
  for (const c of chunks) {
    merged.set(c, pos);
    pos += c.byteLength;
  }
  return { bytes: merged, size: totalSize || offset, modified, truncated };
}

export function fileViewerUrl(dir: string, folderPath: string, fileName: string): string {
  const qs = new URLSearchParams({ dir });
  if (folderPath) qs.set('path', folderPath);
  if (fileName) qs.set('file', fileName);
  return `${API_BASE}/files/?${qs.toString()}`;
}

function bytesToBase64(bytes: Uint8Array): string {
  let bin = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    bin += String.fromCharCode(...bytes.subarray(i, i + step));
  }
  return btoa(bin);
}

declare global {
  interface Window {
    RemoteAttachmentNames: { name: RegExp; storedName(file: File, allowFiles: boolean): string; label(name: string): string };
  }
}

/** Uploads a chat attachment into .remote-ai/attachments/ using the existing chunked /api/files protocol. */
export async function uploadAttachment(dir: string, file: File, allowFiles: boolean): Promise<string> {
  const name = window.RemoteAttachmentNames.storedName(file, allowFiles);
  if (!name) throw new Error('此电脑仅支持 PNG、JPG、WebP 或 GIF 图片');
  if (file.size > 20 * 1024 * 1024) throw new Error('单个附件不能超过 20 MB');
  const relPath = `.remote-ai/attachments/${name}`;
  const upload = opId();
  const buf = new Uint8Array(await file.arrayBuffer());

  await requestJson('/api/files', {
    method: 'POST',
    body: JSON.stringify({ id: opId(), action: 'file_upload_start', dir, path: relPath, upload, size: buf.byteLength }),
  });
  const chunkSize = 512 * 1024;
  let offset = 0;
  try {
    while (offset < buf.byteLength) {
      const slice = buf.subarray(offset, Math.min(buf.byteLength, offset + chunkSize));
      await requestJson('/api/files', {
        method: 'POST',
        body: JSON.stringify({
          id: opId(),
          action: 'file_upload_chunk',
          dir,
          path: relPath,
          upload,
          offset,
          data: bytesToBase64(slice),
        }),
      });
      offset += slice.byteLength;
    }
    await requestJson('/api/files', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'file_upload_finish', dir, path: relPath, upload }),
    });
    return relPath;
  } catch (err) {
    requestJson('/api/files', {
      method: 'POST',
      body: JSON.stringify({ id: opId(), action: 'file_upload_cancel', dir, path: relPath, upload }),
    }).catch(() => {});
    throw err;
  }
}

export function terminalEmbedUrl(terminalId: string): string {
  return `${API_BASE}/terminal/?id=${encodeURIComponent(terminalId)}&embed=1`;
}

export function postDesktopMessage(msg: string): boolean {
  try {
    const fn = (window as any).chrome?.webview?.postMessage;
    if (typeof fn === 'function') {
      fn.call((window as any).chrome.webview, msg);
      return true;
    }
  } catch {
    // ignore
  }
  return false;
}
