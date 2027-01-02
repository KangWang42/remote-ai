import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { formatExactTime, formatRelativeTime } from '../runtime/time';
import type { Thread, ThreadModel } from '../runtime/threads';
import { OPEN_PROJECT, projectName, type DeviceInfo, type RobotEntry, type TeamCardEntry } from '../runtime/types';
import { useOrderHeldWhileEngaged } from '../runtime/uiPrimitives';
import { workTitle, type WorkItem } from '../runtime/work';
import { RobotDialog } from './Robots';
import { SearchResults } from './SearchResults';
import { useWork } from './WorkProvider';

interface Props {
  device: DeviceInfo | null;
  model: ThreadModel;
  selectedKey: string;
  teamOpen: string;
  activeNav: boolean;
  connected: boolean;
  route: string;
  onOpen: (t: Thread) => void;
  onWorkMenu: (item: WorkItem, e: MouseEvent) => void;
  onThreadMenu: (t: Thread, e: MouseEvent) => void;
  onProjectMenu: (name: string, e: MouseEvent) => void;
  onOpenTeam: (card: TeamCardEntry) => void;
  onNew: (dir?: string) => void;
  onTeam: () => void;
  onAddProject: () => void;
  onSettings: () => void;
  onHome: () => void;
  onPalette: () => void;
}

const SHOWN = 5;

