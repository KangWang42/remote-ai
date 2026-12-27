// Shared by the embedded phone pages and the console. Old devices only send tools.
globalThis.RemoteToolPolicy = {
  states: { missing: '未安装', signed_out: '未登录', ready: '可用' },
  modes: { auto: '自动可用', manual: '仅手动', off: '停用' },
  visible(device, tool) {
    const item = device?.tool_policy?.[tool];
    return item?.mode !== 'off' && item?.state !== 'missing';
  },
  automatic(device, tool) {
    const item = device?.tool_policy?.[tool];
    return !item || (item.mode === 'auto' && item.state === 'ready');
  },
  summary(device, tool) {
    const item = device?.tool_policy?.[tool];
    return [item?.state === 'signed_out' && '未登录', item?.mode === 'manual' && '仅手动'].filter(Boolean).join(' · ');
  },
  limitText(limit, label) {
    const from = limit.tool === 'claude' ? 'Claude' : label(limit.tool);
    const target = limit.target === 'claude' ? 'Claude' : label(limit.target);
    const reset = new Date(limit.resets * 1000);
    const date = reset.toDateString() === new Date().toDateString() ? '' : `${reset.getMonth() + 1}/${reset.getDate()} `;
    const time = limit.resets && (reset.getTime() > Date.now() || limit.state === 'waiting')
      ? date + reset.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }) : '';
    if (limit.state === 'waiting') return time + ' 自动继续';
    if (limit.state === 'switching') return '正在交给 ' + target;
    if (limit.state === 'failed') return (limit.target ? target + ' 没有接上，已回到 ' + from : '未能自动继续') + (limit.error ? ' · ' + limit.error : '');
    return from + ' 额度已用完 · ' + (time ? time + ' 重置' : '重置时间未知');
  },
  selected(device, tool) {
    return this.visible(device, tool) && !this.automatic(device, tool) ? tool : '';
  },
};
