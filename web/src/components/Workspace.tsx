import { createContext, useCallback, useContext, useEffect, useMemo, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { classNames } from "../lib/format";

type Dock = "list" | "side";
type Widths = Record<Dock, number>;

const MIN: Widths = { list: 160, side: 280 };
const MAX: Widths = { list: 420, side: 640 };
const clamp = (dock: Dock, px: number) => Math.round(Math.min(MAX[dock], Math.max(MIN[dock], px)));

interface Docks {
  hidden: Record<Dock, boolean>;
  toggle: (dock: Dock) => void;
}
const DocksContext = createContext<Docks | null>(null);

interface Saved {
  widths?: Partial<Widths>;
  hidden?: Partial<Record<Dock, boolean>>;
}
const load = (key: string): Saved => {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "{}") as Saved;
  } catch {
    return {};
  }
};

/** A list, the screen, and a side panel. The panels can be resized and hidden; each kind of workspace remembers how. */
export function Workspace({ name, open, defaults, children }: { name: string; open: boolean; defaults: Widths; children: ReactNode }) {
  const key = `cu:workspace:${name}`;
  const [widths, setWidths] = useState<Widths>(() => {
    const saved = load(key).widths ?? {};
    return { list: clamp("list", saved.list ?? defaults.list), side: clamp("side", saved.side ?? defaults.side) };
  });
  const [hidden, setHidden] = useState<Record<Dock, boolean>>(() => ({ list: false, side: false, ...load(key).hidden }));
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify({ widths, hidden }));
    } catch {
      /* private mode */
    }
  }, [key, widths, hidden]);
  const toggle = useCallback((dock: Dock) => setHidden((h) => ({ ...h, [dock]: !h[dock] })), []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      const target = e.target as HTMLElement;
      // Never while typing, nor while the keyboard belongs to the computer on screen.
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || target.closest("input, textarea, select, .screen.control")) return;
      if (e.key === "[") toggle("list");
      else if (e.key === "]") toggle("side");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, toggle]);

  const docks = useMemo(() => ({ hidden, toggle }), [hidden, toggle]);
  // Without an open item the list is the only way in, so it always shows.
  const noList = open && hidden.list;
  const noSide = open && hidden.side;
  const style = { "--list-w": noList ? "0px" : `${widths.list}px`, "--side-w": noSide ? "0px" : `${widths.side}px` } as CSSProperties;
  const handle = (dock: Dock) => (
    <Handle dock={dock} width={widths[dock]} onChange={(px) => setWidths((w) => ({ ...w, [dock]: clamp(dock, px) }))} onReset={() => setWidths((w) => ({ ...w, [dock]: defaults[dock] }))} />
  );
  return (
    <DocksContext.Provider value={docks}>
      <div className={classNames("ws", name, open && "is-open", noList && "no-list", noSide && "no-side")} style={style}>
        {children}
        {!noList && handle("list")}
        {open && !noSide && handle("side")}
      </div>
    </DocksContext.Provider>
  );
}

function Handle({ dock, width, onChange, onReset }: { dock: Dock; width: number; onChange: (px: number) => void; onReset: () => void }) {
  const grows = dock === "list" ? 1 : -1;
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const from = e.clientX;
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const move = (m: globalThis.PointerEvent) => onChange(width + (m.clientX - from) * grows);
    const end = () => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", end);
      el.removeEventListener("pointercancel", end);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    e.stopPropagation();
    onChange(width + (e.key === "ArrowRight" ? 16 : -16) * grows);
  };
  return (
    <div
      className={`ws-handle ${dock}`}
      role="separator"
      aria-orientation="vertical"
      aria-label={dock === "list" ? "Resize the list" : "Resize the side panel"}
      aria-valuenow={width}
      aria-valuemin={MIN[dock]}
      aria-valuemax={MAX[dock]}
      title="Drag to resize. Double-click to reset"
      tabIndex={0}
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      onDoubleClick={onReset}
    />
  );
}

export function DockToggle({ dock }: { dock: Dock }) {
  const docks = useContext(DocksContext);
  if (!docks) return null;
  const label = `${docks.hidden[dock] ? "Show" : "Hide"} the ${dock === "list" ? "list" : "side panel"}`;
  return (
    <button
      type="button"
      className={classNames("craft-icon-btn craft-icon-btn-sm ws-dock-toggle", dock)}
      onClick={() => docks.toggle(dock)}
      aria-label={label}
      aria-pressed={!docks.hidden[dock]}
      title={`${label} (${dock === "list" ? "[" : "]"})`}
    >
      <span className="craft-icon craft-icon-sm" data-craft-icon="panel-right" aria-hidden="true" />
    </button>
  );
}
