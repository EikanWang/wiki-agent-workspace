/* Native workflows (schema 3 / 4) and their Data editor (requirements V7, module 04). The graph shows data nodes next
   to the operations; selecting a data node opens five views: Structure (the type, and a schema-draft compatibility
   preview), Values (versioned inputs and examples, type-directed editors, simulation copies), Mapping (each
   consumer's selection, previewed by the server-side projection dispatch runs, and Commit binding), History (the
   node's versions across runs and a run comparison) and Lineage (producer, consumers, origin). Observer principals
   ("View as") are simulated in this single-user host. */
import { useCallback, useEffect, useMemo, useState } from "react";
import type React from "react";
import { ApiError, del, get, post, put } from "../api";

// --------------------------------------------------------------------------- types
interface T {
  kind?: string; ref?: string; base?: string; unit?: string; fields?: Field[]; item?: T; key?: string; value?: T;
  values?: string[]; mediaType?: string; label?: string; min?: number; max?: number;
}
interface Field { id: string; type: T; required?: boolean; nullable?: boolean; visibility?: string; label?: string }
interface NNode { kind: string; handler?: string; role?: string; skill?: string; in?: Record<string, string>; out?: Record<string, string>; next?: Record<string, { node?: string }> }
export interface NativeDef {
  schemaVersion: number; id: string; revision: number; registry: string; entry: string; title?: string; returns?: string[];
  data: Record<string, { type: string; input?: string; literal?: unknown }>; nodes: Record<string, NNode>;
}
interface DataLayout { folded?: boolean; pinned?: string[] }
interface NLayout { nodes?: Record<string, { x: number; y: number }>; data?: Record<string, DataLayout> }
interface Problem { path: string; message: string; code?: string }
interface NRegistry {
  release: string; digest: string; family: string; types: Record<string, T>; principals: Record<string, string[]>;
  handlers: { name: string; kind: string; title: string; trusted?: boolean; config?: Record<string, unknown>; role?: { id: string; skill: string; package: { root: string; digest: string } } }[];
  releases?: { release: string; digest: string }[];
}
interface Consumer {
  consumer: string; data: string; type: string; projection: string; handler: string; source: string; sourceType: string;
  fields: { id: string; type: string; visibility: string; required: boolean; included: boolean }[];
  requiredIds: string[]; include: string[]; itemFields?: string[];
}
interface StoredValue {
  id: string; name: string; version: number; type: string; sha256: string; origin: string; base: string | null;
  sourceRun: string | null; sourceData: string | null; reason: string | null; created: string; value: unknown; liveEligible: boolean;
}
interface Fixture { name: string; workflow: string; title: string; inputs: Record<string, unknown>; native?: boolean }
interface RunRow { id: string; revision: number; release?: string | null; status: string; fixture: string | null; synthetic: boolean; created: string; errorCode: string | null; exitReason: string | null }
interface DataVersion {
  id: string; seq: number; data: string; type: string; typeLabel: string; sha256: string; source: string; origin: string; valueRef: string | null;
  producer: { node?: string; port?: string; opId?: string; input?: string; literal?: boolean }; consumers: { node: string; port: string; opId: string }[];
  current: boolean; restricted: string[]; value: unknown; created: string;
}
interface Invocation { id: string; node: string; role: string; skill: string; outcome: string | null; input: unknown; inputSha256: string | null; loader: Record<string, unknown> | null }
interface RunData {
  run: string; viewer: string; visibilities: string[]; identity: Record<string, unknown>; release: { release: string; digest: string };
  bindings: Record<string, { producer: string; projection?: Record<string, unknown> }>; packages: Record<string, { digest: string }>;
  versions: DataVersion[]; invocations: Invocation[];
}
interface Compare {
  pins: { pin: string; a: unknown; b: unknown }[]; bindings: { consumer: string; changes: { path: string; change: string; a?: unknown; b?: unknown }[] }[];
  data: { data: string; same: boolean; changes?: { path: string; change: string; a?: unknown; b?: unknown }[] }[];
  firstDifference: { data: string; path: string; change: string; a?: unknown; b?: unknown } | null;
  agentInputs: { node: string; same: boolean; a: unknown; b: unknown }[];
}
type Viewer = "author" | "reviewer";
type View = "structure" | "values" | "mapping" | "history" | "lineage";

const clone = <V,>(v: V): V => JSON.parse(JSON.stringify(v)) as V;
const asRecord = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : {});
const j = (v: unknown) => JSON.stringify(v, null, 2);
const errText = (e: unknown) => {
  const err = e as ApiError;
  const ps = (err.details?.problems as Problem[] | undefined) ?? [];
  return ps.length ? `${err.message} — ${ps.map((p) => `${p.path}: ${p.message}`).join("; ")}` : err.message;
};

function resolveT(t: T | undefined, types: Record<string, T>): T {
  let r: T = t ?? {};
  for (let i = 0; i < 10 && r.ref; i++) r = types[r.ref] ?? {};
  return r;
}
function label(t: T | undefined, types: Record<string, T>): string {
  if (!t) return "?";
  if (t.ref) return t.ref;
  switch (t.kind) {
    case "scalar": return `${t.base}${t.unit ? ` (${t.unit})` : ""}`;
    case "enum": return `one of ${(t.values ?? []).join(" | ")}`;
    case "collection": return `collection of ${label(t.item, types)} by ${t.key}`;
    case "list": return `list of ${label(t.item, types)}`;
    case "map": return `map of ${label(t.value, types)}`;
    case "document": return `document (${t.mediaType})`;
    default: return t.kind ?? "?";
  }
}
const isRestricted = (v: unknown) => !!v && typeof v === "object" && "restricted" in (v as object) && Object.keys(v as object).length === 1;

// Order the operations from the entry along their routes (straight-line top level).
function order(d: NativeDef): string[] {
  const out: string[] = [];
  let cur: string | undefined = d.entry;
  while (cur && d.nodes[cur] && !out.includes(cur)) {
    out.push(cur);
    cur = Object.values(d.nodes[cur].next ?? {}).map((r) => r.node).find((n) => !!n);
  }
  return [...out, ...Object.keys(d.nodes).filter((k) => !out.includes(k))];
}

// --------------------------------------------------------------------------- the graph
const NW = 150, NH = 52, DW = 170, DH = 44;

