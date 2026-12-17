import { useCallback, useEffect, useState } from "react";
import { uiSet } from "../uiState";

/**
 * Resizable / foldable panes. `usePane` keeps a pane's size (px) and folded state (for the account: uiState.ts);
 * `<Splitter>` is the bar between two panes: drag to resize (pointer capture, so it keeps working over iframes and the editor),
 * double-click for the default size, and a small button to fold / unfold the pane.
 */
export interface Pane {
  size: number;
  folded: boolean;
  setSize: (n: number) => void;
  setFolded: (f: boolean) => void;
  reset: () => void;
  /** the size limits (px), announced by a keyboard bar */
  min?: number;
  max?: number;
}

/** The fold buttons sit where the pointer entered the bar (not at its middle), so they are at hand; they stay put
 * while the pointer moves to them. */
export function followPointer(e: React.MouseEvent<HTMLElement>, dir: "x" | "y") {
  if ((e.target as HTMLElement).closest(".splitter-fold")) return;
  const r = e.currentTarget.getBoundingClientRect();
  if (dir === "x") e.currentTarget.style.setProperty("--fold-at", `${Math.round(e.clientY - r.top)}px`);
  else e.currentTarget.style.setProperty("--fold-at", `${Math.round(e.clientX - r.left)}px`);
}

/** A drag bar never lies over a pane's scrollbar (the bar is a few px wider than its line, so it grips easily): where
 * it would, it moves just past the scrollbar, away from that pane, so both can be used. Checked when the pointer
 * comes near the bar; the shift stays until the scrollbar goes away. */
export function clearScrollbar(e: React.MouseEvent<HTMLElement>) {
  if (e.buttons) return;
  const bar = e.currentTarget;
  const shift = Number(bar.dataset.shift || 0);
  const r = bar.getBoundingClientRect();
  const vertical = r.height >= r.width; // a bar between panes side by side (it meets vertical scrollbars)
  const [lo, hi] = vertical ? [r.left - shift, r.right - shift] : [r.top - shift, r.bottom - shift];
  let next = 0;
  for (let t = lo; t <= hi; t += 2) {
    const [x, y] = vertical ? [t, e.clientY] : [e.clientX, t];
    for (const el of document.elementsFromPoint(x, y)) {
      if (!(el instanceof HTMLElement) || bar.contains(el) || el.contains(bar)) continue;
      const sb = scrollbarRange(el, vertical);
      if (!sb || sb[1] <= lo || sb[0] >= hi) continue;
      const er = el.getBoundingClientRect();
      const away = vertical ? (er.left + er.right) / 2 < (lo + hi) / 2 : (er.top + er.bottom) / 2 < (lo + hi) / 2;
      // just past the scrollbar, on the side away from its pane; if the bar is clipped there, on the pane's side
      const options = away ? [sb[1] - lo, sb[0] - hi] : [sb[0] - hi, sb[1] - lo];
      next = options.find((d) => reachable(bar, vertical, d, e)) ?? options[1];
      break;
    }
    if (next) break;
  }
  if (next === shift) return;
  bar.dataset.shift = String(next);
  bar.style.translate = next ? (vertical ? `${next}px 0` : `0 ${next}px`) : "";
}

/** Whether the bar, moved by d, can be grabbed there (not clipped by its pane or covered). */
function reachable(bar: HTMLElement, vertical: boolean, d: number, e: React.MouseEvent<HTMLElement>): boolean {
  const before = bar.style.translate;
  bar.style.translate = vertical ? `${d}px 0` : `0 ${d}px`;
  const r = bar.getBoundingClientRect();
  const [x, y] = vertical ? [(r.left + r.right) / 2, e.clientY] : [e.clientX, (r.top + r.bottom) / 2];
  const hit = document.elementFromPoint(x, y);
  bar.style.translate = before;
  return !!hit && bar.contains(hit);
}

/** The span of the element's vertical (or horizontal) scrollbar, if it shows one. */
function scrollbarRange(el: HTMLElement, vertical: boolean): [number, number] | null {
  const r = el.getBoundingClientRect();
  if (vertical) {
    const w = el.offsetWidth - el.clientWidth - 2 * el.clientLeft;
    if (w <= 0 || el.scrollHeight <= el.clientHeight) return null;
    const left = r.left + el.clientLeft + el.clientWidth;
    return [left, left + w];
  }
  const h = el.offsetHeight - el.clientHeight - 2 * el.clientTop;
  if (h <= 0 || el.scrollWidth <= el.clientWidth) return null;
  const top = r.top + el.clientTop + el.clientHeight;
  return [top, top + h];
}

// the mounted users of each pane key: one that changes it updates the others (a pane shared by several pages)
const panePeers = new Map<string, Set<(v: { size: number; folded: boolean }) => void>>();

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
  useEffect(() => {
    let users = panePeers.get(key);
    if (!users) panePeers.set(key, (users = new Set()));
    users.add(setSt);
    return () => {
      users.delete(setSt);
      if (!users.size) panePeers.delete(key);
    };
  }, [key]);
  const save = useCallback((next: { size: number; folded: boolean }) => {
    panePeers.get(key)?.forEach((f) => f !== setSt && f(next));
    setSt(next);
    uiSet(`waw.pane.${key}`, JSON.stringify(next));
  }, [key]);
  return {
    size: Math.max(min, Math.min(max, st.size)),
    folded: st.folded,
    setSize: (n) => save({ size: Math.round(Math.max(min, Math.min(max, n))), folded: false }),
    setFolded: (f) => save({ ...st, folded: f }),
    reset: () => save({ size: def, folded: false }),
    min,
    max,
  };
}

/**
 * dir "x": a vertical bar between left / right panes (resizes width); "y": a horizontal bar (resizes height).
 * `side`: which pane it sizes — "before" (left / top) or "after" (right / bottom); dragging toward the other pane
 * makes it bigger.
 */
export function Splitter({ dir, side, pane, label, testId, className = "", style, other, keyboard = false, fold = true }: {
  dir: "x" | "y"; side: "before" | "after"; pane: Pane; label: string; testId?: string; className?: string; style?: React.CSSProperties;
  /** the pane on the other side of the bar can be folded too: a second button, pointing its way */
  other?: { label: string; onFold: () => void };
  /** opt-in: the bar takes focus and the arrow keys resize the pane (Shift: bigger steps), Home resets it */
  keyboard?: boolean;
  /** opt-out: no fold button (a pane that is always shown) */
  fold?: boolean;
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
      title={`Drag to resize the ${label} · double-click: default size${keyboard ? " · arrow keys when focused" : ""}`} data-testid={testId}
      {...(keyboard ? {
        tabIndex: 0, "aria-label": `Resize the ${label}`, "aria-valuenow": pane.size, "aria-valuemin": pane.min, "aria-valuemax": pane.max,
        onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
          if (e.target !== e.currentTarget) return;
          const [less, more] = dir === "x" ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"];
          const step = e.shiftKey ? 64 : 16;
          if (e.key === less || e.key === more) pane.setSize(pane.size + sign * (e.key === more ? step : -step));
          else if (e.key === "Home") pane.reset();
          else return;
          e.preventDefault();
        },
      } : {})}
      onMouseEnter={(e) => followPointer(e, dir)}
      onMouseMove={clearScrollbar}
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
      {fold && <button className="splitter-fold" onClick={() => pane.setFolded(!pane.folded)} title={pane.folded ? `Show the ${label}` : `Fold the ${label}`}
        aria-label={pane.folded ? `Show the ${label}` : `Fold the ${label}`} data-testid={testId ? `${testId}-fold` : undefined}>{arrow}</button>}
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
