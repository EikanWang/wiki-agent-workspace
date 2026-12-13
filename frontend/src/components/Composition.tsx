/* Workflow composition on the canvas (docs/WORKFLOWS.md "Composition"; backend/app/workflows/agents.py): the ports of a
   workflowAgent call node come from its pinned child's interface; a call shows its hierarchy and opens its child
   read-only (a breadcrumb leads back up); a Task or Agent switches to a workflow and a call to another revision
   (preview on the head, route repair, commit or keep as draft); top-level nodes are extracted as an Agent; and a run
   shows its invocation tree, whose invocations open their own run data.

   Nothing here changes the working copy: every change is previewed and committed by the server as a new revision (or
   kept as the draft), and the editor then reloads it. */
import { useEffect, useMemo, useState } from "react";
import type React from "react";
import { ApiError, get, post } from "../api";
import type { DataRec, NativeDef, NLayout, NNode, NRegistry, Route } from "./DataEditor";
import { GraphPreview, type Editor } from "./NativeCanvas";
import "./Composition.css";

// --------------------------------------------------------------------------- child definitions and their interface
export interface WfRef { id: string; revision: number }
export type CallNode = NNode & { workflow?: WfRef };
interface Port { name: string; type?: string; required?: boolean }
export interface Face { ins: Port[]; outs: Port[]; outcomes: string[] }
interface Child { definition: NativeDef; layout: NLayout | null }
interface Diag { severity?: string; code?: string; path?: string; message: string; repair?: string; lost?: string[]; returns?: string[]; missing?: string[]; [k: string]: unknown }
type Committed = (revision: number, text: string) => Promise<void>;

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
export const refOf = (n: NNode | undefined | null): WfRef | null => {
  const w = (n as CallNode | undefined | null)?.workflow;
  return isObj(w) && typeof w.id === "string" && Number.isInteger(w.revision) ? { id: w.id, revision: w.revision } : null;
};
export const refText = (r: WfRef | null | undefined) => (r ? `${r.id}@${r.revision}` : "?");
export const callLabel = (n: NNode) => `Workflow Agent · ${refText(refOf(n))}`;
const errText = (e: unknown) => (e instanceof ApiError ? `${e.code}: ${e.message}` : e instanceof Error ? e.message : String(e));
const cap = (s: string) => encodeURIComponent(s);

function walk(nodes: Record<string, NNode> | undefined, loop = "", out: { path: string; id: string; node: NNode; loop: string }[] = []) {
  for (const [id, node] of Object.entries(nodes ?? {})) {
    if (!isObj(node)) continue;
    const path = loop ? `${loop}/${id}` : id;
    out.push({ path, id, node, loop });
    if (node.kind === "loop") walk(node.nodes, path, out);
  }
  return out;
}
function nodeAt(def: { nodes?: Record<string, NNode> }, path: string): NNode | undefined {
  let ns = def.nodes, n: NNode | undefined;
  for (const s of path.split("/")) { n = ns && Object.prototype.hasOwnProperty.call(ns, s) ? ns[s] : undefined; ns = n?.nodes; }
  return n;
}
const callSites = (def: { nodes?: Record<string, NNode> }) => walk(def.nodes).filter((e) => e.node.kind === "workflowAgent").map((e) => ({ path: e.path, ref: refOf(e.node) }));
/** Every data record by id, outer ones first (ids are unique across scopes). */
function allData(def: { data?: Record<string, DataRec>; nodes?: Record<string, NNode> }): Record<string, DataRec & { scope: string }> {
  const out: Record<string, DataRec & { scope: string }> = {};
  for (const [k, r] of Object.entries(def.data ?? {})) if (isObj(r)) out[k] = { ...r, scope: "" };
  for (const e of walk(def.nodes)) if (e.node.kind === "loop") for (const [k, r] of Object.entries(e.node.data ?? {})) if (isObj(r) && !out[k]) out[k] = { ...r, scope: e.path };
  return out;
}
/** A schema-4 definition's public interface (grammar.interface_of): its run inputs, the out ports of its one End and
    its returns; null without exactly one End. */
export function faceOf(d: { data?: Record<string, DataRec>; nodes?: Record<string, NNode>; returns?: string[] }): Face | null {
  const ends = Object.values(d.nodes ?? {}).filter((n) => isObj(n) && n.kind === "end");
  if (ends.length !== 1) return null;
  const recs = allData(d);
  return {
    ins: Object.values(d.data ?? {}).filter((r) => isObj(r) && typeof r.input === "string").map((r) => ({ name: r.input as string, type: r.type, required: true })),
    outs: Object.entries(isObj(ends[0].out) ? ends[0].out : {}).map(([name, did]) => ({ name, type: recs[did]?.type, required: true })),
    outcomes: (d.returns ?? []).filter((x) => typeof x === "string"),
  };
}

