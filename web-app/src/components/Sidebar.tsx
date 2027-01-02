import { useWork } from './WorkProvider';
import { groupLabel, workGroups, type WorkItem } from '../runtime/work';
import { RobotDialog } from './Robots';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { formatExactTime, formatRelativeTime, getRecencyTier } from '../runtime/time';
import { SearchResults } from './SearchResults';
import { PagedGrid } from './PagedGrid';
import {
  canArchive,
  canEnd,
  canStop,
  runtimeLabel,
  type Thread,
  type ThreadModel,
} from '../runtime/threads';
import { toolBadgeStyle, toolMeta, type DeviceInfo, type TeamCardEntry, type RobotEntry } from '../runtime/types';
import { useOrderHeldWhileEngaged } from '../runtime/uiPrimitives';

type SideFilter = 'all' | 'waiting' | 'running';
export type SideGroupMode = 'project' | 'status';

interface Props {
  device: DeviceInfo | null;
  model: ThreadModel;
  selectedKey: string;
  teamOpen: string;
  activeNav: boolean;
  groupMode: SideGroupMode;
  selectMode: boolean;
  picked: Record<string, boolean>;
  connected: boolean;
  route: string;
  onGroupMode: (mode: SideGroupMode) => void;
  onSelectMode: (on: boolean) => void;
  onOpen: (t: Thread) => void;
  onPick: (t: Thread, range: boolean, order?: string[]) => void;
  onPickMany: (keys: string[], mode?: 'replace' | 'add' | 'remove') => void;
  onClearPicked: () => void;
  onQuickEnd: (t: Thread) => void;
  onRequestBatchEnd: (threads: Thread[], title?: string) => void;
  onBatchAction: (action: 'stop' | 'read' | 'archive' | 'end', threads: Thread[]) => void;
  onThreadMenu: (t: Thread, e: MouseEvent) => void;
  onProjectMenu: (name: string, e: MouseEvent) => void;
  onOpenTeam: (card: TeamCardEntry) => void;
  onNew: (dir?: string) => void;
  onAddProject: () => void;
  onSeenAll: () => void;
  onSettings: () => void;
  onHome: () => void;
  onPalette: () => void;
}

const HISTORY_SHOWN = 5;

