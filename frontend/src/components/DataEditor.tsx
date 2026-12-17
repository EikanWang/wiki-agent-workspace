/* Native workflows (schema 3 / 4) and their Data editor (requirements V7, module 04). The graph shows data nodes next
   to the operations; selecting a data node opens five views: Structure (the type, and a schema-draft compatibility
   preview), Values (versioned inputs and examples, type-directed editors, simulation copies, corrections), Mapping
   (each consumer's selection, previewed by the server-side projection dispatch runs, and Commit binding), History (the
   node's versions across runs and a run comparison) and Lineage (producer, consumers, origin). Observer principals
   ("View as") come from the registry release and are simulated in this single-user host.

   Nothing here knows a particular workflow: nodes and data are read through allNodes / allData (which recurse into
   loops), restricted fields are found by the paths the server lists, and row ids come from the mapping's candidates. */
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { WorkflowLeave } from "./Workflows";
import type React from "react";
import { ApiError, del, get, post } from "../api";
import { chooseAction, confirmAction } from "./Confirm";
import MoreMenu from "./MoreMenu";
import { EditorBar, NativeCanvas, execOf, savesSettled, useCanvasEditor, withAgents } from "./NativeCanvas";
import type { DraftInfo, Source } from "./NativeCanvas";
import { CanvasApiContext } from "./canvasApi";
import { InvocationTree } from "./Composition";
import { documentFormats, DocumentSource } from "./DocumentSource";
import ValidatePanel from "./validate/ValidatePanel";

// --------------------------------------------------------------------------- types
export interface T {
  kind?: string; ref?: string; base?: string; unit?: string; fields?: Field[]; item?: T; key?: string; value?: T;
  values?: string[]; mediaType?: string; revision?: number; visibility?: string;
}
interface Field { id: string; type: T; required?: boolean; nullable?: boolean; visibility?: string; label?: string }
export type Route = string | { node?: string; repeat?: string; exit?: string } | null;
export interface DataRec { type: string; input?: string; literal?: unknown }
export interface Slot { initial?: string; current?: string; feedback?: Record<string, string> }
export interface NNode {
  kind: string; handler?: string; role?: string; skill?: string; entry?: string; iteration?: string; op?: string; maxIterations?: number;
  branch?: string; fork?: string; join?: string; cases?: Record<string, Record<string, string>>; arms?: { id: string; node: string }[];
  in?: Record<string, string>; out?: Record<string, string>; next?: Record<string, Route>;
  nodes?: Record<string, NNode>; data?: Record<string, DataRec>; slots?: Record<string, Slot>; publish?: Record<string, Record<string, string>>;
}
export interface NativeDef {
  schemaVersion: number; id: string; revision: number; registry: string; entry: string; title?: string; returns?: string[];
  data: Record<string, DataRec>; nodes: Record<string, NNode>;
  /** Agents placed directly in this (schema 4) workflow: an Agent node names one as `agent:<id>` (backend native/inline.py) */
  agents?: Record<string, AgentSpec>;
  /** the workflow's shared AGENTS.md files, given to each Agent that inherits them (backend native/inline.py) */
  agentsMd?: { ref?: string; title?: string; text: string }[];
}
/** One Agent placed in a workflow: who it is, what it is told, the model profile and Skill it binds, its typed ports
    and the outcomes it answers with (each lists the output ports it writes). `tools` stays empty: a leaf has none. */
export interface AgentSpec {
  title: string; role?: string; instructions: string; model: { adapter: string; settings?: Record<string, unknown>; from?: string };
  skill?: string; tools?: string[]; access?: { sources?: string[] }; inputs?: Record<string, { type: string; required?: boolean }>; outputs: Record<string, { type: string }>; outcomes: Record<string, string[]>;
  agentsMd?: { inherit?: boolean; files?: { ref?: string; title?: string; text: string }[]; isolate?: boolean };
}
interface NodeEntry { path: string; id: string; node: NNode; loop?: string }
interface Flow { node: string; port: string; data: string; dir: "in" | "out" }
interface Edge { from: string; to?: string; label: string; kind: "forward" | "repeat" | "exit" | "body" }
interface Placement { x: number; y: number; w?: number; h?: number; openW?: number; openH?: number }
export interface DataLayout extends Partial<Placement> { folded?: boolean; pinned?: string[] }
/** The Main flow view's own state (layout only; `view.mode` "focus"): the Loops shown open, the data nodes shown, the
    call nodes expanded inline, and positions of its own. */
export interface FocusLayout { open?: string[]; shown?: string[]; calls?: string[]; nodes?: Record<string, Placement>; data?: Record<string, Placement> }
export interface NLayout { data?: Record<string, DataLayout>; nodes?: Record<string, Placement>; view?: { x?: number; y?: number; zoom?: number; mode?: string; open?: string[] }; calls?: Record<string, { expanded?: boolean }>; focus?: FocusLayout }
export interface Problem { path: string; message: string; code?: string; node?: string; port?: string; edge?: { from?: string; outcome?: string; to?: string }; repair?: string }
export interface HandlerPort { name: string; type: string; label?: string; required?: boolean }
export interface Handler {
  name: string; kind: string; title: string; doc?: string; trusted?: boolean; config?: Record<string, unknown>;
  inputs?: HandlerPort[]; outputs?: HandlerPort[]; outcomes?: string[]; statuses?: string[];
  role?: { id: string; skill: string; package: { root: string; digest: string } };
}
/** `source`: the canvas source (canvasApi.ts) that serves the registry and the children its calls name ("" or absent: the
    workflow engine). `calls`: child workflows a source offers as stencils (a workflowAgent node calling that revision). */
export interface CallStencil { id: string; revision: number; title: string; inputs: { name: string; type: string }[]; outputs: { name: string; type: string }[]; returns: string[] }
export interface NRegistry { release: string; digest: string; family: string; types: Record<string, T>; principals: Record<string, string[]>; handlers: Handler[]; source?: string; calls?: CallStencil[]; latest?: string[] }
/* A consumer port and the projection that serves it. `candidates` are the row ids the source collection (`collection`,
   keyed by `key`) may offer; `requiredIds` is the committed selection, under the name the preview and bindings
   requests use. */
interface Consumer {
  consumer: string; data: string; type: string; projection?: string | null; handler?: string; source?: string; sourceType?: string;
  fields?: { id: string; type: string; visibility: string; required: boolean; included: boolean }[];
  collection?: string; key?: string; candidates?: string[]; requiredIds?: string[];
}
interface StoredValue {
  id: string; name: string; version: number; type: string; sha256: string; origin: string; base: string | null;
  sourceRun: string | null; sourceData: string | null; reason: string | null; created: string; value: unknown; liveEligible: boolean;
}
interface InputInfo { name: string; data: string; type: string; restricted?: string[] }
interface ValuesData { inputs: InputInfo[]; values: StoredValue[] }
export interface Fixture { name: string; workflow: string; title: string; inputs: Record<string, unknown>; native?: boolean }
export interface RunRow { id: string; revision: number; release?: string | null; status: string; fixture: string | null; synthetic: boolean; created: string; errorCode: string | null }
interface RunDetail extends RunRow { output: Record<string, unknown> | null; inputs: Record<string, unknown> | null }
interface DataVersion {
  id: string; seq: number; data: string; type: string; sha256: string; source: string; origin: string; valueRef: string | null;
  producer: { node?: string; port?: string; opId?: string; input?: string; literal?: boolean }; consumers: { node: string; port: string; opId: string }[];
  current: boolean; restricted?: string[]; value: unknown; created: string;
}
interface Invocation { id: string; node: string; role: string; skill: string; outcome: string | null; input: unknown; inputSha256: string | null; loader: Record<string, unknown> | null }
interface RunData {
  run: string; viewer: string; identity: Record<string, unknown> | null; release: { release: string; digest: string } | null;
  bindings: Record<string, { producer: string; projection?: Record<string, unknown> }> | null;
  versions: DataVersion[]; invocations: Invocation[];
}
interface Change { path: string; change: string; a?: unknown; b?: unknown }
interface Compare {
  pins: { pin: string; a: unknown; b: unknown }[]; bindings: { consumer: string; changes: Change[] }[];
  data: { data: string; same: boolean; changes?: Change[] }[];
  firstDifference: ({ data: string } & Change) | null;
  agentInputs: { node: string; same: boolean }[];
}
interface PreviewResult { ok: boolean; value: unknown; diagnostics: Problem[]; fieldCount?: number; itemCount?: number; units?: string[] }
interface DraftResult {
  compatible: boolean; adoption: string; changes: { field: string; change: string; compatible: boolean; message: string }[];
  affected: { path: string }[]; examples: { name: string; version: number; valid: boolean }[];
}
type View = "structure" | "values" | "mapping" | "history" | "lineage";
type Msg = { text: string; error?: boolean } | null;
type OnMsg = (m: Msg) => void;

// --------------------------------------------------------------------------- small helpers
// Object.hasOwn is ES2022 and this project's TypeScript lib is ES2020: the declaration is supplied here.
const hasOwn: (o: object, k: PropertyKey) => boolean = (Object as unknown as { hasOwn: (o: object, k: PropertyKey) => boolean }).hasOwn;
const clone = <V,>(v: V): V => (v === undefined ? v : JSON.parse(JSON.stringify(v)) as V);
const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const asRecord = (v: unknown): Record<string, unknown> => (isObject(v) ? v : {});
const j = (v: unknown) => JSON.stringify(v, null, 2);
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const short = (s: string | null | undefined, n = 12) => (s ? `${s.slice(0, n)}…` : "—");
const testId = (path: string) => `dat-edit-${path.replace(/[^A-Za-z0-9]+/g, "_").replace(/_$/, "")}`;
const query = (o: Record<string, string | number | null | undefined>) => {
  const s = Object.entries(o).filter(([, v]) => v != null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");
  return s ? `?${s}` : "";
};
/** The server's code and message, with each problem's path. */
const errText = (e: unknown): string => {
  if (!(e instanceof ApiError)) return e instanceof Error ? e.message : String(e);
  const ps = Array.isArray(e.details?.problems) ? e.details.problems as Problem[] : [];
  const more = ps.map((p) => `${p.path}: ${p.message}`).filter((p) => !e.message.includes(p));
  return `${e.code}: ${e.message}${more.length ? ` — ${more.join("; ")}` : ""}`;
};
const onKey = (f: () => void) => (e: React.KeyboardEvent) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); f(); }
};

function resolveT(t: T | undefined, types: Record<string, T>): T {
  let r: T = t ?? {};
  for (let i = 0; i < 10 && r.ref; i++) r = hasOwn(types, r.ref) ? types[r.ref] : {};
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

// --------------------------------------------------------------------------- the graph model
/** Every operation of a definition, loop bodies included (a body node's path is `<loop path>/<node id>`). */
function allNodes(def: Pick<NativeDef, "nodes">): NodeEntry[] {
  const out: NodeEntry[] = [];
  const walk = (nodes: Record<string, NNode> | undefined, loop?: string) => {
    for (const [id, node] of Object.entries(nodes ?? {})) {
      if (!isObject(node)) continue;
      const path = loop ? `${loop}/${id}` : id;
      out.push(loop ? { path, id, node, loop } : { path, id, node });
      if (node.kind === "loop") walk(node.nodes, path);
    }
  };
  walk(def.nodes);
  return out;
}
/** Every data node of a definition, keyed like the nodes: a loop's body data is `<loop path>/<data id>`. */
function allData(def: Pick<NativeDef, "nodes" | "data">): Record<string, DataRec> {
  const out: Record<string, DataRec> = {};
  for (const [k, r] of Object.entries(def.data ?? {})) if (isObject(r)) out[k] = r;
  for (const e of allNodes(def)) {
    if (e.node.kind !== "loop") continue;
    for (const [k, r] of Object.entries(e.node.data ?? {})) if (isObject(r)) out[`${e.path}/${k}`] = r;
  }
  return out;
}
/** The key of the data node an id names inside `scope` (a loop path): the innermost enclosing scope that declares it. */
function dataKey(data: Record<string, DataRec>, scope: string | undefined, id: string): string {
  for (let s = scope; s; s = s.includes("/") ? s.slice(0, s.lastIndexOf("/")) : undefined) {
    if (hasOwn(data, `${s}/${id}`)) return `${s}/${id}`;
  }
  return id;
}
/** Every port that reads or writes a data node: `in` / `out`, and a loop's slots, iteration counter and publications. */
function flowsOf(def: NativeDef): Flow[] {
  const data = allData(def);
  const out: Flow[] = [];
  for (const e of allNodes(def)) {
    const n = e.node;
    const add = (dir: "in" | "out", port: string, id: unknown, scope = e.loop) => {
      if (typeof id === "string") out.push({ node: e.path, port, data: dataKey(data, scope, id), dir });
    };
    for (const [p, id] of Object.entries(n.in ?? {})) add("in", p, id);
    if (n.kind === "loop") {
      for (const [s, slot] of Object.entries(n.slots ?? {})) {
        add("in", `slot ${s}`, slot?.initial);
        for (const id of Object.values(slot?.feedback ?? {})) add("in", `slot ${s} feedback`, id, e.path);
        add("out", `slot ${s} current`, slot?.current, e.path);
      }
      for (const [reason, m] of Object.entries(n.publish ?? {})) for (const [p, id] of Object.entries(m ?? {})) add("in", `publish ${reason}.${p}`, id, e.path);
      add("out", "iteration", n.iteration, e.path);
    }
    for (const [p, id] of Object.entries(n.out ?? {})) add("out", p, id);
  }
  return out;
}
/** Every route: `{node}` (or a bare id), `{repeat}`, `{exit: reason}` (drawn to where the loop routes that reason) and a
    loop's way into its body. */
function edgesOf(def: NativeDef): Edge[] {
  const nodes = allNodes(def);
  const paths = new Set(nodes.map((e) => e.path));
  const target = (r: Route | undefined) => (typeof r === "string" ? r : r?.node) || undefined;
  const out: Edge[] = [];
  for (const e of nodes) {
    const scope = e.loop ? `${e.loop}/` : "";
    for (const [oc, r] of Object.entries(e.node.next ?? {})) {
      const to = target(r);
      if (to) out.push({ from: e.path, to: scope + to, label: oc, kind: "forward" });
      else if (isObject(r) && typeof r.repeat === "string") out.push({ from: e.path, to: scope + r.repeat, label: `${oc} ⟲`, kind: "repeat" });
      else if (isObject(r) && typeof r.exit === "string") {
        const loop = nodes.find((x) => x.path === e.loop);
        const next = loop?.node.next ?? {};
        const after = hasOwn(next, r.exit) ? target(next[r.exit]) : undefined;
        out.push({ from: e.path, to: after && loop ? (loop.loop ? `${loop.loop}/` : "") + after : undefined, label: `${oc} ⇥ ${r.exit}`, kind: "exit" });
      } else out.push({ from: e.path, label: oc, kind: "forward" });
    }
    if (e.node.kind === "loop" && typeof e.node.entry === "string") out.push({ from: e.path, to: `${e.path}/${e.node.entry}`, label: "body", kind: "body" });
  }
  return out.map((x) => (x.to && !paths.has(x.to) ? { ...x, to: undefined, label: `${x.label} → ${x.to} ?` } : x));
}
const ICON: Record<string, string> = { agent: "◉", task: "⚙", end: "■", loop: "⟲", decision: "◇", branch: "⑂", merge: "⑃" };

// --------------------------------------------------------------------------- restricted fields, by path
/* The server lists the restricted paths of a type (dotted field ids, `[]` for every row or item, `{}` for every map
   value, "" for the whole value) and leaves a placeholder at each one the viewer may not see. A path is hidden when it
   is listed and the viewer lacks its visibility; the shape of a value never decides it. */
interface Sight { vis: string[]; all: string[] }
const sightOf = (reg: NRegistry, viewer: string): Sight => ({
  vis: hasOwn(reg.principals ?? {}, viewer) ? reg.principals[viewer] : [],
  all: [...new Set(Object.values(reg.principals ?? {}).flat())],
});
const PARTS = /[^.[\]{}]+|\[\]|\{\}/g;
/** The visibility a type itself demands (a type, or a type it refers to, may be restricted as a whole). */
function typeVisibility(t: T | undefined, types: Record<string, T>): string | undefined {
  let r = t;
  for (let i = 0; i < 10 && r; i++) {
    if (r.visibility && r.visibility !== "public") return r.visibility;
    if (!r.ref) return undefined;
    r = hasOwn(types, r.ref) ? types[r.ref] : undefined;
  }
  return undefined;
}
/** The listed paths this viewer may not see, each with the visibility it needs. A path whose visibility the type does
    not tell (the server withheld it) is hidden from every viewer who lacks some visibility of the release. */
function hiddenPaths(t: T | undefined, types: Record<string, T>, restricted: string[] | undefined, sight: Sight): Map<string, string> {
  const out = new Map<string, string>();
  for (const p of restricted ?? []) {
    let cur = t;
    let need = typeVisibility(cur, types);
    for (const part of p.match(PARTS) ?? []) {
      if (need) break;
      const r = resolveT(cur, types);
      if (part === "[]") cur = r.item;
      else if (part === "{}") cur = r.value;
      else {
        const f = (r.fields ?? []).find((x) => x.id === part);
        cur = f?.type;
        if (f?.visibility && f.visibility !== "public") need = f.visibility;
      }
      need = need ?? typeVisibility(cur, types);
    }
    if (need ? !sight.vis.includes(need) : sight.all.some((v) => !sight.vis.includes(v))) out.set(p, need ?? "restricted");
  }
  return out;
}
type Paths = ReadonlySet<string> | ReadonlyMap<string, string>;
/** `value` with each of `paths` replaced by `at(path)`; undefined drops a record field and leaves anything else as it is. */
function mapPaths(value: unknown, t: T | undefined, types: Record<string, T>, paths: Paths, at: (path: string) => unknown, pp = ""): unknown {
  if (paths.size === 0) return value;
  if (paths.has(pp)) return at(pp);
  const r = resolveT(t, types);
  const keep = (x: unknown, v: unknown) => (v === undefined ? x : v);
  if (r.kind === "record" && isObject(value)) {
    const out: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(value)) {
      const f = (r.fields ?? []).find((y) => y.id === k);
      const v = f ? mapPaths(x, f.type, types, paths, at, pp ? `${pp}.${k}` : k) : x;
      if (v !== undefined) out[k] = v;
    }
    return out;
  }
  if ((r.kind === "collection" || r.kind === "list") && Array.isArray(value)) return value.map((x) => keep(x, mapPaths(x, r.item, types, paths, at, `${pp}[]`)));
  if (r.kind === "map" && isObject(value)) return Object.fromEntries(Object.entries(value).map(([k, x]) => [k, keep(x, mapPaths(x, r.value, types, paths, at, `${pp}{}`))]));
  return value;
}
/** A value as text for a read-only view: each hidden path shows a lock instead of the server's placeholder. */
const shown = (value: unknown, t: T, types: Record<string, T>, hidden: Map<string, string>) =>
  mapPaths(value, t, types, hidden, (p) => `🔒 restricted (${hidden.get(p)})`);
