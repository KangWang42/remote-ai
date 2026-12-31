import { formatExactTime } from './time';

/** When something the computer does by itself is due (a scheduled question, a robot): once, daily at an hour, or at an interval. */
export interface Timing {
  kind: 'once' | 'daily' | 'every';
  time?: string;
  at?: number;
  minutes?: number;
  days?: number[];
  on: boolean;
  next?: number;
}

const DAY_NAMES: Record<number, string> = { 1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日' };

export function formatTimingRule(s: Timing): string {
  if (s.kind === 'every') {
    const mins = s.minutes || 0;
    if (mins >= 1440 && mins % 1440 === 0) return `每 ${mins / 1440} 天`;
    if (mins >= 60 && mins % 60 === 0) return `每 ${mins / 60} 小时`;
    return `每隔 ${mins} 分钟`;
  }
  if (s.kind === 'daily') {
    const days = s.days || [];
    let dayLabel = '每天';
    if (days.length === 5 && days.join(',') === '1,2,3,4,5') dayLabel = '工作日';
    else if (days.length === 2 && days.join(',') === '6,7') dayLabel = '周末';
    else if (days.length > 0 && days.length < 7) dayLabel = days.map((d) => DAY_NAMES[d] || String(d)).join('、');
    return `${dayLabel} ${s.time || ''}`.trim();
  }
  return s.at ? `单次 · ${formatExactTime(s.at)}` : '单次执行';
}

export function formatNextDue(ms?: number, now = Date.now()): string {
  if (!ms || ms <= 0) return '未排期';
  const diff = ms - now;
  if (diff <= 0) return '即将执行';
  const mins = Math.round(diff / 60000);
  if (mins < 1) return '1 分钟内';
  if (mins < 60) return `${mins} 分钟后`;
  const hours = Math.floor(mins / 60);
  const rem = mins % 60;
  if (hours < 24) return rem > 0 ? `${hours} 小时 ${rem} 分后` : `${hours} 小时后`;
  return formatExactTime(ms);
}

/** The fields the computer takes for one's timing, of its kind only. */
export function timingItem(s: Timing): Record<string, unknown> {
  const item: Record<string, unknown> = { kind: s.kind, on: s.on };
  if (s.kind === 'daily') {
    item.time = s.time || '09:30';
    if (s.days && s.days.length > 0 && s.days.length < 7) item.days = s.days;
  } else if (s.kind === 'every') item.minutes = s.minutes || 60;
  else item.at = s.at;
  return item;
}
