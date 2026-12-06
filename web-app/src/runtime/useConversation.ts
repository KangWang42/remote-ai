import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { API_BASE, fetchTerminalChunks, fetchThreadHistoryWindow, readConversation } from './api';
import { ChatTimelineReducer, parseTranscriptMessages } from './chatParser';
import { getConsoleRpcHub } from './rpcTransport';
import { ThreadCache } from './threadCache';
import type { Thread } from './threads';
import type { ChatChunk, ChatMessageItem } from './types';
import { consoleStreamStore } from './uiPrimitives';

const cache = new ThreadCache(16);

/** Where a conversation's words are read from now: a chat's events, or the computer's record of it. */
export function sourceOf(t: Thread | null): string {
  if (!t) return '';
  if (t.runtime === 'chat' && t.terminal) return `chat:${t.terminal.id}`;
  if (t.runtime === 'screen') return '';
  return t.session ? `rec:${t.tool}:${t.session}` : '';
}

export interface Conversation {
  source: string;
  messages: ChatMessageItem[];
  phase: ChatTimelineReducer['phase'];
  asked: number;
  loading: boolean;
  /** True when the live thread has earlier chunks before the active tail window (detach gap). */
  hasOlderHistory: boolean;
  loadingOlder: boolean;
  loadOlderHistory: () => Promise<void>;
  /** Why it cannot be read, where it cannot. */
  problem: string;
  scroll: { top: number; stick: boolean };
  saveScroll: (top: number, stick: boolean) => void;
}

/**
 * The messages of a conversation, kept up to date:
 * - For live chat threads, uses multiplexed WS RPC v2 (`thread.subscribe`, 50ms coalesced pushes)
 *   with automatic transparent fallback to HTTP long-poll (`/api/terminal?wait=15`).
 * - Mirrors streaming tail updates into `consoleStreamStore` (Tier 3 leaf) and tracks detached history gaps.
 * - Keeps per-source state cached so switching threads renders immediately at the saved scroll position.
 */
