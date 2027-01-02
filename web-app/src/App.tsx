import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import * as act from './runtime/actions';
import { API_BASE, bootstrapAuthFromHash, checkSession, fetchOverview, loginWithPassword, markTerminalsSeen, postDesktopMessage, terminalOp, workAction } from './runtime/api';
import { getConsoleRpcHub } from './runtime/rpcTransport';
import { chatOutbox } from './runtime/chatOutbox';
import { normalizeMs } from './runtime/time';
import { isEditing, modalOpen, useModal } from './runtime/useModal';
import {
  buildThreads,
  canEnd,
  canHandOff,
  canReopen,
  canRestart,
  canStop,
  canTakeOver,
  loadPinned,
  loadSeen,
  savePinned,
  saveSeen,
  type Thread,
} from './runtime/threads';
import { toolBadgeStyle, toolMeta, type DeviceInfo, type FilePreviewTarget, type SessionEntry, type TeamCardEntry, type TerminalEntry } from './runtime/types';
import type { DiffTarget } from './components/ChangesPanel';
import { CommandPalette } from './components/CommandPalette';
import { ContextMenu, SEP, type MenuItem, type MenuState } from './components/ContextMenu';
import { Dialog } from './components/Dialog';
import { DiffView } from './components/DiffView';
import { EndThreadsDialog } from './components/EndThreadsDialog';
import { FilePreviewBody } from './components/FileExplorer';
import { HandoffDialog } from './components/HandoffDialog';
import { Home } from './components/Home';
import { QuickDispatch } from './components/QuickDispatch';
import { WorkProvider } from './components/WorkProvider';
import { Inspector, type InspectorTab } from './components/Inspector';
import { NewThread, type NewThreadDraft } from './components/NewThread';
import { SettingsDialog } from './components/SettingsDialog';
import { makeTidy, threadSubject, workSubject, type TidyHost, type TidySubject } from './runtime/tidy';
import { teamSeenKey, type WorkItem } from './runtime/work';
import { Sidebar } from './components/Sidebar';
import { SharedTooltipHost } from './components/SharedTooltip';
import { TeamView } from './components/TeamView';
import { TerminalPanel } from './components/TerminalPanel';
import { ThreadView } from './components/ThreadView';
import { consoleDraftStore, notifyShellPagePainted, registerSwapSafetyProbe } from './runtime/uiPrimitives';

/** What the middle of the window shows. */
type Center =
  | { kind: 'home' }
  | { kind: 'thread' }
  | { kind: 'new'; dir: string }
  | { kind: 'team'; id: string }
  | { kind: 'diff'; target: DiffTarget }
  | { kind: 'file'; target: FilePreviewTarget };

const SKINS = new Set(['auto', 'paper', 'dawn', 'night', 'slate', 'pine', 'dusk', 'pond', 'pixel']);

