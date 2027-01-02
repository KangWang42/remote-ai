import { useEffect, useState } from 'preact/hooks';
import { API_BASE, setAutoArchive, setSwitch, setToolMode, fetchRoutesInfo, postDesktopMessage, terminalOp } from '../runtime/api';
import { chatOutbox } from '../runtime/chatOutbox';
import { getMarkdownCacheStats } from '../runtime/markdown';
import { formatQuotaBilling, primaryQuotaWindows, quotaWindowName, remainingLabel, summarizeToolQuota } from '../runtime/quota';
import { getConsoleRpcHub } from '../runtime/rpcTransport';
import { formatRelativeTime } from '../runtime/time';
import { toolPolicy, type ToolMode, toolBadgeStyle, toolLabel, toolMeta, type DeviceInfo, type RouteEntry } from '../runtime/types';
import { Dialog } from './Dialog';

interface Props {
  device: DeviceInfo | null;
  skin: string;
  syncHealth?: { lastSyncAt: number; reconnectCount: number; lastError: string };
  onSkin: (skin: string) => void;
  onToast?: (text: string, bad?: boolean) => void;
  onRefresh: () => void;
  onClose: () => void;
}

const SKINS: Array<{ id: string; label: string; side: string; main: string; ink: string }> = [
  { id: 'dawn', label: '晨光', side: '#f3ede3', main: '#fcf8f2', ink: '#322d47' },
  { id: 'paper', label: '纸白', side: '#f2f3f7', main: '#ffffff', ink: '#1e212b' },
  { id: 'auto', label: '跟随系统', side: '#f2f3f7', main: '#1a1b26', ink: '#7aa2f7' },
  { id: 'night', label: '夜航', side: '#1a1b26', main: '#222436', ink: '#7aa2f7' },
  { id: 'slate', label: '墨岩', side: '#17191e', main: '#1f232a', ink: '#61afef' },
  { id: 'pine', label: '松林', side: '#1e2427', main: '#262e32', ink: '#a7c080' },
  { id: 'dusk', label: '暮紫', side: '#1e1e2e', main: '#262638', ink: '#cba6f7' },
  { id: 'pond', label: '锦鲤池塘', side: '#10191b', main: '#192628', ink: '#edbb83' },
  { id: 'pixel', label: '像素山谷', side: '#f6eedc', main: '#fffaf0', ink: '#136c70' },
];

const ROUTE: Record<string, string> = { lan: '局域网', tailscale: 'Tailscale', tunnel: '公网隧道', own: '自有中转', public: '公共中转' };

function ToolModeSelect({ name, mode, onToast, onRefresh }: Pick<Props, 'onToast' | 'onRefresh'> & { name: string; mode: ToolMode }) {
  const [choice, setChoice] = useState<ToolMode | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!saving && choice === mode) setChoice(null);
  }, [mode, choice, saving]);
  return <select value={choice ?? mode} disabled={saving} aria-label={`${toolLabel(name)}使用方式`} onChange={async (event) => {
    const next = event.currentTarget.value as ToolMode;
    setChoice(next);
    setSaving(true);
    try {
      await setToolMode(name, next);
      onRefresh();
    } catch {
      setChoice(null);
      onToast?.('设置未保存，请检查连接并更新电脑端和中转', true);
    } finally {
      setSaving(false);
    }
  }}>
    {Object.entries(toolPolicy.modes).map(([key, text]) => <option value={key}>{text}</option>)}
  </select>;
}

/** One of the computer's own settings, on or off. `said`: what turning it on means. */
function DeviceSwitch({ name, label, on, said, onRefresh, onToast }: { name: 'limit_auto' | 'auto_approve'; label: string; on: boolean; said?: string } & Pick<Props, 'onRefresh' | 'onToast'>) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  useEffect(() => setChosen(null), [on]);
  return <label class="kv">
    <span>{label}</span>
    <input type="checkbox" aria-label={label} checked={chosen ?? on} onChange={async e => {
      const value = e.currentTarget.checked;
      setChosen(value);
      try { await setSwitch(name, value); if (value && said) onToast?.(said); onRefresh(); }
      catch { setChosen(null); onToast?.('设置未保存，请检查连接并更新电脑端和中转', true); }
    }} />
  </label>;
}

