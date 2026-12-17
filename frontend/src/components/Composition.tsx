/* Workflow composition on the canvas (docs/WORKFLOWS.md "Composition"; backend/app/workflows/agents.py): the ports of a
   workflowAgent call node come from its pinned child's interface; a call shows its hierarchy and opens its child
   read-only (a breadcrumb leads back up); a Task or Agent switches to a workflow and a call to another revision
   (preview on the head, route repair, commit or keep as draft); top-level nodes are extracted as an Agent; and a run
   shows its invocation tree, whose invocations open their own run data.

   Nothing here changes the working copy: every change is previewed and committed by the server as a new revision (or
   kept as the draft), and the editor then reloads it. */
import { useContext, useEffect, useMemo, useState } from "react";
import { type CanvasApi, CanvasApiContext, workflowsCanvasApi } from "./canvasApi";
import type React from "react";
import { ApiError, get, post } from "../api";
import type { DataRec, NativeDef, NLayout, NNode, NRegistry, Route } from "./DataEditor";
import { GraphPreview, type Editor } from "./NativeCanvas";
import { boundSkillId, openSkillPackage } from "./SkillPackageEditor";
import { isMachineId, TechDetails } from "./studio/TechDetails";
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
export const callLabel = (n: NNode, api?: CanvasApi) => `Workflow Agent · ${refName(refOf(n), api)}`;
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
const defs = new Map<string, NativeDef>();
const registries = new Map<string, Promise<NRegistry>>();
const listeners = new Set<() => void>();
/** The cache key of a child of a source (canvasApi.ts): the same id@revision of two sources are two children. */
const keyOf = (source: string | undefined, r: WfRef) => `${source ?? ""}|${refText(r)}`;
export function loadChild(r: WfRef, api: CanvasApi = workflowsCanvasApi): Promise<Child> {
  const k = keyOf(api.key, r);
  let p = children.get(k);
  if (!p) {
    p = api.child(r).then((x) => {
      if (!x.definition || x.definition.revision !== r.revision) throw new Error(`${refText(r)} is not stored on this host`);
      return { definition: x.definition, layout: x.layout ?? null };
    });
    children.set(k, p);
    void p.then((c) => { faces.set(k, faceOf(c.definition)); defs.set(k, c.definition); }, () => { children.delete(k); faces.set(k, null); })
      .finally(() => listeners.forEach((f) => f()));
  }
  return p;
}
/** A child workflow as people read it: its name in the host (else its title) and revision. A host without names
    whose ids are readable (the Workflows view) keeps `id@revision`; a machine id (`wo_…`) never shows in the text
    (RefDetails holds it). */
export function refName(r: WfRef | null | undefined, api: CanvasApi = workflowsCanvasApi): string {
  if (!r) return "?";
  if (!api.names && !isMachineId(r.id)) return refText(r);
  const name = api.names?.workflow?.(r.id) ?? defs.get(keyOf(api.key, r))?.title;
  if (name && !isMachineId(name)) return `${name} · r${r.revision}`;
  return isMachineId(r.id) ? `a child workflow, revision ${r.revision}` : refText(r);
}
/** A workflow id as people read it (no revision): its name, else the id when it is readable. */
export function wfName(id: string, api: CanvasApi = workflowsCanvasApi): string {
  if (!api.names && !isMachineId(id)) return id;
  const name = api.names?.workflow?.(id);
  return name && !isMachineId(name) ? name : isMachineId(id) ? "the child workflow" : id;
}
/** The exact ids behind workflow names, closed by default; nothing when every name already is its id. */
export function RefDetails({ refs, test }: { refs: (WfRef | null | undefined)[]; test?: string }) {
  const api = useContext(CanvasApiContext);
  const seen = new Set<string>();
  const rows = refs.filter((r): r is WfRef => !!r && refName(r, api) !== refText(r))
    .filter((r) => !seen.has(refText(r)) && !!seen.add(refText(r)))
    .map((r): [string, string] => [refName(r, api), refText(r)]);
  return rows.length ? <TechDetails rows={rows} test={test} /> : null;
}
/** A registry name (`agent.rv_…`, `skill.rv_…`) as people read it; undefined when only its id is known. */
export function handlerName(h: string | null | undefined, api: CanvasApi = workflowsCanvasApi): string | undefined {
  if (!h) return undefined;
  const name = api.names?.handler?.(h);
  return name && !isMachineId(name) ? name : isMachineId(h) ? undefined : h;
}
const treeRefs = (t: Tree): WfRef[] => [t.ref, ...t.calls.flatMap(treeRefs)];

function loadRegistry(release: string, api: CanvasApi = workflowsCanvasApi): Promise<NRegistry> {
  const k = `${api.key}|${release}`;
  let p = registries.get(k);
  if (!p) {
    p = api.registry(release).then((r) => ({ ...r, source: api.key || undefined }));
    registries.set(k, p);
    p.catch(() => registries.delete(k));
  }
  return p;
}
/** The interface of a call node's pinned child, once it was read (undefined before; the node then shows its bound ports). */
export function callPorts(n: NNode, source?: string): Face | undefined {
  const r = refOf(n);
  return r ? faces.get(keyOf(source, r)) ?? undefined : undefined;
}
/** The nodes of a call node's pinned child (its top level and Loop bodies), once it was read: an expanded call lists them. */
export function callChildNodes(n: NNode, source?: string): { path: string; node: NNode }[] | undefined {
  const r = refOf(n), d = r ? defs.get(keyOf(source, r)) : undefined;
  return d ? walk(d.nodes).map((e) => ({ path: e.path, node: e.node })) : undefined;
}
/** Open child: the pinned child revision of the call path `sites` — in the host's own place for it (Agent Studio
    opens a read-only tab per level), else in the graph's view (`openCalls`). */
export function openChild(api: CanvasApi, ed: Editor, sites: string[]) {
  if (api.openChild) api.openChild(sites); else openCalls(ed, sites);
}
/** Open (or, with [], close) the call path `sites` of the graph's view; it is kept in the layout (`view.open`). */
export function openCalls(ed: Editor, sites: string[]) {
  ed.setLayout({ ...ed.layout, view: { ...(ed.layout.view ?? {}), open: sites.length ? sites.slice(0, 8) : undefined } });
}
/** Whether a call node shows its child inline. Main flow (`view.mode` "focus") keeps its own list, so a call expanded
    in the full view starts folded there. */
export const callExpanded = (l: NLayout, path: string) => (l.view?.mode === "focus" ? !!l.focus?.calls?.includes(path) : !!l.calls?.[path]?.expanded);
export function toggleCall(ed: Editor, path: string) {
  const l = ed.layout;
  if (l.view?.mode === "focus") {
    const c = l.focus?.calls ?? [];
    ed.setLayout({ ...l, focus: { ...(l.focus ?? {}), calls: c.includes(path) ? c.filter((p) => p !== path) : [...c, path] } });
  } else ed.setLayout({ ...l, calls: { ...(l.calls ?? {}), [path]: { expanded: !callExpanded(l, path) } } });
}
/** Reads the children `def` calls; the returned number changes each time an interface arrives (a geometry dependency). */
export function useCallInterfaces(def: { nodes?: Record<string, NNode> } | null): number {
  const api = useContext(CanvasApiContext);
  const [tick, setTick] = useState(0);
  const key = def ? [...new Set(callSites(def).map((s) => s.ref).filter((r): r is WfRef => !!r && !faces.has(keyOf(api.key, r))).map((r) => JSON.stringify([r.id, r.revision])))].join("\n") : "";
  useEffect(() => {
    const f = () => setTick((t) => t + 1);
    listeners.add(f);
    return () => { listeners.delete(f); };
  }, []);
  useEffect(() => {
    for (const line of key ? key.split("\n") : []) { const [id, revision] = JSON.parse(line) as [string, number]; void loadChild({ id, revision }, api).catch(() => undefined); }
  }, [key, api]);
  return tick;
}

