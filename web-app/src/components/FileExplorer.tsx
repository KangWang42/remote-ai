import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { fileViewerUrl, gitStatus, listFiles, readFileBytes } from '../runtime/api';
import { fileMemory, type FileFilterMode } from '../runtime/fileMemory';
import { useFileManager } from '../runtime/useFileManager';
import { useModal } from '../runtime/useModal';
import { formatExactTime, formatRelativeTime, getRecencyTier, isToday, normalizeMs } from '../runtime/time';
import type { FileEntry, FilePreviewTarget, GitFileSummary } from '../runtime/types';
import type { DiffTarget } from './ChangesPanel';
import { MarkdownView } from './MarkdownView';
import { SelectPopover } from './SelectPopover';
import { FolderTree } from './FolderTree';

type PreviewKind = 'markdown' | 'image' | 'rich' | 'text';

const IMAGE_EXTS: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif',
  svg: 'image/svg+xml',
  bmp: 'image/bmp',
  ico: 'image/x-icon',
};

const RICH_EXTS = new Set(['pdf', 'docx', 'xlsx', 'xls', 'xlsm', 'ods', 'pptx', 'csv', 'tsv', 'ipynb']);
const MD_EXTS = new Set(['md', 'mdx', 'markdown']);

function fileExt(name: string): string {
  const dot = name.lastIndexOf('.');
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
}

function detectKind(name: string): PreviewKind {
  const ext = fileExt(name);
  if (MD_EXTS.has(ext)) return 'markdown';
  if (IMAGE_EXTS[ext]) return 'image';
  if (RICH_EXTS.has(ext)) return 'rich';
  return 'text';
}

function fileBadge(entry: FileEntry): { tag: string; cls: string } {
  if (entry.dir) return { tag: 'DIR', cls: 'ft-dir' };
  const ext = fileExt(entry.name);
  if (MD_EXTS.has(ext)) return { tag: 'MD', cls: 'ft-md' };
  if (IMAGE_EXTS[ext]) return { tag: 'IMG', cls: 'ft-img' };
  if (ext === 'pdf') return { tag: 'PDF', cls: 'ft-doc' };
  if (ext === 'docx' || ext === 'doc') return { tag: 'DOC', cls: 'ft-doc' };
  if (ext === 'xlsx' || ext === 'xls' || ext === 'csv') return { tag: 'XLS', cls: 'ft-xls' };
  if (ext === 'pptx') return { tag: 'PPT', cls: 'ft-doc' };
  if (['ts', 'tsx', 'js', 'jsx', 'mjs', 'cjs'].includes(ext)) return { tag: ext.toUpperCase().slice(0, 3), cls: 'ft-code' };
  if (['py', 'cs', 'java', 'swift', 'rs', 'go', 'r', 'cpp', 'c', 'h', 'sh', 'ps1'].includes(ext)) {
    return { tag: ext.toUpperCase().slice(0, 3), cls: 'ft-code' };
  }
  if (['json', 'yaml', 'yml', 'toml', 'xml', 'css', 'html', 'ini', 'env'].includes(ext)) {
    return { tag: ext.toUpperCase().slice(0, 3), cls: 'ft-cfg' };
  }
  return { tag: (ext || 'TXT').toUpperCase().slice(0, 3), cls: 'ft-txt' };
}

