import {
  WireFrameAssembler,
  splitWireFrame,
  type RpcPushFrame,
  type RpcResponseFrame,
} from '../../contracts/src/rpc.ts';

export interface RpcWebSocketLike {
  readonly readyState: number;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  onclose: ((ev: unknown) => void) | null;
}

export interface RpcClientOptions {
  /** Interval for application-level ping keepalive while active subscriptions exist (ms). */
  heartbeatIntervalMs?: number;
  /** Initial backoff delay before automatically reconnecting a dropped socket (ms). */
  reconnectBaseMs?: number;
  /** Maximum backoff delay between reconnect attempts (ms). */
  reconnectMaxMs?: number;
  /** Timeout for active ping liveness probe triggered by `kickReconnect()` on an open socket (ms). */
  livenessProbeMs?: number;
}

export interface SubscribeOptions<T = unknown> {
  /** Supplies fresh subscription params (e.g. latest `after` cursor) on automatic re-subscribe. */
  getParams?: () => Record<string, unknown>;
  /** Receives the server's `res.result` when the subscription is automatically restored on reconnect. */
  onResubscribed?: (initial: T) => void;
}

type PendingReq = {
  resolve: (val: unknown) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
};

type SubRecord = {
  method: string;
  params: Record<string, unknown>;
  onPush: (frame: RpcPushFrame) => void;
  getParams?: () => Record<string, unknown>;
  onResubscribed?: (initial: unknown) => void;
  active: boolean;
};

/**
 * Single multiplexed WebSocket RPC v2 transport (`/api/rpc/ws`):
 * - Concurrent in-flight RPCs with per-call timeout & cancel
 * - 48 KiB surrogate-safe frame split/reassembly + virtual Pong keep-alive
 * - Application-level heartbeat + dead-socket detection
 * - Automatic exponential-backoff reconnect with fresh cursor re-subscription & initial replay
 */
export class RpcClientV2 {
  private readonly wsUrl: string;
  private readonly createSocket: (url: string) => RpcWebSocketLike;
  private readonly heartbeatIntervalMs: number;
  private readonly reconnectBaseMs: number;
  private readonly reconnectMaxMs: number;
  private readonly livenessProbeMs: number;
  private ws: RpcWebSocketLike | null = null;
  private connectPromise: Promise<void> | null = null;
  private assembler = new WireFrameAssembler();
  private pending = new Map<string, PendingReq>();
  private subs = new Map<string, SubRecord>();
  private disconnectListeners = new Set<() => void>();
  private reqSeq = 0;
  private closed = false;
  private available = true;
  private hasConnectedOnce = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempt = 0;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private livenessTimer: ReturnType<typeof setTimeout> | null = null;
  private lastActivityMs = 0;
  private activitySeq = 0;

  constructor(
    wsUrl: string,
    createSocket?: (url: string) => RpcWebSocketLike,
    options?: RpcClientOptions,
  ) {
    this.wsUrl = wsUrl;
    this.createSocket =
      createSocket || ((url) => new WebSocket(url) as unknown as RpcWebSocketLike);
    this.heartbeatIntervalMs = Math.max(100, options?.heartbeatIntervalMs ?? 20_000);
    this.reconnectBaseMs = Math.max(20, options?.reconnectBaseMs ?? 500);
    this.reconnectMaxMs = Math.max(this.reconnectBaseMs, options?.reconnectMaxMs ?? 10_000);
    this.livenessProbeMs = Math.max(20, options?.livenessProbeMs ?? 1500);
  }

  get isAvailable(): boolean {
    return this.available && !this.closed;
  }

  get isOpen(): boolean {
    return Boolean(this.ws && this.ws.readyState === 1);
  }

  onDisconnect(listener: () => void): () => void {
    this.disconnectListeners.add(listener);
    return () => {
      this.disconnectListeners.delete(listener);
    };
  }

  /** Allows re-probing WS RPC after a transient cold-start outage (e.g. network returned online). */
  resetAvailability(): void {
    if (this.closed) return;
    this.available = true;
    this.reconnectAttempt = 0;
  }

