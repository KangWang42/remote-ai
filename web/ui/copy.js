/* Copying text, for every page. `RemoteCopy(text)` says whether the text reached the clipboard.
   The app's own clipboard comes first: a page's is refused by some phones' WebView. A page reached over plain http
   (a computer on the same network) has no `navigator.clipboard` at all, and copies the older way.
   A button with `data-copy` in a block of code (reply-markdown.js) copies that block. */
(() => {
  'use strict';
  function byHand(text) {
    const active = document.activeElement, selection = window.getSelection();
    const ranges = selection ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i)) : [];
    const box = document.createElement('textarea');
    box.value = text; box.readOnly = true; box.setAttribute('aria-hidden', 'true');
    box.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px';
    // an open dialog makes the rest of the page inert: the box has to be within it
    (document.querySelector('dialog[open]') || document.body).append(box);
    box.focus({ preventScroll: true }); box.select(); box.setSelectionRange(0, text.length);
    let done = false;
    try { done = document.execCommand('copy'); } catch (error) { done = false; }
    box.remove();
    if (active && active !== document.body && active.focus) active.focus({ preventScroll: true });
    if (selection && ranges.length && !(active && /^(TEXTAREA|INPUT)$/.test(active.tagName))) {
      selection.removeAllRanges();
      ranges.forEach(range => selection.addRange(range));
    }
    return done;
  }
  async function copy(value) {
    const text = String(value == null ? '' : value);
    if (!text) return false;
    const app = window.RemoteCliNative;
    try { if (app && app.copy && app.copy(text)) return true; } catch (error) { /* an older app */ }
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch (error) { /* the older way */ }
    return byHand(text);
  }
  document.addEventListener('click', async event => {
    const button = event.target.closest && event.target.closest('button[data-copy]');
    const code = button && button.closest('pre') && button.closest('pre').querySelector('code');
    if (!code) return;
    button.dataset.copy = await copy(code.textContent.replace(/\n$/, '')) ? '已复制' : '没能复制';
    setTimeout(() => { button.dataset.copy = '复制'; }, 1400);
  });
  window.RemoteCopy = copy;
})();