function formatSize(bytes?: number): string {
  if (bytes === undefined || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function looksBinary(bytes: Uint8Array): boolean {
  const limit = Math.min(bytes.byteLength, 4096);
  let suspicious = 0;
  for (let i = 0; i < limit; i++) {
    const b = bytes[i];
    if (b === 0) return true;
    if (b < 7 || (b > 14 && b < 32)) suspicious++;
  }
  return limit > 0 && suspicious / limit > 0.2;
}

interface PreviewProps {
  target: FilePreviewTarget;
  expanded?: boolean;
  onBack?: () => void;
  onToggleExpand?: () => void;
  onCiteFile?: (relPath: string, projectDir: string) => void;
}

/** Inline or full-center live previewer for code, Markdown, images and rich Office/PDF documents. */
export function FilePreviewBody({ target, expanded = false, onBack, onToggleExpand, onCiteFile }: PreviewProps) {
  const kind = detectKind(target.name);
  const fullPath = target.path ? `${target.path}/${target.name}` : target.name;
  const viewerUrl = fileViewerUrl(target.dir, target.path, target.name);

  const [loading, setLoading] = useState(kind !== 'rich');
  const [err, setErr] = useState('');
  const [text, setText] = useState('');
  const [isBinary, setIsBinary] = useState(false);
  const [truncated, setTruncated] = useState(false);
  const [size, setSize] = useState(0);
  const [imgUrl, setImgUrl] = useState('');
  const [actualSize, setActualSize] = useState(false);
  const [mdMode, setMdMode] = useState<'rendered' | 'source'>(() => fileMemory.getPreview(target).mdMode);
  const [copied, setCopied] = useState<'' | 'done' | 'failed'>('');
  const bodyRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setMdMode(fileMemory.getPreview(target).mdMode);
  }, [target.dir, fullPath]);

  useEffect(() => {
    if (loading || err || kind === 'rich') return;
    const savedTop = fileMemory.getPreview(target).scrollTop;
    if (!savedTop) return;
    const raf = window.requestAnimationFrame(() => {
      if (bodyRef.current) bodyRef.current.scrollTop = savedTop;
    });
    return () => window.cancelAnimationFrame(raf);
  }, [loading, err, target.dir, fullPath, mdMode, kind]);

  useEffect(() => {
    setErr('');
    setText('');
    setIsBinary(false);
    setTruncated(false);
    setSize(0);
    setCopied('');
    setActualSize(false);

    if (kind === 'rich') {
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    let alive = true;
    let objectUrl = '';
    setLoading(true);

    const maxBytes = kind === 'image' ? 6 * 1024 * 1024 : 512 * 1024;
    readFileBytes(target.dir, fullPath, maxBytes, controller.signal)
      .then((res) => {
        if (!alive) return;
        setSize(res.size);
        setTruncated(res.truncated);
        if (kind === 'image') {
          const mime = IMAGE_EXTS[fileExt(target.name)] || 'application/octet-stream';
          const copy = new Uint8Array(res.bytes.byteLength);
          copy.set(res.bytes);
          objectUrl = URL.createObjectURL(new Blob([copy], { type: mime }));
          setImgUrl(objectUrl);
          return;
        }
        if (looksBinary(res.bytes)) {
          setIsBinary(true);
          return;
        }
        const decoder = new TextDecoder('utf-8', { fatal: false });
        setText(decoder.decode(res.bytes));
      })
      .catch((e: any) => {
        if (!alive || e?.name === 'AbortError') return;
        setErr(e?.message || '读取文件失败');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setImgUrl('');
    };
  }, [target.dir, fullPath, kind]);

  const lines = useMemo(() => {
    if (!text) return [];
    const arr = text.split(/\r?\n/);
    if (arr.length > 1 && arr[arr.length - 1] === '') arr.pop();
    return arr;
  }, [text]);

  const handleCopy = async () => {
    if (!text) return;
    setCopied((await window.RemoteCopy(text)) ? 'done' : 'failed');
    window.setTimeout(() => setCopied(''), 1600);
  };

  return (
    <div class={`fpreview${expanded ? ' is-expanded' : ''}`}>
      <header class="fpreview-head">
        <div class="fpreview-title-wrap">
          {onBack && (
            <button type="button" class="ghost-btn compact" onClick={onBack}>
              ← {expanded ? '返回对话' : '返回目录'}
            </button>
          )}
          <div class="fpreview-meta">
            <strong class="fpreview-name" title={fullPath}>
              {target.name}
            </strong>
            <span class="fpreview-sub">
              {target.dir}/{fullPath}
              {size > 0 ? ` · ${formatSize(size)}` : ''}
              {lines.length > 0 ? ` · ${lines.length} 行` : ''}
            </span>
          </div>
        </div>

        <div class="fpreview-actions">
          {kind === 'markdown' && !loading && !err && (
            <div class="seg-mini">
              <button
                type="button"
                class={mdMode === 'rendered' ? 'active' : ''}
                onClick={() => {
                  setMdMode('rendered');
                  fileMemory.savePreview(target, { mdMode: 'rendered' });
                }}
              >
                预览
              </button>
              <button
                type="button"
                class={mdMode === 'source' ? 'active' : ''}
                onClick={() => {
                  setMdMode('source');
                  fileMemory.savePreview(target, { mdMode: 'source' });
                }}
              >
                源码
              </button>
            </div>
          )}
          {onCiteFile && (
            <button
              type="button"
              class="primary-btn compact"
              title="将此文件路径插入当前对话输入框，方便让 AI 检查或修改"
              onClick={() => onCiteFile(fullPath, target.dir)}
            >
              引用给 AI
            </button>
          )}
          {text && (
            <button type="button" class="ghost-btn compact" onClick={handleCopy}>
              {copied === 'done' ? '已复制' : copied ? '没能复制' : '复制'}
            </button>
          )}
          {onToggleExpand && (
            <button type="button" class="ghost-btn compact" onClick={onToggleExpand}>
              {expanded ? '收起到右侧' : '大屏预览'}
            </button>
          )}
          <a class="ghost-btn compact" href={viewerUrl} target="_blank" rel="noreferrer" title="在独立查看器打开">
            ↗
          </a>
        </div>
      </header>

      <div
        ref={bodyRef}
        class="fpreview-body"
        onScroll={(e) => {
          const el = e.currentTarget as HTMLDivElement;
          fileMemory.savePreview(target, { scrollTop: el.scrollTop });
        }}
      >
        {loading ? (
          <div class="empty-hint">正在读取文件内容…</div>
        ) : err ? (
          <div class="panel-feedback is-error" style={{ margin: '14px' }}>
            {err}
          </div>
        ) : kind === 'rich' ? (
          <iframe src={`${viewerUrl}&embedded=1`} title={target.name} class="fpreview-iframe" />
        ) : kind === 'image' ? (
          <div class="fpreview-image-stage">
            {truncated ? <a href={viewerUrl} target="_blank" rel="noreferrer">在完整查看器打开大图</a> :
              imgUrl ? <button type="button" class={actualSize ? 'image-actual' : ''} aria-pressed={actualSize}
                title={actualSize ? '适应窗口' : '原始大小'} onClick={() => setActualSize(!actualSize)}>
                <img src={imgUrl} alt={target.name} /></button> : <div class="empty-hint">图片无法显示</div>}
          </div>
        ) : isBinary ? (
          <div class="empty-hint">
            <p>该文件为二进制内容，无法以纯文本显示。</p>
            <a class="ghost-btn compact" href={viewerUrl} target="_blank" rel="noreferrer">
              使用完整查看器打开
            </a>
          </div>
        ) : kind === 'markdown' && mdMode === 'rendered' ? (
          <div class="fpreview-md">
            <MarkdownView text={text} />
          </div>
        ) : (
          <div class="fpreview-code">
            {lines.length === 0 ? (
              <div class="empty-hint">（空文件）</div>
            ) : (
              lines.map((line, i) => (
                <div key={i} class="code-row">
                  <span class="code-ln">{i + 1}</span>
                  <span class="code-tx">{line || ' '}</span>
                </div>
              ))
            )}
          </div>
        )}
        {truncated && (
          <div class="diff-truncated">
            文件较大，已预览前 {kind === 'image' ? '6 MB' : '512 KB'}；可点击右上角 ↗ 在完整查看器查看全部。
          </div>
        )}
      </div>
    </div>
  );
}

type FileSortMode = 'name' | 'modified' | 'size' | 'type';

const SORT_KEY = 'rcli-console-files-sort-v1';
function loadFileSort(): FileSortMode {
  try {
    const value = localStorage.getItem(SORT_KEY);
    return value === 'modified' || value === 'size' || value === 'type' ? value : 'name';
  } catch {
    return 'name';
  }
}
function saveFileSort(mode: FileSortMode) {
  try {
    localStorage.setItem(SORT_KEY, mode);
  } catch {
    // kept for this page only
  }
}

const GIT_STATUS_TITLE: Record<string, string> = {
  M: 'Git 已修改',
  A: 'Git 新增',
  D: 'Git 已删除',
  R: 'Git 重命名',
  '?': 'Git 未跟踪新文件',
  U: 'Git 未跟踪新文件',
};

interface ExplorerProps {
  /** Conversation or project scope key so each thread remembers its own folder & previewed file. */
  scopeKey: string;
  workspaces: string[];
  activeProject: string;
  worktree?: string;
  onExpandPreview: (target: FilePreviewTarget) => void;
  onOpenDiff?: (target: DiffTarget) => void;
  onCiteFile?: (relPath: string, projectDir: string) => void;
}

/** Project file explorer with per-thread memory, recency & Git change badges, sort/filter controls, and live preview. */
export function FileExplorer({ scopeKey, workspaces, activeProject, worktree = '', onExpandPreview, onOpenDiff, onCiteFile }: ExplorerProps) {
  const initial = fileMemory.resolve(scopeKey, activeProject, workspaces);
  const [browseDir, setBrowseDir] = useState(initial.browseDir);
  const [folderPath, setFolderPath] = useState(initial.folderPath);
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [listed, setListed] = useState('');
  const [manage, setManage] = useState(false);
  const [canUpload, setCanUpload] = useState(false);
  const [wide, setWide] = useState(false);
  const [showTree, setShowTree] = useState(true);
  const [selectedFile, setSelectedFile] = useState('');
  const [reverse, setReverse] = useState(false);
  const [history, setHistory] = useState<{ back: string[]; forward: string[] }>({ back: [], forward: [] });
  const host = useModal(() => setWide(false), wide);
  const [gitFilesList, setGitFilesList] = useState<GitFileSummary[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [search, setSearch] = useState('');
  const [showHidden, setShowHidden] = useState(false);
  const [sortMode, setSortMode] = useState<FileSortMode>(loadFileSort);
  const [filterMode, setFilterMode] = useState<FileFilterMode>(initial.filterMode);
  const [previewTarget, setPreviewTarget] = useState<FilePreviewTarget | null>(initial.previewTarget);
  const [tick, setTick] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const activeScopeRef = useRef(scopeKey);
  const workspacesKey = workspaces.join('|');

  const activeWorktree = browseDir === activeProject ? worktree : '';
  const locationKey = JSON.stringify([browseDir, folderPath]);

  const updateState = (next: {
    browseDir?: string;
    folderPath?: string;
    previewTarget?: FilePreviewTarget | null;
    filterMode?: FileFilterMode;
  }) => {
    const resolved = {
      browseDir: next.browseDir !== undefined ? next.browseDir : browseDir,
      folderPath: next.folderPath !== undefined ? next.folderPath : folderPath,
      previewTarget: next.previewTarget !== undefined ? next.previewTarget : previewTarget,
      filterMode: next.filterMode !== undefined ? next.filterMode : filterMode,
    };
    setBrowseDir(resolved.browseDir);
    setFolderPath(resolved.folderPath);
    setPreviewTarget(resolved.previewTarget);
    setFilterMode(resolved.filterMode);
    fileMemory.save(scopeKey, resolved);
  };

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  // Restore remembered folder & open file whenever the user switches conversations or projects.
  useEffect(() => {
    if (scopeKey === activeScopeRef.current && browseDir) return;
    activeScopeRef.current = scopeKey;
    const restored = fileMemory.resolve(scopeKey, activeProject, workspaces);
    setBrowseDir(restored.browseDir);
    setFolderPath(restored.folderPath);
    setPreviewTarget(restored.previewTarget);
    setFilterMode(restored.filterMode);
    setSearch('');
  }, [scopeKey, activeProject, workspacesKey]);

  useEffect(() => {
    setHistory({ back: [], forward: [] });
  }, [browseDir, scopeKey]);

  useEffect(() => {
    if (!browseDir) {
      setEntries([]);
      setGitFilesList([]);
      return;
    }
    let alive = true;
    setLoading(true);
    setErr('');
    setNow(Date.now());
    listFiles(browseDir, folderPath)
      .then((res) => {
        if (!alive) return;
        setEntries(res.entries || []);
        setListed(locationKey);
        setManage(res.manage);
        setCanUpload(res.upload);
        setMore(!!res.more);
      })
      .catch((e: any) => {
        if (!alive) return;
        setEntries([]);
        setManage(false);
        setCanUpload(false);
        setErr(e?.message || '无法读取目录');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [browseDir, folderPath, tick]);

  // Fetch Git status for the selected project to surface uncommitted file & directory badges
  useEffect(() => {
    if (!browseDir) {
      setGitFilesList([]);
      return;
    }
    let alive = true;
    gitStatus(browseDir, activeWorktree)
      .then((res) => {
        if (!alive) return;
        setGitFilesList(res?.is_repo ? res.files || [] : []);
      })
      .catch(() => {
        if (alive) setGitFilesList([]);
      });
    return () => {
      alive = false;
    };
  }, [browseDir, activeWorktree, tick]);

  const { gitFileMap, gitDirCounts } = useMemo(() => {
    const files = new Map<string, GitFileSummary>();
    const dirs = new Map<string, number>();
    for (const f of gitFilesList) {
      const norm = f.path.replace(/\\/g, '/').replace(/^\/+/, '');
      files.set(norm, f);
      const parts = norm.split('/');
      for (let i = 1; i < parts.length; i++) {
        const prefix = parts.slice(0, i).join('/');
        dirs.set(prefix, (dirs.get(prefix) || 0) + 1);
      }
    }
    return { gitFileMap: files, gitDirCounts: dirs };
  }, [gitFilesList]);

  const visibleBase = useMemo(() => {
    const q = search.trim().toLowerCase();
    return listed === locationKey ? entries.filter((e) => (showHidden || !e.hidden) && (!q || e.name.toLowerCase().includes(q))) : [];
  }, [entries, showHidden, search, listed, locationKey]);

  const entryGitState = (entry: FileEntry) => {
    const rel = folderPath ? `${folderPath}/${entry.name}` : entry.name;
    const gitFile = !entry.dir ? gitFileMap.get(rel) : undefined;
    const dirChanges = entry.dir ? gitDirCounts.get(rel) || 0 : 0;
    return { rel, gitFile, dirChanges, hasChange: Boolean(gitFile) || dirChanges > 0 };
  };

  const todayCount = useMemo(
    () => visibleBase.filter((e) => isToday(e.modified, now)).length,
    [visibleBase, now],
  );
  const changedCount = useMemo(
    () => visibleBase.filter((e) => entryGitState(e).hasChange).length,
    [visibleBase, folderPath, gitFileMap, gitDirCounts],
  );

  const filtered = useMemo(() => {
    const list = visibleBase.filter((e) => {
      if (filterMode === 'today') return isToday(e.modified, now);
      if (filterMode === 'changed') return entryGitState(e).hasChange;
      return true;
    });
    return list.sort((a, b) => {
      if (a.dir !== b.dir) return a.dir ? -1 : 1;
      const diff = sortMode === 'modified' ? normalizeMs(b.modified) - normalizeMs(a.modified)
        : sortMode === 'size' ? (b.size || 0) - (a.size || 0)
        : sortMode === 'type' ? fileExt(a.name).localeCompare(fileExt(b.name)) : 0;
      return (reverse ? -1 : 1) * (diff || a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }));
    });
  }, [visibleBase, filterMode, sortMode, reverse, now, folderPath, gitFileMap, gitDirCounts]);

  const hiddenCount = useMemo(() => entries.filter((e) => e.hidden).length, [entries]);

  const sortBy = (next: FileSortMode) => {
    setReverse(sortMode === next && !reverse);
    setSortMode(next);
    saveFileSort(next);
  };
  const crumbs = folderPath ? folderPath.split('/').filter(Boolean) : [];
  const parent = crumbs.slice(0, -1).join('/');
  const go = (path: string, direction?: 'back' | 'forward') => {
    if (path === folderPath) return;
    setHistory(prev => direction === 'back'
      ? { back: prev.back.slice(0, -1), forward: [...prev.forward, folderPath] }
      : { back: [...prev.back, folderPath], forward: direction === 'forward' ? prev.forward.slice(0, -1) : [] });
    updateState({ folderPath: path, previewTarget: null, filterMode: 'all' });
    setSearch('');
    manager.root.current?.focus({ preventScroll: true });
    manager.root.current?.querySelector('.file-scroll')?.scrollTo(0, 0);
  };
  const targetFor = (name: string) => ({ dir: browseDir, path: folderPath, name });
  const manager = useFileManager({
    dir: browseDir, folder: folderPath, entries: filtered, manage: manage && listed === locationKey,
    upload: canUpload && listed === locationKey,
    navigate: go,
    open: name => {
      if (filtered.find(entry => entry.name === name)?.dir) go(folderPath ? `${folderPath}/${name}` : name);
      else { updateState({ previewTarget: targetFor(name) }); setWide(false); }
    },
    up: () => go(parent),
    select: setSelectedFile,
    refresh: () => setTick(n => n + 1),
  });

  if (!browseDir) {
    return <div class="empty-hint">请先在左侧添加至少一个项目文件夹，即可在此快速浏览与预览所有文件。</div>;
  }

  const projectOptions = (workspaces.length > 0 ? workspaces : [browseDir]).map((w) => ({
    value: w,
    label: w,
  }));

  return (
    <div ref={host} class={`file-host${wide ? ' file-wide' : ''}`} role={wide ? 'dialog' : undefined}
      aria-label="项目文件管理器" aria-modal={wide || undefined} tabIndex={-1}>
      {previewTarget && <FilePreviewBody target={previewTarget} onBack={() => updateState({ previewTarget: null })}
        onToggleExpand={() => onExpandPreview(previewTarget)} onCiteFile={onCiteFile} />}
      <div class="files-panel fm" ref={manager.root} tabIndex={-1} hidden={!!previewTarget}>
        <div class="files-top-row">
          {wide && <button type="button" class="icon-btn file-tree-toggle" title="切换文件夹树"
            aria-pressed={showTree} onClick={() => setShowTree(!showTree)}>目录树</button>}
          <button type="button" class="icon-btn" title="后退" disabled={!history.back.length}
            onClick={() => go(history.back[history.back.length - 1], 'back')}>←</button>
          <button type="button" class="icon-btn" title="前进" disabled={!history.forward.length}
            onClick={() => go(history.forward[history.forward.length - 1], 'forward')}>→</button>
          <button type="button" class="icon-btn" title="上一级 (Alt+↑)" disabled={!folderPath} onClick={() => go(parent)}>↑</button>
          <div style={{ flex: 1, minWidth: 0 }}>
            <SelectPopover
              compact
              label="项目目录"
              value={browseDir}
              options={projectOptions}
              onChange={(next) => {
                const remembered = fileMemory.resolveProject(next, workspaces);
                updateState({
                  browseDir: remembered.browseDir,
                  folderPath: remembered.folderPath,
                  previewTarget: remembered.previewTarget,
                  filterMode: remembered.filterMode,
                });
                setSearch('');
                setWide(false);
              }}
            />
          </div>
          <button
            type="button"
            class={`icon-btn${showHidden ? ' is-on' : ''}`}
            title={showHidden ? '隐藏点文件' : `显示隐藏文件 (${hiddenCount})`}
            onClick={() => setShowHidden((v) => !v)}
          >
            {showHidden ? '显隐' : '隐藏'}
          </button>
          <button type="button" class="icon-btn" title="刷新目录" onClick={() => setTick((n) => n + 1)}>
            ↻
          </button>
          <button type="button" class="icon-btn file-wide-btn" title={wide ? '收回侧栏' : '展开文件管理器'}
            aria-pressed={wide} onClick={() => setWide(!wide)}>{wide ? '收起' : '展开'}</button>
        </div>

        <div class="file-location">
          <div class="files-crumb">
            <button
              type="button"
              class={`crumb-btn${crumbs.length === 0 ? ' current' : ''}`}
              data-folder=""
              onClick={() => go('')}
            >
              {browseDir}
            </button>
            {crumbs.map((seg, idx) => {
              const target = crumbs.slice(0, idx + 1).join('/');
              const isLast = idx === crumbs.length - 1;
              return (
                <span key={target} class="crumb-seg">
                  <span class="crumb-sep">/</span>
                  <button
                    type="button"
                    class={`crumb-btn${isLast ? ' current' : ''}`}
                    disabled={isLast}
                    data-folder={target}
                    onClick={() => go(target)}
                  >
                    {seg}
                  </button>
                </span>
              );
            })}
          </div>

          <input
            type="search"
            class="search-input compact-search"
            autoComplete="off"
            autocapitalize="off"
            spellcheck={false}
            aria-label="筛选当前目录文件"
            placeholder="筛选当前目录文件…"
            value={search}
            onInput={(e) => setSearch((e.target as HTMLInputElement).value)}
          />
        </div>

        <input type="file" hidden multiple ref={manager.picker} onChange={manager.upload} />
        <div class="fm-bar" role="group" aria-label="文件操作" />
        {manager.progress && <div class="file-progress" role="status" data-console-idle="busy">
          <span>{manager.progress.text} · {manager.progress.percent}%</span>
          <button type="button" class="ghost-btn compact" onClick={manager.cancel}>取消传输</button>
          <progress value={manager.progress.percent} max={100} />
        </div>}
        <div class="files-controls">
          <div class="mini-pills" role="tablist" aria-label="文件筛选">
            <button
              type="button"
              role="tab"
              aria-selected={filterMode === 'all'}
              class={`filter-pill${filterMode === 'all' ? ' on' : ''}`}
              onClick={() => updateState({ filterMode: 'all' })}
            >
              全部
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filterMode === 'today'}
              class={`filter-pill${filterMode === 'today' ? ' on' : ''}`}
              onClick={() => updateState({ filterMode: filterMode === 'today' ? 'all' : 'today' })}
            >
              今日{todayCount > 0 ? <span class="pill-n">{todayCount}</span> : null}
            </button>
            {gitFilesList.length > 0 && (
              <button
                type="button"
                role="tab"
                aria-selected={filterMode === 'changed'}
                class={`filter-pill${filterMode === 'changed' ? ' on' : ''}`}
                onClick={() => updateState({ filterMode: filterMode === 'changed' ? 'all' : 'changed' })}
              >
                有改动{changedCount > 0 ? <span class="pill-n">{changedCount}</span> : null}
              </button>
            )}
          </div>
          <button
            type="button"
            class={`files-sort-btn${sortMode === 'modified' ? ' on' : ''}`}
            title={sortMode === 'modified' ? '当前按最近修改优先排序，点击切换为按名称排序' : '当前按名称排序，点击切换为最近修改优先'}
            onClick={() => sortBy(sortMode === 'name' ? 'modified' : 'name')}
          >
            {({ modified: '修改时间', name: '按名称', size: '大小', type: '类型' })[sortMode]}
            {(sortMode === 'modified' || sortMode === 'size') !== reverse ? ' ↓' : ' ↑'}
          </button>
        </div>

        {err && <div class="panel-feedback is-error">{err}</div>}
        <div class="file-content">
          {wide && showTree && <FolderTree key={browseDir} project={browseDir} current={folderPath}
            entries={listed === locationKey ? entries : []} hidden={showHidden} revision={tick} navigate={go} />}
          <div class="file-scroll" aria-busy={loading}>
            {wide && <div class="file-columns">
              {(['name','modified','type','size'] as const).map(key =>
                <button type="button" onClick={() => sortBy(key)} class={sortMode === key ? 'current' : ''}>
                  {({ name: '名称', modified: '修改时间', type: '类型', size: '大小' })[key]}
                  {sortMode === key ? (key === 'modified' || key === 'size') !== reverse ? ' ↓' : ' ↑' : ''}
                </button>)}
            </div>}
            {loading && listed !== locationKey ? (
              <div class="empty-hint">正在加载项目文件…</div>
            ) : filtered.length === 0 ? (
              <div class="empty-hint">
                {search
                  ? `未找到包含“${search}”的文件`
                  : filterMode === 'today'
                    ? '当前目录今日没有修改记录'
                    : filterMode === 'changed'
                      ? '当前目录没有未提交的 Git 改动'
                      : hiddenCount > 0 && !showHidden
                        ? `此目录仅有 ${hiddenCount} 个隐藏项，可点击上方“隐藏”按钮显示`
                        : '空目录'}
              </div>
            ) : (
              <div class="file-rows">
                {crumbs.length > 0 && (
                  <button
                    type="button"
                    class="file-row"
                    data-folder={parent}
                    onClick={() => go(parent)}
                  >
                    <span class="file-badge ft-dir">..</span>
                    <span class="file-name">返回上级目录</span>
                  </button>
                )}
                {filtered.map((entry) => {
                  const badge = fileBadge(entry);
                  const tier = getRecencyTier(entry.modified, now);
                  const exact = formatExactTime(entry.modified);
                  const relTime = formatRelativeTime(entry.modified, now);
                  const { gitFile, dirChanges } = entryGitState(entry);
                  const gitCode = gitFile ? (gitFile.status === '?' ? 'U' : gitFile.status) : '';
                  const recClass = tier === 'recent' ? ' is-recent' : tier === 'today' ? ' is-today' : '';
                  const gitClass = gitFile || dirChanges > 0 ? ' is-git-changed' : '';
                  return (
                    <div key={entry.name} data-entry={entry.name}
                      data-folder={entry.dir ? (folderPath ? `${folderPath}/${entry.name}` : entry.name) : undefined}
                      draggable={manage}
                      class={`file-row-wrap${entry.hidden ? ' is-hidden' : ''}${recClass}${gitClass}`}>
                      <button type="button" data-pick="" aria-label={`选择 ${entry.name}`} />
                      <button
                        type="button"
                        class="file-row"
                        data-open=""
                        title={`${entry.name} · 双击或按 Enter 打开`}
                      >
                        {entry.dir ? <svg class="file-folder" width="24" height="22" viewBox="0 0 24 22" aria-hidden="true">
                          <path fill="#d39325" d="M1 5a2 2 0 0 1 2-2h6l3 3h9a2 2 0 0 1 2 2v10H1z"/>
                          <path fill="#ffcf62" d="M1 9h22v9a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2z"/>
                        </svg> : <span class={`file-badge ${badge.cls}`}>{badge.tag}</span>}
                        <span class="file-row-text">
                          <span class="file-name-line">
                            <span class="file-name">{entry.name}</span>
                            {tier === 'recent' ? (
                              <span class="rec-tag is-recent" title={exact ? `刚刚修改：${exact}` : '最近一小时内修改'}>
                                刚改
                              </span>
                            ) : tier === 'today' ? (
                              <span class="rec-tag is-today" title={exact ? `今日修改：${exact}` : '今日修改'}>
                                今日
                              </span>
                            ) : null}
                            {dirChanges > 0 && (
                              <span class="git-dir-tag" title={`包含 ${dirChanges} 个未提交改动的文件`}>
                                {dirChanges} 改
                              </span>
                            )}
                          </span>
                          <span class="file-sub">
                            {!entry.dir && formatSize(entry.size) ? <span>{formatSize(entry.size)}</span> : null}
                            {!entry.dir && formatSize(entry.size) && relTime ? <span> · </span> : null}
                            <span class={`file-mtime is-${tier}`} title={exact || undefined}>
                              {relTime || (entry.dir ? '文件夹' : '')}
                            </span>
                          </span>
                        </span>
                        {wide && <>
                          <span class="file-detail">{exact.slice(0, 16)}</span>
                          <span class="file-detail">{entry.dir ? '文件夹' : fileExt(entry.name).toUpperCase() || '文件'}</span>
                          <span class="file-detail">{entry.dir ? '' : formatSize(entry.size)}</span>
                        </>}
                        {entry.dir && <span class="file-chev">›</span>}
                      </button>
                      {gitFile && (
                        <button
                          type="button"
                          class={`git-st-btn st-${gitCode}`}
                          title={`${GIT_STATUS_TITLE[gitFile.status] || 'Git 改动'}${onOpenDiff ? ' · 点击查看 Diff' : ''}`}
                          disabled={!onOpenDiff}
                          onClick={() => { setWide(false); onOpenDiff?.({ project: browseDir, worktree: activeWorktree, file: gitFile }); }}
                        >
                          {gitCode}
                        </button>
                      )}
                      {!entry.dir && !wide && (
                        <button
                          type="button"
                          class="file-quick-expand"
                          title="在主区域大屏预览"
                          onClick={() => {
                            const target = { dir: browseDir, path: folderPath, name: entry.name };
                            updateState({ previewTarget: target });
                            onExpandPreview(target);
                          }}
                        >
                          ⤢
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {more && <div class="muted-code" style={{ textAlign: 'center' }}>目录项较多，已显示前 3000 项</div>}
          </div>
        </div>
        <div class="fm-status" role="status" />
      </div>
      {wide && <aside class="file-side-preview" aria-label="预览窗格">
        {selectedFile ? <FilePreviewBody key={locationKey + selectedFile + tick} target={targetFor(selectedFile)}
          onCiteFile={onCiteFile ? (path, project) => { setWide(false); onCiteFile(path, project); } : undefined} />
          : <div class="file-preview-help"><strong>预览窗格</strong><p>选择一个文件即可预览</p><p>双击打开 · 按住 Ctrl 或 Shift 多选</p></div>}
      </aside>}
    </div>
  );
}
