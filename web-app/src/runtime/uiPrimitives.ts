import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import {
  CrossTabDraftStore,
  MultiHostRegistry,
  ThreeTierStreamStore,
  WorkingExitGraceTracker,
} from '@remote-ai/client-runtime';
import type { SwapSafetyReport } from '@remote-ai/contracts';

/**
 * Stable callback identity across renders (Orca `useStableCallback` pattern) so memoized
 * child rows and effects never tear down when parent closures refresh.
 */
export function useStableCallback<T extends (...args: any[]) => any>(fn: T): T {
  const ref = useRef(fn);
  ref.current = fn;
  return useCallback(((...args: any[]) => ref.current(...args)) as T, []);
}

/**
 * Single shared IntersectionObserver tracking element visibility so offscreen pulsing dots
 * and spinners pause CSS animations automatically (Orca `useVisibleAnimation` pattern).
 */
class SharedVisibilityObserver {
  private io: IntersectionObserver | null = null;
  private callbacks = new WeakMap<Element, (visible: boolean) => void>();

  observe(el: Element, cb: (visible: boolean) => void): () => void {
    if (typeof IntersectionObserver === 'undefined') {
      cb(true);
      return () => {};
    }
    if (!this.io) {
      this.io = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            const fn = this.callbacks.get(entry.target);
            if (fn) fn(entry.isIntersecting);
          }
        },
        { rootMargin: '64px' },
      );
    }
    this.callbacks.set(el, cb);
    this.io.observe(el);
    return () => {
      this.callbacks.delete(el);
      this.io?.unobserve(el);
    };
  }
}

const sharedVisibility = new SharedVisibilityObserver();

export function useVisibleAnimation(ref: { current: HTMLElement | null }, initialVisible = true): boolean {
  const [visible, setVisible] = useState(initialVisible);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    return sharedVisibility.observe(el, setVisible);
  }, [ref.current]);
  return visible;
}

/**
 * Freezes visible list order while the pointer hovers or presses inside the list so
 * live status updates never yank a row out from under the user's cursor (Orca pattern).
 * New items append cleanly at the end; deleted items disappear immediately.
 */
export function useOrderHeldWhileEngaged<T>(
  items: readonly T[],
  getKey: (item: T) => string,
  engaged: boolean,
): T[] {
  const heldOrderRef = useRef<string[] | null>(null);

  if (!engaged) {
    heldOrderRef.current = null;
    return items as T[];
  }

  const byKey = new Map<string, T>();
  for (const item of items) byKey.set(getKey(item), item);

  if (!heldOrderRef.current) {
    heldOrderRef.current = items.map(getKey);
    return items as T[];
  }

  const out: T[] = [];
  const seen = new Set<string>();
  for (const key of heldOrderRef.current) {
    const found = byKey.get(key);
    if (found) {
      out.push(found);
      seen.add(key);
    }
  }
  for (const item of items) {
    const key = getKey(item);
    if (!seen.has(key)) {
      out.push(item);
      heldOrderRef.current.push(key);
    }
  }
  return out;
}

/**
 * 1500ms typing guard preventing newly arrived approval/question cards from stealing
 * Enter or 1-9 shortcut keys while the user is actively typing in the composer.
 */
export class ComposerTypingGuard {
  private lastTypedAt = 0;

  markTyped(now = Date.now()): void {
    this.lastTypedAt = now;
  }

  isRecentlyTyping(windowMs = 1500, now = Date.now()): boolean {
    return now - this.lastTypedAt < windowMs;
  }
}

/**
 * Strips Trojan-Source bidi override and zero-width characters from pasted prompt text.
 */
const UNSAFE_BIDI_RE = /[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g;

export function stripUnsafeBidiAndZeroWidth(input: string): { clean: string; removed: number } {
  let removed = 0;
  const clean = input.replace(UNSAFE_BIDI_RE, () => {
    removed += 1;
    return '';
  });
  return { clean, removed };
}

/**
 * Per-thread Prompt Stash (`Cmd/Ctrl+S`) letting the user park a draft safely without sending.
 */
const STASH_KEY = 'rcli-prompt-stash-v2';

export function loadPromptStash(draftKey: string): string {
  try {
    const map = JSON.parse(localStorage.getItem(STASH_KEY) || '{}') || {};
    return typeof map[draftKey] === 'string' ? map[draftKey] : '';
  } catch {
    return '';
  }
}

export function savePromptStash(draftKey: string, text: string): void {
  try {
    const map = JSON.parse(localStorage.getItem(STASH_KEY) || '{}') || {};
    if (text) map[draftKey] = text;
    else delete map[draftKey];
    localStorage.setItem(STASH_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota
  }
}

/**
 * Notifies Android/iOS thin shell after two animation frames that the console first screen
 * has actually painted, eliminating WebView white-flash during route swaps.
 */
export function notifyShellPagePainted(): void {
  if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') return;
  window.requestAnimationFrame(() => {
    window.requestAnimationFrame(() => {
      try {
        (window as any).RemoteCliNative?.pagePainted?.();
        (window as any).webkit?.messageHandlers?.remoteCli?.postMessage?.({ action: 'pagePainted' });
      } catch {
        // outside native shell
      }
    });
  });
}

/** Registers the hot-swap safety callback queried by Android/iOS shells before swapping routes. */
export function registerSwapSafetyProbe(probe: () => SwapSafetyReport): () => void {
  const win = window as any;
  win.RemoteAiConsoleSwapSafe = probe;
  return () => {
    if (win.RemoteAiConsoleSwapSafe === probe) {
      delete win.RemoteAiConsoleSwapSafe;
    }
  };
}

/** Per-app-instance runtime singletons (can also be instantiated cleanly in tests). */
export const consoleTypingGuard = new ComposerTypingGuard();
export const consoleStreamStore = new ThreeTierStreamStore();
export const consoleMultiHost = new MultiHostRegistry();
export const consoleWorkingGrace = new WorkingExitGraceTracker(2000);

function createLocalDraftAdapter() {
  return {
    getItem: (k: string) => {
      try {
        return localStorage.getItem(k);
      } catch {
        return null;
      }
    },
    setItem: (k: string, v: string) => {
      try {
        localStorage.setItem(k, v);
      } catch {
        // ignore quota errors
      }
    },
  };
}

export const consoleDraftStore = new CrossTabDraftStore('rcli-drafts-v2', createLocalDraftAdapter());
