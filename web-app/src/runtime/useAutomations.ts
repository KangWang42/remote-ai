import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { workAction } from './api';
import type { ChainEntry, DeviceInfo, RobotEntry, ScheduleEntry } from './types';

/** A failed request must not turn a populated list into an apparently empty one. */
export function useAutomations(device: DeviceInfo | null, online: boolean) {
  const [schedules, setSchedules] = useState<ScheduleEntry[]>([]);
  const [chains, setChains] = useState<ChainEntry[]>([]);
  const [robots, setRobots] = useState<RobotEntry[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const version = useRef(0);
  const hasWork = device?.features?.includes('work');
  const hasChains = device?.features?.includes('chains');
  const hasRobots = device?.features?.includes('robots');

  const reload = useCallback(async () => {
    if (!online || (!hasWork && !hasChains && !hasRobots)) return;
    const request = ++version.current;
    setLoading(true);
    const [scheduled, chained, standing] = await Promise.allSettled([
      hasWork ? workAction<{ schedules: ScheduleEntry[] }>('schedules') : { schedules: [] },
      hasChains ? workAction<{ chains: ChainEntry[] }>('chains') : { chains: [] },
      hasRobots ? workAction<{ robots: RobotEntry[] }>('robots') : { robots: [] },
    ]);
    if (request !== version.current) return;
    const failed: string[] = [];
    if (scheduled.status === 'fulfilled' && Array.isArray(scheduled.value?.schedules)) setSchedules(scheduled.value.schedules);
    else failed.push('定时提问');
    if (chained.status === 'fulfilled' && Array.isArray(chained.value?.chains)) setChains(chained.value.chains);
    else failed.push('对话接力');
    if (standing.status === 'fulfilled' && Array.isArray(standing.value?.robots)) setRobots(standing.value.robots);
    else failed.push('自动任务');
    setErrors(failed);
    setLoading(false);
  }, [online, hasWork, hasChains, hasRobots]);

  useEffect(() => {
    setLoading(false);
    setErrors([]);
    if (online && !hasWork) setSchedules([]);
    if (online && !hasChains) setChains([]);
    if (online && !hasRobots) setRobots([]);
    void reload();
    return () => { version.current++; };
  }, [reload]);

  return { schedules, chains, robots, loading, errors, reload };
}
