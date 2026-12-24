import { RpcClientV2, SidebarFeedClient } from '@remote-ai/client-runtime';
import type { RpcPushFrame, SidebarFeedPage } from '@remote-ai/contracts';

function resolveWsRpcUrl(apiBase: string): string {
  const base = apiBase || window.location.origin;
  const url = new URL('/api/rpc/ws', base.endsWith('/') ? base : `${base}/`);
  // Preserve public relay /c/<space>/ prefix when API_BASE includes a path prefix.
  if (apiBase) {
    try {
      const parsed = new URL(apiBase);
      const prefix = parsed.pathname.replace(/\/$/, '');
      url.pathname = `${prefix}/api/rpc/ws`;
    } catch {
      // keep root path
    }
  }
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}

/**
 * Multi-instance console transport hub wrapping `RpcClientV2` + `SidebarFeedClient`
 * with automatic graceful fallback to HTTP v1 when connected to a legacy relay.
 */
export class ConsoleRpcHub {
  readonly wsUrl: string;
  readonly rpc: RpcClientV2;
  readonly sidebarFeed = new SidebarFeedClient();
  private disabledUntil = 0;
  private fallbackCount = 0;
  private lastFallbackAt = 0;

  constructor(apiBase: string) {
    this.wsUrl = resolveWsRpcUrl(apiBase);
    this.rpc = new RpcClientV2(this.wsUrl);
  }

  get canTryRpc(): boolean {
    return Date.now() >= this.disabledUntil && this.rpc.isAvailable;
  }

  getDiagnostics(): {
    mode: 'ws-rpc-v2' | 'http-fallback';
    rpcAvailable: boolean;
    cooldownRemainingMs: number;
    fallbackCount: number;
    lastFallbackAt: number;
  } {
    const rem = Math.max(0, this.disabledUntil - Date.now());
    return {
      mode: this.canTryRpc ? 'ws-rpc-v2' : 'http-fallback',
      rpcAvailable: this.rpc.isAvailable,
      cooldownRemainingMs: rem,
      fallbackCount: this.fallbackCount,
      lastFallbackAt: this.lastFallbackAt,
    };
  }

  markFallbackCooldown(ms = 30_000): void {
    this.disabledUntil = Date.now() + ms;
    this.fallbackCount += 1;
    this.lastFallbackAt = Date.now();
  }

  async tryCall<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 28_000): Promise<T | null> {
    if (!this.canTryRpc) return null;
    try {
      return await this.rpc.call<T>(method, params, timeoutMs);
    } catch (err: any) {
      const msg = String(err?.message || '');
      // Connection / upgrade failures trigger temporary HTTP v1 fallback; domain errors propagate.
      if (
        msg.includes('WebSocket') ||
        msg.includes('WS RPC') ||
        msg.includes('RPC client closed') ||
        msg.includes('未连接')
      ) {
        this.markFallbackCooldown(20_000);
        return null;
      }
      throw err;
    }
  }

  async subscribeThread(
    terminalId: string,
    afterOrGetter: number | (() => number),
    onPush: (payload: { chunks?: Array<{ seq: number; data: string }>; after?: number; reset?: boolean; terminal?: any }) => void,
  ): Promise<{ initial: any; unsubscribe: () => void } | null> {
    if (!this.canTryRpc) return null;
    const subId = `th:${terminalId}:${Date.now().toString(36)}`;
    const getAfter = typeof afterOrGetter === 'function' ? afterOrGetter : () => afterOrGetter;
    try {
      const sub = await this.rpc.subscribe<{ sub: string; initial?: any }>(
        subId,
        'thread.subscribe',
        { terminal: terminalId, after: getAfter(), recentTurns: true },
        (frame: RpcPushFrame) => {
          if ((frame.event === 'thread.update' || frame.event === 'thread.chunks') && frame.data && typeof frame.data === 'object') {
            onPush(frame.data as any);
          }
        },
        {
          getParams: () => ({ terminal: terminalId, after: getAfter(), recentTurns: true }),
          onResubscribed: (res) => {
            const payload = res?.initial ?? res;
            if (payload && typeof payload === 'object') {
              onPush(payload as any);
            }
          },
        },
      );
      return { initial: sub.initial?.initial ?? sub.initial, unsubscribe: sub.unsubscribe };
    } catch {
      this.markFallbackCooldown(15_000);
      return null;
    }
  }

  kickReconnect(): void {
    this.disabledUntil = 0;
    this.rpc.resetAvailability();
    this.rpc.kickReconnect();
  }

  async subscribeCommandOutput(
    terminalId: string,
    itemId: string,
    onUpdate: (frame: { mode: 'append' | 'replace'; text: string; bytes: number; truncated?: boolean; complete?: boolean }) => void,
  ): Promise<{ initial: any; unsubscribe: () => void } | null> {
    if (!this.canTryRpc) return null;
    const subId = `cmd:${terminalId}:${itemId}:${Date.now().toString(36)}`;
    try {
      return await this.rpc.subscribe<any>(
        subId,
        'commandOutput.subscribe',
        { terminal: terminalId, itemId },
        (frame: RpcPushFrame) => {
          if ((frame.event === 'commandOutput.frame' || frame.event === 'commandOutput.data') && frame.data && typeof frame.data === 'object') {
            const d = frame.data as Record<string, unknown>;
            const kind = String(d.kind || d.mode || 'append');
            const text = typeof d.data === 'string' ? d.data : typeof d.text === 'string' ? d.text : '';
            onUpdate({
              mode: kind === 'replace' ? 'replace' : 'append',
              text,
              bytes: Number(d.totalBytes ?? d.bytes ?? text.length),
              truncated: Boolean(d.truncated),
              complete: kind === 'settled' || kind === 'error' || Boolean(d.complete),
            });
          }
        },
      );
    } catch {
      return null;
    }
  }

  async subscribeSidebar(onCommit: () => void): Promise<(() => void) | null> {
    if (!this.canTryRpc) return null;
    const subId = `sb:${Date.now().toString(36)}`;
    try {
      const sub = await this.rpc.subscribe<SidebarFeedPage>(
        subId,
        'sidebar.subscribe',
        { sinceRev: this.sidebarFeed.cursor.revision },
        (frame: RpcPushFrame) => {
          if (frame.event === 'sidebar.page' && frame.data) {
            if (this.sidebarFeed.ingestPage(frame.data as SidebarFeedPage)) {
              onCommit();
            }
          }
        },
      );
      if (sub.initial && this.sidebarFeed.ingestPage(sub.initial)) {
        onCommit();
      }
      return sub.unsubscribe;
    } catch {
      return null;
    }
  }

  close(): void {
    this.rpc.close();
  }
}

const hubsByBase = new Map<string, ConsoleRpcHub>();

export function getConsoleRpcHub(apiBase: string): ConsoleRpcHub {
  const key = apiBase || '';
  let hub = hubsByBase.get(key);
  if (!hub) {
    hub = new ConsoleRpcHub(key);
    hubsByBase.set(key, hub);
  }
  return hub;
}