// --------------------------------------------------------------------------- the hierarchy of a call
interface Tree { ref: WfRef; site?: string; calls: Tree[]; error?: string; cycle?: boolean }
async function hierarchyOf(api: CanvasApi, ref: WfRef, site?: string, seen: string[] = []): Promise<Tree> {
  const k = refText(ref);
  if (seen.includes(k) || seen.length >= 8) return { ref, site, calls: [], cycle: true };
  try {
    const c = await loadChild(ref, api);
    const calls = await Promise.all(callSites(c.definition).filter((s) => s.ref).map((s) => hierarchyOf(api, s.ref!, s.path, [...seen, k])));
    return { ref, site, calls };
  } catch (e) {
    return { ref, site, calls: [], error: errText(e) };
  }
}
const depthOf = (t: Tree): number => 1 + Math.max(0, ...t.calls.map(depthOf));
function useHierarchy(ref: WfRef | null): Tree | null {
  const api = useContext(CanvasApiContext);
  const [t, setT] = useState<{ key: string; tree: Tree } | null>(null);
  const key = ref ? keyOf(api.key, ref) : "";
  useEffect(() => {
    if (!ref) return;
    let live = true;
    void hierarchyOf(api, ref).then((tree) => { if (live) setT({ key, tree }); });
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
  const api = useContext(CanvasApiContext);
  return (
    <span className="cmp-hier-line">
      {x.site && <code className="muted">{x.site} → </code>}<span>⧉ {refName(x.ref, api)}</span>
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
  const [change, setChange] = useState(false);
  const expanded = callExpanded(ed.layout, path);
  useCallInterfaces(ed.def);
  const api = useContext(CanvasApiContext);
  const setOpen = (trail: { site: string }[]) => openChild(api, ed, trail.map((t) => t.site));
  const face = ref ? faces.get(keyOf(api.key, ref)) : undefined;
  return (
    <div className="cmp-call" data-testid="cmp-call" data-workflow={ref?.id ?? ""} data-revision={ref?.revision ?? ""}>
      <div className="small">Calls the child workflow <b data-testid="cmp-call-ref">{refName(ref, api)}</b>, pinned to that exact revision. The call has no handler and loads no Skill: the leaves of the child do.</div>
      {!ref && <div className="small error-text">This call names no child workflow (<code>workflow: {"{id, revision}"}</code>).</div>}
      {face === null && <div className="small error-text" data-testid="cmp-call-unavailable">{refName(ref, api)} could not be read here, or it has no callable interface (exactly one End).</div>}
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
        {tree ? <HierarchyList t={tree} depth={2} onOpen={(trail) => setOpen([{ site: path }, ...trail])} /> : <div className="small muted">Loading…</div>}
      </details>
      <RefDetails refs={tree ? treeRefs(tree) : [ref]} test="cmp-call-tech" />
      <span className="ncv-line">
        <button className="btn" disabled={!ref} onClick={() => setOpen([{ site: path }])} data-testid="cmp-open-child" title="Show the pinned child revision, read-only (or double-click the call, or press Enter on it)">Open child</button>
        <button className={`btn${expanded ? " toggle on" : ""}`} disabled={!ref} aria-pressed={expanded} onClick={() => toggleCall(ed, path)} data-testid="cmp-call-expand"
          title="Show the child's nodes inside the call on the canvas; its interface ports stay on the boundary (layout only)">{expanded ? "Collapse" : "Expand inline"}</button>
        {api.library && <button className={`btn${change ? " toggle on" : ""}`} disabled={!ref} aria-pressed={change} onClick={() => setChange((c) => !c)} data-testid="cmp-change-revision"
          title="Preview binding this call to another revision (or another workflow), then commit it as a new revision">Change revision…</button>}
      </span>
      {change && ref && <SwitchPanel ed={ed} path={path} ro={ro} initial={ref} onCommitted={onCommitted} onClose={() => setChange(false)} />}
    </div>
  );
}

// --------------------------------------------------------------------------- an opened child (read-only)
interface Level { site: string; ref: WfRef; child: Child }
/** Resolves a call path of `def`: each site names a call node of the level above (the first one of `def` itself). */
function useTrail(def: Editor["def"], sites: string[]) {
  const api = useContext(CanvasApiContext);
  const first = sites.length ? refOf(nodeAt(def, sites[0])) : null;
  const key = `${api.key}|${sites.join(">")}|${refText(first)}`;
  const [st, setSt] = useState<{ key: string; levels: Level[]; reg?: NRegistry; error?: string } | null>(null);
  useEffect(() => {
    if (!sites.length) return;
    let live = true;
    void (async () => {
      const levels: Level[] = [];
      let d: Scope = def;
      try {
        for (const site of sites) {
          const r = refOf(nodeAt(d, site));
          if (!r) throw new Error(`${site} is not a call of ${levels.length ? refText(levels[levels.length - 1].ref) : def.id}`);
          const child = await loadChild(r, api);
          levels.push({ site, ref: r, child });
          d = child.definition;
        }
        const reg = await loadRegistry(levels[levels.length - 1].child.definition.registry, api);
        if (live) setSt({ key, levels, reg });
      } catch (e) {
        if (live) setSt({ key, levels, error: errText(e) });
      }
    })();
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return st && st.key === key ? st : null;
}
export const openWorkflow = (id: string) => window.dispatchEvent(new CustomEvent("waw:open-workflow", { detail: { id } }));

/** An opened child, drawn in place of the caller's canvas (read-only): the call path is the layout's `view.open`. */
/** Focus the operation `node` of the canvas `box` once it is drawn (a level of the child view may still be loading). */
function focusOp(box: string, node: string, tries = 30) {
  window.setTimeout(() => {  // after the view it returns to is rendered
    const el = document.querySelector<SVGGElement>(`[data-testid="${box}"] [data-testid="dat-op"][data-node="${CSS.escape(node)}"]`);
    if (el) el.focus();
    else if (tries > 0) window.requestAnimationFrame(() => focusOp(box, node, tries - 1));
  }, 0);
}
export function ChildView({ ed, viewer, ro, onSel, onCommitted }: { ed: Editor; viewer: string; ro: boolean; onSel: (k: string | null) => void; onCommitted: Committed }) {
  const sites = ed.layout.view?.open ?? [], at = sites.join(">");
  const st = useTrail(ed.def, sites);
  const api = useContext(CanvasApiContext);
  const [pick, setPick] = useState<{ at: string; node: string | null } | null>(null);
  const [change, setChange] = useState(false);
  const [forkId, setForkId] = useState("");
  const [callers, setCallers] = useState<{ key: string; list: Caller[] } | null>(null);
  const [adopt, setAdopt] = useState<{ workflow: string; site: string[] } | null>(null);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const levels = st?.levels ?? [];
  const cur = levels.length === sites.length ? levels[levels.length - 1] : undefined;
  const def = st?.error ? undefined : cur?.child.definition;
  const sel = pick && pick.at === at ? pick.node : null;
  const ck = cur ? `${cur.ref.id}|${viewer}` : "";
  useEffect(() => {
    if (!cur || !api.library) return;
    let live = true;
    get<{ callers: Caller[] }>(`/library/workflows/${cap(cur.ref.id)}/callers?as=${cap(viewer)}`).then((r) => { if (live) setCallers({ key: ck, list: r.callers }); }).catch(() => { if (live) setCallers({ key: ck, list: [] }); });
    return () => { live = false; };
  }, [ck]); // eslint-disable-line react-hooks/exhaustive-deps
  const back = (site: string) => {
    openCalls(ed, []);
    onSel(site);
    focusOp("ncv-box", site);
  };
  /** Back to level `i` (0: the caller itself): the call site it was left through is selected and focused again. */
  const up = (i: number) => {
    if (i <= 0) { back(sites[0]); return; }
    const site = sites[i];
    openCalls(ed, sites.slice(0, i));
    setPick({ at: sites.slice(0, i).join(">"), node: site ?? null });
    if (site) focusOp("cmp-graph", site);
  };
  const openCall = (path: string) => { if (def && refOf(nodeAt(def, path))) { openCalls(ed, [...sites, path]); setChange(false); } };
  const node = def && sel ? nodeAt(def, sel) : undefined;
  const calls = def ? callSites(def) : [];
  const fork = async () => {
    if (!cur) return;
    try {
      await post(`/library/workflows/${cap(cur.ref.id)}/fork`, { id: forkId.trim(), revision: cur.ref.revision });
      setMsg({ text: `${refText(cur.ref)} was forked as the draft of ${forkId.trim()}: it opens for editing.` });
      openWorkflow(forkId.trim());
    } catch (e) {
      setMsg({ text: `The fork was not created — ${errText(e)}`, error: true });
    }
  };
  const skill = (leafPath: string) => {
    if (!ed.saved) return;
    const nodePath = [...sites.flatMap((s) => s.split("/")), ...leafPath.split("/")];
    openSkillPackage(boundSkillId({ host: "local", workflow: ed.id, revision: ed.saved.revision, nodePath, returnTo: `wf:${ed.id}` }));
  };
  const rn = (r: WfRef | null | undefined) => refName(r, api), root = wfName(ed.id, api);
  const label = cur ? rn(cur.ref) : sites[sites.length - 1] ?? "";
  return (
    <div className="cmp-child" role="region" aria-label={`Child workflow ${label}, read-only`} onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Escape") back(sites[0]); }}
      data-testid="cmp-child-view" data-workflow={cur?.ref.id ?? ""} data-revision={cur?.ref.revision ?? ""} data-level={sites.length}>
      <div className="cmp-child-head">
        <nav className="cmp-crumbs" aria-label="Call path" data-testid="cmp-breadcrumb">
          <button className="link-btn" onClick={() => up(0)} data-testid="cmp-crumb-root" title={`Back to ${root}`}>{root}</button>
          {sites.map((s, i) => (
            <span key={i}>
              <span className="muted"> › </span>
              <button className="link-btn" onClick={() => up(i)} data-testid="cmp-crumb-site" data-level={i} data-site={s} title={`The call ${s} in ${i ? rn(levels[i - 1]?.ref) : root}`}>{s}</button>
              <span className="muted"> › </span>
              {i === sites.length - 1
                ? <b aria-current="page" data-testid="cmp-crumb-current">{levels[i] ? rn(levels[i].ref) : "…"}</b>
                : <button className="link-btn" onClick={() => up(i + 1)} data-testid="cmp-crumb-workflow" data-level={i + 1}>{levels[i] ? rn(levels[i].ref) : "…"}</button>}
            </span>
          ))}
        </nav>
        <button className="icon-btn" aria-label="Close the child view" onClick={() => back(sites[0])} autoFocus data-testid="cmp-child-close">×</button>
      </div>
      {cur && <div className="small muted">Revision {cur.ref.revision} of {wfName(cur.ref.id, api)}, read-only: the caller pins it, so a later revision of {wfName(cur.ref.id, api)} changes nothing here until a call is switched to it.</div>}
      {(isMachineId(ed.id) || levels.some((l) => isMachineId(l.ref.id))) && <TechDetails test="cmp-child-tech"
        rows={[[`${root} (caller)`, ed.id], ...levels.map((l): [string, string] => [`${l.site} → ${rn(l.ref)}`, refText(l.ref)])]} />}
      {st?.error && <div className="error-text small" role="alert" data-testid="cmp-child-error">{st.error}</div>}
      {!st && <div className="small muted">Loading…</div>}
      {msg && <div className={`small${msg.error ? " error-text" : ""}`} role={msg.error ? "alert" : "status"} data-testid="cmp-child-msg">{msg.text}</div>}
      {def && st?.reg && cur && <>
        <div className="small" data-testid="cmp-child-face">{(() => { const f = faceOf(def); return f ? `inputs ${f.ins.map((p) => p.name).join(", ") || "none"} · outputs ${f.outs.map((p) => p.name).join(", ") || "none"} · returns ${f.outcomes.join(", ") || "none"}` : "no callable interface (exactly one End)"; })()}</div>
        <GraphPreview def={def} reg={st.reg} layout={cur.child.layout} sel={sel} onSel={(k) => setPick({ at, node: k && !k.startsWith("data:") ? k : null })} onOpen={openCall} />
        {node && sel && (
          <div className="small cmp-child-node" data-testid="cmp-child-node" data-node={sel} data-kind={node.kind}>
            <b>{sel}</b> · {node.kind === "workflowAgent" ? callLabel(node, api) : node.kind}{node.handler ? ` · ${handlerName(node.handler, api) ?? "its handler"}` : ""}
            {node.role && node.role !== node.handler ? ` · role ${handlerName(node.role, api) ?? "its own"}` : ""}{node.skill ? ` · Skill ${handlerName(node.skill, api) ?? "pinned"}` : ""}
            {Object.keys(node.next ?? {}).length > 0 && <> · routes {Object.entries(node.next ?? {}).map(([o, r]) => `${o} → ${routeText(r)}`).join(", ")}</>}
            {node.kind === "workflowAgent" && <> <button className="btn small" onClick={() => openCall(sel)} data-testid="cmp-child-open">Open {rn(refOf(node))}</button></>}
            {node.kind === "agent" && <> <button className="btn small" disabled={!ed.saved || ed.edited} onClick={() => skill(sel)} data-testid="cmp-child-skill"
              title={!ed.saved || ed.edited ? "Publish the caller first: the bound Skill is resolved on its saved revision" : `The Skill ${handlerName(node.skill, api) ?? ""} bound at ${[...sites, sel].join(" → ")}`.replace("Skill  ", "Skill ")}>Open bound Skill</button>
              <span className="muted" data-testid="cmp-child-skill-path">{[`${root}/${sites[0]}`, ...levels.slice(0, -1).map((l, i) => `${wfName(l.ref.id, api)}/${sites[i + 1]}`), `${wfName(cur.ref.id, api)}/${sel}`].join(" → ")}</span></>}
            <TechDetails test="cmp-child-node-tech" rows={[["Handler", node.handler], ["Role", node.role], ["Skill", node.skill], ["Child workflow", node.kind === "workflowAgent" ? refText(refOf(node)) : ""],
              ["Skill path", node.kind === "agent" ? [`${ed.id}/${sites[0]}`, ...levels.slice(0, -1).map((l, i) => `${l.ref.id}/${sites[i + 1]}`), `${cur.ref.id}/${sel}`].join(" → ") : ""]]
              .filter(([, v]) => isMachineId(v)) as [string, string][]} />
          </div>
        )}
        {calls.length > 0 && (
          <div className="small" data-testid="cmp-child-calls">Calls in {rn(cur.ref)}:{" "}
            {calls.map((c) => <button key={c.path} className="btn small" disabled={!c.ref} onClick={() => openCall(c.path)} data-testid="cmp-child-call" data-node={c.path}>⧉ {c.path} → {rn(c.ref)}</button>)}
          </div>
        )}
        {api.library && <div className="wf-fieldset small cmp-child-actions" data-testid="cmp-child-actions">
          <span className="ncv-line">
            <button className="btn small" onClick={() => openWorkflow(cur.ref.id)} data-testid="cmp-child-edit" title={`Open ${wfName(cur.ref.id, api)} itself: its head and draft are edited there, and a new revision is adopted by switching a call to it`}>Edit {wfName(cur.ref.id, api)} as draft</button>
            <input value={forkId} onChange={(e) => setForkId(e.target.value)} placeholder="new workflow id" aria-label="Fork id" spellCheck={false} data-testid="cmp-child-fork-id" />
            <button className="btn small" disabled={!forkId.trim()} onClick={() => void fork()} data-testid="cmp-child-fork" title={`Copy ${rn(cur.ref)} into a new workflow (a draft until its revision 1 is published)`}>Fork</button>
          </span>
          <div><b>Callers of {wfName(cur.ref.id, api)}</b> — pick a site to adopt another revision there:</div>
          {callers && callers.key === ck ? <CallersList list={callers.list} test="cmp-child-callers" onOpen={(c) => setAdopt({ workflow: c.workflow, site: c.site })} /> : <div className="muted">Loading…</div>}
          {adopt && <AdoptPanel caller={adopt.workflow} site={adopt.site} child={cur.ref} onClose={() => setAdopt(null)}
            onDone={async (rev, text) => { setAdopt(null); if (adopt.workflow === ed.id && rev != null) await onCommitted(rev, text); else setMsg({ text }); }} />}
        </div>}
      </>}
      <span className="ncv-line">
        {api.library && sites.length === 1 && <button className="btn" disabled={ro} onClick={() => setChange((c) => !c)} data-testid="cmp-child-change" title={`Switch ${sites[0]} of ${root} to another revision`}>Change revision of {sites[0]}…</button>}
        {sites.length > 1 && <span className="small muted">To change a call of {label}, open {cur ? wfName(cur.ref.id, api) : "it"} itself: this view only reads the revision {root} pins.</span>}
        <button className="btn" onClick={() => up(sites.length - 1)} data-testid="cmp-child-up">{sites.length > 1 ? `Back to ${levels[sites.length - 2] ? rn(levels[sites.length - 2].ref) : sites[sites.length - 2]}` : `Back to ${root}`}</button>
      </span>
      {change && sites.length === 1 && levels[0] && <SwitchPanel ed={ed} path={sites[0]} ro={ro} initial={levels[0].ref} onCommitted={onCommitted} onClose={() => setChange(false)} />}
    </div>
  );
}

/** Switch one site of a caller to a revision of a child (adopt it there): preview on the caller's head, then commit or keep as its draft. */
function AdoptPanel({ caller, site, child, onDone, onClose }: { caller: string; site: string[]; child: WfRef; onDone: (revision: number | null, text: string) => Promise<void> | void; onClose?: () => void }) {
  const [revs, setRevs] = useState<number[] | null>(null);
  const [rev, setRev] = useState<number | null>(null);
  const [pv, setPv] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    get<{ items: LibItem[] }>("/library?kind=workflow").then((r) => {
      const rs = (r.items.find((i) => i.id === child.id)?.revisions ?? []).map(Number).filter((x) => Number.isInteger(x) && x > 0).sort((a, b) => b - a);
      if (live) setRevs(rs.length ? rs : [child.revision]);
    }).catch(() => { if (live) setRevs([child.revision]); });
    return () => { live = false; };
  }, [child.id, child.revision]);
  const revision = rev ?? revs?.[0] ?? null, where = site.join("/");
  const body = () => ({ site, workflow: { id: child.id, revision } });
  const preview = async () => {
    setBusy(true); setErr(null);
    try { setPv(await post<Preview>(`/library/workflows/${cap(caller)}/implementation/preview`, body())); }
    catch (e) { setPv(null); setErr(`The change could not be previewed — ${errText(e)}`); }
    finally { setBusy(false); }
  };
  const commit = async (asDraft: boolean) => {
    if (!pv) return;
    setBusy(true); setErr(null);
    try {
      const r = await post<{ toRevision?: number }>(`/library/workflows/${cap(caller)}/implementation`, { ...body(), revision: pv.head, token: pv.token, ...(asDraft ? { asDraft: true } : {}) });
      setPv(null);
      await onDone(asDraft ? pv.head : r.toRevision ?? null, asDraft ? `${where} → ${child.id}@${revision} is kept as the draft of ${caller}.` : `${where} of ${caller} now calls ${child.id}@${revision}: committed as revision ${r.toRevision} of ${caller}.`);
    } catch (e) {
      setErr(`The change was not committed — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="wf-fieldset cmp-switch small" data-testid="cmp-adopt" data-caller={caller} data-site={where}>
      <span className="ncv-line">
        <span>Adopt at <code>{caller}</code> · <code>{where}</code>:</span>
        <select value={revision ?? ""} disabled={busy || !revs} onChange={(e) => { setRev(Number(e.target.value)); setPv(null); }} aria-label="Revision" data-testid="cmp-adopt-revision">
          {(revs ?? []).map((r) => <option key={r} value={r}>{child.id}@{r}</option>)}
        </select>
        <button className="btn small" disabled={busy || revision == null} onClick={() => void preview()} data-testid="cmp-adopt-preview">Preview</button>
        {onClose && <button className="btn small" onClick={onClose} data-testid="cmp-adopt-close">Close</button>}
      </span>
      {err && <div className="error-text" role="alert" data-testid="cmp-adopt-error">{err}</div>}
      {pv && (
        <div className="lib-preview" data-testid="cmp-adopt-result" data-runnable={pv.runnable ? "true" : "false"} data-unchanged={pv.unchanged ? "true" : "false"}>
          <ContractTable pv={pv} />
          {pv.versions && <div data-testid="cmp-versions"><b>versions</b> {refText(pv.versions.from)} → {refText(pv.versions.to)}</div>}
          {pv.otherSites.length > 0 && <div className="muted" data-testid="cmp-other-sites">Other calls of {child.id} in {caller} stay as they are: {pv.otherSites.join(", ")}</div>}
          {pv.unchanged && <div data-testid="cmp-unchanged">The call already is exactly this: nothing to commit.</div>}
          <Diags list={pv.diagnostics} />
          <span className="ncv-line">
            <button className="btn primary small" disabled={busy || !pv.runnable} onClick={() => void commit(false)} data-testid="cmp-adopt-commit">Commit in {caller}</button>
            <button className="btn small" disabled={busy || pv.unchanged} onClick={() => void commit(true)} data-testid="cmp-adopt-draft">Keep as {caller}'s draft</button>
          </span>
        </div>
      )}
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
  kept: { in: string[]; out: string[]; next: string[] }; orphaned: string[]; hierarchy: Hier | null; versions: Versions | null;
  dependencies?: { from: string[]; to: string[] }; callers?: Caller[];
  grants: { from: string[]; to: string[] }; otherSites: string[]; diagnostics: Diag[]; unchanged: boolean; runnable: boolean; token: string;
}
interface Hier { workflow: string; revision: number; site?: string; calls: Hier[]; available?: boolean }
type Caller = { workflow: string; revision: number; site: string[]; child: WfRef };
/** The call tree the server resolved for a preview (`hierarchy`). */
function HierView({ h, test = "cmp-preview-hierarchy" }: { h: Hier; test?: string }) {
  const row = (x: Hier, d: number): React.ReactNode => (
    <li key={`${x.site ?? ""}|${x.workflow}@${x.revision}`} data-testid={`${test}-node`} data-workflow={x.workflow} data-revision={x.revision} data-site={x.site ?? ""} data-depth={d}>
      {x.site && <code className="muted">{x.site} → </code>}⧉ <code>{x.workflow}@{x.revision}</code>{x.available === false && <span className="error-text"> (not stored here)</span>}
      {x.calls.length > 0 && <ul className="cmp-tree">{x.calls.map((c) => row(c, d + 1))}</ul>}
    </li>
  );
  return <div className="small" data-testid={test}><b>hierarchy</b><ul className="cmp-tree root">{row(h, 1)}</ul></div>;
}
/** The stored revisions that call a workflow (`callers`); the ones the viewer may not see are absent. */
function CallersList({ list, test = "cmp-callers", onOpen }: { list: Caller[]; test?: string; onOpen?: (c: { workflow: string; revision: number; site: string[] }) => void }) {
  if (!list.length) return <div className="small muted" data-testid={test} data-count={0}>No stored workflow calls it.</div>;
  return (
    <ul className="small cmp-callers" data-testid={test} data-count={list.length}>
      {list.map((c, i) => <li key={i} data-testid={`${test}-item`} data-workflow={c.workflow} data-revision={c.revision} data-site={c.site.join("/")} data-child={refText(c.child)}>
          <code>{c.workflow}@{c.revision}</code> · {c.site.join("/")} → {refText(c.child)}
          {onOpen && <> <button className="link-btn" onClick={() => onOpen(c)} data-testid={`${test}-open`}>adopt another revision here…</button></>}
        </li>)}
    </ul>
  );
}
interface Repair { in?: Record<string, string>; out?: Record<string, string>; next?: Record<string, Route>; data?: Record<string, DataRec> }
interface LibItem { id: string; revisions?: (string | number)[]; draft?: boolean; status?: string }
const NEW = "+new";
/** A route as a select value (`node:k`, `repeat:k`, `exit:r`) and back. */
const asPick = (r: Route) => (isObj(r) && typeof r.exit === "string" ? `exit:${r.exit}` : isObj(r) && typeof r.repeat === "string" && r.repeat ? `repeat:${r.repeat}` : isObj(r) && typeof r.node === "string" && r.node ? `node:${r.node}` : typeof r === "string" && r ? `node:${r}` : "");
const pickRoute = (v: string): Route => (v.startsWith("exit:") ? { exit: v.slice(5) } : v.startsWith("repeat:") ? { repeat: v.slice(7) } : { node: v.slice(5) });

/** The editor may switch a site only on the head revision it shows, with nothing unpublished. */
function blocker(ed: Editor, ro: boolean): string | null {
  if (!ed.saved) return "This workflow was never published: publish a revision first.";
  if (ed.readOnly || ed.saved.revision !== ed.head) return ed.readOnly ?? `Open revision ${ed.head}: a change is previewed on the head.`;
  if (ed.edited) return ed.draft ? "The graph has a draft: publish or discard it first (the change is previewed on the head revision)." : "The graph has unpublished edits: publish or discard them first.";
  if (ro) return "The graph is read-only here.";
  if (ed.def.schemaVersion !== 4) return "A call of a child workflow is a schema 4 node: migrate the graph first.";
  return null;
}
/** A node not on the head revision as it was published (never published, edited, or new) is rebuilt in the working copy. */
const isLocal = (ed: Editor, path: string, ro: boolean) => !ro && !ed.readOnly && (!ed.saved || ed.edited || !nodeAt(ed.saved, path));
interface Shape { inputs: Record<string, string>; outputs: Record<string, string>; outcomes: string[] }
type Scope = { nodes?: Record<string, NNode>; data?: Record<string, DataRec> };
/** The node at `path` rebuilt as `target`: inputs that still fit keep their data, each output keeps its record when the
    type still fits or gets a new one in the node's scope, and the routes of outcomes that remain are kept. */
function buildLocal(def0: Editor["def"], path: string, target: NNode, c: Shape): { def: Editor["def"]; lost: string[] } | { error: string } {
  const def = JSON.parse(JSON.stringify(def0)) as Editor["def"];
  const site = path.split("/"), id = site[site.length - 1], loop = site.slice(0, -1).join("/");
  const owner: Scope | undefined = loop ? nodeAt(def, loop) : def;
  const old = owner?.nodes?.[id];
  if (!owner || !old) return { error: `No node ${path}` };
  const recs = allData(def), taken = new Set(Object.keys(recs));
  const scope = loop ? (owner.data ??= {}) : (def.data ??= {});
  const ins = Object.fromEntries(Object.entries(old.in ?? {}).filter(([p, d]) => p in c.inputs && recs[d]?.type === c.inputs[p]));
  const out: Record<string, string> = {};
  for (const [p, t] of Object.entries(c.outputs)) {
    const was = old.out?.[p];
    if (was && recs[was]?.type === t) { out[p] = was; continue; }
    let k = p, i = 2;
    while (taken.has(k)) k = `${p}${i++}`;
    taken.add(k); scope[k] = { type: t }; out[p] = k;
  }
  const next = Object.fromEntries(Object.entries(old.next ?? {}).filter(([o]) => c.outcomes.includes(o)));
  owner.nodes![id] = { ...target, in: ins, out, ...(target.kind === "end" ? {} : { next }) };
  // the records only the old node wrote, and nothing reads, go with it
  for (const k of Object.values(old.out ?? {})) if (!Object.values(out).includes(k) && JSON.stringify(def).split(`"${k}"`).length === 2) delete allScopes(def)[recs[k]?.scope ?? ""]?.[k];
  return { def, lost: Object.keys(old.next ?? {}).filter((o) => !c.outcomes.includes(o)) };
}
function allScopes(def: Scope): Record<string, Record<string, DataRec> | undefined> {
  return { "": def.data, ...Object.fromEntries(walk(def.nodes).filter((e) => e.node.kind === "loop").map((e) => [e.path, e.node.data])) };
}
interface Iface { workflow: string; revision: number; registry: string | null; eligible: boolean; reason: string | null; inputs: Record<string, string>; outputs: Record<string, string>; returns: string[] }
const ifaceOf = (id: string, revision: number, registry?: string) => get<Iface>(`/library/workflows/${cap(id)}/interface?revision=${revision}${registry ? `&registry=${cap(registry)}` : ""}`);
const handlerShape = (h: NRegistry["handlers"][number]): Shape => ({
  inputs: Object.fromEntries((h.inputs ?? []).map((p) => [p.name, p.type])), outputs: Object.fromEntries((h.outputs ?? []).map((p) => [p.name, p.type])), outcomes: [...(h.outcomes ?? [])],
});
const handlerNode = (h: NRegistry["handlers"][number]): NNode => ({ kind: h.kind, handler: h.name, ...(h.kind === "agent" && h.role ? { role: h.role.id, skill: h.role.skill } : {}) });
/** The handlers a site may run instead of a child: the Agents and Tasks of the release. */
function useHandlers(release: string): NRegistry["handlers"] | null {
  const [hs, setHs] = useState<{ release: string; list: NRegistry["handlers"] } | null>(null);
  useEffect(() => {
    let live = true;
    loadRegistry(release).then((r) => { if (live) setHs({ release, list: r.handlers.filter((h) => h.kind === "agent" || h.kind === "task") }); }).catch(() => { if (live) setHs({ release, list: [] }); });
    return () => { live = false; };
  }, [release]);
  return hs && hs.release === release ? hs.list : null;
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

function SwitchPanel({ ed, path, ro, initial, target = "workflow", onCommitted, onClose }: { ed: Editor; path: string; ro: boolean; initial?: WfRef; target?: "workflow" | "handler"; onCommitted: Committed; onClose: () => void }) {
  const [items, setItems] = useState<LibItem[] | null>(null);
  const [wf, setWf] = useState(initial?.id ?? "");
  const [rev, setRev] = useState<number | null>(initial?.revision ?? null);
  const [hd, setHd] = useState("");
  const [pv, setPv] = useState<{ preview: Preview; repair: Repair | null } | null>(null);
  const [rep, setRep] = useState<{ in: Record<string, string>; out: Record<string, string>; next: Record<string, string> }>({ in: {}, out: {}, next: {} });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const handlers = useHandlers(ed.def.registry);
  useEffect(() => {
    if (target !== "workflow") return;
    let live = true;
    get<{ items: LibItem[] }>("/library?kind=workflow").then((r) => { if (live) setItems(r.items.filter((i) => i.id !== ed.id)); }).catch((e) => { if (live) { setItems([]); setErr(`The workflows could not be listed — ${errText(e)}`); } });
    return () => { live = false; };
  }, [ed.id, target]);
  const revs = (items?.find((i) => i.id === wf)?.revisions ?? []).map(Number).filter((r) => Number.isInteger(r) && r > 0).sort((a, b) => b - a);
  const revision = rev != null && revs.includes(rev) ? rev : revs[0] ?? null;
  const local = isLocal(ed, path, ro);
  const why = local ? (ed.def.schemaVersion !== 4 ? "A call of a child workflow is a schema 4 node: migrate the graph first." : null) : blocker(ed, ro);
  const picked = target === "handler" ? !!hd : !!wf && revision != null;
  const what = target === "handler" ? { handler: hd } : { workflow: { id: wf, revision } };
  const cur = nodeAt(ed.def, path);
  /** Build the node in the working copy (an unsaved or edited graph): the child's interface, or the handler's ports. */
  const apply = async () => {
    setBusy(true); setErr(null);
    try {
      let shape: Shape, node: NNode, label: string;
      if (target === "handler") {
        const h = (handlers ?? []).find((x) => x.name === hd);
        if (!h) throw new Error(`The release ${ed.def.registry} has no handler ${hd}`);
        shape = handlerShape(h); node = handlerNode(h); label = h.name;
      } else {
        const f = await ifaceOf(wf, revision!, ed.def.registry);
        if (!f.eligible) throw new Error(`${wf}@${revision} cannot be called here: ${f.reason ?? "no callable interface"}`);
        shape = { inputs: f.inputs, outputs: f.outputs, outcomes: f.returns };
        node = { kind: "workflowAgent", workflow: { id: wf, revision: revision! } } as CallNode; label = `${wf}@${revision}`;
        void loadChild({ id: wf, revision: revision! }).catch(() => undefined);
      }
      const r = buildLocal(ed.def, path, node, shape);
      if ("error" in r) throw new Error(r.error);
      if (ed.run({ def: r.def, layout: ed.layout, sel: path })) {
        ed.say({ text: `${path} now ${target === "handler" ? "runs" : "calls"} ${label} in the working copy${r.lost.length ? `; the routes of ${r.lost.join(", ")} were dropped` : ""}: bind its ports and route its outcomes, then save.` });
        onClose();
      }
    } catch (e) {
      setErr(`The node could not be rebuilt — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };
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
    const next = Object.fromEntries(Object.entries(rep.next).filter(([, v]) => v).map(([o, v]) => [o, pickRoute(v)]));
    if (Object.keys(next).length) r.next = next as Record<string, Route>;
    return r;
  };
  const preview = async (repair: Repair | null) => {
    if (!picked) return;
    setBusy(true); setErr(null);
    try {
      const p = await post<Preview>(`/library/workflows/${cap(ed.id)}/implementation/preview`, { site, ...what, revision: ed.head, ...(repair ? { repair } : {}) });
      setPv({ preview: p, repair });
      if (!repair) setRep({ in: { ...(p.node.in ?? {}) }, out: { ...(p.node.out ?? {}) }, next: Object.fromEntries(Object.entries(p.node.next ?? {}).map(([o, r]) => [o, asPick(r)])) });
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
    const body = target === "handler" ? { handler: pv.preview.after.handler ?? hd } : { workflow: ref };
    const label = target === "handler" ? `the handler ${body.handler}` : refText(ref);
    try {
      const r = await post<{ toRevision?: number; draft?: unknown; diagnostics?: Diag[] }>(`/library/workflows/${cap(ed.id)}/implementation`,
        { site, ...body, revision: pv.preview.head, token: pv.preview.token, ...(pv.repair ? { repair: pv.repair } : {}), ...(asDraft ? { asDraft: true } : {}) });
      onClose();
      if (asDraft) await onCommitted(ed.head, `${path} → ${label} is kept as the draft of ${ed.id}${r.diagnostics?.length ? ` with ${r.diagnostics.length} diagnostic${r.diagnostics.length > 1 ? "s" : ""} to fix` : ""}: revision ${ed.head} is unchanged.`);
      else await onCommitted(r.toRevision ?? ed.head, `${path} now ${target === "handler" ? "runs" : "calls"} ${label}: committed as revision ${r.toRevision} of ${ed.id}.`);
    } catch (e) {
      setErr(`${asDraft ? "The draft was not kept" : "The change was not committed"} — ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const p = pv?.preview;
  const readable = recs.filter(([, r]) => r.scope === "" || r.scope === loop || loop.startsWith(`${r.scope}/`));
  const own = recs.filter(([, r]) => r.scope === loop);
  const needsRepair = !!p && !p.runnable && !p.unchanged && (!!p.after.workflow || target === "handler") && Object.keys(p.after.inputs).length + Object.keys(p.after.outputs).length + p.after.outcomes.length > 0;
  const routeRepair = !!p && (p.diagnostics.some((d) => d.code === "route_repair") || !!pv?.repair?.next);
  const body = loop ? Object.keys(nodeAt(ed.def, loop)?.nodes ?? {}) : [];
  const outgoing = Object.entries(cur?.next ?? {});
  return (
    <div className="wf-fieldset cmp-switch" data-testid="cmp-switch" data-site={path} data-target={target} data-local={local ? "true" : "false"}>
      <div className="small"><b>{target === "handler" ? "Implement this call by a handler" : initial ? "Change the child of this call" : "Implement this node by a workflow"}</b>
        {local ? ` — built here in the working copy of ${ed.id}: it is checked and stored when you save.` : ` — previewed on revision ${ed.head} of ${ed.id}; nothing changes until you commit.`}</div>
      {why && <div className="small muted" role="status" data-testid="cmp-switch-blocked">{why}</div>}
      <div className="small muted" data-testid="cmp-switch-routes">routes now: {outgoing.length ? outgoing.map(([o, r]) => `${o} → ${routeText(r)}`).join(", ") : "none"}</div>
      <span className="ncv-line">
        {target === "handler" && (
          <label className="small">Handler
            <select value={hd} disabled={!!why || busy} onChange={(e) => { setHd(e.target.value); setPv(null); }} data-testid="cmp-switch-handler">
              <option value="">{handlers ? "— choose a handler —" : "Loading…"}</option>
              {(handlers ?? []).map((h) => <option key={h.name} value={h.name}>{h.name} ({h.kind}{h.role ? `, Skill ${h.role.skill}` : ""})</option>)}
            </select>
          </label>
        )}
        {target === "workflow" && <>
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
        </>}
        {local
          ? <button className="btn primary" disabled={!!why || busy || !picked} onClick={() => void apply()} data-testid="cmp-switch-apply" title="Rebuild the node in the working copy from the interface">Use here</button>
          : <button className="btn" disabled={!!why || busy || !picked} onClick={() => void preview(null)} data-testid="cmp-switch-preview">Preview</button>}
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
          {p.dependencies && <div className="small" data-testid="cmp-dependencies" data-from={p.dependencies.from.join(",")} data-to={p.dependencies.to.join(",")}><b>dependencies</b> before: {p.dependencies.from.join(", ") || "none"} · after: {p.dependencies.to.join(", ") || "none"}</div>}
          {p.hierarchy && <HierView h={p.hierarchy} />}
          <div className="small" data-testid="cmp-grants"><b>grants</b> before: {p.grants.from.join(", ") || "none"} · after: {p.grants.to.join(", ") || "none"}</div>
          {p.callers && p.callers.length > 0 && <div className="small"><b>callers of {ed.id}</b> (they keep the revision they pin): <CallersList list={p.callers} test="cmp-switch-callers" /></div>}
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
                    {body.map((k) => <option key={`r-${k}`} value={`repeat:${k}`}>repeat at {k} (next iteration of {loop})</option>)}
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

/** The implementation choice of a Task, an Agent or a call: a handler (and its Skill), or a pinned child workflow. */
export function ImplementationChoice({ ed, path, kind, ro, onCommitted }: { ed: Editor; path: string; kind: string; ro: boolean; onCommitted: Committed }) {
  const call = kind === "workflowAgent", now = call ? "workflow" : "skill";
  const [mode, setMode] = useState<"skill" | "workflow">(now);
  const [extract, setExtract] = useState(false);
  const back = () => setMode(now);
  return (
    <fieldset className="wf-fieldset cmp-impl" data-testid="cmp-impl" data-mode={mode} data-kind={kind}>
      <legend>Implementation</legend>
      <span className="ncv-line small" role="radiogroup" aria-label="Implementation">
        <label className="wf-inline"><input type="radio" name={`cmp-impl-${path}`} checked={mode === "skill"} onChange={() => setMode("skill")} data-testid="cmp-impl-skill" /> {kind === "task" ? "Skill-less handler" : "Skill"}</label>
        <label className="wf-inline"><input type="radio" name={`cmp-impl-${path}`} checked={mode === "workflow"} onChange={() => setMode("workflow")} data-testid="cmp-impl-workflow" /> Workflow</label>
      </span>
      {call
        ? (mode === "workflow"
          ? <div className="small muted">The call runs its pinned child; “Change revision…” binds it to another one.</div>
          : <SwitchPanel ed={ed} path={path} ro={ro} target="handler" onCommitted={onCommitted} onClose={back} />)
        : (mode === "skill"
          ? <div className="small muted">{kind === "agent" ? "The node's handler runs with its role's bound Skill." : "The node's Task handler runs in the host."}</div>
          : <>
            <SwitchPanel ed={ed} path={path} ro={ro} onCommitted={onCommitted} onClose={back} />
            <button className={`btn small${extract ? " toggle on" : ""}`} aria-pressed={extract} onClick={() => setExtract((x) => !x)} data-testid="cmp-impl-extract"
              title="Move this node into a new child workflow whose interface is its current public ports, and call it here">Create a child from its ports…</button>
            {extract && <ExtractPanel ed={ed} nodes={[path]} ro={ro} onClose={() => setExtract(false)} onCommitted={onCommitted} />}
          </>)}
    </fieldset>
  );
}

/** Use the open workflow as an Agent: its interface decides whether it can be called; then a site of a caller is switched to it. */
export function UseAsAgent({ ed, onDone }: { ed: Editor; onDone: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState<{ key: string; iface?: Iface; error?: string } | null>(null);
  const [items, setItems] = useState<LibItem[] | null>(null);
  const [caller, setCaller] = useState("");
  const [cdef, setCdef] = useState<{ id: string; def: NativeDef } | null>(null);
  const [site, setSite] = useState("");
  const rev = ed.saved?.revision ?? null, key = `${ed.id}@${rev}`;
  useEffect(() => {
    if (!open || rev == null) return;
    let live = true;
    ifaceOf(ed.id, rev).then((iface) => { if (live) setF({ key, iface }); }).catch((e) => { if (live) setF({ key, error: errText(e) }); });
    get<{ items: LibItem[] }>("/library?kind=workflow").then((r) => { if (live) setItems(r.items.filter((i) => i.id !== ed.id && (i.revisions ?? []).length > 0)); }).catch(() => { if (live) setItems([]); });
    return () => { live = false; };
  }, [open, key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!caller) return;
    let live = true;
    get<{ definition: NativeDef | null }>(`/workflows/${cap(caller)}`).then((x) => { if (live && x.definition) setCdef({ id: caller, def: x.definition }); }).catch(() => undefined);
    return () => { live = false; };
  }, [caller]);
  const iface = f && f.key === key ? f.iface : undefined;
  const sites = cdef && cdef.id === caller ? walk(cdef.def.nodes).filter((e) => ["agent", "task", "workflowAgent"].includes(e.node.kind)) : [];
  return (
    <div className="cmp-use" data-testid="cmp-use">
      <button className={`btn${open ? " toggle on" : ""}`} aria-pressed={open} disabled={rev == null} onClick={() => setOpen((o) => !o)} data-testid="cmp-use-agent"
        title={rev == null ? "Publish a revision first" : `Call ${key} from a site of another workflow`}>Use as Agent…</button>
      {open && (
        <div className="wf-fieldset cmp-switch small" data-testid="cmp-use-panel">
          {!f && <div className="muted">Checking the interface…</div>}
          {f?.error && <div className="error-text" role="alert">{f.error}</div>}
          {iface && <div data-testid="cmp-use-eligible" data-eligible={iface.eligible ? "true" : "false"}>{iface.eligible
            ? <>{key} can be called: inputs {fmt(iface.inputs)} · outputs {fmt(iface.outputs)} · returns {iface.returns.join(", ") || "none"}</>
            : <span className="error-text">{key} cannot be used as an Agent: {iface.reason}</span>}</div>}
          {iface?.eligible && rev != null && <>
            <span className="ncv-line">
              <label>Caller
                <select value={caller} onChange={(e) => { setCaller(e.target.value); setSite(""); }} data-testid="cmp-use-caller">
                  <option value="">{items ? "— choose a workflow —" : "Loading…"}</option>
                  {(items ?? []).map((i) => <option key={i.id} value={i.id}>{i.id}</option>)}
                </select>
              </label>
              <label>Site
                <select value={site} disabled={!sites.length} onChange={(e) => setSite(e.target.value)} data-testid="cmp-use-site">
                  <option value="">—</option>
                  {sites.map((s) => <option key={s.path} value={s.path}>{s.path} ({s.node.kind === "workflowAgent" ? refText(refOf(s.node)) : s.node.handler ?? s.node.kind})</option>)}
                </select>
              </label>
            </span>
            {caller && site && <AdoptPanel key={`${caller}|${site}`} caller={caller} site={site.split("/")} child={{ id: ed.id, revision: rev }} onDone={(_r, text) => { setOpen(false); onDone(text); }} />}
          </>}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- Extract as Agent
interface ExtractPreview {
  workflow: string; head: number; nodes: string[]; boundary: { entry: string[]; exit: string[]; inputs: string[]; outputs: string[] };
  interface: { inputs: Record<string, string>; outputs: Record<string, string>; returns: string[] } | null;
  grants: { node: string; role: string; skill: string; grants: string[] }[]; child: NativeDef | null; diagnostics: Diag[]; runnable: boolean; token: string;
  scope?: string | null; callNode?: string | null; callers?: Caller[];
}
export function ExtractPanel({ ed, nodes, ro, onClose, onCommitted }: { ed: Editor; nodes: string[]; ro: boolean; onClose: () => void; onCommitted: Committed }) {
  const [id, setId] = useState("");
  const [call, setCall] = useState("");
  const [pv, setPv] = useState<{ key: string; p: ExtractPreview } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  /** A graph never published, or with unpublished edits, is extracted from its working copy, which is then rewritten here. */
  const working = !ro && !ed.readOnly && (!ed.saved || ed.edited);
  const why = working ? (ed.def.schemaVersion !== 4 ? "A call of a child workflow is a schema 4 node: migrate the graph first." : null) : blocker(ed, ro);
  const key = `${nodes.join(",")}|${id}|${call}|${working ? JSON.stringify(ed.def) : ed.head}`;
  const p = pv && pv.key === key ? pv.p : null;
  const body = () => ({ nodes, id: id.trim(), ...(call.trim() ? { node: call.trim() } : {}), ...(working ? { definition: ed.def } : { revision: ed.head }) });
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
      const r = await post<{ toRevision?: number; created: string[]; caller?: NativeDef; callNode?: string }>(`/library/workflows/${cap(ed.id)}/extract`, { ...body(), ...(working ? {} : { revision: p.head }), token: p.token });
      for (const m of ed.marks) ed.mark(m);
      const made = r.created.join(", ") || `${id}@1`;
      if (working && r.caller) {
        if (ed.run({ def: r.caller, layout: ed.layout, sel: r.callNode })) ed.say({ text: `Extracted ${nodes.join(", ")} as ${made}: ${r.callNode} calls it in the working copy of ${ed.id}: save the draft or publish to keep it.` });
        onClose();
        return;
      }
      onClose();
      await onCommitted(r.toRevision ?? ed.head, `Extracted ${nodes.join(", ")} as ${made}: revision ${r.toRevision} of ${ed.id} calls it.`);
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
      <div className="small" data-testid="cmp-extract-mode" data-working={working ? "true" : "false"}>Moves the nodes {nodes.length ? nodes.map((n) => <code key={n}>{n} </code>) : "(none marked)"} (of one scope: the top level or one Loop body) into a new child workflow (its revision 1) and calls it in their place, {working ? <>in the working copy of {ed.id} (save the draft or publish it to keep the change)</> : <>in the next revision of {ed.id}</>}.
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
              <tr><th>scope</th><td data-testid="cmp-extract-scope">{p.scope || "the top level"}</td></tr>
              {p.callNode && <tr><th>call node</th><td data-testid="cmp-extract-call">{p.callNode}</td></tr>}
            </tbody>
          </table>
          {p.callers && <div className="small"><b>callers of {ed.id}</b> (they keep the revision they pin): <CallersList list={p.callers} test="cmp-extract-callers" /></div>}
          <Diags list={p.diagnostics} />
          {missing.length > 0 && <button className="btn small" disabled={busy || !!why} onClick={() => { for (const m of missing) if (!ed.marks.includes(m)) ed.mark(m); }} data-testid="cmp-extract-add-missing">Mark {missing.join(", ")} too</button>}
          <span className="ncv-line">
            <button className="btn primary" disabled={busy || !!why || !p.runnable} onClick={() => void commit()} data-testid="cmp-extract-commit"
              title={!p.runnable ? "Only an extraction without diagnostics can be committed" : working ? `Store ${id}@1 and call it from the working copy of ${ed.id}` : `Store ${id}@1 and revision ${p.head + 1} of ${ed.id}`}>Commit</button>
          </span>
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- the invocation tree of a run
interface InvVer { data: string; port?: string | null; version: string; seq: number; type?: string; sha256?: string }
interface InvStep { seq: number; kind: string; loop?: string | null; iteration?: number | null; node?: string | null; path?: string | null; outcome?: string | null; note?: string | null }
export interface Inv {
  run: string | null; restricted?: boolean; workflow?: WfRef; status?: string; exitReason?: string | null; depth?: number; path?: string | null;
  return?: { status: string; parentSeq: number; duplicates: number } | null; children: Inv[]; activations?: number;
  operation?: string | null; parent?: string | null; iteration?: number | null; parentIteration?: number | null; activeNode?: string | null;
  inputs?: InvVer[]; returned?: InvVer[]; retries?: number; steps?: InvStep[];
}
const trees = new Map<string, { root: string; tree: Inv }>();
const invDepth = (t: Inv): number => 1 + Math.max(0, ...(t.children ?? []).map(invDepth));
const invFind = (t: Inv, run: string): Inv | null => (t.run === run ? t : (t.children ?? []).reduce<Inv | null>((a, c) => a ?? invFind(c, run), null));
const verText = (v: InvVer) => `${v.port ? `${v.port} → ` : ""}${v.data} v${v.seq}${v.type ? ` (${v.type})` : ""}`;
const runValues = new Map<string, Promise<Map<string, unknown>>>();
/** The values of a run's data versions as the viewer reads them (GET /workflows/runs/{rid}/data?as=), by version id. */
function valuesOf(api: CanvasApi, run: string, viewer: string, version: number): Promise<Map<string, unknown>> {
  const k = `${api.key}|${run}|${viewer}|${version}`;
  if (!runValues.has(k)) runValues.set(k, api.runData(run, viewer)
    .then((r) => new Map(r.versions.map((v) => [v.id, v.value] as [string, unknown]))).catch(() => { runValues.delete(k); return new Map<string, unknown>(); }));
  return runValues.get(k)!;
}
/** The tree of a run's root (GET /workflows/runs/{rid}/invocations?as=); null for a run that called no child. Selecting an
    invocation shows its own run data (`onSelect(run, node)`: the node is the selected invocation itself), the root again with `onSelect(null)`. */
export function InvocationTree({ run, selected, version, viewer, onSelect }: { run: string | null; selected: string | null; version: number; viewer: string; onSelect: (run: string | null, node?: Inv) => void }) {
  const api = useContext(CanvasApiContext);
  const key = run ? `${api.key}|${run}|${version}|${viewer}` : "";
  const [, tick] = useState(0);
  const [err, setErr] = useState<{ key: string; text: string } | null>(null);
  useEffect(() => {
    if (!run || trees.has(key)) return;
    let live = true;
    api.invocations(run, viewer)
      .then((r) => { trees.set(key, { root: r.root, tree: r.tree as Inv }); if (live) tick((n) => n + 1); })
      .catch((e) => { if (live) setErr({ key, text: errText(e) }); });
    return () => { live = false; };
  }, [key, run, viewer]);
  const t = trees.get(key);
  if (err && err.key === key) return <div className="small error-text" data-testid="cmp-invocations-error">The invocation tree could not be loaded — {err.text}</div>;
  if (!t || !(t.tree.children ?? []).length) return null;
  const at = selected ?? t.root;
  const cur = invFind(t.tree, at);
  const row = (x: Inv, d: number, i = 0): React.ReactNode => (
    <li key={x.run ?? `hidden-${d}-${i}`}>
      {x.restricted || !x.run
        ? <span className="small muted" data-testid="cmp-inv-node" data-restricted="true" data-depth={d}>⧉ a child invocation you may not see</span>
        : <button className={`cmp-inv${x.run === at ? " active" : ""}`} aria-pressed={x.run === at} onClick={() => onSelect(x.run === t.root ? null : x.run, x)}
          data-testid="cmp-inv-node" data-run={x.run} data-depth={x.depth ?? d} data-workflow={x.workflow?.id ?? ""} data-status={x.status ?? ""} data-path={x.path ?? ""}>
          <span>⧉ <b>{refName(x.workflow, api)}</b></span>{" "}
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
      {cur && <InvDetails key={`${cur.run}|${viewer}`} x={cur} viewer={viewer} version={version} />}
      {cur && cur.run !== t.root && cur.workflow && <InvCanvas x={cur} />}
    </div>
  );
}
/** The canvas of the selected child invocation: its pinned revision, read-only, on its active (or last) node. */
function InvCanvas({ x }: { x: Inv }) {
  const api = useContext(CanvasApiContext);
  const ref = x.workflow!, k = keyOf(api.key, ref);
  const [st, setSt] = useState<{ key: string; child?: Child; reg?: NRegistry; error?: string } | null>(null);
  const [pick, setPick] = useState<{ key: string; sel: string | null } | null>(null);
  useEffect(() => {
    let live = true;
    loadChild(ref, api).then(async (child) => { const reg = await loadRegistry(child.definition.registry, api); if (live) setSt({ key: k, child, reg }); })
      .catch((e) => { if (live) setSt({ key: k, error: errText(e) }); });
    return () => { live = false; };
  }, [k]); // eslint-disable-line react-hooks/exhaustive-deps
  const ok = st && st.key === k ? st : null;
  const lexical = (p: string | null | undefined) => (p ? p.replace(/\[\d+\]/g, "") : null);
  const steps = x.steps ?? [];
  const focus = lexical(x.activeNode) ?? lexical(steps.length ? steps[steps.length - 1].path ?? steps[steps.length - 1].node : null);
  const sel = pick && pick.key === `${x.run}` ? pick.sel : focus;
  return (
    <div className="cmp-inv-canvas" data-testid="cmp-inv-canvas" data-workflow={ref.id} data-revision={ref.revision} data-run={x.run ?? ""} data-node={sel ?? ""}>
      <div className="small muted">Canvas of {k} for this invocation{focus ? <> · at <code>{focus}</code></> : null}</div>
      {ok?.error && <div className="small error-text">{ok.error}</div>}
      {ok?.child && ok.reg && <GraphPreview def={ok.child.definition} reg={ok.reg} layout={ok.child.layout} sel={sel} onSel={(s) => setPick({ key: `${x.run}`, sel: s && !s.startsWith("data:") ? s : null })} />}
    </div>
  );
}
function InvDetails({ x, viewer, version }: { x: Inv; viewer: string; version: number }) {
  const api = useContext(CanvasApiContext);
  const [vals, setVals] = useState<{ ins: Map<string, unknown>; outs: Map<string, unknown> } | null>(null);
  useEffect(() => {
    if (!x.run) return;
    let live = true;
    // a child's inputs are versions of its own run; what it returned was written into its caller's run
    void Promise.all([valuesOf(api, x.run, viewer, version), x.parent ? valuesOf(api, x.parent, viewer, version) : Promise.resolve(new Map<string, unknown>())])
      .then(([ins, outs]) => { if (live) setVals({ ins, outs }); });
    return () => { live = false; };
  }, [x.run, x.parent, viewer, version]);
  const shown = (m: Map<string, unknown> | undefined, v: InvVer) => (m?.has(v.version) ? ` = ${JSON.stringify(m.get(v.version))}` : "");
  const vers = (l: InvVer[] | undefined, test: string, none: string, m: Map<string, unknown> | undefined) => (
    <td data-testid={test} data-versions={(l ?? []).map((v) => v.version).join(",")}>
      {(l ?? []).length ? (l ?? []).map((v) => <div key={v.version} title={v.sha256 ?? ""} data-testid={`${test}-item`} data-data={v.data} data-version={v.version}
        data-value={m?.has(v.version) ? JSON.stringify(m.get(v.version)) : undefined}>{verText(v)}{shown(m, v)}</div>) : none}
    </td>
  );
  return (
    <table className="lib-kv cmp-inv-details" data-testid="cmp-inv-details" data-run={x.run ?? ""} data-path={x.path ?? ""} data-iteration={x.iteration ?? ""} data-parent-iteration={x.parentIteration ?? ""}>
      <tbody>
        <tr><th>invocation</th><td>{refName(x.workflow, api)} · <span className={`wf-status s-${x.status}`}>{x.status}</span>{x.exitReason ? ` (${x.exitReason})` : ""}</td></tr>
        <tr><th>call path</th><td data-testid="cmp-inv-path">{x.path ?? "the root run"}</td></tr>
        <tr><th>iteration</th><td data-testid="cmp-inv-iteration">{x.parentIteration != null ? `parent iteration ${x.parentIteration}` : "—"}{x.iteration != null ? ` · iteration ${x.iteration}` : ""}</td></tr>
        <tr><th>active node</th><td data-testid="cmp-inv-active">{x.activeNode ?? "none (not running)"}</td></tr>
        <tr><th>inputs</th>{vers(x.inputs, "cmp-inv-inputs", "none (run inputs)", vals?.ins)}</tr>
        <tr><th>returned</th>{vers(x.returned, "cmp-inv-returned", "none", vals?.outs)}</tr>
        <tr><th>retries</th><td data-testid="cmp-inv-retries">{x.retries ?? 0}</td></tr>
        <tr><th>steps</th>
          <td data-testid="cmp-inv-steps" data-count={(x.steps ?? []).length}>
            {(x.steps ?? []).length ? (
              <ol className="cmp-inv-steps">
                {(x.steps ?? []).map((s) => <li key={s.seq} data-testid="cmp-inv-step" data-node={s.path ?? s.node ?? ""} data-kind={s.kind}>{s.kind} {s.path ?? s.node ?? ""}{s.iteration != null ? ` [${s.iteration}]` : ""}{s.outcome ? ` → ${s.outcome}` : ""}{s.note ? ` · ${s.note}` : ""}</li>)}
              </ol>
            ) : "none"}
          </td>
        </tr>
      </tbody>
    </table>
  );
}
