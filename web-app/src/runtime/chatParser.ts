import type { ChatChunk, ChatMessageItem, TaskCard } from './types';

const MAX_TOOL_OUTPUT_CHARS = 32 * 1024;
const TOOL_HEAD_CHARS = 16 * 1024;
const TOOL_TAIL_CHARS = 14 * 1024;

function boundToolOutput(prev: string, added: string): string {
  if (!added) return prev;
  const combined = prev ? prev + added : added;
  if (combined.length <= MAX_TOOL_OUTPUT_CHARS) return combined;
  return `${combined.slice(0, TOOL_HEAD_CHARS)}\n\n…（中间的输出过长，没有显示）…\n\n${combined.slice(-TOOL_TAIL_CHARS)}`;
}

const DECIDED: Record<string, string> = { allow: '已允许', always: '已总是允许', deny: '已拒绝', gone: '已不再等待' };
const HANDOVER_SEP = '\n\n【现在的要求】\n';

/** What Remote AI brought back from the tasks a conversation gave out: shown folded, not as the user's words. */
export const RELAYED = /^【子任务(结果|提问)】/;

function stripHandoverAsk(text: string): string {
  if (!text.startsWith('【对话交接】')) return text;
  const at = text.indexOf(HANDOVER_SEP);
  return at >= 0 ? text.slice(at + HANDOVER_SEP.length) : text;
}

/**
 * Folds a chat's events (docs/PROTOCOL.md, "Chats": one JSON object a line, `t` naming the kind) into the
 * conversation's items, as they come. Items that do not change keep their identity, so the timeline only
 * draws again what changed: what is being written at the end.
 */
export class ChatTimelineReducer {
  phase: { state: string; at: number; workingMode?: string } | null = null;
  private turnStarted = 0;
  private blankTurn = false;
  private items: ChatMessageItem[] = [];
  private index = new Map<string, number>();
  /** A task's card (by its event id) and the item it is shown as. */
  private cards = new Map<string, string>();
  private lastSeq = 0;
  private detached: ChatChunk[] | null = null;
  private rest = '';
  private cache: ChatMessageItem[] = [];
  private dirty = false;

  reset(chunks: ChatChunk[] = [], hasOlder = false): ChatMessageItem[] {
    this.phase = null;
    this.turnStarted = 0;
    this.blankTurn = false;
    this.items = [];
    this.index.clear();
    this.cards.clear();
    this.lastSeq = 0;
    this.detached = hasOlder ? [] : null;
    this.rest = '';
    this.cache = [];
    this.dirty = false;
    return this.append(chunks);
  }

  append(chunks: ChatChunk[], firstSeq?: number): ChatMessageItem[] {
    // A high sequence number alone can just mean the relay evicted older data.
    if (firstSeq && this.historyCursor && firstSeq >= this.historyCursor) this.detached = null;
    for (const chunk of chunks || []) {
      if (chunk.seq <= this.lastSeq) continue;
      this.detached?.push(chunk);
      this.lastSeq = chunk.seq;
      const lines = (this.rest + (chunk.data || '')).split('\n');
      this.rest = lines.pop() || '';
      lines.forEach((line, i) => this.line(line, `${chunk.seq}:${i}`));
    }
    return this.snapshot();
  }

  get historyCursor(): number {
    return this.detached?.[0]?.seq || 0;
  }

  /** A JSON line, a tool step or a permission decision can cross a page boundary.
   * Replay the joined stream only when paging, and release raw chunks once it is complete. */
  prepend(chunks: ChatChunk[], hasMore: boolean): ChatMessageItem[] {
    if (!this.detached) return this.snapshot();
    const before = this.historyCursor;
    const older = chunks.filter((c) => c.seq < before);
    if (older.length) this.reset(older.concat(this.detached), hasMore);
    else if (!hasMore) this.detached = null;
    return this.snapshot();
  }

  snapshot(): ChatMessageItem[] {
    if (this.dirty) {
      this.cache = this.items.slice();
      this.dirty = false;
    }
    return this.cache;
  }

