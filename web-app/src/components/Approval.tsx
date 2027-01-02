import { useEffect, useState } from 'preact/hooks';
import { answer } from '../runtime/actions';
import { fetchTerminalChunks } from '../runtime/api';
import { ChatTimelineReducer } from '../runtime/chatParser';
import type { Thread } from '../runtime/threads';
import type { ChatMessageItem } from '../runtime/types';

export function RequestText({ text, command }: { text: string; command?: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const long = text.length > 280 || text.split('\n').length > 5;
  const mono = command || /(?:^|[\s`])(?:git|python\d*|powershell|pwsh|bash|sh|npm|node)\s/i.test(text);
  return <div class={`work-question${mono ? ' ask-command' : ''}`}>
    {long && !expanded ? text.slice(0, 280).split('\n').slice(0, 5).join('\n') + '…' : text}
    {long && <button type="button" class="link-btn" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? '收起全文' : '展开全文'}</button>}
  </div>;
}

/** Read just the outstanding decision, never subscribe a grid of live conversations. */
export function Approval({ thread, online, onOpen, onChanged }: {
  thread: Thread; online: boolean; onOpen: (t: Thread) => void; onChanged: () => void;
}) {
  const [question, setQuestion] = useState<ChatMessageItem>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const terminal = thread.terminal;
  useEffect(() => {
    if (!online || !terminal || thread.runtime !== 'chat') return;
    const abort = new AbortController();
    fetchTerminalChunks(terminal.id, 0, 0, abort.signal).then(({ chunks, after }) => {
      if (abort.signal.aborted || after < terminal.seq) return;
      const asks = new ChatTimelineReducer().reset(chunks).filter(m => m.role === 'ask');
      setQuestion(asks.length === 1 ? asks[0] : undefined);
    }).catch(() => { /* The original conversation is always available. */ });
    return () => abort.abort();
  }, [terminal?.id, terminal?.seq, online, thread.runtime]);
  const external = thread.runtime === 'elsewhere' ? thread.record?.ask : null;
  const id = external?.id || question?.askId;
  const options = external?.options || question?.options;
  const high = (external?.risk || question?.risk) === 'high';
  const why = external?.risk_reason || question?.riskReason || '';
  const body = external?.text || question?.text || terminal?.ask || '';
  const command = question?.command || '';
  const complete = Boolean(online && id?.trim() && (body.trim() || command.trim()) && options?.length && options.every(o => o.id?.trim() && o.label?.trim()));
  const decide = async (decision: string) => {
    if (!complete || busy) return;
    setBusy(true);
    try { await answer(thread, id!, decision); onChanged(); }
    catch (err: any) { setError(err.message || '确认失败'); setBusy(false); }
  };
  return <div class="work-actions security-surface" data-security-surface="1">
    {body && body !== command && <RequestText text={body} />}
    {command && <RequestText text={command} command />}
    {high && <strong class="ask-risk-note">高风险{why && ` · ${why}`}</strong>}
    {complete && options!.map(o => <button key={o.id} disabled={busy} class={o.id === 'deny' ? 'link-btn danger-link' : 'btn quiet'}
      onClick={() => void decide(o.id)}>{o.label}</button>)}
    <button class={complete ? 'link-btn' : 'btn primary'} onClick={() => onOpen(thread)}>{complete ? '打开对话' : '去确认'}</button>
    {error && <span role="alert" class="auto-bad">{error}</span>}
  </div>;
}