export function Sidebar(p: Props) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<SideFilter>('all');
  const [folded, setFolded] = useState<Record<string, boolean>>(() => loadMap(FOLD_KEY));
  const [filterFolded, setFilterFolded] = useState<Record<string, boolean>>({});
  const [statusFolded, setStatusFolded] = useState<Record<string, boolean>>(() => loadMap(STATUS_FOLD_KEY));
  const [more, setMore] = useState<Record<string, boolean>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [editing, setEditing] = useState<RobotEntry>();
  const [listEngaged, setListEngaged] = useState(false);
  const searchBox = useRef<HTMLInputElement>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const changeFilter = (next: SideFilter) => {
    setFilter(next);
    setFilterFolded({});
  };

  const { items, owner, counts, reload } = useWork();
  const ordered = useOrderHeldWhileEngaged(items, item => item.key, listEngaged);
  const matchesFilter = (t: Thread) => filter === 'all' || owner.get(t.key)?.status === filter;
  const q = query.trim().toLowerCase();
  const found = useMemo(() => {
    if (!q) return null;
    const tasks = items.filter(i => !i.thread && (filter === 'all' || i.status === filter) &&
      q.split(/\s+/).every(term => [i.title, i.goal, i.project, i.tool, i.team?.id].join('\n').toLowerCase().includes(term)));
    return [...tasks, ...p.model.search(q).filter(matchesFilter)];
  }, [p.model, items, q, filter]);
  const visible = useMemo(() => ordered.filter(i => !RemoteWork.shelved(i) && (filter === 'all' || i.status === filter)), [ordered, filter]);
  const byProject = useMemo(() => {
    const map = new Map<string, WorkItem[]>();
    for (const item of visible) {
      if (!map.has(item.project)) map.set(item.project, []);
      map.get(item.project)!.push(item);
    }
    return map;
  }, [visible]);

  const isProjectFolded = (name: string) => (filter === 'all' ? !!folded[name] : !!filterFolded[name]);

  const toggleFold = (name: string) => {
    if (filter === 'all') {
      setFolded((prev) => {
        const next = { ...prev, [name]: !prev[name] };
        saveMap(FOLD_KEY, next);
        return next;
      });
    } else {
      setFilterFolded((prev) => ({ ...prev, [name]: !prev[name] }));
    }
  };

  const toggleStatusFold = (key: string) => {
    setStatusFolded((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      saveMap(STATUS_FOLD_KEY, next);
      return next;
    });
  };

  const isIdleEndable = (t: Thread) => !t.busy && t.needs !== 'confirm';

  const pickedList = useMemo(() => p.model.all.filter((t) => p.picked[t.key]), [p.model.all, p.picked]);
  const pickingActive = p.selectMode || pickedList.length > 0;
  const pickedStoppable = useMemo(() => pickedList.filter((t) => canStop(t).ok).length, [pickedList]);
  const pickedArchivable = useMemo(() => pickedList.filter((t) => canArchive(t).ok).length, [pickedList]);
  const pickedEndable = useMemo(() => pickedList.filter((t) => canEnd(t).ok).length, [pickedList]);

  const allEndable = useMemo(() => p.model.all.filter((t) => t.runtime !== 'idle' && !t.team && !t.terminal?.robot && !t.record?.robot && canEnd(t).ok), [p.model.all]);
  const scopedThreads = useMemo(() => found ? found.filter((t): t is Thread => 'runtime' in t)
    : visible.flatMap(i => i.thread ? [i.thread] : i.children.filter(t => !t.child)), [visible, found]);
  const scopedEndable = useMemo(() => {
    if (!allEndable.length) return allEndable;
    if (scopedThreads === p.model.all) return allEndable;
    // Intersect via the small live-endable set instead of calling canEnd() on 5,000 history rows.
    if (scopedThreads.length > allEndable.length * 4) {
      const scopedKeys = new Set(scopedThreads.map((t) => t.key));
      return allEndable.filter((t) => scopedKeys.has(t.key));
    }
    const endableKeys = new Set(allEndable.map((t) => t.key));
    return scopedThreads.filter((t) => endableKeys.has(t.key));
  }, [scopedThreads, p.model.all, allEndable]);
  const scopedIdleEndable = useMemo(() => scopedEndable.filter(isIdleEndable), [scopedEndable]);
  const scopedActiveEndable = useMemo(() => scopedEndable.filter((t) => !isIdleEndable(t)), [scopedEndable]);

  const showLiveBar =
    !pickingActive &&
    (allEndable.length >= 2 || (filter === 'running' && scopedEndable.length >= 1));

  const groups: Thread[][] = [];
  const selectionOrder = () => {
    if (found) return scopedThreads.map(t => t.key);
    return groups.flatMap((items) => items.map((t) => t.key));
  };

  const exitSelectMode = () => {
    p.onClearPicked();
    p.onSelectMode(false);
  };

  const toggleGroupPicked = (items: Thread[]) => {
    if (items.length === 0) return;
    const allOn = items.every((t) => p.picked[t.key]);
    p.onPickMany(
      items.map((t) => t.key),
      allOn ? 'remove' : 'add',
    );
  };

  const groupCheck = (items: Thread[], label: string) => {
    if (!pickingActive || items.length === 0) return null;
    const count = items.filter((t) => p.picked[t.key]).length;
    const allOn = count === items.length;
    const partial = count > 0 && count < items.length;
    return (
      <button
        type="button"
        class={`grp-check${allOn ? ' on' : partial ? ' partial' : ''}`}
        aria-label={allOn ? `取消全选${label}` : `全选${label}（${items.length} 个）`}
        aria-pressed={allOn}
        title={allOn ? `取消全选 ${label}` : `全选 ${label}（${items.length} 个）`}
        onClick={(e) => {
          e.stopPropagation();
          toggleGroupPicked(items);
        }}
      >
        {allOn ? '✓' : partial ? '−' : ''}
      </button>
    );
  };

  const row = (t: Thread, opts: { withPreview?: boolean; showProject?: boolean } = {}) => {
    const { withPreview = false, showProject = false } = opts;
    const meta = toolMeta(t.tool);
    const active = p.selectedKey === t.key;
    const picked = !!p.picked[t.key];
    const item = owner.get(t.key);
    const paused = item?.thread === t && item.status === 'paused';
    const state = paused ? 'paused' : t.needs || (t.busy ? 'busy' : t.runtime !== 'idle' ? 'open' : 'idle');
    const tier = getRecencyTier(t.at, now);
    const todayHit = tier === 'recent' || tier === 'today';
    const exact = formatExactTime(t.at);
    const place = runtimeLabel(t);
    const projLabel = t.project || t.folder.split(/[\\/]/).pop() || '';
    const statusWord = t.needs
      ? NEED_WORD[t.needs]
      : t.busy
        ? '运行中'
        : t.runtime !== 'idle'
          ? `已打开${place ? ` · ${place}` : ''}`
          : '';
    const showSub =
      withPreview ||
      showProject ||
      Boolean(t.needs) ||
      t.busy ||
      t.runtime !== 'idle';
    const canQuickEnd = !pickingActive && canEnd(t).ok;

    return (
      <div
        key={t.key}
        class={`th-row-wrap${active ? ' active' : ''}${picked ? ' picked' : ''}${canQuickEnd ? ' has-end' : ''}${pickingActive ? ' is-selecting' : ''}`}
      >
        <button
          type="button"
          class={`th-row${active ? ' active' : ''}${picked ? ' picked' : ''}${todayHit ? ` is-${tier}` : ''}`}
          aria-current={active ? 'page' : undefined}
          aria-pressed={pickingActive ? picked : undefined}
          onClick={(e) => {
            if (pickingActive || e.ctrlKey || e.metaKey || e.shiftKey) {
              p.onPick(t, e.shiftKey, e.shiftKey ? selectionOrder() : undefined);
            } else p.onOpen(p.model.byKey.get(t.waitingTask || '') || t);
          }}
          onContextMenu={(e) => {
            e.preventDefault();
            p.onThreadMenu(t, e);
          }}
          title={exact ? `${t.title} · ${exact}` : t.title}
        >
          {pickingActive ? (
            <span key="check" class={`th-check${picked ? ' on' : ''}`} aria-hidden="true">
              {picked ? '✓' : ''}
            </span>
          ) : (
            <span key="dot" class={`th-dot st-${state}`} aria-hidden="true" />
          )}
          <span class="tool-mark" style={toolBadgeStyle(t.tool)} title={meta.label}>
            {meta.mono}
          </span>
          <span class="th-main">
            <span class="th-top">
              <span class="th-title">{t.title}</span>
              {t.pinned && (
                <span class="th-pin" title="已置顶" aria-label="已置顶">
                  置顶
                </span>
              )}
              <span class={`th-time is-${tier}`} title={exact || undefined}>
                {formatRelativeTime(t.at, now)}
              </span>
            </span>
            {t.child ? <span class="th-sub">{t.parentThread ? `属于：${t.parentThread.title}` : '历史子任务'}</span>
              : t.waitingTask ? <span class="th-sub th-need need-confirm">子任务等待确认</span>
              : t.activeTasks ? <span class="th-sub">{t.activeTasks} 个子任务进行中</span> : null}
            {showSub && (statusWord || t.preview || (showProject && projLabel)) ? (
              <span class="th-sub">
                {paused ? <span class="th-state">暂停</span> : t.waitingTask ? null : t.needs ? (
                  <span class={`th-need need-${t.needs}`}>{NEED_WORD[t.needs]}</span>
                ) : t.busy ? (
                  <span class="th-state st-busy">运行中</span>
                ) : t.runtime !== 'idle' ? (
                  <span class="th-state st-open">{place || '已打开'}</span>
                ) : null}
                {showProject && projLabel ? <span class="th-proj-tag">{projLabel}</span> : null}
                <span class="th-preview">
                  {paused ? item.retry_at ? `${formatExactTime(item.retry_at).slice(11, 16)} 自动继续` : '额度用完' : t.preview || (!t.needs && t.runtime !== 'idle' && !t.busy ? '等待下一条消息' : '')}
                </span>
              </span>
            ) : null}
          </span>
        </button>
        {canQuickEnd && (
          <button
            type="button"
            class="th-end-btn"
            title={t.busy || t.needs === 'confirm' ? '结束运行中的对话（记录会保留）' : '关闭已打开的对话（记录会保留）'}
            aria-label={`结束对话：${t.title}`}
            onClick={(e) => {
              e.stopPropagation();
              p.onQuickEnd(t);
            }}
          >
            ×
          </button>
        )}
      </div>
    );
  };

  const rows = (items: Thread[], opts = {}) => {
    if (!items.length) return null;
    groups.push(items);
    const render = (t: Thread) => row(t, opts);
    if (items.length <= 12) return items.map(render);
    return <PagedGrid key={filter} className="side-page" items={items} render={render} />;
  };
  const openTask = (item: WorkItem) => {
    if (item.team) p.onOpenTeam(item.team);
    if (item.robot) setEditing(item.robot);
  };
  const workRow = (item: WorkItem, search = false) => {
    const { key, thread, children, team, status } = item;
    const subtasks = item.subtasks;
    const active = team && p.teamOpen === team.id;
    const state = status === 'waiting' ? 'confirm' : status === 'running' ? 'busy' : status || 'idle';
    const main = thread ? row(thread) : (
      <button type="button" class={`th-row${active ? ' active' : ''}`} onClick={() => openTask(item)} title={item.title}>
        <span class={`th-dot st-${state}`} aria-hidden="true" />
        <span class="th-title">{item.title}</span>
        {RemoteWork.shelved(item) && <span class="th-time">已归档</span>}
      </button>
    );
    if (search || (!children.length && !subtasks.length)) return main;
    return <div key={key} class="th-team">
      <div class="side-owner">{main}<button class="work-toggle" aria-expanded={!!expanded[key]} aria-label={`成员与子任务 ${subtasks.length}`}
        onClick={() => setExpanded(prev => ({ ...prev, [key]: !prev[key] }))}>{expanded[key] ? '▾' : '›'}{subtasks.length || ''}</button></div>
      {expanded[key] && <div class="th-members">{rows(children.filter(t => !t.child && !subtasks.some(s => s.thread === t)))}
        {subtasks.map(({card,thread:child}) => child ? row(child) : <button key={card.task_id} class="th-row" onClick={() => openTask(item)}>{card.title}</button>)}</div>}
    </div>;
  };
  const visibleProjectNames: string[] = [];
  const group = (name: string, entries: WorkItem[], pinned = false, shelf = false, title = name, count?: number) => {
    if (!entries.length && (filter !== 'all' || shelf)) return null;
    if (!shelf) visibleProjectNames.push(name);
    const folded = shelf ? !!statusFolded[name] : isProjectFolded(name);
    const scope = `${p.groupMode}:${name}`;
    const shown = more[scope] ? entries : entries.slice(0, HISTORY_SHOWN);
    const selectable = entries.flatMap(i => i.thread ? [i.thread] : i.children.filter(t => !t.child));
    if (!folded) groups.push(selectable);
    return <section key={scope} class={shelf ? 'status-shelf' : 'proj'}>
      <div class="proj-head" onContextMenu={e => { if (name && !shelf) { e.preventDefault(); p.onProjectMenu(name, e); } }}>
        {groupCheck(selectable, title)}
        <button class="proj-toggle" aria-expanded={!folded} onClick={() => shelf ? toggleStatusFold(name) : toggleFold(name)}>
          <span class={`fold${folded ? '' : ' open'}`} aria-hidden="true" />
          <span class="proj-name">{title || '其它文件夹'}</span>
          {pinned && <span class="proj-pin" aria-label="已置顶">●</span>}
          {count !== undefined && <span class="proj-count">{count}</span>}
        </button>
        {!shelf && name && <>
          <button class="proj-act" title={`在 ${name} 中新建任务`} onClick={() => p.onNew(name)}><Plus /></button>
          <button class="proj-act" title="项目操作" onClick={e => p.onProjectMenu(name, e)}><Dots /></button>
        </>}
        {shelf && (name === 'done' || name === 'failed') && <button class="link-btn" onClick={p.onSeenAll}>全部已读</button>}
      </div>
      {!folded && <div class="proj-body">
        {shown.length > 12 ? <PagedGrid className="side-page" items={shown} render={item => workRow(item)} /> : shown.map(item => workRow(item))}
        {entries.length > HISTORY_SHOWN && <button class="th-more" onClick={() => setMore(prev => ({ ...prev, [scope]: !prev[scope] }))}>
          {more[scope] ? '收起' : `更早的 ${entries.length - HISTORY_SHOWN} 个`}
        </button>}
      </div>}
    </section>;
  };
  const renderedProjects = !found && p.groupMode === 'project' ? [
    ...p.model.projects.map(g => group(g.name, byProject.get(g.name) || [], g.pinned)),
    ...[...byProject].filter(([name]) => !p.model.projects.some(g => g.name === name)).map(([name, entries]) => group(name, entries)),
  ].filter(Boolean) : [];
  const allVisibleFolded = visibleProjectNames.length > 0 && visibleProjectNames.every((name) => isProjectFolded(name));

  const toggleAllVisibleProjects = () => {
    const nextFold = !allVisibleFolded;
    if (filter === 'all') {
      setFolded((prev) => {
        const next = { ...prev };
        for (const name of visibleProjectNames) next[name] = nextFold;
        saveMap(FOLD_KEY, next);
        return next;
      });
    } else {
      setFilterFolded((prev) => {
        const next = { ...prev };
        for (const name of visibleProjectNames) next[name] = nextFold;
        return next;
      });
    }
  };

  const allScopedPicked = pickingActive && scopedThreads.length > 0 && scopedThreads.every((t) => p.picked[t.key]);
  const allIdlePicked = pickingActive && scopedIdleEndable.length > 0 && scopedIdleEndable.every((t) => p.picked[t.key]);
  const allActivePicked = pickingActive && scopedActiveEndable.length > 0 && scopedActiveEndable.every((t) => p.picked[t.key]);

  const filters: { key: SideFilter; name: string; count?: number }[] = [
    { key: 'all', name: '全部' },
    { key: 'waiting', name: '等我拍板', count: counts.waiting },
    { key: 'running', name: '运行中', count: counts.running },
  ];
  const filterHeading =
    filter === 'waiting' ? '等我拍板' : filter === 'running'
      ? '正在运行'
      : p.groupMode === 'status'
        ? '对话分类'
        : '项目';

  return (
    <aside class="sidebar" data-focus-region="sidebar" data-console-idle={query || filter !== 'all' ? 'keep' : undefined}>
      <div class="side-top">
        <div class="side-brand-row">
          <button type="button" class="brand" onClick={p.onHome} title="返回任务 (Ctrl+0)">
            <img class="brand-mark" src="../apple-touch-icon.png" alt="" />
            <span class="brand-name">Remote AI</span>
          </button>
          <button type="button" class="kbd-trigger" onClick={p.onPalette} title="快速跳转与命令 (Ctrl+K)">
            <SearchIcon />
            <kbd>Ctrl+K</kbd>
          </button>
        </div>

        <div class="side-cta-row">
          <button type="button" class="new-btn" onClick={() => p.onNew()} title="新任务 (Ctrl+N)">
            <Plus />
            <span>新任务</span>
            <kbd class="btn-kbd">Ctrl+N</kbd>
          </button>
        </div>

        <nav class="side-nav" aria-label="工作区导航">
          <button
            type="button"
            class={`nav-item${p.activeNav ? ' on' : ''}`}
            aria-current={p.activeNav ? 'page' : undefined}
            onClick={p.onHome}
          >
            <HomeIcon />
            <span class="nav-label">任务</span>
            {counts.waiting > 0 && <span class="nav-badge is-bad" title={`${counts.waiting} 项等我拍板`}>{counts.waiting}</span>}
          </button>
        </nav>

        <div class={`side-search-wrap${query ? ' has-query' : ''}`}>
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
            placeholder="搜索对话、项目或消息"
            value={query}
            onInput={(e) => setQuery((e.target as HTMLInputElement).value)}
            onKeyDown={(e) => {
              if (e.isComposing || e.keyCode === 229) return;
              if (e.key === 'Escape' && query) {
                e.preventDefault();
                setQuery('');
              } else if (found?.length && (e.key === 'ArrowDown' || e.key === 'Enter')) {
                e.preventDefault();
                if (e.key === 'Enter') {
                  const first = found[0];
                  if (!('runtime' in first)) openTask(first);
                  else if (pickingActive) p.onPick(first, false);
                  else p.onOpen(first);
                } else {
                  e.currentTarget.closest('aside')?.querySelector<HTMLElement>('.search-scroll .th-row')?.focus();
                }
              }
            }}
          />
          {query && (
            <button type="button" class="search-clear" aria-label="清除搜索" title="清除搜索 (Esc)" onClick={() => {
              setQuery('');
              searchBox.current?.focus();
            }}>
              ×
            </button>
          )}
        </div>

        <div class="side-filters" role="group" aria-label="对话筛选">
          {filters.map(({ key, name, count }) => {
            const urgentTone = key === 'waiting' && counts.waiting > 0;
            const busyTone = key === 'running' && counts.running > 0;
            return (
              <button key={key} type="button" aria-pressed={filter === key}
                class={`filter-pill${filter === key ? ' on' : ''}${urgentTone ? ' has-urgent' : busyTone ? ' has-busy' : ''}`}
                onClick={() => changeFilter(filter === key ? 'all' : key)}>
                {name}{count ? <span class={`pill-n${urgentTone ? ' is-bad' : busyTone ? ' is-busy' : ''}`}>{count}</span> : null}
              </button>
            );
          })}
        </div>

        {(q || filter !== 'all') && (
          <div class="side-filter-banner" role="status" aria-live="polite">
            <span class="sfb-text">
              {q && filter !== 'all'
                ? `已筛选「${query.trim()}」· ${filterHeading} (${found?.length ?? 0})`
                : q
                  ? `正在按「${query.trim()}」筛选左侧列表 (${found?.length ?? 0})`
                  : `仅显示：${filterHeading}`}
            </span>
            <button
              type="button"
              class="sfb-reset"
              onClick={() => {
                setQuery('');
                changeFilter('all');
              }}
            >
              显示全部
            </button>
          </div>
        )}

        {showLiveBar && (
          <div class="side-live-bar" role="region" aria-label="运行对话快捷管理">
            <span
              class="side-live-summary"
              title={`当前共有 ${allEndable.length} 个可关闭的运行/已打开对话（空闲 ${allEndable.filter(isIdleEndable).length} 个）`}
            >
              <span class={`side-live-dot${scopedActiveEndable.length > 0 ? ' is-busy' : ''}`} aria-hidden="true" />
              {filter === 'running'
                ? `可关闭 ${scopedEndable.length}`
                : q
                  ? `可关闭 ${scopedEndable.length}`
                  : `运行对话 ${allEndable.length}`}
            </span>
            <span class="side-live-acts">
              {filter === 'running' && scopedEndable.length > 0 ? (
                <button
                  type="button"
                  class="link-btn danger-link"
                  onClick={() => p.onRequestBatchEnd(scopedEndable, '结束运行中的对话')}
                  title="结束当前全部运行中的对话（记录会保留）"
                >
                  全部结束
                </button>
              ) : scopedIdleEndable.length > 0 ? (
                <button
                  type="button"
                  class="link-btn"
                  onClick={() => p.onRequestBatchEnd(scopedIdleEndable, '关闭空闲对话')}
                  title={`关闭当前列表中的 ${scopedIdleEndable.length} 个空闲已打开对话（记录会保留）`}
                >
                  关空闲 ({scopedIdleEndable.length})
                </button>
              ) : scopedEndable.length > 0 ? (
                <button
                  type="button"
                  class="link-btn danger-link"
                  onClick={() => p.onRequestBatchEnd(scopedEndable, '结束运行中的对话')}
                  title={`结束当前列表中的 ${scopedEndable.length} 个运行对话（记录会保留）`}
                >
                  全结束 ({scopedEndable.length})
                </button>
              ) : null}
              <button
                type="button"
                class="link-btn"
                onClick={() => p.onSelectMode(true)}
                title="进入多选模式，可按项目或逐条勾选后批量关闭"
              >
                多选
              </button>
            </span>
          </div>
        )}

        {pickingActive && (
          <div class="side-batch" role="region" aria-label="侧栏多选操作">
            <div class="side-batch-head">
              <span>已选 {pickedList.length} 项</span>
              <button type="button" class="link-btn" onClick={exitSelectMode}>
                完成
              </button>
            </div>
            <div class="side-batch-picks">
              {scopedThreads.length > 0 && (
                <button
                  type="button"
                  class={`batch-pick-pill${allScopedPicked ? ' on' : ''}`}
                  onClick={() => toggleGroupPicked(scopedThreads)}
                >
                  {allScopedPicked ? '取消全选' : `全选 (${scopedThreads.length})`}
                </button>
              )}
              {scopedIdleEndable.length > 0 && (
                <button
                  type="button"
                  class={`batch-pick-pill${allIdlePicked ? ' on' : ''}`}
                  onClick={() => toggleGroupPicked(scopedIdleEndable)}
                  title="选择当前列表中所有空闲已打开、可安全关闭的对话"
                >
                  选空闲 ({scopedIdleEndable.length})
                </button>
              )}
              {scopedActiveEndable.length > 0 && (
                <button
                  type="button"
                  class={`batch-pick-pill${allActivePicked ? ' on' : ''}`}
                  onClick={() => toggleGroupPicked(scopedActiveEndable)}
                  title="选择当前列表中正在运行或待确认的对话"
                >
                  选运行中 ({scopedActiveEndable.length})
                </button>
              )}
            </div>
            <div class="side-batch-acts">
              <button
                type="button"
                class="btn quiet small is-danger"
                disabled={pickedEndable === 0}
                onClick={() => p.onBatchAction('end', pickedList)}
              >
                结束{pickedEndable > 0 ? ` (${pickedEndable})` : ''}
              </button>
              <button
                type="button"
                class="btn quiet small"
                disabled={pickedStoppable === 0}
                onClick={() => p.onBatchAction('stop', pickedList)}
              >
                停止{pickedStoppable > 0 ? ` (${pickedStoppable})` : ''}
              </button>
              <button
                type="button"
                class="btn quiet small"
                disabled={pickedList.length === 0}
                onClick={() => p.onBatchAction('read', pickedList)}
              >
                已读
              </button>
              <button
                type="button"
                class="btn quiet small"
                disabled={pickedArchivable === 0}
                onClick={() => p.onBatchAction('archive', pickedList)}
              >
                归档{pickedArchivable > 0 ? ` (${pickedArchivable})` : ''}
              </button>
            </div>
          </div>
        )}
      </div>

      {found ? (
        <SearchResults
          key={`${filter}:${q}`}
          items={found}
          onReturn={() => searchBox.current?.focus()}
          renderRow={(t) => !('runtime' in t) ? workRow(t, true) : row(t, { withPreview: true, showProject: true })}
        />
      ) : (
        <div
          class="side-scroll"
          onPointerEnter={() => setListEngaged(true)}
          onPointerLeave={() => setListEngaged(false)}
          onPointerDown={() => setListEngaged(true)}
        >
            <section class="side-sec">
              <div class="side-label side-list-head">
                <span>{filterHeading}</span>
                <span class="side-head-acts">
                  <span class="view-switch" role="group" aria-label="列表分组方式">
                    <button
                      type="button"
                      class={p.groupMode === 'project' ? 'on' : ''}
                      onClick={() => p.onGroupMode('project')}
                      title="按项目文件夹分组"
                    >
                      按项目
                    </button>
                    <button
                      type="button"
                      class={p.groupMode === 'status' ? 'on' : ''}
                      onClick={() => p.onGroupMode('status')}
                      title="按运行状态分组（等我拍板 / 运行中 / 已打开 / 历史）"
                    >
                      按状态
                    </button>
                  </span>
                  {!pickingActive && !showLiveBar && p.model.all.length > 0 && (
                    <button
                      type="button"
                      class="link-btn"
                      onClick={() => p.onSelectMode(true)}
                      title="多选对话以批量关闭、停止或归档"
                    >
                      多选
                    </button>
                  )}
                  {p.groupMode === 'project' && visibleProjectNames.length >= 2 && (
                    <button
                      type="button"
                      class="link-btn"
                      onClick={toggleAllVisibleProjects}
                      title={allVisibleFolded ? '展开全部项目' : '收起全部项目'}
                    >
                      {allVisibleFolded ? '展开' : '收起'}
                    </button>
                  )}
                  {p.groupMode === 'project' && (
                    <button type="button" class="link-btn" onClick={p.onAddProject} title="添加项目文件夹">
                      添加
                    </button>
                  )}
                </span>
              </div>

              {p.groupMode === 'status' ? <div class="status-shelves">
                {workGroups.map(key => group(key, visible.filter(item => item.status === key), false, true, groupLabel(key), counts[key]))}
                {group('history', visible.filter(item => !item.status), false, true, '最近对话')}
              </div> : renderedProjects.length ? renderedProjects : <div class="side-empty">{filter === 'all' ? '还没有项目' : '没有匹配的任务'}</div>}
            </section>
            {filter === 'all' && p.model.orphans.some(t => !owner.has(t.key)) && <details class="side-sec orphan-tasks">
              <summary>历史子任务</summary>{rows(p.model.orphans.filter(t => !owner.has(t.key)), { showProject: true })}
            </details>}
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
        <button
          type="button"
          class={`conn conn-btn ${p.connected && p.device?.online ? 'on' : 'off'}`}
          onClick={p.onSettings}
          title="查看连接线路与手机扫码配对"
        >
          <span class="conn-dot" />
          {!p.connected ? '正在重连' : !p.device?.online ? '电脑离线' : p.device.enabled === false ? '远控已关闭' : p.route}
        </button>
      </div>
    </aside>
  );
}

const NEED_WORD: Record<string, string> = { confirm: '等你确认', failed: '出错', done: '已完成' };

const FOLD_KEY = 'rcli-console-folded-v1';
const STATUS_FOLD_KEY = 'rcli-console-status-folded-v1';

function loadMap(key: string): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(key) || '{}') || {};
  } catch {
    return {};
  }
}
function saveMap(key: string, map: Record<string, boolean>) {
  try {
    localStorage.setItem(key, JSON.stringify(map));
  } catch {
    // lasts as long as the page
  }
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
