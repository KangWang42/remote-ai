/* Search loaded messages only. Keep the original Markdown, links and selection intact. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const root = $('said'), bar = $('find'), input = $('find-query'), count = $('find-count');
  const opener = $('find-open'), prev = $('find-prev'), next = $('find-next'), close = $('find-close');
  const rows = '#said > :is(.user,.text,.relayed,.note), #said > .steps > :is(.step,.thought,.task)';
  const icon = RemoteSheet.ui.icon;
  opener.innerHTML = icon('search', 21);
  prev.innerHTML = next.innerHTML = icon('chev', 20);
  close.innerHTML = icon('close', 22);
  let query = '', hits = [], current = null, returnTo = null, composing = false;
  const matches = row => !row.hidden && (row.findText || row.textContent).toLowerCase().includes(query);

  // Use a Range even for a phrase split across inline Markdown elements.
  function firstMatch(row) {
    const at = row.textContent.toLowerCase().indexOf(query);
    if (at < 0) return null;
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let offset = 0;
    for (let part = walker.nextNode(); part; part = walker.nextNode()) {
      const end = offset + part.length;
      if (at >= offset && at < end) range.setStart(part, at - offset);
      if (at + query.length <= end) {
        range.setEnd(part, at + query.length - offset);
        return range;
      }
      offset = end;
    }
    return null;
  }
  function mark(jump) {
    CSS.highlights?.delete('chat-find');
    if (!current) return;
    const range = firstMatch(current);
    if (range && CSS.highlights) CSS.highlights.set('chat-find', new Highlight(range));
    if (!jump) return;
    const inner = range?.startContainer.parentElement.closest('pre,.wide');
    if (inner) {
      const word = range.getBoundingClientRect(), frame = inner.getBoundingClientRect();
      inner.scrollTop += word.top - frame.top + (word.height - inner.clientHeight) / 2;
      inner.scrollLeft += word.left - frame.left + (word.width - inner.clientWidth) / 2;
    }
    const target = range?.getClientRects().length ? range : current;
    const rect = target.getBoundingClientRect();
    root.scrollTop += rect.top - root.getBoundingClientRect().top + (rect.height - root.clientHeight) / 2;
  }
  function select(index, jump, refresh = true) {
    const row = hits[index] || null, changed = row !== current;
    if (changed) {
      if (current) {
        current.removeAttribute('data-found');
        if (current.isConnected) current.showMatch?.(false);
      }
      current = row;
      if (row) row.setAttribute('data-found', '');
    }
    if (changed || jump) row?.showMatch?.(true);
    const label = !query ? '' : row ? `${index + 1}/${hits.length}` : '无匹配';
    if (label !== count.textContent) count.textContent = label;
    prev.disabled = next.disabled = hits.length < 2;
    if (jump || changed || refresh) mark(jump);
  }
  function move(delta) {
    if (hits.length) select((hits.indexOf(current) + delta + hits.length) % hits.length, true);
  }

  // During streaming, read only changed messages. The observer is detached without a query.
  const observer = new MutationObserver(records => {
    const changed = new Set();
    let removed = false;
    for (const { target, addedNodes, removedNodes } of records) {
      const parent = target.nodeType === Node.TEXT_NODE ? target.parentElement : target;
      const row = parent?.closest(rows);
      if (row) changed.add(row);
      else if (parent === root || parent?.matches('#said > .steps')) {
        if (removedNodes.length) removed = true;
        for (const node of addedNodes) {
          if (node.nodeType !== Node.ELEMENT_NODE) continue;
          if (node.matches(rows)) changed.add(node);
          else if (node.matches('.steps')) node.querySelectorAll(rows).forEach(item => changed.add(item));
        }
      }
    }
    if (!removed && !changed.size) return;
    if (removed) hits = hits.filter(node => root.contains(node));
    for (const node of changed) {
      if (!root.contains(node)) continue;
      let lo = 0, hi = hits.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (hits[mid].compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING) lo = mid + 1;
        else hi = mid;
      }
      const found = matches(node);
      if (found && hits[lo] !== node) hits.splice(lo, 0, node);
      if (!found && hits[lo] === node) hits.splice(lo, 1);
    }
    const index = hits.indexOf(current);
    select(index < 0 ? 0 : index, index < 0 && !!hits.length, changed.has(current));
  });
  function search() {
    const text = input.value.trim().toLowerCase();
    if (text === query || composing) return;
    query = text;
    observer.disconnect();
    hits = query ? Array.from(root.querySelectorAll(rows)).filter(matches) : [];
    select(0, true);
    if (query) observer.observe(root, { childList: true, characterData: true, subtree: true });
  }
  function show() {
    if (bar.hidden) {
      returnTo = document.activeElement === document.body ? opener : document.activeElement;
      bar.hidden = false;
      bar.parentElement.classList.add('finding');
      opener.setAttribute('aria-expanded', 'true');
      if (!history.state?.chatFind) history.pushState({ chatFind: true }, '');
    }
    input.focus({ preventScroll: true });
    input.select();
  }
  function hide() {
    composing = false;
    input.value = '';
    search();
    bar.hidden = true;
    bar.parentElement.classList.remove('finding');
    opener.setAttribute('aria-expanded', 'false');
    (returnTo?.isConnected ? returnTo : opener).focus({ preventScroll: true });
    returnTo = null;
    if (history.state?.chatFind) history.back();
  }
  opener.onclick = show;
  close.onclick = hide;
  prev.onclick = () => move(-1);
  next.onclick = () => move(1);
  input.addEventListener('compositionstart', () => { composing = true; });
  input.addEventListener('compositionend', () => { composing = false; search(); });
  input.addEventListener('input', event => { if (!event.isComposing) search(); });
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || composing || document.querySelector('dialog[open]')) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f' && !event.altKey) {
      event.preventDefault();
      show();
    } else if (!bar.hidden && event.key === 'Escape') {
      event.preventDefault();
      hide();
    } else if (event.target === input && event.key === 'Enter') {
      event.preventDefault();
      move(event.shiftKey ? -1 : 1);
    }
  });
  window.addEventListener('popstate', event => {
    if (!bar.hidden && !event.state?.chatFind && !event.state?.rs) hide();
    else if (bar.hidden && event.state?.chatFind) show();
  });
})();
