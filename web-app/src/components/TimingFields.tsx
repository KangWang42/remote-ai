import { useState } from 'preact/hooks';
import type { Timing } from '../runtime/timing';

const WEEKDAYS: Array<[number, string]> = [
  [1, '周一'],
  [2, '周二'],
  [3, '周三'],
  [4, '周四'],
  [5, '周五'],
  [6, '周六'],
  [7, '周日'],
];

function toLocalInput(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** The timing a form begins with: every kind has something to show when it is chosen. */
export function beginTiming(known?: Timing | null): Timing {
  return {
    kind: known?.kind || 'daily',
    on: known ? known.on : true,
    time: known?.time || '09:30',
    days: known?.days || [],
    minutes: known?.minutes || 60,
    at: known?.at && known.at > Date.now() ? known.at : Date.now() + 30 * 60 * 1000,
  };
}

/** What is wrong with it, in words, or nothing. */
export function timingProblem(t: Timing): string {
  if (t.kind === 'every' && !(Number.isInteger(t.minutes) && t.minutes! >= 5 && t.minutes! <= 10080)) return '间隔需在 5 分钟到 10080 分钟（7 天）之间';
  if (t.kind === 'once' && !(t.at! > Date.now())) return '请选择未来的执行时间';
  if (t.kind === 'daily' && !/^\d\d:\d\d$/.test(t.time || '')) return '请选择执行时间';
  return '';
}

interface Props {
  timing: Timing;
  /** Whether the days of the week may be chosen (the computer's program knows them). */
  days: boolean;
  onChange: (next: Timing) => void;
}

/** The part of a form that chooses when: daily (on chosen days), at an interval, or once. */
export function TimingFields({ timing, days: supportsDays, onChange }: Props) {
  const [minutes, setMinutes] = useState(String(timing.minutes || 60));
  const { kind } = timing;
  const days = timing.days || [];
  const change = (part: Partial<Timing>) => onChange({ ...timing, ...part });

  return (
    <>
      <div class="field">
        <span>触发频率</span>
        <div class="seg">
          {(
            [
              ['daily', '每天定时'],
              ['every', '固定间隔'],
              ['once', '单次执行'],
            ] as const
          ).map(([id, label]) => (
            <button key={id} type="button" class={kind === id ? 'on' : ''} aria-pressed={kind === id} onClick={() => change({ kind: id })}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {kind === 'daily' && (
        <>
          <label class="field">
            <span>执行时间</span>
            <input type="time" value={timing.time} onInput={(e) => change({ time: (e.target as HTMLInputElement).value })} />
          </label>
          {supportsDays && (
            <div class="field">
              <span>重复星期（不选则每天执行）</span>
              <div class="day-chips">
                {WEEKDAYS.map(([num, label]) => (
                  <button
                    key={num}
                    type="button"
                    class={`chip${days.includes(num) ? ' on' : ''}`}
                    aria-pressed={days.includes(num)}
                    onClick={() => change({ days: days.includes(num) ? days.filter((d) => d !== num) : [...days, num].sort((a, b) => a - b) })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          )}
        </>
      )}

      {kind === 'every' && (
        <label class="field">
          <span>间隔分钟数（5 – 10080）</span>
          <input
            type="number"
            min={5}
            max={10080}
            value={minutes}
            onInput={(e) => {
              const typed = (e.target as HTMLInputElement).value;
              setMinutes(typed);
              change({ minutes: Number.parseInt(typed, 10) });
            }}
          />
        </label>
      )}

      {kind === 'once' && (
        <label class="field">
          <span>执行时间</span>
          <input
            type="datetime-local"
            value={toLocalInput(timing.at || Date.now())}
            onInput={(e) => {
              const at = Date.parse((e.target as HTMLInputElement).value);
              if (Number.isFinite(at)) change({ at });
            }}
          />
        </label>
      )}
    </>
  );
}