// a child revision never changes (id@revision is immutable), so each one is read once per page
const children = new Map<string, Promise<Child>>();
const faces = new Map<string, Face | null>();
const registries = new Map<string, Promise<NRegistry>>();
const listeners = new Set<() => void>();
export function loadChild(r: WfRef): Promise<Child> {
  const k = refText(r);
  let p = children.get(k);
  if (!p) {
    p = get<{ definition: NativeDef | null; layout: NLayout | null }>(`/workflows/${cap(r.id)}?revision=${r.revision}`).then((x) => {
      if (!x.definition || x.definition.revision !== r.revision) throw new Error(`${k} is not stored on this host`);
      return { definition: x.definition, layout: x.layout ?? null };
    });
    children.set(k, p);
    void p.then((c) => { faces.set(k, faceOf(c.definition)); }, () => { children.delete(k); faces.set(k, null); })
      .finally(() => listeners.forEach((f) => f()));
  }
  return p;
}
function loadRegistry(release: string): Promise<NRegistry> {
  let p = registries.get(release);
  if (!p) {
    p = get<NRegistry>(`/workflows/registry?release=${cap(release)}`);
    registries.set(release, p);
    p.catch(() => registries.delete(release));
  }
  return p;
}
/** The interface of a call node's pinned child, once it was read (undefined before; the node then shows its bound ports). */
export function callPorts(n: NNode): Face | undefined {
  const r = refOf(n);
  return r ? faces.get(refText(r)) ?? undefined : undefined;
}
/** Reads the children `def` calls; the returned number changes each time an interface arrives (a geometry dependency). */
export function useCallInterfaces(def: { nodes?: Record<string, NNode> } | null): number {
  const [tick, setTick] = useState(0);
  const key = def ? [...new Set(callSites(def).map((s) => s.ref).filter((r): r is WfRef => !!r && !faces.has(refText(r))).map((r) => JSON.stringify([r.id, r.revision])))].join("\n") : "";
  useEffect(() => {
    const f = () => setTick((t) => t + 1);
    listeners.add(f);
    return () => { listeners.delete(f); };
  }, []);
  useEffect(() => {
    for (const line of key ? key.split("\n") : []) { const [id, revision] = JSON.parse(line) as [string, number]; void loadChild({ id, revision }).catch(() => undefined); }
  }, [key]);
  return tick;
}

