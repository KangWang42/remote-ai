import { useEffect, useState } from 'preact/hooks';
import { listFiles } from '../runtime/api';
import type { FileEntry } from '../runtime/types';

interface TreeProps {
  project: string;
  current: string;
  entries: FileEntry[];
  hidden: boolean;
  revision: number;
  navigate: (path: string) => void;
}

/** Only load an expanded branch. The current folder already has a listing in the details pane. */
function Branch(p: TreeProps & { path: string; name: string }) {
  const active = p.path === p.current;
  const ancestor = !p.path || p.current.startsWith(p.path + '/');
  const [expanded, setExpanded] = useState(ancestor || active);
  const [children, setChildren] = useState<FileEntry[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (ancestor) setExpanded(true);
  }, [p.current, ancestor]);
  useEffect(() => {
    if (!expanded || active) return;
    let alive = true;
    setError('');
    listFiles(p.project, p.path).then(result => {
      if (alive) setChildren(result.entries);
    }).catch(err => {
      if (alive) setError(err.message);
    });
    return () => { alive = false; };
  }, [expanded, active, p.project, p.path, p.revision]);
  const folders = (active ? p.entries : children || [])
    .filter(entry => entry.dir && (p.hidden || !entry.hidden))
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  return (
    <li>
      <div class={`tree-item${active ? ' active' : ''}`} data-folder={p.path}>
        <button type="button" aria-expanded={expanded} aria-label={`${expanded ? '折叠' : '展开'} ${p.name}`}
          onClick={() => setExpanded(!expanded)}>{expanded ? '⌄' : '›'}</button>
        <button type="button" title={p.path || p.project} aria-current={active ? 'location' : undefined}
          onClick={() => { setExpanded(true); p.navigate(p.path); }}>{p.name}</button>
      </div>
      {expanded && (error && !active ? <span class="tree-error">{error}</span> :
        <ul>{folders.map(item => <Branch {...p} key={item.name} name={item.name}
          path={p.path ? `${p.path}/${item.name}` : item.name} />)}</ul>)}
    </li>
  );
}

export function FolderTree(props: TreeProps) {
  return <nav class="folder-tree" aria-label="文件夹树">
    <ul><Branch {...props} path="" name={props.project} /></ul>
  </nav>;
}