  private line(raw: string, key: string) {
    const text = raw.trim();
    if (!text) return;
    try {
      this.event(JSON.parse(text), key);
    } catch {
      // not an event: nothing to show
    }
  }

  private add(item: ChatMessageItem) {
    this.index.set(item.id, this.items.length);
    this.items.push(item);
    this.dirty = true;
  }

  private change(id: string, patch: (item: ChatMessageItem) => Partial<ChatMessageItem>): boolean {
    const at = this.index.get(id);
    if (at === undefined) return false;
    const item = this.items[at];
    this.items[at] = { ...item, ...patch(item) };
    this.dirty = true;
    return true;
  }

  private event(ev: any, key: string) {
    if (!ev || typeof ev !== 'object') return;
    const id = String(ev.id || key);
    switch (ev.t) {
      case 'state': {
        const state = String(ev.state), at = Number(ev.at) || 0;
        const workingMode = state === 'busy' && typeof ev.working_mode === 'string' && ev.working_mode ? ev.working_mode : undefined;
        if (state === 'busy' && !this.turnStarted) this.turnStarted = at;
        if (state === 'idle' || state === 'ended') this.turnStarted = 0;
        const since = workingMode === 'compacting' ? at : this.turnStarted || at;
        this.phase = { state, at: since, ...(workingMode ? { workingMode } : {}) };
        return;
      }
      case 'history':
        for (const m of parseTranscriptMessages(ev)) this.add({ ...m, id: `h:${key}:${m.id}` });
        return;
      case 'item': {
        const kind = String(ev.kind || '');
        if (kind === 'user') {
          // Queued turns can run back to back without an intervening idle state.
          if (this.phase?.state === 'busy' && !this.turnStarted && ev.at) {
            this.turnStarted = Number(ev.at);
            this.phase = { state: 'busy', at: this.turnStarted };
          }
          const text = stripHandoverAsk(String(ev.text || ''));
          // (a turn begun with nothing to say, which up to v2.12.0 a follow-up could be: not shown, nor its end)
          this.blankTurn = !text.trim();
          if (this.blankTurn) return;
          this.add({
            id,
            role: RELAYED.test(text) ? 'relayed' : 'user',
            op: ev.op,
            ops: Array.isArray(ev.ops) ? ev.ops.map(String) : undefined,
            text,
            at: ev.at,
          });
        }
        else if (kind === 'text') this.add({ id, role: 'assistant', text: String(ev.text || ''), at: ev.at });
        else if (kind === 'thought') this.add({ id, role: 'thought', text: String(ev.text || ''), at: ev.at });
        else if (kind === 'step') {
          const name = String(ev.name || '');
          const delegate = /^(?:.*remote_ai_{1,2})?delegate_task$/i.test(name);
          const title = delegate ? '派出子任务' : String(name || ev.text || '操作');
          let description = ev.description;
          if (/^(bash|powershell|pwsh)$/i.test(name) && !description && ev.detail) {
            try { description = JSON.parse(ev.detail).description; } catch { /* plain command */ }
            // Claude's Brief is "Bash：description" or a possibly truncated prefix of the command.
            const brief = String(ev.text || '').match(/^(?:Bash|PowerShell|pwsh)[：:]\s*(.+)$/i)?.[1];
            if (!description && brief && !String(ev.detail).trim().startsWith(brief.trim())) description = brief;
          }
          this.add({ id, role: 'tool', title, description: typeof description === 'string' ? description : undefined,
            text: String(ev.detail || ev.command || ev.text || ''), status: 'running', output: '', at: ev.at });
        }
        else if (kind === 'note') this.add({ id, role: 'note', text: String(ev.text || ''), at: ev.at });
        return;
      }
      case 'more':
        if (!this.change(id, (it) => ({ text: it.text + String(ev.text || '') })))
          this.add({ id, role: 'assistant', text: String(ev.text || '') });
        return;
      case 'set':
        if (!this.change(id, () => ({ text: String(ev.text || '') }))) this.add({ id, role: 'assistant', text: String(ev.text || '') });
        return;
      case 'out':
        if (!this.change(id, (it) => ({ output: boundToolOutput(it.output || '', String(ev.text || '')) })))
          this.add({ id, role: 'tool', title: '操作', text: '', status: 'running', output: String(ev.text || '') });
        return;
      case 'done':
        this.change(id, (it) => ({
          status: ev.ok === false ? 'error' : 'done',
          output: ev.result && !it.output ? boundToolOutput('', String(ev.result)) : it.output,
        }));
        return;
      case 'ask':
        this.add({
          id,
          role: 'ask',
          askId: String(ev.id || ''),
          title: String(ev.title || '需要确认'),
          text: String(ev.text || ''),
          risk: ev.risk === 'high' ? 'high' : undefined,
          riskReason: typeof ev.risk_reason === 'string' && ev.risk_reason ? ev.risk_reason : undefined,
          command: typeof ev.command === 'string' && ev.command ? ev.command : undefined,
          preview: typeof ev.preview === 'string' && ev.preview ? ev.preview : undefined,
          options: Array.isArray(ev.options) ? ev.options.map((o: any) => ({ id: String(o?.id || ''), label: String(o?.label || '') })) : [],
          at: ev.at,
        });
        return;
      case 'answered':
        this.change(id, (it) => ({ role: 'note', text: `${it.title || '确认'}：${DECIDED[String(ev.decision || 'gone')] || '已回答'}` }));
        return;
      case 'turn':
        this.turnStarted = 0;
        if (this.blankTurn) { this.blankTurn = false; return; }
        if (ev.end === 'failed')
          this.add({
            id: key,
            role: 'error',
            text: String(ev.error || '这一轮出错了'),
            detail: typeof ev.error_detail === 'string' && ev.error_detail ? ev.error_detail : undefined,
            failureKind: typeof ev.failure_kind === 'string' && ev.failure_kind ? ev.failure_kind : undefined,
            at: ev.at,
          });
        else if (ev.end === 'stopped') this.add({ id: key, role: 'note', text: '已停止', at: ev.at });
        return;
      case 'note':
        this.add({ id: key, role: 'note', text: String(ev.text || ''), at: ev.at });
        return;
      case 'task': {
        // one card per task, brought up to date in place; it takes the place of the step that gave the task out
        const card = ev as TaskCard, placed = this.cards.get(id);
        if (placed !== undefined) { this.change(placed, () => ({ task: card })); return; }
        const step = card.kind !== 'consult' && [...this.items].reverse().find((it) => it.role === 'tool' && /^(派给 |派出子任务)/.test(it.title || ''));
        if (step) {
          this.cards.set(id, step.id);
          this.change(step.id, () => ({ role: 'task', task: card }));
        } else {
          this.cards.set(id, id);
          this.add({ id, role: 'task', text: '', task: card, at: ev.started });
        }
        return;
      }
    }
  }
}