export function useConversation(t: Thread | null): Conversation {
  const source = sourceOf(t);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState('');
  const [phase, setPhase] = useState<ChatTimelineReducer['phase']>(null);
  const [asked, setAsked] = useState(0);
  const [hasOlderHistory, setHasOlderHistory] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const oldestSeqRef = useRef(0);
  const afterRef = useRef(0);
  const applyRef = useRef<((reply: { chunks?: ChatChunk[]; after?: number; reset?: boolean; terminal?: any }) => boolean) | null>(null);
  const thread = useRef(t);
  thread.current = t;

  const mirrorTailToLeafStore = (src: string, list: ChatMessageItem[]) => {
    if (list.length === 0) return;
    const tail = list[list.length - 1];
    if (tail && (tail.role === 'assistant' || tail.role === 'thought')) {
      consoleStreamStore.setItemText(src, tail.id, tail.text);
    }
  };

  useEffect(() => {
    setProblem('');
    setAsked(0);
    setHasOlderHistory(false);
    setLoadingOlder(false);
    oldestSeqRef.current = 0;
    afterRef.current = 0;
    applyRef.current = null;
    setPhase(cache.get(source)?.reducer.phase || null);
    if (!source) {
      setMessages([]);
      setLoading(false);
      return;
    }
    const kept = cache.get(source);
    setMessages(kept?.messages || []);
    setLoading(!kept || kept.messages.length === 0);
    let alive = true;
    const stop = new AbortController();

    if (source.startsWith('chat:')) {
      const terminal = source.slice(5);
      const reducer = kept?.reducer || new ChatTimelineReducer();
      afterRef.current = kept?.after || 0;
      let deferred: ChatMessageItem[] | null = null;
      let unsubscribeRpc: (() => void) | null = null;
      const hub = getConsoleRpcHub(API_BASE);

      const applyReply = (reply: { chunks?: ChatChunk[]; after?: number; reset?: boolean; terminal?: any }) => {
        if (!alive) return false;
        const chunks = reply.chunks || [];
        if (chunks.length > 0 && oldestSeqRef.current === 0) {
          oldestSeqRef.current = chunks[0].seq;
        }
        const next = reply.reset
          ? reducer.reset(chunks)
          : chunks.length
            ? reducer.append(chunks)
            : reducer.snapshot();
        if (reply.reset) {
          afterRef.current = typeof reply.after === 'number' ? reply.after : chunks.length ? chunks[chunks.length - 1].seq : 0;
        } else if (typeof reply.after === 'number' && reply.after > afterRef.current) {
          afterRef.current = reply.after;
        }
        cache.upsert(source, { after: afterRef.current, reducer, messages: next });
        mirrorTailToLeafStore(source, next);
        const urgent =
          reply.reset ||
          reply.terminal?.state === 'closed' ||
          reducer.phase?.state === 'idle' ||
          reducer.phase?.state === 'confirm' ||
          reducer.phase?.state === 'ended' ||
          reducer.phase?.state === 'failed';
        if (document.hidden && !urgent) {
          deferred = next;
          setPhase(reducer.phase);
        } else {
          deferred = null;
          setPhase(reducer.phase);
          setMessages(next);
          setLoading(false);
        }
        return reply.terminal?.state === 'closed';
      };
      applyRef.current = applyReply;

      const flushVisible = () => {
        if (!alive) return;
        if (!document.hidden) {
          hub.kickReconnect();
          if (deferred) {
            const snap = deferred;
            deferred = null;
            setPhase(reducer.phase);
            setMessages(snap);
            setLoading(false);
          }
        }
      };
      const onOnline = () => {
        if (alive) hub.kickReconnect();
      };
      document.addEventListener('visibilitychange', flushVisible);
      window.addEventListener('focus', flushVisible);
      window.addEventListener('online', onOnline);

      (async () => {
        // Attempt multiplexed WS RPC v2 push stream first; fall back seamlessly to HTTP long-poll.
        const sub = await hub.subscribeThread(
          terminal,
          () => afterRef.current,
          (push) => {
            applyReply(push);
          },
        );
        if (!alive) {
          sub?.unsubscribe();
          return;
        }
        if (sub) {
          unsubscribeRpc = sub.unsubscribe;
          const closed = applyReply(sub.initial || {});
          if (oldestSeqRef.current > 1) {
            setHasOlderHistory(true);
          }
          if (closed) {
            sub.unsubscribe();
            unsubscribeRpc = null;
          }
          return;
        }

        // Fallback: HTTP long-poll compatible with v1 relays.
        while (alive) {
          try {
            const reply = await fetchTerminalChunks(terminal, afterRef.current, afterRef.current === 0 ? 0 : 15, stop.signal);
            if (!alive) return;
            const closed = applyReply(reply);
            if (closed) return;
          } catch (err: any) {
            if (!alive || err?.name === 'AbortError') return;
            setLoading(false);
            await new Promise((r) => window.setTimeout(r, 1500));
          }
        }
      })();

      return () => {
        alive = false;
        applyRef.current = null;
        stop.abort();
        unsubscribeRpc?.();
        document.removeEventListener('visibilitychange', flushVisible);
        window.removeEventListener('focus', flushVisible);
        window.removeEventListener('online', onOnline);
      };
    } else {
      const read = async () => {
        const now = thread.current;
        if (!now || !now.session) return;
        try {
          const reply = await readConversation(now.tool, now.session, now.project, now.folder);
          if (!alive) return;
          if (reply?.unsupported) {
            setProblem('这个工具的记录不能在这里阅读');
            setMessages([]);
          } else {
            const next = parseTranscriptMessages(reply);
            setAsked(Number(reply.asked) || 0);
            cache.upsert(source, { messages: next });
            setMessages(next);
          }
        } catch (err: any) {
          if (alive) setProblem(err?.message || '读不到这段对话');
        } finally {
          if (alive) setLoading(false);
        }
      };
      read();
      const timer = window.setInterval(read, 4000);
      return () => {
        alive = false;
        window.clearInterval(timer);
      };
    }
  }, [source]);

  // Self-healing catch-up watchdog: if overview long-poll reports a newer `terminal.seq`
  // (or terminal closed/idle mismatch) than the live WS stream has delivered, catch up over HTTP.
  const overviewSeq = t?.terminal?.seq || 0;
  const overviewState = t?.terminal?.state || '';
  const overviewPhase = t?.terminal?.phase || '';
  const targetSeqRef = useRef(0);
  const catchupTimerRef = useRef<number | null>(null);
  const catchupAbortRef = useRef<AbortController | null>(null);
  targetSeqRef.current = overviewSeq;

  useEffect(() => {
    return () => {
      if (catchupTimerRef.current !== null) {
        window.clearTimeout(catchupTimerRef.current);
        catchupTimerRef.current = null;
      }
      catchupAbortRef.current?.abort();
      catchupAbortRef.current = null;
    };
  }, [source]);

  useEffect(() => {
    if (!source.startsWith('chat:') || !overviewSeq) return;
    const behind = overviewSeq > afterRef.current;
    const phaseDrift = (overviewPhase === 'idle' || overviewState === 'closed') && phase?.state === 'busy';
    if (!behind && !phaseDrift) return;
    if (catchupTimerRef.current !== null) return;
    const terminal = source.slice(5);
    const runSource = source;
    catchupTimerRef.current = window.setTimeout(async () => {
      catchupTimerRef.current = null;
      if (!applyRef.current) return;
      const targetSeq = targetSeqRef.current;
      if (targetSeq <= afterRef.current && !phaseDrift) return;
      const hub = getConsoleRpcHub(API_BASE);
      hub.kickReconnect();
      const abort = new AbortController();
      catchupAbortRef.current = abort;
      try {
        let rounds = 0;
        while (!abort.signal.aborted && rounds < 20) {
          rounds += 1;
          const prevAfter = afterRef.current;
          const reply = await fetchTerminalChunks(terminal, prevAfter, 0, abort.signal);
          if (abort.signal.aborted || !applyRef.current || sourceOf(thread.current) !== runSource) return;
          const closed = applyRef.current(reply);
          if (closed || afterRef.current >= targetSeqRef.current || afterRef.current <= prevAfter) return;
        }
      } catch {
        // Ignore transient HTTP catch-up errors; next overview tick or WS reconnect retries.
      } finally {
        if (catchupAbortRef.current === abort) catchupAbortRef.current = null;
      }
    }, 1200);
  }, [source, overviewSeq, overviewState, overviewPhase, phase?.state]);

  const loadOlderHistory = useCallback(async () => {
    if (!source.startsWith('chat:') || loadingOlder || oldestSeqRef.current <= 1) return;
    setLoadingOlder(true);
    try {
      const terminal = source.slice(5);
      const page = await fetchThreadHistoryWindow(terminal, 60, oldestSeqRef.current);
      if (!page || page.chunks.length === 0) {
        setHasOlderHistory(false);
        return;
      }
      oldestSeqRef.current = page.oldestSeq || Math.min(oldestSeqRef.current, page.chunks[0].seq);
      setHasOlderHistory(page.hasMoreBefore);
      const olderReducer = new ChatTimelineReducer();
      const olderItems = olderReducer.reset(page.chunks);
      if (olderItems.length > 0) {
        setMessages((prev) => {
          const seenIds = new Set(prev.map((m) => m.id));
          const uniqueOlder = olderItems.filter((m) => !seenIds.has(m.id));
          return uniqueOlder.length ? [...uniqueOlder, ...prev] : prev;
        });
      }
    } finally {
      setLoadingOlder(false);
    }
  }, [source, loadingOlder]);

  const kept = cache.get(source);
  return {
    source,
    messages,
    phase,
    asked,
    loading,
    hasOlderHistory,
    loadingOlder,
    loadOlderHistory,
    problem,
    scroll: { top: kept?.scrollTop || 0, stick: kept?.stickBottom ?? true },
    saveScroll: (top, stick) => cache.saveScroll(source, top, stick),
  };
}
