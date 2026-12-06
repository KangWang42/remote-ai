import type { SidebarDomainPatch, SidebarFeedDomain, SidebarFeedPage } from '../../contracts/src/rpc.ts';

export type SidebarDomainsState = Record<SidebarFeedDomain, Record<string, unknown>>;

const EMPTY_DOMAINS: SidebarDomainsState = {
  host: {},
  routes: {},
  projects: {},
  terminals: {},
  sessions: {},
  activity: {},
  review: {},
  teams: {},
  quotas: {},
  automations: {},
};

function stableJson(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(stableJson).join(',') + ']';
  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + stableJson(obj[k])).join(',') + '}';
}

/**
 * Multi-instance atomic installer for Orca-style 10-domain paginated SidebarFeed.
 * Buffers multi-page batches until `pageToken === null`, then installs atomically
 * while strictly preserving object references for unchanged entries.
 */
export class SidebarFeedClient {
  private generation = '';
  private revision = 0;
  private domains: SidebarDomainsState = { ...EMPTY_DOMAINS };
  private jsonCache: Record<string, Record<string, string>> = {};
  private pendingBatch: SidebarFeedPage[] = [];
  private listeners = new Set<() => void>();

  get cursor(): { generation: string; revision: number } {
    return { generation: this.generation, revision: this.revision };
  }

  get state(): SidebarDomainsState {
    return this.domains;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /**
   * Feeds one page from `sidebar.read` / `sidebar.subscribe`.
   * Returns `true` when the full batch completed (`pageToken === null`) and committed atomically.
   */
  ingestPage(page: SidebarFeedPage): boolean {
    if (this.pendingBatch.length > 0 && this.pendingBatch[0].generation !== page.generation) {
      this.pendingBatch = [];
    }
    this.pendingBatch.push(page);
    if (page.pageToken !== null) return false;

    const batch = this.pendingBatch;
    this.pendingBatch = [];
    const last = batch[batch.length - 1];
    if (last.generation === this.generation && last.revision < this.revision) {
      return false;
    }

    const isSnapshot = batch[0].kind === 'snapshot';
    const nextDomains: SidebarDomainsState = isSnapshot
      ? {
          host: {},
          routes: {},
          projects: {},
          terminals: {},
          sessions: {},
          activity: {},
          review: {},
          teams: {},
          quotas: {},
          automations: {},
        }
      : { ...this.domains };
    const nextCache: Record<string, Record<string, string>> = isSnapshot ? {} : { ...this.jsonCache };
    let anyChanged = isSnapshot || last.generation !== this.generation;

    for (const p of batch) {
      for (const patch of p.patches) {
        if (this.applyPatch(patch, nextDomains, nextCache)) {
          anyChanged = true;
        }
      }
    }

    this.generation = last.generation;
    this.revision = last.revision;
    if (anyChanged) {
      this.domains = nextDomains;
      this.jsonCache = nextCache;
      for (const listener of this.listeners) listener();
    }
    return true;
  }

  private applyPatch(
    patch: SidebarDomainPatch,
    nextDomains: SidebarDomainsState,
    nextCache: Record<string, Record<string, string>>,
  ): boolean {
    const dom = patch.domain;
    const prevMap = this.domains[dom] || {};
    const prevJson = this.jsonCache[dom] || {};
    const outMap: Record<string, unknown> = patch.replace ? {} : { ...(nextDomains[dom] || {}) };
    const outJson: Record<string, string> = patch.replace ? {} : { ...(nextCache[dom] || {}) };
    let changed = Boolean(patch.replace);

    const source = patch.replace || patch.upsert;
    if (source) {
      for (const [key, val] of Object.entries(source)) {
        const serialized = stableJson(val);
        // Preserve previous object identity when canonical JSON is identical.
        if (prevJson[key] === serialized && Object.prototype.hasOwnProperty.call(prevMap, key)) {
          outMap[key] = prevMap[key];
          outJson[key] = serialized;
        } else {
          outMap[key] = val;
          outJson[key] = serialized;
          changed = true;
        }
      }
    }
    if (patch.remove) {
      for (const key of patch.remove) {
        if (Object.prototype.hasOwnProperty.call(outMap, key)) {
          delete outMap[key];
          delete outJson[key];
          changed = true;
        }
      }
    }
    if (changed) {
      nextDomains[dom] = outMap;
      nextCache[dom] = outJson;
    }
    return changed;
  }
}