function Graph({ d, types, layout, sel, onSel, states }: {
  d: NativeDef; types: Record<string, T>; layout: NLayout; sel: string | null; onSel: (k: string) => void; states?: Record<string, string>;
}) {
  const ops = order(d);
  const opPos: Record<string, { x: number; y: number }> = {};
  ops.forEach((k, i) => { opPos[k] = { x: 40 + i * 230, y: 40 }; });
  const dataPos: Record<string, { x: number; y: number }> = {};
  const producer: Record<string, string> = {};
  for (const [nid, n] of Object.entries(d.nodes)) for (const did of Object.values(n.out ?? {})) producer[did] = nid;
  // a produced value sits under its producer; inputs and literals stack on the left, under the entry
  Object.keys(d.data).filter((k) => producer[k]).forEach((k) => { dataPos[k] = { x: opPos[producer[k]].x + 115, y: 170 }; });
  Object.keys(d.data).filter((k) => !producer[k]).forEach((k, i) => { dataPos[k] = { x: -150, y: 120 + i * 70 }; });
  const shift = 170;
  const tall = (k: string) => {
    const t = resolveT({ ref: d.data[k].type }, types);
    const folded = layout.data?.[k]?.folded ?? true;
    return DH + (folded ? 0 : (t.fields ?? []).length * 15) + (layout.data?.[k]?.pinned ?? []).length * 15;
  };
  const width = Math.max(...Object.values(opPos).map((p) => p.x), ...Object.values(dataPos).map((p) => p.x)) + shift + DW + 40;
  const height = Math.max(260, ...Object.keys(dataPos).map((k) => dataPos[k].y + tall(k) + 20));
  const X = (x: number) => x + shift;
  return (
    <svg className="wf-graph dat-graph" width={width} height={height + 40} data-testid="dat-graph">
      <defs>
        <marker id="dat-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" className="wf-arrowhead forward" /></marker>
      </defs>
      {ops.map((k) => Object.entries(d.nodes[k].next ?? {}).map(([oc, r]) => r.node && opPos[r.node] ? (
        <g key={`${k}-${oc}`} className="wf-edge forward">
          <path d={`M${X(opPos[k].x) + NW},${opPos[k].y + NH / 2} L${X(opPos[r.node].x) - 2},${opPos[r.node].y + NH / 2}`} markerEnd="url(#dat-arrow)" fill="none" />
          <text x={X(opPos[k].x) + NW + 20} y={opPos[k].y + NH / 2 - 6}>{oc}</text>
        </g>) : null))}
      {Object.entries(d.nodes).flatMap(([nid, n]) => [
        ...Object.entries(n.in ?? {}).map(([port, did]) => dataPos[did] && (
          <g key={`in-${nid}-${port}`} className="dat-flow in" data-testid="dat-flow">
            <path d={`M${X(dataPos[did].x) + DW / 2},${dataPos[did].y} C${X(dataPos[did].x) + DW / 2},${dataPos[did].y - 40} ${X(opPos[nid].x) + NW / 2},${opPos[nid].y + NH + 40} ${X(opPos[nid].x) + NW / 2 - 12},${opPos[nid].y + NH + 2}`} fill="none" markerEnd="url(#dat-arrow)" />
            <text x={X(opPos[nid].x) + NW / 2 - 40} y={opPos[nid].y + NH + 14}>{port}</text>
          </g>)),
        ...Object.entries(n.out ?? {}).map(([port, did]) => dataPos[did] && (
          <g key={`out-${nid}-${port}`} className="dat-flow out">
            <path d={`M${X(opPos[nid].x) + NW / 2 + 12},${opPos[nid].y + NH} C${X(opPos[nid].x) + NW / 2 + 12},${opPos[nid].y + NH + 50} ${X(dataPos[did].x) + DW / 2 + 20},${dataPos[did].y - 50} ${X(dataPos[did].x) + DW / 2 + 20},${dataPos[did].y - 2}`} fill="none" markerEnd="url(#dat-arrow)" />
            <text x={X(opPos[nid].x) + NW / 2 + 16} y={opPos[nid].y + NH + 26}>{port}</text>
          </g>)),
      ])}
      {ops.map((k) => {
        const n = d.nodes[k];
        return (
          <g key={k} className={`wf-node k-${n.kind} ${sel === k ? "selected" : ""} ${states?.[k] ? `st-${states[k]}` : ""}`} transform={`translate(${X(opPos[k].x)},${opPos[k].y})`}
            onClick={() => onSel(k)} data-testid="dat-op" data-node={k} style={{ cursor: "pointer" }}>
            <rect width={NW} height={NH} rx={8} />
            <text x={10} y={20} className="name">{n.kind === "agent" ? "◉" : n.kind === "end" ? "■" : "⚙"} {k}</text>
            <text x={10} y={38} className="meta">{n.handler}</text>
          </g>
        );
      })}
      {Object.entries(d.data).map(([did, rec]) => {
        const p = dataPos[did];
        const t = resolveT({ ref: rec.type }, types);
        const pinned = layout.data?.[did]?.pinned ?? [];
        const folded = layout.data?.[did]?.folded ?? true;
        const parts = t.kind === "record" ? (t.fields ?? []).length : 0;
        return (
          <g key={did} className={`wf-node dat-node ${sel === `data:${did}` ? "selected" : ""}`} transform={`translate(${X(p.x)},${p.y})`}
            onClick={() => onSel(`data:${did}`)} data-testid="dat-node" data-data={did} style={{ cursor: "pointer" }}>
            <rect width={DW} height={DH + (folded ? 0 : parts * 15) + pinned.length * 15} rx={14} />
            <text x={12} y={18} className="name">▤ {did}</text>
            <text x={12} y={34} className="meta">{rec.type}{rec.input ? ` · input ${rec.input}` : ""}{folded && parts ? ` · ${parts} fields` : ""}</text>
            {!folded && (t.fields ?? []).map((f, i) => <text key={f.id} x={18} y={50 + i * 15} className="meta">{f.id}: {label(f.type, types)}{f.visibility !== "public" ? ` 🔒${f.visibility}` : ""}</text>)}
            {pinned.map((row, i) => <text key={row} x={18} y={50 + (folded ? 0 : parts * 15) + i * 15} className="meta" data-testid="dat-pinned">📌 {row}</text>)}
          </g>
        );
      })}
    </svg>
  );
}

