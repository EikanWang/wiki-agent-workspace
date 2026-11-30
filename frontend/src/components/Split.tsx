import { useCallback, useState } from "react";

/**
 * Resizable / foldable panes. `usePane` keeps a pane's size (px) and folded state per browser; `<Splitter>` is the
 * bar between two panes: drag to resize (pointer capture, so it keeps working over iframes and the editor),
 * double-click for the default size, and a small button to fold / unfold the pane.
 */
export interface Pane {
  size: number;
  folded: boolean;
  setSize: (n: number) => void;
  setFolded: (f: boolean) => void;
  reset: () => void;
}

/** The fold buttons sit where the pointer entered the bar (not at its middle), so they are at hand; they stay put
 * while the pointer moves to them. */
export function followPointer(e: React.MouseEvent<HTMLElement>, dir: "x" | "y") {
  if ((e.target as HTMLElement).closest(".splitter-fold")) return;
  const r = e.currentTarget.getBoundingClientRect();
  if (dir === "x") e.currentTarget.style.setProperty("--fold-at", `${Math.round(e.clientY - r.top)}px`);
  else e.currentTarget.style.setProperty("--fold-at", `${Math.round(e.clientX - r.left)}px`);
}

/** Where a drag bar lies over a pane's scrollbar (the bar is a few px wider than its line, so it grips easily), the
 * scrollbar wins: the bar lets the pointer through while it is over the scrollbar, which can then be dragged. */
export function yieldToScrollbar(e: React.MouseEvent<HTMLElement>) {
  const bar = e.currentTarget;
  if (bar.style.pointerEvents === "none" || e.buttons) return;
  const under = document.elementsFromPoint(e.clientX, e.clientY).find((el) => el instanceof HTMLElement && !bar.contains(el) && onScrollbar(el, e.clientX, e.clientY));
  if (!under) return;
  bar.style.pointerEvents = "none";
  const back = (ev: PointerEvent) => {
    if (ev.buttons || onScrollbar(under as HTMLElement, ev.clientX, ev.clientY)) return; // (dragging the scrollbar, or still on it)
    bar.style.pointerEvents = "";
    window.removeEventListener("pointermove", back, true);
  };
  window.addEventListener("pointermove", back, true);
}

function onScrollbar(el: HTMLElement, x: number, y: number): boolean {
  const r = el.getBoundingClientRect();
  if (x < r.left || x > r.right || y < r.top || y > r.bottom) return false;
  // the scrollbars: between the content box and the border (borders taken as the same on both sides)
  const vw = el.offsetWidth - el.clientWidth - 2 * el.clientLeft;
  const hh = el.offsetHeight - el.clientHeight - 2 * el.clientTop;
  const left = r.left + el.clientLeft + el.clientWidth;
  const top = r.top + el.clientTop + el.clientHeight;
  return (vw > 0 && el.scrollHeight > el.clientHeight && x >= left && x <= left + vw)
    || (hh > 0 && el.scrollWidth > el.clientWidth && y >= top && y <= top + hh);
}

export function usePane(key: string, def: number, min: number, max: number, defFolded = false): Pane {
  const read = (): { size: number; folded: boolean } => {
    try {
      const v = JSON.parse(localStorage.getItem(`waw.pane.${key}`) || "null");
      if (v && typeof v.size === "number") return { size: v.size, folded: !!v.folded };
    } catch {
      /* ignore */
    }
    return { size: def, folded: defFolded };
  };
  const [st, setSt] = useState(read);
  const save = useCallback((next: { size: number; folded: boolean }) => {
    setSt(next);
    localStorage.setItem(`waw.pane.${key}`, JSON.stringify(next));
  }, [key]);
  return {
    size: Math.max(min, Math.min(max, st.size)),
    folded: st.folded,
    setSize: (n) => save({ size: Math.round(Math.max(min, Math.min(max, n))), folded: false }),
    setFolded: (f) => save({ ...st, folded: f }),
    reset: () => save({ size: def, folded: false }),
  };
}