export function App() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [password, setPassword] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loggingIn, setLoggingIn] = useState(false);
  const loginPending = useRef(false);

  const [device, setDevice] = useState<DeviceInfo | null>(null);
  const [terminals, setTerminals] = useState<TerminalEntry[]>([]);
  const [records, setRecords] = useState<SessionEntry[]>([]);
  const [connected, setConnected] = useState(false);

  const [seen, setSeen] = useState<Record<string, number>>(loadSeen);
  const [pinned, setPinned] = useState<Record<string, boolean>>(loadPinned);

  const newDraft = useRef<Partial<NewThreadDraft> | null>(null);
  const [center, setCenter] = useState<Center>({ kind: 'home' });
  const [newKey, setNewKey] = useState(0);
  const [dispatchProject, setDispatchProject] = useState<string>();
  const [dispatchMode, setDispatchMode] = useState<'chat' | 'agent'>('agent');
  // the conversation in view: by its key, and by its terminal while its tool has not named it yet
  const [sel, setSel] = useState<{ key: string; terminal: string }>({ key: '', terminal: '' });
  const [split, setSplit] = useState('');
  const [endConfirm, setEndConfirm] = useState<{ title: string; threads: Thread[]; skipped: number } | null>(null);
  const [endingBatch, setEndingBatch] = useState(false);

  const [docked, setDocked] = useState(() => window.innerWidth >= 1180);
  const [compact, setCompact] = useState(() => window.innerWidth < 1100);
  const [drawer, setDrawer] = useState(false);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('changes');
  const [browse, setBrowse] = useState('');
  const [termOpen, setTermOpen] = useState(false);
  const [termFocus, setTermFocus] = useState('');
  const [insert, setInsert] = useState<{ nonce: number; text: string; mode?: 'cite' | 'return' } | null>(null);

  const [menu, setMenu] = useState<MenuState | null>(null);
  const [handoff, setHandoff] = useState('');
  const [settings, setSettings] = useState(false);
  const [palette, setPalette] = useState(false);
  const [adding, setAdding] = useState(false);
  const [toast, setToast] = useState<{ text: string; bad?: boolean; undo?: (() => void) | null } | null>(null);
  const [asking, setAsking] = useState<{ title: string; text: string; yes: string; settle: (yes: boolean) => void } | null>(null);
  const [narrowList, setNarrowList] = useState(false);
  const [sideWidth, setSideWidth] = useState(() => Number(localStorage.getItem('rcli-side-w')) || 232);
  const [inspWidth, setInspWidth] = useState(() => Number(localStorage.getItem('rcli-insp-w')) || 380);
  const [skin, setSkin] = useState(initialSkin);
  const [changesRefreshNonce, setChangesRefreshNonce] = useState(0);
  const [syncHealth, setSyncHealth] = useState<{ lastSyncAt: number; reconnectCount: number; lastError: string }>({
    lastSyncAt: 0,
    reconnectCount: 0,
    lastError: '',
  });
  const composerDirtyRef = useRef(false);

  const rev = useRef(0);
  const wake = useRef<() => void>(() => {});
  const ackedRef = useRef<Map<string, number>>(new Map());
  const earlyOverviewRef = useRef<Promise<any> | null>(null);
  const refresh = useCallback(() => wake.current(), []);

  // ---- appearance
  useEffect(() => {
    paintSkin(skin);
    try {
      localStorage.setItem('rcli-skin', skin);
      (window as any).RemoteCliNative?.setPref?.('skin', skin);
    } catch {
      // kept for this page only
    }
    const resolved = typeof (window as any).RemoteCliResolveSkin === 'function' ? (window as any).RemoteCliResolveSkin(skin) : skin;
    postDesktopMessage(`skin:${resolved}`);
    const onSystem = (window as any).RemoteCliOnSystemTheme;
    return typeof onSystem === 'function' ? onSystem(() => skin === 'auto' && paintSkin('auto')) : undefined;
  }, [skin]);

  // ---- signing in (#t=<ticket> from the desktop window, #p=<password> from a scanned link)
  useEffect(() => {
    (async () => {
      const hasHashAuth = /(?:^#|&)(?:p|t)=/.test(location.hash || '');
      try {
        await bootstrapAuthFromHash();
      } catch (e: any) {
        setLoginError(e?.message || '自动登录失败');
      }
      // Overlap initial overview fetch with session check on normal reloads to eliminate a cold-start RTT.
      const speculative = !hasHashAuth ? fetchOverview(0, 0).catch(() => null) : null;
      if (speculative) earlyOverviewRef.current = speculative;
      try {
        const ok = !!(await checkSession()).signed_in;
        if (!ok) earlyOverviewRef.current = null;
        setSignedIn(ok);
      } catch {
        earlyOverviewRef.current = null;
        setSignedIn(false);
      }
    })();
  }, []);

  // ---- the computer's list, long-polled by revision with exponential backoff & instant online/visibility wakeup
  useEffect(() => {
    if (!signedIn) return;
    let alive = true;
    let abort: AbortController | null = null;
    let retryWake: (() => void) | null = null;
    let consecutiveFailures = 0;
    let wasDisconnected = false;

    const triggerNow = (resetRev = true) => {
      if (resetRev) rev.current = 0;
      if (wasDisconnected || retryWake) getConsoleRpcHub(API_BASE).kickReconnect();
      abort?.abort();
      if (retryWake) {
        const fn = retryWake;
        retryWake = null;
        fn();
      }
    };

    wake.current = () => triggerNow(true);
    (window as any).RemoteAiConsoleRefresh = wake.current;

    const onOnline = () => {
      if (!alive) return;
      consecutiveFailures = 0;
      getConsoleRpcHub(API_BASE).kickReconnect();
      triggerNow(true);
    };
    const onVisible = () => {
      if (!alive || document.hidden) return;
      if (wasDisconnected || retryWake) {
        consecutiveFailures = 0;
        triggerNow(true);
      }
    };
    window.addEventListener('online', onOnline);
    document.addEventListener('visibilitychange', onVisible);

    (async () => {
      while (alive) {
        abort = new AbortController();
        try {
          const early = earlyOverviewRef.current;
          earlyOverviewRef.current = null;
          const snap = (early && (await early)) || (await fetchOverview(rev.current, rev.current > 0 ? 20 : 0, abort.signal));
          if (!alive) return;
          const recovered = wasDisconnected;
          wasDisconnected = false;
          consecutiveFailures = 0;
          setConnected(true);
          setSyncHealth((prev) => ({
            lastSyncAt: Date.now(),
            reconnectCount: recovered ? prev.reconnectCount + 1 : prev.reconnectCount,
            lastError: '',
          }));
          if (typeof snap.rev === 'number' && snap.rev > 0) rev.current = snap.rev;
          if (snap.unchanged) {
            if (typeof snap.online === 'boolean') {
              const nextOnline = snap.online;
              setDevice((prev) => (prev && prev.online !== nextOnline ? { ...prev, online: nextOnline } : prev));
            }
          } else if (snap.device) {
            chatOutbox.connect(snap.device.environment_id || '');
            setDevice(snap.device);
            setTerminals(snap.terminals || []);
            setRecords(snap.sessions || []);
          }
        } catch (err: any) {
          if (!alive) return;
          if (err?.name === 'AbortError') continue;
          if (err?.status === 401) return setSignedIn(false);
          wasDisconnected = true;
          consecutiveFailures += 1;
          setConnected(false);
          setSyncHealth((prev) => ({
            ...prev,
            lastError: String(err?.message || '网络连接中断'),
          }));
          rev.current = 0;
          const baseDelay = document.hidden
            ? 8000
            : Math.min(10000, 1000 * Math.pow(2, Math.min(3, consecutiveFailures - 1)));
          const jitter = Math.round(baseDelay * (0.85 + Math.random() * 0.3));
          await new Promise<void>((resolve) => {
            const timer = window.setTimeout(() => {
              if (retryWake === wakeNow) retryWake = null;
              resolve();
            }, jitter);
            const wakeNow = () => {
              window.clearTimeout(timer);
              resolve();
            };
            retryWake = wakeNow;
          });
        }
      }
    })();
    return () => {
      alive = false;
      abort?.abort();
      retryWake?.();
      window.removeEventListener('online', onOnline);
      document.removeEventListener('visibilitychange', onVisible);
      delete (window as any).RemoteAiConsoleRefresh;
    };
  }, [signedIn]);

  const envId = device?.environment_id || '';
  useEffect(() => {
    if (!envId) return;
    const hydrated = loadSeen(envId);
    setSeen((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const [k, v] of Object.entries(hydrated)) {
        if (v > (next[k] || 0)) {
          next[k] = v;
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [envId]);

  const model = useMemo(() => buildThreads(device, terminals, records, seen, pinned), [device, terminals, records, seen, pinned]);
  const features = device?.features || [];

  const findThread = (key: string, terminal: string): Thread | null =>
    model.byKey.get(key) || model.byTerminal.get(terminal) || null;
  const current = center.kind === 'thread' ? findThread(sel.key, sel.terminal) : null;
  const splitThread = split && current ? findThread(split, split.startsWith('t:') ? split.slice(2) : '') : null;

  const followReplacement = (key: string, old: string, terminal: string, isSplit: boolean) => {
    const next = `rcli-draft:t:${terminal}`;
    const draft = consoleDraftStore.get(`rcli-draft:${key}`);
    if (draft) consoleDraftStore.set(next, draft);
    const files = `rcli-draft:t:${old}:attachments`;
    if (consoleDraftStore.get(files)) {
      consoleDraftStore.set(`${next}:attachments`, consoleDraftStore.get(files));
      consoleDraftStore.set(files, '');
    }
    if (isSplit) setSplit(`t:${terminal}`);
    else setSel({ key: `t:${terminal}`, terminal });
  };
  // A successful replacement can arrive in an overview after the originating request timed out.
  const lastSplit = useRef({ key: '', terminal: '' });
  useEffect(() => {
    if (center.kind !== 'thread') return;
    if (splitThread) lastSplit.current = { key: split, terminal: splitThread.terminal?.id || '' };
    for (const target of terminals) {
      if (!target.replaces || target.state === 'closed') continue;
      if (target.replaces === sel.terminal) followReplacement(sel.key, sel.terminal, target.id, false);
      if (split && lastSplit.current.key === split && target.replaces === lastSplit.current.terminal)
        followReplacement(split, target.replaces, target.id, true);
    }
  }, [terminals, sel.terminal, split, center.kind]);

  // a conversation that got its name (or moved to another terminal) is followed under its new key
  useEffect(() => {
    if (current && current.key !== sel.key) setSel({ key: current.key, terminal: current.terminal?.id || '' });
  }, [current?.key]);

  // Flush stacked pending messages as one merged prompt whenever any chat thread becomes idle (even in background).
  useEffect(() => {
    if (!signedIn || !connected || !device?.online || !device.enabled) return;
    chatOutbox.restore(model.all);
    const flushIdle = () => {
      for (const t of model.all) {
        if (!t.terminal || !chatOutbox.hasWaiting(t.terminal.id) || !chatOutbox.idle(t)) continue;
        chatOutbox
          .flush(t)
          .then((flushed) => {
            if (flushed) refresh();
          })
          .catch((err) => say(err?.message || '待发消息未能发出', true));
      }
    };
    flushIdle();
    return chatOutbox.subscribe(flushIdle);
  }, [model.all, refresh, signedIn, connected, device?.online, device?.enabled]);

  const project =
    browse ||
    current?.project ||
    (center.kind === 'new' ? center.dir : '') ||
    (center.kind === 'diff' ? center.target.project : '') ||
    device?.workspaces?.[0] ||
    '';

  // A desktop preference must not open a modal on top of the chat when the window shrinks.
  useEffect(() => {
    const media = matchMedia('(max-width: 1099px)');
    const update = () => {
      setCompact(media.matches);
      setDrawer(false);
    };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const inspector = compact ? drawer : docked && (!!browse || !['home', 'new', 'team'].includes(center.kind));
  const closeInspector = () => {
    if (compact) setDrawer(false);
    else setDocked(false);
    setBrowse('');
  };
  const showInspector = (tab: InspectorTab, workspace = '') => {
    setBrowse(workspace);
    setInspectorTab(tab);
    if (compact) setDrawer(true);
    else setDocked(true);
  };
  const toggleInspector = () => {
    if (inspector) closeInspector();
    else showInspector(inspectorTab, current ? '' : project);
  };
  const inspectorPanel = useModal(closeInspector, !!signedIn && compact && drawer);

  // ---- seen
  const markSeen = useCallback(
    (list: Thread[]) => {
      if (!list.length) return;
      const now = Date.now();
      const remoteTargets: Array<{ id: string; at?: number }> = [];
      setSeen((prev) => {
        let changed = false;
        const next = { ...prev };
        for (const t of list) {
          const phaseAt = normalizeMs(t.terminal?.phase_at);
          const stamp = Math.max(t.at || 0, phaseAt, now);
          if (stamp > (next[t.key] || 0)) {
            next[t.key] = stamp;
            changed = true;
          }
          if (t.terminal) {
            const tKey = `t:${t.terminal.id}`;
            if (stamp > (next[tKey] || 0)) {
              next[tKey] = stamp;
              changed = true;
            }
            (window as any).RemoteCliNative?.seen?.(t.terminal.id, String(stamp));
          }
        }
        if (changed) saveSeen(next, envId);
        return changed ? next : prev;
      });
      for (const t of list) {
        if (!t.terminal) continue;
        const phaseAt = normalizeMs(t.terminal.phase_at);
        const needsAck =
          t.needs === 'done' ||
          t.needs === 'failed' ||
          Boolean(t.terminal.done) ||
          t.terminal.phase === 'done';
        if (!needsAck) continue;
        const ackStamp = phaseAt || normalizeMs(t.terminal.created) || 1;
        if ((ackedRef.current.get(t.terminal.id) || 0) >= ackStamp) continue;
        ackedRef.current.set(t.terminal.id, ackStamp);
        remoteTargets.push({ id: t.terminal.id, at: phaseAt || undefined });
      }
      if (remoteTargets.length > 0) markTerminalsSeen(remoteTargets);
    },
    [envId],
  );

  const markTeamsSeen = useCallback((ids: string[]) => {
    if (!ids.length) return;
    const now = Date.now();
    setSeen((prev) => {
      const next = { ...prev, ...Object.fromEntries(ids.map((id) => [teamSeenKey(id), now])) };
      saveSeen(next, envId);
      return next;
    });
  }, [envId]);
  const markRead = (items: WorkItem[]) => {
    markSeen(items.flatMap((i) => i.thread || []));
    markTeamsSeen(items.flatMap((i) => i.team?.id || []));
  };
  // A task on screen is looked at, when it is opened and whenever something comes of it.
  const shownTeam = center.kind === 'team' ? device?.team_cards?.find((c) => c.id === center.id) : undefined;
  useEffect(() => {
    const look = () => { if (shownTeam && !document.hidden) markTeamsSeen([shownTeam.id]); };
    look();
    document.addEventListener('visibilitychange', look);
    return () => document.removeEventListener('visibilitychange', look);
  }, [shownTeam?.id, shownTeam?.updated, markTeamsSeen]);

  // Automatically acknowledge completions/errors on threads currently visible on screen.
  useEffect(() => {
    const ackVisible = () => {
      if (document.hidden || center.kind !== 'thread') return;
      const narrow = window.innerWidth <= 720;
      if (narrow && narrowList) return;
      const targets: Thread[] = [];
      for (const t of narrow ? [current] : [current, splitThread]) {
        if (!t) continue;
        if (
          t.needs === 'done' ||
          t.needs === 'failed' ||
          (t.terminal && !t.busy && (t.terminal.done || t.terminal.phase === 'done'))
        ) {
          targets.push(t);
        }
      }
      if (targets.length) markSeen(targets);
    };
    ackVisible();
    document.addEventListener('visibilitychange', ackVisible);
    return () => document.removeEventListener('visibilitychange', ackVisible);
  }, [center.kind, narrowList, current, splitThread, markSeen]);

  const say = (text: string, bad = false, undo: (() => void) | null = null, ms = 3200) => {
    const message = { text, bad, undo };
    setToast(message);
    window.setTimeout(() => setToast((t) => (t === message ? null : t)), ms);
  };

  // ---- putting work away (web/ui/tidy.js)
  const [tidied, setTidied] = useState(0);
  const tidyHost = useRef<TidyHost>(null!);
  tidyHost.current = {
    ask: (title, text, yes) => new Promise((done) => setAsking({ title, text, yes, settle: (ok) => (setAsking(null), done(ok)) })),
    toast: (text, undo, bad, ms) => say(text, !!bad, undo && (() => (setToast(null), undo())), ms),
    changed: () => setTidied((n) => n + 1),
    reload: refresh,
  };
  const [tidy] = useState(() => makeTidy({
    ask: (...a) => tidyHost.current.ask(...a), toast: (...a) => tidyHost.current.toast(...a),
    changed: () => tidyHost.current.changed(), reload: () => tidyHost.current.reload(),
  }));

  // ---- going places
  const open = (t: Thread) => {
    markSeen([t]);
    setSel({ key: t.key, terminal: t.terminal?.id || '' });
    if (split === t.key) setSplit('');
    setCenter({ kind: 'thread' });
    setBrowse('');
    setNarrowList(false);
  };
  const openTerminal = (terminal: string) => {
    setSel({ key: `t:${terminal}`, terminal });
    setCenter({ kind: 'thread' });
    setBrowse('');
    setNarrowList(false);
    refresh();
  };
  const goHome = () => {
    setBrowse('');
    setCenter({ kind: 'home' });
    setSplit('');
    setNarrowList(false);
  };
  const newTeam = (dir = '') => {
    setDispatchMode('agent');
    setDispatchProject(dir);
  };
  /** Open the quick one-AI composer. Text seeds from file/Git fixes still use the full form. */
  const newChat = (dir = '', text = '') => {
    if (text) {
      showNew({ together: false, ...(dir && { dir, dirs: [dir] }), text });
      return;
    }
    setDispatchMode('chat');
    setDispatchProject(dir);
  };
  const showNew = (seed: Partial<NewThreadDraft>) => {
    if (center.kind === 'new' && (seed.text || newDraft.current?.together !== seed.together)) setNewKey((n) => n + 1);
    newDraft.current = { ...newDraft.current, ...seed };
    setBrowse('');
    setCenter({ kind: 'new', dir: seed.dir || newDraft.current.dir || current?.project || '' });
    setNarrowList(false);
  };
  const openTeam = (card: TeamCardEntry | string) => {
    setBrowse('');
    setDrawer(false);
    setCenter({ kind: 'team', id: typeof card === 'string' ? card : card.id });
    setNarrowList(false);
  };

  // ---- adding a project
  const addProject = () => {
    if (postDesktopMessage('pick-folder')) return;
    setAdding(true);
  };

  // ---- what is done from menus
  const attempt = async (work: () => Promise<unknown>, done?: string) => {
    try {
      await work();
      if (done) say(done);
      refresh();
    } catch (err: any) {
      say(err?.message || '没有完成', true);
    }
  };

  const reopenThread = async (t: Thread, to: 'chat' | 'screen') => {
    const id = await act.reopen(t, to);
    setSel({ key: t.key, terminal: id });
    refresh();
  };

  const restartThread = async (t: Thread) => {
    const id = await act.restart(t, features);
    const nextKey = t.session ? t.key : `t:${id}`;
    setSel({ key: nextKey, terminal: id });
    say('已重启对话进程，冷加载配置已重新读取');
    refresh();
  };

  /** Archiving, bringing back and deleting, the same in every menu. Leaves the page of what is gone. */
  const tidyItems = (one: TidySubject, archived: boolean, aged = false): MenuItem[] => {
    const leave = () => { if (tidy.hides(one.key) && (current?.key === one.key || (center.kind === 'team' && center.id === one.team))) goHome(); };
    const no = RemoteTidy.why.remove(one);
    return [
      ...(aged ? [] : [archived
        ? { label: '取消归档', run: () => attempt(() => tidy.restore(one), '已取消归档') }
        : { label: '归档', disabled: RemoteTidy.why.archive(one), run: () => (tidy.archive([one]), leave()) }]),
      { label: '删除…', danger: true, disabled: no, run: () => void tidy.remove([one]).then(leave) },
    ];
  };
  const workMenu = (item: WorkItem): MenuItem[] => {
    const { thread, team, robot } = item;
    if (thread) return item.aged ? [{ label: '打开', run: () => open(thread) }, SEP, ...tidyItems(workSubject(item), true, true)] : threadMenu(thread);
    if (!team) return item.status === 'running' ? [{ label: '停止', run: () => attempt(() => workAction('robot_stop', { robot: robot!.id }), '已停止') }]
      : [{ label: '立即执行', run: () => attempt(() => workAction('robot_run', { robot: robot!.id }), '已开始执行') }];
    const go = (action: string, done: string) => attempt(() => workAction(action, { team: team.id }), done);
    return [
      { label: '打开', run: () => openTeam(team) },
      ...(item.fresh ? [{ label: '标为已读', run: () => markRead([item]) }] : []),
      ...(team.state === 'running' ? [{ label: '停止', run: () => go('team_stop', '已停止') }]
        : team.state === 'paused' && team.phase !== 'decision' ? [{ label: '继续', run: () => go('team_resume', '已继续') }] : []),
      SEP, ...tidyItems(workSubject(item), item.archived),
    ];
  };

  const threadMenu = (t: Thread): MenuItem[] => {
    const reopen = canReopen(t, features);
    const restart = canRestart(t, features);
    const stop = canStop(t);
    const end = canEnd(t);
    const handOff = canHandOff(t, features, model.all);
    const put = !!t.record?.hidden && !t.terminal;
    const items: MenuItem[] = [{ label: '打开', run: () => open(t) }];
    if (current && current.key !== t.key) items.push({ label: '在右侧分屏打开', run: () => setSplit(t.key) });
    const team = t.team;
    items.push(SEP, ...(team ? [{ label: '查看任务', run: () => openTeam(team) }] : []),
      { label: team ? '在任务中换 AI…' : '转发给其他对话…', disabled: handOff.ok ? false : handOff.why, run: () => setHandoff(t.key) });
    if (t.runtime === 'chat' || t.runtime === 'screen') {
      items.push({
        label: '重启对话',
        hint: '重读 MCP / 规则等配置',
        disabled: restart.ok ? false : restart.why,
        run: () => attempt(() => (open(t), restartThread(t))),
      });
    }
    if (['claude', 'codex'].includes(t.tool) && t.runtime !== 'elsewhere') {
      const to = reopen.to || (t.runtime === 'chat' ? 'screen' : 'chat');
      items.push({
        label: to === 'screen' ? '在终端界面中继续' : '以对话方式继续',
        disabled: reopen.ok ? false : reopen.why,
        run: () => attempt(() => (open(t), reopenThread(t, to))),
      });
    }
    if (t.runtime === 'elsewhere') {
      const take = canTakeOver(t);
      items.push({
        label: '接管到这里',
        hint: '结束电脑上的窗口',
        disabled: take.ok ? false : take.why,
        run: () => attempt(async () => openTerminal(await act.takeOver(t))),
      });
    }
    items.push(SEP);
    items.push({ label: '停止这一轮', disabled: stop.ok ? false : stop.why, run: () => attempt(() => act.stop(t), '已请求停止') });
    items.push({
      label: '结束',
      hint: '记录会保留',
      danger: true,
      disabled: end.ok ? false : end.why,
      run: () => quickEndThread(t),
    });
    items.push(SEP);
    if (t.record && !put) items.push({ label: t.pinned ? '取消置顶' : '置顶', run: () => attempt(() => act.mark(t, { pinned: !t.pinned })) });
    if (t.needs === 'done' || t.needs === 'failed') items.push({ label: '标为已读', run: () => markSeen([t]) });
    items.push(SEP, ...tidyItems(threadSubject(t), put));
    if (t.session) items.push(SEP, { label: '复制会话编号', run: () => window.RemoteCopy(t.session).then((done) => say(done ? '已复制' : '没能复制', !done)) });
    return items;
  };

  const requestBatchEnd = (many: Thread[], title?: string) => {
    const endable = many.filter((t) => canEnd(t).ok);
    if (endable.length === 0) {
      say('所选对话没有可结束的运行项', true);
      return;
    }
    const skipped = many.length - endable.length;
    const allIdle = endable.every((t) => !t.busy && t.needs !== 'confirm');
    setEndConfirm({
      title: title || (endable.length === 1 ? `结束“${endable[0].title}”` : allIdle ? '批量关闭空闲对话' : '批量结束运行对话'),
      threads: endable,
      skipped,
    });
  };

  const navigateAwayFrom = (closingKeys: Set<string>) => {
    if (split && closingKeys.has(split)) setSplit('');
    if (!current || !closingKeys.has(current.key)) return;
    const remaining = activePool.filter((x) => !closingKeys.has(x.key));
    if (remaining.length > 0) {
      open(remaining[0]);
    } else {
      goHome();
    }
  };

  const executeBatchEnd = async (targets: Thread[]) => {
    if (targets.length === 0 || endingBatch) return;
    setEndingBatch(true);
    const succeeded: string[] = [];
    const failed: Thread[] = [];
    try {
      await runPool(targets, 5, async (t) => {
        try {
          await act.end(t);
          succeeded.push(t.key);
        } catch {
          failed.push(t);
        }
      });
      setEndConfirm(null);
      if (succeeded.length > 0) {
        navigateAwayFrom(new Set(succeeded));
      }
      if (failed.length === 0) {
        const allIdle = targets.every((t) => !t.busy && t.needs !== 'confirm');
        say(
          targets.length === 1
            ? `${allIdle ? '已关闭' : '已结束'}“${targets[0].title}”，记录已保留`
            : `${allIdle ? '已关闭' : '已结束'} ${targets.length} 个对话，记录已保留`,
        );
      } else {
        say(`${succeeded.length} 个已结束，${failed.length} 个未能结束`, true);
      }
      refresh();
    } finally {
      setEndingBatch(false);
    }
  };

  const quickEndThread = (t: Thread) => {
    if (!canEnd(t).ok) return;
    if (!t.busy && t.needs !== 'confirm') {
      attempt(async () => {
        await act.end(t);
        navigateAwayFrom(new Set([t.key]));
      }, `已关闭“${t.title}”，记录已保留`);
      return;
    }
    requestBatchEnd([t], '结束运行中的对话');
  };

  const projectMenu = (name: string): MenuItem[] => {
    const info = device?.projects?.find((p) => p.name === name);
    const projThreads = model.all.filter((t) => t.project === name);
    const projEndable = projThreads.filter((t) => canEnd(t).ok);
    const projIdleEndable = projEndable.filter((t) => !t.busy && t.needs !== 'confirm');
    const items: MenuItem[] = [
      { label: '新建对话', run: () => newChat(name) },
      { label: '发起 Agent', run: () => newTeam(name) },
      { label: '打开终端', run: () => attempt(async () => {
          const id = await act.openShell(name);
          setTermFocus(id);
          setTermOpen(true);
        }) },
      SEP,
      { label: '查看改动', run: () => showInspector('changes', name) },
      { label: '浏览文件', run: () => showInspector('files', name) },
    ];
    if (projEndable.length > 0) {
      items.push(SEP);
      if (projIdleEndable.length > 0) {
        items.push({
          label: `关闭空闲对话 (${projIdleEndable.length})`,
          hint: '记录会保留',
          run: () => requestBatchEnd(projIdleEndable, `关闭“${name}”中的空闲对话`),
        });
      }
      if (projEndable.length !== projIdleEndable.length) {
        items.push({
          label: `结束全部运行对话 (${projEndable.length})`,
          hint: '记录会保留',
          danger: true,
          run: () => requestBatchEnd(projEndable, `结束“${name}”下的运行对话`),
        });
      }
    }
    items.push(
      SEP,
      {
        label: pinned[name] ? '取消置顶' : '置顶',
        run: () =>
          setPinned((prev) => {
            const next = { ...prev, [name]: !prev[name] };
            if (!next[name]) delete next[name];
            savePinned(next);
            return next;
          }),
      },
      {
        label: '从列表移除',
        hint: '不删除文件',
        danger: true,
        disabled: info?.fixed && !features.includes('projects') ? '写在电脑端配置文件里' : false,
        run: () => window.confirm(`把“${name}”从项目列表里移除？文件夹和对话记录都不会删除。`) && attempt(() => terminalOp({ action: 'project_remove', name }), '已移除'),
      },
    );
    return items;
  };

  const showMenu = (items: MenuItem[], e: MouseEvent) => setMenu({ x: e.clientX, y: e.clientY, items });

  // ---- the desktop window's own requests: open a terminal, show a tab
  useEffect(() => {
    const navigate = (openId?: string | null, tab?: string | null) => {
      if (openId && /^[a-f0-9]{32}$/.test(openId)) openTerminal(openId);
      else if (tab === 'together') newTeam();
    };
    const qs = new URLSearchParams(window.location.search);
    navigate(qs.get('open'), qs.get('tab'));
    (window as any).RemoteAiConsoleNavigate = navigate;
    (window as any).RemoteAiConsoleToast = (text: string, bad?: boolean) => say(text, !!bad);
    return () => {
      delete (window as any).RemoteAiConsoleNavigate;
      delete (window as any).RemoteAiConsoleToast;
    };
  }, []);

  // ---- shell lifecycle: double-rAF first-paint notification & hot-swap safety gate
  useEffect(() => {
    if (signedIn !== null) notifyShellPagePainted();
  }, [signedIn]);

  // The desktop host can suspend a retained page, but can only rebuild the overview or a live chat.
  // Read child state and the whole outbox at probe time, including the second pane and other threads.
  useLayoutEffect(() => {
    (window as any).RemoteAiConsoleIdle = () => {
      if (!signedIn || !connected || adding || endingBatch || document.querySelector('[data-console-idle="busy"]') ||
          chatOutbox.items.some((item) => item.state === 'waiting' || item.state === 'sending')) return 'busy';
      if (newDraft.current || chatOutbox.items.length || split || termOpen || drawer || browse || inspectorTab !== 'changes' ||
          menu || modalOpen() ||
          document.querySelector('iframe, [data-console-idle="keep"]')) return 'keep';
      if (center.kind === 'home') return 'home';
      const id = current?.terminal?.id;
      return current?.runtime === 'chat' && id && /^[a-f0-9]{32}$/.test(id) ? id : 'keep';
    };
    return () => { delete (window as any).RemoteAiConsoleIdle; };
  });

  useEffect(() => {
    return registerSwapSafetyProbe(() => {
      const reasons: Array<'unsent_draft' | 'active_upload' | 'open_modal' | 'active_dictation'> = [];
      if (composerDirtyRef.current) reasons.push('unsent_draft');
      if (document.querySelector('.files-panel[data-console-idle="busy"], .file-progress')) reasons.push('active_upload');
      if (modalOpen()) reasons.push('open_modal');
      return { safe: reasons.length === 0, reasons };
    });
  }, []);

  // ---- keys & F6 workspace focus cycling + detached focus self-healing
  const activePool = useMemo(
    () => [...model.urgent, ...model.running, ...model.done, ...model.open].filter((t) => !tidy.hides(t.key)),
    [model.urgent, model.running, model.done, model.open, tidied],
  );

  const stepActiveThread = (delta: number) => {
    if (activePool.length === 0) return;
    const idx = current ? activePool.findIndex((t) => t.key === current.key) : -1;
    const nextIdx = idx < 0 ? (delta > 0 ? 0 : activePool.length - 1) : (idx + delta + activePool.length) % activePool.length;
    open(activePool[nextIdx]);
  };

  const keyHandlerRef = useRef<(e: KeyboardEvent) => void>(() => {});
  keyHandlerRef.current = (e: KeyboardEvent) => {
    if (!signedIn || e.defaultPrevented || e.isComposing || menu || modalOpen()) return;
    if ((e.ctrlKey || e.metaKey) && !e.altKey && ['n', '0'].includes(e.key.toLowerCase())) {
      e.preventDefault();
      if (e.key === '0') goHome(); else if (e.shiftKey) newTeam(); else newChat();
      return;
    }
    if (e.key === 'F6') {
      e.preventDefault();
      const regions = Array.from(document.querySelectorAll<HTMLElement>('[data-focus-region]')).filter((el) => el.getClientRects().length);
      if (regions.length === 0) return;
      const active = document.activeElement as HTMLElement | null;
      const curIdx = active ? regions.findIndex((r) => r.contains(active)) : -1;
      const nextIdx = curIdx < 0 ? 0 : (curIdx + (e.shiftKey ? -1 : 1) + regions.length) % regions.length;
      const targetRegion = regions[nextIdx];
      const focusable = targetRegion.querySelector<HTMLElement>('[data-composer-input="1"]:enabled') ||
        Array.from(targetRegion.querySelectorAll<HTMLElement>('input:enabled, textarea:enabled, button:enabled'))
          .find((el) => el.getClientRects().length) || targetRegion;
      focusable.focus();
      return;
    }
    if (isEditing(e.target) && !((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k')) return;
    if (e.altKey && !e.ctrlKey && !e.metaKey) {
      if (e.key === '[') {
        e.preventDefault();
        stepActiveThread(-1);
      } else if (e.key === ']') {
        e.preventDefault();
        stepActiveThread(1);
      }
      return;
    }
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === 'k') setPalette((v) => !v);
    else if (k === 'j') setTermOpen((v) => !v);
    else if (k === 'b') toggleInspector();
    else return;
    e.preventDefault();
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keyHandlerRef.current(e);

    // A control that vanishes while it has the focus (an answered question, a closed panel) leaves it to the message
    // box. Leaving the box by a press on a message does not: taking the focus back would clear the selection just
    // begun, so that nothing could be copied. On a touch screen it would bring the keyboard up again.
    const onFocusOut = (e: FocusEvent) => {
      if (e.relatedTarget) return;
      const left = e.target as HTMLElement;
      window.requestAnimationFrame(() => {
        if (left.isConnected && !left.matches(':disabled')) return;
        if (window.matchMedia('(hover: none)').matches || !window.getSelection()?.isCollapsed) return;
        if (modalOpen() || (document.activeElement && document.activeElement !== document.body)) return;
        const composer = document.querySelector<HTMLElement>('[data-composer-input="1"]');
        if (composer?.getClientRects().length && !composer.hasAttribute('disabled')) composer.focus({ preventScroll: true });
      });
    };

    window.addEventListener('keydown', onKey);
    window.addEventListener('focusout', onFocusOut);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('focusout', onFocusOut);
    };
  }, []);

  const dragWidth = (e: MouseEvent, side: 'left' | 'right') => {
    e.preventDefault();
    const x0 = e.clientX;
    const w0 = side === 'left' ? sideWidth : inspWidth;
    let w = w0;
    let rafId = 0;
    const commit = () => {
      rafId = 0;
      (side === 'left' ? setSideWidth : setInspWidth)(w);
    };
    const move = (ev: MouseEvent) => {
      w = side === 'left' ? Math.max(220, Math.min(420, w0 + ev.clientX - x0)) : Math.max(300, Math.min(720, w0 + x0 - ev.clientX));
      if (!rafId) rafId = window.requestAnimationFrame(commit);
    };
    const up = () => {
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        commit();
      }
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      try {
        localStorage.setItem(side === 'left' ? 'rcli-side-w' : 'rcli-insp-w', String(Math.round(w)));
      } catch {
        // kept for this page only
      }
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  if (signedIn === null) return <div class="boot">正在连接电脑…</div>;
  if (!signedIn) {
    return (
      <div class="boot">
        <form
          class="login"
          aria-busy={loggingIn}
          onSubmit={async (e) => {
            e.preventDefault();
            if (loginPending.current || !password.trim()) return;
            loginPending.current = true;
            setLoggingIn(true);
            setLoginError('');
            try {
              await loginWithPassword(password.trim());
              setPassword('');
              setSignedIn(true);
            } catch (err: any) {
              setLoginError(err?.message || '密码不正确');
            } finally {
              loginPending.current = false;
              setLoggingIn(false);
            }
          }}
        >
          <h1>Remote AI</h1>
          <p>输入电脑端窗口里显示的访问密码。</p>
          <input type="password" aria-label="访问密码" placeholder="访问密码" autoComplete="current-password" value={password} readOnly={loggingIn} onInput={(e) => setPassword(e.currentTarget.value)} required />
          {loginError && <div class="banner bad" role="alert">{loginError}</div>}
          <button type="submit" class="btn primary" disabled={loggingIn || !password.trim()}>
            {loggingIn ? '正在验证…' : '进入'}
          </button>
        </form>
      </div>
    );
  }

  const handoffThread = handoff ? model.byKey.get(handoff) || null : null;
  const threadView = (t: Thread, isSplit: boolean) => {
    // the leader of a task has every piece of it, also those an earlier leader gave out
    const leads = !!t.team && device?.team_cards?.some((c) => c.id === t.team && c.leader?.session === t.session && c.leader?.tool === t.tool);
    const childTasks = [...model.byKey.values()].filter((x) => x.parentThread === t || (leads && !!x.child && (x.team === t.team || x.parentThread?.team === t.team)));
    return (
      <ThreadView
        key={isSplit ? `split:${t.key}` : t.key}
        thread={t}
        childTasks={childTasks}
        features={features}
        device={device}
        inspectorOpen={inspector}
        terminalOpen={termOpen}
        insert={isSplit ? null : insert}
        split={isSplit}
        onBackToList={isSplit ? undefined : () => setNarrowList(true)}
        onDraftDirtyChange={isSplit ? undefined : (dirty) => { composerDirtyRef.current = dirty; }}
        onTurnSettled={() => setChangesRefreshNonce((n) => n + 1)}
        onMenu={(e) => showMenu(threadMenu(t), e)}
        onOpenTeam={t.team ? () => openTeam(t.team!) : undefined}
        onReopen={(to) => reopenThread(t, to)}
        onRestart={() => restartThread(t)}
        onTakeOver={async (text) => openTerminal(await act.takeOver(t, text, features))}
        canForward={!t.team && canHandOff(t, features, model.all).ok}
        onHandOff={() => setHandoff(t.key)}
        onHandedTo={(terminal) => {
          openTerminal(terminal);
          say('已切换 AI 继续');
        }}
        onOpenTerminal={(id) => {
          const target = model.byKey.get(id) || model.byTerminal.get(id);
          if (target) open(target);
          else openTerminal(id);
        }}
        onOpenFiles={() => showInspector('files', isSplit ? t.project : '')}
        onToggleInspector={toggleInspector}
        onToggleTerminal={() => setTermOpen((v) => !v)}
        onCloseSplit={() => setSplit('')}
        onChanged={refresh}
        onModelReplacement={(terminal) => {
          followReplacement(t.key, t.terminal?.id || '', terminal, isSplit);
          refresh();
        }}
      />
    );
  };

  let middle;
  if (center.kind === 'new') {
    middle = (
      <NewThread
        key={newKey}
        draft={newDraft}
        onBack={goHome}
        device={device}
        dir={center.dir}
        onAddProject={addProject}
        onStarted={openTerminal}
        onTeamStarted={(id) => (openTeam(id), refresh())}
      />
    );
  } else if (center.kind === 'team') {
    middle = (
      <TeamView onToast={say} tidyMenu={(item) => tidyItems(workSubject(item), item.archived)} online={connected && !!device?.online}
        id={center.id}
        features={features}
        onGone={goHome}
        onChanged={refresh}
        onOpenMember={(tool, session, terminal) => {
          const t = (session && (model.byKey.get(`${tool}:${session.toLowerCase()}`) || [...model.byKey.values()].find(t => t.tool === tool && t.session === session))) || model.byTerminal.get(terminal);
          if (t) open(t); else say('未找到原对话', true);
        }}
      />
    );
  } else if (center.kind === 'diff') {
    const returnThread = current || findThread(sel.key, sel.terminal);
    middle = (
      <DiffView
        target={center.target}
        threadKey={returnThread?.key || project || 'global'}
        onClose={() => setCenter(returnThread ? { kind: 'thread' } : { kind: 'home' })}
        onSendReview={
          returnThread
            ? (formatted) => {
                setInsert({ nonce: Date.now(), text: formatted, mode: 'return' });
                setCenter({ kind: 'thread' });
                say('已将审查批注填入输入框');
              }
            : undefined
        }
      />
    );
  } else if (center.kind === 'file') {
    middle = (
      <main class="file-view">
        <FilePreviewBody
          target={center.target}
          expanded
          onBack={() => setCenter(current || sel.key ? { kind: 'thread' } : { kind: 'home' })}
          onToggleExpand={() => {
            setCenter(sel.key ? { kind: 'thread' } : { kind: 'home' });
            showInspector('files', browse);
          }}
          onCiteFile={(path) => (setInsert({ nonce: Date.now(), text: `@${path}` }), setCenter({ kind: 'thread' }))}
        />
      </main>
    );
  } else if (current) {
    middle = splitThread ? (
      <div class="split">
        {threadView(current, false)}
        {threadView(splitThread, true)}
      </div>
    ) : (
      threadView(current, false)
    );
  } else {
    middle = (
      <Home
        onRead={markRead}
        device={device}
        connected={connected}
        model={model}
        menuOf={workMenu}
        onOpen={open}
        onOpenTeam={openTeam}
        onAddProject={addProject}
        onSettings={() => setSettings(true)}
        onToast={say}
        onChanged={refresh}
      />
    );
  }

  const activeNav = center.kind === 'home' || center.kind === 'team';

  const shell = (
    <div class={`shell${narrowList ? ' show-list' : ' show-main'}`}>
      <div class="col-side" style={{ width: sideWidth }}>
        <Sidebar
          device={device}
          model={model}
          selectedKey={center.kind === 'thread' ? current?.key || '' : ''}
          teamOpen={center.kind === 'team' ? center.id : ''}
          activeNav={activeNav}
          connected={connected}
          route={routeName(device)}
          onOpen={open}
          onWorkMenu={(item, e) => showMenu(workMenu(item), e)}
          onThreadMenu={(t, e) => showMenu(threadMenu(t), e)}
          onProjectMenu={(name, e) => showMenu(projectMenu(name), e)}
          onOpenTeam={openTeam}
          onNew={newChat}
          onTeam={() => newTeam()}
          onAddProject={addProject}
          onSettings={() => setSettings(true)}
          onHome={goHome}
          onPalette={() => setPalette(true)}
        />
      </div>
      <div class="col-grip" onMouseDown={(e) => dragWidth(e, 'left')} />

      <div class="col-main">
        <div class="compact-actions">
          {!current && <button type="button" class="back-to-list" onClick={() => setNarrowList(true)}>← 项目与对话</button>}
          <button type="button" class="btn quiet" aria-haspopup="dialog" onClick={() => newTeam()}>Agent</button>
          <button type="button" class="btn primary" onClick={() => newChat()}>新建对话</button>
        </div>
        <div class="main-area">{middle}</div>
        {termOpen && (
          <TerminalPanel
            project={project}
            worktree={current?.worktree || ''}
            shells={model.shells}
            focus={termFocus}
            onClose={() => setTermOpen(false)}
            onChanged={refresh}
          />
        )}
      </div>

      {inspector && (
        <>
          {compact
            ? <div class="drawer-shade" aria-hidden="true" onClick={closeInspector} />
            : <div class="col-grip" onMouseDown={(e) => dragWidth(e, 'right')} />}
          <div
            ref={inspectorPanel}
            class={`col-insp${compact ? ' as-drawer' : ''}`}
            role={compact ? 'dialog' : undefined}
            aria-modal={compact || undefined}
            aria-label={compact ? '变更与文件' : undefined}
            tabIndex={compact ? -1 : undefined}
            style={{ width: compact ? undefined : `min(${inspWidth}px, 100vw - ${sideWidth + 440}px)` }}
            onKeyDown={(e) => {
              if (compact && !e.isComposing && !isEditing(e.target) && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
                e.preventDefault();
                closeInspector();
              }
            }}
          >
            <Inspector
              tab={inspectorTab}
              scopeKey={browse ? `proj:${browse}` : current?.key ? `thread:${current.key}` : project ? `proj:${project}` : ''}
              project={project}
              worktree={browse ? '' : current?.worktree || ''}
              workspaces={device?.workspaces || []}
              openDiff={center.kind === 'diff' ? center.target.file.path : ''}
              activeThread={current}
              availableTools={device?.tools || []}
              features={features}
              changesRefreshNonce={changesRefreshNonce}
              onTab={setInspectorTab}
              onOpenDiff={(target) => {
                setDrawer(false);
                setNarrowList(false);
                setCenter({ kind: 'diff', target });
              }}
              onExpandFile={(target) => {
                setDrawer(false);
                setNarrowList(false);
                setCenter({ kind: 'file', target });
              }}
              onCiteFile={(path) => {
                setDrawer(false);
                setNarrowList(false);
                if (current) {
                  setInsert({ nonce: Date.now(), text: `@${path}` });
                  setCenter({ kind: 'thread' });
                } else newChat(project, `@${path} `);
              }}
              onFixGitFailure={(kind, errorText) => {
                setDrawer(false);
                setNarrowList(false);
                const prompt =
                  kind === 'push'
                    ? `Git 推送失败，请帮我排查并安全修复以下错误：\n\`\`\`\n${errorText}\n\`\`\``
                    : `Git 提交失败（例如 pre-commit hook、格式或冲突问题），请帮我修复以下错误并准备重新提交：\n\`\`\`\n${errorText}\n\`\`\``;
                if (current) {
                  setInsert({ nonce: Date.now(), text: prompt, mode: 'return' });
                  setCenter({ kind: 'thread' });
                  say('已将 Git 错误填入当前对话输入框');
                } else {
                  newChat(project, prompt);
                }
              }}
              onClose={closeInspector}
            />
          </div>
        </>
      )}

      {menu && <ContextMenu {...menu} onClose={() => setMenu(null)} />}
      {handoffThread && (
        <HandoffDialog
          from={handoffThread}
          device={device}
          threads={model.all}
          onClose={() => setHandoff('')}
          onDone={(text) => {
            setHandoff('');
            say(text);
            refresh();
          }}
        />
      )}
      {settings && <SettingsDialog onRefresh={refresh} device={device} skin={skin} syncHealth={syncHealth} onSkin={setSkin} onToast={say} onClose={() => setSettings(false)} />}
      {device && (
        <QuickDispatch device={device} model={model} online={connected && device.online}
          dialog={{ open: dispatchProject !== undefined, mode: dispatchMode, project: dispatchProject, fallback: current?.project, close: () => setDispatchProject(undefined) }}
          onMore={(seed) => showNew({ ...seed, together: seed.together ?? true })}
          onOpenTeam={(team) => { openTeam(team); refresh(); }}
          onStarted={openTerminal}
          onSaved={(message) => { refresh(); say(message); }} />
      )}
      {palette && (
        <CommandPalette
          model={model}
          onOpen={open}
          onClose={() => setPalette(false)}
          commands={[
            { label: '新建对话', keys: 'Ctrl+N', run: () => newChat() },
            { label: '发起 Agent', keys: 'Ctrl+Shift+N', run: () => newTeam() },
            ...(current && canRestart(current, features).ok
              ? [{ label: '重启当前对话（重读 MCP / 规则等冷加载配置）', run: () => attempt(() => restartThread(current)) }]
              : []),
            { label: '任务', keys: 'Ctrl+0', run: goHome },
            ...(() => {
              const allEndable = model.all.filter((t) => canEnd(t).ok);
              const idleEndable = allEndable.filter((t) => !t.busy && t.needs !== 'confirm');
              const extra: Array<{ label: string; run: () => void }> = [];
              if (idleEndable.length > 0) {
                extra.push({
                  label: `关闭全部空闲对话 (${idleEndable.length})`,
                  run: () => requestBatchEnd(idleEndable, '关闭空闲对话'),
                });
              }
              if (allEndable.length > 0) {
                extra.push({
                  label: `结束全部运行对话 (${allEndable.length})`,
                  run: () => requestBatchEnd(allEndable, '结束全部运行对话'),
                });
              }
              return extra;
            })(),
            { label: '项目终端', keys: 'Ctrl+J', run: () => setTermOpen((v) => !v) },
            { label: '变更与文件', keys: 'Ctrl+B', run: toggleInspector },
            { label: '添加项目文件夹', run: addProject },
            { label: '设置', run: () => setSettings(true) },
          ]}
        />
      )}
      {endConfirm && (
        <EndThreadsDialog
          title={endConfirm.title}
          threads={endConfirm.threads}
          skipped={endConfirm.skipped}
          busy={endingBatch}
          onClose={() => !endingBatch && setEndConfirm(null)}
          onConfirm={executeBatchEnd}
        />
      )}
      {adding && (
        <AddProject
          device={device}
          onClose={() => setAdding(false)}
          onAdded={() => {
            setAdding(false);
            refresh();
          }}
        />
      )}
      {asking && <Dialog title={asking.title} onClose={() => asking.settle(false)} foot={<>
        <span class="grow" />
        <button type="button" class="btn quiet" onClick={() => asking.settle(false)}>取消</button>
        <button type="button" class="btn danger" onClick={() => asking.settle(true)}>{asking.yes}</button>
      </>}><p class="ask-note">{asking.text}</p></Dialog>}
      {toast && <div role="status" class={`toast${toast.bad ? ' bad' : ''}`}>
        {toast.text}{toast.undo && <button type="button" onClick={toast.undo}>撤销</button>}
      </div>}
      <SharedTooltipHost />
    </div>
  );
  return (
    <WorkProvider model={model} key={envId} device={device} online={connected && !!device?.online} home={center.kind === 'home'} tidy={tidy} tidied={tidied} seen={seen}>
      {shell}
    </WorkProvider>
  );
}

function AddProject({ device, onClose, onAdded }: { device: DeviceInfo | null; onClose: () => void; onAdded: () => void }) {
  const [path, setPath] = useState('');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const add = async (folder: string) => {
    if (!folder.trim() || busy) return;
    setBusy(true);
    setProblem('');
    try {
      await terminalOp({ action: 'project_add', path: folder.trim() });
      onAdded();
    } catch (err: any) {
      setProblem(err?.message || '没有添加');
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="添加项目文件夹"
      onClose={onClose}
      foot={
        <>
          <span class="grow" />
          <button type="button" class="btn quiet" onClick={onClose}>
            取消
          </button>
          <button type="button" class="btn primary" disabled={busy || !path.trim()} onClick={() => add(path)}>
            添加
          </button>
        </>
      }
    >
      {(device?.candidates || []).length > 0 && (
        <div class="pick-list">
          {(device?.candidates || []).slice(0, 8).map((c) => (
            <button key={c.path} type="button" class="pick" onClick={() => add(c.path)}>
              <span class="pick-text">
                <strong>{c.name}</strong>
                <span>{c.path}</span>
              </span>
            </button>
          ))}
        </div>
      )}
      <label class="field">
        <span>电脑上的文件夹路径</span>
        <input
          type="text"
          placeholder="例如 E:\projects\my-app"
          value={path}
          onInput={(e) => setPath((e.target as HTMLInputElement).value)}
          onKeyDown={(e) => e.key === 'Enter' && add(path)}
        />
      </label>
      {problem && <div class="banner bad">{problem}</div>}
    </Dialog>
  );
}

function initialSkin(): string {
  try {
    const asked = new URLSearchParams(window.location.search).get('skin');
    if (asked && SKINS.has(asked)) return asked;
    const native = (window as any).RemoteCliNative?.pref?.('skin');
    if (native && SKINS.has(native)) return native;
    const saved = localStorage.getItem('rcli-skin') || 'paper';
    return SKINS.has(saved) ? saved : 'paper';
  } catch {
    return 'paper';
  }
}

function paintSkin(name: string) {
  const chosen = SKINS.has(name) ? name : 'paper';
  const win = window as any;
  if (typeof win.RemoteCliPaint === 'function') {
    const applied = win.RemoteCliPaint(chosen);
    if (applied?.bg) {
      document.querySelector('meta[name="theme-color"]')?.setAttribute('content', applied.bg);
      try {
        win.RemoteCliNative?.chrome?.(applied.bg);
      } catch {
        // not in the app
      }
    }
    return;
  }
  document.documentElement.dataset.skin = chosen === 'auto' ? 'paper' : chosen;
}

function routeName(device: DeviceInfo | null): string {
  const host = window.location.hostname;
  if (host === '127.0.0.1' || host === 'localhost') return '本机';
  if (host.endsWith('.ts.net') || /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(host)) return 'Tailscale';
  if (host.endsWith('.trycloudflare.com')) return '公网隧道';
  if (/^\/c\/[a-f0-9]{20}\//.test(window.location.pathname)) return '公共中转';
  if (/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)) return '局域网';
  return device?.routes?.length ? '中转' : '已连接';
}

async function runPool<T>(items: T[], concurrency: number, worker: (item: T) => Promise<void>): Promise<void> {
  let cursor = 0;
  const slots = Math.max(1, Math.min(concurrency, items.length));
  await Promise.all(
    Array.from({ length: slots }, async () => {
      while (cursor < items.length) {
        const idx = cursor++;
        await worker(items[idx]);
      }
    }),
  );
}
