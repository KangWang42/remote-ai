import { isChatTool } from './threads';
import { toolLabel, type DeviceInfo, type QuotaEntry, type QuotaWindow } from './types';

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

export function quotaLevelOf(used: number): QuotaLevel {
  if (used >= 99.5) return 'exhausted';
  if (used >= 90) return 'critical';
  if (used >= 75) return 'warn';
  return 'ok';
}

export function summarizeToolQuota(entry: QuotaEntry, nowMs = Date.now()): ToolQuotaSummary | null {
  const pool = primaryQuotaWindows(entry);
  if (pool.length === 0) return null;
  let tightest = pool[0];
  for (const w of pool) {
    if ((Number(w.used) || 0) > (Number(tightest.used) || 0)) tightest = w;
  }
  const used = Math.min(100, Math.max(0, Number(tightest.used) || 0));
  const remaining = Math.max(0, Math.round((100 - used) * 10) / 10);
  const reset = formatResetCountdown(tightest.resets, nowMs);
  return {
    tool: entry.tool,
    label: toolLabel(entry.tool),
    used: Math.round(used * 10) / 10,
    remaining,
    level: quotaLevelOf(used),
    windowLabel: quotaWindowName(tightest.name),
    resetsMs: reset.resetsMs,
    resetText: reset.full,
    shortReset: reset.short,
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
  return out.sort((a, b) => b.used - a.used);
}

export function pickHealthyPeerTool(
  currentTool: string,
  device: DeviceInfo | null,
  nowMs = Date.now(),
): { tool: string; label: string; remaining: number | null } | null {
  if (!device) return null;
  const features = device.features || [];
  const candidates = (device.tools || []).filter(
    (t) => t !== 'shell' && t !== currentTool && isChatTool(t, features),
  );
  if (candidates.length === 0) return null;
  const byTool = new Map<string, ToolQuotaSummary>();
  for (const s of summarizeAllQuotas(device, nowMs)) byTool.set(s.tool, s);

  let best: { tool: string; label: string; remaining: number | null; score: number } | null = null;
  for (const tool of candidates) {
    const q = byTool.get(tool);
    const rem = q ? q.remaining : null;
    if (rem !== null && rem < 15) continue;
    const score = rem ?? 70;
    if (!best || score > best.score) {
      best = { tool, label: toolLabel(tool), remaining: rem, score };
    }
  }
  return best ? { tool: best.tool, label: best.label, remaining: best.remaining } : null;
}

export function isQuotaErrorText(text?: string, failureKind?: string): boolean {
  if (failureKind === 'quota' || failureKind === 'rate_limit') return true;
  if (!text) return false;
  return /quota|rate.?limit|usage.?limit|429|额度|配额|限额|用完|上限/i.test(text);
}