// --------------------------------------------------------------------------- type-directed value editors
function ValueEditor({ t, types, value, onChange, path, viewer }: {
  t: T; types: Record<string, T>; value: unknown; onChange: (v: unknown) => void; path: string; viewer: Viewer;
}): React.ReactElement {
  const r = resolveT(t, types);
  const tid = `dat-edit-${path.replace(/[^A-Za-z0-9_]/g, "_")}`;
  if (isRestricted(value)) return <span className="muted small" data-testid={tid}>🔒 restricted ({(value as { restricted: string }).restricted}): not visible as {viewer}</span>;
  switch (r.kind) {
    case "scalar": {
      if (r.base === "boolean") return <input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} data-testid={tid} />;
      const num = r.base !== "string";
      return (
        <span className="dat-scalar">
          <input value={value === undefined ? "" : value === null ? "" : String(value)} placeholder={value === null ? "null" : value === undefined ? "(absent)" : ""}
            onChange={(e) => { const s = e.target.value; onChange(num ? (s === "" ? undefined : Number.isNaN(Number(s)) ? s : Number(s)) : s); }} data-testid={tid} />
          {r.unit && <span className="muted small">{r.unit}</span>}
        </span>
      );
    }
    case "enum":
      return (
        <select value={typeof value === "string" ? value : ""} onChange={(e) => onChange(e.target.value)} data-testid={tid}>
          {typeof value !== "string" && <option value="">(absent)</option>}
          {(r.values ?? []).map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
      );
    case "record": {
      const rec = asRecord(value);
      return (
        <div className="dat-record">
          {(r.fields ?? []).map((f) => {
            const present = f.id in rec;
            return (
              <div key={f.id} className="dat-field" data-field={f.id}>
                <span className="dat-field-name" title={label(f.type, types)}>{f.label ?? f.id}{f.required ? " *" : ""}{f.visibility !== "public" ? ` 🔒${f.visibility}` : ""}</span>
                {present ? <ValueEditor t={f.type} types={types} value={rec[f.id]} path={`${path}.${f.id}`} viewer={viewer} onChange={(v) => onChange({ ...rec, [f.id]: v })} />
                  : <span className="muted small">absent</span>}
                {!f.required && !isRestricted(rec[f.id]) && (present
                  ? <button className="btn small" onClick={() => { const c = { ...rec }; delete c[f.id]; onChange(c); }} title="Remove the optional field (absent, not null)">✕</button>
                  : <button className="btn small" onClick={() => onChange({ ...rec, [f.id]: empty(f.type, types) })} data-testid={`${tid}_${f.id}_add`}>+ add</button>)}
              </div>
            );
          })}
        </div>
      );
    }
    case "collection": case "list": {
      const items = Array.isArray(value) ? value : [];
      return (
        <div className="dat-collection" data-testid={tid}>
          {items.map((it, i) => (
            <div key={i} className="dat-row">
              <ValueEditor t={r.item ?? {}} types={types} value={it} path={`${path}[${i}]`} viewer={viewer} onChange={(v) => onChange(items.map((x, k) => (k === i ? v : x)))} />
              <button className="btn small" onClick={() => onChange(items.filter((_, k) => k !== i))} title="Remove the row">✕</button>
            </div>
          ))}
          <button className="btn small" onClick={() => onChange([...items, empty(r.item, types)])} data-testid={`${tid}_append`}>+ append {r.kind === "collection" ? "row" : "item"}</button>
        </div>
      );
    }
    case "map": {
      const m = asRecord(value);
      return (
        <div className="dat-map" data-testid={tid}>
          {Object.entries(m).map(([k, v]) => (
            <div key={k} className="dat-row">
              <code>{k}</code>
              <ValueEditor t={r.value ?? {}} types={types} value={v} path={`${path}.${k}`} viewer={viewer} onChange={(nv) => onChange({ ...m, [k]: nv })} />
              <button className="btn small" onClick={() => { const c = { ...m }; delete c[k]; onChange(c); }}>✕</button>
            </div>
          ))}
          <button className="btn small" onClick={() => { const k = window.prompt("Key"); if (k && !(k in m)) onChange({ ...m, [k]: empty(r.value, types) }); }} data-testid={`${tid}_add`}>+ entry</button>
        </div>
      );
    }
    case "document": {
      const doc = asRecord(value);
      return (
        <div className="dat-doc">
          <span className="muted small">{String(doc.mediaType ?? r.mediaType)} · shown as text, never rendered as HTML</span>
          <textarea rows={4} value={String(doc.text ?? "")} onChange={(e) => onChange({ mediaType: doc.mediaType ?? r.mediaType, text: e.target.value })} data-testid={tid} />
        </div>
      );
    }
    case "artifact": {
      const a = asRecord(value);
      return (
        <span className="dat-artifact" data-testid={tid}>
          <input value={String(a.ref ?? "")} placeholder="ref" onChange={(e) => onChange({ ref: e.target.value, version: a.version ?? 1 })} />
          <input type="number" min={1} value={Number(a.version ?? 1)} onChange={(e) => onChange({ ref: a.ref ?? "", version: Number(e.target.value) })} style={{ width: 56 }} />
          {typeof a.sha256 === "string" && <code className="small" title={a.sha256}>sha256 {a.sha256.slice(0, 12)}…</code>}
        </span>
      );
    }
    default:
      return <code className="small">{JSON.stringify(value)}</code>;
  }
}

function empty(t: T | undefined, types: Record<string, T>): unknown {
  const r = resolveT(t, types);
  switch (r.kind) {
    case "record": return Object.fromEntries((r.fields ?? []).filter((f) => f.required).map((f) => [f.id, empty(f.type, types)]));
    case "collection": case "list": return [];
    case "map": return {};
    case "enum": return r.values?.[0] ?? "";
    case "document": return { mediaType: r.mediaType, text: "" };
    case "artifact": return { ref: "", version: 1 };
    case "scalar": return r.base === "string" ? "" : r.base === "boolean" ? false : 0;
    default: return null;
  }
}

function TypeTree({ t, types, depth = 0 }: { t: T; types: Record<string, T>; depth?: number }): React.ReactElement {
  const r = resolveT(t, types);
  if (depth > 4) return <span />;
  if (r.kind === "record") {
    return (
      <ul className="dat-tree">
        {(r.fields ?? []).map((f) => (
          <li key={f.id} data-testid="dat-type-field" data-field={f.id}>
            <code>{f.id}</code> <span className="muted small">{label(f.type, types)}</span>
            {f.required && <span className="dat-tag">required</span>}
            {f.nullable && <span className="dat-tag">nullable</span>}
            {f.visibility && f.visibility !== "public" && <span className="dat-tag restricted">🔒 {f.visibility}</span>}
            {f.type.kind !== "scalar" && <TypeTree t={f.type.kind === "collection" || f.type.kind === "list" ? f.type.item ?? {} : f.type} types={types} depth={depth + 1} />}
          </li>
        ))}
      </ul>
    );
  }
  return <span />;
}

