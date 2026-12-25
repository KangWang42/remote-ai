import { useEffect, useRef, useState } from 'preact/hooks';
import { API_BASE, fetchTerminalChunks, fetchThreadHistoryWindow, readConversation } from './api';
import { ChatTimelineReducer, parseTranscriptMessages } from './chatParser';
import { chatOutbox } from './chatOutbox';
import { getConsoleRpcHub } from './rpcTransport';
import { ThreadCache } from './threadCache';
import type { Thread } from './threads';
import type { ChatChunk, ChatMessageItem } from './types';
import { consoleStreamStore } from './uiPrimitives';

const cache = new ThreadCache(16, (evictedKey) => {
  consoleStreamStore.clearThread(evictedKey);
});

interface ChatReply {
  chunks?: ChatChunk[];
  after?: number;
  first_seq?: number;
  reset?: boolean;
  terminal?: { state?: string };
}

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
  const olderRef = useRef<(() => Promise<void>) | null>(null);
  const afterRef = useRef(0);
  const applyRef = useRef<((reply: ChatReply) => boolean) | null>(null);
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
      setHasOlderHistory(!!reducer.historyCursor);
      let deferred: ChatMessageItem[] | null = null;
      let coalesceTimer: number | null = null;
      let lastPaintedLen = kept?.messages.length || 0;
      let historyRequest = 0;
      let readingHistory = false;
      let unsubscribeRpc: (() => void) | null = null;
      let wakeHttpRetry: (() => void) | null = null;
      const hub = getConsoleRpcHub(API_BASE);

      const flushPendingPaint = () => {
        if (coalesceTimer !== null) {
          window.clearTimeout(coalesceTimer);
          coalesceTimer = null;
        }
        if (!alive || !deferred) return;
        const snap = deferred;
        deferred = null;
        lastPaintedLen = snap.length;
        setPhase(reducer.phase);
        setMessages(snap);
        setLoading(false);
      };

      const applyReply = (reply: ChatReply, forceImmediate = false) => {
        if (!alive) return false;
        const chunks = reply.chunks || [];
        if (reply.reset) {
          historyRequest++;
          readingHistory = false;
          setLoadingOlder(false);
          setProblem('');
        }
        const next = reply.reset
          ? reducer.reset(chunks, !!reply.first_seq && chunks[0]?.seq > reply.first_seq)
          : reducer.append(chunks, reply.first_seq);
        if (reply.reset) {
          afterRef.current = typeof reply.after === 'number' ? reply.after : chunks.length ? chunks[chunks.length - 1].seq : 0;
        } else if (typeof reply.after === 'number' && reply.after > afterRef.current) {
          afterRef.current = reply.after;
        }
        cache.upsert(source, { after: afterRef.current, reducer, messages: next });
        if (reducer.phase) chatOutbox.observe(terminal, reducer.phase.state, afterRef.current);
        setHasOlderHistory(!!reducer.historyCursor);
        mirrorTailToLeafStore(source, next);
        const tail = next[next.length - 1];
        const urgent =
          forceImmediate ||
          reply.reset ||
          lastPaintedLen === 0 ||
          next.length !== lastPaintedLen ||
          tail?.role === 'user' ||
          tail?.role === 'ask' ||
          tail?.role === 'error' ||
          reply.terminal?.state === 'closed' ||
          reducer.phase?.state === 'idle' ||
          reducer.phase?.state === 'confirm' ||
          reducer.phase?.state === 'ended' ||
          reducer.phase?.state === 'failed';
        if (document.hidden && !urgent) {
          deferred = next;
          setPhase(reducer.phase);
        } else if (urgent) {
          if (coalesceTimer !== null) {
            window.clearTimeout(coalesceTimer);
            coalesceTimer = null;
          }
          deferred = null;
          lastPaintedLen = next.length;
          setPhase(reducer.phase);
          setMessages(next);
          setLoading(false);
        } else {
          deferred = next;
          if (coalesceTimer === null) {
            coalesceTimer = window.setTimeout(flushPendingPaint, 32);
          }
        }
        return reply.terminal?.state === 'closed';
      };
      applyRef.current = applyReply;
      olderRef.current = async () => {
        if (!alive || readingHistory || !reducer.historyCursor) return;
        const request = ++historyRequest;
        readingHistory = true;
        setLoadingOlder(true);
        setProblem('');
        try {
          const page = await fetchThreadHistoryWindow(terminal, reducer.historyCursor);
          if (!alive || request !== historyRequest) return;
          reducer.prepend(page.items, page.has_more);
          applyReply({}, true);
        } catch (err: any) {
          if (alive && request === historyRequest) setProblem(err?.message || '读取更早的记录失败，请重试');
        } finally {
          if (alive && request === historyRequest) {
            readingHistory = false;
            setLoadingOlder(false);
          }
        }
      };

      const flushVisible = () => {
        if (!alive) return;
        if (!document.hidden) {
          hub.kickReconnect();
          if (wakeHttpRetry) {
            const fn = wakeHttpRetry;
            wakeHttpRetry = null;
            fn();
          }
          if (deferred) {
            const snap = deferred;
            deferred = null;
            lastPaintedLen = snap.length;
            setPhase(reducer.phase);
            setMessages(snap);
            setLoading(false);
          }
        }
      };
      const onOnline = () => {
        if (!alive) return;
        hub.kickReconnect();
        if (wakeHttpRetry) {
          const fn = wakeHttpRetry;
          wakeHttpRetry = null;
          fn();
        }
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
          if (closed) {
            sub.unsubscribe();
            unsubscribeRpc = null;
          }
          return;
        }

        // Fallback: HTTP long-poll compatible with v1 relays, with exponential backoff and instant online wakeup.
        let httpFailStep = 0;
        while (alive) {
          try {
            const reply = await fetchTerminalChunks(terminal, afterRef.current, afterRef.current === 0 ? 0 : 15, stop.signal);
            if (!alive) return;
            httpFailStep = 0;
            const closed = applyReply(reply);
            if (closed) return;
          } catch (err: any) {
            if (!alive || err?.name === 'AbortError') return;
            setLoading(false);
            const delay = Math.min(10000, 1500 * Math.pow(2, httpFailStep));
            httpFailStep = Math.min(httpFailStep + 1, 3);
            await new Promise<void>((resolve) => {
              const tmr = window.setTimeout(() => {
                if (wakeHttpRetry === wakeNow) wakeHttpRetry = null;
                resolve();
              }, delay);
              const wakeNow = () => {
                window.clearTimeout(tmr);
                resolve();
              };
              wakeHttpRetry = wakeNow;
            });
          }
        }
      })();

      return () => {
        alive = false;
        wakeHttpRetry?.();
        wakeHttpRetry = null;
        if (coalesceTimer !== null) {
          window.clearTimeout(coalesceTimer);
          coalesceTimer = null;
        }
        applyRef.current = null;
        olderRef.current = null;
        stop.abort();
        unsubscribeRpc?.();
        document.removeEventListener('visibilitychange', flushVisible);
        window.removeEventListener('focus', flushVisible);
        window.removeEventListener('online', onOnline);
      };
    } else {
      let reading = false;
      let stamp = '';
      const read = async () => {
        const now = thread.current;
        if (reading || document.hidden || !now?.session) return;
        reading = true;
        try {
          const reply = await readConversation(now.tool, now.session, now.project, now.folder, stamp, stop.signal);
          if (!alive) return;
          if (reply?.unsupported) {
            stamp = '';
            cache.delete(source);
            setProblem('这个工具的记录不能在这里阅读');
            setAsked(0);
            setMessages([]);
            return;
          }
          setProblem('');
          // A conditional read carries the current status but omits the unchanged transcript and turn time.
          if (reply?.same) return;
          stamp = typeof reply?.stamp === 'string' ? reply.stamp : '';
          const next = parseTranscriptMessages(reply);
          setAsked(Number(reply.asked) || 0);
          cache.upsert(source, { messages: next });
          setMessages(next);
        } catch (err: any) {
          if (alive) setProblem(err?.message || '读不到这段对话');
        } finally {
          reading = false;
          if (alive) setLoading(false);
        }
      };
      const isLiveElsewhere = t?.runtime === 'elsewhere';
      read();
      document.addEventListener('visibilitychange', read);
      const timer = isLiveElsewhere ? window.setInterval(read, 4000) : null;
      return () => {
        alive = false;
        stop.abort();
        document.removeEventListener('visibilitychange', read);
        if (timer !== null) window.clearInterval(timer);
      };
    }
  }, [source, t?.runtime === 'elsewhere']);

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

  const kept = cache.get(source);
  return {
    source,
    messages,
    phase,
    asked,
    loading,
    hasOlderHistory,
    loadingOlder,
    loadOlderHistory: async () => { await olderRef.current?.(); },
    problem,
    scroll: { top: kept?.scrollTop || 0, stick: kept?.stickBottom ?? true },
    saveScroll: (top, stick) => cache.saveScroll(source, top, stick),
  };
}
