import { useState } from 'preact/hooks';
import { terminalOp } from '../runtime/api';
import { useConversation } from '../runtime/useConversation';
import { isChatTool, type Thread } from '../runtime/threads';
import { toolLabel } from '../runtime/types';
import { MarkdownView } from './MarkdownView';

interface Props {
  project: string;
  activeThread: Thread | null;
  availableTools: string[];
  features: string[];
}

/**
 * Lightweight Read-Only Side Chat inside Inspector:
 * Lets the user ask quick read-only questions alongside the main conversation without
 * polluting the main thread context or acquiring a workspace write lock (safe with CheckpointSafety).
 */
export function SideChatPanel(props: Props) {
  const { project, activeThread, availableTools, features } = props;
  const tools = availableTools.filter((tool) => isChatTool(tool, features));
  const tool = activeThread && tools.includes(activeThread.tool) ? activeThread.tool : tools[0] || '';
  return <SideChat key={JSON.stringify([project, tool])} project={project} activeThread={activeThread} chatTool={tool} />;
}

function SideChat({ project, activeThread, chatTool }: Pick<Props, 'project' | 'activeThread'> & { chatTool: string }) {
  const [sideTerminalId, setSideTerminalId] = useState('');
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const syntheticThread: Thread | null = sideTerminalId
    ? {
        key: `t:${sideTerminalId}`,
        tool: chatTool,
        title: '只读旁白',
        project,
        folder: activeThread?.folder || '',
        session: '',
        runtime: 'chat',
        busy: false,
        needs: null,
        at: Date.now(),
        preview: '',
        pinned: false,
        place: '',
        worktree: '',
        branch: '',
        team: '',
        terminal: {
          id: sideTerminalId,
          tool: chatTool,
          dir: project,
          folder: activeThread?.folder || '',
          title: '只读旁白',
          state: 'running',
          form: 'chat',
          mode: 'read',
          seq: 0,
          created: Date.now(),
        },
        record: null,
      }
    : null;

  const conv = useConversation(syntheticThread);

  const askSideQuestion = async () => {
    const prompt = question.trim();
    if (!prompt || busy || !project || !chatTool) return;
    setBusy(true);
    setError('');
    try {
      let tid = sideTerminalId;
      if (!tid) {
        const res = await terminalOp({
          action: 'start',
          tool: chatTool,
          dir: project,
          form: 'chat',
          mode: 'read',
          title: `只读旁白 · ${project}`,
          text: prompt,
        });
        tid = String(res?.terminal || '');
        if (!tid) throw new Error('未能启动只读旁白会话');
        setSideTerminalId(tid);
      } else {
        await terminalOp({ action: 'say', terminal: tid, text: prompt });
      }
      setQuestion('');
    } catch (err: any) {
      setError(err?.message || '只读提问未能发出');
    } finally {
      setBusy(false);
    }
  };

  const resetSide = async () => {
    const tid = sideTerminalId;
    setSideTerminalId('');
    setError('');
    if (tid) {
      terminalOp({ action: 'close', terminal: tid }).catch(() => {});
    }
  };

  if (!project) {
    return <div class="pane-empty">先打开一段对话或选择项目，即可在这里发起不影响主对话的只读旁白提问。</div>;
  }

  return (
    <div class="side-chat">
      <div class="side-chat-head">
        <span class="side-chat-badge">只读模式</span>
        <span class="side-chat-note">不改文件 · 不污染主对话</span>
        {sideTerminalId && (
          <button type="button" class="link-btn" onClick={resetSide}>
            清空重来
          </button>
        )}
      </div>

      {error && <div class="banner bad">{error}</div>}

      <div class="side-chat-msgs">
        {conv.messages.length === 0 ? (
          <div class="pane-empty">
            在这里随时询问代码逻辑、架构或排查思路，AI 以只读权限回答，不会改动工作区文件。
          </div>
        ) : (
          conv.messages
            .filter((m) => m.role === 'user' || m.role === 'assistant' || m.role === 'error')
            .map((m) => (
              <div key={m.id} class={`side-chat-msg is-${m.role}`}>
                {m.role === 'user' ? (
                  <div class="side-chat-user">{m.text}</div>
                ) : m.role === 'error' ? (
                  <div class="banner bad">{m.text}</div>
                ) : (
                  <MarkdownView text={m.text} />
                )}
              </div>
            ))
        )}
      </div>

      <form
        class="side-chat-form"
        onSubmit={(e) => {
          e.preventDefault();
          askSideQuestion();
        }}
      >
        <textarea
          rows={2}
          value={question}
          placeholder={chatTool ? `向 ${toolLabel(chatTool)} 提问（只读）` : '当前未检测到可用 AI 工具'}
          disabled={busy || !chatTool}
          onInput={(e) => setQuestion((e.target as HTMLTextAreaElement).value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
              e.preventDefault();
              askSideQuestion();
            }
          }}
        />
        <button type="submit" class="btn primary small" disabled={busy || !question.trim() || !chatTool}>
          {busy ? '发送中…' : '提问'}
        </button>
      </form>
    </div>
  );
}
