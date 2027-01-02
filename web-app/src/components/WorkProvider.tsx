import { createContext, type ComponentChildren } from 'preact';
import { useContext, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { useAutomations } from '../runtime/useAutomations';
import { buildWork } from '../runtime/work';
import type { ThreadModel } from '../runtime/threads';
import { workAction } from '../runtime/api';
import type { Tidy } from '../runtime/tidy';
import type { DeviceInfo, Team } from '../runtime/types';

const WorkContext = createContext<(ReturnType<typeof buildWork> & ReturnType<typeof useAutomations> & { tidy: Tidy }) | null>(null);
export const useWork = () => useContext(WorkContext)!;

export function WorkProvider({ device, online, model, home, tidy, tidied, seen, children }: {
  device: DeviceInfo | null; online: boolean; model: ThreadModel; home: boolean; tidy: Tidy; tidied: number; seen: Record<string, number>; children: ComponentChildren;
}) {
  const tasks = useAutomations(device, online);
  const { robots, reload, loading } = tasks;
  const wasHome = useRef(home);
  useEffect(() => {
    if (home && !wasHome.current) void reload();
    wasHome.current = home;
  }, [home, reload]);
  const working = robots.some(r => r.state !== 'idle' || r.last?.state === 'running');
  useEffect(() => {
    if (!online || !device?.features?.includes('robots') || loading) return;
    const refresh = () => { if (!document.hidden) void reload(); };
    const timer = window.setInterval(refresh, working ? 5000 : 30000);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [online, working, loading, reload]);
  // The overview carries counts. Fetch one batch of task rows and reports per changed overview.
  const cards = device?.team_cards;
  const revision = JSON.stringify(cards?.map(t => [t.id, t.updated, t.status, t.state, t.phase, t.task_counts, t.waiting_question, t.note]));
  const [details, setDetails] = useState<Map<string, Team>>(new Map());
  useEffect(() => {
    if (!online || !cards?.length || !device?.features?.includes('teams')) return;
    let live = true;
    workAction<{teams: Team[]}>('teams').then(({teams}) => {
      if (live && Array.isArray(teams)) setDetails(new Map(teams.map(t => [t.id, t])));
    }).catch(() => { /* Saved child sessions are still available offline. */ });
    return () => { live = false; };
  }, [online, revision, device?.environment_id]);
  const work = useMemo(() => buildWork((cards || []).map(card => {
    const full = details.get(card.id);
    if (!full) return card;
    const changed = full.state !== card.state || full.phase !== card.phase;
    return { ...full, ...card, goal:full.goal || card.goal, log: changed ? undefined : full.log,
      tasks: changed ? undefined : full.tasks };
  }), robots, model, device?.auto_archive ?? 1, tidy, seen), [cards, details, robots, model, device?.auto_archive, tidied, seen]);
  return <WorkContext.Provider value={{ ...tasks, ...work, tidy }}>{children}</WorkContext.Provider>;
}
