import type { Thread } from './threads';
import type { ChatMessageItem, TaskCard, TeamTask } from './types';

export interface TaskSnapshot {
  card: TaskCard;
  thread?: Thread;
}

export const taskLabels: Record<string, string> = {waiting:'等回答', failed:'失败', running:'运行中', queued:'排队', completed:'已完成', done:'已完成', stopped:'已停止', cancelled:'已停止', interrupted:'已中断', paused:'暂停', history:'已结束'};
const priorities = ['waiting', 'failed', 'running', 'queued'];
const priority = (state: string) => priorities.includes(state) ? priorities.indexOf(state) : priorities.length;
export function taskText(task: TaskCard) {
  if (task.state === 'waiting') return task.question || task.note || task.said || '';
  if (task.state === 'failed') return task.error || task.note || task.said || '';
  if (task.state === 'running' || task.state === 'queued') return task.note || task.said || '';
  return task.result || task.said || task.note || task.error || '';
}
export function firstLine(value?: string) {
  return (value || '').trim().split(/\r?\n/, 1)[0].replace(/^[#>*\s]+/, '').replace(/[`*]/g, '').trim();
}
function collectTaskCards(messages: ChatMessageItem[], children: Thread[], tasks: TeamTask[] = []) {
  const cards = new Map<string, TaskCard>();
  const threads = new Map<string, Thread>();
  for (const child of children) {
    const link = child.child!;
    if (!link?.task_id) continue;
    const prior = threads.get(link.task_id);
    if (prior && prior.at >= child.at) continue;
    cards.set(link.task_id, {
      ...link,
      session: child.session,
      said: link.said || child.preview,
      title: link.title || child.title,
      tool: child.tool,
      terminal: child.terminal?.id || '',
      record: { key: child.key, session: child.session, project: child.project, folder: child.folder },
      state: child.needs === 'confirm' ? 'waiting' : link.state || (child.busy ? 'running' : child.terminal?.outcome || 'completed'),
    });
    threads.set(link.task_id, child);
  }
  for (const { task } of messages) {
    if (task && task.kind !== 'consult') {
      const old = cards.get(task.task_id);
      // The saved child can outlive its terminal and the last page of the parent's stream.
      if (old && !task.ended && ['running','queued'].includes(task.state) &&
        (old.ended || (['completed','done','cancelled','failed','stopped'].includes(old.state) && !task.started))) continue;
      cards.set(task.task_id, { ...old, ...task, title: task.title || old?.title || '子任务', terminal: task.terminal || old?.terminal || '' });
    }
  }
  for (const task of tasks) {
    const old = cards.get(task.task_id);
    const thread = threads.get(task.task_id) || children.find(t =>
      (task.terminal && t.terminal?.id === task.terminal) || (task.session && t.session === task.session && t.tool === task.tool));
    if (thread) threads.set(task.task_id, thread);
    cards.set(task.task_id, { ...old, ...task, terminal: task.terminal || old?.terminal || thread?.terminal?.id || '',
      title: task.title || old?.title || '子任务', tool: task.tool || old?.tool || '',
      state: thread?.needs === 'confirm' ? 'waiting' : task.state,
      said: task.said || old?.said });
  }
  // The computer appends its model selection to the event title. Strip only a matching suffix.
  for (const card of cards.values()) {
    const model = card.model || (card.default_model && `工具默认 ${card.default_model}`);
    const suffix = [model, card.effort].filter(Boolean).map(v => ` · ${v}`).join('');
    if (suffix && card.title?.endsWith(suffix)) card.title = card.title.slice(0, -suffix.length);
  }
  return { cards, threads };
}

function attachResults(messages: ChatMessageItem[], cards: Map<string, TaskCard>) {
  // A partial transcript may contain a later delivery before the first one is loaded.
  // Recompute positions from transcript order, retaining only the latest result text.
  const positions = new Map<string, ChatMessageItem>();
  const replaced = new Set<ChatMessageItem>();
  for (const m of messages) {
    if (m.role !== 'relayed' || !m.text.startsWith('【子任务结果】')) continue;
    const parts = m.text.split(/^## 子任务 ([a-f0-9]{8})（/gm);
    const ids = parts.filter((_, i) => i % 2);
    if (!ids.length || !ids.every(id => cards.has(id))) continue;
    ids.forEach((id, i) => {
      if (!positions.has(id)) positions.set(id, m);
      const result = parts[2*i+2].split('\n').slice(1).join('\n').trim();
      const card = cards.get(id)!;
      card.result = result;
      if (result && !card.said) card.said = result.split('\n')[0];
    });
    replaced.add(m);
  }
  return {positions, replaced};
}

/** Merges task events and saved child conversations by task_id, including completed and closed work. */
export function taskSnapshot(messages: ChatMessageItem[], children: Thread[], tasks: TeamTask[] = []): TaskSnapshot[] {
  const { cards, threads } = collectTaskCards(messages, children, tasks);
  attachResults(messages, cards);
  return [...cards.values()].map(card => ({ card, thread: threads.get(card.task_id) }))
    .sort((a,b) => priority(a.card.state) - priority(b.card.state) || (b.card.ended || b.card.started || 0) - (a.card.ended || a.card.started || 0));
}

// The event, the saved worker and the result delivered to its owner describe one task.
export function taskMessages(messages: ChatMessageItem[], children: Thread[]): ChatMessageItem[] {
  if (!children.length && !messages.some(m => m.role === 'task')) return messages;
  const { cards } = collectTaskCards(messages, children);
  const {positions, replaced} = attachResults(messages, cards);
  for (const m of messages) {
    if (m.task && m.task.kind !== 'consult') {
      if (!positions.has(m.task.task_id)) positions.set(m.task.task_id, m);
      replaced.add(m);
    } else if (m.role === 'tool' && /^(派给 |派出子任务)/.test(m.title || m.text)) {
      const words = [m.title, m.text, m.output].join('\n');
      const id = words.match(/\b[a-f0-9]{8}\b/)?.[0];
      const matches = id ? [id] : [...cards.values()].filter(c => c.title && words.includes(c.title)).map(c => c.task_id);
      if (matches.length === 1 && cards.has(matches[0])) {
        if (!positions.has(matches[0])) positions.set(matches[0], m);
        replaced.add(m);
      }
    }
  }
  const anchored = new Map<ChatMessageItem, ChatMessageItem[]>();
  const running: ChatMessageItem[] = [];
  for (const [id, task] of cards) {
    const at = positions.get(id);
    const item: ChatMessageItem = { role: 'task', id: 'saved-task-' + id, task, text: task.title };
    if (at) anchored.set(at, [...(anchored.get(at) || []), item]);
    else if (['running', 'waiting', 'queued'].includes(task.state)) running.push(item);
  }
  return messages.flatMap(m => replaced.has(m) ? anchored.get(m) || [] : [m]).concat(running);
}
