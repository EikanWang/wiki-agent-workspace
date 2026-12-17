/* Small pieces every Agent Studio view shares: the status line, diagnostics (also at one field), error text, the
   revision choices of a project and type-directed value inputs (absent, null, false and zero stay distinct). */
import { ApiError } from "../../api";
import type { Diag, Item, Kind } from "../agentStudioApi";
import type { CanvasNames } from "../canvasApi";
import { isMachineId } from "./TechDetails";

export { isMachineId, RawJson, TechDetails, type TechRow } from "./TechDetails";

export type Msg = { text: string; error?: boolean } | null;
export const cap = encodeURIComponent;
export const j = (v: unknown) => JSON.stringify(v, null, 2);
export const short = (id: string) => id.slice(0, 11);
/** A run's readable name in its list (newest first): "Run 3" is the third run launched; its id stays in Technical details. */
export const runName = (runs: { id: string }[], id: string | null | undefined): string => {
  const i = id ? runs.findIndex((r) => r.id === id) : -1;
  return i >= 0 ? `Run ${runs.length - i}` : "This run";
};
export const diagsOf = (e: unknown): Diag[] => (e instanceof ApiError && Array.isArray(e.details?.diagnostics) ? (e.details.diagnostics as Diag[]) : []);
export const errText = (e: unknown): string => {
  if (!(e instanceof ApiError)) return e instanceof Error ? e.message : String(e);
  const diagnostics = diagsOf(e);
  const ds = diagnostics.filter((d) => d.code !== "live_off");
  if (e.code === "live_off" || ds.length !== diagnostics.length) {
    const hint = "Live model calls are off. The host owner can enable them in Runs & history → Launch.";
    const other = ds.map((d) => `${d.path}: ${d.message}`);
    if (e.code !== "live_off" && !ds.some((d) => d.code === e.code)) other.unshift(e.message);
    return [hint, ...other].join(" ");
  }
  return `${e.code}: ${e.message}${e.location ? ` (at ${e.location})` : ""}${ds.length ? ` — ${ds.map((d) => `${d.path}: ${d.message}`).join("; ")}` : ""}`;
};

