/* Taking text out of the terminal, and putting text into it, with the keys and gestures of the device.
   On a computer: a drag selects, also where the program listens to the mouse (Alt leaves the drag to the program);
   Ctrl+C copies what is selected and interrupts only when nothing is; Ctrl+V pastes. On a phone: a held finger shows
   the text as a page of its own, where the phone's own selection works. A program may also copy (OSC 52). */
class TerminalCopy {
  constructor({ term, holder, screen, send, live, say, release, copy }) {
    Object.assign(this, { term, holder, screen, send, live, say, release, copy });
    this.keys();
    this.mouse();
    this.touch();
    this.program();
  }

  async take(text) {
    const done = await this.copy(text);
    this.say(done ? '已复制' : '没能复制');
    return done;
  }

  keys() {
    this.term.attachCustomKeyEventHandler(event => {
      if (event.type !== 'keydown' || event.altKey || event.metaKey) return true;
      const key = event.key.toLowerCase();
      if (event.ctrlKey && (key === 'c' || key === 'insert')) {
        if (!this.term.hasSelection()) {
          if (!event.shiftKey) return true;
        } else {
          this.take(this.term.getSelection());
          this.term.clearSelection();
        }
        event.preventDefault();
        return false;
      }
      // left to the browser, which pastes into the terminal
      return !((event.ctrlKey && key === 'v') || (event.shiftKey && !event.ctrlKey && key === 'insert'));
    });
    // a picture is no text: the program is told of the key, and looks at the computer's clipboard itself
    this.holder.addEventListener('paste', event => {
      const data = event.clipboardData;
      if (!data || data.getData('text/plain') || !Array.from(data.items || []).some(item => item.type.startsWith('image/'))) return;
      event.preventDefault(); event.stopPropagation();
      this.send('\x16');
    }, true);
  }

  // The terminal selects under a program that listens to the mouse only while Shift is held. A press is kept back
  // until it is known what it is: one that moves selects, one that does not is the program's click.
  mouse() {
    let held = null, own = false;
    const again = (from, shiftKey) => {
      own = true;
      from.target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window, detail: 1, button: 0, buttons: 1,
        clientX: from.clientX, clientY: from.clientY, screenX: from.screenX, screenY: from.screenY, shiftKey }));
      own = false;
    };
    this.holder.addEventListener('mousedown', event => {
      if (own || event.button !== 0 || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
      if (this.term.modes.mouseTrackingMode === 'none') return;
      if (this.term.hasSelection()) this.term.clearSelection();
      held = event;
      event.preventDefault(); event.stopImmediatePropagation();
    }, true);
    window.addEventListener('mousemove', event => {
      if (!held) return;
      if (!(event.buttons & 1)) { held = null; return; }
      if (Math.hypot(event.clientX - held.clientX, event.clientY - held.clientY) < 4) { event.stopImmediatePropagation(); return; }
      const from = held; held = null;
      again(from, true);
    }, true);
    window.addEventListener('mouseup', event => {
      if (!held || event.button !== 0) return;
      const from = held; held = null;
      again(from, false);
    }, true);
  }

  // (on the element that scrolling listens on: it stops the moves of a finger there, on their way further in)
  touch() {
    let timer = 0, x = 0, y = 0, touched = 0;
    const stop = () => { clearTimeout(timer); timer = 0; };
    this.screen.addEventListener('touchstart', event => {
      stop(); touched = Date.now();
      if (event.touches.length !== 1 || !this.holder.contains(event.target)) return;
      ({ clientX: x, clientY: y } = event.touches[0]);
      timer = setTimeout(() => { timer = 0; this.release(); this.read(y); }, 480);
    }, { capture: true, passive: true });
    this.screen.addEventListener('touchmove', event => {
      const point = event.touches[0];
      if (event.touches.length !== 1 || Math.hypot(point.clientX - x, point.clientY - y) >= 6) stop();
    }, { capture: true, passive: true });
    for (const name of ['touchend', 'touchcancel']) this.screen.addEventListener(name, stop, { capture: true, passive: true });
    // the phone's own answer to a held finger has nothing to select in a picture of text
    this.screen.addEventListener('contextmenu', event => {
      if (event.pointerType !== 'touch' && Date.now() - touched > 1500) return;
      event.preventDefault(); event.stopImmediatePropagation();
    }, true);
  }

  program() {
    let waiting = '';
    this.term.parser.registerOscHandler(52, data => {
      const payload = data.slice(data.indexOf(';') + 1);
      // what the clipboard holds is not told ("?"), and output shown again does not copy again
      if (!payload || payload === '?' || payload.length > 1400000 || !this.live()) return true;
      let text = '';
      try { text = new TextDecoder().decode(Uint8Array.from(atob(payload), c => c.charCodeAt(0))); } catch (error) { return true; }
      if (text) this.copy(text).then(done => {
        waiting = done ? '' : text;
        this.say(done ? '已复制' : '点按画面完成复制', done ? 0 : 6000);
      });
      return true;
    });
    // a browser may want a press for it: the next one on the screen carries it out
    this.holder.addEventListener('click', () => { if (waiting) { const text = waiting; waiting = ''; this.take(text); } }, true);
  }

  // The text as it was written: a line the screen broke in two is one line again. `row` is a row of the buffer,
  // `before` how much of the text comes before the line it is in.
  text(row = -1) {
    const buffer = this.term.buffer.active, lines = [];
    let at = 0;
    for (let i = 0; i < buffer.length; i++) {
      const line = buffer.getLine(i), next = buffer.getLine(i + 1);
      const words = line.translateToString(!(next && next.isWrapped));
      if (line.isWrapped && lines.length) lines[lines.length - 1] += words; else lines.push(words);
      if (i === row) at = lines.length - 1;
    }
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    at = Math.min(at, Math.max(0, lines.length - 1));
    return { whole: lines.join('\n'), before: lines.slice(0, at).join('\n').length + (at ? 1 : 0) };
  }

  read(clientY) {
    const box = this.holder.querySelector('.xterm-screen').getBoundingClientRect(), buffer = this.term.buffer.active;
    const row = clientY === undefined ? buffer.viewportY + this.term.rows - 1
      : buffer.viewportY + Math.max(0, Math.min(this.term.rows - 1, Math.floor((clientY - box.top) / box.height * this.term.rows)));
    const { whole, before } = this.text(row);
    if (!whole) return this.say('画面上没有文字');
    const kit = window.RemoteSheet.ui;
    window.RemoteSheet.open({ title: '选择文字', full: true, build: p => {
      const page = document.createElement('pre'), mark = document.createElement('span');
      page.className = 'terminal-text';
      page.append(whole.slice(0, before), mark, whole.slice(before));
      p.body.append(page);
      requestAnimationFrame(() => mark.scrollIntoView({ block: 'center' }));
      const all = kit.go('复制全部', async () => { const done = await this.copy(whole); p.sheet.close(null); this.say(done ? '已复制' : '没能复制'); }, { id: 'copy-all' });
      p.foot.append(...all.nodes);
    } });
  }
}
