// Shared by the desktop inspector and the phone file page. Each pane owns its selection and clipboard.
(() => {
  'use strict';
  const join = (dir, name) => dir && name ? dir + '/' + name : dir || name;
  const otherName = (name, folder) => {
    const dot = name.lastIndexOf('.');
    return !folder && dot > 0 ? name.slice(0, dot) + ' - 副本' + name.slice(dot) : name + ' - 副本';
  };
  const labels = {
    upload: ['上传', 'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5'],
    mkdir: ['新建文件夹', 'M3 6h7l2 3h9v11H3zM12 12v5m-2.5-2.5h5', 'Ctrl+Shift+N'],
    cut: ['剪切', 'M9 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0Zm0 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM8 9l12 11M8 15 20 4', 'Ctrl+X'],
    copy: ['复制', 'M9 8h11v13H9zM15 5V3H4v13h2', 'Ctrl+C'],
    paste: ['粘贴', 'M8 5H5v16h14V5h-3M9 3h6v4H9zM9 12h6m-6 4h4', 'Ctrl+V'],
    rename: ['重命名', 'M4 16 16 4l4 4L8 20H4zM13 7l4 4m-4 9h7', 'F2'],
    recycle: ['删除', 'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7', 'Delete'],
    download: ['下载', 'M12 3v13m-5-5 5 5 5-5M4 16v4h16v-4'],
    open: ['打开', 'M3 7V4h7l2 3h8v3M3 10h19l-3 10H3z', 'Enter'],
    path: ['复制路径', 'M10 8H7a5 5 0 0 0 0 10h3m4-10h3a5 5 0 0 1 0 10h-3M8 13h8', 'Ctrl+Shift+C'],
    explorer: ['在资源管理器中打开', 'M10 5H3v16h16v-7M13 3h8v8M21 3 10 14'],
    reveal: ['在资源管理器中定位', 'M3 7V4h7l2 3h8v3M3 10h19l-3 10H3z'],
    all: ['全选', 'M4 4h16v16H4zM8 12l3 3 5-6', 'Ctrl+A'],
    clear: ['取消选择', 'M6 6l12 12M18 6 6 18', 'Esc'],
    more: ['更多操作', 'M5 12h.1m6.9 0h.1m6.9 0h.1'],
  };
  const node = (tag, text) => {
    const e = document.createElement(tag);
    if (text) e.textContent = text;
    return e;
  };
  function button(key, showLabel) {
    const [label, path, shortcut] = labels[key];
    const b = node('button');
    b.type = 'button';
    b.dataset.cmd = key;
    b.title = label + (shortcut ? ' (' + shortcut + ')' : '');
    b.setAttribute('aria-label', label);
    b.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${key === 'more' ? 3.5 : 1.7}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
    if (showLabel) b.append(node('span', label));
    return b;
  }
  function promptAction(title, message, submit, initial, folder) {
    const dialog = node('dialog'), form = node('form'), input = node('input');
    dialog.className = 'fm-dialog';
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-label', title);
    form.method = 'dialog';
    form.append(node('strong', title), node('p', message));
    if (initial !== undefined) {
      input.required = true;
      input.setAttribute('aria-label', '名称');
      input.value = initial;
      input.oninput = () => input.setCustomValidity('');
      form.append(input);
      form.onsubmit = event => {
        if (event.submitter?.value === 'ok' && (!input.value.trim() || /[\\/:*?"<>|]|[. ]$/.test(input.value))) {
          event.preventDefault();
          input.setCustomValidity('请输入有效的名称，不能包含路径或以空格、句点结尾');
          input.reportValidity();
        }
      };
    }
    const cancel = node('button', '取消'), ok = node('button', submit), footer = node('footer');
    cancel.type = 'button';
    cancel.onclick = () => dialog.close();
    ok.value = 'ok';
    if (initial === undefined) ok.className = 'danger';
    footer.append(cancel, ok);
    form.append(footer);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    if (initial !== undefined) {
      input.focus();
      const dot = initial.lastIndexOf('.');
      input.setSelectionRange(0, !folder && dot > 0 ? dot : initial.length);
    } else cancel.focus();
    return new Promise(resolve => {
      dialog.onclose = () => {
        dialog.remove();
        resolve(dialog.returnValue === 'ok' ? input.value || true : null);
      };
    });
  }
  const editing = target => target.closest('input,textarea,select,[contenteditable],.fpreview');
  class FileManager {
    constructor(root, phone = false) {
      this.root = root;
      this.phone = phone;
      this.selected = new Set();
      this.events = new AbortController();
      const listen = (el, type, fn) => el.addEventListener(type, fn.bind(this), { signal: this.events.signal });
      this.bar = root.querySelector('.fm-bar');
      this.status = root.querySelector('.fm-status');
      const commands = phone ? ['mkdir', 'all', 'cut', 'copy', 'paste', 'more'] :
        ['upload', 'mkdir', 'cut', 'copy', 'paste', 'rename', 'recycle', 'explorer', 'more'];
      this.bar.replaceChildren(...commands.map(key => button(key, true)));
      listen(root, 'click', this.click);
      listen(root, 'dblclick', e => {
        if (!phone && e.target.closest('[data-open]') && !e.ctrlKey && !e.shiftKey) this.view.open(this.row(e).dataset.entry);
      });
      listen(root, 'contextmenu', this.context);
      listen(root, 'keydown', this.key);
      listen(root, 'paste', e => {
        if (!this.active() || editing(e.target)) return;
        const files = Array.from(e.clipboardData?.files || []);
        const same = this.clip && files.length === this.clip.names.length && files.every((f, i) => f.name === this.clip.names[i]);
        if (files.length && !same) { e.preventDefault(); this.clip = null; this.upload(files, this.view.folder); }
        else if (this.clip) { e.preventDefault(); this.command('paste'); }
      });
      listen(root, 'dragstart', this.startDrag);
      listen(root, 'dragover', this.drag);
      listen(root, 'drop', this.drag);
      listen(root, 'dragend', this.endDrag);
      listen(root, 'dragleave', e => { if (!root.contains(e.relatedTarget)) this.clearDrop(); });
      listen(window, 'beforeunload', e => { if (this.busy) { e.preventDefault(); e.returnValue = ''; } });
    }
    destroy() {
      this.events.abort();
      this.transfer?.cancel();
      this.menu?.close();
      clearTimeout(this.timer);
    }
    active() { return this.view && !this.root.hidden && !this.bar.parentElement.hidden; }
    update(view) {
      if (this.view?.dir !== view.dir) this.clip = null;
      if (this.view?.folder !== view.folder || this.view?.dir !== view.dir) {
        this.selected.clear();
        this.anchor = null;
        this.message = '';
      }
      this.view = view;
      this.items = new Map(view.entries.map(item => [item.name, item]));
      for (const name of this.selected) if (!this.items.has(name)) this.selected.delete(name);
      this.paint();
    }
    row(e) { return e.target.closest('[data-entry]'); }
    paint() {
      const { selected, view, clip } = this;
      if (this.busy) this.root.dataset.consoleIdle = 'busy';
      else delete this.root.dataset.consoleIdle;
      const count = selected.size;
      const cut = clip?.cut && view.folder === clip.folder ? new Set(clip.names) : null;
      for (const row of this.root.querySelectorAll('[data-entry]')) {
        const name = row.dataset.entry, picked = selected.has(name);
        row.classList.toggle('fm-picked', picked);
        row.classList.toggle('fm-cut', !!cut?.has(name));
        row.querySelector('[data-pick]')?.setAttribute('aria-pressed', String(picked));
      }
      for (const b of this.bar.children) {
        const key = b.dataset.cmd;
        b.hidden = !this.visible(key);
        b.disabled = !this.allowed(key);
      }
      this.root.classList.toggle('fm-selecting', count > 0);
      this.root.classList.toggle('fm-has-clip', !!clip);
      this.status.textContent = this.message || (count ? `已选 ${count} / ${this.items.size} 项` :
        clip ? `${clip.cut ? '待移动' : '待复制'} ${clip.names.length} 项 · 打开目标文件夹后粘贴` :
          view.upload === false ? '只读' : this.phone ? '' : `${this.items.size} 项 · 拖入文件或按 Ctrl+V 上传`);
      this.status.hidden = !this.status.textContent;
      this.status.classList.toggle('fm-error', !!this.message && this.error);
      if ((count || clip || this.error) && !this.busy) {
        const clear = button('clear', false);
        if (!count) {
          clear.title = clip ? '取消粘贴' : '关闭提示';
          clear.setAttribute('aria-label', clear.title);
        }
        this.status.append(clear);
      }
      const single = count === 1 ? this.items.get([...selected][0]) : null;
      view.select?.(single && !single.dir ? single.name : '');
    }
    visible(key) {
      if (key === 'explorer' || key === 'reveal') return !!this.view.shell;
      if (key === 'upload') return this.view.upload !== false;
      return this.view.manage || !['mkdir', 'cut', 'copy', 'paste', 'rename', 'recycle'].includes(key);
    }
    allowed(key) {
      const count = this.selected.size;
      if (this.busy) return false;
      if (key === 'all') return !!this.items.size;
      if (key === 'open' || key === 'rename' || key === 'download') return count === 1 &&
        (key !== 'download' || !this.items.get([...this.selected][0]).dir);
      if (key === 'paste') return !!this.clip;
      return !['cut', 'copy', 'recycle', 'path', 'clear'].includes(key) || !!count;
    }
    tell(text, error = false) {
      clearTimeout(this.timer);
      this.message = text;
      this.error = error;
      this.paint();
      if (!this.busy && !error) this.timer = setTimeout(() => { this.message = ''; this.paint(); }, 3500);
    }
    choose(name, toggle, range) {
      const names = [...this.items.keys()];
      const from = names.indexOf(this.anchor), to = names.indexOf(name);
      if (range && from >= 0) {
        if (!toggle) this.selected.clear();
        names.slice(Math.min(from, to), Math.max(from, to) + 1).forEach(n => this.selected.add(n));
      } else {
        if (!toggle) this.selected.clear();
        if (this.selected.has(name)) this.selected.delete(name);
        else this.selected.add(name);
        this.anchor = name;
      }
      if (!this.busy) this.message = '';
      this.paint();
    }
    click(e) {
      const cmd = e.target.closest('[data-cmd]');
      if (cmd) {
        if (cmd.dataset.cmd === 'more') {
          const r = cmd.getBoundingClientRect();
          this.showMenu(r.right - 215, r.bottom + 4);
        } else this.command(cmd.dataset.cmd);
        return;
      }
      const row = this.row(e);
      if (!row || !e.target.closest('[data-pick],[data-open]')) {
        if (e.target.matches('.file-scroll,.empty-hint,#folder,#folder-note')) {
          this.selected.clear();
          this.paint();
          this.root.focus({ preventScroll: true });
        }
        return;
      }
      const name = row.dataset.entry, pick = e.target.closest('[data-pick]');
      if ((this.phone || e.pointerType === 'touch') && !pick && !this.selected.size && !e.shiftKey && !e.ctrlKey && !e.metaKey) return this.view.open(name);
      this.choose(name, !!pick || e.ctrlKey || e.metaKey || this.phone, e.shiftKey);
    }
    context(e) {
      if (!this.active() || this.busy || editing(e.target)) return;
      e.preventDefault();
      const row = this.row(e);
      if (row && !this.selected.has(row.dataset.entry)) this.choose(row.dataset.entry);
      if (!row) { this.selected.clear(); this.paint(); }
      this.showMenu(e.clientX, e.clientY, row ? undefined : e.target.closest('[data-folder]')?.dataset.folder);
    }
    showMenu(x, y, branch) {
      const menu = node('dialog');
      this.menu = menu;
      menu.className = 'fm-menu';
      menu.setAttribute('role', 'dialog');
      menu.setAttribute('aria-modal', 'true');
      menu.setAttribute('aria-label', '文件操作');
      const single = this.selected.size === 1 && this.items.get([...this.selected][0]);
      const destination = single?.dir ? join(this.view.folder, single.name) : branch;
      const commands = branch !== undefined ? ['open', 'explorer', 'mkdir', 'paste'] :
        this.selected.size ? ['open', single?.dir ? 'explorer' : 'reveal', 'cut', 'copy', 'paste', 'path', 'rename', 'download', 'recycle', 'all', 'clear'] :
        ['explorer', 'upload', 'mkdir', 'paste', 'all'];
      for (const key of commands) {
        const navigate = key === 'open' && branch !== undefined;
        if ((key === 'reveal' && !single) || !this.visible(key) || (!navigate && !this.allowed(key))) continue;
        const item = button(key, true);
        if (key === 'paste' && destination !== undefined) item.querySelector('span').textContent = '粘贴到此文件夹';
        else if (labels[key][2] && !this.phone) item.append(node('kbd', labels[key][2]));
        item.onclick = () => {
          menu.close();
          if (navigate) this.view.navigate(branch);
          else this.command(key, destination);
        };
        menu.append(item);
      }
      document.body.append(menu);
      menu.onclose = () => menu.remove();
      menu.onclick = e => { if (e.target === menu) menu.close(); };
      menu.onkeydown = e => {
        if (!['ArrowDown', 'ArrowUp'].includes(e.key)) return;
        e.preventDefault();
        const items = Array.from(menu.children), delta = e.key === 'ArrowDown' ? 1 : -1;
        items[(items.indexOf(document.activeElement) + delta + items.length) % items.length].focus();
      };
      menu.showModal();
      menu.style.left = Math.max(6, Math.min(x, innerWidth - menu.offsetWidth - 6)) + 'px';
      menu.style.top = Math.max(6, Math.min(y, innerHeight - menu.offsetHeight - 6)) + 'px';
    }
    key(e) {
      if (e.isComposing || editing(e.target) || !this.active()) return;
      const mod = e.ctrlKey || e.metaKey, key = e.key.toLowerCase();
      if (key === 'escape' && !this.selected.size && !this.clip) return;
      const cmd = mod ? (e.shiftKey ? { n: 'mkdir', c: 'path' } : { a: 'all', c: 'copy', x: 'cut', v: this.clip ? 'paste' : '' })[key] :
        { f2: 'rename', delete: 'recycle', escape: 'clear' }[key];
      if (cmd) {
        e.preventDefault();
        this.command(cmd);
      } else if (e.altKey && key === 'arrowup') {
        e.preventDefault(); this.view.up();
      } else if (key === 'f5') {
        e.preventDefault(); this.view.refresh();
      } else if (['arrowup', 'arrowdown', 'home', 'end'].includes(key) && !e.altKey) {
        const rows = Array.from(this.root.querySelectorAll('[data-entry]'));
        if (!rows.length) return;
        e.preventDefault();
        const i = rows.indexOf(this.row(e)), next = key === 'home' ? 0 : key === 'end' ? rows.length - 1 : i + (key === 'arrowdown' ? 1 : -1);
        const row = rows[Math.max(0, Math.min(next, rows.length - 1))];
        row.querySelector('[data-open]').focus();
        this.choose(row.dataset.entry, false, e.shiftKey);
      } else if (this.row(e) && e.target.closest('[data-open]') && ['enter', ' '].includes(key)) {
        e.preventDefault();
        if (key === 'enter') this.view.open(this.row(e).dataset.entry);
        else this.choose(this.row(e).dataset.entry, true);
      }
    }
    async command(key, destination = this.view.folder) {
      const view = this.view, names = [...this.selected], name = names[0];
      const path = n => join(view.folder, n);
      if (key === 'clear') {
        if (!names.length) this.clip = null;
        this.selected.clear(); this.message = ''; this.error = false;
        this.paint(); this.root.focus({ preventScroll: true });
        return;
      }
      if (!this.allowed(key)) return;
      if (key === 'all') {
        this.selected = this.selected.size === this.items.size && this.phone ? new Set() : new Set(this.items.keys());
        this.message = ''; this.paint(); return;
      }
      if (key === 'upload') return view.pick();
      if (key === 'open') return view.open(name);
      if (key === 'explorer') return view.shell('open', [destination]);
      if (key === 'reveal') return view.shell('reveal', [path(name)]);
      if (key === 'download') return view.download(name);
      if (key === 'path') return this.tell(await window.RemoteCopy(names.map(path).join('\n')) ? '已复制项目相对路径' : '无法访问剪贴板');
      if (!view.manage) return this.tell('需要支持文件管理的 Windows 电脑端和编辑权限', true);
      if (key === 'copy' || key === 'cut') {
        if (key === 'copy') view.shell?.('copy', names.map(path));
        this.clip = { folder: view.folder, names, cut: key === 'cut', folders: new Set(names.filter(n => this.items.get(n).dir)) };
        this.selected.clear();
        this.tell(`已${labels[key][0]} ${names.length} 项 · 请在目标文件夹粘贴`);
        this.root.focus({ preventScroll: true });
        return;
      }
      if (key === 'paste') return this.paste(this.clip, destination);
      if (key === 'mkdir' || key === 'rename') {
        const create = key === 'mkdir';
        const next = await promptAction(labels[key][0], join(view.dir, create ? destination : view.folder), create ? '新建' : '确定',
          create ? '新建文件夹' : name, create || this.items.get(name).dir);
        if (!next || (!create && next === name)) return;
        return this.batch(view, create ? '新建' : '重命名', [next], () =>
          create ? view.ask('file_mkdir', join(destination, next)) : view.ask('file_move', path(name), 0, { to: path(next) }));
      }
      if (key === 'recycle' && await promptAction(`删除 ${names.length} 项？`,
        `${names.slice(0, 5).map(path).join('\n')}${names.length > 5 ? '\n…' : ''}\n文件夹内的内容也会删除。Windows 会尝试放入回收站，部分位置可能永久删除。`, '确认删除')) {
        return this.batch(view, '删除', names, n => view.ask('file_recycle', path(n), 0, { confirmed: true }));
      }
    }
    async batch(view, verb, names, action) {
      if (this.busy || !this.root.isConnected || view.dir !== this.view.dir) return;
      this.busy = true;
      const failed = [];
      for (const [i, name] of names.entries()) {
        if (this.events.signal.aborted) break;
        this.tell(`正在${verb} ${i + 1}/${names.length} · ${name}`);
        try { await action(name); }
        catch (err) { failed.push(name + '：' + err.message); }
      }
      this.busy = false;
      this.selected.clear();
      view.refresh();
      this.tell(`已${verb} ${names.length - failed.length}/${names.length} 项` + (failed.length ? '。' + failed.join('；') : ''), !!failed.length);
      this.root.focus({ preventScroll: true });
    }
    async paste(clip, folder) {
      const view = this.view;
      if (!clip || !view.manage) return;
      if (folder === clip.folder && clip.cut) return this.tell('已在当前文件夹');
      const pending = clip.names.slice();
      await this.batch(view, clip.cut ? '移动' : '复制', pending, async name => {
        const source = join(clip.folder, name);
        let next = name;
        for (;;) {
          try {
            await view.ask(clip.cut ? 'file_move' : 'file_copy', source, 0, { to: join(folder, next) });
            if (clip.cut) clip.names.splice(clip.names.indexOf(name), 1);
            return;
          } catch (err) {
            if (!err.message.includes('同名')) throw err;
            const alt = otherName(next, clip.folders?.has(name));
            next = await promptAction('已有同名项', `保留原有的“${next}”。请输入新名称，或取消以跳过此项。`, '保留两者', alt);
            if (!next) throw new Error('已跳过');
          }
        }
      });
      if (clip === this.clip && !clip.names.length) { this.clip = null; this.paint(); }
    }
    startDrag(e) {
      const row = this.row(e);
      if (!row || !this.view.manage) return;
      if (!this.selected.has(row.dataset.entry)) this.choose(row.dataset.entry);
      const names = [...this.selected];
      this.dragged = { folder: this.view.folder, names, folders: new Set(names.filter(n => this.items.get(n).dir)) };
      e.dataTransfer.effectAllowed = 'copyMove';
      e.dataTransfer.setData('application/x-remote-file-list', 'selection');
    }
    clearDrop() {
      this.over?.classList.remove('fm-over');
      this.over = null;
      this.root.removeAttribute('data-drop');
    }
    endDrag() { this.dragged = null; this.clearDrop(); }
    drag(e) {
      const dt = e.dataTransfer;
      if (!this.active() || (!this.dragged && !dt.types.includes('Files'))) return;
      e.preventDefault();
      const target = e.target.closest('[data-folder]'), folder = target?.dataset.folder ?? this.view.folder;
      const copy = e.ctrlKey || e.metaKey || !this.dragged;
      if (e.type === 'dragover') {
        dt.dropEffect = this.busy ? 'none' : copy ? 'copy' : 'move';
        if (this.over !== target) { this.clearDrop(); this.over = target; target?.classList.add('fm-over'); }
        this.root.dataset.drop = `${this.dragged ? copy ? '复制' : '移动' : '上传'}到 ${folder || this.view.dir}`;
        return;
      }
      const dragged = this.dragged;
      this.endDrag();
      if (dragged) this.paste({ ...dragged, cut: !copy }, folder);
      else this.upload(window.RemoteFileDrop(dt), folder);
    }
    async upload(files, folder) {
      const view = this.view;
      if (this.busy || !files.length || view.saving?.()) return;
      if (view.upload === false) return this.tell('当前文件夹不允许上传', true);
      if (!view.manage && files.some(f => f.isDirectory)) return this.tell('上传文件夹需要支持文件管理的电脑端', true);
      this.busy = true;
      this.paint();
      let done = 0, index = 0;
      const errors = [];
      const transfer = this.transfer = new window.RemoteCliUpload(view.ask, view.newId, (at, size) =>
        view.progress(`正在上传 ${index + 1}/${files.length} · ${files[index].name}`, at, size));
      const mkdir = path => view.ask('file_mkdir', path);
      try {
        for (const file of files) {
          if (transfer.cancelled) break;
          let name = file.name;
          view.progress(`正在上传 ${index + 1}/${files.length} · ${name}`, 0, 1);
          try {
            for (;;) {
              try {
                await window.RemoteUploadTree(file, join(folder, name), transfer, mkdir);
                done++;
                break;
              } catch (err) {
                if (!err.message.includes('同名') || transfer.cancelled) throw err;
                name = await promptAction('已有同名项', `请输入新名称以保留“${name}”，或取消以跳过此项。`, '另存为', otherName(name, file.isDirectory), file.isDirectory);
                if (!name) throw new Error('同名项已跳过');
              }
            }
          } catch (err) { errors.push(`${file.name}：${err.message}`); }
          index++;
        }
      } finally {
        this.transfer = null;
        this.busy = false;
        this.paint();
        view.refresh();
        const result = `已上传 ${done}/${files.length} 项到 ${join(view.dir, folder)}`;
        view.finish(result + (transfer.cancelled ? '。已取消上传' : errors.length ? '。' + errors.join('；') : ''), !!errors.length && !transfer.cancelled);
      }
    }
  }
  window.RemoteFileManager = FileManager;
})();