// --------------------------------------------------------------------------- the view
export default function NativeWorkflowView({ id, initial, onChanged, onDeleted }: {
  id: string; initial?: number; onChanged: () => void; onDeleted: () => void;
}) {
  const [def, setDef] = useState<NativeDef | null>(null);
  const [layout, setLayout] = useState<NLayout>({});
  const [revs, setRevs] = useState<{ revision: number; source: string; created: string }[]>([]);
  const [reg, setReg] = useState<NRegistry | null>(null);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [viewer, setViewer] = useState<Viewer>("author");
  const [tab, setTab] = useState<"design" | "json" | "runs">("design");
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [fixtures, setFixtures] = useState<Fixture[]>([]);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  const load = useCallback(async (revision?: number) => {
    try {
      const r = await get<{ definition: NativeDef; layout: NLayout; revisions: typeof revs; errors: Problem[] }>(`/workflows/${id}${revision ? `?revision=${revision}` : ""}`);
      const [g, m, rr] = await Promise.all([
        get<NRegistry>(`/workflows/registry?release=${encodeURIComponent(r.definition.registry)}`),
        get<{ fixtures: Fixture[] }>("/workflows"),
        get<{ runs: RunRow[] }>(`/workflows/runs/list?workflow=${encodeURIComponent(id)}`),
      ]);
      setDef(r.definition);
      setLayout(r.layout ?? {});
      setRevs(r.revisions);
      setProblems(r.errors);
      setReg(g);
      setFixtures(m.fixtures.filter((f) => f.workflow === id));
      setRuns(rr.runs);
      setRun((x) => x ?? rr.runs[0]?.id ?? null);
    } catch (e) {
      setMsg({ text: errText(e), error: true });
    }
  }, [id]);
  useEffect(() => { void load(initial); }, [load, initial]);

  const reloadRuns = useCallback(async () => {
    const rr = await get<{ runs: RunRow[] }>(`/workflows/runs/list?workflow=${encodeURIComponent(id)}`);
    setRuns(rr.runs);
  }, [id]);

  const saveLayout = (n: NLayout) => {
    setLayout(n);
    void put(`/workflows/${id}/layout`, { layout: n }).catch(() => undefined);
  };
  const remove = async () => {
    if (!window.confirm(`Delete the workflow ${id} and all its revisions? Its runs stay (each kept the revision it ran).`)) return;
    await del(`/workflows/${id}`);
    onDeleted();
  };
  const exportIt = async () => {
    const r = await get<{ project: Record<string, unknown> }>(`/workflows/${id}/export?revision=${def?.revision ?? ""}`);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(r.project, null, 2)], { type: "application/json" }));
    a.download = `${id}-r${def?.revision}.project.json`;
    a.click();
  };
  const start = async (fixture: string, value?: string) => {
    if (!def) return;
    setMsg(null);
    try {
      const r = await post<RunRow>(`/workflows/${id}/runs?wait=true`, { mode: "fixture", fixture, revision: def.revision, ...(value ? { values: { profile: value } } : {}) });
      await reloadRuns();
      setRun(r.id);
      setVersion((v) => v + 1);
      setMsg({ text: `run ${r.id.slice(0, 8)} on revision ${r.revision}: ${r.status}${r.errorCode ? ` (${r.errorCode})` : ""}`, error: r.status === "failed" });
      onChanged();
    } catch (e) {
      setMsg({ text: errText(e), error: true });
    }
  };

  if (!def || !reg) return <div className="agentsys-view">{msg && <div className={msg.error ? "error-text" : "muted"} style={{ padding: 12 }}>{msg.text}</div>}</div>;
  const states: Record<string, string> = {};
  return (
    <div className="agentsys-view wf-view dat-view" data-testid="wf-view" data-native="true">
      <div className="agentsys-head">
        <span className="agentsys-name wf-title" data-testid="wf-title">{def.title || def.id}</span>
        <label className="muted small">revision{" "}
          <select value={def.revision} onChange={(e) => { setSel(null); void load(Number(e.target.value)); }} data-testid="wf-revision"
            title="Open an earlier revision (runs pin the revision they started on)">
            {revs.map((r) => <option key={r.revision} value={r.revision}>{r.revision} ({r.source})</option>)}
          </select>
        </label>
        <span className="muted small" data-testid="wf-release" title={`manifest digest ${reg.digest}`}>schema {def.schemaVersion} · registry <code>{def.registry}</code></span>
        <label className="muted small" title="Simulated observer principals: author reads public fields; reviewer also reads reviewer-only fields. The Analyst only ever receives its projected input.">
          View as{" "}
          <select value={viewer} onChange={(e) => setViewer(e.target.value as Viewer)} data-testid="dat-viewer">
            <option value="author">author</option>
            <option value="reviewer">reviewer</option>
          </select>
          <span className="dat-tag" title="This single-user host simulates the observer principals">simulated</span>
        </label>
        <div className="agentsys-tabs">
          {(["design", "json", "runs"] as const).map((t) => (
            <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)} data-testid={`wf-tab-${t}`}>{t === "json" ? "JSON" : t === "design" ? "Design" : "Runs"}</button>
          ))}
        </div>
        <span className={`agentsys-save ${msg?.error ? "error" : ""} small`} data-testid="wf-msg">{msg?.text ?? ""}</span>
        <button className="btn" onClick={() => void exportIt()} data-testid="wf-export">Export</button>
        <button className="btn" onClick={() => void remove()} data-testid="wf-delete">Delete</button>
      </div>
      {problems.length > 0 && <ul className="wf-problems" data-testid="wf-problems">{problems.map((p, i) => <li key={i} className="error-text"><code>{p.path}</code> {p.message}</li>)}</ul>}
      {tab === "design" && (
        <div className="agentsys-design">
          <div className="agentsys-canvas">
            <div className="agentsys-toolbar">
              <span className="muted small">Operations (top) and data nodes (bottom). A collection stays one folded value on one port; pin rows to show them on the canvas (layout only).</span>
            </div>
            <div className="agentsys-graph-box"><Graph d={def} types={reg.types} layout={layout} sel={sel} onSel={setSel} states={states} /></div>
            <div className="agentsys-legend small">
              <span>▤ data node</span><span>◉ agent · ⚙ task · ■ end</span>
              <span>Runs: {runs.length} · fixture adapters (scripted model, synthetic data)</span>
            </div>
          </div>
          <div className="agentsys-inspector" data-testid="wf-inspector">
            {sel?.startsWith("data:")
              ? <DataInspector key={`${sel}-${def.revision}`} wf={id} d={def} reg={reg} did={sel.slice(5)} viewer={viewer} layout={layout} saveLayout={saveLayout}
                runs={runs} run={run} setRun={setRun} version={version}
                onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }} onMsg={setMsg} />
              : sel ? <OpInspector d={def} reg={reg} nid={sel} run={run} viewer={viewer} version={version} />
                : <div className="agentsys-form">
                  <h4>{def.id} · revision {def.revision}</h4>
                  <div className="small">Returns: {(def.returns ?? []).join(", ") || "—"}</div>
                  <div className="small muted">Select a data node (▤) to open the Data editor, or an operation to see its binding.</div>
                  <PinsBox reg={reg} d={def} />
                </div>}
          </div>
        </div>
      )}
      {tab === "json" && (
        <div className="wf-json">
          <p className="muted small">The schema {def.schemaVersion} definition as saved and exported (the layout is kept apart). Change bindings through the Data editor's Mapping view (Commit binding saves a new revision).</p>
          <textarea readOnly value={j(def)} spellCheck={false} data-testid="wf-json" />
        </div>
      )}
      {tab === "runs" && <NativeRuns wf={id} d={def} fixtures={fixtures} runs={runs} run={run} setRun={setRun} start={start} viewer={viewer} version={version} />}
    </div>
  );
}

function PinsBox({ reg, d }: { reg: NRegistry; d: NativeDef }) {
  const pkg = reg.handlers.find((h) => h.role)?.role;
  return (
    <fieldset className="wf-fieldset" data-testid="dat-pins">
      <legend>Pins (each persisted separately)</legend>
      <div className="small">graph schema <code>{d.schemaVersion}</code> · workflow <code>{d.id}</code> revision <code>{d.revision}</code></div>
      <div className="small">registry release <code>{reg.release}</code> <code className="muted" title={reg.digest}>{reg.digest.slice(0, 19)}…</code></div>
      {pkg && <div className="small">package <code>{pkg.skill}</code> ({pkg.package.root}) <code className="muted" title={pkg.package.digest}>{pkg.package.digest.slice(0, 19)}…</code></div>}
    </fieldset>
  );
}

