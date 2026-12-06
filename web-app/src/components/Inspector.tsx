import type { Thread } from '../runtime/threads';
import type { FilePreviewTarget } from '../runtime/types';
import { ChangesPanel, type DiffTarget } from './ChangesPanel';
import { FileExplorer } from './FileExplorer';
import { SideChatPanel } from './SideChatPanel';

export type InspectorTab = 'changes' | 'files' | 'side';

interface Props {
  tab: InspectorTab;
  /** Conversation or project scope key so file preview memory follows each thread. */
  scopeKey: string;
  project: string;
  worktree: string;
  workspaces: string[];
  openDiff: string;
  activeThread?: Thread | null;
  availableTools?: string[];
  features?: string[];
  changesRefreshNonce?: number;
  onTab: (tab: InspectorTab) => void;
  onOpenDiff: (target: DiffTarget) => void;
  onExpandFile: (target: FilePreviewTarget) => void;
  onCiteFile: (relPath: string, project: string) => void;
  onFixGitFailure?: (kind: 'commit' | 'push', errorText: string) => void;
  onClose: () => void;
}

/** Beside a conversation: what its project's folder has changed, its files, and a read-only side chat. */
export function Inspector(p: Props) {
  return (
    <aside class="inspector" data-focus-region="inspector">
      <div class="insp-head">
        <div class="seg" role="tablist">
          <button type="button" role="tab" aria-selected={p.tab === 'changes'} class={p.tab === 'changes' ? 'on' : ''} onClick={() => p.onTab('changes')}>
            变更
          </button>
          <button type="button" role="tab" aria-selected={p.tab === 'files'} class={p.tab === 'files' ? 'on' : ''} onClick={() => p.onTab('files')}>
            文件
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={p.tab === 'side'}
            class={p.tab === 'side' ? 'on' : ''}
            title="独立只读旁白对话，不改文件、不污染主对话"
            onClick={() => p.onTab('side')}
          >
            旁白
          </button>
        </div>
        <span class="insp-project" title={p.project}>
          {p.project}
        </span>
        <button type="button" class="icon-btn" onClick={p.onClose} title="收起 (Ctrl+B)" aria-label="收起">
          ×
        </button>
      </div>
      <div class="insp-body">
        {p.tab === 'changes' ? (
          <ChangesPanel
            project={p.project}
            worktree={p.worktree}
            openFile={p.openDiff}
            refreshNonce={p.changesRefreshNonce}
            onOpenDiff={p.onOpenDiff}
            onFixGitFailure={p.onFixGitFailure}
          />
        ) : p.tab === 'side' ? (
          <SideChatPanel
            project={p.project}
            activeThread={p.activeThread || null}
            availableTools={p.availableTools || []}
            features={p.features || []}
          />
        ) : (
          <FileExplorer
            scopeKey={p.scopeKey}
            workspaces={p.workspaces}
            activeProject={p.project}
            worktree={p.worktree}
            onExpandPreview={p.onExpandFile}
            onOpenDiff={p.onOpenDiff}
            onCiteFile={p.onCiteFile}
          />
        )}
      </div>
    </aside>
  );
}
