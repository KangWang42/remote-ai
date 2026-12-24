import { useLayoutEffect, useRef, useState } from 'preact/hooks';
import '../../../web/files/transfers.js';
import '../../../web/files/manager.js';
import '../../../web/files/manager.css';
import { downloadFile, fileRequest, opId, postDesktopMessage } from './api';
import type { FileEntry } from './types';

interface Folder {
  dir: string;
  folder: string;
  entries: FileEntry[];
  manage: boolean;
  upload: boolean;
  navigate(path: string): void;
  open(name: string): void;
  up(): void;
  refresh(): void;
  select(name: string): void;
}

interface Manager {
  update(view: Folder & {
    newId: typeof opId;
    ask: (action: string, path: string, offset?: number, extra?: object) => Promise<unknown>;
    progress(text: string, at: number, size: number): void;
    finish(text: string, error: boolean): void;
    pick(): void;
    download(name: string): void;
    saving(): boolean;
    shell?: (action: 'open' | 'reveal' | 'copy', paths: string[]) => void;
  }): void;
  destroy(): void;
  upload(files: File[], folder: string): Promise<void>;
  transfer?: { cancel(): void };
  tell(text: string, error?: boolean): void;
}

declare global {
  interface Window { RemoteFileManager: new (root: HTMLElement) => Manager }
}

export function useFileManager(view: Folder) {
  const root = useRef<HTMLDivElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const manager = useRef<Manager>();
  const download = useRef<AbortController>();
  const [progress, setProgress] = useState<{ text: string; percent: number } | null>(null);
  const selectedFolder = useRef('');
  const active = !!view.dir;
  useLayoutEffect(() => {
    if (!root.current || !active) return;
    const instance = new window.RemoteFileManager(root.current);
    manager.current = instance;
    return () => {
      instance.destroy();
      manager.current = undefined;
      download.current?.abort();
    };
  }, [active]);

  useLayoutEffect(() => {
    const instance = manager.current;
    if (!instance) return;
    const report = (text: string, at: number, size: number) =>
      setProgress({ text, percent: Math.round(100 * at / Math.max(size, 1)) });
    const finish = (text: string, error: boolean) => {
      setProgress(null);
      instance.tell(text, error);
    };
    instance.update({
      ...view,
      shell: location.hostname === '127.0.0.1' && 'chrome' in window && (window as any).chrome?.webview
        ? (action, paths) => postDesktopMessage('project-files:' + JSON.stringify({ action, paths, dir: view.dir }))
        : undefined,
      ask: (action, path, offset, extra) => fileRequest(view.dir, action, path, offset, extra),
      newId: opId,
      pick: () => {
        if (!picker.current) return;
        selectedFolder.current = view.folder;
        picker.current.value = '';
        picker.current.click();
      },
      progress: report,
      finish,
      saving: () => !!download.current,
      download: async name => {
        if (download.current) return;
        const controller = download.current = new AbortController();
        const path = view.folder ? `${view.folder}/${name}` : name;
        const track = (at: number, size: number) => report(`正在下载 ${name}`, at, size);
        track(0, 1);
        try {
          await downloadFile(view.dir, path, track, controller.signal);
          finish(`已交给浏览器下载 · ${name}`, false);
        } catch (err) {
          finish((err as Error).message, !controller.signal.aborted);
        } finally { download.current = undefined; }
      },
    });
  }, [view.dir, view.folder, view.entries, view.manage, view.upload]);

  return {
    root, picker, progress,
    upload: () => manager.current?.upload(Array.from(picker.current?.files || []), selectedFolder.current),
    cancel: () => { manager.current?.transfer?.cancel(); download.current?.abort(); },
  };
}
