import { formatRelativeTime, normalizeMs } from './time';
import { isChatTool } from './threads';
import { toolPolicy, toolLabel, type DeviceInfo, type QuotaBilling, type QuotaEntry, type QuotaWindow } from './types';

export type QuotaLevel = 'ok' | 'warn' | 'critical' | 'exhausted';

export interface ToolQuotaSummary {
  tool: string;
  label: string;
  used: number;
  remaining: number;
  level: QuotaLevel;
  windowLabel: string;
  resetsMs: number;
  resetText: string;
  shortReset: string;
  billingText?: string;
  why?: string;
  hasWindows: boolean;
  awaitingReset?: boolean;
  note?: string;
}

const WINDOWS: Record<string, string> = {
  five_hour: '5 小时',
  seven_day: '本周',
};

export function quotaWindowName(name: string): string {
  if (WINDOWS[name]) return WINDOWS[name];
  if (/_five_hour$/.test(name)) return '5 小时';
  if (/_seven_day$/.test(name)) return '本周';
  const minutes = /^(\d+)m$/.exec(name);
  if (minutes) {
    const mins = Number(minutes[1]);
    return mins >= 1440 ? `${Math.round(mins / 1440)} 天` : `${Math.round(mins / 60)} 小时`;
  }
  return name;
}

export function formatQuotaBilling(billing?: QuotaBilling | null): string {
  if (!billing || !billing.type) return '';
  if (billing.type === 'api') {
    if (billing.balance !== undefined && billing.balance !== null && String(billing.balance).trim() !== '') {
      const unit = billing.unit ? ` ${billing.unit}` : '';
      return `API 余额 ${billing.balance}${unit}`;
    }
    return 'API 按量计费';
  }
  if (billing.type === 'credits') {
    if (billing.unlimited) return '额外额度无上限';
    if (billing.balance !== undefined && billing.balance !== null && String(billing.balance).trim() !== '') {
      const unit = billing.unit ? ` ${billing.unit}` : '';
      return `额外额度 ${billing.balance}${unit}`;
    }
    return '含额外额度';
  }
  return '';
}