/** A value without the given paths (what a viewer who cannot see them sends: a placeholder is not data). */
const without = (value: unknown, t: T, types: Record<string, T>, paths: Paths) => {
  const v = mapPaths(value, t, types, paths, () => undefined);
  return v === undefined ? value : v;
};
/** The artifact references of a value, with the hidden ones marked. */
function artifactsOf(value: unknown, t: T | undefined, types: Record<string, T>, hidden: Map<string, string>, path = "", pp = "", depth = 0): { path: string; ref?: string; version?: number; hidden?: string }[] {
  const r = resolveT(t, types);
  if (depth > 8) return [];
  if (hidden.has(pp)) return r.kind === "artifact" ? [{ path, hidden: hidden.get(pp) }] : [];
  if (r.kind === "artifact") {
    const a = asRecord(value);
    return typeof a.ref === "string" && typeof a.version === "number" ? [{ path, ref: a.ref, version: a.version }] : [];
  }
  if (r.kind === "record" && isObject(value)) {
    return (r.fields ?? []).filter((f) => hasOwn(value, f.id)).flatMap((f) =>
      artifactsOf(value[f.id], f.type, types, hidden, path ? `${path}.${f.id}` : f.id, pp ? `${pp}.${f.id}` : f.id, depth + 1));
  }
  if ((r.kind === "collection" || r.kind === "list") && Array.isArray(value)) return value.flatMap((x, i) => artifactsOf(x, r.item, types, hidden, `${path}[${i}]`, `${pp}[]`, depth + 1));
  if (r.kind === "map" && isObject(value)) return Object.entries(value).flatMap(([k, x]) => artifactsOf(x, r.value, types, hidden, `${path}{${k}}`, `${pp}{}`, depth + 1));
  return [];
}
/** The value at a dotted field path (a mapping's `collection`). */
function valueAt(v: unknown, path: string): unknown {
  let cur = v;
  for (const k of path.split(".")) {
    if (!isObject(cur) || !hasOwn(cur, k)) return undefined;
    cur = cur[k];
  }
  return cur;
}

// --------------------------------------------------------------------------- loading and unsaved drafts
const IDLE = { data: null, error: null, ready: false };
/** The result of `fn` for the current `key` only: a response that arrives for an earlier key (another viewer, revision or
    run) is dropped, and nothing loaded for an earlier key is shown. `tick` reloads without hiding the current result. */
function useLoad<V>(key: string | null, tick: number, fn: (signal: AbortSignal) => Promise<V>, onError?: (e: unknown) => void): { data: V | null; error: string | null; ready: boolean } {
  const [st, setSt] = useState<{ key: string; data: V | null; error: string | null; ready: boolean } | null>(null);
  const f = useRef(fn);
  f.current = fn;
  const err = useRef(onError);
  err.current = onError;
  useEffect(() => {
    if (key == null) return;
    const ac = new AbortController();
    f.current(ac.signal).then((data) => { if (!ac.signal.aborted) setSt({ key, data, error: null, ready: true }); })
      .catch((e) => { if (!ac.signal.aborted) { setSt({ key, data: null, error: errText(e), ready: true }); err.current?.(e); } });
    return () => ac.abort();
  }, [key, tick]);
  return st && st.key === key ? st : IDLE;
}
/** A request counter for the requests an event starts: `current(n)` is false once a later one (or `next()`) superseded it. */
function useSeq() {
  const n = useRef(0);
  return useMemo(() => ({ next: () => ++n.current, current: (x: number) => n.current === x }), []);
}

type Leave = "viewer" | "revision" | "node" | "view" | "tab";
/** An unsaved draft: what it is, what loses it, and how to save or drop it. */
interface Dirty { label: string; lost: Leave[]; save?: () => Promise<boolean>; discard: () => void }
interface Guard { set: (id: string, d: Dirty | null) => void; leave: (kind: Leave, what: string, action: () => void) => Promise<void>; any: () => boolean }
const GuardContext = createContext<Guard>({ set: () => undefined, leave: async (_k, _w, action) => action(), any: () => false });
function useGuard(): Guard {
  const drafts = useRef(new Map<string, Dirty>());
  return useMemo<Guard>(() => ({
    set: (id, d) => { if (d) drafts.current.set(id, d); else drafts.current.delete(id); },
    any: () => drafts.current.size > 0,
    leave: async (kind, what, action) => {
      const ds = [...drafts.current.values()].filter((d) => d.lost.includes(kind));
      if (ds.length === 0) { action(); return; }
      const saves = ds.every((d) => d.save);
      const k = await chooseAction({
        title: "Unsaved changes",
        message: `${what} would lose ${ds.map((d) => d.label).join(" and ")}.`,
        actions: [{ key: "discard", label: "Discard", danger: true }, ...(saves ? [{ key: "save", label: "Save", hint: "Save, then continue" }] : [])],
      });
      if (k === "save") {
        for (const d of ds) if (!(await d.save?.())) return;
        action();
      } else if (k === "discard") {
        ds.forEach((d) => d.discard());
        action();
      }
    },
  }), []);
}
/** Registers a draft while it is unsaved (pass null when there is nothing to lose). */
function useDirty(id: string, d: Dirty | null, own?: Guard) {
  const ctx = useContext(GuardContext);
  const g = own ?? ctx;
  useEffect(() => {
    g.set(id, d);
    return () => g.set(id, null);
  });
}

// --------------------------------------------------------------------------- type-directed value editors
/* An editor never invents data. A field is absent, null or a value, and the three stay apart: zero, false, "" and []
   are values. A new scalar starts unset (nothing is written until something is entered), a stored value of the wrong
   kind is shown as it is with an "invalid" marker, and a path the viewer may not see shows a lock and no control. */
export interface EdCtx { types: Record<string, T>; hidden: Map<string, string>; viewer: string; onError: (path: string, bad: boolean) => void }
interface EdProps { t: T | undefined; value: unknown; onChange: (v: unknown) => void; path: string; pp: string; ctx: EdCtx; name: string; required?: boolean }

/** What "+ add" writes: an empty container or document. A scalar, an enumeration and an artifact have no neutral value. */
function blank(t: T | undefined, types: Record<string, T>): unknown {
  const r = resolveT(t, types);
  switch (r.kind) {
    case "record": case "map": return {};
    case "collection": case "list": return [];
    case "document": return { mediaType: r.mediaType, text: "" };
    default: return undefined;
  }
}
const kindOf = (v: unknown) => (v === null ? "null" : Array.isArray(v) ? "a list" : typeof v === "object" ? "an object" : `a ${typeof v}`);
function mismatch(v: unknown, r: T, types: Record<string, T>): string | null {
  const ok = r.kind === "scalar" ? typeof v === (r.base === "string" ? "string" : r.base === "boolean" ? "boolean" : "number")
    : r.kind === "enum" ? typeof v === "string"
      : r.kind === "collection" || r.kind === "list" ? Array.isArray(v)
        : r.kind === "record" || r.kind === "map" || r.kind === "document" || r.kind === "artifact" ? isObject(v) : true;
  return ok ? null : `expected ${label(r, types)}, found ${kindOf(v)}`;
}
function parseNumber(text: string): { n?: number; error?: string } {
  const s = text.trim();
  if (s === "") return { error: "a number is needed (remove the field to leave it absent)" };
  if (!/^-?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$/.test(s)) return { error: `“${s}” is not a number` };
  const n = Number(s);
  return Number.isFinite(n) ? { n } : { error: `“${s}” is not a finite number` };
}
const Invalid = ({ tid, children }: { tid: string; children: React.ReactNode }) => <span className="dat-mark invalid" role="alert" data-testid={`${tid}_invalid`}>invalid: {children}</span>;
const Required = ({ tid }: { tid: string }) => <span className="dat-mark required" data-testid={`${tid}_required`}>required</span>;
/** Reports an input's error to the form that owns the draft (which then refuses to save) for as long as it lasts. */
function useReport(ctx: EdCtx, path: string, error: string | null) {
  const { onError } = ctx;
  useEffect(() => {
    onError(path, !!error);
    return () => onError(path, false);
  }, [onError, path, error]);
}

/** A number as the text being typed: parsed on every change and on blur, and only a finite number is ever written. */
function NumberInput({ value, onChange, unit, tid, path, ctx, name, required }: { value: unknown; onChange: (v: unknown) => void; unit?: string; tid: string; path: string; ctx: EdCtx; name: string; required?: boolean }) {
  const [text, setText] = useState(typeof value === "number" ? String(value) : "");
  useEffect(() => {
    // the value changed underneath (a row was removed, a source was chosen): show it
    setText((s) => (parseNumber(s).n === value ? s : typeof value === "number" ? String(value) : ""));
  }, [value]);
  const p = parseNumber(text);
  const unset = value === undefined && text.trim() === "";
  const error = unset ? null : p.error ?? null;
  useReport(ctx, path, error);
  return (
    <span className="dat-scalar">
      <input value={text} inputMode="decimal" placeholder={unset ? "(unset)" : ""} aria-label={name} aria-invalid={!!error} data-testid={tid}
        onChange={(e) => { const s = e.target.value; setText(s); const q = parseNumber(s); if (q.n !== undefined && q.n !== value) onChange(q.n); }}
        onBlur={() => { if (p.n !== undefined) setText(String(p.n)); }} />
      {unit && <span className="muted small">{unit}</span>}
      {unset && required && <Required tid={tid} />}
      {error && <span className="dat-mark invalid" role="alert" data-testid={`${tid}_error`}>{error}{typeof value === "number" ? ` · still ${value}` : ""}</span>}
    </span>
  );
}

function ArtifactInput({ value, onChange, tid, path, ctx, name, required }: { value: unknown; onChange: (v: unknown) => void; tid: string; path: string; ctx: EdCtx; name: string; required?: boolean }) {
  const a = asRecord(value);
  const [ref, setRef] = useState(typeof a.ref === "string" ? a.ref : "");
  const [ver, setVer] = useState(typeof a.version === "number" ? String(a.version) : "");
  useEffect(() => {
    setRef((s) => (typeof a.ref === "string" && a.ref !== s.trim() ? a.ref : s));
    setVer((s) => (typeof a.version === "number" && String(a.version) !== s.trim() ? String(a.version) : s));
  }, [a.ref, a.version]);
  const unset = value === undefined && !ref.trim() && !ver.trim();
  const error = unset ? null : !ref.trim() ? "an artifact needs a reference" : !/^[1-9]\d*$/.test(ver.trim()) ? "an artifact version is a whole number from 1" : null;
  useReport(ctx, path, error);
  const set = (r: string, v: string) => {
    setRef(r);
    setVer(v);
    if (r.trim() && /^[1-9]\d*$/.test(v.trim()) && (r.trim() !== a.ref || Number(v) !== a.version)) onChange({ ref: r.trim(), version: Number(v) });
  };
  return (
    <span className="dat-artifact" data-testid={tid}>
      <input value={ref} placeholder="reference" aria-label={`${name}: artifact reference`} onChange={(e) => set(e.target.value, ver)} data-testid={`${tid}_ref`} />
      <span className="muted small">@</span>
      <input value={ver} inputMode="numeric" placeholder="version" aria-label={`${name}: artifact version`} aria-invalid={!!error} onChange={(e) => set(ref, e.target.value)} style={{ width: 64 }} data-testid={`${tid}_version`} />
      {typeof a.sha256 === "string" && <code className="small" title={a.sha256}>sha256 {short(a.sha256)}</code>}
      {unset && required && <Required tid={tid} />}
      {error && <span className="dat-mark invalid" role="alert" data-testid={`${tid}_error`}>{error}{typeof a.ref === "string" ? ` · still ${a.ref}@${String(a.version)}` : ""}</span>}
    </span>
  );
}