// --------------------------------------------------------------------------- the hierarchy of a call
interface Tree { ref: WfRef; site?: string; calls: Tree[]; error?: string; cycle?: boolean }
async function hierarchyOf(ref: WfRef, site?: string, seen: string[] = []): Promise<Tree> {
  const k = refText(ref);
  if (seen.includes(k) || seen.length >= 8) return { ref, site, calls: [], cycle: true };
  try {
    const c = await loadChild(ref);
    const calls = await Promise.all(callSites(c.definition).filter((s) => s.ref).map((s) => hierarchyOf(s.ref!, s.path, [...seen, k])));
    return { ref, site, calls };
  } catch (e) {
    return { ref, site, calls: [], error: errText(e) };
  }
}
const depthOf = (t: Tree): number => 1 + Math.max(0, ...t.calls.map(depthOf));
function useHierarchy(ref: WfRef | null): Tree | null {
  const [t, setT] = useState<{ key: string; tree: Tree } | null>(null);
  const key = ref ? refText(ref) : "";
  useEffect(() => {
    if (!ref) return;
    let live = true;
    void hierarchyOf(ref).then((tree) => { if (live) setT({ key, tree }); });
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return t && t.key === key ? t.tree : null;
}
function HierarchyList({ t, depth, onOpen }: { t: Tree; depth: number; onOpen?: (path: { site: string; ref: WfRef }[]) => void }) {
  const row = (x: Tree, d: number, trail: { site: string; ref: WfRef }[]): React.ReactNode => (
    <li key={`${x.site ?? ""}|${refText(x.ref)}`} data-testid="cmp-hier-node" data-workflow={x.ref.id} data-revision={x.ref.revision} data-depth={d} data-site={x.site ?? ""}>
      {x.calls.length > 0 ? (
        <details open>
          <summary><HierLine x={x} trail={trail} onOpen={onOpen} /></summary>
          <ul className="cmp-tree">{x.calls.map((c) => row(c, d + 1, [...trail, { site: c.site ?? "", ref: c.ref }]))}</ul>
        </details>
      ) : <HierLine x={x} trail={trail} onOpen={onOpen} />}
    </li>
  );
  return <ul className="cmp-tree root">{row(t, depth, [])}</ul>;
}
function HierLine({ x, trail, onOpen }: { x: Tree; trail: { site: string; ref: WfRef }[]; onOpen?: (path: { site: string; ref: WfRef }[]) => void }) {
  return (
    <span className="cmp-hier-line">
      {x.site && <code className="muted">{x.site} → </code>}<span>⧉ <code>{refText(x.ref)}</code></span>
      {x.cycle && <span className="error-text"> (a call cycle or more than 8 levels)</span>}
      {x.error && <span className="error-text"> — {x.error}</span>}
      {onOpen && trail.length > 0 && <button className="link-btn" onClick={(e) => { e.preventDefault(); onOpen(trail); }} data-testid="cmp-hier-open">open</button>}
    </span>
  );
}

// --------------------------------------------------------------------------- the inspector of a call node
export function CallInspector({ ed, path, ro, onCommitted }: { ed: Editor; path: string; ro: boolean; onCommitted: Committed }) {
  const n = nodeAt(ed.def, path), ref = refOf(n);
  const tree = useHierarchy(ref);
  const [open, setOpen] = useState<{ site: string; ref: WfRef }[] | null>(null);
  const [change, setChange] = useState(false);
  useCallInterfaces(ed.def);
  const face = ref ? faces.get(refText(ref)) : undefined;
  return (
    <div className="cmp-call" data-testid="cmp-call" data-workflow={ref?.id ?? ""} data-revision={ref?.revision ?? ""}>
      <div className="small">Calls the child workflow <code data-testid="cmp-call-ref">{refText(ref)}</code>, pinned to that exact revision. The call has no handler and loads no Skill: the leaves of the child do.</div>
      {!ref && <div className="small error-text">This call names no child workflow (<code>workflow: {"{id, revision}"}</code>).</div>}
      {face === null && <div className="small error-text" data-testid="cmp-call-unavailable">{refText(ref)} could not be read here, or it has no callable interface (exactly one End).</div>}
      {face && (
        <table className="lib-kv cmp-face" data-testid="cmp-call-interface">
          <tbody>
            <tr><th>inputs</th><td>{face.ins.map((p) => `${p.name} (${p.type ?? "?"})`).join(", ") || "none"}</td></tr>
            <tr><th>outputs</th><td>{face.outs.map((p) => `${p.name} (${p.type ?? "?"})`).join(", ") || "none"}</td></tr>
            <tr><th>returns</th><td>{face.outcomes.join(", ") || "none"}</td></tr>
          </tbody>
        </table>
      )}
      <details className="cmp-hierarchy" open data-testid="cmp-hierarchy" data-depth={tree ? depthOf(tree) : ""}>
        <summary className="small">Hierarchy{tree ? ` — ${depthOf(tree)} level${depthOf(tree) > 1 ? "s" : ""} below ${path}` : ""}</summary>
        {tree ? <HierarchyList t={tree} depth={2} onOpen={(trail) => ref && setOpen([{ site: path, ref }, ...trail])} /> : <div className="small muted">Loading…</div>}
      </details>
      <span className="ncv-line">
        <button className="btn" disabled={!ref} onClick={() => ref && setOpen([{ site: path, ref }])} data-testid="cmp-open-child" title="Show the pinned child revision, read-only">Open child</button>
        <button className={`btn${change ? " toggle on" : ""}`} disabled={!ref} aria-pressed={change} onClick={() => setChange((c) => !c)} data-testid="cmp-change-revision"
          title="Preview binding this call to another revision (or another workflow), then commit it as a new revision">Change revision…</button>
      </span>
      {change && ref && <SwitchPanel ed={ed} path={path} ro={ro} initial={ref} onCommitted={onCommitted} onClose={() => setChange(false)} />}
      {open && <ChildView root={ed.id} trail={open} onClose={() => setOpen(null)} onChange={() => { setOpen(null); setChange(true); }} />}
    </div>
  );
}

// --------------------------------------------------------------------------- an opened child (read-only)
function ChildView({ root, trail: trail0, onClose, onChange }: { root: string; trail: { site: string; ref: WfRef }[]; onClose: () => void; onChange: () => void }) {
  const [trail, setTrail] = useState(trail0);
  const [sel, setSel] = useState<string | null>(null);
  const [st, setSt] = useState<{ key: string; child?: Child; reg?: NRegistry; error?: string } | null>(null);
  const cur = trail[trail.length - 1], key = trail.map((t) => `${t.site}>${refText(t.ref)}`).join("|");
  useEffect(() => {
    let live = true;
    loadChild(cur.ref).then(async (child) => {
      const reg = await loadRegistry(child.definition.registry);
      if (live) setSt({ key, child, reg });
    }).catch((e) => { if (live) setSt({ key, error: errText(e) }); });
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const ok = st && st.key === key ? st : null;
  const def = ok?.child?.definition;
  const up = (i: number, select?: string) => { if (i <= 0) { onClose(); return; } setTrail(trail.slice(0, i)); setSel(select ?? null); };
  const node = def && sel ? nodeAt(def, sel) : undefined;
  const calls = def ? callSites(def) : [];
  const openCall = (path: string) => { const r = def ? refOf(nodeAt(def, path)) : null; if (r) { setTrail([...trail, { site: path, ref: r }]); setSel(null); } };
  return (
    <div className="modal-backdrop" onClick={onClose}>
      {/* the keys stay here: the editor's shortcuts (undo, delete) act on the caller's graph */}
      <div className="modal wide cmp-child" role="dialog" aria-modal="true" aria-label={`Child workflow ${refText(cur.ref)}, read-only`} onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Escape") onClose(); }}
        data-testid="cmp-child-view" data-workflow={cur.ref.id} data-revision={cur.ref.revision} data-level={trail.length}>
        <div className="modal-head">
          <nav className="cmp-crumbs" aria-label="Call path" data-testid="cmp-breadcrumb">
            <button className="link-btn" onClick={() => up(0)} data-testid="cmp-crumb-root" title={`Back to ${root}`}>{root}</button>
            {trail.map((t, i) => (
              <span key={i}>
                <span className="muted"> › </span>
                <button className="link-btn" onClick={() => up(i, t.site)} data-testid="cmp-crumb-site" data-level={i} data-site={t.site} title={`The call ${t.site} in ${i ? refText(trail[i - 1].ref) : root}`}>{t.site}</button>
                <span className="muted"> › </span>
                {i === trail.length - 1
                  ? <b aria-current="page" data-testid="cmp-crumb-current">{refText(t.ref)}</b>
                  : <button className="link-btn" onClick={() => up(i + 1)} data-testid="cmp-crumb-workflow" data-level={i + 1}>{refText(t.ref)}</button>}
              </span>
            ))}
          </nav>
          <button className="icon-btn" aria-label="Close the child view" onClick={onClose} autoFocus data-testid="cmp-child-close">×</button>
        </div>
        <div className="small muted">Revision {cur.ref.revision} of <code>{cur.ref.id}</code>, read-only: the caller pins it, so a later revision of {cur.ref.id} changes nothing here until a call is switched to it.</div>
        {ok?.error && <div className="error-text small" role="alert" data-testid="cmp-child-error">{ok.error}</div>}
        {!ok && <div className="small muted">Loading…</div>}
        {def && ok?.reg && <>
          <div className="small" data-testid="cmp-child-face">{(() => { const f = faceOf(def); return f ? `inputs ${f.ins.map((p) => p.name).join(", ") || "none"} · outputs ${f.outs.map((p) => p.name).join(", ") || "none"} · returns ${f.outcomes.join(", ") || "none"}` : "no callable interface (exactly one End)"; })()}</div>
          <GraphPreview def={def} reg={ok.reg} layout={ok.child?.layout ?? null} sel={sel} onSel={(k) => setSel(k && !k.startsWith("data:") ? k : null)} />
          {node && (
            <div className="small cmp-child-node" data-testid="cmp-child-node" data-node={sel ?? ""} data-kind={node.kind}>
              <b>{sel}</b> · {node.kind === "workflowAgent" ? callLabel(node) : node.kind}{node.handler ? ` · ${node.handler}` : ""}{node.role ? ` · role ${node.role}` : ""}{node.skill ? ` · Skill ${node.skill}` : ""}
              {Object.keys(node.next ?? {}).length > 0 && <> · routes {Object.entries(node.next ?? {}).map(([o, r]) => `${o} → ${routeText(r)}`).join(", ")}</>}
              {node.kind === "workflowAgent" && <> <button className="btn small" onClick={() => sel && openCall(sel)} data-testid="cmp-child-open">Open {refText(refOf(node))}</button></>}
            </div>
          )}
          {calls.length > 0 && (
            <div className="small" data-testid="cmp-child-calls">Calls in {refText(cur.ref)}:{" "}
              {calls.map((c) => <button key={c.path} className="btn small" disabled={!c.ref} onClick={() => openCall(c.path)} data-testid="cmp-child-call" data-node={c.path}>⧉ {c.path} → {refText(c.ref)}</button>)}
            </div>
          )}
        </>}
        <span className="ncv-line">
          {trail.length === 1 && <button className="btn" onClick={onChange} data-testid="cmp-child-change" title={`Switch ${trail[0].site} of ${root} to another revision`}>Change revision of {trail[0].site}…</button>}
          {trail.length > 1 && <span className="small muted">To change a call of {refText(cur.ref)}, open {cur.ref.id} itself: this view only reads the revision {root} pins.</span>}
          <button className="btn" onClick={() => up(trail.length - 1)} data-testid="cmp-child-up">{trail.length > 1 ? `Back to ${refText(trail[trail.length - 2].ref)}` : `Back to ${root}`}</button>
        </span>
      </div>
    </div>
  );
}
const routeText = (r: Route | undefined) => (typeof r === "string" ? r : isObj(r) ? (r.node ? r.node : r.repeat ? `repeat ${r.repeat}` : r.exit ? `exit ${r.exit}` : "—") : "—");

// --------------------------------------------------------------------------- switch an implementation (preview, repair, commit)
interface Contract { implementation: string; handler?: string; workflow?: WfRef; inputs: Record<string, string>; outputs: Record<string, string>; outcomes: string[] }
interface Versions {
  from: WfRef; to: WfRef; nodes: { node: string; change: string }[]; dependencies: { from: string[]; to: string[] }; grants: { from: string[]; to: string[] };
  interface: Record<string, { from: unknown; to: unknown; changed: boolean }>;
}
interface Preview {
  workflow: string; head: number; site: string[]; node: CallNode; data: Record<string, DataRec>; before: Contract; after: Contract;
  kept: { in: string[]; out: string[]; next: string[] }; orphaned: string[]; hierarchy: unknown; versions: Versions | null;
  grants: { from: string[]; to: string[] }; otherSites: string[]; diagnostics: Diag[]; unchanged: boolean; runnable: boolean; token: string;
}
interface Repair { in?: Record<string, string>; out?: Record<string, string>; next?: Record<string, Route>; data?: Record<string, DataRec> }
interface LibItem { id: string; revisions?: (string | number)[]; draft?: boolean; status?: string }
const NEW = "+new";

/** The editor may switch a site only on the head revision it shows, with nothing unpublished. */
function blocker(ed: Editor, ro: boolean): string | null {
  if (!ed.saved) return "This workflow was never published: publish a revision first.";
  if (ed.readOnly || ed.saved.revision !== ed.head) return ed.readOnly ?? `Open revision ${ed.head}: a change is previewed on the head.`;
  if (ed.edited) return ed.draft ? "The graph has a draft: publish or discard it first (the change is previewed on the head revision)." : "The graph has unpublished edits: publish or discard them first.";
  if (ro) return "The graph is read-only here.";
  if (ed.def.schemaVersion !== 4) return "A call of a child workflow is a schema 4 node: migrate the graph first.";
  return null;
}
function Diags({ list, test = "cmp-diag" }: { list: Diag[]; test?: string }) {
  if (!list.length) return <div className="small" data-testid={`${test}-none`}>No diagnostics.</div>;
  return (
    <ul className="lib-diags">
      {list.map((d, i) => (
        <li key={i} className="lib-diag small" data-testid={test} data-code={d.code ?? ""} data-missing={(d.missing ?? []).join(",")}>
          <code>{d.code}</code> {d.path ? <code className="muted">{d.path}</code> : null} {d.message}{d.repair ? ` — ${d.repair}` : ""}
          {d.lost && <div className="muted">lost outcomes: {d.lost.join(", ") || "none"} · the child returns: {(d.returns ?? []).join(", ")}</div>}
          {d.missing && <div data-testid="cmp-missing">missing from the selection: {d.missing.map((m) => <code key={m}>{m} </code>)}</div>}
        </li>
      ))}
    </ul>
  );
}
const fmt = (m: Record<string, string> | undefined) => Object.entries(m ?? {}).map(([k, t]) => `${k} (${t})`).join(", ") || "none";
function ContractTable({ pv }: { pv: Preview }) {
  const side = (c: Contract) => (c.implementation === "workflow" ? `workflow ${refText(c.workflow)}` : `${c.implementation}${c.handler ? ` ${c.handler}` : ""}`);
  return (
    <table className="lib-table cmp-contract" data-testid="cmp-contract">
      <thead><tr><th></th><th>before</th><th>after</th></tr></thead>
      <tbody>
        <tr><th>implementation</th><td data-testid="cmp-before">{side(pv.before)}</td><td data-testid="cmp-after">{side(pv.after)}</td></tr>
        <tr><th>inputs</th><td>{fmt(pv.before.inputs)}</td><td>{fmt(pv.after.inputs)}</td></tr>
        <tr><th>outputs</th><td>{fmt(pv.before.outputs)}</td><td>{fmt(pv.after.outputs)}</td></tr>
        <tr><th>outcomes</th><td>{(pv.before.outcomes ?? []).join(", ") || "none"}</td><td>{(pv.after.outcomes ?? []).join(", ") || "none"}</td></tr>
      </tbody>
    </table>
  );
}

function SwitchPanel({ ed, path, ro, initial, onCommitted, onClose }: { ed: Editor; path: string; ro: boolean; initial?: WfRef; onCommitted: Committed; onClose: () => void }) {
  const [items, setItems] = useState<LibItem[] | null>(null);
  const [wf, setWf] = useState(initial?.id ?? "");
  const [rev, setRev] = useState<number | null>(initial?.revision ?? null);
  const [pv, setPv] = useState<{ preview: Preview; repair: Repair | null } | null>(null);
  const [rep, setRep] = useState<{ in: Record<string, string>; out: Record<string, string>; next: Record<string, string> }>({ in: {}, out: {}, next: {} });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    get<{ items: LibItem[] }>("/library?kind=workflow").then((r) => { if (live) setItems(r.items.filter((i) => i.id !== ed.id)); }).catch((e) => { if (live) { setItems([]); setErr(`The workflows could not be listed — ${errText(e)}`); } });
    return () => { live = false; };
  }, [ed.id]);
  const revs = (items?.find((i) => i.id === wf)?.revisions ?? []).map(Number).filter((r) => Number.isInteger(r) && r > 0).sort((a, b) => b - a);
  const revision = rev != null && revs.includes(rev) ? rev : revs[0] ?? null;
  const why = blocker(ed, ro);
  const site = path.split("/"), loop = site.length > 1 ? site.slice(0, -1).join("/") : "";
  const recs = useMemo(() => Object.entries(allData(ed.def)), [ed.def]);
  const peers = Object.entries((loop ? nodeAt(ed.def, loop)?.nodes : ed.def.nodes) ?? {}).filter(([k]) => k !== site[site.length - 1]);
  const exits = loop ? [...new Set([...Object.keys(nodeAt(ed.def, loop)?.publish ?? {}), ...Object.keys(nodeAt(ed.def, loop)?.next ?? {})])] : [];
  const idTaken = (id: string) => recs.some(([k]) => k === id) || Object.keys(pv?.preview.data ?? {}).includes(id);

  const repairOf = (): Repair => {
    const r: Repair = {};
    const ins = Object.fromEntries(Object.entries(rep.in).filter(([, v]) => v));
    if (Object.keys(ins).length) r.in = ins;
    const outs: Record<string, string> = {}, data: Record<string, DataRec> = {};
    for (const [port, v] of Object.entries(rep.out)) {
      if (!v) continue;
      if (v === NEW) {
        let id = port, i = 2;
        while (idTaken(id) && !(id in data)) id = `${port}${i++}`;
        data[id] = { type: pv?.preview.after.outputs[port] ?? "" };
        outs[port] = id;
      } else outs[port] = v;
    }
    if (Object.keys(outs).length) r.out = outs;
    if (Object.keys(data).length) r.data = data;
    const next = Object.fromEntries(Object.entries(rep.next).filter(([, v]) => v).map(([o, v]) => [o, v.startsWith("exit:") ? { exit: v.slice(5) } : { node: v.slice(5) }]));
    if (Object.keys(next).length) r.next = next as Record<string, Route>;
    return r;
  };
  const preview = async (repair: Repair | null) => {
    if (!wf || revision == null) return;
    setBusy(true); setErr(null);
    try {
      const p = await post<Preview>(`/library/workflows/${cap(ed.id)}/implementation/preview`, { site, workflow: { id: wf, revision }, revision: ed.head, ...(repair ? { repair } : {}) });
      setPv({ preview: p, repair });
      if (!repair) {
        const asPick = (r: Route) => (isObj(r) && typeof r.exit === "string" ? `exit:${r.exit}` : isObj(r) && typeof r.node === "string" && r.node ? `node:${r.node}` : typeof r === "string" && r ? `node:${r}` : "");
        setRep({ in: { ...(p.node.in ?? {}) }, out: { ...(p.node.out ?? {}) }, next: Object.fromEntries(Object.entries(p.node.next ?? {}).map(([o, r]) => [o, asPick(r)])) });
      }
    } catch (e) {
      setPv(null); setErr(`The change could not be previewed — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };
  const commit = async (asDraft: boolean) => {
    if (!pv) return;
    setBusy(true); setErr(null);
    const ref = { id: pv.preview.after.workflow?.id ?? wf, revision: pv.preview.after.workflow?.revision ?? revision };
    try {
      const r = await post<{ toRevision?: number; draft?: unknown; diagnostics?: Diag[] }>(`/library/workflows/${cap(ed.id)}/implementation`,
        { site, workflow: ref, revision: pv.preview.head, token: pv.preview.token, ...(pv.repair ? { repair: pv.repair } : {}), ...(asDraft ? { asDraft: true } : {}) });
      onClose();
      if (asDraft) await onCommitted(ed.head, `${path} → ${refText(ref)} is kept as the draft of ${ed.id}${r.diagnostics?.length ? ` with ${r.diagnostics.length} diagnostic${r.diagnostics.length > 1 ? "s" : ""} to fix` : ""}: revision ${ed.head} is unchanged.`);
      else await onCommitted(r.toRevision ?? ed.head, `${path} now calls ${refText(ref)}: committed as revision ${r.toRevision} of ${ed.id}.`);
    } catch (e) {
      setErr(`${asDraft ? "The draft was not kept" : "The change was not committed"} — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const p = pv?.preview;
  const readable = recs.filter(([, r]) => r.scope === "" || r.scope === loop || loop.startsWith(`${r.scope}/`));
  const own = recs.filter(([, r]) => r.scope === loop);
  const needsRepair = !!p && !p.runnable && !p.unchanged && !!p.after.workflow && Object.keys(p.after.inputs).length + Object.keys(p.after.outputs).length + p.after.outcomes.length > 0;
  const routeRepair = !!p && (p.diagnostics.some((d) => d.code === "route_repair") || !!pv?.repair?.next);
  return (
    <div className="wf-fieldset cmp-switch" data-testid="cmp-switch" data-site={path}>
      <div className="small"><b>{initial ? "Change the child of this call" : "Implement this node by a workflow"}</b> — previewed on revision {ed.head} of {ed.id}; nothing changes until you commit.</div>
      {why && <div className="small muted" role="status" data-testid="cmp-switch-blocked">{why}</div>}
      <span className="ncv-line">
        <label className="small">Workflow
          <select value={wf} disabled={!!why || busy} onChange={(e) => { setWf(e.target.value); setRev(null); setPv(null); }} data-testid="cmp-switch-workflow">
            <option value="">{items ? "— choose a workflow —" : "Loading…"}</option>
            {wf && !items?.some((i) => i.id === wf) && <option value={wf}>{wf}</option>}
            {(items ?? []).filter((i) => (i.revisions ?? []).length > 0).map((i) => <option key={i.id} value={i.id}>{i.id}</option>)}
          </select>
        </label>
        <label className="small">Revision
          <select value={revision ?? ""} disabled={!!why || busy || !revs.length} onChange={(e) => { setRev(Number(e.target.value)); setPv(null); }} data-testid="cmp-switch-revision">
            {!revs.length && <option value="">—</option>}
            {revs.map((r) => <option key={r} value={r}>{r}{initial && initial.id === wf && initial.revision === r ? " (pinned now)" : ""}</option>)}
          </select>
        </label>
        <button className="btn" disabled={!!why || busy || !wf || revision == null} onClick={() => void preview(null)} data-testid="cmp-switch-preview">Preview</button>
        <button className="btn" onClick={onClose} data-testid="cmp-switch-close">Close</button>
      </span>
      {err && <div className="error-text small" role="alert" data-testid="cmp-switch-error">{err}</div>}
      {p && (
        <div className="lib-preview cmp-preview-result" data-testid="cmp-switch-result" data-runnable={p.runnable ? "true" : "false"} data-unchanged={p.unchanged ? "true" : "false"}>
          <ContractTable pv={p} />
          <div className="small" data-testid="cmp-kept">kept: inputs {p.kept.in.join(", ") || "none"} · outputs {p.kept.out.join(", ") || "none"} · routes {p.kept.next.join(", ") || "none"}
            {p.orphaned.length > 0 && <> · no longer written: {p.orphaned.map((o) => <code key={o}>{o} </code>)}</>}</div>
          {p.versions && (
            <div className="small" data-testid="cmp-versions">
              <b>versions</b> {refText(p.versions.from)} → {refText(p.versions.to)} · nodes {p.versions.nodes.map((x) => `${x.node} ${x.change}`).join(", ") || "unchanged"}
              {" "}· dependencies {p.versions.dependencies.from.join(", ") || "none"} → {p.versions.dependencies.to.join(", ") || "none"}
              {" "}· interface {Object.entries(p.versions.interface).map(([k, v]) => `${k} ${v.changed ? "changed" : "same"}`).join(", ")}
            </div>
          )}
          <div className="small" data-testid="cmp-grants"><b>grants</b> before: {p.grants.from.join(", ") || "none"} · after: {p.grants.to.join(", ") || "none"}</div>
          {p.otherSites.length > 0 && <div className="small muted" data-testid="cmp-other-sites">Other calls of {p.after.workflow?.id} in {ed.id} stay as they are: {p.otherSites.join(", ")}</div>}
          {p.unchanged && <div className="small" data-testid="cmp-unchanged">The call already is exactly this: nothing to commit.</div>}
          <Diags list={p.diagnostics} />
          {needsRepair && (
            <div className="cmp-repair" data-testid="cmp-repair">
              <div className="small"><b>Repair</b>: bind the child's ports and route each of its returns, then preview again.</div>
              {routeRepair && p.after.outcomes.map((o) => (
                <label key={o} className="small">return <code>{o}</code> continues at
                  <select value={rep.next[o] ?? ""} disabled={busy} onChange={(e) => setRep({ ...rep, next: { ...rep.next, [o]: e.target.value } })} data-testid={`cmp-repair-next-${o}`}>
                    <option value="">— not routed —</option>
                    {peers.map(([k, m]) => <option key={k} value={`node:${k}`}>{k} ({m.kind})</option>)}
                    {exits.map((x) => <option key={x} value={`exit:${x}`}>exit {x} (leave {loop})</option>)}
                  </select>
                </label>
              ))}
              {Object.entries(p.after.inputs).map(([port, t]) => (
                <label key={port} className="small">input <code>{port}</code> ({t}) from
                  <select value={rep.in[port] ?? ""} disabled={busy} onChange={(e) => setRep({ ...rep, in: { ...rep.in, [port]: e.target.value } })} data-testid={`cmp-repair-in-${port}`}>
                    <option value="">— not bound —</option>
                    {readable.map(([k, r]) => <option key={k} value={k} disabled={r.type !== t}>{k} ({r.type}){r.type !== t ? ` — not ${t}` : ""}</option>)}
                  </select>
                </label>
              ))}
              {Object.entries(p.after.outputs).map(([port, t]) => (
                <label key={port} className="small">output <code>{port}</code> ({t}) into
                  <select value={rep.out[port] ?? ""} disabled={busy} onChange={(e) => setRep({ ...rep, out: { ...rep.out, [port]: e.target.value } })} data-testid={`cmp-repair-out-${port}`}>
                    <option value="">— not bound —</option>
                    <option value={NEW}>＋ a new {t} data record</option>
                    {own.map(([k, r]) => <option key={k} value={k} disabled={r.type !== t}>{k} ({r.type}){r.type !== t ? ` — not ${t}` : ""}</option>)}
                  </select>
                </label>
              ))}
              <button className="btn" disabled={busy || !!why} onClick={() => void preview(repairOf())} data-testid="cmp-switch-repair">Preview with this repair</button>
              {pv?.repair && <div className="small muted" data-testid="cmp-repair-sent">previewed with the repair <code>{JSON.stringify(pv.repair)}</code></div>}
            </div>
          )}
          <span className="ncv-line">
            <button className="btn primary" disabled={busy || !!why || !p.runnable} onClick={() => void commit(false)} data-testid="cmp-switch-commit"
              title={p.runnable ? `Store revision ${p.head + 1} of ${ed.id} with this call` : "Only a change without diagnostics can be committed"}>Commit</button>
            <button className="btn" disabled={busy || !!why || p.unchanged} onClick={() => void commit(true)} data-testid="cmp-switch-draft"
              title="Keep the changed graph as the draft of this workflow, with its diagnostics, to finish on the canvas">Keep as draft</button>
          </span>
        </div>
      )}
    </div>
  );
}

/** The Task / Agent inspector's implementation choice: its handler (and Skill), or a pinned child workflow. */
export function ImplementationChoice({ ed, path, kind, ro, onCommitted }: { ed: Editor; path: string; kind: string; ro: boolean; onCommitted: Committed }) {
  const [mode, setMode] = useState<"skill" | "workflow">("skill");
  return (
    <fieldset className="wf-fieldset cmp-impl" data-testid="cmp-impl" data-mode={mode}>
      <legend>Implementation</legend>
      <span className="ncv-line small" role="radiogroup" aria-label="Implementation">
        <label className="wf-inline"><input type="radio" name={`cmp-impl-${path}`} checked={mode === "skill"} onChange={() => setMode("skill")} data-testid="cmp-impl-skill" /> {kind === "agent" ? "Skill" : "Skill-less handler"}</label>
        <label className="wf-inline"><input type="radio" name={`cmp-impl-${path}`} checked={mode === "workflow"} onChange={() => setMode("workflow")} data-testid="cmp-impl-workflow" /> Workflow</label>
      </span>
      {mode === "skill"
        ? <div className="small muted">{kind === "agent" ? "The node's handler runs with its role's bound Skill." : "The node's Task handler runs in the host."}</div>
        : <SwitchPanel ed={ed} path={path} ro={ro} onCommitted={onCommitted} onClose={() => setMode("skill")} />}
    </fieldset>
  );
}

// --------------------------------------------------------------------------- Extract as Agent
interface ExtractPreview {
  workflow: string; head: number; nodes: string[]; boundary: { entry: string[]; exit: string[]; inputs: string[]; outputs: string[] };
  interface: { inputs: Record<string, string>; outputs: Record<string, string>; returns: string[] } | null;
  grants: { node: string; role: string; skill: string; grants: string[] }[]; child: NativeDef | null; diagnostics: Diag[]; runnable: boolean; token: string;
}
export function ExtractPanel({ ed, nodes, ro, onClose, onCommitted }: { ed: Editor; nodes: string[]; ro: boolean; onClose: () => void; onCommitted: Committed }) {
  const [id, setId] = useState("");
  const [call, setCall] = useState("");
  const [pv, setPv] = useState<{ key: string; p: ExtractPreview } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const why = blocker(ed, ro);
  const key = `${nodes.join(",")}|${id}|${call}`;
  const p = pv && pv.key === key ? pv.p : null;
  const body = () => ({ nodes, id: id.trim(), ...(call.trim() ? { node: call.trim() } : {}), revision: ed.head });
  const preview = async () => {
    setBusy(true); setErr(null);
    try { setPv({ key, p: await post<ExtractPreview>(`/library/workflows/${cap(ed.id)}/extract/preview`, body()) }); }
    catch (e) { setPv(null); setErr(`The extraction could not be previewed — ${errText(e)}`); }
    finally { setBusy(false); }
  };
  const commit = async () => {
    if (!p) return;
    setBusy(true); setErr(null);
    try {
      const r = await post<{ toRevision: number; created: string[] }>(`/library/workflows/${cap(ed.id)}/extract`, { ...body(), revision: p.head, token: p.token });
      for (const m of ed.marks) ed.mark(m);
      onClose();
      await onCommitted(r.toRevision, `Extracted ${nodes.join(", ")} as ${r.created.join(", ") || `${id}@1`}: revision ${r.toRevision} of ${ed.id} calls it.`);
    } catch (e) {
      setErr(`The extraction was not committed — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };
  const missing = [...new Set((p?.diagnostics ?? []).flatMap((d) => d.missing ?? []))].filter((m) => !nodes.includes(m));
  return (
    <div className="agentsys-form cmp-extract" role="region" aria-label="Extract as Agent" data-testid="cmp-extract" data-nodes={nodes.join(",")}>
      <h4>⧉ Extract as Agent</h4>
      <div className="small">Moves the top-level nodes {nodes.length ? nodes.map((n) => <code key={n}>{n} </code>) : "(none marked)"} into a new child workflow (its revision 1) and calls it in their place, in the next revision of {ed.id}.
        Mark nodes with Shift+click or the “include” checkbox.</div>
      {why && <div className="small muted" role="status" data-testid="cmp-extract-blocked">{why}</div>}
      <label className="small">Child workflow id
        <input value={id} disabled={busy} onChange={(e) => setId(e.target.value)} placeholder="e.g. measure-step" data-testid="cmp-extract-id" />
      </label>
      <label className="small">Call node id (optional)
        <input value={call} disabled={busy} onChange={(e) => setCall(e.target.value)} placeholder="the default comes from the child id" data-testid="cmp-extract-node" />
      </label>
      <span className="ncv-line">
        <button className="btn" disabled={busy || !!why || !nodes.length || !id.trim()} onClick={() => void preview()} data-testid="cmp-extract-preview">Preview</button>
        <button className="btn" onClick={onClose} data-testid="cmp-extract-close">Close</button>
      </span>
      {err && <div className="error-text small" role="alert" data-testid="cmp-extract-error">{err}</div>}
      {p && (
        <div className="lib-preview" data-testid="cmp-extract-result" data-runnable={p.runnable ? "true" : "false"}>
          <table className="lib-kv" data-testid="cmp-extract-boundary">
            <tbody>
              <tr><th>entry</th><td>{p.boundary.entry.join(", ") || "none"}</td></tr>
              <tr><th>exit to</th><td>{p.boundary.exit.join(", ") || "none"}</td></tr>
              <tr><th>reads</th><td>{p.boundary.inputs.join(", ") || "none"}</td></tr>
              <tr><th>exports</th><td>{p.boundary.outputs.join(", ") || "none"}</td></tr>
              <tr><th>interface</th><td data-testid="cmp-extract-interface">{p.interface ? `inputs ${fmt(p.interface.inputs)} · outputs ${fmt(p.interface.outputs)} · returns ${p.interface.returns.join(", ")}` : "none"}</td></tr>
              <tr><th>leaves that move</th><td data-testid="cmp-extract-grants">{p.grants.length ? p.grants.map((g) => `${g.node} (role ${g.role}, Skill ${g.skill}${g.grants.length ? `, grants ${g.grants.join(", ")}` : ""})`).join("; ") : "none"}</td></tr>
              {p.child && <tr><th>child</th><td data-testid="cmp-extract-child">{p.child.id}@1 · nodes {Object.keys(p.child.nodes ?? {}).join(", ")}</td></tr>}
            </tbody>
          </table>
          <Diags list={p.diagnostics} />
          {missing.length > 0 && <button className="btn small" disabled={busy || !!why} onClick={() => { for (const m of missing) if (!ed.marks.includes(m)) ed.mark(m); }} data-testid="cmp-extract-add-missing">Mark {missing.join(", ")} too</button>}
          <span className="ncv-line">
            <button className="btn primary" disabled={busy || !!why || !p.runnable} onClick={() => void commit()} data-testid="cmp-extract-commit"
              title={p.runnable ? `Store ${id}@1 and revision ${p.head + 1} of ${ed.id}` : "Only an extraction without diagnostics can be committed"}>Commit</button>
          </span>
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- the invocation tree of a run
interface Inv {
  run: string | null; restricted?: boolean; workflow?: WfRef; status?: string; exitReason?: string | null; depth?: number; path?: string | null;
  return?: { status: string; parentSeq: number; duplicates: number } | null; children: Inv[]; activations?: number;
}
const trees = new Map<string, { root: string; tree: Inv }>();
const invDepth = (t: Inv): number => 1 + Math.max(0, ...(t.children ?? []).map(invDepth));
/** The tree of a run's root (GET /workflows/runs/{rid}/invocations); null for a run that called no child. Selecting an
    invocation shows its own run data (`onSelect(run)`), the root again with `onSelect(null)`. */
export function InvocationTree({ run, selected, version, onSelect }: { run: string | null; selected: string | null; version: number; onSelect: (run: string | null) => void }) {
  const key = run ? `${run}|${version}` : "";
  const [, tick] = useState(0);
  const [err, setErr] = useState<{ key: string; text: string } | null>(null);
  useEffect(() => {
    if (!run || trees.has(key)) return;
    let live = true;
    get<{ root: string; tree: Inv }>(`/workflows/runs/${cap(run)}/invocations`)
      .then((r) => { trees.set(key, { root: r.root, tree: r.tree }); if (live) tick((n) => n + 1); })
      .catch((e) => { if (live) setErr({ key, text: errText(e) }); });
    return () => { live = false; };
  }, [key, run]);
  const t = trees.get(key);
  if (err && err.key === key) return <div className="small error-text" data-testid="cmp-invocations-error">The invocation tree could not be loaded — {err.text}</div>;
  if (!t || !(t.tree.children ?? []).length) return null;
  const at = selected ?? t.root;
  const row = (x: Inv, d: number, i = 0): React.ReactNode => (
    <li key={x.run ?? `hidden-${d}-${i}`}>
      {x.restricted || !x.run
        ? <span className="small muted" data-testid="cmp-inv-node" data-restricted="true" data-depth={d}>⧉ a child invocation you may not see</span>
        : <button className={`cmp-inv${x.run === at ? " active" : ""}`} aria-pressed={x.run === at} onClick={() => onSelect(x.run === t.root ? null : x.run)}
          data-testid="cmp-inv-node" data-run={x.run} data-depth={x.depth ?? d} data-workflow={x.workflow?.id ?? ""} data-status={x.status ?? ""}>
          <span>⧉ <b>{refText(x.workflow)}</b></span>{" "}
          <span className={`wf-status s-${x.status}`}>{x.status}</span>{x.exitReason ? <span className="small"> ({x.exitReason})</span> : null}
          {x.path && <span className="small muted"> · {x.path}</span>}
          {x.return && <span className="small" data-testid="cmp-inv-return"> · returned {x.return.status}{x.return.duplicates ? ` · ${x.return.duplicates} duplicate${x.return.duplicates > 1 ? "s" : ""} ignored` : " · no duplicate"}</span>}
        </button>}
      {(x.children ?? []).length > 0 && <ul className="cmp-tree">{x.children.map((c, j) => row(c, d + 1, j))}</ul>}
    </li>
  );
  return (
    <div className="cmp-invocations" data-testid="cmp-invocations" data-root={t.root} data-depth={invDepth(t.tree)} data-selected={at}>
      <h4 className="wf-h">Invocation tree</h4>
      <div className="small">{invDepth(t.tree)} levels{typeof t.tree.activations === "number" ? ` · ${t.tree.activations} activations charged to the root` : ""} · showing the data of{" "}
        <code data-testid="cmp-inv-showing">{at === t.root ? "the root run" : `child run ${at.slice(0, 8)}`}</code>
        {at !== t.root && <> <button className="btn small" onClick={() => onSelect(null)} data-testid="cmp-inv-root">Back to the root run</button></>}
      </div>
      <ul className="cmp-tree root">{row(t.tree, 1)}</ul>
    </div>
  );
}
