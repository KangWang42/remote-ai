// Putting work away: archiving, deleting, and trying a failed piece again (docs/TASK_FLOW.md). Shared by the phone's page
// and the console. What is pressed leaves the list at once and is sent after a few seconds, so that it can be undone.
globalThis.RemoteTidy = (() => {
  const UNDO_MS = 6000, AGAIN = '上次没有完成。请先看清停在哪里，再接着做完，并写清这次的结果。';
  const pause = ms => new Promise(done => setTimeout(done, ms));

  /** One piece of work as this module takes it: `team` (a collaboration's number), or a conversation: `terminal` it is
   *  open in here, its `session`, `tool`, `dir`, `folder`; `elsewhere`: a program on the computer has it open. */
  const why = {
    archive: one => one.robot ? '自动任务请在它的设置里停用' : one.status === 'running' ? '还在进行，先停止再归档' : '',
    remove: one => one.robot ? '自动任务请在它的设置里删除' : one.elsewhere ? '电脑上还开着，请先在电脑上关闭' : !one.team && !one.session && !one.terminal ? '没有可删除的记录' : '',
  };

  /** `send(path, payload)` -> Promise, settled when the computer has done it; `ask(title, text, yes)` -> Promise<boolean>;
   *  `toast(text, undo, bad)`; `changed()`: draw again; `reload()` -> Promise: read the lists anew. */
  return class Tidy {
    static why = why;
    constructor(host) {
      this.host = host;
      this.gone = new Set();     // keys that are off the lists while they wait or are on their way
      this.waiting = null;
      addEventListener('pagehide', () => this.flush());
    }
    hides(key) { return this.gone.has(key); }

    record(one, action, more) { return { action, tool: one.tool, session: one.session, dir: one.dir, ...(one.dir === '' && one.folder ? { folder: one.folder } : {}), ...more }; }
    async archiveOne(one) {
      const { send } = this.host;
      if (one.team) return send('work', { action: 'team_archive', team: one.team, on: true });
      if (one.terminal) await send('terminal', { action: 'close', terminal: one.terminal });
      if (one.session) await this.closed(() => send('conversation', this.record(one, 'mark', { hidden: true, pinned: false })));
    }
    async removeOne(one) {
      const { send } = this.host;
      if (one.team) {
        if (one.status === 'running' || one.status === 'waiting') await send('work', { action: 'team_stop', team: one.team }).catch(() => {});
        return send('work', { action: 'team_remove', team: one.team });
      }
      if (one.terminal) await send('terminal', { action: 'close', terminal: one.terminal });
      if (one.session) await this.closed(() => send('conversation', this.record(one, 'delete')));
    }
    /** A conversation that was just closed is let go of by the computer a moment later. */
    async closed(act) {
      for (let n = 0; ; n++) {
        try { return await act(); }
        catch (error) { if (n >= 7 || !/开着|没有找到/.test(error.message)) throw error; await pause(1500); }
      }
    }

    archive(list) { return this.begin(list.filter(one => !why.archive(one)), list.length, '归档', one => this.archiveOne(one)); }
    async remove(list) {
      const can = list.filter(one => !why.remove(one));
      if (!can.length) return this.host.toast(why.remove(list[0]), null, true);
      const busy = can.filter(one => one.status === 'running').length;
      const title = can.length === 1 ? '删除「' + can[0].title + '」？' : '删除 ' + can.length + ' 项？';
      if (!await this.host.ask(title, (busy ? '其中 ' + busy + ' 项还在进行，会先停止。' : '') + '只删除任务和对话记录，项目里的文件不受影响。', '删除')) return;
      this.begin(can, list.length, '删除', one => this.removeOne(one));
    }
    /** Back among the lists, at once. */
    async restore(one) {
      await (one.team ? this.host.send('work', { action: 'team_archive', team: one.team, on: false })
        : this.host.send('conversation', this.record(one, 'mark', { hidden: false })));
      await this.host.reload();
    }

    begin(list, asked, word, act) {
      if (!list.length) return this.host.toast('没有可以' + word + '的项目，进行中的要先停止', null, true);
      this.flush();
      const batch = { list, act, word };
      batch.timer = setTimeout(() => this.flush(), UNDO_MS);
      this.waiting = batch;
      list.forEach(one => this.gone.add(one.key));
      this.host.changed();
      const left = asked - list.length;
      this.host.toast('已' + word + (list.length === 1 ? '「' + list[0].title + '」' : ' ' + list.length + ' 项') + (left ? '，另有 ' + left + ' 项不能' + word : ''), () => this.undo(batch), false, UNDO_MS);
    }
    undo(batch) {
      if (this.waiting !== batch) return;
      clearTimeout(batch.timer); this.waiting = null;
      batch.list.forEach(one => this.gone.delete(one.key));
      this.host.changed();
    }
    async flush() {
      const batch = this.waiting;
      if (!batch) return;
      clearTimeout(batch.timer); this.waiting = null;
      const rest = batch.list.slice(), failed = [];
      await Promise.all([0, 1, 2, 3].map(async () => {
        for (let one; (one = rest.shift());) try { await batch.act(one); } catch (error) { failed.push([one, error]); this.gone.delete(one.key); }
      }));
      if (failed.length) this.host.toast((failed.length === 1 ? '「' + failed[0][0].title + '」' : failed.length + ' 项') + '没有' + batch.word + '：' + failed[0][1].message, null, true);
      await Promise.resolve(this.host.reload()).catch(() => {});
      await pause(2500);          // (the computer's next report no longer has them)
      batch.list.forEach(one => this.gone.delete(one.key));
      this.host.changed();
    }

    /** A piece of a collaboration that failed, tried again by the AI that had it, or given to another `tool`. */
    async retry(team, task, tool) {
      if (!tool && task.session) await this.host.send('work', { action: 'team_say', team, target: task.task_id, text: AGAIN });
      else await this.host.send('work', { action: 'team_swap', team, role: task.task_id, tool: tool || task.tool });
      await this.host.reload();
    }
    static AGAIN = AGAIN;
  };
})();
