import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { workAction } from './api';
import type { ChainEntry, DeviceInfo, ScheduleEntry } from './types';

/** A failed request must not turn a populated list into an apparently empty one. */
export function useAutomations(device: DeviceInfo | null, online: boolean) {
  const [schedules, setSchedules] = useState<ScheduleEntry[]>([]);
  const [chains, setChains] = useState<ChainEntry[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const version = useRef(0);
  const hasWork = device?.features?.includes('work');
  const hasChains = device?.features?.includes('chains');

  const reload = useCallback(async () => {
    if (!online || (!hasWork && !hasChains)) return;
    const request = ++version.current;
    setLoading(true);
    const [scheduled, chained] = await Promise.allSettled([
      hasWork ? workAction<{ schedules: ScheduleEntry[] }>('schedules') : { schedules: [] },
      hasChains ? workAction<{ chains: ChainEntry[] }>('chains') : { chains: [] },
    ]);
    if (request !== version.current) return;
    const failed: string[] = [];
    if (scheduled.status === 'fulfilled' && Array.isArray(scheduled.value?.schedules)) setSchedules(scheduled.value.schedules);
    else failed.push('定时任务');
    if (chained.status === 'fulfilled' && Array.isArray(chained.value?.chains)) setChains(chained.value.chains);
    else failed.push('对话接力');
    setErrors(failed);
    setLoading(false);
  }, [online, hasWork, hasChains]);

  useEffect(() => {
    setLoading(false);
    setErrors([]);
    if (online && !hasWork) setSchedules([]);
    if (online && !hasChains) setChains([]);
    void reload();
    return () => { version.current++; };
  }, [reload]);

  return { schedules, chains, loading, errors, reload };
}