/** The messages `/api/conversation` reads from a saved record (and a chat's `history`): `role`, `text`, `detail`, `result`. */
export function parseTranscriptMessages(reply: any): ChatMessageItem[] {
  const raw = (Array.isArray(reply?.messages) ? reply.messages : []).filter((m: any) => String(m.role || '').toLowerCase() !== 'user' || String(m.text || '').trim());
  return raw.map((m: any, i: number): ChatMessageItem => {
    const role = String(m.role || '').toLowerCase();
    const id = String(m.id || `m${i}`);
    const at = typeof m.at === 'number' ? m.at : undefined;
    if (role === 'switch')
      return { id, role: 'switch', tool: String(m.tool || ''), text: String(m.text || ''), at };
    if (role === 'tool')
      return { id, role: 'tool', title: String(m.text || '操作'), text: String(m.detail || ''), output: m.result ? boundToolOutput('', String(m.result)) : '', status: 'done', at };
    if (role === 'thought')
      return { id, role: 'thought', text: String(m.text || ''), at };
    if (role === 'note' || role === 'error')
      return { id, role, text: String(m.text || ''), at };
    const text = String(m.text || '');
    if (role === 'user' && RELAYED.test(text)) return { id, role: 'relayed', text, at };
    return { id, role: role === 'user' ? 'user' : 'assistant', text: role === 'user' ? stripHandoverAsk(text) : text, at };
  });
}