export function normalizeResetMs(raw?: number): number {
  if (!raw || !Number.isFinite(raw) || raw <= 0) return 0;
  return raw < 1e12 ? Math.round(raw * 1000) : Math.round(raw);
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

export function formatResetCountdown(resetsRaw?: number, nowMs = Date.now()): { full: string; short: string; resetsMs: number } {
  const resetsMs = normalizeResetMs(resetsRaw);
  if (!resetsMs) return { full: '', short: '', resetsMs: 0 };
  const diff = resetsMs - nowMs;
  if (diff <= 0) return { full: '已到重置时间', short: '已可重置', resetsMs };

  const d = new Date(resetsMs);
  const clock = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const mins = Math.max(1, Math.round(diff / 60_000));
  if (mins < 60) {
    return { full: `${mins} 分钟后重置 (${clock})`, short: `${mins} 分后重置`, resetsMs };
  }
  const hours = Math.floor(mins / 60);
  const rem = mins % 60;
  if (hours < 24) {
    const rel = rem > 0 ? `${hours} 小时 ${rem} 分` : `${hours} 小时`;
    return { full: `${rel}后重置 (${clock})`, short: `${hours}h${rem ? `${rem}m` : ''}后重置`, resetsMs };
  }
  const days = Math.floor(hours / 24);
  const remH = hours % 24;
  const dateClock = `${d.getMonth() + 1}/${d.getDate()} ${clock}`;
  return {
    full: `${days} 天${remH ? ` ${remH} 小时` : ''}后重置 (${dateClock})`,
    short: `${dateClock} 重置`,
    resetsMs,
  };
}

export function primaryQuotaWindows(entry: QuotaEntry): QuotaWindow[] {
  const all = entry.windows || [];
  const main = all.filter((w) => !w.group);
  return main.length > 0 ? main : all;
}

export function remainingLabel(remaining: number): string {
  return remaining > 0 && remaining < 1 ? '不足 1%' : `${Math.round(remaining)}%`;
}

export function quotaLevelOf(used: number): QuotaLevel {
  if (used >= 100) return 'exhausted';
  if (used >= 90) return 'critical';
  if (used >= 75) return 'warn';
  return 'ok';
}

export function summarizeToolQuota(entry: QuotaEntry, nowMs = Date.now()): ToolQuotaSummary | null {
  const windows = primaryQuotaWindows(entry);
  const at = normalizeMs(entry.at);
  const pool = windows.filter((w) => {
    const reset = normalizeResetMs(w.resets);
    return !reset || reset > nowMs || reset <= at;
  });
  const awaitingReset = windows.length > 0 && !pool.length;
  const billingText = formatQuotaBilling(entry.billing);
  const why = awaitingReset ? '等待额度更新' : entry.why ? '额度未知' : '';
  if (pool.length === 0) {
    if (!billingText && !why) return null;
    return {
      tool: entry.tool,
      label: toolLabel(entry.tool),
      used: 0,
      remaining: 100,
      level: 'ok',
      windowLabel: billingText ? 'API' : '状态',
      resetsMs: 0,
      awaitingReset,
      resetText: awaitingReset ? why : '',
      shortReset: awaitingReset && at ? `${formatRelativeTime(at, nowMs)}采集` : '',
      billingText: billingText || undefined,
      why: why || undefined,
      hasWindows: false,
      note: entry.note,
    };
  }
  let tightest = pool[0];
  for (const w of pool) {
    if ((Number(w.used) || 0) > (Number(tightest.used) || 0)) tightest = w;
  }
  const used = Math.min(100, Math.max(0, Number(tightest.used) || 0));
  const remaining = 100 - used;
  const reset = formatResetCountdown(tightest.resets, nowMs);
  return {
    tool: entry.tool,
    label: toolLabel(entry.tool),
    used,
    remaining,
    level: quotaLevelOf(used),
    windowLabel: quotaWindowName(tightest.name),
    resetsMs: reset.resetsMs,
    resetText: reset.full,
    shortReset: reset.short,
    billingText: billingText || undefined,
    why: why || undefined,
    hasWindows: true,
    note: entry.note,
  };
}

export function summarizeAllQuotas(device: DeviceInfo | null, nowMs = Date.now()): ToolQuotaSummary[] {
  const list = device?.quotas || [];
  const out: ToolQuotaSummary[] = [];
  for (const q of list) {
    const s = summarizeToolQuota(q, nowMs);
    if (s) out.push(s);
  }
  return out.sort((a, b) => Number(b.hasWindows) - Number(a.hasWindows) || b.used - a.used);
}

export function pickHealthyPeerTool(
  currentTool: string,
  device: DeviceInfo | null,
  nowMs = Date.now(),
): { tool: string; label: string; remaining: number | null; billingText?: string } | null {
  if (!device) return null;
  const features = device.features || [];
  const candidates = (device.tools || []).filter(
    (t) => t !== 'shell' && t !== currentTool && toolPolicy.automatic(device, t) && isChatTool(t, features),
  );
  if (candidates.length === 0) return null;
  const byTool = new Map(device.quotas?.map((entry) => [entry.tool, entry]));

  let best: { tool: string; label: string; remaining: number | null; billingText?: string; score: number } | null = null;
  for (const tool of candidates) {
    const entry = byTool.get(tool);
    if (!device.tool_policy?.[tool] && /登录|未安装|不可用|已停用|已禁用|已用完|已耗尽|not (?:logged in|installed)|unavailable|disabled/i.test(entry?.why || '')) continue;
    const q = entry && summarizeToolQuota(entry, nowMs);
    const billing = entry?.billing;
    const balance = String(billing?.balance ?? '').trim();
    if (!q?.hasWindows && !billing?.unlimited && balance && Number(balance) <= 0) continue;
    const rem = q && q.hasWindows ? q.remaining : null;
    if (rem !== null && rem <= 0.5) continue;
    // A billing mode alone says nothing about the available balance.
    const score = rem ?? (billing?.unlimited || Number(balance) > 0 ? 1 : 0);
    if (!best || score > best.score) {
      best = { tool, label: toolLabel(tool), remaining: rem, billingText: q?.billingText, score };
    }
  }
  return best ? { tool: best.tool, label: best.label, remaining: best.remaining, billingText: best.billingText } : null;
}

export function isQuotaErrorText(text?: string, failureKind?: string): boolean {
  if (failureKind === 'quota' || failureKind === 'rate_limit') return true;
  if (!text) return false;
  return /quota|rate.?limit|usage.?limit|429|额度|配额|限额|用完|上限/i.test(text);
}