export function Status({ msg, test = "as-msg" }: { msg: Msg; test?: string }) {
  return <span className={`small ${msg?.error ? "error-text" : "muted"}`} role="status" aria-live="polite" data-testid={test} data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>;
}
export function Diags({ list, test = "as-diags" }: { list: Diag[]; test?: string }) {
  if (!list.length) return null;
  return <ul className="as-diags" data-testid={test}>{list.map((d, i) => <li key={i} className={(d.severity ?? "error") === "error" ? "error-text" : "muted"} data-code={d.code} data-path={d.path}><code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>;
}
/** The diagnostics at one field (its path, or a path inside it). */
export function FieldDiags({ list, path }: { list: Diag[]; path: string }) {
  const mine = list.filter((d) => d.path === path || d.path.startsWith(`${path}.`) || d.path.startsWith(`${path}[`));
  if (!mine.length) return null;
  return <>{mine.map((d, i) => <span key={i} className="small error-text as-field-error" role="alert" data-testid="as-field-error" data-path={d.path} data-code={d.code}>{d.code}: {d.message}</span>)}</>;
}

export interface RevChoice { revision: string; definition: string; label: string; number: number }
/** Every frozen revision of the project's components of one kind (the newest first). */
export function revisions(items: Item[], kind: Kind): RevChoice[] {
  return items.filter((i) => i.kind === kind && !i.archived)
    .flatMap((i) => [...i.revisions].reverse().map((r) => ({ revision: r.revision, definition: i.definition, number: r.number, label: `${i.name} · r${r.number}` })));
}
export function revLabel(items: Item[], rev: unknown): string {
  for (const i of items) for (const r of i.revisions) if (r.revision === rev) return `${i.name} · r${r.number}`;
  return typeof rev === "string" ? (isMachineId(rev) ? "a revision not in this project" : rev) : "—";
}
/** The canvas's names for a project's machine ids: a workflow by its definition id, a handler, role or Skill
    (`agent.rv_…`, `skill.rv_…`, `model.rv_…`) by the revision it names (`Reviewer · r2`). */
export function canvasNames(items: () => Item[]): CanvasNames {
  const rev = (r: string) => {
    for (const i of items()) for (const x of i.revisions) if (x.revision === r) return `${i.name} · r${x.number}`;
    return undefined;
  };
  return {
    workflow: (id) => items().find((i) => i.definition === id)?.name,
    handler: (name) => rev(name.replace(/^(?:agent|skill|model)[.:]/, "")),
  };
}
export const defOfRev = (items: Item[], rev: unknown): string | null => items.find((i) => i.revisions.some((r) => r.revision === rev))?.definition ?? null;

export function RevSelect({ items, kind, value, onChange, test, none = "none" }: { items: Item[]; kind: Kind; value: unknown; onChange: (v: string | null) => void; test: string; none?: string }) {
  const list = revisions(items, kind);
  const known = typeof value === "string" && list.some((r) => r.revision === value);
  return (
    <select value={typeof value === "string" ? value : ""} onChange={(e) => onChange(e.target.value || null)} data-testid={test} aria-label={test}>
      <option value="">{none}</option>
      {!known && typeof value === "string" && <option value={value} title={value}>{isMachineId(value) ? "a revision" : value} (not in this project)</option>}
      {list.map((r) => <option key={r.revision} value={r.revision}>{r.label}</option>)}
    </select>
  );
}

/** A scalar base of a type name (`Integer`, `Text`, …) as the value inputs know it. */
export type Base = "integer" | "number" | "boolean" | "string" | "other";
export function baseOf(t: unknown, types: Record<string, unknown>): Base {
  let x = t;
  for (let i = 0; i < 8 && x && typeof x === "object" && "ref" in (x as object); i++) x = types[(x as { ref: string }).ref];
  if (typeof x === "string") x = types[x];
  const r = x as { kind?: string; base?: string } | undefined;
  if (r?.kind !== "scalar") return "other";
  return r.base === "boolean" ? "boolean" : r.base === "string" ? "string" : r.base === "finiteNumber" ? "number" : "integer";
}
/** Text typed for a value of a scalar base: an exact number, true/false, or the text itself (never JSON). */
export function valueOf(text: string, base: Base): unknown {
  if (base === "string") return text;
  if (base === "boolean") return text === "true" ? true : text === "false" ? false : text;
  if (base === "integer" || base === "number") return text.trim() !== "" && Number.isFinite(Number(text)) ? Number(text) : text;
  if (/^-?\d+(\.\d+)?$/.test(text.trim())) return Number(text);
  return text === "true" ? true : text === "false" ? false : text;
}
export const textOf = (v: unknown): string => (v === undefined || v === null ? "" : typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : JSON.stringify(v));

/** One scalar value: a number input, a true/false choice or a text input. */
export function ValueInput({ base, value, onChange, test, port, label }: { base: Base; value: unknown; onChange: (v: unknown) => void; test: string; port?: string; label?: string }) {
  if (base === "boolean") {
    return (
      <select value={value === true ? "true" : value === false ? "false" : ""} onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "true")} data-testid={test} data-port={port} aria-label={label ?? port}>
        <option value="">—</option><option value="true">true</option><option value="false">false</option>
      </select>
    );
  }
  return <input type={base === "integer" || base === "number" ? "number" : "text"} step={base === "integer" ? 1 : "any"} value={textOf(value)} onChange={(e) => onChange(e.target.value === "" && base !== "string" ? undefined : valueOf(e.target.value, base))}
    data-testid={test} data-port={port} aria-label={label ?? port} size={10} />;
}

/** Named values typed one per row (a name and its text); the value is read as a number, true/false or text. */
export function Pairs({ rows, onChange, test }: { rows: [string, unknown][]; onChange: (rows: [string, unknown][]) => void; test: string }) {
  return (
    <div className="as-block" data-testid={test}>
      {rows.map(([k, v], i) => (
        <div key={i} className="as-row" data-testid={`${test}-row`} data-name={k}>
          <input value={k} placeholder="name" onChange={(e) => onChange(rows.map((r, n) => (n === i ? [e.target.value, r[1]] : r)))} aria-label="Name" data-testid={`${test}-name`} size={12} />
          <input value={textOf(v)} placeholder="value" onChange={(e) => onChange(rows.map((r, n) => (n === i ? [r[0], valueOf(e.target.value, "other")] : r)))} aria-label={`Value of ${k}`} data-testid={`${test}-value`} size={12} />
          <button type="button" className="btn small" onClick={() => onChange(rows.filter((_, n) => n !== i))} aria-label={`Remove ${k}`}>✕</button>
        </div>
      ))}
      <button type="button" className="btn small" onClick={() => onChange([...rows, ["", ""]])} data-testid={`${test}-add`}>Add value</button>
    </div>
  );
}

export function TypeSelect({ names, value, onChange, test, label, allowNone }: { names: string[]; value: unknown; onChange: (v: string) => void; test: string; label: string; allowNone?: boolean }) {
  const v = typeof value === "string" ? value : "";
  return (
    <select value={v} onChange={(e) => onChange(e.target.value)} data-testid={test} aria-label={label}>
      <option value="">{allowNone ? "none" : "type…"}</option>
      {v && !names.includes(v) && <option value={v}>{v} (unknown)</option>}
      {names.map((n) => <option key={n} value={n}>{n}</option>)}
    </select>
  );
}
