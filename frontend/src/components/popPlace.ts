import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";

/** Where a small menu opened from a button in a scrolled list goes: fixed on the screen, under the button (above it
 * when there is more room there), its right edge at the button's but kept inside the window, as tall as fits (it
 * scrolls) — so a narrow list or a row near the bottom does not cut it. `undefined` while `on` is false. */
export function usePopPlace(anchor: RefObject<HTMLElement | null>, pop: RefObject<HTMLElement | null>, on: boolean): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties | undefined>();
  useLayoutEffect(() => {
    if (!on) { setStyle(undefined); return; }
    const place = () => {
      const a = anchor.current?.getBoundingClientRect();
      const p = pop.current;
      if (!a || !p) return;
      const m = 6, gap = 3, vw = window.innerWidth, vh = window.innerHeight;
      const w = Math.min(p.offsetWidth, vw - 2 * m);
      const left = Math.max(m, Math.min(a.right - w, vw - m - w));
      const h = p.scrollHeight;
      const below = vh - a.bottom - gap - m, above = a.top - gap - m;
      const up = h > below && above > below;
      const maxHeight = Math.max(120, up ? above : below);
      const top = up ? Math.max(m, a.top - gap - Math.min(h, maxHeight)) : a.bottom + gap;
      setStyle({ position: "fixed", left, top, right: "auto", marginTop: 0, maxWidth: vw - 2 * m, maxHeight, overflowY: "auto" });
    };
    place();
    const onScroll = (e: Event) => { if (!pop.current?.contains(e.target as Node)) place(); };
    window.addEventListener("resize", place);
    window.addEventListener("scroll", onScroll, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", onScroll, true); };
  }, [on, anchor, pop]);
  return on ? style ?? { position: "fixed", left: 0, top: 0, visibility: "hidden" } : undefined;
}
