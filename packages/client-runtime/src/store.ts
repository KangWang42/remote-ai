/**
 * Three-tier streaming isolation store (T3 Code ChatView -> ThreadTimeline -> AssistantTimelineRow):
 * - Tier 1 (`shell`): structural thread list / layout changes only — zero updates on streaming tokens.
 * - Tier 2 (`structure`): message list shape, tool states, approvals — zero updates on streaming text deltas.
 * - Tier 3 (`itemText`): per-item text leaf subscription — only the single active streaming bubble re-renders!
 */

export class ThreeTierStreamStore {
  private readonly maxItems: number;
  private shellVersion = 0;
  private shellListeners = new Set<() => void>();
  private structureVersions = new Map<string, number>();
  private structureListeners = new Map<string, Set<() => void>>();
  private itemTexts = new Map<string, string>();
  private itemListeners = new Map<string, Set<() => void>>();

  constructor(maxItems = 64) {
    this.maxItems = Math.max(8, maxItems);
  }

  get itemCount(): number {
    return this.itemTexts.size;
  }

  private itemKey(threadId: string, itemId: string): string {
    return `${threadId}\u0000${itemId}`;
  }

  getShellVersion = (): number => this.shellVersion;

  subscribeShell = (fn: () => void): (() => void) => {
    this.shellListeners.add(fn);
    return () => { this.shellListeners.delete(fn); };
  };

  notifyShellChanged(): void {
    this.shellVersion += 1;
    for (const fn of this.shellListeners) fn();
  }

  getStructureVersion(threadId: string): number {
    return this.structureVersions.get(threadId) || 0;
  }

  subscribeStructure(threadId: string, fn: () => void): () => void {
    let set = this.structureListeners.get(threadId);
    if (!set) {
      set = new Set();
      this.structureListeners.set(threadId, set);
    }
    set.add(fn);
    return () => {
      set!.delete(fn);
      if (set!.size === 0) this.structureListeners.delete(threadId);
    };
  }

  notifyStructureChanged(threadId: string): void {
    this.structureVersions.set(threadId, (this.structureVersions.get(threadId) || 0) + 1);
    const set = this.structureListeners.get(threadId);
    if (set) for (const fn of set) fn();
  }

  getItemText(threadId: string, itemId: string): string {
    return this.itemTexts.get(this.itemKey(threadId, itemId)) || '';
  }

  subscribeItemText(threadId: string, itemId: string, fn: () => void): () => void {
    const key = this.itemKey(threadId, itemId);
    let set = this.itemListeners.get(key);
    if (!set) {
      set = new Set();
      this.itemListeners.set(key, set);
    }
    set.add(fn);
    return () => {
      set!.delete(fn);
      if (set!.size === 0) this.itemListeners.delete(key);
    };
  }

  /** Appends or replaces streaming text ONLY waking that single leaf item (Tier 1 & Tier 2 stay completely quiet). */
  setItemText(threadId: string, itemId: string, text: string): void {
    const key = this.itemKey(threadId, itemId);
    if (this.itemTexts.get(key) === text) return;
    if (this.itemTexts.has(key)) this.itemTexts.delete(key);
    this.itemTexts.set(key, text);
    if (this.itemTexts.size > this.maxItems) {
      for (const candidate of this.itemTexts.keys()) {
        if (this.itemTexts.size <= this.maxItems) break;
        if (candidate === key || this.itemListeners.has(candidate)) continue;
        this.itemTexts.delete(candidate);
      }
    }
    const set = this.itemListeners.get(key);
    if (set) for (const fn of set) fn();
  }

  appendItemText(threadId: string, itemId: string, delta: string): void {
    if (!delta) return;
    const key = this.itemKey(threadId, itemId);
    this.setItemText(threadId, itemId, (this.itemTexts.get(key) || '') + delta);
  }

  clearThread(threadId: string): void {
    const prefix = `${threadId}\u0000`;
    for (const key of Array.from(this.itemTexts.keys())) {
      if (key.startsWith(prefix)) this.itemTexts.delete(key);
    }
    this.structureVersions.delete(threadId);
  }
}
