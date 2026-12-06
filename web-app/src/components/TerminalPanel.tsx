import { useEffect, useRef, useState } from 'preact/hooks';
import * as act from '../runtime/actions';
import { fetchProjectScripts, terminalEmbedUrl, terminalOp } from '../runtime/api';
import type { ProjectScriptEntry, TerminalEntry } from '../runtime/types';
import { ContextMenu, type MenuState } from './ContextMenu';
import { RetainedPaneHost } from './RetainedPaneHost';

interface Props {
  project: string;
  worktree: string;
  shells: TerminalEntry[];
  /** A terminal to show (one just opened elsewhere). */
  focus: string;
  onClose: () => void;
  onChanged: () => void;
}

const KEPT = 6;

/**
 * The project's own terminals, under the conversation. Uses `RetainedPaneHost` so the last few
 * viewed terminals stay mounted across switches, and dispatches script commands once the PTY
 * reports running instead of relying on an arbitrary blind sleep.
 */
export function TerminalPanel({ project, worktree, shells, focus, onClose, onChanged }: Props) {
  const [active, setActive] = useState('');
  const [mounted, setMounted] = useState<string[]>([]);
  const [height, setHeight] = useState(() => {
    try {
      return Number(localStorage.getItem('rcli-term-h')) || 280;
    } catch {
      return 280;
    }
  });
  const [scripts, setScripts] = useState<ProjectScriptEntry[]>([]);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [problem, setProblem] = useState('');
  const pendingCommandRef = useRef<Map<string, string>>(new Map());

  const ordered = [...shells.filter((t) => t.dir === project), ...shells.filter((t) => t.dir !== project)];

  useEffect(() => {
    if (focus) setActive(focus);
  }, [focus]);

  useEffect(() => {
    if (active && shells.some((t) => t.id === active)) return;
    setActive(ordered[0]?.id || '');
  }, [shells.map((t) => t.id).join(','), project]);

  useEffect(() => {
    if (!active) return;
    setMounted((prev) => [active, ...prev.filter((id) => id !== active && shells.some((t) => t.id === id))].slice(0, KEPT));
  }, [active, shells.length]);

  // Flush queued script commands as soon as their newly opened terminal enters `running` state.
  useEffect(() => {
    if (pendingCommandRef.current.size === 0) return;
    for (const [tid, cmd] of Array.from(pendingCommandRef.current.entries())) {
      const entry = shells.find((t) => t.id === tid);
      if (entry && entry.state === 'running') {
        pendingCommandRef.current.delete(tid);
        act.typeInto(tid, cmd + '\r').catch(() => {});
      }
    }
  }, [shells]);

  useEffect(() => {
    if (!project) return setScripts([]);
    let alive = true;
    fetchProjectScripts(project, worktree)
      .then((res) => alive && setScripts(res.scripts || []))
      .catch(() => alive && setScripts([]));
    return () => {
      alive = false;
    };
  }, [project, worktree]);

  const open = async (command = '') => {
    if (!project) return;
    setProblem('');
    try {
      const id = await act.openShell(project);
      setActive(id);
      if (command) {
        pendingCommandRef.current.set(id, command);
        // Fallback safety flush if overview already reports it running before next effect pass.
        window.setTimeout(() => {
          const queued = pendingCommandRef.current.get(id);
          if (queued) {
            pendingCommandRef.current.delete(id);
            act.typeInto(id, queued + '\r').catch(() => {});
          }
        }, 1200);
      }
      onChanged();
    } catch (err: any) {
      setProblem(err?.message || '终端没有打开');
    }
  };

  const close = async (id: string) => {
    pendingCommandRef.current.delete(id);
    try {
      await terminalOp({ action: 'close', terminal: id });
      onChanged();
    } catch (err: any) {
      setProblem(err?.message || '终端没有关闭');
    }
  };

  const drag = (e: MouseEvent) => {
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = height;
    let h = h0;
    const move = (ev: MouseEvent) => {
      h = Math.max(140, Math.min(window.innerHeight * 0.7, h0 + (y0 - ev.clientY)));
      setHeight(h);
    };
    const up = () => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      try {
        localStorage.setItem('rcli-term-h', String(Math.round(h)));
      } catch {
        // the height lasts as long as the page
      }
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  return (
    <section class="term-panel" data-focus-region="terminal" style={{ height: `${height}px` }}>
      <div class="term-grip" onMouseDown={drag} />
      <div class="term-bar">
        <div class="term-tabs">
          {ordered.map((t) => (
            <span key={t.id} class={`term-tab${t.id === active ? ' on' : ''}`}>
              <button type="button" onClick={() => setActive(t.id)} title={t.dir}>
                {t.dir === project ? t.title || '终端' : `${t.dir} · ${t.title || '终端'}`}
              </button>
              <button type="button" class="term-x" onClick={() => close(t.id)} aria-label="关闭终端">
                ×
              </button>
            </span>
          ))}
          <button type="button" class="btn quiet small" disabled={!project} onClick={() => open()} title={project ? `在 ${project} 中打开终端` : '先选一个项目'}>
            + 终端
          </button>
          {scripts.length > 0 && (
            <button
              type="button"
              class="btn quiet small"
              onClick={(e) =>
                setMenu({
                  x: (e as MouseEvent).clientX,
                  y: (e as MouseEvent).clientY,
                  items: scripts.slice(0, 16).map((s) => ({ label: s.name, hint: s.command, run: () => open(s.command) })),
                })
              }
            >
              运行脚本
            </button>
          )}
        </div>
        {problem && <span class="term-problem">{problem}</span>}
        <button type="button" class="icon-btn" onClick={onClose} title="收起 (Ctrl+J)" aria-label="收起">
          ×
        </button>
      </div>
      <div class="term-body">
        {mounted.length === 0 ? (
          <div class="pane-empty">{project ? `在 ${project} 中打开一个终端` : '先选一个项目'}</div>
        ) : (
          mounted.map((id) => (
            <RetainedPaneHost key={id} paneId={`term:${id}`} active={id === active} anchorName={`--rcli-term-${id.slice(0, 8)}`}>
              <iframe src={terminalEmbedUrl(id)} title="终端" class="screen-frame" />
            </RetainedPaneHost>
          ))
        )}
      </div>
      {menu && <ContextMenu {...menu} onClose={() => setMenu(null)} />}
    </section>
  );
}
