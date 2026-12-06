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

type PendingReq = {
  resolve: (val: unknown) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
};

type SubRecord = {
  method: string;
  params: Record<string, unknown>;
  onPush: (frame: RpcPushFrame) => void;
};

/**
 * Single multiplexed WebSocket RPC v2 transport (`/api/rpc/ws`):
 * - Concurrent in-flight RPCs with per-call timeout & cancel
 * - 48 KiB surrogate-safe frame split/reassembly + virtual Pong keep-alive
 * - Automatic durable re-subscription when the socket reconnects
 */
export class RpcClientV2 {
  private readonly wsUrl: string;
  private readonly createSocket: (url: string) => RpcWebSocketLike;
  private ws: RpcWebSocketLike | null = null;
  private connectPromise: Promise<void> | null = null;
  private assembler = new WireFrameAssembler();
  private pending = new Map<string, PendingReq>();
  private subs = new Map<string, SubRecord>();
  private reqSeq = 0;
  private closed = false;
  private available = true;

  constructor(wsUrl: string, createSocket?: (url: string) => RpcWebSocketLike) {
    this.wsUrl = wsUrl;
    this.createSocket =
      createSocket || ((url) => new WebSocket(url) as unknown as RpcWebSocketLike);
  }

  get isAvailable(): boolean {
    return this.available && !this.closed;
  }

  get isOpen(): boolean {
    return Boolean(this.ws && this.ws.readyState === 1);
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
        this.available = false;
        try { ws.close(); } catch { /* ignore */ }
        reject(new Error('WS RPC connect timeout'));
      }, 6000);

      ws.onopen = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        this.available = true;
        this.assembler.reset();
        resolve();
        // Re-subscribe durable streams on replacement sockets.
        for (const [subId, rec] of this.subs) {
          this.call(rec.method, { ...rec.params, sub: subId }, 15000).catch(() => {});
        }
      };

      ws.onmessage = (ev) => {
        if (typeof ev.data !== 'string') return;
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
          this.available = false;
          reject(new Error('WS RPC connection failed'));
        }
      };

      ws.onclose = () => {
        clearTimeout(timeout);
        if (this.ws === ws) this.ws = null;
        this.connectPromise = null;
        for (const [id, waiter] of this.pending) {
          clearTimeout(waiter.timer);
          waiter.reject(new Error('WebSocket 连接已断开'));
          this.pending.delete(id);
        }
        if (!settled) {
          settled = true;
          reject(new Error('WebSocket closed before open'));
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
        this.sendRaw({ t: 'cancel', id });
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
  ): Promise<{ initial: T; unsubscribe: () => void }> {
    this.subs.set(subId, { method, params, onPush });
    try {
      const res = await this.call<T>(method, { ...params, sub: subId });
      return {
        initial: res,
        unsubscribe: () => {
          this.subs.delete(subId);
          if (this.isOpen) this.sendRaw({ t: 'cancel', sub: subId });
        },
      };
    } catch (err) {
      this.subs.delete(subId);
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
    this.subs.clear();
    try { this.ws?.close(1000, 'client_close'); } catch { /* ignore */ }
    this.ws = null;
  }

  private sendRaw(frame: Record<string, unknown>): void {
    if (!this.ws || this.ws.readyState !== 1) throw new Error('WebSocket 未连接');
    const serialized = JSON.stringify(frame);
    for (const part of splitWireFrame(serialized)) {
      this.ws.send(part);
    }
  }
}