export function SettingsDialog({ device, skin, syncHealth, onSkin, onToast, onRefresh, onClose }: Props) {
  const [routes, setRoutes] = useState<RouteEntry[]>(device?.routes || []);
  const [loadingRoutes, setLoadingRoutes] = useState(false);
  const [copiedUrl, setCopiedUrl] = useState('');
  const [updating, setUpdating] = useState(false);
  const [days, setDays] = useState<number | null>(null);
  useEffect(() => setDays(null), [device?.auto_archive, device?.environment_id]);
  const [, setDiagTick] = useState(0);
  const desktop = typeof (window as any).chrome?.webview?.postMessage === 'function';
  const canRemoteUpdate = Boolean(device?.features?.includes('update'));
  const rpcDiag = getConsoleRpcHub(API_BASE).getDiagnostics();
  const mdStats = getMarkdownCacheStats();
  const mdTotal = mdStats.hits + mdStats.misses;
  const mdHitRate = mdTotal > 0 ? `${Math.round((mdStats.hits / mdTotal) * 100)}%` : '—';
  const outboxCount = chatOutbox.items.length;

  const reloadRoutes = () => {
    setLoadingRoutes(true);
    fetchRoutesInfo()
      .then((res) => setRoutes((res.routes as RouteEntry[]) || []))
      .catch(() => {})
      .finally(() => setLoadingRoutes(false));
  };

  useEffect(() => {
    reloadRoutes();
  }, []);

  const copyRoute = async (url: string) => {
    if (await window.RemoteCopy(url)) {
      setCopiedUrl(url);
      onToast?.('已复制连接地址');
      window.setTimeout(() => setCopiedUrl((cur) => (cur === url ? '' : cur)), 1600);
    } else {
      onToast?.('复制失败，请手动选择复制', true);
    }
  };

  const triggerUpdate = async () => {
    if (updating) return;
    if (desktop) {
      postDesktopMessage('check-update');
      onToast?.('正在检查更新…');
      return;
    }
    if (!canRemoteUpdate) return;
    setUpdating(true);
    try {
      await terminalOp({ action: 'update' });
      onToast?.('已通知电脑端检查并安装更新');
    } catch (err: any) {
      onToast?.(err?.message || '检查更新失败', true);
    } finally {
      setUpdating(false);
    }
  };

  const quotas = (device?.quotas || []).filter((q) => q.windows?.length || q.billing || q.why);
  const policy = device?.tool_policy || {};

  return (
    <Dialog title="设置" wide onClose={onClose}>
      <section class="set-sec">
        <h3>外观</h3>
        <div class="skins">
          {SKINS.map((s) => (
            <button key={s.id} type="button" data-choice={s.id} aria-pressed={skin === s.id} class={`skin${skin === s.id ? ' on' : ''}`} onClick={() => onSkin(s.id)}>
              <span class="skin-pic" aria-hidden="true">
                <span style={{ background: s.side }} />
                <span style={{ background: s.main }}>
                  <i style={{ background: s.ink }} />
                </span>
              </span>
              <span>{s.label}</span>
            </button>
          ))}
        </div>
        <p class="muted small">与手机 App 使用同一套配色。</p>
      </section>

      <section class="set-sec">
        <div class="set-sec-head">
          <h3>电脑端与更新</h3>
          {device?.newer ? <span class="rec-tag is-recent">有新版本 v{device.newer}</span> : null}
        </div>
        {device?.version && (
          <div class="kv">
            <span>当前电脑端版本</span>
            <strong>v{device.version}</strong>
          </div>
        )}
        <div class="row-btns">
          {(desktop || canRemoteUpdate) && (
            <button
              type="button"
              class={`btn ${device?.newer ? 'primary' : 'quiet'} small`}
              disabled={updating}
              onClick={triggerUpdate}
            >
              {updating ? '正在检查…' : device?.newer ? `立即更新到 v${device.newer}` : '检查更新'}
            </button>
          )}
          {desktop && (
            <button type="button" class="btn quiet small" onClick={() => postDesktopMessage('open-settings')}>
              后台设置
            </button>
          )}
          {desktop && (
            <button type="button" class="btn quiet small" onClick={() => postDesktopMessage('open-classic')}>
              手机扫码连接
            </button>
          )}
        </div>
      </section>

      <section class="set-sec">
        <div class="set-sec-head">
          <h3>连接线路</h3>
          <button type="button" class="link-btn" disabled={loadingRoutes} onClick={reloadRoutes}>
            {loadingRoutes ? '刷新中…' : '刷新'}
          </button>
        </div>
        {routes.length > 0 ? (
          <div class="routes">
            {routes.map((r) => (
              <div key={r.url} class="route">
                <span class="chip soft">{ROUTE[r.kind] || r.kind}</span>
                <code title={r.url}>{r.url}</code>
                <button type="button" class="link-btn route-copy" onClick={() => copyRoute(r.url)}>
                  {copiedUrl === r.url ? '已复制' : '复制'}
                </button>
              </div>
            ))}
          </div>
        ) : (
          <p class="muted small">暂未检测到可用连接线路，可点击“手机扫码连接”或“后台设置”配置。</p>
        )}
      </section>

      {device?.features?.includes('tidy') && <section class="set-sec">
        <h3>任务</h3>
        <label class="kv">
          <span>已完成自动归档</span>
          <select aria-label="已完成自动归档" value={String(days ?? device.auto_archive ?? 1)} onChange={async e => {
            const value = Number(e.currentTarget.value);
            setDays(value);
            try { await setAutoArchive(value); onRefresh(); }
            catch { setDays(null); onToast?.('设置未保存，请检查连接并更新电脑端和中转', true); }
          }}>
            <option value="0">关</option><option value="1">1 天后</option><option value="3">3 天后</option><option value="7">7 天后</option>
          </select>
        </label>
      </section>}

      <section class="set-sec">
        <h3>{Object.keys(policy).length ? 'AI 工具使用方式' : 'AI 工具'}</h3>
        {Object.keys(policy).length ? (
          <div class="settings-tool-policy">
            {device?.features?.includes('auto-approve') && <DeviceSwitch name="auto_approve" label="权限确认自动同意" on={!!device.auto_approve}
              said="已开启：完整权限的对话不再询问，包括删除文件和运行命令" onRefresh={onRefresh} onToast={onToast} />}
            {device?.features?.includes('limit-handover') && <DeviceSwitch name="limit_auto" label="额度用尽自动转交" on={!!device.limit_auto} onRefresh={onRefresh} onToast={onToast} />}
            {Object.entries(policy).map(([name, value]) => {
              return <div class="kv" key={name}>
                <span>{toolLabel(name)} · {toolPolicy.states[value.state]}</span>
                <ToolModeSelect name={name} mode={value.mode} onRefresh={onRefresh} onToast={onToast} />
              </div>;
            })}
          </div>
        ) : (
          <div class="chips">
            {(device?.tools || []).map((t) => (
              <span key={t} class="chip">
                <span class="tool-mark tiny" style={toolBadgeStyle(t)}>
                  {toolMeta(t).mono}
                </span>
                {toolLabel(t)}
              </span>
            ))}
          </div>
        )}
        {desktop && (
          <div class="row-btns">
            <button type="button" class="btn quiet small" onClick={() => postDesktopMessage('open-installer')}>
              安装更多工具
            </button>
          </div>
        )}
      </section>

      {quotas.length > 0 && (
        <section class="set-sec">
          <h3>额度与重置</h3>
          {quotas.map((q) => {
            const windows = primaryQuotaWindows(q);
            const billingText = formatQuotaBilling(q.billing);
            return (
              <div key={q.tool} class="quota-group">
                {windows.map((w) => {
                  const summary = summarizeToolQuota({ ...q, windows: [w] });
                  if (!summary) return null;
                  const { used, remaining, awaitingReset, resetText, shortReset } = summary;
                  return (
                    <div key={`${q.tool}:${w.name}`} class="quota">
                      <span class="quota-name">
                        <span>{w.group || toolLabel(q.tool)} · {quotaWindowName(w.name)}</span>
                        {resetText && <span class="quota-reset">{resetText}</span>}
                      </span>
                      {awaitingReset ? <span class="quota-n quota-sample">{shortReset}</span> : <>
                        <span class={`quota-bar${used >= 80 ? ' high' : used > 50 ? ' elevated' : ''}`}>
                          <span style={{ width: `${used}%` }} />
                        </span>
                        <span class="quota-n">{remaining > 0 && remaining < 1
                          ? `剩余${remainingLabel(remaining)}` : `已用 ${Number(used.toFixed(1))}%`}</span>
                      </>}
                    </div>
                  );
                })}
                {(billingText || (windows.length === 0 && q.why)) && (
                  <div class="quota-extra">
                    <span>{toolLabel(q.tool)}</span>
                    <span class="muted small">{billingText || '额度未知'}</span>
                  </div>
                )}
              </div>
            );
          })}
        </section>
      )}

      <section class="set-sec">
        <div class="set-sec-head">
          <h3>运行诊断</h3>
          <button
            type="button"
            class="link-btn"
            onClick={() => {
              getConsoleRpcHub(API_BASE).kickReconnect();
              (window as any).RemoteAiConsoleRefresh?.();
              setDiagTick((n) => n + 1);
              onToast?.('已触发同步与通道重连检查');
            }}
          >
            重新同步
          </button>
        </div>
        <div class="diag-grid">
          <div class="diag-cell">
            <span>实时通道</span>
            <strong>{rpcDiag.mode === 'ws-rpc-v2' ? 'WS RPC v2' : 'HTTP 回退'}</strong>
          </div>
          <div class="diag-cell">
            <span>最近同步</span>
            <strong>{syncHealth?.lastSyncAt ? formatRelativeTime(syncHealth.lastSyncAt) : '—'}</strong>
          </div>
          <div class="diag-cell">
            <span>重连 / 回退</span>
            <strong>{(syncHealth?.reconnectCount || 0)} / {rpcDiag.fallbackCount} 次</strong>
          </div>
          <div class="diag-cell">
            <span>待发 / 缓存</span>
            <strong>{outboxCount} 条 · {mdHitRate}</strong>
          </div>
        </div>
        {syncHealth?.lastError && <p class="muted small">最近连接提示：{syncHealth.lastError}</p>}
      </section>
    </Dialog>
  );
}