/**
 * dir "x": a vertical bar between left / right panes (resizes width); "y": a horizontal bar (resizes height).
 * `side`: which pane it sizes — "before" (left / top) or "after" (right / bottom); dragging toward the other pane
 * makes it bigger.
 */
export function Splitter({ dir, side, pane, label, testId, className = "", style, other }: {
  dir: "x" | "y"; side: "before" | "after"; pane: Pane; label: string; testId?: string; className?: string; style?: React.CSSProperties;
  /** the pane on the other side of the bar can be folded too: a second button, pointing its way */
  other?: { label: string; onFold: () => void };
}) {
  const sign = side === "before" ? 1 : -1;
  const arrow = dir === "x"
    ? (pane.folded === (side === "before") ? "›" : "‹")
    : (pane.folded === (side === "before") ? "▾" : "▴");
  // folded: the bar becomes a thin strip with the pane's name (not just a hairline), click it to show the pane again
  if (pane.folded) {
    return (
      <div className={`splitter ${dir} folded ${className}`} style={style} data-testid={testId}>
        <button className="splitter-strip" onClick={() => pane.setFolded(false)} title={`Show the ${label}`} aria-label={`Show the ${label}`}
          data-testid={testId ? `${testId}-fold` : undefined}>
          <span>{arrow}</span><span className="fold-strip-label">{label[0].toUpperCase() + label.slice(1)}</span>
        </button>
      </div>
    );
  }
  return (
    <div className={`splitter ${dir} ${pane.folded ? "folded" : ""} ${className}`} style={style} role="separator" aria-orientation={dir === "x" ? "vertical" : "horizontal"}
      title={`Drag to resize the ${label} · double-click: default size`} data-testid={testId}
      onMouseEnter={(e) => followPointer(e, dir)}
      onMouseMove={yieldToScrollbar}
      onDoubleClick={(e) => { if ((e.target as HTMLElement).closest(".splitter-fold")) return; pane.reset(); }}
      onPointerDown={(e) => {
        if (e.button !== 0 || (e.target as HTMLElement).closest(".splitter-fold")) return;
        const el = e.currentTarget;
        const start = dir === "x" ? e.clientX : e.clientY;
        const startSize = pane.size;
        el.setPointerCapture(e.pointerId);
        document.body.classList.add(dir === "x" ? "resizing-h" : "resizing-v");
        const move = (ev: PointerEvent) => pane.setSize(startSize + sign * ((dir === "x" ? ev.clientX : ev.clientY) - start));
        const up = (ev: PointerEvent) => {
          el.releasePointerCapture(ev.pointerId);
          el.removeEventListener("pointermove", move);
          el.removeEventListener("pointerup", up);
          el.removeEventListener("pointercancel", up);
          document.body.classList.remove("resizing-h", "resizing-v");
        };
        el.addEventListener("pointermove", move);
        el.addEventListener("pointerup", up);
        el.addEventListener("pointercancel", up);
        e.preventDefault();
      }}>
      <button className="splitter-fold" onClick={() => pane.setFolded(!pane.folded)} title={pane.folded ? `Show the ${label}` : `Fold the ${label}`}
        aria-label={pane.folded ? `Show the ${label}` : `Fold the ${label}`} data-testid={testId ? `${testId}-fold` : undefined}>{arrow}</button>
      {other && (
        <button className="splitter-fold second" onClick={other.onFold} title={`Fold the ${other.label}`} aria-label={`Fold the ${other.label}`}
          data-testid={testId ? `${testId}-fold-other` : undefined}>{dir === "x" ? (side === "before" ? "›" : "‹") : (side === "before" ? "▾" : "▴")}</button>
      )}
    </div>
  );
}

/** The thin strip left in place of a folded pane: click it to show the pane again. */
export function FoldStrip({ label, onShow, side = "left", testId }: { label: string; onShow: () => void; side?: "left" | "right"; testId?: string }) {
  return (
    <button className={`fold-strip ${side}`} onClick={onShow} title={`Show the ${label} again`} aria-label={`Show the ${label}`} data-testid={testId}>
      <span>{side === "left" ? "›" : "‹"}</span><span className="fold-strip-label">{label}</span>
    </button>
  );
}
