import { useLayoutEffect, useRef } from 'preact/hooks';

const selector = '[role="dialog"][aria-modal="true"]';
const focusable = 'button:enabled, input:enabled, textarea:enabled, select:enabled, a[href], [tabindex="0"], [contenteditable="true"]';

export function modalOpen() {
  return !!document.querySelector(selector);
}

export function isEditing(target: EventTarget | null) {
  return target instanceof HTMLElement && (target.isContentEditable || target.matches('input, textarea, select'));
}

/** The last mounted dialog owns focus and Escape, even above a floating file panel. */
export function useModal(onClose: () => void, enabled = true) {
  const root = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useLayoutEffect(() => {
    const panel = root.current;
    if (!enabled || !panel) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const top = () => {
      const dialogs = document.querySelectorAll(selector);
      return dialogs[dialogs.length - 1] === panel;
    };
    const controls = () => Array.from(panel.querySelectorAll<HTMLElement>(focusable))
      .filter((el) => el.tabIndex >= 0 && el.getClientRects().length);
    const enter = () => (controls()[0] || panel).focus({ preventScroll: true });
    const onFocus = (e: FocusEvent) => {
      if (!panel.contains(e.target as Node) && top()) enter();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || !top()) return;
      if (e.key === 'Escape') {
        if (panel.querySelector('.cselect.is-open')) return;
        e.preventDefault();
        close.current();
      } else if (e.key === 'Tab') {
        const list = controls();
        const first = list[0] || panel;
        const last = list[list.length - 1] || panel;
        if (document.activeElement === (e.shiftKey ? first : last) || document.activeElement === panel) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
        }
      }
    };
    if (top() && !panel.contains(previous)) enter();
    document.addEventListener('focusin', onFocus);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('focusin', onFocus);
      window.removeEventListener('keydown', onKey);
      if (previous?.isConnected && (panel.contains(document.activeElement) || document.activeElement === document.body)) {
        previous.focus({ preventScroll: true });
      }
    };
  }, [enabled]);
  return root;
}
