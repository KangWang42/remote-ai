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
  selected(device, tool) {
    return this.visible(device, tool) && !this.automatic(device, tool) ? tool : '';
  },
};