function OpInspector({ d, reg, nid, run, viewer, version }: { d: NativeDef; reg: NRegistry; nid: string; run: string | null; viewer: Viewer; version: number }) {
  const n = d.nodes[nid];
  const h = reg.handlers.find((x) => x.name === n?.handler);
  const [data, setData] = useState<RunData | null>(null);
  useEffect(() => {
    if (!run) return;
    void get<RunData>(`/workflows/runs/${run}/data?as=${viewer}`).then(setData).catch(() => setData(null));
  }, [run, viewer, version]);
  if (!n) return null;
  const inv = data?.invocations.find((i) => i.node === nid);
  return (
    <div className="agentsys-form" data-testid="dat-op-inspector">
      <h4>{nid} <span className="muted small">{n.kind} · {n.handler}</span></h4>
      {h?.trusted && <div className="small">Trusted projection task: the only node that may read restricted fields.</div>}
      <div className="small">in: {Object.entries(n.in ?? {}).map(([p, did]) => <code key={p}>{p}←{did} </code>)}</div>
      <div className="small">out: {Object.entries(n.out ?? {}).map(([p, did]) => <code key={p}>{p}→{did} </code>)}</div>
      {h?.config && Object.keys(h.config).length > 0 && <pre className="wf-output">{j(h.config)}</pre>}
      {h?.role && <div className="small">role <code>{h.role.id}</code> · Skill <code>{n.skill}</code> · package digest <code title={h.role.package.digest}>{h.role.package.digest.slice(0, 19)}…</code></div>}
      {inv && (
        <fieldset className="wf-fieldset" data-testid="dat-captured">
          <legend>Captured agent input (run {data?.run.slice(0, 8)})</legend>
          <div className="small muted">The data portion exactly as the adapter received it; protected instructions are not part of it.</div>
          <pre className="wf-output" data-testid="dat-captured-input">{j(inv.input)}</pre>
          <div className="small">sha256 <code>{inv.inputSha256}</code></div>
          {inv.loader && <div className="small">loader receipt: <code>{String(inv.loader.skill)}</code> · <code>{String(inv.loader.package)}</code> · <code title={String(inv.loader.digest)}>{String(inv.loader.digest).slice(0, 19)}…</code></div>}
        </fieldset>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- the Data editor
function DataInspector({ wf, d, reg, did, viewer, layout, saveLayout, runs, run, setRun, version, onCommitted, onMsg }: {
  wf: string; d: NativeDef; reg: NRegistry; did: string; viewer: Viewer; layout: NLayout; saveLayout: (l: NLayout) => void;
  runs: RunRow[]; run: string | null; setRun: (r: string) => void; version: number;
  onCommitted: (revision: number, text: string) => Promise<void>; onMsg: (m: { text: string; error?: boolean } | null) => void;
}) {
  const rec = d.data[did];
  const [view, setView] = useState<View>(rec.input ? "values" : "structure");
  const [mapping, setMapping] = useState<Consumer[]>([]);
  const [values, setValues] = useState<StoredValue[]>([]);
  const [runData, setRunData] = useState<RunData | null>(null);
  const [vtick, setVtick] = useState(0);
  useEffect(() => {
    void get<{ consumers: Consumer[] }>(`/workflows/${wf}/mapping?revision=${d.revision}`).then((m) => setMapping(m.consumers)).catch(() => setMapping([]));
  }, [wf, d.revision]);
  useEffect(() => {
    void get<{ values: StoredValue[] }>(`/workflows/${wf}/values?as=${viewer}`).then((v) => setValues(v.values)).catch(() => setValues([]));
  }, [wf, viewer, vtick]);
  useEffect(() => {
    if (!run) { setRunData(null); return; }
    void get<RunData>(`/workflows/runs/${run}/data?as=${viewer}`).then(setRunData).catch(() => setRunData(null));
  }, [run, viewer, version]);
  const consumers = mapping.filter((c) => c.data === did || c.source === did);
  const dl = layout.data?.[did] ?? {};
  const setDl = (p: Partial<DataLayout>) => saveLayout({ ...layout, data: { ...(layout.data ?? {}), [did]: { folded: dl.folded ?? true, pinned: dl.pinned ?? [], ...p } } });
  const views: View[] = ["structure", "values", "mapping", "history", "lineage"];
  return (
    <div className="agentsys-form dat-inspector" data-testid="dat-inspector" data-data={did}>
      <h4>▤ {did} <span className="muted small">{rec.type}{rec.input ? ` · run input ${rec.input}` : ""}</span></h4>
      <div className="agentsys-tabs dat-views">
        {views.map((v) => <button key={v} className={view === v ? "active" : ""} onClick={() => setView(v)} data-testid={`dat-view-${v}`}>{v[0].toUpperCase() + v.slice(1)}</button>)}
      </div>
      <label className="wf-inline small"><input type="checkbox" checked={!(dl.folded ?? true)} onChange={(e) => setDl({ folded: !e.target.checked })} data-testid="dat-unfold" /> show fields on the canvas</label>
      {view === "structure" && <StructureView wf={wf} reg={reg} type={rec.type} onMsg={onMsg} />}
      {view === "values" && <ValuesView wf={wf} d={d} reg={reg} did={did} viewer={viewer} values={values} runData={runData}
        reload={() => setVtick((x) => x + 1)} onMsg={onMsg} />}
      {view === "mapping" && <MappingView wf={wf} d={d} consumers={consumers} values={values} onCommitted={onCommitted} onMsg={onMsg}
        pinned={dl.pinned ?? []} setPinned={(p) => setDl({ pinned: p })} />}
      {view === "history" && <HistoryView did={did} runs={runs} run={run} setRun={setRun} viewer={viewer} version={version} />}
      {view === "lineage" && <LineageView d={d} did={did} runData={runData} viewer={viewer} />}
    </div>
  );
}

function StructureView({ wf, reg, type, onMsg }: { wf: string; reg: NRegistry; type: string; onMsg: (m: { text: string; error?: boolean } | null) => void }) {
  const t = reg.types[type];
  const [draft, setDraft] = useState<string | null>(null);
  const [res, setRes] = useState<{ compatible: boolean; adoption: string; changes: { field: string; change: string; compatible: boolean; message: string }[]; affected: { path: string }[]; examples: { name: string; version: number; valid: boolean }[] } | null>(null);
  const check = async () => {
    if (draft == null) return;
    try {
      setRes(await post(`/workflows/${wf}/types/preview`, { type, draft: JSON.parse(draft) }));
    } catch (e) {
      onMsg({ text: e instanceof SyntaxError ? `not JSON: ${e.message}` : errText(e), error: true });
    }
  };
  return (
    <div data-testid="dat-structure">
      <div className="small"><code>{type}</code> · {label(t, reg.types)}{(t as { revision?: number }).revision ? ` · type revision ${(t as { revision?: number }).revision}` : ""} · release {reg.release}</div>
      <TypeTree t={{ ref: type }} types={reg.types} />
      {t?.kind === "record" && (draft == null
        ? <button className="btn small" onClick={() => setDraft(j(t))} data-testid="dat-draft-open">Draft a change…</button>
        : <fieldset className="wf-fieldset">
          <legend>Schema draft (not adopted: a new type revision needs a new reviewed release)</legend>
          <textarea rows={10} value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck={false} data-testid="dat-draft" />
          <div className="agentsys-row-buttons"><button className="btn small" onClick={() => void check()} data-testid="dat-draft-check">Check compatibility</button>
            <button className="btn small" onClick={() => { setDraft(null); setRes(null); }}>Discard draft</button></div>
          {res && (
            <div className="small" data-testid="dat-draft-result">
              <div className={res.compatible ? "" : "error-text"}>{res.adoption}</div>
              <ul>{res.changes.map((c, i) => <li key={i} className={c.compatible ? "" : "error-text"}><code>{c.field}</code> {c.change}: {c.message}</li>)}</ul>
              {res.affected.length > 0 && <div>Affected ports: {res.affected.map((a) => <code key={a.path}>{a.path} </code>)}</div>}
              {res.examples.length > 0 && <div>Saved examples: {res.examples.map((x) => `${x.name} v${x.version} ${x.valid ? "valid" : "invalid"}`).join(" · ")}</div>}
            </div>
          )}
        </fieldset>)}
    </div>
  );
}

function ValuesView({ wf, d, reg, did, viewer, values, runData, reload, onMsg }: {
  wf: string; d: NativeDef; reg: NRegistry; did: string; viewer: Viewer; values: StoredValue[]; runData: RunData | null;
  reload: () => void; onMsg: (m: { text: string; error?: boolean } | null) => void;
}) {
  const rec = d.data[did];
  const name = rec.input;
  const mine = values.filter((v) => v.name === name);
  const [selId, setSelId] = useState<string | null>(null);
  const cur = mine.find((v) => v.id === selId) ?? mine[mine.length - 1] ?? null;
  const [draft, setDraft] = useState<unknown>(undefined);
  const [reason, setReason] = useState("");
  useEffect(() => { setDraft(cur ? clone(cur.value) : undefined); }, [cur?.id, viewer]); // eslint-disable-line react-hooks/exhaustive-deps
  const observed = runData?.versions.find((v) => v.data === did && v.current);
  const save = async (body: Record<string, unknown>) => {
    try {
      const r = await post<StoredValue>(`/workflows/${wf}/values?as=${viewer}`, { name, ...body });
      onMsg({ text: `saved ${r.name} version ${r.version} (${r.origin})` });
      setSelId(r.id);
      reload();
    } catch (e) {
      onMsg({ text: errText(e), error: true });
    }
  };
  return (
    <div data-testid="dat-values">
      {name ? (
        <>
          <div className="agentsys-row-buttons small">
            <span>Stored versions of input <code>{name}</code>:</span>
            <select value={cur?.id ?? ""} onChange={(e) => setSelId(e.target.value)} data-testid="dat-value-version">
              {mine.length === 0 && <option value="">none yet</option>}
              {mine.map((v) => <option key={v.id} value={v.id}>v{v.version} · {v.origin}{v.liveEligible ? "" : " (not live-eligible)"}</option>)}
            </select>
            <button className="btn small" onClick={() => void save({ fixture: "profile-initial", origin: "example" })} data-testid="dat-import-initial">Import initial</button>
            <button className="btn small" onClick={() => void save({ fixture: "profile-expanded", origin: "example" })} data-testid="dat-import-expanded">Import expanded</button>
          </div>
          {cur && draft !== undefined && (
            <>
              <div className="small muted">v{cur.version} · sha256 <code title={cur.sha256}>{cur.sha256.slice(0, 12)}…</code>{cur.base ? ` · edits ${values.find((v) => v.id === cur.base)?.version ? `v${values.find((v) => v.id === cur.base)?.version}` : cur.base}` : ""}{cur.sourceData ? ` · from run ${cur.sourceRun?.slice(0, 8)}` : ""}{cur.reason ? ` · reason: ${cur.reason}` : ""}</div>
              <ValueEditor t={{ ref: rec.type }} types={reg.types} value={draft} onChange={setDraft} path={did} viewer={viewer} />
              <div className="agentsys-row-buttons">
                <button className="btn primary small" disabled={JSON.stringify(draft) === JSON.stringify(cur.value)} onClick={() => void save({ value: draft, base: cur.id, origin: cur.origin === "simulation" ? "simulation" : "example", ...(cur.origin === "simulation" ? { sourceRun: cur.sourceRun, sourceData: cur.sourceData } : {}) })} data-testid="dat-value-save">Save as new version</button>
                <button className="btn small" onClick={() => setDraft(clone(cur.value))}>Reset</button>
              </div>
            </>
          )}
        </>
      ) : <div className="small muted">Not a run input: its values are produced by <code>{Object.entries(d.nodes).find(([, n]) => Object.values(n.out ?? {}).includes(did))?.[0]}</code>.</div>}
      {observed && (
        <fieldset className="wf-fieldset" data-testid="dat-observed">
          <legend>Observed in run {runData?.run.slice(0, 8)} (read-only original)</legend>
          <div className="small muted">version {observed.id.slice(0, 8)} · {observed.origin} · sha256 <code>{observed.sha256.slice(0, 12)}…</code></div>
          <pre className="wf-output" data-testid="dat-observed-value">{j(observed.value)}</pre>
          {name && <div className="agentsys-row-buttons">
            <button className="btn small" onClick={() => void save({ value: observed.value, origin: "simulation", sourceRun: runData?.run, sourceData: observed.id })} data-testid="dat-simulate"
              title="A separate value with its own origin and identity; never eligible for a live run or publication">Create simulation copy</button>
            <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="correction reason" data-testid="dat-correction-reason" />
            <button className="btn small" disabled={!reason.trim()} onClick={() => void save({ value: draft ?? observed.value, origin: "correction", reason, sourceRun: runData?.run, sourceData: observed.id })} data-testid="dat-correct">Submit correction</button>
          </div>}
          {observed.restricted.length > 0 && viewer === "reviewer" && runData && <ArtifactRead run={runData.run} value={observed.value} />}
        </fieldset>
      )}
    </div>
  );
}

function ArtifactRead({ run, value }: { run: string; value: unknown }) {
  const tr = asRecord(asRecord(value).trace);
  const [text, setText] = useState<string | null>(null);
  if (!tr.ref) return null;
  return (
    <div className="small" data-testid="dat-artifact">
      <button className="btn small" onClick={() => void get<{ text: string; sha256: string }>(`/workflows/runs/${run}/artifact?ref=${encodeURIComponent(String(tr.ref))}&version=${tr.version}&as=reviewer`)
        .then((r) => setText(`${r.text}  (sha256 ${r.sha256.slice(0, 12)}…)`)).catch((e) => setText(errText(e)))} data-testid="dat-artifact-read">Resolve {String(tr.ref)}@{String(tr.version)}</button>
      {text != null && <code data-testid="dat-artifact-text"> {text}</code>}
    </div>
  );
}

function MappingView({ wf, d, consumers, values, onCommitted, onMsg, pinned, setPinned }: {
  wf: string; d: NativeDef; consumers: Consumer[]; values: StoredValue[];
  onCommitted: (revision: number, text: string) => Promise<void>; onMsg: (m: { text: string; error?: boolean } | null) => void;
  pinned: string[]; setPinned: (p: string[]) => void;
}) {
  const [ci, setCi] = useState(0);
  const c = consumers[ci];
  const [selIds, setSelIds] = useState<string[]>(c?.requiredIds ?? []);
  const [valueId, setValueId] = useState<string>("");
  const [pv, setPv] = useState<{ ok: boolean; value: unknown; diagnostics: Problem[]; fieldCount: number; itemCount: number; units: string[] } | null>(null);
  useEffect(() => { setSelIds(c?.requiredIds ?? []); setPv(null); }, [c?.consumer, d.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  const srcValues = values.filter((v) => v.name === (c ? d.data[c.source]?.input : undefined));
  useEffect(() => { if (!valueId && srcValues.length) setValueId(srcValues[srcValues.length - 1].id); }, [srcValues.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const sample = srcValues.find((v) => v.id === valueId)?.value;
  const rowIds = useMemo(() => {
    const rows = asRecord(sample).counters;
    return Array.isArray(rows) ? rows.map((r) => String(asRecord(r).id)) : [];
  }, [sample]);
  if (!c) return <div className="small muted" data-testid="dat-mapping">No projection reads or writes this data node.</div>;
  const preview = async () => {
    try {
      setPv(await post(`/workflows/${wf}/preview`, { consumer: c.consumer, requiredIds: selIds, revision: d.revision, ...(valueId ? { valueId } : {}) }));
    } catch (e) {
      onMsg({ text: errText(e), error: true });
    }
  };
  const commit = async () => {
    try {
      const r = await post<{ definition: NativeDef; created: boolean; binding: { to: { release: string } } }>(`/workflows/${wf}/bindings`, { consumer: c.consumer, requiredIds: selIds, revision: d.revision });
      await onCommitted(r.definition.revision, `Commit binding: ${c.consumer} → ${selIds.join(", ")} · revision ${r.definition.revision} bound to ${r.binding.to.release}${r.created ? "" : " (existing revision)"}`);
    } catch (e) {
      onMsg({ text: errText(e), error: true });
    }
  };
  const all = [...selIds, ...rowIds.filter((x) => !selIds.includes(x))];
  const changed = JSON.stringify(selIds) !== JSON.stringify(c.requiredIds);
  return (
    <div data-testid="dat-mapping">
      {consumers.length > 1 && <select value={ci} onChange={(e) => setCi(Number(e.target.value))}>{consumers.map((x, i) => <option key={x.consumer} value={i}>{x.consumer}</option>)}</select>}
      <div className="small">Consumer <code data-testid="dat-consumer">{c.consumer}</code> receives <code>{c.data}</code> ({c.type}) from <code>{c.source}</code> through the trusted <code>{c.handler}</code>.</div>
      <div className="small">Fields copied: {c.include.map((f) => <code key={f}>{f} </code>)} · item fields {(c.itemFields ?? []).join(", ")} · restricted fields are never selectable:{" "}
        {c.fields.filter((f) => f.visibility !== "public").map((f) => <span key={f.id} className="dat-tag restricted">🔒 {f.id}</span>)}</div>
      <label className="small">Sample value
        <select value={valueId} onChange={(e) => setValueId(e.target.value)} data-testid="dat-map-sample">
          <option value="">the first fixture's input</option>
          {srcValues.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version} · {v.origin}</option>)}
        </select>
      </label>
      <div className="small"><b>Selected counter ids</b> (in selection order; the projection copies them in this order):</div>
      <div className="dat-select" data-testid="dat-map-ids">
        {all.map((id) => {
          const on = selIds.includes(id);
          const i = selIds.indexOf(id);
          return (
            <div key={id} className="dat-row">
              <label className="wf-inline small"><input type="checkbox" checked={on} onChange={() => setSelIds(on ? selIds.filter((x) => x !== id) : [...selIds, id])} data-testid="dat-map-id" data-id={id} /> <code>{id}</code>{!rowIds.includes(id) && <span className="muted"> (absent from the sample)</span>}</label>
              {on && i > 0 && <button className="btn small" onClick={() => { const s = [...selIds]; [s[i - 1], s[i]] = [s[i], s[i - 1]]; setSelIds(s); }} title="Move up">↑</button>}
              <label className="small" title="Show this row on the canvas (layout only; no port is added)"><input type="checkbox" checked={pinned.includes(id)} onChange={() => setPinned(pinned.includes(id) ? pinned.filter((x) => x !== id) : [...pinned, id])} data-testid="dat-pin" data-id={id} /> pin</label>
            </div>
          );
        })}
      </div>
      <div className="agentsys-row-buttons">
        <button className="btn small" onClick={() => void preview()} data-testid="dat-preview">Preview binding</button>
        <button className="btn primary small" disabled={!changed} onClick={() => void commit()} data-testid="dat-commit"
          title={changed ? "Save a new workflow revision bound to the reviewed release that projects exactly this selection" : "The selection is the current binding"}>Commit binding</button>
        {changed && <button className="btn small" onClick={() => setSelIds(c.requiredIds)}>Reset</button>}
      </div>
      {pv && (
        <div data-testid="dat-preview-result">
          <div className={`small ${pv.ok ? "" : "error-text"}`}>{pv.ok ? `projected: ${pv.fieldCount} fields · ${pv.itemCount} rows · units ${pv.units.join(", ")}` : "the projection rejects this value (no model call would happen):"}</div>
          {pv.diagnostics.map((p, i) => <div key={i} className="small error-text" data-testid="dat-preview-diag"><code>{p.path}</code> {p.code}: {p.message}</div>)}
          {pv.ok && <pre className="wf-output" data-testid="dat-preview-value">{j(pv.value)}</pre>}
        </div>
      )}
    </div>
  );
}

function HistoryView({ did, runs, run, setRun, viewer, version }: { did: string; runs: RunRow[]; run: string | null; setRun: (r: string) => void; viewer: Viewer; version: number }) {
  const [other, setOther] = useState<string>("");
  const [cmp, setCmp] = useState<Compare | null>(null);
  const [rows, setRows] = useState<Record<string, DataVersion | null>>({});
  useEffect(() => {
    let alive = true;
    void Promise.all(runs.slice(0, 20).map((r) => get<RunData>(`/workflows/runs/${r.id}/data?as=${viewer}`).then((x) => [r.id, x.versions.find((v) => v.data === did && v.current) ?? null] as const).catch(() => [r.id, null] as const)))
      .then((xs) => { if (alive) setRows(Object.fromEntries(xs)); });
    return () => { alive = false; };
  }, [runs, did, viewer, version]);
  const compare = async () => {
    if (!run || !other) return;
    setCmp(await get<Compare>(`/workflows/runs/${other}/compare/${run}?as=${viewer}`));
  };
  return (
    <div data-testid="dat-history">
      <table className="wf-table">
        <thead><tr><th>run</th><th>rev</th><th>release</th><th>status</th><th>sha256</th></tr></thead>
        <tbody>
          {runs.slice(0, 20).map((r) => (
            <tr key={r.id} className={r.id === run ? "k-exit" : ""} onClick={() => setRun(r.id)} style={{ cursor: "pointer" }} data-testid="dat-history-row">
              <td>{r.id.slice(0, 8)} <span className="muted">{r.fixture}</span></td><td>{r.revision}</td><td>{r.release}</td><td>{r.status}</td>
              <td><code>{rows[r.id]?.sha256.slice(0, 10) ?? "—"}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="agentsys-row-buttons small">
        Compare <select value={other} onChange={(e) => setOther(e.target.value)} data-testid="dat-compare-with">
          <option value="">(a run)</option>
          {runs.filter((r) => r.id !== run).map((r) => <option key={r.id} value={r.id}>{r.id.slice(0, 8)} r{r.revision} {r.fixture}</option>)}
        </select> with the selected run
        <button className="btn small" disabled={!other || !run} onClick={() => void compare()} data-testid="dat-compare">Compare</button>
      </div>
      {cmp && <CompareView cmp={cmp} />}
    </div>
  );
}

function CompareView({ cmp }: { cmp: Compare }) {
  return (
    <div className="small" data-testid="dat-compare-result">
      {cmp.pins.length > 0 && <div>Changed pins: {cmp.pins.map((p) => <span key={p.pin}><code>{p.pin}</code> {String(p.a)} → {String(p.b)}; </span>)}</div>}
      {cmp.bindings.map((b) => (
        <div key={b.consumer} data-testid="dat-compare-binding">Changed projection <code>{b.consumer}</code>: {b.changes.map((c) => <span key={c.path}><code>{c.path}</code> {JSON.stringify(c.a)} → {JSON.stringify(c.b)} </span>)}</div>
      ))}
      <div data-testid="dat-first-difference">First differing value: {cmp.firstDifference
        ? <><code>{cmp.firstDifference.data}.{cmp.firstDifference.path}</code> {cmp.firstDifference.change}{cmp.firstDifference.b !== undefined ? ` (${JSON.stringify(cmp.firstDifference.b)})` : ""}</>
        : "none"}</div>
      <ul>{cmp.data.map((x) => <li key={x.data}><code>{x.data}</code> {x.same ? "same" : (x.changes ?? []).map((c) => `${c.path || "(value)"} ${c.change}`).join("; ")}</li>)}</ul>
      {cmp.agentInputs.map((a) => <div key={a.node}>Agent input of <code>{a.node}</code>: {a.same ? "identical bytes" : "differs"}</div>)}
    </div>
  );
}

function LineageView({ d, did, runData, viewer }: { d: NativeDef; did: string; runData: RunData | null; viewer: Viewer }) {
  const producer = Object.entries(d.nodes).flatMap(([nid, n]) => Object.entries(n.out ?? {}).filter(([, x]) => x === did).map(([p]) => `${nid}.${p}`));
  const consumers = Object.entries(d.nodes).flatMap(([nid, n]) => Object.entries(n.in ?? {}).filter(([, x]) => x === did).map(([p]) => `${nid}.${p}`));
  const vs = runData?.versions.filter((v) => v.data === did) ?? [];
  return (
    <div className="small" data-testid="dat-lineage">
      <div>Producer: {d.data[did].input ? <code>run input {d.data[did].input}</code> : producer.map((p) => <code key={p}>{p} </code>)}</div>
      <div>Consumers: {consumers.length ? consumers.map((p) => <code key={p}>{p} </code>) : "none (a terminal value)"}</div>
      {runData && <div className="muted">In run {runData.run.slice(0, 8)} (revision {String(runData.identity?.revision)}, {runData.release?.release}) as {viewer}:</div>}
      {vs.map((v) => (
        <div key={v.id} className="wf-fieldset" data-testid="dat-lineage-version">
          <div>version <code>{v.id.slice(0, 8)}</code> · {v.source} · origin <b>{v.origin}</b>{v.valueRef ? ` · from stored value ${v.valueRef.slice(0, 8)}` : ""}</div>
          <div>produced by {v.producer.node ? <code>{v.producer.node}.{v.producer.port} ({v.producer.opId})</code> : v.producer.input ? <code>input {v.producer.input}</code> : "literal"}</div>
          <div>used by {v.consumers.length ? v.consumers.map((c) => <code key={c.opId + c.port}>{c.node}.{c.port} </code>) : "—"}</div>
          <div>sha256 <code>{v.sha256}</code></div>
        </div>
      ))}
    </div>
  );
}

// --------------------------------------------------------------------------- runs
function NativeRuns({ wf, d, fixtures, runs, run, setRun, start, viewer, version }: {
  wf: string; d: NativeDef; fixtures: Fixture[]; runs: RunRow[]; run: string | null; setRun: (r: string) => void;
  start: (fixture: string, value?: string) => Promise<void>; viewer: Viewer; version: number;
}) {
  const [values, setValues] = useState<StoredValue[]>([]);
  const [value, setValue] = useState("");
  const [data, setData] = useState<RunData | null>(null);
  const [detail, setDetail] = useState<{ status: string; output: Record<string, unknown> | null; errorCode: string | null; inputs: Record<string, unknown> } | null>(null);
  useEffect(() => { void get<{ values: StoredValue[] }>(`/workflows/${wf}/values?as=${viewer}`).then((v) => setValues(v.values)).catch(() => undefined); }, [wf, viewer, version]);
  useEffect(() => {
    if (!run) return;
    void get<RunData>(`/workflows/runs/${run}/data?as=${viewer}`).then(setData).catch(() => setData(null));
    void get<typeof detail>(`/workflows/runs/${run}?as=${viewer}`).then(setDetail).catch(() => setDetail(null));
  }, [run, viewer, version]);
  return (
    <div className="wf-runs" data-testid="wf-runs">
      <div className="wf-start">
        <span className="small"><b>Seeded fixtures</b> (scripted model, synthetic data, revision {d.revision}, {d.registry}):</span>
        {fixtures.map((f) => <button key={f.name} className="btn small wf-fixture-btn" onClick={() => void start(f.name, value || undefined)} title={f.title} data-testid="wf-start-fixture" data-fixture={f.name}>▶ {f.name}</button>)}
        <span className="wf-sep" />
        <label className="small">profile from{" "}
          <select value={value} onChange={(e) => setValue(e.target.value)} data-testid="dat-run-value">
            <option value="">the fixture's input</option>
            {values.filter((v) => v.name === "profile").map((v) => <option key={v.id} value={v.id}>stored v{v.version} · {v.origin}</option>)}
          </select>
        </label>
      </div>
      <div className="wf-runs-body">
        <div className="wf-run-list">
          {runs.length === 0 && <div className="muted small">No run yet.</div>}
          {runs.map((r) => (
            <div key={r.id} className={`list-item wf-run-item ${r.id === run ? "selected" : ""}`} role="button" tabIndex={0} onClick={() => setRun(r.id)} data-testid="wf-run-item">
              <span className={`wf-status s-${r.status}`}>{r.status}</span>
              <span className="small wf-mode fixture">FIXTURE · {r.fixture} · r{r.revision} · {r.release}</span>
              <span className="muted small">{new Date(r.created).toLocaleString()}</span>
            </div>
          ))}
        </div>
        {data && detail && (
          <div className="wf-run" data-testid="dat-run">
            <div className="wf-run-head">
              <span className="wf-badge fixture">FIXTURE · synthetic data</span>
              <span className={`wf-status s-${detail.status}`} data-testid="dat-run-status">{detail.status}</span>
              {detail.errorCode && <code className="error-text">{detail.errorCode}</code>}
              <span className="small">workflow <code>{String(data.identity?.workflow)}</code> r{String(data.identity?.revision)} · schema {String(data.identity?.schemaVersion)} · {data.release?.release} · product {String(data.identity?.product)}</span>
            </div>
            {detail.output && <pre className="wf-output" data-testid="dat-run-output">{j(detail.output)}</pre>}
            <h4 className="wf-h">Bindings</h4>
            <table className="wf-table"><tbody>{Object.entries(data.bindings ?? {}).map(([k, b]) => <tr key={k}><td><code>{k}</code></td><td>{b.producer}</td><td>{b.projection ? `requiredIds ${JSON.stringify(b.projection.requiredIds)}` : ""}</td></tr>)}</tbody></table>
            <h4 className="wf-h">Data versions (as {viewer})</h4>
            <table className="wf-table" data-testid="dat-run-versions">
              <thead><tr><th>data</th><th>type</th><th>origin</th><th>producer</th><th>value</th></tr></thead>
              <tbody>{data.versions.map((v) => (
                <tr key={v.id}><td><code>{v.data}</code></td><td>{v.type}</td><td>{v.origin}</td>
                  <td>{v.producer.node ? `${v.producer.node}.${v.producer.port}` : v.producer.input ? `input ${v.producer.input}` : "literal"}</td>
                  <td className="wf-decision"><pre>{JSON.stringify(v.value)}</pre></td></tr>
              ))}</tbody>
            </table>
            <h4 className="wf-h">Agent invocations</h4>
            {data.invocations.length === 0 && <div className="muted small wf-world" data-testid="dat-no-invocation">No model call.</div>}
            {data.invocations.map((i) => (
              <div key={i.id} className="wf-world small" data-testid="dat-invocation">
                <div><code>{i.node}</code> · {i.role} · {i.skill} · {i.outcome} · input sha256 <code>{i.inputSha256}</code></div>
                <pre className="wf-output">{j(i.input)}</pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