/** The way to the tasks, and every project with what is in it. What is to be done about them is on the task page. */
export function Sidebar(p: Props) {
  const [query, setQuery] = useState('');
  const [folded, setFolded] = useState<Record<string, boolean>>(() => loadMap(FOLD_KEY));
  const [more, setMore] = useState<Record<string, number>>({});
  const [editing, setEditing] = useState<RobotEntry>();
  const [engaged, setEngaged] = useState(false);
  const searchBox = useRef<HTMLInputElement>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const { items, owner, counts, reload, tidy } = useWork();
  const ordered = useOrderHeldWhileEngaged(items, item => item.key, engaged);
  const q = query.trim().toLowerCase();
  const found = useMemo((): Array<WorkItem | Thread> | null => {
    if (!q) return null;
    const terms = q.split(/\s+/);
    const tasks = items.filter(i => (!i.thread || i.archived) &&
      terms.every(term => [i.title, i.goal, i.project, i.tool, i.team?.id].join('\n').toLowerCase().includes(term)));
    const keys = new Set(tasks.map(i => i.key));
    return [...tasks, ...p.model.search(q).filter(t => !keys.has(t.key) && !tidy.hides(t.key) && !tidy.hides(owner.get(t.key)?.key || ''))];
  }, [p.model, items, q]);
  const projects = useMemo(() => {
    const map = new Map<string, WorkItem[]>(p.model.projects.map(g => [g.name, []]));
    for (const item of ordered) {
      if (RemoteWork.shelved(item)) continue;
      if (!map.has(item.project)) map.set(item.project, []);
      map.get(item.project)!.push(item);
    }
    const loose = map.get('');
    if (loose) { map.delete(''); map.set('', loose); }
    return [...map];
  }, [ordered, p.model.projects]);
  const toggle = (name: string) => setFolded(prev => {
    const next = { ...prev, [name]: !prev[name] };
    try { localStorage.setItem(FOLD_KEY, JSON.stringify(next)); } catch { /* lasts as long as the page */ }
    return next;
  });

  const openWork = (item: WorkItem) => item.team ? p.onOpenTeam(item.team) : item.robot ? setEditing(item.robot) : p.onOpen(item.thread!);
  const line = (one: WorkItem | Thread, wide = false) => {
    const item = 'runtime' in one ? owner.get(one.key) : one;
    const thread = 'runtime' in one ? one : one.thread;
    const own = item && (item === one || item.thread === thread);       // (a member of a collaboration has no state of its own here)
    const title = own ? item.title : workTitle(one.title);
    const active = thread ? p.selectedKey === thread.key : p.teamOpen === item?.team?.id;
    const status = item?.archived ? 'archived' : own && item.status || 'quiet';
    const go = () => thread ? p.onOpen(p.model.byKey.get(thread.waitingTask || '') || thread) : openWork(item!);
    const where = one.project ? projectName(one.project) : '';
    return <button key={one.key} type="button" class={`th-row${active ? ' active' : ''}`} data-status={status} aria-current={active ? 'page' : undefined}
      title={`${title}${one.at ? ` · ${formatExactTime(one.at)}` : ''}`} onClick={go}
      onContextMenu={e => { e.preventDefault(); if (own) p.onWorkMenu(item, e); else p.onThreadMenu(thread!, e); }}>
      <span class="state-dot" aria-hidden="true" />
      <span class="th-main">
        <span class="th-title">{title}</span>
        {wide && <span class="th-sub">{[where, own ? '' : item && `属于：${item.title}`, item?.archived ? '已归档' : ''].filter(Boolean).join(' · ') || '未归项目'}</span>}
      </span>
      <span class="th-time">{one.at ? formatRelativeTime(one.at, now).replace(/^\d{4}-/, '') : ''}</span>
    </button>;
  };

  return (
    <aside class="sidebar" data-focus-region="sidebar" data-console-idle={query ? 'keep' : undefined}>
      <div class="side-top">
        <div class="side-brand-row">
          <button type="button" class="brand" onClick={p.onHome} title="返回任务 (Ctrl+0)">
            <img class="brand-mark" src="../apple-touch-icon.png" alt="" />
            <span class="brand-name">Remote AI</span>
          </button>
          <button type="button" class="kbd-trigger" onClick={p.onPalette} title="快速跳转与命令 (Ctrl+K)"><kbd>Ctrl K</kbd></button>
        </div>
        <div class="new-row">
          <button type="button" class="new-btn" onClick={() => p.onNew()} title="新建对话 (Ctrl+N)"><Plus /><span>新建对话</span></button>
          <button type="button" class="team-btn" aria-haspopup="dialog" title="发起 Agent (Ctrl+Shift+N)" onClick={p.onTeam}>Agent</button>
        </div>
        <nav class="side-nav" aria-label="工作区导航">
          <button type="button" class={`nav-item${p.activeNav ? ' on' : ''}`} aria-current={p.activeNav ? 'page' : undefined} onClick={p.onHome}>
            <HomeIcon />
            <span class="nav-label">任务</span>
            {counts.waiting > 0 && <span class="nav-badge is-bad" title={`${counts.waiting} 项等我拍板`}>{counts.waiting}</span>}
          </button>
        </nav>
        <div class="side-search-wrap">
          <SearchIcon />
          <input
            ref={searchBox}
            type="search"
            name="rcli-sidebar-search"
            class="side-search"
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            spellcheck={false}
            aria-label="搜索对话、项目、工具或消息"
            placeholder="搜索"
            value={query}
            onInput={(e) => setQuery(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.isComposing || e.keyCode === 229) return;
              if (e.key === 'Escape' && query) {
                e.preventDefault();
                setQuery('');
              } else if (found?.length && e.key === 'Enter') {
                e.preventDefault();
                const first = found[0];
                if ('runtime' in first) p.onOpen(first); else openWork(first);
              } else if (found?.length && e.key === 'ArrowDown') {
                e.preventDefault();
                e.currentTarget.closest('aside')?.querySelector<HTMLElement>('.search-scroll .th-row')?.focus();
              }
            }}
          />
          {query && <button type="button" class="search-clear" aria-label="清除搜索" title="清除搜索 (Esc)"
            onClick={() => { setQuery(''); searchBox.current?.focus(); }}>×</button>}
        </div>
      </div>

      {found ? (
        <SearchResults key={q} items={found} onReturn={() => searchBox.current?.focus()} renderRow={(t) => line(t, true)} />
      ) : (
        <div class="side-scroll" onPointerEnter={() => setEngaged(true)} onPointerLeave={() => setEngaged(false)} onPointerDown={() => setEngaged(true)}>
          <div class="side-label"><span>项目</span>
            <button type="button" class="proj-act" title="添加项目文件夹" aria-label="添加项目文件夹" onClick={p.onAddProject}><Plus /></button></div>
          {projects.map(([name, entries]) => {
            const closed = !!folded[name];
            const most = more[name] || SHOWN;
            const title = name ? projectName(name) : entries.every(i => i.team?.auto_dir || i.robot?.auto_dir) ? OPEN_PROJECT : '未归项目';
            return <section key={name} class="proj">
              <div class="proj-head" onContextMenu={e => { if (name) { e.preventDefault(); p.onProjectMenu(name, e); } }}>
                <button type="button" class="proj-toggle" aria-expanded={!closed} onClick={() => toggle(name)} title={name || title}>
                  <span class={`fold${closed ? '' : ' open'}`} aria-hidden="true" />
                  <span class="proj-name">{title}</span>
                </button>
                {name && <>
                  <button type="button" class="proj-act" title={`在 ${name} 中新建对话`} onClick={() => p.onNew(name)}><Plus /></button>
                  <button type="button" class="proj-act" title="项目操作" onClick={e => p.onProjectMenu(name, e)}><Dots /></button>
                </>}
              </div>
              {!closed && <div class="proj-body">
                {entries.slice(0, most).map(item => line(item))}
                {entries.length > most && <button type="button" class="th-more" onClick={() => setMore(prev => ({ ...prev, [name]: most + 20 }))}>更早的 {entries.length - most} 个</button>}
              </div>}
            </section>;
          })}
          {!projects.length && <div class="side-empty">还没有项目</div>}
        </div>
      )}

      {editing && <RobotDialog device={p.device} editing={editing} onClose={() => setEditing(undefined)}
        onSaved={() => { setEditing(undefined); void reload(); }} />}
      <div class="side-foot">
        <button type="button" class="foot-btn" onClick={p.onSettings} title="外观、版本更新、连接与 AI 工具">
          <Gear />
          <span>设置</span>
          {p.device?.newer ? <span class="rec-tag is-recent">新版</span> : null}
        </button>
        <button type="button" class={`conn conn-btn ${p.connected && p.device?.online ? 'on' : 'off'}`} onClick={p.onSettings} title="查看连接线路与手机扫码配对">
          <span class="conn-dot" />
          {!p.connected ? '正在重连' : !p.device?.online ? '电脑离线' : p.device.enabled === false ? '远控已关闭' : p.route}
        </button>
      </div>
    </aside>
  );
}

