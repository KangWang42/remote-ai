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
  const replaced = new Set<string>();
  for (const m of messages) {
    if (m.role !== 'relayed' || !m.text.startsWith('【子任务结果】')) continue;
    const parts = m.text.split(/^## 子任务 ([a-f0-9]{8})（/gm);
    if (parts.length < 3) continue;
    const ids = parts.filter((_, i) => i % 2);
    if (!ids.every(id => cards.has(id))) continue;
    ids.forEach((id, i) => {
      const result = parts[2*i+2].split('\n').slice(1).join('\n').trim();
      const card = cards.get(id)!;
      card.result = result;
      if (!card.said) card.said = result.split('\n')[0];
    });
    replaced.add(m.id);
  }
  const out: ChatMessageItem[] = [];
  for (const m of messages) {
    if (replaced.has(m.id)) continue;
    if (!m.task || m.task.kind === 'consult') out.push(m);
    else if (cards.has(m.task.task_id)) {
      out.push({ ...m, task: cards.get(m.task.task_id) });
      cards.delete(m.task.task_id);
    }
  }
  for (const task of cards.values()) out.push({ role: 'task', id: 'saved-task-' + task.task_id, task, text: task.title });
  return out;
}
