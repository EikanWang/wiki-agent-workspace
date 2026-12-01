import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ApiError, get, put } from "../api";
import type { StyleDef } from "./PrDiff";

export interface StylesData {
  styles: StyleDef[];
  builtin: StyleDef[];
  custom: boolean;
  /** the Default style: how main's review instructions ask for a comment, or your description of it */
  default: { instruction: string; builtin: string; custom: boolean };
}

export const loadCommentStyles = () => get<StylesData>("/github/comment-styles");

/** Edit the comment styles the agent writes besides the default: what each one means (the instruction the agent
 * follows), its name; add and remove styles, or go back to the built-in ones. The next agent review writes them. */
export default function CommentStylesEditor({ data, onSaved, onClose }: { data: StylesData; onSaved: (d: StylesData) => void; onClose: () => void }) {
  const [rows, setRows] = useState<(StyleDef & { key: number; isNew: boolean })[]>(() => data.styles.map((s, i) => ({ ...s, key: i, isNew: false })));
  const [def, setDef] = useState(data.default.instruction);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const back = useRef<Element | null>(document.activeElement);
  useEffect(() => {
    box.current?.focus();
    const from = back.current;
    return () => { (from as HTMLElement | null)?.focus?.(); };
  }, []);

  const set = (key: number, patch: Partial<StyleDef>) => setRows((r) => r.map((x) => (x.key === key ? { ...x, ...patch } : x)));
  const move = (i: number, d: number) => setRows((r) => { const n = [...r]; const [x] = n.splice(i, 1); n.splice(i + d, 0, x); return n; });
  const save = async (reset = false) => {
    setBusy(true);
    try {
      const d = await put<StylesData>("/github/comment-styles", reset ? { reset: true, default: "" } : { default: def, styles: rows.map(({ id, label, instruction, isNew }) => ({ id: isNew ? "" : id, label, instruction })) });
      onSaved(d);
      onClose();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  return createPortal(
    <>
      <div className="ev-window-backdrop" onClick={onClose} aria-hidden />
      <div className="ev-window cs-editor" role="dialog" aria-modal="true" aria-label="Comment styles" tabIndex={-1} ref={box} data-testid="cs-editor"
        onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); } }}>
        <div className="ev-window-head">
          <h3>Comment styles</h3>
          <span className="spacer" />
          <button className="icon-btn" onClick={onClose} aria-label="Close (Esc)" data-testid="cs-close">×</button>
        </div>
        <div className="ev-window-body">
          <div className="muted small">
            The agent writes each review comment in its <b>Default</b> style (on main: the review instructions' own wording) and once more in every style below, following its description.
            Changes apply from the <b>next agent review</b>; comments already written keep their texts (a removed style's texts stay hidden).
          </div>
          <div className="cs-row" data-testid="cs-default">
            <div className="row">
              <b>Default</b>
              <span className="muted small">{def.trim() === data.default.builtin || !def.trim() ? "as on main" : "your description (main's review instructions otherwise unchanged)"}</span>
              <span className="spacer" />
              {def.trim() !== data.default.builtin && <button className="link-btn small" onClick={() => setDef(data.default.builtin)} data-testid="cs-default-main">As on main</button>}
            </div>
            <textarea rows={2} maxLength={800} value={def} onChange={(e) => setDef(e.target.value)} aria-label="How Default is written" data-testid="cs-default-instruction" />
          </div>
          {rows.map((r, i) => (
            <div className="cs-row" key={r.key} data-testid="cs-row" data-style={r.id}>
              <div className="row">
                <input className="cs-label" value={r.label} maxLength={30} onChange={(e) => set(r.key, { label: e.target.value })} aria-label="Name" placeholder="Name, e.g. Mentoring" data-testid="cs-label" />
                {!r.isNew && <code className="muted small" title="Its id (stays when you rename it)">{r.id}</code>}
                <span className="spacer" />
                <button className="icon-btn" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Move up">↑</button>
                <button className="icon-btn" disabled={i === rows.length - 1} onClick={() => move(i, 1)} aria-label="Move down">↓</button>
                <button className="link-btn small danger" onClick={() => setRows((x) => x.filter((y) => y.key !== r.key))} data-testid="cs-remove">Remove</button>
              </div>
              <textarea rows={3} maxLength={800} value={r.instruction} onChange={(e) => set(r.key, { instruction: e.target.value })} aria-label={`How ${r.label || "this style"} is written`}
                placeholder="How the agent writes a comment in this style, e.g. &quot;Explain the issue as a mentor would, ending with a question.&quot;" data-testid="cs-instruction" />
            </div>
          ))}
          <div className="row">
            <button className="btn small" disabled={rows.length >= 10} onClick={() => setRows((r) => [...r, { id: "", label: "", instruction: "", key: Date.now(), isNew: true }])} data-testid="cs-add">Add style</button>
            {(data.custom || data.default.custom) && <button className="link-btn small" disabled={busy} onClick={() => void save(true)} data-testid="cs-reset">Back to the built-in styles</button>}
            <span className="spacer" />
            {err && <span className="small del" data-testid="cs-error">{err}</span>}
            <button className="btn small" onClick={onClose}>Cancel</button>
            <button className="btn small primary" disabled={busy} onClick={() => void save()} data-testid="cs-save">Save</button>
          </div>
        </div>
      </div>
    </>,
    document.body,
  );
}
