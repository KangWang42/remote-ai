import '../../../web/ui/tidy.js';
import { conversationAction, terminalOp, workAction } from './api';
import type { Thread } from './threads';
import type { TeamTask } from './types';
import type { WorkItem } from './work';

/** One piece of work as `web/ui/tidy.js` takes it. */
export interface TidySubject {
  key: string; title: string; status?: string | null; team?: string; robot?: string;
  terminal?: string; session?: string; tool?: string; dir?: string; folder?: string; elsewhere?: boolean;
}
export interface TidyHost {
  ask(title: string, text: string, yes: string): Promise<boolean>;
  toast(text: string, undo: (() => void) | null, bad?: boolean, ms?: number): void;
  changed(): void;
  reload(): Promise<unknown> | void;
}
export interface Tidy {
  hides(key: string): boolean;
  archive(list: TidySubject[]): void;
  remove(list: TidySubject[]): Promise<void>;
  restore(one: TidySubject): Promise<void>;
  retry(team: string, task: Pick<TeamTask, 'task_id' | 'tool' | 'session'>, tool?: string): Promise<void>;
}

declare global {
  var RemoteTidy: {
    new (host: TidyHost & { send(path: 'work' | 'terminal' | 'conversation', payload: Record<string, unknown>): Promise<unknown> }): Tidy;
    why: { archive(one: TidySubject): string; remove(one: TidySubject): string };
  };
}

export const makeTidy = (host: TidyHost): Tidy => new RemoteTidy({
  ...host,
  send: (path, { action, ...more }) =>
    path === 'work' ? workAction(action as string, more) : path === 'terminal' ? terminalOp({ action, ...more }) : conversationAction({ action, ...more }),
});

export const threadSubject = (t: Thread, status?: string | null): TidySubject => ({
  key: t.key, title: t.title, status: status ?? (t.busy || t.activeTasks ? 'running' : null),
  terminal: t.terminal && (t.runtime === 'chat' || t.runtime === 'screen') ? t.terminal.id : '',
  session: t.session, tool: t.tool, dir: t.project, folder: t.folder, elsewhere: t.runtime === 'elsewhere',
});
export const workSubject = (item: WorkItem): TidySubject => item.thread
  ? { ...threadSubject(item.thread, item.status), title: item.title }
  : { key: item.key, title: item.title, status: item.status, team: item.team?.id, robot: item.robot?.id };
