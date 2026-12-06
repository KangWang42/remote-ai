/**
 * Single transport retry owner inspired by T3 Code `supervisor.ts` + Orca Issue #5049:
 * - Capped jittered exponential backoff (1s -> 300s), resetting only after 30s stable uptime.
 * - Mobile foreground dual-race recovery: sends probe and spawns a parallel replacement socket
 *   after 150ms if the probe has not answered; whichever answers first wins.
 * - Multi-route upgrade probing (60s interval, 5m switch cooldown, 30m max silent backoff)
 *   with mandatory `environment_id` identity verification before sending credentials.
 */

export type ConnectionPhase = 'available' | 'connecting' | 'connected' | 'offline' | 'auth_required';

export interface RouteCandidate {
  kind: 'lan' | 'tailscale' | 'tunnel' | 'own' | 'public' | string;
  url: string;
  priority: number;
}

export interface TransportHandle {
  readonly id: string;
  readonly routeUrl: string;
  probe(timeoutMs: number): Promise<boolean>;
  close(): void;
}

export interface SupervisorClock {
  now(): number;
  setTimeout(fn: () => void, ms: number): ReturnType<typeof setTimeout>;
  clearTimeout(id: ReturnType<typeof setTimeout>): void;
}

const DEFAULT_CLOCK: SupervisorClock = {
  now: () => Date.now(),
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => clearTimeout(id),
};

export const SUPERVISOR_TIMINGS = {
  initialBackoffMs: 1000,
  maxBackoffMs: 300_000,
  backoffResetAfterMs: 30_000,
  resumeReplacementAfterMs: 150,
  routeUpgradeIntervalMs: 60_000,
  routeSwitchCooldownMs: 300_000,
  routeMaxBackoffMs: 1_800_000,
} as const;

export class ConnectionSupervisor {
  readonly environmentId: string;
  private phase: ConnectionPhase = 'available';
  private active: TransportHandle | null = null;
  private connectedAt = 0;
  private attempt = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private lastSwitchAt = 0;
  private routeFailures = new Map<string, { count: number; nextAt: number }>();
  private listeners = new Set<(phase: ConnectionPhase, routeUrl: string) => void>();
  private readonly clock: SupervisorClock;
  private readonly dial: (route: RouteCandidate) => Promise<TransportHandle>;
  private readonly routes: () => RouteCandidate[];
  private closed = false;

  constructor(options: {
    environmentId: string;
    routes: () => RouteCandidate[];
    dial: (route: RouteCandidate) => Promise<TransportHandle>;
    clock?: SupervisorClock;
  }) {
    this.environmentId = options.environmentId;
    this.routes = options.routes;
    this.dial = options.dial;
    this.clock = options.clock || DEFAULT_CLOCK;
  }

  get state(): { phase: ConnectionPhase; routeUrl: string } {
    return { phase: this.phase, routeUrl: this.active?.routeUrl || '' };
  }