  /** Prompts immediate reconnect if the socket is down, or probes an open socket to quickly evict half-open zombies. */
  kickReconnect(): void {
    if (this.closed) return;
    this.available = true;
    if (this.subs.size === 0) return;
    if (this.isOpen) {
      if (this.livenessTimer !== null) return;
      const sock = this.ws;
      const seqBefore = this.activitySeq;
      try {
        this.sendRaw({ t: 'ping', ts: Date.now() });
      } catch {
        try { sock?.close(4001, 'liveness_probe_send_failed'); } catch { /* ignore */ }
        return;
      }
      this.livenessTimer = setTimeout(() => {
        this.livenessTimer = null;
        if (!this.closed && this.ws === sock && this.activitySeq === seqBefore) {
          try { sock?.close(4001, 'liveness_probe_timeout'); } catch { /* ignore */ }
        }
      }, this.livenessProbeMs);
      return;
    }
    if (this.connectPromise) return;
    this.clearReconnectTimer();
    this.reconnectAttempt = 0;
    this.ensureConnected().catch(() => {
      this.scheduleReconnect();
    });
  }

  async ensureConnected(): Promise<void> {
    if (this.closed) throw new Error('RPC client closed');
    if (this.isOpen) return;
    if (this.connectPromise) return this.connectPromise;
    this.connectPromise = new Promise<void>((resolve, reject) => {
      let settled = false;
      const ws = this.createSocket(this.wsUrl);
      this.ws = ws;
      const timeout = setTimeout(() => {
        if (settled) return;
        settled = true;
        if (!this.hasConnectedOnce) this.available = false;
        try { ws.close(); } catch { /* ignore */ }
        reject(new Error('WS RPC connect timeout'));
      }, 6000);

      ws.onopen = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        this.connectPromise = null;
        this.available = true;
        this.hasConnectedOnce = true;
        this.reconnectAttempt = 0;
        this.clearReconnectTimer();
        this.assembler.reset();
        this.lastActivityMs = Date.now();
        this.syncHeartbeat();
        resolve();
        // Re-subscribe already-active durable streams on replacement sockets and replay their `initial` catch-up.
        for (const [subId, rec] of this.subs) {
          if (!rec.active) continue;
          const freshParams = rec.getParams ? rec.getParams() : rec.params;
          this.call(rec.method, { ...freshParams, sub: subId }, 15000)
            .then((res) => {
              if (this.subs.get(subId) === rec) {
                rec.onResubscribed?.(res);
              }
            })
            .catch(() => {});
        }
      };

      ws.onmessage = (ev) => {
        if (typeof ev.data !== 'string') return;
        this.lastActivityMs = Date.now();
        this.activitySeq += 1;
        this.clearLivenessTimer();
        try {
          const { complete, needVirtualPong } = this.assembler.feed(ev.data);
          if (needVirtualPong) {
            this.sendRaw({ t: 'pong', ts: Date.now(), virtual: true });
            return;
          }
          if (complete === null) return;
          const msg = JSON.parse(complete) as RpcResponseFrame | RpcPushFrame | { t: string; ts?: number };
          if (msg.t === 'ping') {
            this.sendRaw({ t: 'pong', ts: (msg as { ts?: number }).ts || Date.now() });
          } else if (msg.t === 'pong') {
            // Keepalive acknowledged (`lastActivityMs` updated above).
          } else if (msg.t === 'res') {
            const res = msg as RpcResponseFrame;
            const waiter = this.pending.get(res.id);
            if (!waiter) return;
            this.pending.delete(res.id);
            clearTimeout(waiter.timer);
            if (res.ok) waiter.resolve(res.result);
            else waiter.reject(new Error(res.error?.message || 'RPC 请求失败'));
          } else if (msg.t === 'push') {
            const push = msg as RpcPushFrame;
            const sub = this.subs.get(push.sub);
            if (sub) sub.onPush(push);
          }
        } catch {
          // Ignore malformed frame; connection errors trigger onclose.
        }
      };

      ws.onerror = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timeout);
          if (!this.hasConnectedOnce) this.available = false;
          reject(new Error('WS RPC connection failed'));
        }
      };

      ws.onclose = () => {
        clearTimeout(timeout);
        if (this.ws === ws) this.ws = null;
        this.connectPromise = null;
        this.stopHeartbeat();
        this.clearLivenessTimer();
        for (const [id, waiter] of this.pending) {
          clearTimeout(waiter.timer);
          waiter.reject(new Error('WebSocket 连接已断开'));
          this.pending.delete(id);
        }
        if (!settled) {
          settled = true;
          reject(new Error('WebSocket closed before open'));
        }
        for (const listener of this.disconnectListeners) {
          try { listener(); } catch { /* ignore */ }
        }
        if (!this.closed && this.hasConnectedOnce && this.subs.size > 0) {
          this.scheduleReconnect();
        }
      };
    }).finally(() => {
      if (!this.isOpen) this.connectPromise = null;
    });
    return this.connectPromise;
  }

  async call<T = unknown>(method: string, params: Record<string, unknown> = {}, timeoutMs = 28000): Promise<T> {
    await this.ensureConnected();
    const id = `r${++this.reqSeq}-${Date.now().toString(36)}`;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        try {
          if (this.isOpen) this.sendRaw({ t: 'cancel', id });
        } catch { /* ignore */ }
        reject(new Error(`RPC ${method} 超时`));
      }, timeoutMs);
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      try {
        this.sendRaw({ t: 'req', id, method, params });
      } catch (err) {
        this.pending.delete(id);
        clearTimeout(timer);
        reject(err instanceof Error ? err : new Error(String(err)));
      }
    });
  }

  async subscribe<T = unknown>(
    subId: string,
    method: string,
    params: Record<string, unknown>,
    onPush: (frame: RpcPushFrame) => void,
    options?: SubscribeOptions<T>,
  ): Promise<{ initial: T; unsubscribe: () => void }> {
    const rec: SubRecord = {
      method,
      params,
      onPush,
      getParams: options?.getParams,
      onResubscribed: options?.onResubscribed as ((initial: unknown) => void) | undefined,
      active: false,
    };
    this.subs.set(subId, rec);
    try {
      const initialParams = rec.getParams ? rec.getParams() : params;
      const res = await this.call<T>(method, { ...initialParams, sub: subId });
      rec.active = true;
      this.syncHeartbeat();
      return {
        initial: res,
        unsubscribe: () => {
          this.subs.delete(subId);
          this.syncHeartbeat();
          if (this.subs.size === 0) this.clearReconnectTimer();
          if (this.isOpen) {
            try { this.sendRaw({ t: 'cancel', sub: subId }); } catch { /* ignore */ }
          }
        },
      };
    } catch (err) {
      this.subs.delete(subId);
      this.syncHeartbeat();
      throw err;
    }
  }

  async probe(timeoutMs = 2500): Promise<boolean> {
    if (!this.isOpen) return false;
    try {
      await this.call('sidebar.read', { sinceRev: 0, maxBytes: 16384 }, timeoutMs);
      return true;
    } catch {
      return false;
    }
  }

  close(): void {
    this.closed = true;
    this.clearReconnectTimer();
    this.clearLivenessTimer();
    this.stopHeartbeat();
    this.subs.clear();
    this.disconnectListeners.clear();
    try { this.ws?.close(1000, 'client_close'); } catch { /* ignore */ }
    this.ws = null;
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private clearLivenessTimer(): void {
    if (this.livenessTimer !== null) {
      clearTimeout(this.livenessTimer);
      this.livenessTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.closed || this.isOpen || this.connectPromise || this.reconnectTimer !== null || this.subs.size === 0) {
      return;
    }
    const delay = Math.min(this.reconnectMaxMs, this.reconnectBaseMs * Math.pow(2, this.reconnectAttempt));
    this.reconnectAttempt = Math.min(this.reconnectAttempt + 1, 6);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.closed || this.isOpen || this.subs.size === 0) return;
      this.ensureConnected().catch(() => {
        this.scheduleReconnect();
      });
    }, delay);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private syncHeartbeat(): void {
    if (this.closed || !this.isOpen || this.subs.size === 0) {
      this.stopHeartbeat();
      return;
    }
    if (this.heartbeatTimer !== null) return;
    this.heartbeatTimer = setInterval(() => {
      if (this.closed || !this.isOpen || this.subs.size === 0) {
        this.stopHeartbeat();
        return;
      }
      const idleMs = Date.now() - this.lastActivityMs;
      if (idleMs > this.heartbeatIntervalMs * 2 + 5000) {
        // Half-open or frozen WebSocket: close to trigger immediate reconnect + catch-up.
        const stale = this.ws;
        try { stale?.close(4000, 'heartbeat_timeout'); } catch { /* ignore */ }
        return;
      }
      try {
        this.sendRaw({ t: 'ping', ts: Date.now() });
      } catch {
        // send failure triggers close/reconnect
      }
    }, this.heartbeatIntervalMs);
  }

  private sendRaw(frame: Record<string, unknown>): void {
    if (!this.ws || this.ws.readyState !== 1) throw new Error('WebSocket 未连接');
    const serialized = JSON.stringify(frame);
    for (const part of splitWireFrame(serialized)) {
      this.ws.send(part);
    }
  }
}