const FOLD_KEY = 'rcli-console-folded-v1';
function loadMap(key: string): Record<string, boolean> {
  try { return JSON.parse(localStorage.getItem(key) || '{}') || {}; } catch { return {}; }
}

export const Plus = () => (
  <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true">
    <path d="M10 4.5v11M4.5 10h11" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
  </svg>
);
export const Dots = () => (
  <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true">
    <circle cx="4.5" cy="10" r="1.5" fill="currentColor" />
    <circle cx="10" cy="10" r="1.5" fill="currentColor" />
    <circle cx="15.5" cy="10" r="1.5" fill="currentColor" />
  </svg>
);
const Gear = () => (
  <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
    <circle cx="10" cy="10" r="2.6" fill="none" stroke="currentColor" stroke-width="1.6" />
    <path
      d="M10 2.8v2M10 15.2v2M2.8 10h2M15.2 10h2M4.9 4.9l1.4 1.4M13.7 13.7l1.4 1.4M4.9 15.1l1.4-1.4M13.7 6.3l1.4-1.4"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
    />
  </svg>
);
const SearchIcon = () => (
  <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true">
    <circle cx="8.8" cy="8.8" r="5" fill="none" stroke="currentColor" stroke-width="1.6" />
    <path d="m12.8 12.8 3.6 3.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
  </svg>
);
const HomeIcon = () => (
  <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
    <rect x="3" y="3" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5" />
    <rect x="11" y="3" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5" />
    <rect x="3" y="11" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5" />
    <rect x="11" y="11" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5" />
  </svg>
);
