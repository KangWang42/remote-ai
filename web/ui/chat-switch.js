/* Both chat viewers use the computer's verdict, including when the session ID arrived before the first turn. */
(() => {
  'use strict';
  const pause = () => new Promise(resolve => setTimeout(resolve, 200));
  const active = t => t && (t.state === 'running' || t.state === 'starting');
  async function reported(id, overview, handshake, verified = false) {
    for (let n = 0; n < 75; n++) {
      const data = await overview();
      const t = data.terminals.find(one => one.id === id);
      if (!active(t)) throw new Error('对话未能启动，请重试');
      const modern = data.device.features.includes('chat-empty');
      if (t.state === 'running' && (modern ? typeof t.empty === 'boolean' : !!t.status && t.status !== 'starting')) {
        if (!handshake || t.status !== 'idle' || (!verified && !modern)) return t;
        // Codex names its thread on thread/start. Claude and Pi can already be idle before initialization.
        if (t.tool === 'codex' && t.session) return t;
        if (events(await handshake(id)).some(e => e.t === 'ready')) return t;
      }
      await pause();
    }
    throw new Error('电脑仍在启动对话，请稍后重试');
  }

  function events(view) {
    try {
      return view.chunks.map(c => c.data).join('').split('\n').filter(Boolean).map(line => JSON.parse(line))
        .map(e => e && typeof e === 'object' ? e : {});
    } catch { return []; }
  }

  // Older relays filter new fields out of overview, but forward the driver's state events unchanged.
  async function legacyDraft(t, read, confirm) {
    if (t.said || t.outcome || t.team || t.parent || t.task) return false;
    const view = await read(t.id);
    const history = events(view);
    if (view.reset || view.chunks[0]?.seq > 1 || !history.length) return false;
    if (history.some(e => !['state', 'session', 'note', 'ready'].includes(e.t) || e.empty === false)) return false;
    if (history.some(e => e.empty === true)) return 'verified';
    return confirm('这是空对话吗？切换后保留草稿和附件，关闭原对话。');
  }

  window.RemoteChatSwitch = async (source, choice, modern, { send, overview, read, prepare, confirm }) => {
    if (!active(source) || source.form !== 'chat' || !source.dir || source.team || source.parent || source.task) return '';
    const t = source.state === 'starting' || (modern ? source.empty === undefined : source.status === 'starting')
      ? await reported(source.id, overview) : source;
    if (t.empty === false || t.team || t.parent || t.task) return '';
    // Existing same-tool reopen can transfer a worktree even on an older relay.
    if (!modern && choice.tool === t.tool) return '';
    const legacy = !modern && await legacyDraft(t, read, confirm);
    if (!modern && !legacy) return '';
    if (modern && t.empty !== true) throw new Error('正在读取对话状态，请稍后重试');
    if (!modern && t.worktree && !await confirm('保留原分支和文件，关闭原对话，在项目主目录继续？'))
      throw new Error('已取消切换，原对话已保留');
    await prepare?.();
    const start = { action: 'start', form: 'chat', dir: t.dir, ...choice };
    if (modern) {
      try {
        const next = await send({ ...start, reopen: t.id, replace_empty: true });
        return next.terminal;
      } catch (error) {
        // The command can time out while the driver is still starting. Follow only the confirmed successor.
        for (let n = 0; error.terminal && n < 75; n++) {
          const data = await overview();
          const next = data.terminals.find(one => one.id === error.terminal && one.replaces === t.id);
          if (active(next)) return next.id;
          await pause();
        }
        throw error;
      }
    }
    const next = await send({ ...(t.mode ? { mode: t.mode } : {}), ...start });
    try {
      // A new driver reports a ready event while it initializes. Legacy drivers do not
      // emit it, so only wait for it when the computer or relay proved the new contract.
      const ready = await reported(next.terminal, overview, read, legacy === 'verified');
      if (ready.status !== 'idle') throw new Error('新 AI 启动失败，原对话已保留');
      const old = await reported(t.id, overview);
      if (old.seq !== t.seq || old.status !== 'idle' || old.team) throw new Error('原对话已变更，请刷新后重试');
      await send({ action: 'close', terminal: t.id, ...(legacy === 'verified' ? { if_empty: true } : {}) });
    } catch (error) {
      await send({ action: 'close', terminal: next.terminal }).catch(() => {});
      throw error;
    }
    return next.terminal;
  };
})();
