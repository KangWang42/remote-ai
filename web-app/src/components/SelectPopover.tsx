import { useEffect, useId, useMemo, useRef, useState } from 'preact/hooks';

export interface SelectOption {
  value: string;
  label: string;
  sub?: string;
  badge?: string;
  badgeStyle?: Record<string, string>;
}

interface Props {
  value: string;
  options: SelectOption[];
  /** Human-readable field name exposed in the accessibility tree (e.g. "项目", "AI"). */
  label?: string;
  placeholder?: string;
  compact?: boolean;
  /** Shows an inline filter box inside the popover (auto-enabled when options >= 7). */
  searchable?: boolean;
  onChange: (value: string) => void;
  onOpen?: () => void;
}

/**
 * Accessible custom popover selector replacing raw OS <select> dropdowns across the console.
 * Exposes explicit combobox/listbox semantics, selected value in the accessibility tree,
 * keyboard navigation (ArrowUp/Down/Home/End/Enter/Esc), and quick search for long lists.
 */
export function SelectPopover({
  value,
  options,
  label,
  placeholder = '请选择',
  compact = false,
  searchable,
  onChange,
  onOpen,
}: Props) {
  const [open, setOpen] = useState(false);
  const [filterText, setFilterText] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const hostRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const uid = useId();
  const listboxId = `cselect-list-${uid}`;

  const active = options.find((o) => o.value === value);
  const activeLabel = active ? active.label : placeholder;
  const showSearch = searchable ?? options.length >= 7;

  const filtered = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (o) =>
        o.label.toLowerCase().includes(q) ||
        (o.sub && o.sub.toLowerCase().includes(q)) ||
        o.value.toLowerCase().includes(q),
    );
  }, [options, filterText]);

  const closeMenu = (restoreFocus = false) => {
    setOpen(false);
    setFilterText('');
    if (restoreFocus) {
      window.requestAnimationFrame(() => triggerRef.current?.focus());
    }
  };

  const openMenu = () => {
    const selectedIndex = Math.max(0, options.findIndex((o) => o.value === value));
    setFilterText('');
    setActiveIdx(selectedIndex);
    setOpen(true);
    onOpen?.();
  };

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (hostRef.current && !hostRef.current.contains(e.target as Node)) closeMenu(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
      }
    };
    window.addEventListener('mousedown', onPointer);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onPointer);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => {
      if (showSearch && searchRef.current) {
        searchRef.current.focus();
      } else {
        const current = listRef.current?.querySelector<HTMLElement>(`[data-opt-idx="${activeIdx}"]`);
        current?.scrollIntoView({ block: 'nearest' });
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, showSearch]);

  useEffect(() => {
    if (activeIdx >= filtered.length) {
      setActiveIdx(Math.max(0, filtered.length - 1));
    }
  }, [filtered.length, activeIdx]);

  useEffect(() => {
    if (!open) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-opt-idx="${activeIdx}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [open, activeIdx]);

  const selectOption = (opt: SelectOption) => {
    onChange(opt.value);
    closeMenu(true);
  };

  const handleNavKey = (e: KeyboardEvent) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openMenu();
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (filtered.length > 0) setActiveIdx((i) => (i + 1) % filtered.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (filtered.length > 0) setActiveIdx((i) => (i - 1 + filtered.length) % filtered.length);
    } else if (e.key === 'Home') {
      e.preventDefault();
      setActiveIdx(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      if (filtered.length > 0) setActiveIdx(filtered.length - 1);
    } else if (e.key === 'Enter') {
      if (filtered[activeIdx]) {
        e.preventDefault();
        selectOption(filtered[activeIdx]);
      }
    } else if (e.key === 'Tab') {
      closeMenu(false);
    }
  };

  const triggerAriaLabel = label ? `${label}：${activeLabel}` : activeLabel;
  const activeOptionId = open && filtered[activeIdx] ? `${listboxId}-opt-${activeIdx}` : undefined;

  return (
    <div class={`cselect${compact ? ' is-compact' : ''}${open ? ' is-open' : ''}`} ref={hostRef}>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        class="cselect-trigger"
        aria-label={triggerAriaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-activedescendant={activeOptionId}
        data-selected-value={value}
        data-selected-label={activeLabel}
        title={active?.sub ? `${activeLabel} · ${active.sub}` : activeLabel}
        onClick={() => (open ? closeMenu(false) : openMenu())}
        onKeyDown={handleNavKey}
      >
        {active?.badge && (
          <span class="cselect-badge" style={active.badgeStyle as any} aria-hidden="true">
            {active.badge}
          </span>
        )}
        <span class="cselect-val">{activeLabel}</span>
        <svg class="cselect-chev" viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
          <path d="M5.5 7.5 10 12l4.5-4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>

      {open && (
        <div class="cselect-menu" id={listboxId} role="listbox" aria-label={label ? `${label}选项` : '选项列表'} ref={listRef}>
          {showSearch && (
            <div class="cselect-search-wrap">
              <input
                ref={searchRef}
                type="search"
                class="cselect-search"
                autoComplete="off"
                spellcheck={false}
                placeholder={`筛选${label || '选项'}…`}
                aria-label={`筛选${label || '选项'}`}
                value={filterText}
                onInput={(e) => {
                  setFilterText((e.target as HTMLInputElement).value);
                  setActiveIdx(0);
                }}
                onKeyDown={handleNavKey}
              />
            </div>
          )}
          {filtered.length === 0 ? (
            <div class="cselect-empty" role="status">
              没有匹配的{label || '选项'}
            </div>
          ) : (
            filtered.map((opt, idx) => {
              const selected = opt.value === value;
              const focused = idx === activeIdx;
              const optAria = opt.sub ? `${opt.label}（${opt.sub}）` : opt.label;
              return (
                <button
                  key={opt.value}
                  id={`${listboxId}-opt-${idx}`}
                  data-opt-idx={idx}
                  data-value={opt.value}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  aria-label={optAria}
                  class={`cselect-item${selected ? ' selected' : ''}${focused ? ' is-active' : ''}`}
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => selectOption(opt)}
                >
                  {opt.badge && (
                    <span class="cselect-badge" style={opt.badgeStyle as any} aria-hidden="true">
                      {opt.badge}
                    </span>
                  )}
                  <span class="cselect-item-text">
                    <span class="cselect-item-label">{opt.label}</span>
                    {opt.sub && <span class="cselect-item-sub">{opt.sub}</span>}
                  </span>
                  {selected && (
                    <svg class="cselect-check" viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
                      <path d="M4.5 10.5 8.2 14l7.3-7.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                  )}
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}
