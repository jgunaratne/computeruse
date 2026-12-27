import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { classNames } from "../lib/format";

export interface PickerItem {
  value: string;
  label: string;
  /** A second line that helps to choose, or the reason it can't be chosen. */
  detail?: string;
  icon?: string;
  disabled?: boolean;
  /** The whole reason, when `detail` is a short form of it. */
  title?: string;
}
export interface PickerGroup {
  label?: string;
  items: PickerItem[];
}

const GAP = 4;

/**
 * A dropdown whose choices need more than a word: an icon, a second line, a reason. For short plain lists use a
 * native `<select>`. Focus stays on the button (the ARIA select-only combobox pattern).
 */
export function Picker({ value, onChange, groups, id, label, title, placeholder = "Choose…", disabled, className }: {
  value: string;
  onChange: (value: string) => void;
  groups: PickerGroup[];
  id?: string;
  /** Accessible name, unless a <label for={id}> gives one. */
  label?: string;
  title?: string;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const uid = useId();
  const items = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const enabled = useMemo(() => items.filter((i) => !i.disabled), [items]);
  const selected = items.find((i) => i.value === value);
  const optionId = (v: string) => `${uid}-${items.findIndex((i) => i.value === v)}`;

  const show = () => {
    setActive(selected && !selected.disabled ? value : (enabled[0]?.value ?? null));
    setOpen(true);
  };
  const choose = (v: string) => {
    setOpen(false);
    if (v !== value) onChange(v);
  };

  // The menu lives in the top layer, so no panel can clip it. It opens towards the side with more room.
  useLayoutEffect(() => {
    const m = menu.current;
    const b = button.current;
    if (!open || !m || !b) return;
    m.setAttribute("popover", "manual"); // set here because React 18 does not know the attribute
    m.showPopover?.();
    const r = b.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - GAP - 8;
    const above = r.top - GAP - 8;
    const up = m.scrollHeight > below && above > below;
    m.style.maxHeight = `${Math.min(440, up ? above : below)}px`;
    m.style.minWidth = `${r.width}px`;
    m.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - m.offsetWidth - 8))}px`;
    m.style.top = up ? "auto" : `${r.bottom + GAP}px`;
    m.style.bottom = up ? `${window.innerHeight - r.top + GAP}px` : "auto";
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => {
      const t = e.target as Node;
      if (!menu.current?.contains(t) && !button.current?.contains(t)) setOpen(false);
    };
    const close = () => setOpen(false);
    window.addEventListener("pointerdown", outside, true);
    window.addEventListener("scroll", outside, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", outside, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);
  useEffect(() => {
    if (open) menu.current?.querySelector(".is-highlighted")?.scrollIntoView({ block: "nearest" });
  }, [open, active]);

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.metaKey || e.ctrlKey || (e.altKey && e.key !== "ArrowDown")) return;
    const at = enabled.findIndex((i) => i.value === active);
    const go = (i: number) => setActive(enabled[Math.max(0, Math.min(enabled.length - 1, i))]?.value ?? null);
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") show();
      else return;
    } else if (e.key === "ArrowDown") go(at + 1);
    else if (e.key === "ArrowUp") go(at - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(enabled.length - 1);
    else if (e.key === "Enter" || (e.key === " " && !typed.current.text)) active != null && choose(active);
    else if (e.key === "Escape") setOpen(false);
    else if (e.key === "Tab") return setOpen(false);
    else if (e.key.length === 1) {
      const now = Date.now();
      typed.current = { text: (now - typed.current.at < 700 ? typed.current.text : "") + e.key.toLowerCase(), at: now };
      const hit = enabled.find((i) => i.label.toLowerCase().startsWith(typed.current.text));
      if (hit) setActive(hit.value);
    } else return;
    e.preventDefault();
    e.stopPropagation(); // Esc here closes the menu and nothing else
  };

  return (
    <>
      <button
        ref={button}
        type="button"
        id={id}
        className={classNames("select picker", open && "is-open", className)}
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${uid}-list`}
        aria-activedescendant={open && active != null ? optionId(active) : undefined}
        aria-label={label && `${label}: ${selected?.label ?? value}`}
        data-value={value}
        title={title}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : show())}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
      >
        {selected?.icon && <span className="craft-icon craft-icon-sm" data-craft-icon={selected.icon} aria-hidden="true" />}
        <span className="ellipsis">{selected?.label ?? (value || placeholder)}</span>
      </button>
      {open && (
        <div ref={menu} id={`${uid}-list`} className="craft-menu picker-menu" role="listbox" aria-label={label} onMouseDown={(e) => e.preventDefault()}>
          {groups
            .filter((g) => g.items.length > 0)
            .map((g, n) => (
              <div key={g.label ?? n} role="group" aria-label={g.label}>
                {n > 0 && <div className="craft-menu-sep" aria-hidden="true" />}
                {g.label && (
                  <div className="craft-menu-group" aria-hidden="true">
                    {g.label}
                  </div>
                )}
                {g.items.map((i) => (
                  <div
                    key={i.value}
                    id={optionId(i.value)}
                    role="option"
                    aria-selected={i.value === value}
                    aria-disabled={i.disabled || undefined}
                    className={classNames("craft-menu-item has-detail picker-item", i.disabled && "is-disabled", i.value === active && "is-highlighted")}
                    onMouseEnter={() => !i.disabled && setActive(i.value)}
                    onClick={() => !i.disabled && choose(i.value)}
                    title={i.title ?? (i.disabled ? i.detail : undefined)}
                  >
                    <span className="picker-check" aria-hidden="true">
                      {i.value === value && <span className="craft-icon craft-icon-sm" data-craft-icon="check" />}
                    </span>
                    {i.icon && <span className="craft-icon craft-icon-sm picker-icon" data-craft-icon={i.icon} aria-hidden="true" />}
                    <span className="craft-menu-text">
                      <span className="ellipsis">{i.label}</span>
                      {i.detail && <span className="craft-menu-detail picker-detail">{i.detail}</span>}
                    </span>
                  </div>
                ))}
              </div>
            ))}
        </div>
      )}
    </>
  );
}
