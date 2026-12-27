import type { Thread } from './threads';
import type { ChatMessageItem, TaskCard } from './types';

// The event, the saved worker and the result delivered to its owner describe one task.
export function taskMessages(messages: ChatMessageItem[], children: Thread[]): ChatMessageItem[] {
  if (!children.length && !messages.some(m => m.role === 'task')) return messages;
  const cards = new Map<string, TaskCard>();
  for (const child of children) {
    const link = child.child!;
    cards.set(link.task_id, { ...link, title: child.title, tool: child.tool, terminal: child.terminal?.id || '',
      record: { key: child.key, session: child.session, project: child.project, folder: child.folder } });
  }
  for (const {task} of messages) {
    if (task && task.kind !== 'consult') cards.set(task.task_id, { ...cards.get(task.task_id), ...task });
  }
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