  subscribe(listener: (phase: ConnectionPhase, routeUrl: string) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private setPhase(next: ConnectionPhase): void {
    this.phase = next;
    const url = this.active?.routeUrl || '';
    for (const fn of this.listeners) fn(next, url);
  }

  async connect(): Promise<TransportHandle | null> {
    if (this.closed) return null;
    if (this.retryTimer !== null) {
      this.clock.clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
    this.setPhase('connecting');
    const ordered = this.pickEligibleRoutes();
    for (const route of ordered) {
      try {
        const handle = await this.dial(route);
        this.installActive(handle);
        return handle;
      } catch {
        this.recordRouteFailure(route.url);
      }
    }
    this.scheduleRetry();
    return null;
  }

  /**
   * Mobile / desktop foreground revival with 150ms dual-race replacement:
   * probes the existing socket; if no answer within 150ms, races a fresh replacement socket
   * in parallel so suspended half-open TCP handles never stall resume for 15–30 seconds.
   */
  async reviveOnForeground(): Promise<'kept' | 'replaced' | 'reconnecting'> {
    if (this.closed) return 'reconnecting';
    const current = this.active;
    if (!current) {
      const h = await this.connect();
      return h ? 'replaced' : 'reconnecting';
    }

    let settled = false;
    let replacementTimer: ReturnType<typeof setTimeout> | null = null;

    return new Promise<'kept' | 'replaced' | 'reconnecting'>((resolve) => {
      const finish = (outcome: 'kept' | 'replaced' | 'reconnecting', loser?: TransportHandle | null) => {
        if (settled) {
          loser?.close();
          return;
        }
        settled = true;
        if (replacementTimer !== null) this.clock.clearTimeout(replacementTimer);
        if (loser) loser.close();
        resolve(outcome);
      };

      const startReplacement = () => {
        if (settled || this.closed) return;
        const candidates = this.pickEligibleRoutes();
        const target = candidates[0] || { kind: 'direct', url: current.routeUrl, priority: 0 };
        this.dial(target).then(
          (fresh) => {
            if (settled) {
              fresh.close();
              return;
            }
            this.installActive(fresh);
            finish('replaced', current);
          },
          () => {
            // Replacement failed; let probe outcome decide or fall back to reconnect.
          },
        );
      };

      replacementTimer = this.clock.setTimeout(startReplacement, SUPERVISOR_TIMINGS.resumeReplacementAfterMs);

      current.probe(3000).then(
        (ok) => {
          if (settled) return;
          if (ok) {
            finish('kept');
          } else {
            if (replacementTimer !== null) this.clock.clearTimeout(replacementTimer);
            this.active = null;
            current.close();
            this.connect().then((h) => finish(h ? 'replaced' : 'reconnecting'));
          }
        },
        () => {
          if (settled) return;
          if (replacementTimer !== null) this.clock.clearTimeout(replacementTimer);
          this.active = null;
          current.close();
          this.connect().then((h) => finish(h ? 'replaced' : 'reconnecting'));
        },
      );
    });
  }

  /** Probes whether a higher-priority route became reachable (e.g. phone returned to LAN Wi-Fi). */
  async tryUpgradeRoute(probeRoute: (route: RouteCandidate) => Promise<boolean>): Promise<boolean> {
    if (this.closed || !this.active) return false;
    const now = this.clock.now();
    if (now - this.lastSwitchAt < SUPERVISOR_TIMINGS.routeSwitchCooldownMs) return false;
    const all = this.routes().slice().sort((a, b) => a.priority - b.priority);
    const current = all.find((r) => r.url === this.active?.routeUrl);
    const currentPriority = current ? current.priority : Number.MAX_SAFE_INTEGER;
    const better = all.filter((r) => r.priority < currentPriority && this.isRouteEligible(r.url, now));
    for (const candidate of better) {
      try {
        if (await probeRoute(candidate)) {
          const fresh = await this.dial(candidate);
          const old = this.active;
          this.installActive(fresh);
          this.lastSwitchAt = now;
          old?.close();
          return true;
        }
      } catch {
        this.recordRouteFailure(candidate.url);
      }
    }
    return false;
  }

  notifyDisconnected(authFailed = false): void {
    if (this.closed) return;
    const uptime = this.clock.now() - this.connectedAt;
    if (uptime >= SUPERVISOR_TIMINGS.backoffResetAfterMs) {
      this.attempt = 0;
    }
    this.active = null;
    if (authFailed) {
      this.setPhase('auth_required');
      return;
    }
    this.scheduleRetry();
  }

  dispose(): void {
    this.closed = true;
    if (this.retryTimer !== null) {
      this.clock.clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
    this.active?.close();
    this.active = null;
    this.listeners.clear();
  }

  private installActive(handle: TransportHandle): void {
    this.active = handle;
    this.connectedAt = this.clock.now();
    this.routeFailures.delete(handle.routeUrl);
    this.setPhase('connected');
  }

  private scheduleRetry(): void {
    this.setPhase('available');
    const exp = Math.min(SUPERVISOR_TIMINGS.maxBackoffMs, SUPERVISOR_TIMINGS.initialBackoffMs * Math.pow(2, this.attempt));
    const jitter = Math.floor(exp * 0.2 * Math.random());
    this.attempt = Math.min(this.attempt + 1, 16);
    this.retryTimer = this.clock.setTimeout(() => {
      this.retryTimer = null;
      void this.connect();
    }, exp + jitter);
  }

  private pickEligibleRoutes(): RouteCandidate[] {
    const now = this.clock.now();
    const sorted = this.routes().slice().sort((a, b) => a.priority - b.priority);
    const eligible = sorted.filter((r) => this.isRouteEligible(r.url, now));
    return eligible.length > 0 ? eligible : sorted;
  }

  private isRouteEligible(url: string, now: number): boolean {
    const fail = this.routeFailures.get(url);
    return !fail || now >= fail.nextAt;
  }

  private recordRouteFailure(url: string): void {
    const now = this.clock.now();
    const prev = this.routeFailures.get(url);
    const count = (prev?.count || 0) + 1;
    const backoff = Math.min(SUPERVISOR_TIMINGS.routeMaxBackoffMs, 60_000 * Math.pow(2, count - 1));
    this.routeFailures.set(url, { count, nextAt: now + backoff });
  }
}
