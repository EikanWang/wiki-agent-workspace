import { useRef, useState } from "react";

/** A toolbar's secondary actions behind one button: it closes on Escape (focus back on the button), when focus leaves
 * it and after one of its buttons was used. `float`: the panel is placed against the viewport, below (or with `up`,
 * above) the button and kept on screen, so a scrolling or narrow toolbar does not clip it. */
export default function MoreMenu({ label = "More", title, testId = "as-more", className = "", float = false, up = false, children }: {
  label?: React.ReactNode; title?: string; testId?: string; className?: string; float?: boolean; up?: boolean; children: React.ReactNode;
}) {
  const summary = useRef<HTMLElement | null>(null);
  const [at, setAt] = useState<React.CSSProperties | undefined>(undefined);
  const place = (open: boolean) => {
    if (!float || !open || !summary.current) return;
    const r = summary.current.getBoundingClientRect(), maxWidth = Math.min(420, window.innerWidth - 16);
    // a button in the right half opens its panel leftwards from its right edge
    const x: React.CSSProperties = r.left > window.innerWidth / 2 ? { right: Math.max(8, window.innerWidth - r.right), left: "auto" } : { left: Math.max(8, r.left), right: "auto" };
    setAt(up ? { ...x, position: "fixed", bottom: window.innerHeight - r.top + 4, top: "auto", maxWidth }
      : { ...x, position: "fixed", top: r.bottom + 4, bottom: "auto", maxWidth, maxHeight: Math.max(160, window.innerHeight - r.bottom - 16) });
  };
  return (
    <details className={`as-more ${float ? "float " : ""}${className}`.trim()} onToggle={(e) => place(e.currentTarget.open)} onBlur={(e) => {
      if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false;
    }} onKeyDown={(e) => {
      if (e.key === "Escape") { e.currentTarget.open = false; e.currentTarget.querySelector("summary")?.focus(); }
    }}>
      <summary ref={summary} className="btn small" data-testid={testId} title={title}>{label}</summary>
      <div className="as-more-panel" style={float ? at : undefined} onClick={(e) => {
        if ((e.target as Element).closest("button")) e.currentTarget.closest("details")!.open = false;
      }}>{children}</div>
    </details>
  );
}