/** A typed value form (absent, null and every scalar kept distinct); also used by Agent Studio's Type editor. */
export function ValueEditor(props: EdProps): React.ReactElement {
  const { t, value, onChange, path, pp, ctx, name, required } = props;
  const { types } = ctx;
  const r = resolveT(t, types);
  const tid = testId(path);
  const [pending, setPending] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const [key, setKey] = useState("");
  const hid = ctx.hidden.get(pp);
  if (hid !== undefined) return <span className="muted small dat-locked" data-testid={tid} data-restricted={hid}>🔒 restricted ({hid}): not visible as {ctx.viewer}</span>;
  const scalarish = blank(r, types) === undefined;
  if (value === null || (value !== undefined && mismatch(value, r, types))) {
    return (
      <span className="dat-scalar" data-testid={tid}>
        <code className="small">{JSON.stringify(value)}</code>
        <Invalid tid={tid}>{value === null ? "null is not allowed here" : mismatch(value, r, types)}</Invalid>
        {!scalarish && <button className="btn small" onClick={() => onChange(blank(r, types))} data-testid={`${tid}_replace`}>Replace with an empty {r.kind}</button>}
      </span>
    );
  }
  if (value === undefined && !scalarish) {
    return (
      <span className="dat-scalar" data-testid={tid}>
        <span className="muted small">unset</span>{required && <Required tid={tid} />}
        <button className="btn small" onClick={() => onChange(blank(r, types))} data-testid={`${tid}_set`}>+ set</button>
      </span>
    );
  }
  switch (r.kind) {
    case "scalar": {
      if (r.base === "boolean") {
        return (
          <span className="dat-scalar">
            <select value={value === undefined ? "" : String(value)} aria-label={name} onChange={(e) => { if (e.target.value) onChange(e.target.value === "true"); }} data-testid={tid}>
              {value === undefined && <option value="">(unset)</option>}
              <option value="true">true</option>
              <option value="false">false</option>
            </select>
            {value === undefined && required && <Required tid={tid} />}
          </span>
        );
      }
      if (r.base !== "string") return <NumberInput value={value} onChange={onChange} unit={r.unit} tid={tid} path={path} ctx={ctx} name={name} required={required} />;
      return (
        <span className="dat-scalar">
          <input value={typeof value === "string" ? value : ""} placeholder={value === undefined ? "(unset)" : ""} aria-label={name} onChange={(e) => onChange(e.target.value)} data-testid={tid} />
          {r.unit && <span className="muted small">{r.unit}</span>}
          {value === undefined && <button className="btn small" onClick={() => onChange("")} title="An empty text is a value, not an absent field" data-testid={`${tid}_empty`}>set ""</button>}
          {value === undefined && required && <Required tid={tid} />}
        </span>
      );
    }
    case "enum": {
      const known = typeof value === "string" && (r.values ?? []).includes(value);
      return (
        <span className="dat-scalar">
          <select value={typeof value === "string" ? value : ""} aria-label={name} onChange={(e) => { if (e.target.value !== "") onChange(e.target.value); }} data-testid={tid}>
            {value === undefined && <option value="">(unset)</option>}
            {typeof value === "string" && !known && <option value={value}>{value}</option>}
            {(r.values ?? []).map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
          {value === undefined && required && <Required tid={tid} />}
          {typeof value === "string" && !known && <Invalid tid={tid}>not one of {(r.values ?? []).join(" | ")}</Invalid>}
        </span>
      );
    }
    case "record": {
      const rec = asRecord(value);
      const drop = (id: string) => { const c = { ...rec }; delete c[id]; onChange(c); };
      return (
        <div className="dat-record" data-testid={tid} role="group" aria-label={name}>
          {(r.fields ?? []).map((f) => {
            const fp = pp ? `${pp}.${f.id}` : f.id;
            const ftid = testId(`${path}.${f.id}`);
            const fname = f.label ?? f.id;
            const has = hasOwn(rec, f.id);
            const v = rec[f.id];
            const locked = ctx.hidden.has(fp);
            const fr = resolveT(f.type, types);
            const direct = blank(fr, types) === undefined;
            const open = !has && direct && (!!f.required || pending.includes(f.id));
            const add = () => { const b = blank(fr, types); if (b !== undefined) onChange({ ...rec, [f.id]: b }); else { setPending([...pending, f.id]); if (has) drop(f.id); } };
            return (
              <div key={f.id} className="dat-field" data-field={f.id} data-state={!has ? "absent" : v === null ? "null" : "value"}>
                <span className="dat-field-name" title={`${f.id}: ${label(f.type, types)}`}>{fname}{f.required ? " *" : ""}{f.visibility && f.visibility !== "public" ? ` 🔒${f.visibility}` : ""}</span>
                {locked ? <span className="muted small dat-locked" data-testid={ftid} data-restricted={ctx.hidden.get(fp)}>🔒 restricted ({ctx.hidden.get(fp)}): not visible as {ctx.viewer}; it is kept as it is</span>
                  : has && v === null ? <>
                    <code className="small" data-testid={ftid}>null</code>
                    {!f.nullable && <Invalid tid={ftid}>null is stored, and this field is not nullable</Invalid>}
                    <button className="btn small" onClick={add} title="Replace null with a value" data-testid={`${ftid}_add`}>set a value</button>
                  </>
                    : has || open ? <ValueEditor t={f.type} value={v} path={`${path}.${f.id}`} pp={fp} ctx={ctx} name={fname} required={f.required}
                      onChange={(nv) => { setPending((p) => p.filter((x) => x !== f.id)); onChange({ ...rec, [f.id]: nv }); }} />
                      : <>
                        <span className="muted small" data-testid={ftid}>absent</span>{f.required && <Required tid={ftid} />}
                        <button className="btn small" onClick={add} data-testid={`${ftid}_add`} aria-label={`Add ${fname}`}>+ add</button>
                      </>}
                {!locked && f.nullable && !(has && v === null) && <button className="btn small" onClick={() => { setPending((p) => p.filter((x) => x !== f.id)); onChange({ ...rec, [f.id]: null }); }}
                  title="Store null (not the same as an absent field)" data-testid={`${ftid}_null`} aria-label={`Set ${fname} to null`}>null</button>}
                {!locked && !f.required && (has || open) && <button className="btn small" onClick={() => { setPending((p) => p.filter((x) => x !== f.id)); if (has) drop(f.id); }}
                  title="Remove the field: absent, which is neither null nor an empty value" data-testid={`${ftid}_remove`} aria-label={`Remove ${fname}`}>✕</button>}
                {!locked && f.required && has && (v === null || mismatch(v, fr, types)) && direct && <button className="btn small" onClick={() => drop(f.id)} data-testid={`${ftid}_remove`} aria-label={`Clear ${fname}`}>Clear</button>}
              </div>
            );
          })}
        </div>
      );
    }
    case "collection": case "list": {
      const items = Array.isArray(value) ? value : [];
      const ir = resolveT(r.item, types);
      const unit = r.kind === "collection" ? "row" : "item";
      const keys = r.kind === "collection" && r.key ? items.map((x) => JSON.stringify(asRecord(x)[r.key as string])) : [];
      const twice = (i: number) => keys[i] !== undefined && keys.indexOf(keys[i]) !== i;
      return (
        <div className="dat-collection" data-testid={tid} role="group" aria-label={name}>
          {items.length === 0 && !adding && <span className="muted small">empty ({unit}s: 0)</span>}
          {items.map((it, i) => (
            <div key={i} className="dat-row" data-testid={`${tid}_row`}>
              <ValueEditor t={r.item} value={it} path={`${path}[${i}]`} pp={`${pp}[]`} ctx={ctx} name={`${name} ${unit} ${i + 1}`} required onChange={(v) => onChange(items.map((x, k) => (k === i ? v : x)))} />
              <button className="btn small" onClick={() => onChange(items.filter((_, k) => k !== i))} title={`Remove the ${unit}`} aria-label={`Remove ${name} ${unit} ${i + 1}`} data-testid={`${tid}_${i}_remove`}>✕</button>
              {twice(i) && <Invalid tid={`${tid}_${i}`}>the {r.key} of this row is already used by row {keys.indexOf(keys[i]) + 1}</Invalid>}
            </div>
          ))}
          {adding && (
            <div className="dat-row">
              <ValueEditor t={r.item} value={undefined} path={`${path}[${items.length}]`} pp={`${pp}[]`} ctx={ctx} name={`${name} new ${unit}`} required onChange={(v) => { setAdding(false); onChange([...items, v]); }} />
              <button className="btn small" onClick={() => setAdding(false)} aria-label={`Cancel the new ${unit}`}>✕</button>
            </div>
          )}
          <button className="btn small" disabled={adding} onClick={() => { const b = blank(ir, types); if (b === undefined) setAdding(true); else onChange([...items, b]); }} data-testid={`${tid}_append`}>+ append {unit}</button>
        </div>
      );
    }
    case "map": {
      const m = asRecord(value);
      const k = key.trim();
      const dup = k !== "" && (hasOwn(m, k) || pending.includes(k));
      const addKey = () => {
        if (!k || dup) return;
        const b = blank(r.value, types);
        if (b === undefined) setPending([...pending, k]); else onChange({ ...m, [k]: b });
        setKey("");
      };
      return (
        <div className="dat-map" data-testid={tid} role="group" aria-label={name}>
          {Object.keys(m).length === 0 && pending.length === 0 && <span className="muted small">empty (entries: 0)</span>}
          {[...Object.keys(m), ...pending.filter((x) => !hasOwn(m, x))].map((ek) => (
            <div key={ek} className="dat-row" data-testid={`${tid}_entry`} data-key={ek}>
              <code>{ek}</code>
              <ValueEditor t={r.value} value={hasOwn(m, ek) ? m[ek] : undefined} path={`${path}.${ek}`} pp={`${pp}{}`} ctx={ctx} name={`${name} ${ek}`} required
                onChange={(nv) => { setPending((p) => p.filter((x) => x !== ek)); onChange({ ...m, [ek]: nv }); }} />
              <button className="btn small" onClick={() => { setPending((p) => p.filter((x) => x !== ek)); if (hasOwn(m, ek)) { const c = { ...m }; delete c[ek]; onChange(c); } }}
                aria-label={`Remove ${name} entry ${ek}`} data-testid={`${tid}_${ek}_remove`}>✕</button>
            </div>
          ))}
          <div className="dat-row">
            <input value={key} placeholder="new key" aria-label={`${name}: new key`} aria-invalid={dup} onChange={(e) => setKey(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addKey(); } }} data-testid={`${tid}_key`} />
            <button className="btn small" disabled={!k || dup} onClick={addKey} data-testid={`${tid}_add`}>+ entry</button>
            {dup && <span className="dat-mark invalid" role="alert" data-testid={`${tid}_key_error`}>the key “{k}” is already there</span>}
          </div>
        </div>
      );
    }
    case "document": {
      const doc = asRecord(value);
      const wrong = doc.mediaType !== r.mediaType;
      return (
        <div className="dat-doc">
          <span className="muted small">{documentFormats.get(r.mediaType ?? "") ?? "Document"} source · <code data-testid={`${tid}_media`}>{String(doc.mediaType ?? "(none)")}</code></span>
          {wrong && <span><Invalid tid={tid}>the type requires {String(r.mediaType)}</Invalid> <button className="btn small" onClick={() => onChange({ ...doc, mediaType: r.mediaType })} data-testid={`${tid}_media_fix`}>Use {String(r.mediaType)}</button></span>}
          {typeof doc.text === "string" || !hasOwn(doc, "text")
            ? <DocumentSource media={r.mediaType ?? ""} text={typeof doc.text === "string" ? doc.text : ""} label={`${name}: text`} onChange={(text) => onChange({ ...doc, text })} test={tid} />
            : <span data-testid={tid}><code className="small">{JSON.stringify(doc.text)}</code> <Invalid tid={`${tid}_text`}>the text is {kindOf(doc.text)}</Invalid> <button className="btn small" onClick={() => onChange({ ...doc, text: "" })}>Replace with an empty text</button></span>}
        </div>
      );
    }
    case "artifact":
      return <ArtifactInput value={value} onChange={onChange} tid={tid} path={path} ctx={ctx} name={name} required={required} />;
    default:
      return <span data-testid={tid}><code className="small">{JSON.stringify(value)}</code> <span className="muted small">({label(t, types)}: no editor for this kind of type)</span></span>;
  }
}

export function TypeTree({ t, types, depth = 0 }: { t: T | undefined; types: Record<string, T>; depth?: number }): React.ReactElement | null {
  const r = resolveT(t, types);
  if (depth > 6) return null;
  if (r.kind === "collection" || r.kind === "list") return <TypeTree t={r.item} types={types} depth={depth + 1} />;
  if (r.kind === "map") return <TypeTree t={r.value} types={types} depth={depth + 1} />;
  if (r.kind !== "record") return null;
  return (
    <ul className="dat-tree">
      {(r.fields ?? []).map((f) => (
        <li key={f.id} data-testid="dat-type-field" data-field={f.id}>
          <code>{f.id}</code> <span className="muted small">{f.label ? `${f.label} · ` : ""}{label(f.type, types)}</span>
          {f.required && <span className="dat-tag">required</span>}
          {f.nullable && <span className="dat-tag">nullable</span>}
          {f.visibility && f.visibility !== "public" && <span className="dat-tag restricted">🔒 {f.visibility}</span>}
          <TypeTree t={f.type} types={types} depth={depth + 1} />
        </li>
      ))}
    </ul>
  );
}

// --------------------------------------------------------------------------- the view
interface Loaded { id: string; src: Source; revs: { revision: number; source: string; created: string }[]; reg: NRegistry; problems: Problem[] }
/** The inputs of the next run, as far as they were chosen: kept above the tabs (so a tab change keeps them) and tied to
    the viewer who typed them. */
interface RunDraft { viewer: string; fixture?: string; src: Record<string, string>; typed: Record<string, unknown> }
const TABS = { design: "Design", json: "JSON", runs: "Runs", validate: "Validate" } as const;
type Tab = keyof typeof TABS;

export default function NativeWorkflowView({ id, onChanged, onDeleted, leaveRef, shown }: {
  id: string; onChanged: () => void; onDeleted: () => void; leaveRef?: WorkflowLeave; shown?: boolean;
}) {
  const [st, setSt] = useState<Loaded | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("design");
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [fixtures, setFixtures] = useState<Fixture[]>([]);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [runDraft, setRunDraft] = useState<RunDraft | null>(null);
  const guard = useGuard();
  useLayoutEffect(() => {
    if (!leaveRef) return;
    leaveRef.current = { dirty: guard.any, leave: (proceed) => void guard.leave("revision", `Leaving ${id}`, proceed) };
    return () => { leaveRef.current = null; };
  }, [guard, id, leaveRef]);
  const seq = useSeq();
  const runSeq = useSeq();
  const capi = useContext(CanvasApiContext);
  const base = `/workflows/${encodeURIComponent(id)}`;

  const load = useCallback(async (revision?: number) => {
    const n = seq.next();
    try {
      await savesSettled(capi, id); // with the saves of a canvas of it closed a moment ago
      const r = await get<{ definition: NativeDef | null; layout: NLayout | null; revisions: Loaded["revs"]; errors: Problem[]; draft?: DraftInfo | null }>(`${base}${query({ revision })}`);
      // a workflow that was never published is only its draft
      const registry = r.definition?.registry ?? r.draft?.definition.registry;
      if (!registry) throw new Error("the workflow has neither a saved revision nor a draft");
      const [g, m, rr] = await Promise.all([
        get<NRegistry>(`/workflows/registry${query({ release: registry })}`),
        get<{ fixtures: Fixture[] }>("/workflows"),
        get<{ runs: RunRow[] }>(`/workflows/runs/list${query({ workflow: id })}`),
      ]);
      if (!seq.current(n)) return;
      runSeq.next();
      const revs = r.revisions ?? [];
      setSt({ id, src: { stamp: n, id, saved: r.definition, layout: r.layout ?? {}, draft: r.draft ?? null, head: Math.max(0, ...revs.map((x) => x.revision)) }, revs, reg: g, problems: r.definition ? r.errors ?? [] : [] });
      setFixtures((m.fixtures ?? []).filter((f) => f.native));
      setRuns(rr.runs);
      setRun((x) => (x && rr.runs.some((y) => y.id === x) ? x : rr.runs[0]?.id ?? null));
    } catch (e) {
      if (seq.current(n)) setMsg({ text: `The workflow could not be loaded — ${errText(e)}`, error: true });
    }
  }, [id, base, seq, runSeq, capi]);
  useEffect(() => {
    setSt(null); setSel(null); setRun(null); setRuns([]); setMsg(null); setTab("design"); setRunDraft(null);
    void load();
  }, [load]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (guard.any()) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [guard]);

  const loaded = st && st.id === id ? st : null;
  // the working copy lives above the tabs: a tab change keeps the edits, the history and the selection
  const ed = useCanvasEditor(loaded?.src ?? null, { select: setSel, onMsg: setMsg, reload: (revision) => void load(revision), onChanged, onDeleted });
  const viewers = Object.keys(loaded?.reg.principals ?? {});
  const viewer = pick && viewers.includes(pick) ? pick : viewers[0] ?? "";
  const draft = runDraft && runDraft.viewer === viewer ? runDraft : null;
  useDirty("run-inputs", draft && Object.keys(draft.typed).length > 0
    ? { label: "the run inputs typed on the Runs tab", lost: ["viewer", "revision"], discard: () => setRunDraft(null) } : null, guard);
  const edNow = useRef(ed);
  edNow.current = ed;
  const copyMark = () => { const e = edNow.current; return e ? JSON.stringify([e.def, e.layout]) : null; };
  useDirty("canvas", ed?.dirty ? { label: "the graph changes that are neither published nor saved as a draft", lost: ["revision"], save: ed.saveDraft, discard: () => undefined } : null, guard);

  if (!loaded || !ed) return <div className="agentsys-view"><div className={msg?.error ? "error-text" : "muted"} style={{ padding: 12 }} data-testid="wf-msg" role="status">{msg?.text ?? "Loading…"}</div></div>;
  const { reg, revs, problems } = loaded;
  const def = ed.def, saved = ed.saved, exec = execOf(ed);

  const reloadRuns = async () => {
    const n = runSeq.next();
    const rr = await get<{ runs: RunRow[] }>(`/workflows/runs/list${query({ workflow: id })}`);
    if (runSeq.current(n)) setRuns(rr.runs);
  };
  const remove = async () => {
    if (!(await confirmAction({ title: `Delete ${id}?`, message: `Delete the workflow ${id}, all its revisions and its draft? Its runs stay (each kept the revision it ran).`, confirmLabel: "Delete workflow" }))) return;
    try {
      await del(base);
      onDeleted();
    } catch (e) {
      setMsg({ text: `The workflow was not deleted — ${errText(e)}`, error: true });
    }
  };
  const exportIt = async () => {
    if (!saved) return;
    try {
      const r = await get<{ project: Record<string, unknown> }>(`${base}/export${query({ revision: saved.revision })}`);
      const url = URL.createObjectURL(new Blob([JSON.stringify(r.project, null, 2)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${id}-r${saved.revision}.project.json`;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setMsg({ text: `The export failed — ${errText(e)}`, error: true });
    }
  };
  const start = async (body: Record<string, unknown>) => {
    if (!saved) return false;
    setMsg(null);
    try {
      const r = await post<RunRow>(`${base}/runs?wait=true`, { mode: "fixture", revision: saved.revision, ...body });
      await reloadRuns().catch((e) => setMsg({ text: `The run list was not reloaded — ${errText(e)}`, error: true }));
      setRun(r.id);
      setVersion((v) => v + 1);
      setMsg({ text: `run ${r.id.slice(0, 8)} on revision ${r.revision}: ${r.status}${r.errorCode ? ` (${r.errorCode})` : ""}`, error: r.status === "failed" });
      onChanged();
      return true;
    } catch (e) {
      setMsg({ text: `The run was not started — ${errText(e)}`, error: true });
      return false;
    }
  };
  const committed = async (rev: number, text: string) => { setMsg({ text }); await load(rev); onChanged(); };
  return (
    <GuardContext.Provider value={guard}>
      <div className="agentsys-view wf-view dat-view" data-testid="wf-view" data-native="true" data-draft={ed.draft ? "true" : "false"} data-saved={saved ? saved.revision : ""}>
        <div className="agentsys-head wf-bar" role="toolbar" aria-label="Workflow">
          <span className="agentsys-name wf-title" data-testid="wf-title">{def.title || def.id}</span>
          <div className="agentsys-tabs" role="tablist" aria-label="Workflow views">
            {(Object.keys(TABS) as Tab[]).map((t) => (
              <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => { if (t !== tab) void guard.leave("tab", `Opening ${TABS[t]}`, () => setTab(t)); }} data-testid={`wf-tab-${t}`}>{TABS[t]}</button>
            ))}
          </div>
          <label className="muted small">revision{" "}
            <select value={saved?.revision ?? ""} onChange={(e) => { const r = Number(e.target.value); void guard.leave("revision", "Opening another revision", () => void load(r)); }} data-testid="wf-revision"
              disabled={!saved} title={saved ? "Open an earlier revision (runs pin the revision they started on)" : "This workflow was never published: it has no revision yet"}>
              {!saved && <option value="">none (draft)</option>}
              {saved && !revs.some((r) => r.revision === saved.revision) && <option value={saved.revision}>{saved.revision}</option>}
              {revs.map((r) => <option key={r.revision} value={r.revision}>{r.revision} ({r.source})</option>)}
            </select>
          </label>
          {viewers.length > 0 && (
            <label className="muted small wf-viewer" title={`Simulated observer principals of ${reg.release}: ${viewers.map((v) => `${v} reads ${reg.principals[v].join(" + ")} fields`).join("; ")}. An agent only ever receives the inputs bound to its ports.`}>
              View as{" "}
              <select value={viewer} onChange={(e) => { const v = e.target.value; void guard.leave("viewer", `Viewing as ${v}`, () => setPick(v)); }} data-testid="dat-viewer">
                {viewers.map((v) => <option key={v} value={v}>{v}</option>)}
              </select>
              <span className="dat-tag" title="This single-user host simulates the observer principals">simulated</span>
            </label>
          )}
          <span className={`agentsys-save ${msg?.error ? "error" : ""} small`} data-testid="wf-msg" role="status" aria-live="polite" data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>
          <MoreMenu float className="anchored" testId="wf-more" title="Registry, export and delete">
            <span className="muted small" data-testid="wf-release" title={`manifest digest ${reg.digest}`}>schema {def.schemaVersion} · registry <code>{def.registry}</code></span>
            <button className="btn small" disabled={!saved} onClick={() => void exportIt()} data-testid="wf-export" title={saved ? `Export revision ${saved.revision} as a project file` : "Nothing to export: publish the draft as a revision first"}>Export</button>
            <button className="btn small danger" onClick={() => void remove()} data-testid="wf-delete">Delete</button>
          </MoreMenu>
        </div>
        <EditorBar ed={ed} />
        {problems.length > 0 && <ul className="wf-problems" data-testid="wf-problems">{problems.map((p, i) => <li key={i} className="error-text"><code>{p.path}</code> {p.message}</li>)}</ul>}
        {tab === "design" && (
          <NativeCanvas shown={shown} ed={ed} reg={reg} sel={sel} onSel={(k) => { if (k !== sel) void guard.leave("node", "Selecting another node", () => setSel(k)); }} viewer={viewer} fixtures={fixtures}
            runs={runs} run={run} setRun={setRun} onCommitted={committed}
            dataEditor={(key) => (saved && hasOwn(allData(saved), key)
              ? <DataInspector key={key} wf={id} d={saved} reg={reg} did={key} viewer={viewer} layout={ed.layout} saveLayout={ed.setLayout} fixtures={fixtures} runs={runs} run={run} setRun={setRun} version={version}
                onCommitted={committed} onMsg={setMsg} /> : null)}
            opDetails={(path) => (saved && allNodes(saved).some((e) => e.path === path) ? <OpInspector key={path} d={saved} reg={withAgents(reg, saved)} nid={path} run={run} viewer={viewer} version={version} onMsg={setMsg} /> : null)}
            overview={saved ? (
              <div className="agentsys-form">
                <h4>{saved.id} · revision {saved.revision}</h4>
                <div className="small">Returns: {(saved.returns ?? []).join(", ") || "—"}</div>
                <div className="small muted">Select a data node (▤) to open the Data editor, or an operation to see its binding.</div>
                <PinsBox reg={withAgents(reg, saved)} d={saved} />
              </div>
            ) : null} />
        )}
        {tab === "json" && (
          <div className="wf-json">
            <p className="muted small">{ed.edited ? `The schema ${def.schemaVersion} definition of the unpublished graph on the Design tab (read-only here; the layout is kept apart).`
              : `The schema ${def.schemaVersion} definition as saved and exported (the layout is kept apart).`} Change the graph on the Design tab, or bindings through the Data editor's Mapping view (Commit binding saves a new revision).</p>
            <textarea readOnly value={j(def)} spellCheck={false} aria-label="Workflow definition (JSON)" data-testid="wf-json" />
          </div>
        )}
        {tab === "validate" && <ValidatePanel key={id} target={{ kind: "workflow", workflow: id, name: def.title || def.id }} shown={shown ?? true} test="wf-validate"
          beforeApply={async () => {
            // unsaved canvas edits are stored as the draft first, so the server asks before the candidate replaces them
            const e = edNow.current;
            if (!e || e.readOnly) return null;
            if (e.dirty) {
              const choice = await chooseAction({ title: "Unsaved graph changes",
                message: `${id} has graph changes that are not saved. Save them as the draft first; applying the candidate then asks before it replaces that draft.`,
                actions: [{ key: "save", label: "Save draft and continue" }] });
              if (choice !== "save" || !(await edNow.current!.saveDraft())) return false;
            }
            await edNow.current!.settle();
            return copyMark();
          }}
          onApplied={async (a, mark) => {
            onChanged();
            try { await edNow.current?.settle(); } catch { /* a failed save reports itself */ }
            const e = edNow.current;
            // the applied revision is read in, unless the working copy was edited while the apply ran
            if (!e || mark === null || (copyMark() === mark && !e.dirty)) void load();
            else setMsg({ text: `A candidate was applied as ${a.label}; the graph keeps the edits made meanwhile, on the earlier revision.`, error: true });
          }} />}
        {tab === "runs" && (saved
          ? <NativeRuns wf={id} d={saved} reg={reg} fixtures={fixtures} runs={runs} run={run} setRun={setRun} start={start} viewer={viewer} version={version}
            draft={draft ?? { viewer, src: {}, typed: {} }} setDraft={setRunDraft} onMsg={setMsg} note={ed.edited ? exec.text : null} />
          : (
            <div className="wf-runs" data-testid="wf-runs">
              <div className="wf-start dat-start" data-testid="dat-start">
                <div className="agentsys-row-buttons small">
                  <b>Start run</b><span className="muted">no revision · {def.registry}</span>
                  <button className="btn primary small" disabled aria-describedby="ncv-run-blocked" data-testid="wf-start" title="Blocked: an unpublished draft does not run">▶ Start run</button>
                </div>
                <div className="small error-text" id="ncv-run-blocked" role="status" data-testid="ncv-run-blocked">⛔ {exec.text}</div>
              </div>
            </div>
          ))}
      </div>
    </GuardContext.Provider>
  );
}

/** Every role package the definition's handlers pin (one line per Skill package). */
function PinsBox({ reg, d }: { reg: NRegistry; d: NativeDef }) {
  const used = new Set(allNodes(d).map((e) => e.node.handler).filter(Boolean));
  const roles = reg.handlers.filter((h) => h.role && used.has(h.name));
  return (
    <fieldset className="wf-fieldset" data-testid="dat-pins">
      <legend>Pins (each persisted separately)</legend>
      <div className="small">graph schema <code>{d.schemaVersion}</code> · workflow <code>{d.id}</code> revision <code>{d.revision}</code></div>
      <div className="small">registry release <code>{reg.release}</code> <code className="muted" title={reg.digest}>{short(reg.digest, 19)}</code></div>
      {roles.map((h) => h.role && (
        <div key={h.name} className="small" data-testid="dat-pin-package">role <code>{h.role.id}</code> (<code>{h.name}</code>) · package <code>{h.role.skill}</code> ({h.role.package.root}) <code className="muted" title={h.role.package.digest}>{short(h.role.package.digest, 19)}</code></div>
      ))}
      {roles.length === 0 && <div className="small muted">No operation of this definition loads a Skill package.</div>}
    </fieldset>
  );
}

/** What the Skill loader reported for an invocation: the Skill, the package it read and the package digest. */
function Receipt({ loader }: { loader: Record<string, unknown> | null }) {
  if (!loader) return <div className="small muted" data-testid="dat-loader-receipt">No Skill loader receipt was recorded.</div>;
  const digest = typeof loader.digest === "string" ? loader.digest : "";
  return (
    <div className="small" data-testid="dat-loader-receipt">Skill loader receipt: <code>{String(loader.skill ?? "?")}</code> · package <code>{String(loader.package ?? "?")}</code> · <code title={digest}>{short(digest, 19)}</code></div>
  );
}

function useRunData(run: string | null, viewer: string, version: number, onMsg: OnMsg) {
  return useLoad<RunData>(run ? `${run}|${viewer}` : null, version, () => get<RunData>(`/workflows/runs/${run}/data${query({ as: viewer })}`),
    (e) => onMsg({ text: `The data of run ${run?.slice(0, 8)} could not be loaded — ${errText(e)}`, error: true }));
}

function OpInspector({ d, reg, nid, run, viewer, version, onMsg }: { d: NativeDef; reg: NRegistry; nid: string; run: string | null; viewer: string; version: number; onMsg: OnMsg }) {
  const e = allNodes(d).find((x) => x.path === nid);
  const { data } = useRunData(run, viewer, version, onMsg);
  if (!e) return <div className="agentsys-form small muted" data-testid="dat-op-inspector">Revision {d.revision} has no operation <code>{nid}</code>.</div>;
  const n = e.node;
  const h = n.handler ? reg.handlers.find((x) => x.name === n.handler) : undefined;
  const flows = flowsOf(d).filter((f) => f.node === nid);
  const routes = edgesOf(d).filter((x) => x.from === nid);
  const invs = (data?.invocations ?? []).filter((i) => i.node === nid);
  const { nodes: _body, data: _data, ...own } = n;
  return (
    <div className="agentsys-form" data-testid="dat-op-inspector" data-node={nid}>
      <h4>{ICON[n.kind] ?? "◻"} {nid} <span className="muted small">{String(n.kind ?? "?")}{n.handler ? ` · ${n.handler}` : ""}</span></h4>
      {!hasOwn(ICON, String(n.kind)) && <div className="small muted" data-testid="dat-op-generic">The editor has no special view for the kind <code>{String(n.kind)}</code>: its ports and routes are shown as they are defined.</div>}
      {e.loop && <div className="small">Inside the loop <code>{e.loop}</code>.</div>}
      {n.handler
        ? h ? <div className="small">{h.title} <span className="muted">({h.kind} handler of {reg.release})</span></div>
          : <div className="small error-text">The release {reg.release} registers no handler <code>{n.handler}</code>.</div>
        : <div className="small muted">No handler: the host runs this {String(n.kind)} itself.</div>}
      {h?.trusted && <div className="small">Trusted task: it may read restricted fields, which no agent input contains.</div>}
      <div className="small">in: {flows.filter((f) => f.dir === "in").map((f) => <code key={f.port}>{f.port}←{f.data} </code>)}{flows.every((f) => f.dir !== "in") && "—"}</div>
      <div className="small">out: {flows.filter((f) => f.dir === "out").map((f) => <code key={f.port}>{f.port}→{f.data} </code>)}{flows.every((f) => f.dir !== "out") && "—"}</div>
      <div className="small">routes: {routes.map((x) => <code key={x.label}>{x.label}{x.to ? ` → ${x.to}` : ""} </code>)}{routes.length === 0 && "—"}</div>
      {h?.config && Object.keys(h.config).length > 0 && <><div className="small muted">Handler configuration</div><pre className="wf-output">{j(h.config)}</pre></>}
      {h?.role && <div className="small">role <code>{h.role.id}</code> · Skill <code>{n.skill ?? h.role.skill}</code> · package digest <code title={h.role.package.digest}>{short(h.role.package.digest, 19)}</code></div>}
      <details className="small"><summary>Definition</summary><pre className="wf-output" data-testid="dat-op-definition">{j(own)}</pre></details>
      {invs.map((inv, i) => (
        <fieldset key={inv.id} className="wf-fieldset" data-testid="dat-captured">
          <legend>Captured agent input (run {short(data?.run, 8)}{invs.length > 1 ? `, call ${i + 1} of ${invs.length}` : ""})</legend>
          <div className="small muted">The data portion exactly as the adapter received it; protected instructions are not part of it.</div>
          <pre className="wf-output" data-testid="dat-captured-input">{j(inv.input)}</pre>
          <div className="small">sha256 <code>{inv.inputSha256 ?? "—"}</code></div>
          <Receipt loader={inv.loader} />
        </fieldset>
      ))}
      {run && data && invs.length === 0 && (n.kind === "agent" || h?.role) && <div className="small muted" data-testid="dat-no-captured">Run {short(run, 8)} did not call this operation's model.</div>}
    </div>
  );
}

// --------------------------------------------------------------------------- the Data editor
const VIEWS: View[] = ["structure", "values", "mapping", "history", "lineage"];
const EVERY: Leave[] = ["viewer", "revision", "node", "view", "tab"];
/** The paths of a form's inputs that hold text which is not a value yet (the form refuses to save while there is one). */
function useErrors(): [Set<string>, (path: string, bad: boolean) => void, () => void] {
  const [errs, setErrs] = useState<Set<string>>(new Set());
  const report = useCallback((path: string, bad: boolean) => setErrs((s) => {
    if (s.has(path) === bad) return s;
    const n = new Set(s);
    if (bad) n.add(path); else n.delete(path);
    return n;
  }), []);
  const clear = useCallback(() => setErrs((s) => (s.size ? new Set() : s)), []);
  return [errs, report, clear];
}

function DataInspector({ wf, d, reg, did, viewer, layout, saveLayout, fixtures, runs, run, setRun, version, onCommitted, onMsg }: {
  wf: string; d: NativeDef; reg: NRegistry; did: string; viewer: string; layout: NLayout; saveLayout: (l: NLayout) => void; fixtures: Fixture[];
  runs: RunRow[]; run: string | null; setRun: (r: string) => void; version: number;
  onCommitted: (revision: number, text: string) => Promise<void>; onMsg: OnMsg;
}) {
  const data = allData(d);
  const rec = hasOwn(data, did) ? data[did] : undefined;
  const [view, setView] = useState<View>(rec?.input ? "values" : "structure");
  const [vtick, setVtick] = useState(0);
  const guard = useContext(GuardContext);
  const api = `/workflows/${encodeURIComponent(wf)}`;
  const mapping = useLoad<{ consumers: Consumer[] }>(`${wf}|${d.revision}`, 0, () => get(`${api}/mapping${query({ revision: d.revision })}`),
    (e) => onMsg({ text: `The mapping of revision ${d.revision} could not be loaded — ${errText(e)}`, error: true }));
  const values = useLoad<ValuesData>(`${wf}|${d.revision}|${viewer}`, vtick, () => get(`${api}/values${query({ as: viewer, revision: d.revision })}`),
    (e) => onMsg({ text: `The stored values could not be loaded — ${errText(e)}`, error: true }));
  const runData = useRunData(run, viewer, version, onMsg);
  if (!rec) return <div className="agentsys-form small muted" data-testid="dat-inspector" data-data={did}>Revision {d.revision} has no data node <code>{did}</code>.</div>;
  // the layout is keyed by the data id alone (ids are unique across Loops)
  const lid = did.slice(did.lastIndexOf("/") + 1);
  const dl = layout.data?.[lid] ?? {};
  const setDl = (p: Partial<DataLayout>) => saveLayout({ ...layout, data: { ...(layout.data ?? {}), [lid]: { folded: dl.folded ?? true, pinned: dl.pinned ?? [], ...p } } });
  return (
    <div className="agentsys-form dat-inspector" data-testid="dat-inspector" data-data={did}>
      <h4>▤ {did} <span className="muted small">{rec.type}{rec.input ? ` · run input ${rec.input}` : hasOwn(rec, "literal") ? " · literal" : ""}</span></h4>
      <div className="agentsys-tabs dat-views" role="tablist" aria-label={`Views of ${did}`}>
        {VIEWS.map((v) => <button key={v} role="tab" aria-selected={view === v} className={view === v ? "active" : ""} onClick={() => { if (v !== view) void guard.leave("view", `Opening ${v[0].toUpperCase() + v.slice(1)}`, () => setView(v)); }} data-testid={`dat-view-${v}`}>{v[0].toUpperCase() + v.slice(1)}</button>)}
      </div>
      <label className="wf-inline small"><input type="checkbox" checked={!(dl.folded ?? true)} onChange={(e) => setDl({ folded: !e.target.checked })} data-testid="dat-unfold" /> show fields on the canvas</label>
      {view === "structure" && <StructureView api={api} d={d} reg={reg} type={rec.type} viewer={viewer} onMsg={onMsg} onCommitted={onCommitted} />}
      {view === "values" && <ValuesView api={api} d={d} reg={reg} did={did} rec={rec} viewer={viewer} vals={values.data} loadError={values.error} runData={runData.data} fixtures={fixtures}
        reload={() => setVtick((x) => x + 1)} onMsg={onMsg} />}
      {view === "mapping" && <MappingView api={api} d={d} did={did} mapping={mapping.data?.consumers ?? null} loadError={mapping.error} values={values.data?.values ?? []} viewer={viewer}
        onCommitted={onCommitted} onMsg={onMsg} pinned={dl.pinned ?? []} setPinned={(p) => setDl({ pinned: p })} />}
      {view === "history" && <HistoryView did={did} runs={runs} run={run} setRun={setRun} viewer={viewer} version={version} onMsg={onMsg} />}
      {view === "lineage" && <LineageView d={d} did={did} rec={rec} runData={runData.data} viewer={viewer} />}
    </div>
  );
}

/** A saved type revision (POST …/types/save): a new release of the family, not adopted yet. */
interface SavedType {
  release: string; base: string; typeRevision: number; created: boolean; compatible: boolean; problems: { path: string; message: string }[];
}

function StructureView({ api, d, reg, type, viewer, onMsg, onCommitted }: {
  api: string; d: NativeDef; reg: NRegistry; type: string; viewer: string; onMsg: OnMsg; onCommitted: (revision: number, text: string) => Promise<void>;
}) {
  const t = hasOwn(reg.types, type) ? reg.types[type] : undefined;
  const [draft, setDraft] = useState<string | null>(null);
  const [res, setRes] = useState<{ key: string; result?: DraftResult; error?: string } | null>(null);
  const seq = useSeq();
  // a result belongs to the draft text, the revision and the viewer it was computed for
  const key = `${type}|${d.revision}|${viewer}|${draft ?? ""}`;
  const out = res && res.key === key ? res : null;
  const [saved, setSaved] = useState<{ key: string; r: SavedType } | null>(null);
  const sv = saved && saved.key === key ? saved.r : null;
  // explicit save: the draft becomes the next type revision in a new release; adopting it is a second, explicit step
  const save = async () => {
    if (draft == null) return;
    try {
      const r = await post<SavedType>(`${api}/types/save`, { type, draft: JSON.parse(draft), revision: d.revision });
      setSaved({ key, r });
      onMsg({ text: `${type} revision ${r.typeRevision} is saved in ${r.release}${r.created ? "" : " (saved before)"}; nothing is adopted yet` });
    } catch (e) {
      onMsg({ text: `The type revision was not saved — ${errText(e)}`, error: true });
    }
  };
  const adopt = async () => {
    if (!sv) return;
    try {
      const r = await post<{ definition: NativeDef }>(`${api}/types/adopt`, { release: sv.release, revision: d.revision });
      setDraft(null); setRes(null); setSaved(null);
      await onCommitted(r.definition.revision, `${type} revision ${sv.typeRevision} adopted · revision ${r.definition.revision} bound to ${sv.release}`);
    } catch (e) {
      onMsg({ text: `Not adopted — ${errText(e)}`, error: true });
    }
  };
  useDirty(`schema:${type}`, draft != null && draft !== j(t)
    ? { label: `the schema draft of ${type}`, lost: ["node", "view", "tab", "revision"], discard: () => setDraft(null) } : null);
  const check = async () => {
    if (draft == null) return;
    const n = seq.next();
    let parsed: unknown;
    try {
      parsed = JSON.parse(draft);
    } catch (e) {
      setRes({ key, error: `The draft is not JSON: ${e instanceof Error ? e.message : String(e)}` });
      return;
    }
    try {
      const result = await post<DraftResult>(`${api}/types/preview${query({ as: viewer })}`, { type, draft: parsed, revision: d.revision });
      if (seq.current(n)) setRes({ key, result });
    } catch (e) {
      if (!seq.current(n)) return;
      setRes({ key, error: errText(e) });
      onMsg({ text: `The schema draft was not checked — ${errText(e)}`, error: true });
    }
  };
  return (
    <div data-testid="dat-structure">
      <div className="small"><code>{type}</code> · {t ? label(t, reg.types) : "not a type of this release"}{t?.revision ? ` · type revision ${t.revision}` : ""} · release {reg.release}</div>
      <TypeTree t={{ ref: type }} types={reg.types} />
      {t?.kind === "record" && (draft == null
        ? <button className="btn small" onClick={() => setDraft(j(t))} data-testid="dat-draft-open">Draft a change…</button>
        : <fieldset className="wf-fieldset">
          <legend>Schema draft (check it, save it as a type revision, then adopt it)</legend>
          <textarea rows={10} value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck={false} aria-label={`Schema draft of ${type} (JSON)`} data-testid="dat-draft" />
          <div className="agentsys-row-buttons"><button className="btn small" onClick={() => void check()} data-testid="dat-draft-check">Check compatibility</button>
            <button className="btn small" onClick={() => void save()} disabled={!out?.result || out.result.changes.length === 0}
              title="Save the draft as the next revision of this type, in a new release of the family (callers stay on theirs until they adopt it)" data-testid="dat-draft-save">Save type revision</button>
            <button className="btn small" onClick={() => { seq.next(); setDraft(null); setRes(null); setSaved(null); }} data-testid="dat-draft-discard">Discard draft</button>
            <span className="muted small">checked against revision {d.revision} as {viewer || "the default viewer"}</span></div>
          {out?.error && <div className="small error-text" role="alert" data-testid="dat-draft-error">{out.error}</div>}
          {out?.result && (
            <div className="small" data-testid="dat-draft-result" data-compatible={String(out.result.compatible)}>
              <div className={out.result.compatible ? "" : "error-text"}>{out.result.adoption}</div>
              <ul>{out.result.changes.map((c, i) => <li key={i} className={c.compatible ? "" : "error-text"} data-testid="dat-draft-change"><code>{c.field}</code> {c.change}: {c.message}</li>)}</ul>
              {out.result.changes.length === 0 && <div className="muted">No field differs from the released type.</div>}
              {out.result.affected.length > 0 && <div>Affected ports: {out.result.affected.map((a) => <code key={a.path}>{a.path} </code>)}</div>}
              {out.result.examples.length > 0 && <div>Saved examples: {out.result.examples.map((x) => `${x.name} v${x.version} ${x.valid ? "valid" : "invalid"}`).join(" · ")}</div>}
            </div>
          )}
          {sv && (
            <div className="small" data-testid="dat-type-saved" data-release={sv.release} data-compatible={String(sv.compatible)}>
              Type revision {sv.typeRevision} saved in <code>{sv.release}</code> (from {sv.base}).{" "}
              {sv.compatible ? "Adopting it gives this workflow a new revision; earlier revisions stay pinned to their release."
                : <span className="error-text">Adopting it is refused at {sv.problems.map((p) => <code key={p.path}>{p.path} </code>)}; earlier revisions stay pinned.</span>}
              {" "}<button className="btn small" onClick={() => void adopt()} data-testid="dat-type-adopt">Adopt in this workflow</button>
            </div>
          )}
        </fieldset>)}
    </div>
  );
}

function ValuesView({ api, d, reg, did, rec, viewer, vals, loadError, runData, fixtures, reload, onMsg }: {
  api: string; d: NativeDef; reg: NRegistry; did: string; rec: DataRec; viewer: string; vals: ValuesData | null; loadError: string | null; runData: RunData | null;
  fixtures: Fixture[]; reload: () => void; onMsg: OnMsg;
}) {
  const types = reg.types;
  const sight = sightOf(reg, viewer);
  const name = rec.input;
  const info = vals?.inputs.find((i) => i.name === name);
  // a version saved a moment ago is listed at once, for the viewer the server answered: the reload replaces it
  const [added, setAdded] = useState<{ viewer: string; v: StoredValue }[]>([]);
  const listed = (vals?.values ?? []).filter((v) => v.name === name);
  const mine = [...listed, ...added.filter((a) => a.viewer === viewer && a.v.name === name && !listed.some((v) => v.id === a.v.id)).map((a) => a.v)];
  const [selId, setSelId] = useState<string | null>(null);
  const fresh = selId === "new";
  const cur = fresh ? null : mine.find((v) => v.id === selId) ?? mine[mine.length - 1] ?? null;
  // a draft belongs to the viewer and the version it edits: under any other key it does not exist
  const key = `${viewer}|${fresh ? "new" : cur?.id ?? ""}`;
  const [draft, setDraft] = useState<{ key: string; value: unknown } | null>(null);
  const [epoch, setEpoch] = useState(0);
  const [errs, report, clearErrs] = useErrors();
  const [fixture, setFixture] = useState("");
  const seq = useSeq();
  const stored = fresh ? blank({ ref: rec.type }, types) : cur?.value;
  const value = draft && draft.key === key ? draft.value : stored;
  const dirty = !!draft && draft.key === key && !same(draft.value, stored);
  const hidden = useMemo(() => hiddenPaths({ ref: rec.type }, types, info?.restricted, sight), [rec.type, types, info, viewer]); // eslint-disable-line react-hooks/exhaustive-deps
  const ctx: EdCtx = { types, hidden, viewer, onError: report };

  const unsaved = useRef(false);
  unsaved.current = dirty;
  // `own`: the save of the draft itself. Any other save (an import, a copy of an observed value) leaves a draft alone.
  const save = async (target: string, body: Record<string, unknown>, what: string, own = false): Promise<boolean> => {
    const n = seq.next();
    try {
      const r = await post<StoredValue>(`${api}/values${query({ as: viewer })}`, { name: target, revision: d.revision, ...body });
      onMsg({ text: `saved ${r.name} version ${r.version} (${r.origin})` });
      setAdded((a) => [...a, { viewer, v: r }]);
      if (seq.current(n) && target === name && (own || !unsaved.current)) { setSelId(r.id); setDraft(null); clearErrs(); setEpoch((x) => x + 1); }
      reload();
      return true;
    } catch (e) {
      onMsg({ text: `${what} — ${errText(e)}`, error: true });
      return false;
    }
  };
  const saveEdit = () => save(name ?? "", {
    value: without(value, { ref: rec.type }, types, hidden), origin: cur?.origin === "simulation" ? "simulation" : "example",
    ...(cur ? { base: cur.id } : {}), ...(cur?.origin === "simulation" ? { sourceRun: cur.sourceRun, sourceData: cur.sourceData } : {}),
  }, "The value was not saved", true);
  const reset = () => { setDraft(null); clearErrs(); setEpoch((x) => x + 1); };
  useDirty(`value:${did}`, dirty ? {
    label: fresh ? `the new value of ${name}` : `the unsaved edit of ${name} v${cur?.version}`, lost: EVERY,
    save: errs.size === 0 ? saveEdit : undefined, discard: reset,
  } : null);
  const guard = useContext(GuardContext);
  const offered = fixtures.filter((f) => name && hasOwn(asRecord(f.inputs), name));
  const writer = flowsOf(d).find((f) => f.dir === "out" && f.data === did);
  const baseOf = cur?.base ? (vals?.values ?? []).find((v) => v.id === cur.base) : undefined;
  return (
    <div data-testid="dat-values" data-viewer={viewer} data-ready={vals ? "true" : "false"}>
      {loadError && <div className="small error-text" role="alert">The stored values could not be loaded: {loadError}</div>}
      {name ? (
        <>
          <div className="agentsys-row-buttons small">
            <label>Stored versions of input <code>{name}</code>{" "}
              <select value={fresh ? "new" : cur?.id ?? ""} onChange={(e) => { const v = e.target.value; void guard.leave("view", "Opening another version", () => { setSelId(v || null); reset(); }); }} data-testid="dat-value-version">
                {mine.length === 0 && !fresh && <option value="">none yet</option>}
                {mine.map((v) => <option key={v.id} value={v.id}>v{v.version} · {v.origin}{v.liveEligible ? "" : " (not live-eligible)"}</option>)}
                <option value="new">a new value…</option>
              </select>
            </label>
            {offered.length > 0 && (
              <>
                <label>or import{" "}
                  <select value={fixture} onChange={(e) => setFixture(e.target.value)} data-testid="dat-import-fixture">
                    <option value="">(a fixture's {name})</option>
                    {offered.map((f) => <option key={f.name} value={f.name} title={f.title}>{f.name}</option>)}
                  </select>
                </label>
                <button className="btn small" disabled={!fixture} onClick={() => void save(name, { fixture, origin: "example" }, `The input of ${fixture} was not imported`)} data-testid="dat-import">Import as a version</button>
              </>
            )}
          </div>
          {vals && (cur || fresh) && (
            <>
              <div className="small muted" data-testid="dat-value-info">{cur
                ? <>v{cur.version} · {cur.origin} · sha256 <code title={cur.sha256}>{short(cur.sha256)}</code>{cur.base ? ` · edits ${baseOf ? `v${baseOf.version}` : short(cur.base, 8)}` : ""}{cur.sourceData ? ` · from run ${short(cur.sourceRun, 8)}` : ""}{cur.reason ? ` · reason: ${cur.reason}` : ""}</>
                : <>a new value of {rec.type}: nothing is filled in for you</>} · viewed as {viewer || "the default viewer"}</div>
              <div key={`${key}|${epoch}`} data-testid="dat-value-editor" data-dirty={dirty ? "true" : "false"}>
                <ValueEditor t={{ ref: rec.type }} value={value} onChange={(v) => setDraft({ key, value: v })} path={did} pp="" ctx={ctx} name={name} required />
              </div>
              <div className="agentsys-row-buttons">
                <button className="btn primary small" disabled={!dirty || errs.size > 0} onClick={() => void saveEdit()} data-testid="dat-value-save"
                  title={errs.size > 0 ? "An input holds text that is not a value yet" : dirty ? "Stores a new immutable version" : "Nothing was changed"}>Save as new version</button>
                <button className="btn small" disabled={!dirty && errs.size === 0} onClick={reset} data-testid="dat-value-reset">Reset</button>
                {errs.size > 0 && <span className="dat-mark invalid" role="alert" data-testid="dat-value-errors">{errs.size} input{errs.size > 1 ? "s" : ""} to correct before saving</span>}
              </div>
            </>
          )}
        </>
      ) : <div className="small muted">Not a run input: {hasOwn(rec, "literal") ? "a literal of the definition." : writer ? <>its values are produced by <code>{writer.node}.{writer.port}</code>.</> : "no operation writes it."}</div>}
      {runData && <Observed d={d} reg={reg} did={did} name={name} viewer={viewer} inputs={vals?.inputs ?? null} runData={runData} save={save} />}
    </div>
  );
}

/** The version a run observed for this data node: a read-only original, from which a simulation copy or a correction
    (an edited copy, with a reason) becomes a version of a run input of the same type. */
function Observed({ d, reg, did, name, viewer, inputs, runData, save }: {
  d: NativeDef; reg: NRegistry; did: string; name: string | undefined; viewer: string; inputs: InputInfo[] | null; runData: RunData;
  save: (target: string, body: Record<string, unknown>, what: string) => Promise<boolean>;
}) {
  const types = reg.types;
  const observed = runData.versions.find((v) => v.data === did && v.current);
  const okey = `${viewer}|${observed?.id ?? ""}`;
  const [corr, setCorr] = useState<{ key: string; value: unknown; reason: string } | null>(null);
  const [epoch, setEpoch] = useState(0);
  const [errs, report, clearErrs] = useErrors();
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);
  const open = corr && corr.key === okey ? corr : null;
  const changed = !!open && !same(open.value, observed?.value);
  useDirty(`correction:${did}`, open && (changed || open.reason.trim() !== "")
    ? { label: `the correction draft of ${did}`, lost: EVERY, discard: () => setCorr(null) } : null);
  const hidden = useMemo(() => hiddenPaths({ ref: observed?.type }, types, observed?.restricted, sightOf(reg, viewer)), [observed, types, reg, viewer]);
  if (!observed) return <div className="small muted" data-testid="dat-no-observed">Run {short(runData.run, 8)} holds no version of <code>{did}</code>.</div>;
  const t: T = { ref: observed.type };
  const targets = (inputs ?? []).filter((i) => i.type === observed.type);
  const target = targets.find((i) => i.name === pick) ?? targets.find((i) => i.name === name) ?? targets[0];
  const source = { sourceRun: runData.run, sourceData: observed.id };
  const act = async (f: () => Promise<boolean>, done?: () => void) => {
    setBusy(true);
    try { if (await f()) done?.(); } finally { setBusy(false); }
  };
  const arts = artifactsOf(observed.value, t, types, hidden);
  return (
    <fieldset className="wf-fieldset" data-testid="dat-observed" data-version={observed.id}>
      <legend>Observed in run {short(runData.run, 8)} (read-only original)</legend>
      <div className="small muted">version {short(observed.id, 8)} · {observed.type} · {observed.origin} · sha256 <code title={observed.sha256}>{short(observed.sha256)}</code> · as {viewer || "the default viewer"}</div>
      <pre className="wf-output" data-testid="dat-observed-value">{j(shown(observed.value, t, types, hidden))}</pre>
      {arts.map((a) => (a.ref !== undefined && a.version !== undefined
        ? <ArtifactRead key={`${runData.run}|${viewer}|${a.ref}@${a.version}`} run={runData.run} viewer={viewer} path={a.path} artifact={a.ref} version={a.version} />
        : <div key={a.path} className="small muted" data-testid="dat-artifact-locked">🔒 <code>{a.path}</code>: an artifact only {a.hidden} may read; {viewer} cannot resolve it.</div>))}
      {inputs == null ? null : !target ? (
        <div className="small muted" data-testid="dat-no-simulate">
          No simulation copy or correction here: either one becomes a version of a run input of the same type, and no run input of revision {d.revision} has the type <code>{observed.type}</code>{" "}
          ({inputs.length ? <>run inputs: {inputs.map((i) => <code key={i.name}>{i.name}: {i.type} </code>)}</> : "the workflow has no run input"}).
        </div>
      ) : (
        <>
          <div className="agentsys-row-buttons small">
            {targets.length > 1
              ? <label>as a version of the run input{" "}<select value={target.name} onChange={(e) => setPick(e.target.value)} data-testid="dat-simulate-target">{targets.map((i) => <option key={i.name} value={i.name}>{i.name}</option>)}</select></label>
              : <span>becomes a version of the run input <code data-testid="dat-simulate-target">{target.name}</code> ({target.type})</span>}
            <button className="btn small" disabled={busy} onClick={() => void act(() => save(target.name, { value: without(observed.value, t, types, hidden), origin: "simulation", ...source }, "The simulation copy was not created"))} data-testid="dat-simulate"
              title="A separate value with its own origin and identity; never eligible for a live run or publication">Create simulation copy</button>
            {!open && <button className="btn small" onClick={() => { clearErrs(); setEpoch((x) => x + 1); setCorr({ key: okey, value: clone(observed.value), reason: "" }); }} data-testid="dat-correction-open">Correct this value…</button>}
          </div>
          {open && (
            <div className="dat-correction" data-testid="dat-correction">
              <div className="small muted">An edited copy of version {short(observed.id, 8)}; the original stays as it was observed. Say why it is wrong.</div>
              <div key={`${okey}|${epoch}`}>
                <ValueEditor t={t} value={open.value} onChange={(v) => setCorr({ ...open, value: v })} path={`obs.${did}`} pp="" ctx={{ types, hidden, viewer, onError: report }} name={`correction of ${did}`} required />
              </div>
              <div className="agentsys-row-buttons">
                <input value={open.reason} onChange={(e) => setCorr({ ...open, reason: e.target.value })} placeholder="reason for the correction" aria-label="Reason for the correction" data-testid="dat-correction-reason" />
                <button className="btn primary small" disabled={busy || !changed || !open.reason.trim() || errs.size > 0}
                  title={!changed ? "Nothing was changed: a correction differs from the observed value" : !open.reason.trim() ? "A correction needs a reason" : errs.size ? "An input holds text that is not a value yet" : "Stores the edited copy as a correction of this observed version"}
                  onClick={() => void act(() => save(target.name, { value: without(open.value, t, types, hidden), origin: "correction", reason: open.reason.trim(), ...source }, "The correction was not saved"), () => setCorr(null))} data-testid="dat-correct">Submit correction</button>
                <button className="btn small" onClick={() => { setCorr(null); clearErrs(); }} data-testid="dat-correction-cancel">Cancel</button>
                {!changed && <span className="muted small" data-testid="dat-correction-unchanged">unchanged so far</span>}
              </div>
            </div>
          )}
        </>
      )}
    </fieldset>
  );
}

/** Resolves one artifact reference of a run as the current viewer. Mounted per run, viewer and reference, so nothing
    read for another one stays on screen. */
function ArtifactRead({ run, viewer, path, artifact, version }: { run: string; viewer: string; path: string; artifact: string; version: number }) {
  const [res, setRes] = useState<{ text: string; error?: boolean } | null>(null);
  const read = () => {
    setRes(null);
    get<{ text: string; sha256: string }>(`/workflows/runs/${run}/artifact${query({ ref: artifact, version, as: viewer })}`)
      .then((r) => setRes({ text: `${r.text}  (sha256 ${short(r.sha256)})` })).catch((e) => setRes({ text: errText(e), error: true }));
  };
  return (
    <div className="small" data-testid="dat-artifact" data-path={path}>
      <button className="btn small" onClick={read} data-testid="dat-artifact-read" aria-label={`Resolve the artifact ${artifact} version ${version} of ${path} as ${viewer}`}>Resolve {artifact}@{version}</button>
      {res && <code className={res.error ? "error-text" : ""} role={res.error ? "alert" : undefined} data-testid="dat-artifact-text"> {res.text}</code>}
    </div>
  );
}

function MappingView({ api, d, did, mapping, loadError, values, viewer, onCommitted, onMsg, pinned, setPinned }: {
  api: string; d: NativeDef; did: string; mapping: Consumer[] | null; loadError: string | null; values: StoredValue[]; viewer: string;
  onCommitted: (revision: number, text: string) => Promise<void>; onMsg: OnMsg; pinned: string[]; setPinned: (p: string[]) => void;
}) {
  const data = useMemo(() => allData(d), [d]);
  // every port that reads this data node, and every projection that reads it as its source
  const list = useMemo<Consumer[]>(() => {
    const got = (mapping ?? []).filter((c) => c.data === did || c.source === did);
    const ports = flowsOf(d).filter((f) => f.dir === "in" && f.data === did).map((f) => `${f.node}.${f.port}`);
    return [...got, ...ports.filter((p) => !got.some((c) => c.consumer === p)).map((p) => ({ consumer: p, data: did, type: data[did]?.type ?? "" }))];
  }, [mapping, d, did, data]);
  const [pick, setPick] = useState("");
  const [edit, setEdit] = useState<{ key: string; ids: string[] } | null>(null);
  const [samples, setSamples] = useState<Record<string, string>>({});
  const [pv, setPv] = useState<{ key: string; result: PreviewResult } | null>(null);
  const [busy, setBusy] = useState(false);
  const seq = useSeq();
  // by default the first consumer with a selection to edit (a directly bound port has none)
  const c = list.find((x) => x.consumer === pick) ?? list.find((x) => x.projection != null || !!x.handler) ?? list[0];
  if (loadError) return <div className="small error-text" role="alert" data-testid="dat-mapping">The mapping could not be loaded: {loadError}</div>;
  if (mapping == null) return <div className="small muted" data-testid="dat-mapping" data-ready="false">Loading the mapping of revision {d.revision}…</div>;
  if (!c) return <div className="small muted" data-testid="dat-mapping">No port reads this data node.</div>;
  const served = c.projection != null || !!c.handler;
  const committed = c.requiredIds ?? [];
  const ckey = `${c.consumer}|${d.revision}`;
  const selIds = edit && edit.key === ckey ? edit.ids : committed;
  const setSel = (ids: string[]) => setEdit({ key: ckey, ids });
  // the sample is chosen per consumer: another consumer never inherits it
  const srcValues = values.filter((v) => c.source !== undefined && v.name === data[c.source]?.input);
  const picked = hasOwn(samples, c.consumer) ? samples[c.consumer] : undefined;
  const valueId = picked !== undefined && (picked === "" || srcValues.some((v) => v.id === picked)) ? picked : srcValues[srcValues.length - 1]?.id ?? "";
  const sample = srcValues.find((v) => v.id === valueId)?.value;
  const rows = c.collection ? valueAt(sample, c.collection) : undefined;
  const rowIds = Array.isArray(rows) && c.key ? rows.map((r) => asRecord(r)[c.key as string]).filter((x): x is string => typeof x === "string") : null;
  const all = [...new Set([...selIds, ...(c.candidates ?? []), ...(rowIds ?? [])])];
  const changed = !same(selIds, committed);
  // a preview belongs to the consumer, selection, sample, revision and viewer it was computed for
  const pkey = `${ckey}|${JSON.stringify(selIds)}|${valueId}|${viewer}`;
  const shownPv = pv && pv.key === pkey ? pv.result : null;
  const preview = async () => {
    const n = seq.next();
    try {
      const result = await post<PreviewResult>(`${api}/preview${query({ as: viewer })}`, { consumer: c.consumer, requiredIds: selIds, revision: d.revision, ...(valueId ? { valueId } : {}) });
      if (seq.current(n)) setPv({ key: pkey, result });
    } catch (e) {
      if (seq.current(n)) onMsg({ text: `No preview for ${c.consumer} — ${errText(e)}`, error: true });
    }
  };
  const commit = async () => {
    seq.next();
    setBusy(true);
    try {
      const r = await post<{ definition: NativeDef; created: boolean; binding: { to: { release: string } } }>(`${api}/bindings`, { consumer: c.consumer, requiredIds: selIds, revision: d.revision });
      await onCommitted(r.definition.revision, `Commit binding: ${c.consumer} → ${selIds.join(", ") || "(nothing)"} · revision ${r.definition.revision} bound to ${r.binding.to.release}${r.created ? "" : " (existing revision)"}`);
    } catch (e) {
      onMsg({ text: `The binding of ${c.consumer} was not committed — ${errText(e)}`, error: true });
    } finally {
      setBusy(false);
    }
  };
  const toggle = (ids: string[], id: string) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
  return (
    <div data-testid="dat-mapping" data-ready="true">
      {list.length > 1 && (
        <label className="small">Consumer{" "}
          <select value={c.consumer} onChange={(e) => { seq.next(); setPick(e.target.value); }} data-testid="dat-consumer-select">{list.map((x) => <option key={x.consumer} value={x.consumer}>{x.consumer}</option>)}</select>
        </label>
      )}
      {!served ? (
        <div className="small" data-testid="dat-no-projection">
          <code data-testid="dat-consumer">{c.consumer}</code> reads <code>{c.data}</code> ({c.type}) as it is: no registered projection serves this consumer, so there is no selection to edit.
        </div>
      ) : (
        <>
          <div className="small">Consumer <code data-testid="dat-consumer">{c.consumer}</code> receives <code>{c.data}</code> ({c.type}){c.source ? <> from <code>{c.source}</code>{c.sourceType ? ` (${c.sourceType})` : ""}</> : null} through the projection{" "}
            {c.projection ? <code>{String(c.projection)}</code> : null}{c.handler ? <> (<code>{c.handler}</code>)</> : null}.</div>
          {c.fields && (
            <div className="small">Fields copied: {c.fields.filter((f) => f.included).map((f) => <code key={f.id}>{f.id} </code>)}
              {c.fields.some((f) => f.visibility !== "public") && <> · restricted fields are never selectable: {c.fields.filter((f) => f.visibility !== "public").map((f) => <span key={f.id} className="dat-tag restricted">🔒 {f.id}</span>)}</>}</div>
          )}
          <label className="small">Sample value{" "}
            <select value={valueId} onChange={(e) => setSamples({ ...samples, [c.consumer]: e.target.value })} data-testid="dat-map-sample">
              <option value="">the release's default input</option>
              {srcValues.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version} · {v.origin}</option>)}
            </select>
          </label>
          <div className="small"><b>Selected {c.collection ? <code>{c.collection}</code> : null} rows{c.key ? <> by <code>{c.key}</code></> : null}</b> (in selection order; the projection copies them in this order):</div>
          <div className="dat-select" data-testid="dat-map-ids" role="group" aria-label={`Rows selected for ${c.consumer}`}>
            {all.length === 0 && <span className="muted small" data-testid="dat-map-none">The source offers no row to select{c.candidates ? "" : " (the mapping lists no candidates)"}.</span>}
            {all.map((id) => {
              const on = selIds.includes(id);
              const i = selIds.indexOf(id);
              return (
                <div key={id} className="dat-row" data-testid="dat-map-row" data-id={id} data-selected={on ? "true" : "false"} data-order={on ? i + 1 : ""}>
                  <label className="wf-inline small"><input type="checkbox" checked={on} onChange={() => setSel(toggle(selIds, id))} data-testid="dat-map-id" data-id={id} /> <code>{id}</code>
                    {rowIds && !rowIds.includes(id) && <span className="muted"> (absent from the sample)</span>}</label>
                  {on && i > 0 && <button className="btn small" onClick={() => { const s = [...selIds]; [s[i - 1], s[i]] = [s[i], s[i - 1]]; setSel(s); }} title="Move up" aria-label={`Move ${id} up`} data-testid="dat-map-up" data-id={id}>↑</button>}
                  <label className="small" title="Show this row on the canvas (layout only; no port is added)"><input type="checkbox" checked={pinned.includes(id)} onChange={() => setPinned(toggle(pinned, id))} data-testid="dat-pin" data-id={id} aria-label={`Pin ${id} on the canvas`} /> pin</label>
                </div>
              );
            })}
          </div>
          <div className="agentsys-row-buttons">
            <button className="btn small" onClick={() => void preview()} data-testid="dat-preview">Preview binding</button>
            <button className="btn primary small" disabled={!changed || busy} onClick={() => void commit()} data-testid="dat-commit"
              title={changed ? "Save a new workflow revision bound to the reviewed release that projects exactly this selection" : "The selection is the current binding"}>Commit binding</button>
            {changed && <button className="btn small" onClick={() => setEdit(null)} data-testid="dat-map-reset">Reset</button>}
          </div>
          {shownPv && (
            <div data-testid="dat-preview-result" data-ok={String(shownPv.ok)}>
              <div className={`small ${shownPv.ok ? "" : "error-text"}`}>{shownPv.ok
                ? `projected: ${[shownPv.fieldCount != null ? `${shownPv.fieldCount} fields` : "", shownPv.itemCount != null ? `${shownPv.itemCount} rows` : "", shownPv.units?.length ? `units ${shownPv.units.join(", ")}` : ""].filter(Boolean).join(" · ")}`
                : "the projection rejects this value (no model call would happen):"}</div>
              {shownPv.diagnostics.map((p, i) => <div key={i} className="small error-text" data-testid="dat-preview-diag"><code>{p.path}</code> {p.code}: {p.message}</div>)}
              {shownPv.ok && <pre className="wf-output" data-testid="dat-preview-value">{j(shownPv.value)}</pre>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

const NEWEST = 20;
function HistoryView({ did, runs, run, setRun, viewer, version, onMsg }: { did: string; runs: RunRow[]; run: string | null; setRun: (r: string) => void; viewer: string; version: number; onMsg: OnMsg }) {
  const [pick, setPick] = useState("");
  const [cmp, setCmp] = useState<{ key: string; result: Compare } | null>(null);
  const seq = useSeq();
  const newest = runs.slice(0, NEWEST);
  const rows = useLoad<Record<string, DataVersion | null>>(`${newest.map((r) => r.id).join(",")}|${did}|${viewer}`, version, async () => {
    const failed: string[] = [];
    const xs = await Promise.all(newest.map((r) => get<RunData>(`/workflows/runs/${r.id}/data${query({ as: viewer })}`)
      .then((x) => [r.id, x.versions.find((v) => v.data === did && v.current) ?? null] as const)
      .catch((e) => { failed.push(`${r.id.slice(0, 8)}: ${errText(e)}`); return [r.id, null] as const; })));
    if (failed.length) onMsg({ text: `The data of ${failed.length} run${failed.length > 1 ? "s" : ""} could not be loaded — ${failed[0]}`, error: true });
    return Object.fromEntries(xs);
  });
  const other = pick && pick !== run && runs.some((r) => r.id === pick) ? pick : "";
  // a comparison belongs to its two runs and the viewer
  const key = `${other}|${run ?? ""}|${viewer}`;
  const shownCmp = cmp && cmp.key === key ? cmp.result : null;
  const compare = async () => {
    if (!run || !other) return;
    const n = seq.next();
    try {
      const result = await get<Compare>(`/workflows/runs/${other}/compare/${run}${query({ as: viewer })}`);
      if (seq.current(n)) setCmp({ key, result });
    } catch (e) {
      if (seq.current(n)) onMsg({ text: `Runs ${other.slice(0, 8)} and ${run.slice(0, 8)} were not compared — ${errText(e)}`, error: true });
    }
  };
  return (
    <div data-testid="dat-history">
      <div className="small muted">{runs.length > NEWEST ? `The ${NEWEST} newest of ${runs.length} runs` : `${runs.length} run${runs.length === 1 ? "" : "s"}`}, newest first, with the short sha256 of the version of <code>{did}</code> each one holds.</div>
      <table className="wf-table">
        <thead><tr><th>run</th><th>rev</th><th>release</th><th>status</th><th>sha256</th></tr></thead>
        <tbody>
          {newest.map((r) => (
            <tr key={r.id} className={r.id === run ? "k-exit" : ""} tabIndex={0} aria-selected={r.id === run} onClick={() => setRun(r.id)} onKeyDown={onKey(() => setRun(r.id))} style={{ cursor: "pointer" }}
              data-testid="dat-history-row" data-run={r.id}>
              <td>{r.id.slice(0, 8)} <span className="muted">{r.fixture}</span></td><td>{r.revision}</td><td>{r.release}</td><td>{r.status}</td>
              <td><code title={rows.data?.[r.id]?.sha256}>{rows.data?.[r.id]?.sha256.slice(0, 10) ?? "—"}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="agentsys-row-buttons small">
        <label>Compare{" "}
          <select value={other} onChange={(e) => { seq.next(); setPick(e.target.value); }} data-testid="dat-compare-with">
            <option value="">(a run)</option>
            {runs.filter((r) => r.id !== run).map((r) => <option key={r.id} value={r.id}>{r.id.slice(0, 8)} r{r.revision} {r.fixture}</option>)}
          </select>
        </label> with the selected run{run ? <code> {run.slice(0, 8)}</code> : " (none)"}
        <button className="btn small" disabled={!other || !run} onClick={() => void compare()} data-testid="dat-compare">Compare</button>
      </div>
      {shownCmp && <CompareView cmp={shownCmp} a={other} b={run ?? ""} />}
    </div>
  );
}

function CompareView({ cmp, a, b }: { cmp: Compare; a: string; b: string }) {
  const fd = cmp.firstDifference;
  return (
    <div className="small" data-testid="dat-compare-result" data-a={a} data-b={b}>
      <div className="muted">{a.slice(0, 8)} → {b.slice(0, 8)}</div>
      {cmp.pins.length > 0 && <div>Changed pins: {cmp.pins.map((p) => <span key={p.pin}><code>{p.pin}</code> {String(p.a)} → {String(p.b)}; </span>)}</div>}
      {cmp.bindings.map((x) => (
        <div key={x.consumer} data-testid="dat-compare-binding">Changed projection <code>{x.consumer}</code>: {x.changes.map((c) => <span key={c.path}><code>{c.path}</code> {JSON.stringify(c.a)} → {JSON.stringify(c.b)} </span>)}</div>
      ))}
      <div data-testid="dat-first-difference">First differing value: {fd
        ? <><code>{fd.data}{fd.path ? `.${fd.path}` : ""}</code> {fd.change}{fd.b !== undefined ? ` (${JSON.stringify(fd.b)})` : ""}</>
        : "none"}</div>
      <ul>{cmp.data.map((x) => <li key={x.data}><code>{x.data}</code> {x.same ? "same" : (x.changes ?? []).map((c) => `${c.path || "(value)"} ${c.change}`).join("; ")}</li>)}</ul>
      {cmp.agentInputs.map((x) => <div key={x.node}>Agent input of <code>{x.node}</code>: {x.same ? "identical bytes" : "differs"}</div>)}
    </div>
  );
}

function LineageView({ d, did, rec, runData, viewer }: { d: NativeDef; did: string; rec: DataRec; runData: RunData | null; viewer: string }) {
  const flows = flowsOf(d).filter((f) => f.data === did);
  const producers = flows.filter((f) => f.dir === "out");
  const consumers = flows.filter((f) => f.dir === "in");
  const vs = runData?.versions.filter((v) => v.data === did) ?? [];
  return (
    <div className="small" data-testid="dat-lineage">
      <div>Producer: {rec.input ? <code>run input {rec.input}</code> : hasOwn(rec, "literal") ? "a literal of the definition" : producers.length ? producers.map((f) => <code key={`${f.node}.${f.port}`}>{f.node}.{f.port} </code>) : "none"}</div>
      <div>Consumers: {consumers.length ? consumers.map((f) => <code key={`${f.node}.${f.port}`}>{f.node}.{f.port} </code>) : "none (a terminal value)"}</div>
      {runData && <div className="muted">In run {runData.run.slice(0, 8)} (revision {String(runData.identity?.revision)}, {runData.release?.release}) as {viewer}:</div>}
      {runData && vs.length === 0 && <div className="muted">This run holds no version of <code>{did}</code>.</div>}
      {vs.map((v) => (
        <div key={v.id} className="wf-fieldset" data-testid="dat-lineage-version">
          <div>version <code>{v.id.slice(0, 8)}</code> · {v.source} · origin <b>{v.origin}</b>{v.valueRef ? ` · from stored value ${v.valueRef.slice(0, 8)}` : ""}{v.current ? "" : " · superseded"}</div>
          <div>produced by {v.producer.node ? <code>{v.producer.node}.{v.producer.port} ({v.producer.opId})</code> : v.producer.input ? <code>input {v.producer.input}</code> : "literal"}</div>
          <div>used by {v.consumers.length ? v.consumers.map((c) => <code key={c.opId + c.port}>{c.node}.{c.port} </code>) : "—"}</div>
          <div>sha256 <code>{v.sha256}</code></div>
        </div>
      ))}
    </div>
  );
}

// --------------------------------------------------------------------------- runs
function NativeRuns({ wf, d, reg, fixtures, runs, run, setRun, start, viewer, version, draft, setDraft, onMsg, note }: {
  wf: string; d: NativeDef; reg: NRegistry; fixtures: Fixture[]; runs: RunRow[]; run: string | null; setRun: (r: string) => void;
  start: (body: Record<string, unknown>) => Promise<boolean>; viewer: string; version: number; draft: RunDraft; setDraft: (r: RunDraft | null) => void; onMsg: OnMsg; note?: string | null;
}) {
  const types = reg.types;
  const sight = sightOf(reg, viewer);
  const [busy, setBusy] = useState(false);
  const [errs, report] = useErrors();
  const [epoch, setEpoch] = useState(0);
  const [live, setLive] = useState(false);
  const vals = useLoad<ValuesData>(`${wf}|${d.revision}|${viewer}`, version, () => get(`/workflows/${encodeURIComponent(wf)}/values${query({ as: viewer, revision: d.revision })}`),
    (e) => onMsg({ text: `The stored values could not be loaded — ${errText(e)}`, error: true }));
  // a child invocation picked in the invocation tree shows its own run data
  const [drill, setDrill] = useState<{ root: string; run: string } | null>(null);
  const at = drill && drill.root === run ? drill.run : run;
  const data = useRunData(at, viewer, version, onMsg).data;
  const detail = useLoad<RunDetail>(at ? `${at}|${viewer}` : null, version, () => get(`/workflows/runs/${at}${query({ as: viewer })}`),
    (e) => onMsg({ text: `Run ${at?.slice(0, 8)} could not be loaded — ${errText(e)}`, error: true })).data;
  // the typed run inputs of the definition; the server adds which of their paths are restricted
  const inputs: InputInfo[] = Object.entries(d.data ?? {}).filter(([, r]) => typeof r?.input === "string")
    .map(([k, r]) => ({ name: r.input as string, data: k, type: r.type, restricted: vals.data?.inputs.find((i) => i.name === r.input)?.restricted }));
  // a fixture runs its own workflow only (the server answers WRONG_FIXTURE otherwise); any other id runs in the release's default world
  const offered = fixtures.filter((f) => f.workflow === wf && inputs.every((i) => hasOwn(asRecord(f.inputs), i.name)));
  const fixture = draft.fixture !== undefined && (draft.fixture === "" || offered.some((f) => f.name === draft.fixture)) ? draft.fixture : offered[0]?.name ?? "";
  const fx = offered.find((f) => f.name === fixture);
  const rows = inputs.map((i) => {
    const t: T = { ref: i.type };
    const hidden = hiddenPaths(t, types, i.restricted, sight);
    const stored = (vals.data?.values ?? []).filter((v) => v.name === i.name);
    const want = hasOwn(draft.src, i.name) ? draft.src[i.name] : "fixture";
    const src = want === "typed" || want === "fixture" || stored.some((v) => v.id === want) ? want : "fixture";
    // the catalogue shows a fixture as the least privileged viewer sees it: its restricted paths hold no data
    const seeded = fx ? without(asRecord(fx.inputs)[i.name], t, types, new Set(i.restricted ?? [])) : undefined;
    const value = src === "typed" ? draft.typed[i.name] : src === "fixture" ? seeded : stored.find((v) => v.id === src)?.value;
    return { ...i, t, hidden, stored, src, value };
  });
  const setSrc = (name: string, src: string, value?: unknown) => {
    const typed = { ...draft.typed };
    if (src === "typed") typed[name] = value; else delete typed[name];
    setDraft({ ...draft, viewer, fixture, src: { ...draft.src, [name]: src }, typed });
  };
  // a live run calls the model profiles its Agent leaves pin; no fixture world seeds its inputs
  const missing = rows.filter((r) => (r.src === "typed" && r.value === undefined) || (live && r.src === "fixture"));
  const go = async () => {
    const typed = Object.fromEntries(rows.filter((r) => r.src === "typed").map((r) => [r.name, without(r.value, r.t, types, r.hidden)]));
    const stored = Object.fromEntries(rows.filter((r) => r.src !== "typed" && r.src !== "fixture").map((r) => [r.name, r.src]));
    setBusy(true);
    try {
      await start({ ...(live ? { mode: "live" } : fixture ? { fixture } : {}), ...(Object.keys(typed).length ? { inputs: typed } : {}), ...(Object.keys(stored).length ? { values: stored } : {}) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="wf-runs" data-testid="wf-runs">
      <div className="wf-start dat-start" data-testid="dat-start">
        <div className="agentsys-row-buttons small">
          <b>Start run</b><span className="muted">revision {d.revision} · {d.registry}</span>
          <label>world{" "}
            <select value={fixture} disabled={live} onChange={(e) => setDraft({ ...draft, viewer, fixture: e.target.value })} data-testid="wf-fixture" title="The scripted model and the seeded inputs of the run">
              {offered.map((f) => <option key={f.name} value={f.name} title={f.title}>{f.name}</option>)}
              <option value="">no fixture: the release's default world</option>
            </select>
          </label>
          <label className="small" title="Call the model profiles the Agent leaves of this revision pin (a live profile, e.g. a host agent CLI); the inputs are typed or stored, never a fixture's. This spends the provider account's credits.">
            <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} data-testid="wf-live" /> live model calls</label>
          <button className="btn primary small" disabled={busy || errs.size > 0 || missing.length > 0} onClick={() => void go()} data-testid="wf-start"
            title={errs.size > 0 ? "An input holds text that is not a value yet" : missing.length ? `${live ? "A live run takes typed or stored inputs only: choose one for" : "Nothing is typed for"} ${missing.map((r) => r.name).join(", ")}` : "Start a run with these inputs and wait for it"}>▶ Start run</button>
          {busy && <span className="muted" role="status">running…</span>}
        </div>
        {note && <div className="small" role="status" data-testid="ncv-run-note">{note}</div>}
        {inputs.length === 0 && <div className="small muted">This revision declares no run input.</div>}
        {rows.map((r) => (
          <div key={r.name} className="dat-run-input" data-testid="dat-run-input" data-input={r.name} data-source={r.src === "typed" || r.src === "fixture" ? r.src : "stored"}>
            <label className="small"><code>{r.name}</code> <span className="muted">{r.type} →</span>{" "}
              <select value={r.src} onChange={(e) => { setEpoch((x) => x + 1); setSrc(r.name, e.target.value, e.target.value === "typed" ? r.value ?? blank(r.t, types) : undefined); }} data-testid="dat-run-source" data-input={r.name}>
                <option value="fixture">{fx ? `the input of ${fx.name}` : "the default world's input"}</option>
                {r.stored.map((v) => <option key={v.id} value={v.id}>stored v{v.version} · {v.origin}</option>)}
                <option value="typed">typed here</option>
              </select>
            </label>
            {r.src === "typed" && r.value === undefined && <span className="dat-mark required" data-testid="dat-run-input-required">required: nothing is typed yet</span>}
            <details className="small" open={r.src === "typed" || blank(r.t, types) === undefined} data-testid="dat-run-input-editor">
              <summary>{r.src === "typed" ? "the typed value" : "the value (editing it makes it a typed input)"}</summary>
              <div key={`${fixture}|${viewer}|${epoch}`}>
                {r.value === undefined && r.src === "fixture"
                  ? <span className="muted">{fx ? "This fixture seeds no such input." : "Seeded by the default world when the run starts."} Choose “typed here” to enter one.</span>
                  : <ValueEditor t={r.t} value={r.value} onChange={(v) => setSrc(r.name, "typed", v)} path={`run.${r.name}`} pp="" ctx={{ types, hidden: r.hidden, viewer, onError: report }} name={`run input ${r.name}`} required />}
              </div>
              {(r.restricted ?? []).length > 0 && <div className="muted" data-testid="dat-run-input-note">A typed input carries only what {viewer || "the viewer"} can see: restricted paths (<code>{(r.restricted ?? []).join(", ")}</code>) come from a fixture or a stored version, never from this form{r.hidden.size ? "" : " unless you add them"}.</div>}
            </details>
          </div>
        ))}
      </div>
      <div className="wf-runs-body">
        <div className="wf-run-list">
          {runs.length === 0 && <div className="muted small">No run yet.</div>}
          {runs.map((r) => (
            <div key={r.id} className={`list-item wf-run-item ${r.id === run ? "selected" : ""}`} role="button" tabIndex={0} aria-pressed={r.id === run} onClick={() => setRun(r.id)} onKeyDown={onKey(() => setRun(r.id))}
              data-testid="wf-run-item" data-run={r.id}>
              <span className={`wf-status s-${r.status}`}>{r.status}</span>
              <span className={`small wf-mode ${r.synthetic ? "fixture" : "live"}`}>{[r.synthetic ? "SYNTHETIC" : "LIVE", r.fixture ? `fixture ${r.fixture}` : "", `r${r.revision}`, r.release ?? ""].filter(Boolean).join(" · ")}</span>
              <span className="muted small">{new Date(r.created).toLocaleString()}</span>
            </div>
          ))}
        </div>
        {data && detail && (
          <div className="wf-run" data-testid="dat-run" data-run={run ?? ""} data-shown={at ?? ""}>
            <div className="wf-run-head">
              {detail.synthetic ? <span className="wf-badge fixture" data-testid="dat-run-synthetic">{detail.fixture ? `FIXTURE ${detail.fixture} · ` : ""}synthetic data</span> : <span className="wf-badge">{detail.fixture ? `fixture ${detail.fixture}` : "no fixture"}</span>}
              <span className={`wf-status s-${detail.status}`} data-testid="dat-run-status">{detail.status}</span>
              {detail.errorCode && <code className="error-text" data-testid="dat-run-error">{detail.errorCode}</code>}
              <span className="small">workflow <code>{String(data.identity?.workflow)}</code> r{String(data.identity?.revision)} · schema {String(data.identity?.schemaVersion)} · {data.release?.release} · product {String(data.identity?.product)}</span>
            </div>
            <InvocationTree run={run} selected={at} version={version} viewer={viewer} onSelect={(r) => setDrill(r && run ? { root: run, run: r } : null)} />
            {detail.output && <pre className="wf-output" data-testid="dat-run-output">{j(detail.output)}</pre>}
            <h4 className="wf-h">Bindings</h4>
            <table className="wf-table" data-testid="dat-run-bindings"><tbody>{Object.entries(data.bindings ?? {}).map(([k, b]) => <tr key={k}><td><code>{k}</code></td><td>{b.producer}</td><td>{b.projection ? <code>{JSON.stringify(b.projection)}</code> : ""}</td></tr>)}</tbody></table>
            <h4 className="wf-h">Data versions (as {viewer || "the default viewer"})</h4>
            <table className="wf-table" data-testid="dat-run-versions">
              <thead><tr><th>data</th><th>type</th><th>origin</th><th>producer</th><th>value</th></tr></thead>
              <tbody>{data.versions.map((v) => (
                <tr key={v.id} data-data={v.data}><td><code>{v.data}</code></td><td>{v.type}</td><td>{v.origin}</td>
                  <td>{v.producer.node ? `${v.producer.node}.${v.producer.port}` : v.producer.input ? `input ${v.producer.input}` : "literal"}</td>
                  <td className="wf-decision"><pre>{JSON.stringify(shown(v.value, { ref: v.type }, types, hiddenPaths({ ref: v.type }, types, v.restricted, sight)))}</pre></td></tr>
              ))}</tbody>
            </table>
            <h4 className="wf-h">Agent invocations</h4>
            {data.invocations.length === 0 && <div className="muted small wf-world" data-testid="dat-no-invocation">No model call.</div>}
            {data.invocations.map((i) => (
              <div key={i.id} className="wf-world small" data-testid="dat-invocation" data-node={i.node}>
                <div><code>{i.node}</code> · {i.role} · {i.skill} · {i.outcome ?? "no outcome"} · input sha256 <code>{i.inputSha256 ?? "—"}</code></div>
                <Receipt loader={i.loader} />
                <pre className="wf-output">{j(i.input)}</pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
