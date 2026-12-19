/* The native canvas editor (requirements V7, module 06; contracts/Native.md part A). One working definition is edited
   through a palette, port-to-port wiring and the properties inspector; control routes live in `next`, data
   connections in the port maps and the Loop boundary bindings, and every connector drawn is derived from them.
   Coordinates, folding, pinned rows and the view (mode, pan, zoom) are layout only: they never change the definition.

   Nothing here knows a particular workflow: stencils come from the registry release, ports from its handlers. */
import { useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { createPortal } from "react-dom";
import { ApiError, get, type ModelList, post } from "../api";
import MoreMenu from "./MoreMenu";
import { type BoundSite, CANVAS_WORDS, type CanvasApi, CanvasApiContext, type CanvasWords, type ExposeAdded as Added, wordsOf } from "./canvasApi";
import { confirmAction } from "./Confirm";
import { boundSkillId, openSkillPackage } from "./SkillPackageEditor";
import { CallInspector, callChildNodes, callExpanded, callLabel, callPorts, ChildView, ExtractPanel, handlerName, ImplementationChoice, openChild, refName, refOf, toggleCall, UseAsAgent, useCallInterfaces } from "./Composition";
import { isMachineId, TechDetails } from "./studio/TechDetails";
import type { AgentSpec, CallStencil, DataRec, Fixture, FocusLayout, Handler, HandlerPort, NativeDef, NLayout, NNode, NRegistry, Problem, Route, RunRow, T } from "./DataEditor";
import { type Pane, Splitter } from "./Split";
import { WorkflowAgentsMd } from "./WorkflowAgentsMd";
import "./NativeCanvas.css";

// --------------------------------------------------------------------------- the model
/** A working definition: a draft that was never published has no revision yet. */
export type WDef = Omit<NativeDef, "revision"> & { revision?: number };
interface Ent { path: string; id: string; node: NNode; loop: string }
interface Port { name: string; type?: string; required?: boolean }
interface Ports { ins: Port[]; outs: Port[]; outcomes: string[] }
interface DataEnt { key: string; id: string; rec: DataRec; scope: string }
/** One place of the definition that names a data id (`write`: the place produces it). */
interface DRef { node: string; port: string; what: string; write: boolean }
interface Edge { from: string; outcome: string; kind: "node" | "repeat" | "exit" | "body" | "arm" | "open"; to?: string; reason?: string }
type Res = { def: WDef; sel?: string; note?: string } | { error: string };
type Msg = { text: string; error?: boolean } | null;

const BUDGET = "budget_exhausted", REASON = "reason";
const ID = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;
const CONTROL: Record<string, string> = { decision: "Decision", branch: "Branch", merge: "Merge", fork: "Fork", join: "Join", loop: "Loop", end: "End" };
const OPS: Record<string, string> = { eq: "= equals", ne: "≠ differs", lt: "< less than", lte: "≤ at most", gt: "> greater than", gte: "≥ at least" };
const ICON: Record<string, string> = { agent: "◉", task: "⚙", end: "■", loop: "⟲", decision: "◇", branch: "⑂", merge: "⑃", fork: "⫚", join: "⫙", wait: "⏸", workflowAgent: "⧉" };
const clone = <V,>(v: V): V => (v === undefined ? v : JSON.parse(JSON.stringify(v)) as V);
const has = (o: object | null | undefined, k: string) => !!o && Object.prototype.hasOwnProperty.call(o, k);
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const stable = (v: unknown): string => (Array.isArray(v) ? `[${v.map(stable).join(",")}]`
  : isObj(v) ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${stable(v[k])}`).join(",")}}` : JSON.stringify(v) ?? "null");
const same = (a: unknown, b: unknown) => stable(a) === stable(b);
const parentOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");
const leaf = (path: string) => path.slice(path.lastIndexOf("/") + 1);
const join = (scope: string, id: string) => (scope ? `${scope}/${id}` : id);
const inside = (scope: string, loop: string) => scope === "" || loop === scope || loop.startsWith(`${scope}/`);
const short = (s: string | null | undefined, n = 8) => (s ? s.slice(0, n) : "—");
const show = (v: unknown) => (v === undefined ? "—" : typeof v === "string" ? v : JSON.stringify(v));
const cut = (s: string, n: number) => (s.length > n ? `${s.slice(0, Math.max(1, n - 1))}…` : s);
const onKey = (f: () => void) => (e: React.KeyboardEvent) => {
  if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); f(); }
};
const errText = (e: unknown): string => {
  if (!(e instanceof ApiError)) return e instanceof Error ? e.message : String(e);
  const ps = Array.isArray(e.details?.problems) ? e.details.problems as Problem[] : [];
  const more = ps.map((p) => `${p.path}: ${p.message}`).filter((p) => !e.message.includes(p));
  return `${e.code}: ${e.message}${more.length ? ` — ${more.join("; ")}` : ""}`;
};

/** The Studio Agent handlers (`agent.<revision>`) a graph's nodes pin, nested scopes included. */
export function agentPins(def: Pick<WDef, "nodes">): string[] {
  return [...new Set(entries(def).map((e) => e.node.handler).filter((h): h is string => typeof h === "string" && h.startsWith("agent.")))].sort();
}
function entries(def: Pick<WDef, "nodes">): Ent[] {
  const out: Ent[] = [];
  const walk = (nodes: Record<string, NNode> | undefined, loop: string) => {
    for (const [id, node] of Object.entries(nodes ?? {})) {
      if (!isObj(node)) continue;
      out.push({ path: join(loop, id), id, node, loop });
      if (node.kind === "loop") walk(node.nodes, join(loop, id));
    }
  };
  walk(def.nodes, "");
  return out;
}
export function nodeAt(def: Pick<WDef, "nodes">, path: string): NNode | undefined {
  let ns: Record<string, NNode> | undefined = def.nodes, n: NNode | undefined;
  for (const s of path.split("/")) { n = ns && has(ns, s) ? ns[s] : undefined; ns = n?.nodes; }
  return n;
}
/** The scope a Loop path names ("" is the definition): its nodes and its data, created when missing. */
function scopeAt(def: WDef, loop: string): { nodes: Record<string, NNode>; data: Record<string, DataRec>; entry?: string } {
  const s = (loop ? nodeAt(def, loop) : def) as { nodes?: Record<string, NNode>; data?: Record<string, DataRec>; entry?: string } | undefined;
  if (!s) return { nodes: {}, data: {} };
  if (!isObj(s.nodes)) s.nodes = {};
  if (!isObj(s.data)) s.data = {};
  return s as { nodes: Record<string, NNode>; data: Record<string, DataRec>; entry?: string };
}
/** Every data record, outer ones first; a body record's key is `<loop path>/<id>` (ids are unique across scopes). */
function dataList(def: WDef): DataEnt[] {
  const out: DataEnt[] = Object.entries(def.data ?? {}).filter(([, r]) => isObj(r)).map(([id, rec]) => ({ key: id, id, rec, scope: "" }));
  for (const e of entries(def)) if (e.node.kind === "loop") for (const [id, rec] of Object.entries(e.node.data ?? {})) if (isObj(rec)) out.push({ key: `${e.path}/${id}`, id, rec, scope: e.path });
  return out;
}
const dataIndex = (def: WDef) => new Map(dataList(def).reverse().map((d) => [d.id, d]));
const routeOf = (r: Route | undefined): { kind: "node" | "repeat" | "exit" | "none"; target: string } => (
  typeof r === "string" ? { kind: r ? "node" : "none", target: r }
    : isObj(r) && typeof r.repeat === "string" ? { kind: "repeat", target: r.repeat }
      : isObj(r) && typeof r.exit === "string" ? { kind: "exit", target: r.exit }
        : isObj(r) && typeof r.node === "string" && r.node ? { kind: "node", target: r.node } : { kind: "none", target: "" });
/** The exits of a Loop: every reason a publication, an outer route or a body route names. */
function reasonsOf(n: NNode): string[] {
  const exits = Object.values(n.nodes ?? {}).flatMap((b) => Object.values(isObj(b) ? b.next ?? {} : {}).map(routeOf).filter((r) => r.kind === "exit").map((r) => r.target));
  return [...new Set([...Object.keys(n.publish ?? {}), ...Object.keys(n.next ?? {}), ...exits])];
}
function portsOf(n: NNode, reg: NRegistry): Ports {
  const h = n.handler ? reg.handlers.find((x) => x.name === n.handler) : undefined;
  const more = (ps: Port[], m: Record<string, unknown> | undefined) => [...ps, ...Object.keys(isObj(m) ? m : {}).filter((k) => !ps.some((p) => p.name === k)).map((name) => ({ name }))];
  const next = Object.keys(isObj(n.next) ? n.next : {});
  switch (n.kind) {
    case "decision": return { ins: [{ name: "left", required: true }, { name: "right", required: true }], outs: [{ name: "value", type: "Boolean", required: true }], outcomes: ["done"] };
    case "branch": return { ins: [{ name: "selector", required: true }], outs: [{ name: "selected", required: true }], outcomes: next };
    case "merge": return { ins: [], outs: more([], n.out), outcomes: ["done"] };
    case "fork": return { ins: [], outs: [{ name: "openedArms", type: "ArmList", required: true }], outcomes: (n.arms ?? []).map((a) => `arm:${a.id}`) };
    case "join": return { ins: more([], n.in), outs: [{ name: "completedArms", type: "ArmList", required: true }], outcomes: ["done"] };
    case "loop": return { ins: Object.keys(n.slots ?? {}).map((s) => ({ name: `slots.${s}`, required: true })), outs: more([], n.out), outcomes: reasonsOf(n) };
    // a call's ports are its pinned child's interface (once it was read): run inputs, End outputs and returns
    case "workflowAgent": { const c = callPorts(n, reg.source); return { ins: more(c?.ins ?? [], n.in), outs: more(c?.outs ?? [], n.out), outcomes: [...new Set([...(c?.outcomes ?? []), ...next])] }; }
    default: return {
      ins: more((h?.inputs ?? []).map((p) => ({ name: p.name, type: p.type, required: p.required !== false })), n.in),
      outs: more((h?.outputs ?? []).map((p) => ({ name: p.name, type: p.type, required: p.required !== false })), n.out),
      outcomes: n.kind === "end" ? [] : [...new Set([...(h?.outcomes ?? []), ...next])],
    };
  }
}
/** The data id a port is bound to (a Loop's `slots.<name>` port is the slot's initial value). */
const boundTo = (n: NNode, port: string): string | undefined => {
  const v = port.startsWith("slots.") ? n.slots?.[port.slice(6)]?.initial : n.in?.[port];
  return typeof v === "string" && v ? v : undefined;
};
/** Visits every place that names a data id; `set(undefined)` removes that binding. */
function eachData(def: Pick<WDef, "nodes">, fn: (id: string, r: DRef, set: (v?: string) => void) => void) {
  for (const e of entries(def)) {
    const n = e.node;
    const map = (m: Record<string, string> | undefined, what: string, write: boolean, pre = "") => {
      if (!isObj(m)) return;
      for (const [p, id] of Object.entries(m)) if (typeof id === "string") fn(id, { node: e.path, port: pre + p, what, write }, (v) => { if (v === undefined) delete m[p]; else m[p] = v; });
    };
    map(n.in, "input", false);
    map(n.out, n.kind === "loop" ? "result" : "output", true);
    for (const [c, m] of Object.entries(isObj(n.cases) ? n.cases : {})) map(m, "merge case", false, `cases.${c}.`);
    if (n.kind !== "loop") continue;
    if (typeof n.iteration === "string") fn(n.iteration, { node: e.path, port: "iteration", what: "iteration", write: true }, (v) => { if (v === undefined) delete n.iteration; else n.iteration = v; });
    for (const [s, slot] of Object.entries(isObj(n.slots) ? n.slots : {})) {
      if (!slot || typeof slot !== "object") continue;
      if (typeof slot.initial === "string") fn(slot.initial, { node: e.path, port: `slots.${s}`, what: "slot initial", write: false }, (v) => { if (v === undefined) delete slot.initial; else slot.initial = v; });
      if (typeof slot.current === "string") fn(slot.current, { node: e.path, port: `slots.${s}.current`, what: "slot current", write: true }, (v) => { if (v === undefined) delete slot.current; else slot.current = v; });
      map(slot.feedback, "feedback", false, `slots.${s}.feedback.`);
    }
    for (const [r, m] of Object.entries(isObj(n.publish) ? n.publish : {})) map(m, "publication", false, `publish.${r}.`);
  }
}
function refsOf(def: WDef, id: string): DRef[] {
  const out: DRef[] = [];
  eachData(def, (x, r) => { if (x === id) out.push(r); });
  return out;
}
function edgesOf(def: WDef): Edge[] {
  const all = entries(def);
  const paths = new Set(all.map((e) => e.path));
  const out: Edge[] = [];
  for (const e of all) {
    const to = (id: string) => (paths.has(join(e.loop, id)) ? join(e.loop, id) : undefined);
    if (e.node.kind === "fork") for (const a of e.node.arms ?? []) out.push({ from: e.path, outcome: `arm:${a.id}`, kind: a.node && to(a.node) ? "arm" : "open", to: to(a.node) });
    for (const [oc, r] of Object.entries(isObj(e.node.next) ? e.node.next : {})) {
      const x = routeOf(r);
      if (x.kind === "exit") out.push({ from: e.path, outcome: oc, kind: "exit", reason: x.target, to: e.loop || undefined });
      else if (x.kind !== "none" && to(x.target)) out.push({ from: e.path, outcome: oc, kind: x.kind, to: to(x.target) });
      else out.push({ from: e.path, outcome: oc, kind: "open" });
    }
    if (e.node.kind === "loop" && e.node.entry && paths.has(`${e.path}/${e.node.entry}`)) out.push({ from: e.path, outcome: "body", kind: "body", to: `${e.path}/${e.node.entry}` });
  }
  return out;
}
function uid(taken: Set<string>, base: string): string {
  let b = base.replace(/[^A-Za-z0-9_]+/g, "_").replace(/^[^A-Za-z]+/, "").slice(0, 56) || "item";
  if (!ID.test(b)) b = "item";
  let id = b;
  for (let i = 2; taken.has(id); i++) id = `${b}_${i}`;
  taken.add(id);
  return id;
}
const nodeIds = (def: WDef) => new Set(entries(def).map((e) => e.id));
const dataIds = (def: WDef) => new Set(dataList(def).map((d) => d.id));
/** A type name of the release: `prefer` when the release declares it, else the first one `ok` accepts. */
function typeFor(reg: NRegistry, prefer: string, ok: (t: T) => boolean): string {
  if (has(reg.types, prefer)) return prefer;
  return Object.keys(reg.types).find((k) => ok(reg.types[k])) ?? prefer;
}
const isString = (t: T) => t.kind === "scalar" && t.base === "string";
const isCount = (t: T) => t.kind === "scalar" && (t.base === "positiveInteger" || t.base === "integer") && !t.unit;

// --------------------------------------------------------------------------- edits (each returns a new definition)
/** Place a stencil in a scope: "data", a control kind, or a handler of the release. A processing node gets one data
    record per output port, bound in `out`; a Loop's records go into the Loop's own `data`. */
function place(def0: WDef, reg: NRegistry, stencil: string, loop: string, endTarget?: string, want?: string): Res {
  const def = clone(def0);
  if (loop && nodeAt(def, loop)?.kind !== "loop") return { error: `${loop} is not a Loop of this graph` };
  const scope = scopeAt(def, loop);
  const taken = dataIds(def);
  const mk = (port: string, type: string, into = scope.data) => { const id = uid(taken, port); into[id] = { type }; return id; };
  if (stencil === "data" || stencil === "input") {
    const id = mk(stencil, Object.keys(reg.types)[0] ?? "");
    if (stencil === "input") scope.data[id].input = id;
    return { def, sel: `data:${join(loop, id)}` };
  }
  const h = reg.handlers.find((x) => x.name === stencil);
  const call = stencil.startsWith("call:") ? reg.calls?.find((c) => `call:${c.id}@${c.revision}` === stencil) : undefined;
  let n: NNode;
  if (call) n = { kind: "workflowAgent", workflow: { id: call.id, revision: call.revision }, in: {}, out: Object.fromEntries(call.outputs.map((p) => [p.name, mk(p.name, p.type)])), next: {} } as NNode;
  else if (h) {
    const out = Object.fromEntries((h.outputs ?? []).map((p) => [p.name, mk(p.name, p.type)]));
    n = { kind: h.kind, handler: h.name, ...(h.kind === "agent" && h.role ? { role: h.role.id, skill: h.role.skill } : {}), in: {}, out, ...(h.kind === "end" ? {} : { next: {} }) };
  } else if (stencil === "decision") n = { kind: "decision", op: "eq", in: {}, out: { value: mk("value", "Boolean") }, next: {} };
  else if (stencil === "branch") n = { kind: "branch", in: {}, out: { selected: mk("selected", typeFor(reg, "Case", isString)) }, next: { true: { node: "" }, false: { node: "" } } };
  else if (stencil === "merge") n = { kind: "merge", branch: "", cases: {}, out: { completion: mk("completion", "Completion") }, next: {} };
  else if (stencil === "fork") n = { kind: "fork", arms: [], out: { openedArms: mk("openedArms", "ArmList") }, join: "" };
  else if (stencil === "join") n = { kind: "join", fork: "", in: {}, out: { completedArms: mk("completedArms", "ArmList") }, next: {} };
  else if (stencil === "loop") {
    const data: Record<string, DataRec> = {};
    const iteration = mk("iteration", typeFor(reg, "Iteration", isCount), data);
    n = { kind: "loop", entry: "", maxIterations: 1, iteration, slots: {}, data, nodes: {}, publish: { [BUDGET]: {} }, out: { [REASON]: mk(REASON, typeFor(reg, "ExitReason", isString)) }, next: { [BUDGET]: "" } };
  } else return { error: `The release ${reg.release} has no stencil ${stencil}` };
  // Configure the blank root's End in place, keeping its ID, incoming routes and layout.
  const blankEnd = h?.kind === "end" && !loop && def.schemaVersion === 4
    ? endTarget ?? Object.keys(scope.nodes).find((k) => scope.nodes[k].kind === "end" && !scope.nodes[k].handler) : undefined;
  const id = blankEnd ?? uid(nodeIds(def), want ? want.replace(/[^A-Za-z0-9_]+/g, "_").replace(/^[^A-Za-z]+/, "") || "agent" : call ? call.title.replace(/[^A-Za-z0-9_]+/g, "_").replace(/^[^A-Za-z]+/, "") || "call" : h ? placedId(h.name) ?? (h.kind === "agent" && h.name.startsWith(STUDIO_AGENT) && h.title ? slugOf(h.title, "agent") : h.name.slice(h.name.lastIndexOf(".") + 1)) : stencil);
  scope.nodes[id] = n;
  // a schema-4 graph returns exactly the statuses of its one End handler
  if (h?.kind === "end" && !loop && def.schemaVersion === 4 && Array.isArray(h.statuses)) def.returns = [...h.statuses];
  if (!scope.entry && n.kind !== "end") scope.entry = id;
  return { def, sel: join(loop, id) };
}

// --------------------------------------------------------------------------- project Agents (Agent Studio)
/* An Agent Studio project places its Agent components as handlers `agent.<revision>`. Apply in the inspector freezes the
   next revision; `repinAgent` moves every node of the old revision to the new one and reconciles what changed. */
const STUDIO_AGENT = "agent.";
const slugOf = (name: string, dflt: string) => name.replace(/[^A-Za-z0-9_]+/g, "_").replace(/^[^A-Za-z]+/, "").replace(/_+$/, "").slice(0, 56) || dflt;
/** Whether a node id is the one placing the Agent `name` gave it (its slug, maybe numbered), not an author's own. */
const autoId = (id: string, name: string) => { const b = slugOf(name, "agent"); return id === b || new RegExp(`^${b}_\\d+$`).test(id); };
export interface Repinned { def: WDef; layout: NLayout; nodes: string[]; renamed: Record<string, string>; notes: string[]; sel?: string }
/** Every node of the handler `from` pinned to `to` (nested Loops too): its role and Skill follow the new handler, an
    input binding is kept while the port exists with the same type, an output keeps its data record while name and
    type match (an unread record is retyped, a read one replaced by a new one), a removed output's unread record is
    deleted, a new output gets a record in the node's scope and a removed outcome loses its route. A node whose id
    placing gave it from the Agent's old name takes the new name. What an author must look at is in `notes`. */
/** The ports a repinned node takes: a handler's, or the interface of a child workflow's revision. */
interface Face { inputs?: HandlerPort[]; outputs?: HandlerPort[]; outcomes?: string[] }
/** Reconciles the node at `e` with its new ports (see repinAgent); what an author must look at goes into `notes`. */
function fitPorts(def: WDef, e: Ent, h: Face, taken: Set<string>, notes: string[]) {
  const readers = (d: WDef, id: string, but: string) => refsOf(d, id).filter((r) => !r.write && r.node !== but).map((r) => `${r.node}.${r.port}`);
  const recOf = (d: WDef, id: string) => dataList(d).find((x) => x.id === id);
  const n = e.node, at = e.path;
  const ins = new Map((h.inputs ?? []).map((p) => [p.name, p]));
  const inMap = isObj(n.in) ? n.in : (n.in = {});
  for (const [port, id] of Object.entries(inMap)) {
    const p = ins.get(port);
    if (!p) { delete inMap[port]; notes.push(`${at}.${port} is no longer an input: its binding to ${id} was removed`); continue; }
    const r = typeof id === "string" ? recOf(def, id) : undefined;
    if (r && p.type && r.rec.type !== p.type) { delete inMap[port]; notes.push(`${at}.${port} is ${p.type} now (${id} is ${r.rec.type}): bind it again`); }
  }
  for (const p of h.inputs ?? []) if (p.required !== false && !has(inMap, p.name)) notes.push(`bind the input ${at}.${p.name} (${p.type})`);
  const outs = new Map((h.outputs ?? []).map((p) => [p.name, p]));
  const outMap = isObj(n.out) ? n.out : (n.out = {});
  const scope = scopeAt(def, e.loop);
  for (const [port, id] of Object.entries(outMap)) {
    if (outs.has(port)) continue;
    delete outMap[port];
    const rd = readers(def, id, at), r = recOf(def, id);
    if (rd.length) notes.push(`${at} no longer writes ${id} (${port}), which ${rd.join(", ")} still read${rd.length === 1 ? "s" : ""}: rewire ${rd.length === 1 ? "it" : "them"}`);
    else if (r && !refsOf(def, id).some((x) => x.write)) delete scopeAt(def, r.scope).data[id];
  }
  for (const p of h.outputs ?? []) {
    const id = outMap[p.name], r = typeof id === "string" ? recOf(def, id) : undefined;
    if (r && (!p.type || r.rec.type === p.type)) continue;
    if (r && !readers(def, id, at).length) { r.rec.type = p.type ?? r.rec.type; continue; }
    const nid = uid(taken, p.name);
    scope.data[nid] = { type: p.type ?? "" };
    outMap[p.name] = nid;
    if (r) notes.push(`${at}.${p.name} is ${p.type} now: it writes the new ${nid}; ${readers(def, id, at).join(", ")} still read${readers(def, id, at).length === 1 ? "s" : ""} ${id} (${r.rec.type})`);
  }
  const ocs = new Set(h.outcomes ?? []);
  const next = isObj(n.next) ? n.next : (n.next = {});
  for (const oc of Object.keys(next)) if (!ocs.has(oc)) { delete next[oc]; notes.push(`${at} has no outcome ${oc} now: its route was removed`); }
  for (const oc of ocs) if (!has(next, oc) || routeOf(next[oc]).kind === "none") notes.push(`route the outcome ${at}.${oc}`);
}
export function repinAgent(def0: WDef, layout0: NLayout, reg: NRegistry, from: string, to: string, o: { names?: { from: string; to: string }; sel?: string | null; only?: string } = {}): Repinned | { error: string } {
  const { names, only } = o;
  let sel = o.sel;
  const h = reg.handlers.find((x) => x.name === to);
  if (!h) return { error: `The palette has no ${to}: refresh it and pin the Agent again` };
  let def = clone(def0), layout = layout0;
  const notes: string[] = [], nodes: string[] = [], renamed: Record<string, string> = {};
  const taken = dataIds(def);
  for (const e of entries(def).filter((x) => x.node.handler === from && (only === undefined || x.path === only))) {
    const n = e.node;
    nodes.push(e.path);
    n.handler = to;
    if (h.role) { n.role = h.role.id; n.skill = h.role.skill; } else { delete n.role; delete n.skill; }
    fitPorts(def, e, h, taken, notes);
  }
  if (names && names.from !== names.to) {
    for (const at of [...nodes]) {
      if (!autoId(leaf(at), names.from)) continue;
      const others = nodeIds(def); others.delete(leaf(at));
      const want = uid(others, slugOf(names.to, "agent"));
      const r = renameNode(def, layout, at, want);
      if ("error" in r) continue;
      def = r.def; layout = r.layout; renamed[at] = r.path;
      nodes[nodes.indexOf(at)] = r.path;
      if (sel === at) sel = r.path;
    }
  }
  return { def, layout, nodes, renamed, notes, ...(sel ? { sel } : {}) };
}
/** The call at `path` pinned to the revision `call` of its child workflow (the palette's stencil of that revision):
    its ports, data and routes are reconciled as repinAgent's are. */
export function repinCall(def0: WDef, path: string, call: CallStencil): { def: WDef; notes: string[] } | { error: string } {
  const def = clone(def0);
  const e = entries(def).find((x) => x.path === path);
  if (!e || e.node.kind !== "workflowAgent") return { error: `${path} is not a call of this graph` };
  (e.node as NNode & { workflow?: { id: string; revision: number } }).workflow = { id: call.id, revision: call.revision };
  const notes: string[] = [];
  fitPorts(def, e, { inputs: call.inputs, outputs: call.outputs, outcomes: call.returns }, dataIds(def), notes);
  return { def, notes };
}

// --------------------------------------------------------------------------- Agents placed in the workflow
/* A schema-4 workflow may place its own Agents (the Agent stencil): `agents` maps an id to its spec, and an Agent node
   names one as the handler `agent:<id>` with the role `agent.<id>` (backend native/inline.py composes them with the
   release). Here they are handlers like any other, so ports, wiring and routes work unchanged. */
export const AGENT_HANDLER = "agent:", AGENT_ROLE = "agent.", AGENT_SKILL = "workflow.agent@1";
const NEW_AGENT = "agent+new";
const OUTCOME = /^[a-z][a-z0-9_]{0,39}$/;
export const agentsOf = (def: Pick<WDef, "agents">): Record<string, AgentSpec> => (isObj(def.agents) ? def.agents as Record<string, AgentSpec> : {});
export const placedId = (handler?: string | null) => (handler?.startsWith(AGENT_HANDLER) ? handler.slice(AGENT_HANDLER.length) : null);
function placedHandler(id: string, s: AgentSpec): Handler {
  const ports = (m: unknown) => Object.entries(isObj(m) ? m as Record<string, { type?: string; required?: boolean }> : {}).filter(([, p]) => isObj(p));
  return {
    name: AGENT_HANDLER + id, kind: "agent", title: (typeof s.title === "string" && s.title.trim()) || id, doc: s.role || "an Agent placed in this workflow", config: { inline: { agent: id } },
    inputs: ports(s.inputs).map(([name, p]) => ({ name, type: String(p.type ?? ""), required: p.required !== false })),
    outputs: ports(s.outputs).map(([name, p]) => ({ name, type: String(p.type ?? "") })),
    outcomes: Object.keys(isObj(s.outcomes) ? s.outcomes : {}),
    role: { id: AGENT_ROLE + id, skill: s.skill || AGENT_SKILL, package: { root: "", digest: "" } },
  };
}
/** The release with the Agents the definition places added as handlers (the release itself when it places none). */
export function withAgents(reg: NRegistry, def: Pick<WDef, "agents">): NRegistry {
  const as = Object.entries(agentsOf(def)).filter(([, s]) => isObj(s));
  if (!as.length) return reg;
  const names = new Set(as.map(([k]) => AGENT_HANDLER + k));
  return { ...reg, handlers: [...reg.handlers.filter((h) => !names.has(h.name)), ...as.map(([k, s]) => placedHandler(k, s))] };
}
/** The type a new port of an Agent starts with: a text scalar of the release, else its first type ("" when it has none). */
const portType = (reg: NRegistry) => { const t = typeFor(reg, "Text", isString); return has(reg.types, t) ? t : Object.keys(reg.types)[0] ?? ""; };
const LIVE_ADAPTER = "agent-cli";
/** The adapters a placed Agent can run with (it runs live only): the live ones of the host's options. */
const liveAdapters = (o: AgentOptions | null) => Object.entries(o?.adapters ?? {}).filter(([, a]) => a.live && !a.scripted).map(([k]) => k);
/** What `+ New Agent` places: the host's default profile (a live one) and Skill, no input, one output written by `done`. */
function newAgentSpec(reg: NRegistry, o?: AgentOptions | null): AgentSpec {
  const base = o?.default ?? null, lives = liveAdapters(o ?? null);
  const s: AgentSpec = clone(base ?? { title: "Agent", role: "", instructions: "Describe what this Agent does with its input.", model: { adapter: LIVE_ADAPTER, settings: {} }, skill: AGENT_SKILL, tools: [], inputs: {}, outputs: {}, outcomes: {} });
  if (o && !lives.includes(String(s.model?.adapter ?? ""))) s.model = { adapter: lives[0] ?? LIVE_ADAPTER, settings: {} };
  return { ...s, title: "Agent", tools: [], inputs: {}, outputs: { result: { type: portType(reg) } }, outcomes: { done: ["result"] } };
}
/** How many nodes place the Agent `id`, in every scope (Loop bodies and any other nested node map). */
function agentUses(def: Pick<WDef, "nodes">, id: string): string[] {
  const out: string[] = [];
  const walk = (nodes: unknown, at: string) => {
    if (!isObj(nodes)) return;
    for (const [k, n] of Object.entries(nodes as Record<string, NNode>)) {
      if (!isObj(n)) continue;
      if (n.handler === AGENT_HANDLER + id || n.role === AGENT_ROLE + id) out.push(join(at, k));
      walk(n.nodes, join(at, k));
    }
  };
  walk(def.nodes, "");
  return out;
}
/** The definition without the unused Agent `id` (null when a node still places it). */
function removeAgent(def0: WDef, id: string): WDef | null {
  if (agentUses(def0, id).length || !has(agentsOf(def0), id)) return null;
  const def = clone(def0), as = { ...agentsOf(def) };
  delete as[id];
  if (Object.keys(as).length) def.agents = as; else delete def.agents;
  return def;
}
/** Add `spec` to the definition's Agents (under a free id from `name`) and place a node of it in `loop`. */
function placeAgent(def0: WDef, reg: NRegistry, spec: AgentSpec, name: string, loop: string): Res {
  const def = clone(def0);
  const id = uid(new Set(Object.keys(agentsOf(def))), name);
  def.agents = { ...agentsOf(def), [id]: clone(spec) };
  return place(def, withAgents(reg, def), AGENT_HANDLER + id, loop);
}
export interface AgentSetting { type: string; of?: string[]; default: unknown; fixed?: boolean; capability?: boolean; doc?: string; min?: number; max?: number; maxLength?: number; patternDoc?: string }
export interface AgentOptions {
  skills: { ref: string; package: string; release: string | null; default?: boolean }[];
  adapters: Record<string, { title: string; live?: boolean; scripted?: boolean; doc?: string; settings: Record<string, AgentSetting> }>;
  defaultSkill: string; live: boolean; default: AgentSpec;
  /** the tools an Agent may opt into (the host's read-only source tools), what is never offered, the host's source
      collections ([workflows.sources]) and the pinned limit of tool calls per answer */
  tools?: { name: string; doc: string; readOnly?: boolean }[]; notOffered?: Record<string, string>; sources?: string[]; maxToolCalls?: number;
}
let agentOptions: Promise<AgentOptions> | null = null;
interface AgentOpts { opts: AgentOptions | null; error: string | null; retry: () => void }
/** What a placed Agent may bind on this host (the reviewed Skills, the model adapters, the tools); `opts` is null until
    read or without the workflow engine's routes, and a failed read says so (`error`) until `retry` reads it again. */
function useAgentOptions(on: boolean): AgentOpts {
  const [o, setO] = useState<AgentOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    if (!on) return;
    let alive = true;
    setError(null);
    if (!agentOptions) { agentOptions = get<AgentOptions>("/workflows/agents/options"); agentOptions.catch(() => { agentOptions = null; }); }
    agentOptions.then((x) => { if (alive) setO(x); }).catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [on, tries]);
  const retry = useCallback(() => setTries((n) => n + 1), []);
  return { opts: o, error, retry };
}
/** Rename a key of a map in place, keeping its position. */
function rekey<V>(m: Record<string, V>, from: string, to: string) {
  const all = Object.entries(m);
  for (const k of Object.keys(m)) delete m[k];
  for (const [k, v] of all) m[k === from ? to : k] = v;
}
const rePath = (k: string, from: string, to: string) => (k === from ? to : k.startsWith(`${from}/`) ? to + k.slice(from.length) : k);
/** Rename a node id in every place that names it: entry, routes, feedback keys, branch / fork / join references. */
function renameNode(def0: WDef, layout: NLayout, path: string, to: string): { def: WDef; layout: NLayout; path: string } | { error: string } {
  const id = leaf(path), loop = parentOf(path);
  if (to === id) return { def: def0, layout, path };
  if (!ID.test(to)) return { error: `${to || "An empty name"} is not an id: a letter, then letters, digits and _ (at most 64)` };
  if (nodeIds(def0).has(to)) return { error: `Another node is already named ${to}` };
  const def = clone(def0);
  const scope = scopeAt(def, loop);
  if (!has(scope.nodes, id)) return { error: `No node ${path}` };
  rekey(scope.nodes, id, to);
  if (scope.entry === id) scope.entry = to;
  for (const m of Object.values(scope.nodes)) {
    for (const [oc, r] of Object.entries(isObj(m.next) ? m.next : {})) {
      if (r === id) m.next![oc] = to;
      else if (isObj(r) && r.node === id) r.node = to;
      else if (isObj(r) && r.repeat === id) r.repeat = to;
    }
    if (m.branch === id) m.branch = to;
    if (m.fork === id) m.fork = to;
    if (m.join === id) m.join = to;
    for (const a of Array.isArray(m.arms) ? m.arms : []) if (a.node === id) a.node = to;
  }
  if (loop) for (const s of Object.values(nodeAt(def, loop)?.slots ?? {})) if (isObj(s?.feedback) && has(s.feedback, id)) rekey(s.feedback, id, to);
  const np = join(loop, to);
  const renamed = (nodes: NLayout["nodes"]) => Object.fromEntries(Object.entries(nodes ?? {}).map(([k, v]) => [rePath(k, path, np), v]));
  const focus = layout.focus && { ...layout.focus, nodes: renamed(layout.focus.nodes),
    open: layout.focus.open?.map((k) => rePath(k, path, np)), calls: layout.focus.calls?.map((k) => rePath(k, path, np)) };
  return { def, path: np, layout: { ...layout, nodes: renamed(layout.nodes), focus } };
}
/** Rename a data id in its record and in every port, slot, feedback, publication and case that names it. */
function renameData(def0: WDef, layout: NLayout, key: string, to: string): { def: WDef; layout: NLayout; key: string } | { error: string } {
  const id = leaf(key), scope = parentOf(key);
  if (to === id) return { def: def0, layout, key };
  if (!ID.test(to)) return { error: `${to || "An empty name"} is not an id: a letter, then letters, digits and _ (at most 64)` };
  if (dataIds(def0).has(to)) return { error: `Another data node is already named ${to}` };
  const def = clone(def0);
  const data = scopeAt(def, scope).data;
  if (!has(data, id)) return { error: `No data node ${key}` };
  rekey(data, id, to);
  eachData(def, (x, _r, set) => { if (x === id) set(to); });
  const dl = { ...(layout.data ?? {}) };
  if (has(dl, id)) { dl[to] = dl[id]; delete dl[id]; }
  const focus = layout.focus && clone(layout.focus);
  if (focus?.data && has(focus.data, id)) { focus.data[to] = focus.data[id]; delete focus.data[id]; }
  if (focus?.shown) focus.shown = focus.shown.map((k) => k === id ? to : k);
  return { def, key: join(scope, to), layout: { ...layout, data: dl, focus } };
}
/** Bind an input port (or a Loop slot's initial value) to a data node; refused when the declared types differ or the
    data node belongs to a Loop the consumer is outside of. */
function connect(def0: WDef, reg: NRegistry, id: string, path: string, port: string): Res {
  const def = clone(def0);
  const n = nodeAt(def, path), d = dataIndex(def).get(id);
  if (!n || !d) return { error: `No ${n ? `data node ${id}` : `node ${path}`}` };
  const slot = port.startsWith("slots.") ? port.slice(6) : null;
  if (!inside(d.scope, slot ? parentOf(path) : parentOf(path))) return { error: `Refused: ${id} belongs to the Loop ${d.scope}, and ${path} is outside it — publish it as a Loop result instead` };
  if (slot != null) {
    const s = n.slots?.[slot];
    if (!s) return { error: `${path} has no slot ${slot}` };
    const cur = typeof s.current === "string" ? dataIndex(def).get(s.current) : undefined;
    if (cur && cur.rec.type !== d.rec.type) return { error: `Refused: the slot ${slot} carries ${cur.rec.type} (${cur.id}); ${id} is ${d.rec.type}` };
    s.initial = id;
    return { def };
  }
  const p = portsOf(n, reg).ins.find((x) => x.name === port);
  if (!p && n.kind !== "join") return { error: `Refused: ${path} has no input port ${port}` };
  if (p?.type && p.type !== d.rec.type) return { error: `Refused: ${path}.${port} is ${p.type}; ${id} is ${d.rec.type}` };
  if (Object.values(isObj(n.out) ? n.out : {}).includes(id)) return { error: `Refused: ${id} is an output of ${path} itself — feed it back through a Loop slot` };
  n.in = { ...(isObj(n.in) ? n.in : {}), [port]: id };
  return { def };
}
function disconnect(def0: WDef, path: string, port: string): WDef {
  const def = clone(def0);
  const n = nodeAt(def, path);
  if (port.startsWith("slots.")) delete n?.slots?.[port.slice(6)]?.initial;
  else if (isObj(n?.in)) delete n.in[port];
  return def;
}
/** A new exit of a Loop: a publication row (to fill) and an outer destination (to choose). */
function addExit(loop: NNode, want?: string): string {
  const r = uid(new Set(reasonsOf(loop)), want || "exit");
  loop.publish = { ...(isObj(loop.publish) ? loop.publish : {}), [r]: {} };
  loop.next = { ...(isObj(loop.next) ? loop.next : {}), [r]: "" };
  return r;
}
/** Set where an outcome goes: `{node}`, `{repeat}` (a Loop body), `{exit: reason}` (a Loop body; "" makes a new exit),
    a Loop's outer destination, or a Fork arm's node. */
function setRoute(def0: WDef, path: string, outcome: string, kind: "node" | "repeat" | "exit" | "none", target: string): Res {
  const def = clone(def0);
  const n = nodeAt(def, path);
  if (!n) return { error: `No node ${path}` };
  const loop = parentOf(path) ? nodeAt(def, parentOf(path)) : undefined;
  if ((kind === "repeat" || kind === "exit") && (!loop || n.kind === "loop")) return { error: `Refused: only a node of a Loop body repeats or exits; ${path} is not inside a Loop` };
  if (kind === "node" && target === leaf(path)) return { error: `Refused: ${path} cannot route to itself` };
  if (outcome.startsWith("arm:")) {
    const a = (n.arms ?? []).find((x) => `arm:${x.id}` === outcome);
    if (a) a.node = kind === "node" ? target : "";
    return { def };
  }
  if (!isObj(n.next)) n.next = {};
  if (n.kind === "loop") n.next[outcome] = kind === "node" ? target : "";
  else if (kind === "none") { if (n.kind === "branch") n.next[outcome] = { node: "" }; else delete n.next[outcome]; }
  else if (kind === "exit") n.next[outcome] = { exit: target || addExit(loop!) };
  else n.next[outcome] = { [kind]: target };
  return { def };
}
/** What deleting a node (with its body and outputs) or a data record takes with it. */
interface Impact { nodes: string[]; data: string[]; consumers: DRef[]; feedback: DRef[]; results: DRef[]; routes: string[] }
function impactOf(def: WDef, target: string): Impact {
  const isData = target.startsWith("data:");
  const path = isData ? "" : target;
  const gone = (p: string) => !isData && (p === path || p.startsWith(`${path}/`));
  const nodes = entries(def).filter((e) => gone(e.path)).map((e) => e.path);
  const data = new Set<string>(isData ? [leaf(target.slice(5))] : []);
  eachData(def, (id, r) => { if (r.write && gone(r.node)) data.add(id); });
  for (const e of entries(def)) if (gone(e.path)) for (const k of Object.keys(e.node.data ?? {})) data.add(k);
  const im: Impact = { nodes, data: [...data], consumers: [], feedback: [], results: [], routes: [] };
  eachData(def, (id, r) => {
    if (!data.has(id) || gone(r.node)) return;
    if (r.what === "feedback") im.feedback.push({ ...r, what: id });
    else if (r.what === "publication" || r.what === "result" || r.what === "slot current" || r.what === "iteration") im.results.push({ ...r, what: `${r.what} ${id}` });
    else if (!r.write) im.consumers.push({ ...r, what: id });
    else if (isData) im.results.push({ ...r, what: `${r.what} ${id}` });
  });
  if (!isData) {
    const id = leaf(path), loop = parentOf(path);
    for (const e of entries(def)) {
      if (e.loop !== loop || gone(e.path)) continue;
      for (const [oc, r] of Object.entries(isObj(e.node.next) ? e.node.next : {})) if (routeOf(r).target === id && routeOf(r).kind !== "exit") im.routes.push(`${e.path}.${oc}`);
      for (const a of e.node.arms ?? []) if (a.node === id) im.routes.push(`${e.path} arm ${a.id}`);
      if (e.node.branch === id || e.node.fork === id || e.node.join === id) im.routes.push(`${e.path} (paired with ${id})`);
    }
    const s = loop ? nodeAt(def, loop) : undefined;
    if ((loop ? s?.entry : def.entry) === id) im.routes.push(loop ? `${loop} entry` : "workflow entry");
    for (const [name, slot] of Object.entries(s?.slots ?? {})) if (has(slot?.feedback, id) && !im.feedback.some((f) => f.node === loop && f.port === `slots.${name}.feedback.${id}`)) im.feedback.push({ node: loop, port: `slots.${name}.feedback.${id}`, what: slot.feedback![id], write: false });
  }
  return im;
}
function remove(def0: WDef, target: string): WDef {
  const def = clone(def0);
  const im = impactOf(def, target);
  const data = new Set(im.data);
  const drop: (() => void)[] = [];
  eachData(def, (id, _r, set) => { if (data.has(id)) drop.push(() => set(undefined)); });
  drop.forEach((f) => f());
  for (const d of dataList(def)) if (data.has(d.id)) delete scopeAt(def, d.scope).data[d.id];
  if (target.startsWith("data:")) return def;
  const id = leaf(target), loop = parentOf(target);
  const scope = scopeAt(def, loop);
  delete scope.nodes[id];
  if (scope.entry === id) scope.entry = "";
  for (const m of Object.values(scope.nodes)) {
    for (const [oc, r] of Object.entries(isObj(m.next) ? m.next : {})) {
      const x = routeOf(r);
      if (x.target !== id || x.kind === "exit") continue;
      if (m.kind === "loop") m.next![oc] = ""; else if (m.kind === "branch") m.next![oc] = { node: "" }; else delete m.next![oc];
    }
    for (const a of Array.isArray(m.arms) ? m.arms : []) if (a.node === id) a.node = "";
    if (m.branch === id) m.branch = "";
    if (m.fork === id) m.fork = "";
    if (m.join === id) m.join = "";
  }
  if (loop) for (const s of Object.values(nodeAt(def, loop)?.slots ?? {})) if (isObj(s?.feedback)) delete s.feedback[id];
  return def;
}
/** Group top-level nodes into a new Loop: the first one is its entry, the data they produce moves into the body, a
    route that leaves becomes an exit, and a body value read outside becomes a result every exit publishes. */
function group(def0: WDef, layout: NLayout, reg: NRegistry, paths: string[]): { def: WDef; layout: NLayout; sel: string } | { error: string } {
  const ids = paths.filter((p) => !p.includes("/")).filter((p) => has(def0.nodes, p));
  if (ids.length === 0 || ids.length !== paths.length) return { error: "Group into Loop takes top-level nodes: select (or mark) the nodes of the body first" };
  if (ids.some((id) => def0.nodes[id].kind === "end")) return { error: "Refused: an End closes the workflow and cannot be inside a Loop" };
  const def = clone(def0);
  const body = new Set(ids);
  const lid = uid(nodeIds(def), "loop");
  const taken = dataIds(def);
  const data: Record<string, DataRec> = {};
  const moved = new Set<string>();
  eachData(def, (id, r) => { if (r.write && body.has(r.node.split("/")[0]) && !r.node.includes("/") && has(def.data, id)) moved.add(id); });
  for (const id of Object.keys(def.data)) if (moved.has(id)) { data[id] = def.data[id]; delete def.data[id]; }
  const iteration = uid(taken, "iteration");
  data[iteration] = { type: typeFor(reg, "Iteration", isCount) };
  const loop: NNode = { kind: "loop", entry: ids[0], maxIterations: 1, iteration, slots: {}, data, nodes: {}, publish: {}, out: {}, next: {} };
  // a body value read outside the body becomes a result port
  const results: Record<string, string> = {};
  eachData(def, (id, r, set) => {
    if (r.write || !moved.has(id) || body.has(r.node.split("/")[0])) return;
    if (!results[id]) { results[id] = uid(taken, `${id}_out`); def.data[results[id]] = { type: data[id].type }; loop.out![id] = results[id]; }
    set(results[id]);
  });
  const reason = uid(taken, REASON);
  def.data[reason] = { type: typeFor(reg, "ExitReason", isString) };
  loop.out![REASON] = reason;
  const order = Object.keys(def.nodes);
  for (const id of order) {
    const n = def.nodes[id];
    if (body.has(id)) {
      for (const [oc, r] of Object.entries(isObj(n.next) ? n.next : {})) {
        const x = routeOf(r);
        if (x.kind !== "node" || body.has(x.target)) continue;
        const known = Object.keys(loop.next!).find((k) => loop.next![k] === x.target);
        const why = known ?? uid(new Set(Object.keys(loop.next!)), `to_${x.target}`);
        loop.next![why] = x.target;
        n.next![oc] = { exit: why };
      }
      loop.nodes![id] = n;
    } else {
      for (const [oc, r] of Object.entries(isObj(n.next) ? n.next : {})) {
        const x = routeOf(r);
        if (x.kind === "node" && body.has(x.target)) n.next![oc] = typeof r === "string" ? lid : { node: lid };
      }
      for (const a of Array.isArray(n.arms) ? n.arms : []) if (body.has(a.node)) a.node = lid;
    }
  }
  loop.next![BUDGET] = Object.values(loop.next!).find((x) => typeof x === "string" && x) ?? "";
  for (const r of Object.keys(loop.next!)) loop.publish![r] = Object.fromEntries(Object.keys(results).map((id) => [id, id]));
  def.nodes = Object.fromEntries(order.flatMap((id): [string, NNode][] => (id === ids[0] ? [[lid, loop]] : body.has(id) ? [] : [[id, def.nodes[id]]])));
  if (body.has(def.entry) || !def.entry) def.entry = lid;
  const nodes = Object.fromEntries(Object.entries(layout.nodes ?? {}).map(([k, v]) => [body.has(k.split("/")[0]) ? `${lid}/${k}` : k, v]));
  return { def, layout: { ...layout, nodes }, sel: lid };
}

// --------------------------------------------------------------------------- geometry (derived; layout stores overrides)
const NW = 190, DW = 156, DH = 38, ROW = 16, HEAD = 40, GAP = 76, PADL = 92, PADR = 112, PADT = 46;
type Mode = "focus" | "combined" | "data" | "control";
const MODES: Record<Mode, string> = { focus: "Main flow", combined: "Combined", data: "Data", control: "Control" };
const modeOf = (l: NLayout): Mode => (l.view?.mode === "focus" || l.view?.mode === "data" || l.view?.mode === "control" ? l.view.mode : "combined");
interface Box { x: number; y: number; w: number; h: number }
type Size = Pick<Box, "w" | "h">;
const dimension = (n: number | undefined, fallback: number) => Number.isFinite(n) ? Math.min(8192, Math.round(n!)) : fallback;
function resizeLayout(layout: NLayout, geo: Geo, key: string, size?: Size): NLayout {
  const data = key.startsWith("data:"), path = data ? key.slice(5) : key;
  const box = data ? geo.dat[path] : geo.op[path];
  if (!box) return layout;
  const layer = geo.fold.on ? layout.focus ?? {} : layout;
  const field = data ? "data" : "nodes", id = data ? leaf(path) : path;
  const pos: NonNullable<NLayout["nodes"]>[string] = { ...layer[field]?.[id], x: box.x, y: box.y };
  const open = !data && geo.ents.some((e) => e.path === path && e.node.kind === "loop") && !geo.fold.shut.has(path);
  const w = open ? "openW" : "w", h = open ? "openH" : "h";
  if (size) {
    pos[w] = Math.max(data ? 112 : 140, dimension(size.w, box.w));
    pos[h] = Math.max(data ? DH : HEAD + 8, dimension(size.h, box.h));
  } else { delete pos[w]; delete pos[h]; }
  const positions = { ...layer[field], [id]: pos };
  return geo.fold.on ? { ...layout, focus: { ...layout.focus, [field]: positions } } : { ...layout, [field]: positions };
}
/** What the Focus view folds: Loops drawn as one node (`shut`), nodes drawn without their data ports (`compact`), the
    data each node reads or writes (`touch`), and the data nodes shown. Empty outside Focus. */
interface Fold { on: boolean; shut: Set<string>; compact: Set<string>; touch: Map<string, Set<string>>; shown: Set<string>; hidden: { nodes: number; data: number } }
/** Main flow (layout only): a node is drawn when every Loop around it is open, a data node when it is shown and every
    Loop around it (its own scope included) is open. */
const nodeOpenIn = (f: FocusLayout, path: string) => loopsAbove(path).every((l) => (f.open ?? []).includes(l));
const dataOpenIn = (f: FocusLayout, key: string) => (f.shown ?? []).includes(leaf(key)) && nodeOpenIn(f, key);
/** What Main flow shows to reveal a node or a data node: the Loops around it opened (and the data node shown). */
function revealIn(f: FocusLayout, key: string, data: boolean): FocusLayout {
  const open = [...new Set([...(f.open ?? []), ...loopsAbove(key)])];
  return data ? { ...f, open, shown: [...new Set([...(f.shown ?? []), leaf(key)])] } : { ...f, open };
}
interface Geo {
  left: number; top: number;
  ents: Ent[]; data: DataEnt[]; edges: Edge[]; ports: Record<string, Ports>; op: Record<string, Box>; dat: Record<string, Box>;
  producer: Map<string, DRef>; folded: Map<string, DRef>; fold: Fold; width: number; height: number;
}
/** The Loops a node path or a data key is inside, outermost first. */
const loopsAbove = (path: string) => {
  const seg = path.split("/"), out: string[] = [];
  for (let i = 1; i < seg.length; i++) out.push(seg.slice(0, i).join("/"));
  return out;
};
/** The data ids each node reads or writes. */
function touchOf(def: WDef): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>();
  eachData(def, (id, r) => { if (!out.has(r.node)) out.set(r.node, new Set()); out.get(r.node)!.add(id); });
  return out;
}
const fieldsOf = (reg: NRegistry, type: string) => {
  let t: T = has(reg.types, type) ? reg.types[type] : {};
  for (let i = 0; i < 10 && t.ref; i++) t = has(reg.types, t.ref) ? reg.types[t.ref] : {};
  return t.fields ?? [];
};
function geometry(def: WDef, reg: NRegistry, layout: NLayout, mode: Mode, values = false): Geo {
  const all = entries(def), data = dataList(def);
  const producer = new Map<string, DRef>();
  eachData(def, (id, r) => { if (r.write && !producer.has(id)) producer.set(id, r); });
  // Focus: a Loop is one node until it is opened, and a data node is hidden until it is shown; a node whose data are
  // all hidden is drawn without its data ports. Positions are the Focus view's own.
  const on = mode === "focus", f = on ? layout.focus ?? {} : {};
  const open = new Set(f.open ?? []), shownIds = new Set(f.shown ?? []);
  const shutAbove = (path: string) => on && loopsAbove(path).some((l) => !open.has(l));
  const ents = all.filter((e) => !shutAbove(e.path));
  const visible = new Set(ents.map((e) => e.path));
  const edges = edgesOf(def).filter((x) => visible.has(x.from) && (!x.to || visible.has(x.to)));
  // a node's data toggle offers only what it can show: not the values inside a Loop that is folded
  const reach = new Set(data.filter((d) => !shutAbove(d.key)).map((d) => d.id));
  const touch = new Map(on ? [...touchOf(def)].map(([k, v]) => [k, new Set([...v].filter((id) => reach.has(id)))] as const).filter(([, v]) => v.size) : []);
  const shown = new Set(on ? data.filter((d) => shownIds.has(d.id) && reach.has(d.id)).map((d) => d.id) : []);
  const shut = new Set(on ? ents.filter((e) => e.node.kind === "loop" && !open.has(e.path)).map((e) => e.path) : []);
  const compact = new Set(on ? ents.filter((e) => ![...(touch.get(e.path) ?? [])].some((id) => shown.has(id))).map((e) => e.path) : []);
  const fold: Fold = { on, shut, compact, touch, shown, hidden: { nodes: all.length - ents.length, data: on ? data.length - shown.size : 0 } };
  const ports: Record<string, Ports> = Object.fromEntries(ents.map((e) => [e.path, portsOf(e.node, reg)]));
  const posN = (on ? f.nodes : layout.nodes) ?? {};
  const posD = (id: string) => (on ? f.data?.[id] : layout.data?.[id]);
  // the compact (Control) view folds a produced value into its producer unless the author expanded it
  const folded = new Map<string, DRef>();
  if (mode === "control") for (const d of data) { const p = producer.get(d.id); if (p && (p.what === "output" || p.what === "result") && layout.data?.[d.id]?.folded !== false) folded.set(d.id, p); }
  const gone = (d: DataEnt) => folded.has(d.id) || (on && !shown.has(d.id));
  const dw = (d: DataEnt) => Math.max(112, dimension(posD(d.id)?.w, DW));
  const dh = (d: DataEnt) => Math.max(dimension(posD(d.id)?.h, 0), DH + (values ? 14 : 0) + (layout.data?.[d.id]?.folded === false ? fieldsOf(reg, d.rec.type).length * 14 : 0) + (layout.data?.[d.id]?.pinned ?? []).length * 14);
  const inner = (e: { path: string; node: NNode }) => (e.node.kind !== "workflowAgent" ? 0 : 1 + (callExpanded(layout, e.path) ? callChildNodes(e.node, reg.source)?.length ?? 0 : 0));
  const rowsOf = Object.fromEntries(ents.map((e) => [e.path, inner(e)]));
  const nh = (p: string) => HEAD + ROW * portRows(fold, ports, p) + 8 + ROW * (on ? focusRows(fold, p, nodeAt(def, p)?.kind === "loop") : [...folded.values()].filter((r) => r.node === p).length) + ROW * (rowsOf[p] ?? 0);
  const autoOp: Record<string, Box> = {}, autoDat: Record<string, { x: number; y: number }> = {};
  const made = (path: string, whats: string[]) => data.filter((d) => !gone(d) && producer.get(d.id)?.node === path && whats.includes(producer.get(d.id)!.what));
  const stack = (ds: DataEnt[], x: number, y: number) => { for (const d of ds) { autoDat[d.id] = { x, y }; y += dh(d) + 10; } return y; };
  const lay = (scope: string, x0: number, y0: number): { w: number; h: number } => {
    const mine = ents.filter((e) => e.loop === scope);
    const next = new Map<string, string[]>();
    for (const x of edges) if (x.to && x.kind !== "repeat" && x.kind !== "exit" && x.kind !== "body" && parentOf(x.from) === scope) next.set(x.from, [...(next.get(x.from) ?? []), x.to]);
    const rank = new Map<string, number>(), open = new Set<string>();
    const visit = (p: string, r: number) => {
      if (open.has(p) || (rank.get(p) ?? -1) >= r) return;
      rank.set(p, r); open.add(p);
      for (const q of next.get(p) ?? []) visit(q, r + 1);
      open.delete(p);
    };
    const entry = join(scope, (scope ? nodeAt(def, scope)?.entry : def.entry) ?? "");
    for (const p of [entry, ...mine.map((e) => e.path)]) if (mine.some((e) => e.path === p) && !rank.has(p)) visit(p, 0);
    let x = x0, bottom = y0;
    for (let c = 0; c <= Math.max(-1, ...rank.values()); c++) {
      let y = y0, w = NW;
      for (const e of mine.filter((m) => rank.get(m.path) === c)) {
        let b: Box;
        if (e.node.kind === "loop" && !shut.has(e.path)) {
          const own = made(e.path, ["slot current", "iteration"]).concat(data.filter((d) => d.scope === e.path && !producer.has(d.id) && !gone(d)));
          let offset = 0;
          for (const d of own) { autoDat[d.id] = { x: x + PADL + offset, y: y + PADT }; offset += dw(d) + 14; }
          const top = y + PADT + (own.length ? Math.max(...own.map(dh)) + 44 : 30);
          const inner = lay(e.path, x + PADL, top);
          b = { x, y, w: Math.max(dimension(posN[e.path]?.openW, 0), Math.max(inner.w, offset - 14, 200) + PADL + PADR), h: Math.max(dimension(posN[e.path]?.openH, 0), top - y + inner.h + 16, nh(e.path) + 20) };
        } else b = { x, y, w: Math.max(140, dimension(posN[e.path]?.w, NW)), h: Math.max(nh(e.path), dimension(posN[e.path]?.h, 0)) };
        autoOp[e.path] = b;
        const outputs = made(e.path, ["output", "result"]);
        y = stack(outputs, b.x + 24, b.y + b.h + 14) + 26;
        w = Math.max(w, b.w, ...outputs.map((d) => dw(d) + 24));
      }
      bottom = Math.max(bottom, y);
      x += w + GAP;
    }
    return { w: Math.max(0, x - GAP - x0), h: bottom - y0 - 26 };
  };
  const orphans = data.filter((d) => d.scope === "" && !producer.has(d.id) && !gone(d));
  stack(orphans, 20, 24);
  lay("", orphans.length ? 20 + Math.max(...orphans.map(dw)) + GAP : 20, 24);
  const op: Record<string, Box> = {}, dat: Record<string, Box> = {};
  for (const d of data) {
    if (gone(d)) continue;
    const l = posD(d.id), a = autoDat[d.id] ?? { x: 20, y: 24 };
    dat[d.key] = { x: typeof l?.x === "number" ? l.x : a.x, y: typeof l?.y === "number" ? l.y : a.y, w: dw(d), h: dh(d) };
  }
  const placed = (p: string, b: Box) => ({ ...b, x: posN[p]?.x ?? b.x, y: posN[p]?.y ?? b.y });
  for (const e of ents) if (e.node.kind !== "loop" || shut.has(e.path)) op[e.path] = placed(e.path, autoOp[e.path]);
  // a Loop is drawn around its body: deepest first
  for (const e of ents.filter((x) => x.node.kind === "loop" && !shut.has(x.path)).sort((a, b) => b.path.length - a.path.length)) {
    const kids = [...ents.filter((x) => x.loop === e.path).map((x) => op[x.path]), ...data.filter((d) => d.scope === e.path && dat[d.key]).map((d) => dat[d.key])].filter(Boolean);
    const a = autoOp[e.path] ?? { x: 20, y: 24, w: 320, h: 150 };
    if (kids.length === 0) { op[e.path] = placed(e.path, a); continue; }
    const x1 = Math.min(...kids.map((k) => k.x)), y1 = Math.min(...kids.map((k) => k.y));
    const x2 = Math.max(...kids.map((k) => k.x + k.w)), y2 = Math.max(...kids.map((k) => k.y + k.h));
    op[e.path] = { x: x1 - PADL, y: y1 - PADT, w: Math.max(dimension(posN[e.path]?.openW, 0), x2 - x1 + PADL + PADR), h: Math.max(dimension(posN[e.path]?.openH, 0), y2 - y1 + PADT + 16, nh(e.path) + 20) };
  }
  const boxes = [...Object.values(op), ...Object.values(dat)];
  // Saved positions can extend above or left of zero. Move the viewport, not the layout.
  // the margin keeps the outline of a selected and marked card in view at the smallest zoom (RING_GAP.room)
  const left = Math.min(0, ...boxes.map(b => b.x - RING_GAP.room)), top = Math.min(0, ...boxes.map(b => b.y - RING_GAP.room));
  return { ents, data, edges, ports, op, dat, producer, folded, fold, left, top,
    width: Math.max(320, ...boxes.map(b => b.x + b.w)) + 60 - left,
    height: Math.max(200, ...boxes.map(b => b.y + b.h)) + 50 - top };
}
/** "View data flow only" (a temporary view; never stored): one node or data node and what is directly connected to it
    through data, in columns of their own. A node: the producers of what it reads, its inputs, itself, its outputs and
    their consumers. A data node: its producers, itself, its consumers. No control route is drawn and no Loop is
    opened: Main flow's folding and every stored position are ignored and kept as they are. */
interface Iso { key: string; found: boolean; ins: string[]; outs: string[]; producers: string[]; consumers: string[]; flow: (node: string, id: string, write: boolean) => boolean }
function isolatedGeometry(def: WDef, reg: NRegistry, layout: NLayout, key: string, values = false): { geo: Geo; iso: Iso } {
  const full = geometry(def, reg, layout, "combined", values);
  const isData = key.startsWith("data:"), target = isData ? key.slice(5) : key;
  const byId = new Map(full.data.map((d) => [d.id, d]));
  const refs: (DRef & { id: string })[] = [];
  eachData(def, (id, r) => refs.push({ ...r, id }));
  const uniq = (xs: string[]) => [...new Set(xs)];
  const focusData = isData ? full.data.find((d) => d.key === target) : undefined;
  const focusEnt = isData ? undefined : full.ents.find((e) => e.path === target);
  let ins: string[] = [], outs: string[] = [], producers: string[] = [], consumers: string[] = [];
  let flow: Iso["flow"] = () => false;
  if (focusData) {
    const mine = refs.filter((r) => r.id === focusData.id);
    producers = uniq(mine.filter((r) => r.write).map((r) => r.node));
    consumers = uniq(mine.filter((r) => !r.write).map((r) => r.node));
    flow = (_n, id) => id === focusData.id;
  } else if (focusEnt) {
    const mine = refs.filter((r) => r.node === target && byId.has(r.id));
    ins = uniq(mine.filter((r) => !r.write).map((r) => r.id));
    outs = uniq(mine.filter((r) => r.write).map((r) => r.id));
    producers = uniq(refs.filter((r) => r.write && r.node !== target && ins.includes(r.id)).map((r) => r.node));
    consumers = uniq(refs.filter((r) => !r.write && r.node !== target && outs.includes(r.id)).map((r) => r.node));
    const from = new Set(producers), to = new Set(consumers);
    flow = (n, id, write) => n === target || (write ? from.has(n) && ins.includes(id) : to.has(n) && outs.includes(id));
  }
  const loops = new Set(full.ents.filter((e) => e.node.kind === "loop").map((e) => e.path));
  const nodeBox = (p: string): Size => {
    if (!loops.has(p)) return { w: full.op[p].w, h: full.op[p].h };
    const ps = full.ports[p];
    return { w: NW, h: HEAD + ROW * Math.max(ps.ins.length, ps.outs.length + ps.outcomes.length, 1) + 8 };
  };
  const keyOf = (id: string) => byId.get(id)!.key;
  // every role is counted and connected; a node or a data node that has two (a Loop's body node both feeds back what
  // the Loop reads and reads the slot it writes, a value read and written) is drawn once, in the first column
  const later = (xs: string[], before: string[]) => xs.filter((x) => !before.includes(x));
  const columns: { kind: "op" | "data"; items: string[] }[] = focusData
    ? [{ kind: "op", items: producers }, { kind: "data", items: [focusData.key] }, { kind: "op", items: later(consumers, producers) }]
    : focusEnt ? [{ kind: "op", items: producers }, { kind: "data", items: ins.map(keyOf) }, { kind: "op", items: [target] }, { kind: "data", items: later(outs, ins).map(keyOf) },
      { kind: "op", items: later(consumers, producers) }] : [];
  const sizeOf = (kind: "op" | "data", k: string): Size => (kind === "op" ? nodeBox(k) : { w: full.dat[k].w, h: full.dat[k].h });
  const shown = columns.filter((c) => c.items.length);
  const heights = shown.map((c) => c.items.reduce((h, k) => h + sizeOf(c.kind, k).h, 0) + 24 * Math.max(0, c.items.length - 1));
  const tall = Math.max(0, ...heights);
  const op: Record<string, Box> = {}, dat: Record<string, Box> = {};
  let x = 40;
  shown.forEach((c, i) => {
    let y = 40 + (tall - heights[i]) / 2;
    const w = Math.max(...c.items.map((k) => sizeOf(c.kind, k).w));
    for (const k of c.items) {
      const s = sizeOf(c.kind, k);
      (c.kind === "op" ? op : dat)[k] = { x: x + (w - s.w) / 2, y, w: s.w, h: s.h };
      y += s.h + 24;
    }
    x += w + GAP + 34;
  });
  const ents = full.ents.filter((e) => op[e.path]), data = full.data.filter((d) => dat[d.key]);
  const fold: Fold = { on: false, shut: new Set(ents.filter((e) => loops.has(e.path)).map((e) => e.path)), compact: new Set(), touch: new Map(), shown: new Set(), hidden: { nodes: 0, data: 0 } };
  const boxes = [...Object.values(op), ...Object.values(dat)];
  const geo: Geo = { ents, data, edges: [], ports: Object.fromEntries(ents.map((e) => [e.path, full.ports[e.path]])), op, dat, producer: full.producer, folded: new Map(), fold, left: 0, top: 0,
    width: Math.max(320, ...boxes.map((b) => b.x + b.w)) + 60, height: Math.max(200, ...boxes.map((b) => b.y + b.h)) + 50 };
  return { geo, iso: { key, found: !!(focusData || focusEnt), ins, outs, producers, consumers, flow } };
}
/** Screen pixels from a card to the centre of its selection outline and of a mark's outline around a selection, and
    the diagram units the outermost outline (7px and half its 2px line) needs at the smallest zoom: 8 / 0.3 ≈ 27. */
const RING_GAP = { selected: 3.5, around: 7, room: 28 };
function diagramPoint(e: { clientX: number; clientY: number }, svg: SVGSVGElement | null, zoom: number) {
  const r = svg?.getBoundingClientRect(), origin = svg?.viewBox.baseVal;
  return { x: (e.clientX - (r?.left ?? 0)) / zoom + (origin?.x ?? 0),
    y: (e.clientY - (r?.top ?? 0)) / zoom + (origin?.y ?? 0) };
}
/** The port rows of a node: in Focus, a node without a data node shown has only its outcomes. */
const portRows = (fold: Fold, ports: Record<string, Ports>, p: string) =>
  fold.compact.has(p) ? Math.max(ports[p].outcomes.length, 1) : Math.max(ports[p].ins.length, ports[p].outs.length + ports[p].outcomes.length, 1);
/** The Focus rows under the ports: a Loop's open / fold toggle, and the toggle of the node's data. */
const focusRows = (fold: Fold, p: string, loop: boolean) => (loop ? 1 : 0) + (fold.touch.get(p)?.size ? 1 : 0);
/** Where a port's handle is: inputs on the left edge, outputs and then outcomes on the right edge. */
function portXY(g: Geo, path: string, dir: "in" | "out" | "outcome", name: string): { x: number; y: number } {
  const b = g.op[path], p = g.ports[path];
  const i = dir === "in" ? p.ins.findIndex((x) => x.name === name) : dir === "out" ? p.outs.findIndex((x) => x.name === name) : (g.fold.compact.has(path) ? 0 : p.outs.length) + p.outcomes.indexOf(name);
  return { x: dir === "in" ? b.x : b.x + b.w, y: b.y + HEAD + ROW * Math.max(i, 0) + 6 };
}

// --------------------------------------------------------------------------- the editor (working copy, history, drafts)
export interface DraftInfo { definition: WDef; layout: NLayout | null; baseRevision: number | null; token: string; valid?: boolean; errors?: Problem[]; warnings?: Problem[] }
/** What was loaded: `stamp` changes with every load (the working copy starts again from it). */
/** `readOnly`: the host shows this revision read-only whatever it is (a pinned child revision opened in a tab): the
    draft is not loaded and nothing of the layout is stored; the text is the canvas's read-only notice. */
export interface Source { stamp: number; id: string; saved: NativeDef | null; layout: NLayout; draft: DraftInfo | null; head: number; readOnly?: string }
interface Snap { def: WDef; layout: NLayout }
interface Work extends Snap { stamp: number; past: Snap[]; future: Snap[]; token: string | null; draft: boolean; base: number; stored: string; storedLayout: string; stale: boolean }
interface Diag { state: "pending" | "ready" | "error"; errors: Problem[]; warnings: Problem[]; error?: string }
export interface Editor {
  id: string; stamp: number; def: WDef; layout: NLayout; saved: NativeDef | null; readOnly: string | null; draft: boolean; base: number; head: number;
  dirty: boolean; edited: boolean; stale: boolean; busy: boolean; canUndo: boolean; canRedo: boolean; diag: Diag; notice: Msg; marks: string[];
  commit: (def: WDef, layout?: NLayout) => void; run: (r: Res | { def: WDef; layout: NLayout; sel?: string } | { error: string }) => boolean;
  setLayout: (l: NLayout) => void; undo: () => void; redo: () => void; say: (m: Msg) => void; select: (k: string | null) => void; mark: (path: string) => void; clearMarks: () => void;
  /** Mark these nodes: in addition to the marks (`add`), or instead of them. */
  markMany: (paths: string[], add: boolean) => void;
  saveDraft: () => Promise<boolean>; publish: () => Promise<boolean>; discardDraft: () => Promise<void>; revert: () => void; reload: (revision?: number) => void;
  /** The stored draft this working copy saves into (null: none yet). */
  token: string | null;
  /** A change the server already saved as the draft `token` (a conversion): one step of the history, not unsaved. */
  absorb: (def: WDef, token: string) => void;
  /** Once every save already started (a pending layout save included) is done: the draft token then. */
  settle: () => Promise<string | null>;
}
const EMPTY: WDef = { schemaVersion: 3, id: "", registry: "", entry: "", data: {}, nodes: {} };
const start = (s: Source): Work => {
  // an older revision is opened as it was saved; the draft (if any) is the working copy of the latest one
  const d = s.draft && !s.readOnly && (!s.saved || s.saved.revision === s.head) ? s.draft : null;
  const def = clone(d ? d.definition : s.saved ?? EMPTY), layout = clone((d ? d.layout : s.layout) ?? {});
  return { stamp: s.stamp, def, layout, past: [], future: [], token: d?.token ?? null, draft: !!d, base: d ? d.baseRevision ?? 0 : s.saved?.revision ?? 0, stored: stable(def), storedLayout: stable(layout), stale: false };
};
/** What the server holds of a working copy as far as its editor knows: the draft token the next save names, and the
    graph and layout behind it, as sent (`def`, `layout`) and as the server answered them (`echo`, normalised). It is
    a ref, set as each save is answered: a save that starts right after another one (queued behind it, before React
    renders the answer) names the newer token. */
interface Stored { stamp: number; token: string | null; def: string; layout: string; echo: { def: string; layout: string } }
const storedOf = (w: Work): Stored => ({ stamp: w.stamp, token: w.token, def: w.stored, layout: w.storedLayout, echo: { def: w.stored, layout: w.storedLayout } });
/** The saves of one workflow from this tab, whichever editor makes them (a Designer opened again, a reload, Edit
    child): one after another, never two at once, and the draft tokens they produced (the newest first). A save
    refused because the draft moved on tells this tab's own newer save from a change made elsewhere by them. */
interface Saves { chain: Promise<unknown>; own: string[] }
const SAVES = new Map<string, Saves>();
const savesOf = (key: string): Saves => {
  let q = SAVES.get(key);
  if (!q) SAVES.set(key, (q = { chain: Promise.resolve(), own: [] }));
  return q;
};
/** Every save of workflow `id` asked for in this tab so far (by any editor of it, a closed one too) has been
    answered: a source read after it holds them. */
export async function savesSettled(capi: Pick<CanvasApi, "key">, id: string): Promise<void> {
  const q = SAVES.get(`${capi.key}|${id}`);
  if (q) for (let c = q.chain; ; c = q.chain) { await c; if (c === q.chain) break; }
}
const conflicted = (e: unknown) => e instanceof ApiError && e.code === "DRAFT_CONFLICT";
/** A save asked for by a working copy that was read again before its turn came: nothing of it is stored. */
const reloaded = () => new ApiError(409, "RELOADED", "the workflow was read again before this save's turn came: nothing was saved");
const CLASH = Symbol("clash");
/** The three-way merge of two layouts made from `base`: each key changed on one side only takes that side, objects
    changed on both are merged key by key, and a value changed differently on both is a clash (nothing is chosen). */
function merge3(base: unknown, ours: unknown, theirs: unknown): unknown {
  const eq = (a: unknown, b: unknown) => stable(a) === stable(b);
  if (eq(ours, theirs) || eq(theirs, base)) return ours;
  if (eq(ours, base)) return theirs;
  if (!isObj(ours) || !isObj(theirs) || (base !== undefined && !isObj(base))) return CLASH;
  const b = (base ?? {}) as Record<string, unknown>, out: Record<string, unknown> = {};
  for (const k of new Set([...Object.keys(b), ...Object.keys(ours), ...Object.keys(theirs)])) {
    const v = merge3(b[k], ours[k], theirs[k]);
    if (v === CLASH) return CLASH;
    if (v !== undefined) out[k] = v;
  }
  return out;
}
const mergeLayouts = (base: NLayout, ours: NLayout, theirs: NLayout): NLayout | null => {
  const v = merge3(base, ours, theirs);
  return v === CLASH ? null : v as NLayout;
};
export function useCanvasEditor(src: Source | null, o: { select: (k: string | null) => void; onMsg: (m: Msg) => void; reload: (revision?: number) => void; onChanged: () => void; onDeleted: () => void }): Editor | null {
  const [w0, setW] = useState<Work | null>(null);
  const [diag, setDiag] = useState<Diag & { key: string }>({ key: "", state: "pending", errors: [], warnings: [] });
  const [notice, say] = useState<Msg>(null);
  const [marks, setMarks] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const opts = useRef(o);
  opts.current = o;
  const srv = useRef<Stored | null>(null);
  /** The copy whose draft a Freeze stored and removed (its token names no draft any more: nothing more is saved from
      it), and the layout that Freeze stored: the layout changed since is carried into the copy read after it. */
  const frozen = useRef<{ stamp: number; layout: string } | null>(null);
  let w = w0;
  if (src && (!w || w.stamp !== src.stamp)) {
    const prev = w, f = frozen.current;
    w = start(src);
    if (prev && f && f.stamp === prev.stamp && stable(prev.layout) !== f.layout) w = { ...w, layout: clone(prev.layout) };
    frozen.current = null;
    setW(w);
    if (marks.length) setMarks([]);
    if (notice) say(null);
  }
  if (w && srv.current?.stamp !== w.stamp) srv.current = storedOf(w);
  const live = useRef<Work | null>(w);
  live.current = src ? w : null;
  const id = src?.id ?? "";
  const capi = useContext(CanvasApiContext);
  const wkey = `${capi.key}|${id}`;
  const key = useRef(wkey);
  key.current = wkey;
  // every store of this workflow waits for the one before it (the editor's own and those of an editor before it)
  const queue = useCallback(<T,>(k: string, f: () => Promise<T>): Promise<T> => {
    const q = savesOf(k);
    const job = q.chain.then(f);
    q.chain = job.catch(() => undefined);
    return job;
  }, []);
  /** A save was answered: what the server holds now (and, kept for the other editors of this workflow in this tab,
      that this token is this tab's own). */
  const stored = (c: Work, r: DraftInfo, def: string, layout: string) => {
    const q = savesOf(wkey);
    q.own = [r.token, ...q.own.filter((t) => t !== r.token)].slice(0, 32);
    if (srv.current?.stamp === c.stamp) srv.current = { stamp: c.stamp, token: r.token, def, layout, echo: { def: stable(r.definition), layout: stable(r.layout ?? {}) } };
  };
  /** What this copy's server state is, for a save of the working copy `c`: none when `c` was read again since
      (a queued save of an older copy never names a newer copy's token). */
  const storedFor = (c: Work): Stored => {
    const s = srv.current;
    if (!s || s.stamp !== c.stamp || frozen.current?.stamp === c.stamp) throw reloaded();
    return s;
  };
  /** After DRAFT_CONFLICT (the draft was saved since `s.token`): the newer token to save `layout` again with, when the
      stored draft still has the graph this copy last stored and either the layout it last stored (`layout` is sent
      as it is) or a layout this tab stored itself from another editor of this workflow (`layout` is merged into it,
      so this copy's change — a scroll, say — does not take back that editor's newer moves). `done`: the stored draft
      already has the graph and the layout. null: the graph or the layout was changed elsewhere, the two layouts
      changed the same value, or the draft is gone, and nothing is overwritten. */
  const rebase = async (s: Stored, def: string, layout: NLayout): Promise<{ now: DraftInfo; layout: NLayout; done: boolean } | null> => {
    if (!capi.draft || !s.token) return null;
    const now = await capi.draft(id, s.token).catch(() => null);
    if (!now) return null;
    const d = stable(now.definition), theirs = now.layout ?? {}, l = stable(theirs);
    const sameDef = d === def || (def === s.def && d === s.echo.def);
    if (sameDef && l === stable(layout)) return { now, layout, done: true };
    if (d !== s.def && d !== s.echo.def) return null;
    if (l === s.layout || l === s.echo.layout) return { now, layout, done: false };
    if (!savesOf(wkey).own.includes(now.token)) return null;
    const merged = mergeLayouts(JSON.parse(s.layout) as NLayout, layout, theirs);
    if (!merged) return null;
    return { now, layout: merged, done: sameDef && stable(merged) === l };
  };
  /** Store the working copy `c` as the draft from the token its copy knows; refused because the draft moved on, from
      the newer token when `rebase` allows it. The layout stored is answered (`c`'s, or merged with this tab's newer
      one). */
  const storeDraft = async (c: Work): Promise<{ r: DraftInfo; layout: NLayout }> => {
    const s = storedFor(c), def = stable(c.def);
    const body = (layout: NLayout) => ({ definition: c.def, layout, baseRevision: c.base });
    let r: DraftInfo, layout = c.layout;
    try {
      r = await capi.saveDraft(id, { ...body(layout), token: s.token });
    } catch (e) {
      const rb = conflicted(e) ? await rebase(s, def, c.layout) : null;
      if (!rb) throw e;
      layout = rb.layout;
      r = rb.done ? rb.now : await capi.saveDraft(id, { ...body(layout), token: rb.now.token });
    }
    stored(c, r, def, stable(layout));
    return { r, layout };
  };
  /** The working copy after `asked` was stored as `layout`: a layout merged on the server is taken in, on top of any
      change made meanwhile. */
  const took = (x: Work, asked: NLayout, layout: NLayout): NLayout =>
    same(asked, layout) ? x.layout : mergeLayouts(asked, x.layout, layout) ?? x.layout;
  const text = src && w ? stable(w.def) : "";
  const older = (!!src?.saved && src.saved.revision !== src.head) || !!src?.readOnly;
  const clean = !!src?.saved && !w?.draft && same(w?.def, src.saved);

  // diagnostics: the server validates the working copy (as the revision it would be published as)
  useEffect(() => {
    if (!text || !w) return;
    const ac = new AbortController();
    const t = window.setTimeout(() => {
      capi.validate({ ...w.def, revision: w.def.revision ?? w.base + 1 }, id)
        .then((r) => { if (!ac.signal.aborted) setDiag({ key: text, state: "ready", errors: r.errors ?? [], warnings: r.warnings ?? [] }); })
        .catch((e) => { if (!ac.signal.aborted) setDiag({ key: text, state: "error", errors: [], warnings: [], error: errText(e) }); });
    }, 200);
    return () => { ac.abort(); window.clearTimeout(t); };
  }, [text]);
  // the layout is stored as it is drawn: with the saved revision, or inside the draft when the graph is the stored draft
  const layoutText = w ? stable(w.layout) : "";
  const pendingLayout = useRef<(() => void) | null>(null);
  useEffect(() => () => pendingLayout.current?.(), []); // leaving the canvas still stores the last layout change
  useEffect(() => {
    pendingLayout.current = null;
    if (!w || older || w.stale || layoutText === w.storedLayout || !(clean || (w.draft && text === w.stored))) return;
    const save = () => {
      pendingLayout.current = null;
      void queue(wkey, async () => {
        // the working copy and what is stored when this save's turn comes (not when it was asked for)
        const c = live.current, s = srv.current;
        // (a copy frozen meanwhile: its draft is gone, and the copy read after the freeze stores this layout)
        if (!c || !s || c.stamp !== w.stamp || s.stamp !== c.stamp || c.stale || frozen.current?.stamp === c.stamp) return;
        const sent = stable(c.layout);
        // already stored (Save draft, or the save before this one, carried it)
        if (sent === s.layout) { setW((x) => (x && x.stamp === c.stamp ? { ...x, storedLayout: sent } : x)); return; }
        try {
          if (c.draft) {
            // the graph has unsaved changes: Save draft stores the layout with them
            if (stable(c.def) !== s.def) return;
            const { r, layout } = await storeDraft(c);
            setW((x) => (x && x.stamp === c.stamp ? { ...x, token: r.token, layout: took(x, c.layout, layout), storedLayout: stable(layout) } : x));
          } else {
            await capi.saveLayout(id, c.layout);
            if (srv.current?.stamp === c.stamp) srv.current = { ...srv.current, layout: sent };
            setW((x) => (x && x.stamp === c.stamp ? { ...x, storedLayout: sent } : x));
          }
        } catch (e) {
          const stale = conflicted(e);
          setW((x) => (x && x.stamp === c.stamp ? { ...x, storedLayout: sent, stale: x.stale || stale } : x));
          opts.current.onMsg({ text: `The layout was not saved — ${stale ? `the stored draft was changed elsewhere and is not overwritten; reload it to keep editing (${errText(e)})` : errText(e)}`, error: true });
        }
      });
    };
    pendingLayout.current = save;
    const t = window.setTimeout(save, 250);
    return () => window.clearTimeout(t);
  }, [layoutText, text, clean, older, w?.stale]);

  const ed = useMemo(() => {
    const change = (f: (x: Work) => Work) => setW((x) => (x ? f(x) : x));
    const commit = (def: WDef, layout?: NLayout) => change((x) => ({ ...x, def, layout: layout ?? x.layout, past: [...x.past.slice(-99), { def: x.def, layout: x.layout }], future: [] }));
    return {
      commit,
      run: (r: Res | { def: WDef; layout: NLayout; sel?: string } | { error: string }) => {
        if ("error" in r) { say({ text: r.error, error: true }); return false; }
        commit(r.def, "layout" in r ? r.layout : undefined);
        say("note" in r && r.note ? { text: r.note } : null);
        if (r.sel) opts.current.select(r.sel);
        return true;
      },
      setLayout: (layout: NLayout) => change((x) => ({ ...x, layout })),
      // the view (mode, pan, zoom) is not part of the history: an undo keeps where the author is looking
      undo: () => change((x) => { const s = x.past[x.past.length - 1]; return s ? { ...x, def: s.def, layout: { ...s.layout, view: x.layout.view }, past: x.past.slice(0, -1), future: [{ def: x.def, layout: x.layout }, ...x.future] } : x; }),
      redo: () => change((x) => { const s = x.future[0]; return s ? { ...x, def: s.def, layout: { ...s.layout, view: x.layout.view }, future: x.future.slice(1), past: [...x.past, { def: x.def, layout: x.layout }] } : x; }),
      mark: (path: string) => setMarks((m) => (m.includes(path) ? m.filter((p) => p !== path) : [...m, path])),
      clearMarks: () => setMarks((m) => (m.length ? [] : m)),
      markMany: (paths: string[], add: boolean) => setMarks((m) => [...new Set([...(add ? m : []), ...paths])]),
      settle: async () => {
        pendingLayout.current?.();
        const q = savesOf(key.current);
        for (let c = q.chain; ; c = q.chain) { await c; if (c === q.chain) break; }
        return srv.current?.token ?? null;
      },
      absorb: (def: WDef, token: string) => {
        const c = live.current;
        if (c) {
          const q = savesOf(key.current);
          q.own = [token, ...q.own.filter((t) => t !== token)].slice(0, 32);
          const d = stable(def), l = stable(c.layout);
          srv.current = { stamp: c.stamp, token, def: d, layout: l, echo: { def: d, layout: l } };
        }
        change((x) => ({ ...x, def, past: [...x.past.slice(-99), { def: x.def, layout: x.layout }], future: [], token, draft: true, stored: stable(def), storedLayout: stable(x.layout), stale: false }));
      },
    };
  }, []);
  const saveDraft = useCallback(async () => {
    const asked = live.current;
    if (!asked) return false;
    setBusy(true);
    try {
      // after the saves before it (a layout save moves the draft's generation), with the token they left, and the
      // working copy as it is then (a layout change made meanwhile is not dropped)
      // (read again before its turn: nothing is stored, storeDraft refuses the older copy)
      const [c, { r, layout }] = await queue(wkey, async () => {
        const c = live.current?.stamp === asked.stamp ? live.current : asked;
        return [c, await storeDraft(c)] as const;
      });
      setW((x) => (x && x.stamp === c.stamp ? { ...x, draft: true, token: r.token, base: r.baseRevision ?? 0, layout: took(x, c.layout, layout), stored: stable(c.def), storedLayout: stable(layout), stale: false } : x));
      const w = wordsOf(capi);
      say({ text: `Draft saved (${w.unpublished}${r.valid ? "" : `, ${(r.errors ?? []).length} diagnostics`}): it does not run until it is ${w.published} as a revision.` });
      opts.current.onChanged();
      return true;
    } catch (e) {
      if (conflicted(e)) setW((x) => (x && x.stamp === asked.stamp ? { ...x, stale: true } : x));
      say({ text: `The draft was not saved — ${errText(e)}`, error: true });
      return false;
    } finally { setBusy(false); }
  }, [capi, id]);
  const publish = useCallback(async () => {
    const c = live.current;
    if (!c) return false;
    setBusy(true);
    try {
      const r = await queue(wkey, async () => {
        // this copy's token (none: it has no draft, and a draft saved elsewhere meanwhile is refused)
        const s = storedFor(c), def = stable(c.def);
        // the draft this Freeze stored is this copy's (the freeze or the cleanup after it may still fail)
        const onDraft = (layout: NLayout) => (r: DraftInfo) => {
          stored(c, r, def, stable(layout));
          setW((x) => (x && x.stamp === c.stamp ? { ...x, draft: true, token: r.token, base: r.baseRevision ?? x.base, layout: took(x, c.layout, layout), stored: def, storedLayout: stable(layout), stale: false } : x));
        };
        const send = (token: string | null, layout: NLayout) => capi.publish(id, { definition: c.def, layout, baseRevision: c.base, token, onDraft: onDraft(layout) });
        let r: Awaited<ReturnType<typeof send>>;
        try {
          r = await send(c.draft ? s.token : null, c.layout);
        } catch (e) {
          const rb = conflicted(e) && c.draft ? await rebase(s, stable(c.def), c.layout) : null;
          if (!rb) throw e;
          r = await send(rb.now.token, rb.layout);
        }
        frozen.current = { stamp: c.stamp, layout: srv.current?.stamp === c.stamp ? srv.current.layout : stable(c.layout) };
        savesOf(wkey).own = []; // the draft is gone with them
        return r;
      });
      opts.current.onMsg({ text: r.created ? `${upper(wordsOf(capi).published)} as revision ${r.definition.revision}.` : "No change: the latest revision is the same." });
      opts.current.reload();
      opts.current.onChanged();
      return true;
    } catch (e) {
      const ps = e instanceof ApiError && Array.isArray(e.details?.problems) ? e.details.problems as Problem[] : null;
      if (ps) setDiag({ key: stable(c.def), state: "ready", errors: ps, warnings: [] });
      if (conflicted(e)) setW((x) => (x && x.stamp === c.stamp ? { ...x, stale: true } : x));
      say({ text: `Not ${wordsOf(capi).published} — ${errText(e)}${e instanceof ApiError && e.code === "STALE_REVISION" ? " (this copy is kept in the editor)" : ""}`, error: true });
      return false;
    } finally { setBusy(false); }
  }, [capi, id]);
  const discardDraft = useCallback(async () => {
    const never = !src?.saved;
    if (!(await confirmAction({ title: "Discard the draft?", message: never ? `Discard the unpublished draft ${id}? It was never published: nothing of it stays.` : `Discard the unpublished draft of ${id}? The saved revisions stay.`, confirmLabel: "Discard draft" }))) return;
    try {
      await queue(wkey, async () => {
        await capi.discardDraft(id);
        savesOf(wkey).own = [];
      });
      if (never) opts.current.onDeleted(); else { opts.current.reload(); opts.current.onChanged(); }
    } catch (e) {
      say({ text: `The draft was not discarded — ${errText(e)}`, error: true });
    }
  }, [capi, id, !src?.saved]);
  if (!src || !w) return null;
  const pending = diag.key !== text;
  return {
    id, stamp: w.stamp, def: w.def, layout: w.layout, saved: src.saved, draft: w.draft, base: w.base, head: src.head, stale: w.stale, busy, marks, notice, token: w.token,
    readOnly: src.readOnly ?? (older ? `Revision ${src.saved?.revision} is read-only: open revision ${src.head} to edit the graph.` : null),
    dirty: text !== w.stored, edited: w.draft || !src.saved || !same(w.def, src.saved),
    canUndo: w.past.length > 0, canRedo: w.future.length > 0,
    diag: pending ? { state: "pending", errors: diag.errors, warnings: diag.warnings } : diag,
    ...ed, say, select: o.select, saveDraft, publish, discardDraft, reload: o.reload,
    // back to what is stored: the loaded copy, or (saved since it was loaded) the stored draft read again
    revert: () => { if (srv.current?.token !== start(src).token) o.reload(); else { setW(start(src)); say(null); } },
  };
}

// --------------------------------------------------------------------------- iteration replay
interface RIn { data: string; state: string; version?: string; iteration?: number; value?: unknown; producer?: string | { input?: string; literal?: boolean; node?: string; port?: string } }
interface ROut { data: string; version?: string; iteration?: number; value?: unknown }
interface RNode { kind: string; state: string; outcome: string | null; opId: string | null; case?: string; arm?: string; inputs: Record<string, RIn>; outputs: Record<string, ROut> }
interface RRoute { seq: number; kind: string; from: string; outcome: string | null; route: { node?: string; repeat?: string; exit?: string } | null; iteration: number; ends: boolean }
export interface Replay {
  run: string; viewer: string; status: string; exitReason: string | null; revision: number; loop: string | null; iteration: number; iterations: number[];
  round: { start: { kind: string; at: string }; end: { kind: string; reason: string | null; repeat: string | null; deniedRepeat?: string; limit?: number } | null; complete: boolean } | null;
  nodes: Record<string, RNode>; routes: RRoute[]; data: Record<string, RIn>;
}
export interface ReplayState { run: string; def: WDef | null; replay: Replay | null; error: string | null }
/** Where a followed run is held (a host's debugger): the node, the phase, the Loop iteration and how it reads. */
export interface Pointer { node: string; phase: string; round?: number | null; label: string }
/** One iteration of a run, and the revision the run pinned (shown read-only): never another iteration's value.
    `live` is the followed run's state as the host last heard it: when it changes the same iteration is read again,
    and the replay shown stays until the newer one arrives. */
export function useReplay(run: string | null, iteration: number | null, viewer: string, loop: string | null = null, live = ""): ReplayState | null {
  const [def, setDef] = useState<{ run: string; def: WDef | null; error: string | null } | null>(null);
  const [rep, setRep] = useState<{ key: string; replay: Replay | null; error: string | null } | null>(null);
  const capi = useContext(CanvasApiContext);
  const key = run ? `${capi.key}|${run}|${iteration ?? ""}|${viewer}|${loop ?? ""}` : "";
  useEffect(() => {
    if (!run) return;
    let on = true;
    capi.runDefinition(run).then((r) => { if (on) setDef({ run, def: r.definition, error: null }); }).catch((e) => { if (on) setDef({ run, def: null, error: errText(e) }); });
    return () => { on = false; };
  }, [run]);
  useEffect(() => {
    if (!run) return;
    let on = true;
    capi.replay(run, { iteration, loop, viewer }).then((r) => { if (on) setRep({ key, replay: r, error: null }); }).catch((e) => { if (on) setRep({ key, replay: null, error: errText(e) }); });
    return () => { on = false; };
  }, [key, live]);
  if (!run) return null;
  const d = def?.run === run ? def : null, r = rep?.key === key ? rep : null;
  return { run, def: d?.def ?? null, replay: r?.replay ?? null, error: d?.error ?? r?.error ?? null };
}

// --------------------------------------------------------------------------- diagnostics
interface Where { node?: string; port?: string; outcome?: string; data?: string }
/** What a diagnostic is about: the node path, its port or outcome, or the data record. */
export function whereOf(p: Problem): Where {
  const seg = p.path.split(".");
  const path: string[] = [];
  let i = 0;
  while (seg[i] === "nodes" && seg[i + 1]) { path.push(seg[i + 1]); i += 2; }
  const data = seg[i] === "data" && seg[i + 1] ? join(path.join("/"), seg[i + 1]) : undefined;
  return {
    node: p.node ?? p.edge?.from ?? (path.length && !data ? path.join("/") : undefined), data,
    port: p.port ?? (seg[i] === "in" && seg[i + 1] ? seg[i + 1] : seg[i] === "slots" && seg[i + 1] ? `slots.${seg[i + 1]}` : undefined),
    outcome: p.edge?.outcome ?? (seg[i] === "next" && seg[i + 1] ? seg[i + 1] : undefined),
  };
}

// --------------------------------------------------------------------------- the sheet (SVG)
type WireFrom = { data: string } | { node: string; outcome: string };
interface WireTo { node: string; port?: string; dir?: string }
type Act = { type: "move" | "resize"; key: string; x0: number; y0: number; dx: number; dy: number } | { type: "wire"; from: WireFrom; x1: number; y1: number; x: number; y: number }
  | { type: "box"; x0: number; y0: number; x: number; y: number; add: boolean };
const boxOf = (a: { x0: number; y0: number; x: number; y: number }): Box => ({ x: Math.min(a.x0, a.x), y: Math.min(a.y0, a.y), w: Math.abs(a.x - a.x0), h: Math.abs(a.y - a.y0) });
/** Upper bounds of a character's width (px) in a node's 11px subtitle and its run-state badge (✓, → are wide). */
const META_CH = 5.6, BADGE_CH = 6.2;
const STATE: Record<string, string> = { ran: "✓ ran", failed: "✗ failed", later: "◌ later", skipped: "⊘ skipped", pending: "◌ pending", unreached: "· not reached" };
// Stop outside the port (radius 6 plus clearance). Keep the last segment straight so even a
// steep curve meets the back of the arrowhead instead of cutting across its side.
const curve = (x1: number, y1: number, s1: number, x2: number, y2: number, s2: number) => {
  const tip = x2 + s2 * 9, base = tip + s2 * 16;
  const k = Math.max(16, Math.min(90, Math.abs(base - x1) / 2));
  return `M${x1},${y1} C${x1 + s1 * k},${y1} ${base + s2 * k},${y2} ${base},${y2} L${tip},${y2}`;
};
const slotOf = (port: string) => (port.startsWith("slots.") ? port.slice(6).split(".")[0] : null);
/** The last rows of a call node: a toggle, and (expanded) the nodes of its pinned child; its ports stay on the boundary. */
/** A handler or role as people read it: its registry title, the host's name for it, else the name when it is readable
    (a machine id such as `agent.rv_…` stays in Technical details). */
function nameOf(reg: NRegistry | undefined, api: CanvasApi, name: string | null | undefined): string | undefined {
  if (!name) return undefined;
  const t = reg?.handlers.find((x) => x.name === name)?.title;
  return t && !isMachineId(t) ? t : handlerName(name, api);
}
function CallInner({ n, path, w, y, expanded, source, onToggle }: { n: NNode; path: string; w: number; y: number; expanded: boolean; source?: string; onToggle?: (path: string) => void }) {
  const capi = useContext(CanvasApiContext);
  const kids = expanded ? callChildNodes(n, source) : undefined;
  return (
    <g transform={`translate(8,${y})`} data-testid="ncv-call-inner" data-node={path} data-expanded={expanded ? "true" : "false"}>
      <g className="ncv-folded" role="button" tabIndex={onToggle ? 0 : -1} aria-pressed={expanded} aria-label={`${expanded ? "Collapse" : "Expand"} the child of ${path} inline`}
        onClick={(ev) => { ev.stopPropagation(); onToggle?.(path); }} onKeyDown={onKey(() => onToggle?.(path))} onPointerDown={(ev) => ev.stopPropagation()} onDoubleClick={(ev) => ev.stopPropagation()}
        data-testid="ncv-call-toggle" data-node={path} data-expanded={expanded ? "true" : "false"}>
        <path d={`M0,0 h${w - 16} v${ROW - 2} h-${w - 16} z`} />
        <text x={4} y={ROW - 5} className="meta">{expanded ? "⊟ child nodes" : "⊞ child nodes"}</text>
      </g>
      {expanded && !kids && <text x={4} y={ROW * 2 - 5} className="meta">loading…</text>}
      {(kids ?? []).map((k, i) => (
        <text key={k.path} x={4 + 8 * (k.path.split("/").length - 1)} y={ROW * (i + 2) - 5} className="meta" data-testid="ncv-call-child" data-node={k.path} data-kind={k.node.kind}>
          {ICON[k.node.kind] ?? "◻"} {cut(`${k.path.slice(k.path.lastIndexOf("/") + 1)} · ${k.node.kind === "workflowAgent" ? refName(refOf(k.node), capi) : nameOf(undefined, capi, k.node.handler) ?? k.node.kind}`, Math.floor((w - 24) / 6))}
        </text>
      ))}
    </g>
  );
}
/** A disclosure row of the Focus view (a Loop's body, a node's data): a layout change only. */
function FocusToggle({ y, w, open, label, title, test, node, count, onToggle }: { y: number; w: number; open: boolean; label: string; title: string; test: string; node: string; count: number; onToggle?: () => void }) {
  return (
    <g className="ncv-folded ncv-focus-toggle" transform={`translate(8,${y})`} role="button" tabIndex={onToggle ? 0 : -1} aria-expanded={open} aria-label={title}
      onClick={(ev) => { ev.stopPropagation(); onToggle?.(); }} onKeyDown={onKey(() => onToggle?.())} onPointerDown={(ev) => ev.stopPropagation()} onDoubleClick={(ev) => ev.stopPropagation()}
      data-testid={test} data-node={node} data-expanded={open ? "true" : "false"} data-count={count}>
      <title>{title}</title>
      <path d={`M0,0 h${w - 16} v${ROW - 2} h-${w - 16} z`} />
      <text x={4} y={ROW - 5} className="meta">{cut(label, Math.floor((w - 24) / 6))}</text>
    </g>
  );
}
/** Main flow's Values chooser: a list dropped below the bar, under its summary as far as the bar's width allows. */
function FocusValues({ summary, children }: { summary: string; children: React.ReactNode }) {
  const box = useRef<HTMLDetailsElement>(null), list = useRef<HTMLFieldSetElement>(null);
  const [open, setOpen] = useState(false);
  const [left, setLeft] = useState(8);
  useLayoutEffect(() => {
    const d = box.current, l = list.current, bar = d?.closest(".ncv-focus-bar");
    if (!open || !d || !l || !bar) return;
    const place = () => {
      const b = bar.getBoundingClientRect(), at = d.getBoundingClientRect().left - b.left;
      setLeft(Math.max(8, Math.min(at, b.width - l.offsetWidth - 8)));
    };
    place();
    const o = new ResizeObserver(place);
    o.observe(bar);
    o.observe(l);
    return () => o.disconnect();
  }, [open]);
  return (
    <details ref={box} className="ncv-focus-values" data-testid="ncv-focus-values" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="btn small" title="Show or hide each data node on its own (layout only)">{summary}</summary>
      <fieldset ref={list} className="ncv-focus-list" style={{ left }} aria-label="Data nodes shown in Main flow" data-testid="ncv-focus-list">{children}</fieldset>
    </details>
  );
}
const MENU_EDGE = 8;
/** Canvas and card context menu: arrow keys move between its items, Esc returns focus to the trigger,
    and a click or a wheel elsewhere, a resize or leaving the window closes it. */
function NodeMenu({ at, children, onClose }: {
  at: { key: string; x: number; y: number }; children: React.ReactNode;
  onClose: (refocus: boolean) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  // placed by its measured size: beside the point, or flipped to its other side near an edge, and always on screen
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    const m = ref.current;
    if (!m) return;
    const W = window.innerWidth, H = window.innerHeight, w = m.offsetWidth, h = m.offsetHeight;
    const place = (p: number, size: number, room: number) => Math.max(MENU_EDGE, p + size <= room - MENU_EDGE ? p : Math.min(p - size, room - MENU_EDGE - size));
    setPos({ left: place(at.x, w, W), top: place(at.y, h, H) });
  }, [at]);
  useEffect(() => { if (pos) ref.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus(); }, [!!pos, at]);
  useEffect(() => {
    const away = (e: Event) => { if (!ref.current?.contains(e.target as Node)) close.current(false); };
    const off = () => close.current(false);
    window.addEventListener("pointerdown", away, true);
    window.addEventListener("wheel", away, { capture: true, passive: true });
    window.addEventListener("resize", off);
    window.addEventListener("blur", off);
    return () => {
      window.removeEventListener("pointerdown", away, true); window.removeEventListener("wheel", away, { capture: true });
      window.removeEventListener("resize", off); window.removeEventListener("blur", off);
    };
  }, [at]);
  const name = at.key.startsWith("data:") ? at.key.slice(5) : at.key || "Canvas";
  const keys = (e: React.KeyboardEvent) => {
    const items = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    const go = (j: number) => { e.preventDefault(); items[(j + items.length) % items.length]?.focus(); };
    e.stopPropagation();
    if (e.key === "ArrowDown") go(i + 1);
    else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
    else if (e.key === "Escape") { e.preventDefault(); close.current(true); }
    else if (e.key === "Tab") { e.preventDefault(); close.current(true); }
  };
  return createPortal(
    <div ref={ref} className="activity-menu ncv-menu" role="menu" aria-label={`Actions for ${name}`} data-testid="ncv-menu" data-key={at.key} onKeyDown={keys}
      onContextMenu={(e) => e.preventDefault()} style={pos ?? { left: 0, top: 0, visibility: "hidden" }}>
      <div className="muted small" aria-hidden="true">{name}</div>
      {children}
    </div>,
    document.body,
  );
}
function Sheet({ def, reg, layout, geo: original, mode, zoom, sel, marks, problems, overlay, pointer, readOnly, wiring, onSel, onMove, onResize, onWire, onExpand, onMark, onMarks, onOpen, onToggleCall, onFoldLoop, onShowData, only, onMenu }: {
  onResize?: (key: string, size?: Size) => void;
  /** A read-only sheet whose outcome ports still start a wire (a host that edits the routes itself). */
  wiring?: boolean;
  /** View data flow only: the connectors drawn are this isolation's own (no control route, no start arrow). */
  only?: Iso | null;
  /** A node's or a data node's context menu: right-click, the Menu key or Shift+F10 (at the viewport point). */
  onMenu?: (key: string, x: number, y: number) => void;
  def: WDef; reg: NRegistry; layout: NLayout; geo: Geo; mode: Mode; zoom: number; sel: string | null; marks: string[]; problems: Problem[]; overlay: Replay | null; pointer?: Pointer | null; readOnly: boolean;
  onSel: (k: string | null) => void; onMove: (key: string, dx: number, dy: number) => void; onWire: (from: WireFrom, to: WireTo | null) => void;
  onExpand: (id: string) => void; onMark: (path: string) => void;
  /** A selection rectangle dragged on the background: the nodes it encloses (with Shift or Ctrl: added to the marks). */
  onMarks?: (paths: string[], add: boolean) => void; onOpen?: (path: string) => void; onToggleCall?: (path: string) => void;
  /** Focus: open or fold a Loop's body, show or hide data nodes (layout only). */
  onFoldLoop?: (path: string) => void; onShowData?: (ids: string[], show: boolean) => void;
}) {
  const capi = useContext(CanvasApiContext);
  const svg = useRef<SVGSVGElement | null>(null);
  // the gesture in progress is read by the window listeners: it lives in a ref, and `tick` redraws it
  const cur = useRef<Act | null>(null);
  const [, tick] = useState(0);
  const setAct = (a: Act | null) => { cur.current = a; tick((n) => n + 1); };
  const act = cur.current;
  const moved = useRef(false);
  const sizing = act?.type === "resize" ? act : null;
  const start = sizing && (sizing.key.startsWith("data:") ? original.dat[sizing.key.slice(5)] : original.op[sizing.key]);
  const preview = sizing && start ? { w: start.w + sizing.dx, h: start.h + sizing.dy } : undefined;
  const geo = sizing && preview ? geometry(def, reg, resizeLayout(layout, original, sizing.key, preview), mode, !!overlay) : original;
  const live = useRef({ onMove, onWire, onResize, onMarks, onSel, zoom, original, enclosed: (_b: Box): string[] => [], lasso: (_e: PointerEvent) => {}, blank: (_e: MouseEvent) => {} });
  live.current = { onMove, onWire, onResize, onMarks, onSel, zoom, original, enclosed: (b: Box) => enclosed(b), lasso: (e: PointerEvent) => lasso(e), blank: (e: MouseEvent) => blank(e) };
  const at = (e: { clientX: number; clientY: number }) => diagramPoint(e, svg.current, live.current.zoom);
  const acting = act?.type ?? null;
  // the canvas around the diagram (not its scroll bars) starts a selection rectangle too, and a click there selects nothing
  useEffect(() => {
    const host = svg.current?.parentElement;
    if (!host) return;
    const inside = (e: MouseEvent) => e.target === host && e.offsetX < host.clientWidth && e.offsetY < host.clientHeight;
    const down = (e: PointerEvent) => { if (inside(e)) live.current.lasso(e); };
    const click = (e: MouseEvent) => { if (inside(e)) live.current.blank(e); };
    host.addEventListener("pointerdown", down);
    host.addEventListener("click", click);
    return () => { host.removeEventListener("pointerdown", down); host.removeEventListener("click", click); };
  }, []);
  useEffect(() => {
    if (!acting) return;
    const move = (e: PointerEvent) => {
      const a = cur.current, p = at(e);
      if (!a) return;
      if (a.type === "wire") { setAct({ ...a, x: p.x, y: p.y }); return; }
      if (a.type === "box") {
        if (!moved.current && Math.hypot(p.x - a.x0, p.y - a.y0) < 4) return;
        moved.current = true;
        setAct({ ...a, x: p.x, y: p.y });
        return;
      }
      const dx = p.x - a.x0, dy = p.y - a.y0;
      if (!moved.current && Math.hypot(dx, dy) < 4) return;
      moved.current = true;
      setAct({ ...a, dx, dy });
    };
    const up = (e: PointerEvent) => {
      const a = cur.current;
      setAct(null);
      if (a?.type === "move" && moved.current) {
        live.current.onMove(a.key, Math.round(a.dx), Math.round(a.dy));
        // the click that ends the drag (wherever it lands) is no selection; a drag released off the canvas leaves none to skip
        window.setTimeout(() => { moved.current = false; }, 0);
      }
      if (a?.type === "resize" && moved.current) {
        const { original, onResize } = live.current;
        const b = a.key.startsWith("data:") ? original.dat[a.key.slice(5)] : original.op[a.key];
        if (b) onResize?.(a.key, { w: b.w + a.dx, h: b.h + a.dy });
        moved.current = false;
      }
      if (a?.type === "box") {
        if (!moved.current) return; // a click on the background: it clears the selection as before
        window.setTimeout(() => { moved.current = false; }, 0);
        live.current.onMarks?.(live.current.enclosed(boxOf(a)), a.add);
        if (!a.add) live.current.onSel(null);
        return;
      }
      if (a?.type !== "wire") return;
      // the click that ends a wire drag is not a selection
      moved.current = true;
      window.setTimeout(() => { moved.current = false; }, 0);
      const hit = document.elementFromPoint(e.clientX, e.clientY);
      const port = hit?.closest<SVGElement>('[data-testid="ncv-port"]'), node = hit?.closest<SVGElement>('[data-testid="dat-op"]');
      live.current.onWire(a.from, port ? { node: port.dataset.node ?? "", port: port.dataset.port, dir: port.dataset.dir } : node ? { node: node.dataset.node ?? "" } : null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    const cancel = () => { moved.current = false; setAct(null); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") cancel(); };
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel); window.removeEventListener("keydown", escape);
    };
  }, [acting]);

  const arrow = useId();
  const { ents, data, edges, ports, producer, folded, fold } = geo;
  // a drag is drawn before it is stored: a Loop takes its body with it
  const shift = (key: string, b: Box): Box => {
    if (act?.type !== "move" || !moved.current) return b;
    const k = act.key.startsWith("data:") ? null : act.key;
    const hit = k == null ? `data:${key}` === act.key : key === k || key.startsWith(`${k}/`);
    return hit ? { ...b, x: b.x + act.dx, y: b.y + act.dy } : b;
  };
  const op = Object.fromEntries(Object.entries(geo.op).map(([k, b]) => [k, shift(k, b)]));
  const dat = Object.fromEntries(Object.entries(geo.dat).map(([k, b]) => [k, shift(k, b)]));
  const g: Geo = { ...geo, op, dat };
  const keyOf = new Map(data.map((d) => [d.id, d.key]));
  const selData = sel?.startsWith("data:") ? leaf(sel.slice(5)) : null;
  const where = problems.map(whereOf);
  // a folded Loop carries the diagnostics of the nodes it hides
  const badNode = (p: string) => where.filter((w) => w.node === p || (fold.shut.has(p) && !!w.node?.startsWith(`${p}/`))).length;
  const badPort = (p: string, port: string) => where.some((w) => w.node === p && w.port === port);
  const badData = (key: string) => where.some((w) => w.data === key);
  const refs: DRef[] = [], hl = new Set<string>();
  eachData(def, (id, r) => { if (only && !only.flow(r.node, id, r.write)) return; refs.push({ ...r, what: `${r.what}|${id}` }); if (id === selData) hl.add(r.node); });
  const active = new Set<string>();
  for (const r of overlay?.routes ?? []) active.add(r.kind === "node" ? `${r.from}|${r.outcome}` : r.kind === "exit" ? `${overlay?.loop}|${r.outcome}` : `${r.from}|body`);
  const dimNode = (p: string) => !!overlay && overlay.nodes[p]?.state !== "ran" && pointer?.node !== p;
  const dimEdge = (x: Edge) => !!overlay && !active.has(`${x.from}|${x.outcome}`);
  const press = (key: string, type: "move" | "resize" = "move") => (e: React.PointerEvent) => {
    if (e.button !== 0 || readOnly) return;
    if (type === "resize") { e.stopPropagation(); e.currentTarget.setPointerCapture(e.pointerId); }
    moved.current = false;
    const p = at(e);
    setAct({ type, key, x0: p.x, y0: p.y, dx: 0, dy: 0 });
  };
  const grip = (key: string, b: Box) => !readOnly && onResize && (
    <g className="ncv-resize" transform={`translate(${b.w},${b.h})`} data-testid="ncv-resize" data-key={key}
      onPointerDown={press(key, "resize")} onClick={(e) => e.stopPropagation()}
      onDoubleClick={(e) => { e.stopPropagation(); onResize(key); }}>
      <title>Drag to resize {key} · Double-click to reset</title>
      <path d="M-14,3 V-14 H3 V3 Z" fill="transparent" stroke="none" />
      <path d="M-12,-2 L-2,-12 M-7,-2 L-2,-7" fill="none" stroke="currentColor" strokeWidth="1.6" />
    </g>
  );
  // a click on empty canvas (the sheet, the space around it, an open Loop's body) selects nothing and unmarks every node;
  // with Shift or Ctrl (adding to the marks) it keeps both
  const blank = (e: { target: EventTarget | null; shiftKey: boolean; ctrlKey: boolean; metaKey: boolean }) => {
    if (moved.current) { moved.current = false; return; }
    // a port is not canvas, whether or not it starts a wire
    if (e.shiftKey || e.ctrlKey || e.metaKey || (e.target as Element | null)?.closest?.(".ncv-port")) return;
    onSel(null);
    if (marks.length) onMarks?.([], false);
  };
  const click = (key: string) => (e: React.MouseEvent) => {
    // an open Loop's body is canvas: its title bar selects the Loop
    if ((e.target as Element).classList?.contains("ncv-body")) return;
    e.stopPropagation();
    if (moved.current) { moved.current = false; return; }
    if ((e.shiftKey || e.ctrlKey || e.metaKey) && !key.startsWith("data:") && !readOnly) onMark(key); else onSel(key);
  };
  // the nodes wholly inside a selection rectangle; a Loop taken whole brings its body, so its own nodes are not listed
  const enclosed = (r: Box) => {
    const inside = ents.map((e) => e.path).filter((k) => { const b = op[k]; return !!b && b.x >= r.x && b.y >= r.y && b.x + b.w <= r.x + r.w && b.y + b.h <= r.y + r.h; });
    return inside.filter((k) => !inside.some((o) => k.startsWith(`${o}/`)));
  };
  const lasso = (e: { button: number; target: EventTarget | null; clientX: number; clientY: number; shiftKey: boolean; ctrlKey: boolean; metaKey: boolean; preventDefault: () => void }) => {
    const t = e.target as Element;
    if (e.button !== 0 || readOnly || !onMarks || (!t.classList?.contains("ncv-body") && t.closest?.(".wf-node, .ncv-port, .ncv-folded"))) return;
    e.preventDefault(); // no text selection while the rectangle is dragged
    moved.current = false;
    const p = at(e);
    setAct({ type: "box", x0: p.x, y0: p.y, x: p.x, y: p.y, add: e.shiftKey || e.ctrlKey || e.metaKey });
  };
  const wire = (from: WireFrom | null, x: number, y: number) => (e: React.PointerEvent) => {
    if (e.button !== 0 || (readOnly && !(wiring && "outcome" in (from ?? {}))) || !from) return;
    e.preventDefault(); e.stopPropagation();
    setAct({ type: "wire", from, x1: x, y1: y, x, y });
  };
  const dataBox = (id: string) => { const k = keyOf.get(id); return k ? dat[k] : undefined; };
  const side = (b: Box, tx: number) => (tx >= b.x + b.w / 2 ? { x: b.x + b.w, y: b.y + DH / 2, s: 1 } : { x: b.x, y: b.y + DH / 2, s: -1 });
  const flows = refs.flatMap((r) => {
    const [what, id] = r.what.split("|");
    const b = dataBox(id), nb = op[r.node];
    if (!b || !nb) return [];
    const slot = slotOf(r.port);
    let d: string, label = "";
    if (what === "feedback" && only) {
      const e = { x: nb.x, y: nb.y + 26 }, a = side(b, e.x);
      d = curve(a.x, a.y, a.s, e.x, e.y, -1);
      label = `↺ ${slot} ← ${id}`;
    } else if (what === "feedback") {
      const x = b.x + b.w / 2, top = nb.y + 26;
      d = `M${x},${b.y} L${x},${top}`;
      label = `↺ ${slot} ← ${id}`;
    } else if (what === "publication") {
      const port = r.port.split(".")[2], e = portXY(g, r.node, "out", port), a = { x: b.x + b.w, y: b.y + DH / 2 };
      d = curve(a.x, a.y, 1, e.x, e.y, -1);
    } else if (r.write) {
      const s = what === "iteration" ? { x: nb.x, y: nb.y + 26 } : slot ? portXY(g, r.node, "in", `slots.${slot}`) : portXY(g, r.node, "out", r.port);
      const inward = b.x + b.w / 2 > s.x;
      d = inward ? curve(s.x, s.y, 1, b.x, b.y + DH / 2, -1) : curve(s.x, s.y, 1, b.x + b.w, b.y + DH / 2, 1);
    } else {
      const e = what === "merge case" ? { x: nb.x, y: nb.y + 14 } : portXY(g, r.node, "in", r.port), a = side(b, e.x);
      d = curve(a.x, a.y, a.s, e.x, e.y, -1);
    }
    return [{ ...r, what, id, d, label, x: b.x + b.w / 2, y: nb.y + 22 }];
  });
  const stateOf = (p: string, port: string) => overlay?.nodes[p]?.inputs[port]?.state;
  const menu = (key: string) => onMenu && {
    // a right button press would focus the node, and the browser scrolls a focused node into view: the pan stays
    onMouseDown: (e: React.MouseEvent<SVGGElement>) => { if (e.button === 2) e.preventDefault(); },
    onContextMenu: (e: React.MouseEvent<SVGGElement>) => {
      e.preventDefault(); e.stopPropagation();
      const r = e.currentTarget.getBoundingClientRect();
      // a context menu opened from the keyboard has no pointer position: it opens at the node
      if (e.clientX === 0 && e.clientY === 0) onMenu(key, r.left + 12, r.top + 12); else onMenu(key, e.clientX, e.clientY);
    },
    onKeyDownCapture: (e: React.KeyboardEvent<SVGGElement>) => {
      if (e.target !== e.currentTarget || !(e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))) return;
      e.preventDefault(); e.stopPropagation();
      const r = e.currentTarget.getBoundingClientRect();
      onMenu(key, r.left + 12, r.top + 12);
    },
  };
  // the selection and the marks are outlined above every node, edge and run state (below the ports), so no node style
  // hides them; their strokes do not scale and their distance from the card is in screen pixels (RING_GAP), at any zoom
  const kindAt = new Map(ents.map((e) => [e.path, String(e.node.kind ?? "")]));
  const ring = (key: string, what: "selected" | "marked", px: number) => {
    const data = key.startsWith("data:"), b = data ? dat[key.slice(5)] : op[key], k = kindAt.get(key);
    if (!b) return null;
    const gap = px / zoom, r = (data ? 14 : k === "loop" ? 12 : k === "decision" || k === "branch" ? 2 : 8) + gap;
    const box = { x: b.x - gap, y: b.y - gap, width: b.w + 2 * gap, height: b.h + 2 * gap, rx: r };
    return (
      <g key={`${what}|${key}`} className={`ncv-ring ${what}`} data-testid="ncv-ring" data-key={key} data-ring={what}>
        {what === "selected" && <rect {...box} className="ncv-ring-halo" />}
        <rect {...box} className="ncv-ring-line" />
      </g>
    );
  };
  return (
    <svg ref={svg} className={`wf-graph dat-graph ncv-graph m-${mode}${acting === "wire" ? " wiring" : ""}`} width={geo.width * zoom} height={geo.height * zoom} viewBox={`${geo.left} ${geo.top} ${geo.width} ${geo.height}`}
      style={acting === "move" || acting === "box" ? { overflow: "visible" } : undefined}
      onPointerDown={lasso} data-testid="dat-graph" data-mode={mode} data-isolated={only ? only.key : undefined} role="group"
      aria-label={only ? `Data flow of ${only.key.startsWith("data:") ? only.key.slice(5) : only.key} only: ${ents.length} operations and ${data.length} data nodes` : `Graph of ${def.id}: ${ents.length} operations and ${data.length} data nodes, ${MODES[mode]} view`} onClick={blank}>
      <defs>
        <marker id={arrow} markerUnits="userSpaceOnUse" refX="16" refY="7" markerWidth="16" markerHeight="14" orient="auto"><path d="M0,0 L16,7 L0,14 Z" className="ncv-arrowhead" /></marker>
        <marker id={`${arrow}-data`} markerUnits="userSpaceOnUse" refX="14" refY="6" markerWidth="14" markerHeight="12" orient="auto"><path d="M0,0 L14,6 L0,12 L4,6 Z" className="ncv-arrowhead-data" /></marker>
      </defs>
      {ents.map((e) => {
        const n = e.node, b = op[e.path], kind = String(n.kind ?? "?"), p = ports[e.path], loop = kind === "loop";
        const meta = [kind === "workflowAgent" ? callLabel(n, capi) : kind, nameOf(reg, capi, n.handler), n.role !== n.handler ? nameOf(reg, capi, n.role) : "", loop ? `at most ${n.maxIterations ?? "?"} iterations` : "", n.op ? OPS[n.op] ?? n.op : "", e.loop ? `in ${e.loop}` : ""].filter(Boolean).join(" · ");
        const bad = badNode(e.path), st = overlay?.nodes[e.path], mine = [...folded.entries()].filter(([, r]) => r.node === e.path);
        const here = pointer?.node === e.path ? pointer : null;
        // the subtitle shares its line with the run state: cut to the room the state leaves (the node's title has it whole)
        const badge = here ? `▶ ${cut(here.label, 18)}` : st ? `${STATE[st.state] ?? st.state}${st.outcome ? ` → ${st.outcome}` : ""}` : "";
        const cp = fold.compact.has(e.path), shut = fold.shut.has(e.path), body = loop && !shut;
        const sub = kind === "workflowAgent" ? callLabel(n, capi) : kind === "end" && !n.handler ? "Unconfigured End" : meta;
        const room = (kind === "workflowAgent" ? 34 : 30) + Math.floor((b.w - NW) / META_CH);
        const subtitle = cut(sub, badge ? Math.max(4, Math.min(room, Math.floor((b.w - 26 - badge.length * BADGE_CH) / META_CH))) : room);
        const rows = portRows(fold, ports, e.path), lw = body ? PADL - 12 : b.w / 2 - 12, rw = body ? PADR - 12 : b.w / 2 - 12;
        const mineData = [...(fold.touch.get(e.path) ?? [])], seen = mineData.filter((id) => fold.shown.has(id)).length;
        const fr = fold.on ? focusRows(fold, e.path, loop) : 0, tw = body ? PADL : b.w;
        // an open Loop keeps its toggles at the bottom of its left margin, clear of its body and its entry arrow
        const fy = body ? b.h - 6 - ROW * fr : HEAD + ROW * rows + 4;
        const inLoop = loop ? entries({ nodes: n.nodes ?? {} }).length : 0;
        return (
          <g key={e.path} className={`wf-node dat-op k-${kind}${sel === e.path ? " selected" : ""}${bad ? " bad" : ""}${dimNode(e.path) ? " dim" : ""}${hl.has(e.path) ? " hl" : ""}${marks.includes(e.path) ? " marked" : ""}${here ? " pointer" : ""}`} transform={`translate(${b.x},${b.y})`}
            tabIndex={0} role="button" aria-pressed={sel === e.path} aria-label={`Operation ${e.path} (${meta})${bad ? `, ${bad} diagnostics` : ""}${st ? `, ${STATE[st.state] ?? st.state}` : ""}${here ? `, ${here.label}` : ""}`}
            onClick={click(e.path)} onKeyDown={onKey(() => (kind === "workflowAgent" && sel === e.path && onOpen ? onOpen(e.path) : onSel(e.path)))} {...menu(e.path)}
            aria-haspopup={onMenu ? "menu" : undefined}
            onPointerDown={(ev) => { if (!(ev.target as Element).classList?.contains("ncv-body")) press(e.path)(ev); }}
            onDoubleClick={kind === "workflowAgent" && onOpen ? (ev) => { ev.stopPropagation(); onOpen(e.path); } : undefined}
            data-testid="dat-op" data-node={e.path} data-kind={kind} data-bad={bad ? "true" : "false"} data-state={st?.state} data-pointer={here?.phase} data-hl={hl.has(e.path) ? "true" : "false"} data-marked={marks.includes(e.path) ? "true" : "false"}>
            <title>{`${e.path} — ${meta}`}</title>
            <rect width={b.w} height={b.h} rx={loop ? 12 : kind === "decision" || kind === "branch" ? 2 : 8} className={body ? "ncv-body" : undefined} />
            {/* an open Loop moves by its title bar: a drag on its body draws a selection rectangle */}
            {body && <g className="ncv-loop-head"><rect width={b.w} height={HEAD} style={{ fill: "transparent", stroke: "none" }} /></g>}
            <text x={10} y={17} className="name">{ICON[kind] ?? "◻"} {cut(e.id, Math.floor((b.w - 40 - (bad ? 30 : 0) - (marks.includes(e.path) ? 54 : 0)) / 8))}</text>
            <text x={10} y={31} className="meta" data-testid="ncv-node-meta" data-cut={subtitle !== sub ? "true" : undefined}>{subtitle}</text>
            {bad > 0 && <text x={b.w - 8} y={17} textAnchor="end" className="ncv-warn" data-testid="ncv-node-bad">⚠ {bad}</text>}
            {marks.includes(e.path) && <text x={b.w - (bad ? 34 : 8)} y={17} textAnchor="end" className="meta">☑ marked</text>}
            {here ? <text x={b.w - 8} y={31} textAnchor="end" className="meta ncv-pointer" data-testid="ncv-pointer" data-node={e.path} data-phase={here.phase}>{badge}</text>
              : st && <text x={b.w - 8} y={31} textAnchor="end" className={`meta ncv-state s-${st.state}`} data-testid="ncv-node-state">{badge}</text>}
            {!cp && p.ins.map((x, i) => (
              <text key={`i-${x.name}`} x={10} y={HEAD + ROW * i + 10} className={`meta dat-port${badPort(e.path, x.name) ? " bad" : ""}`} data-testid="dat-port" data-dir="in">
                {cut(slotOf(x.name) != null ? `${slotOf(x.name)} (slot)` : x.name, Math.floor(lw / 6))}{badPort(e.path, x.name) ? " ⚠" : ""}
              </text>
            ))}
            {!cp && p.outs.map((x, i) => <text key={`o-${x.name}`} x={b.w - 10} y={HEAD + ROW * i + 10} textAnchor="end" className="meta dat-port" data-testid="dat-port" data-dir="out">{cut(x.name, Math.floor(rw / 6))}</text>)}
            {p.outcomes.map((x, i) => <text key={`n-${x}`} x={b.w - 10} y={HEAD + ROW * ((cp ? 0 : p.outs.length) + i) + 10} textAnchor="end" className="meta dat-port ncv-outcome" data-testid="dat-port" data-dir="outcome">{cut(x, Math.floor(rw / 6))}</text>)}
            {mine.map(([id], i) => (
              <g key={id} className="ncv-folded" transform={`translate(8,${HEAD + ROW * rows + 4 + ROW * i})`} role="button" tabIndex={0} aria-label={`Folded output ${id} of ${e.path}: expand it to its own data node`}
                onClick={(ev) => { ev.stopPropagation(); onExpand(id); }} onKeyDown={onKey(() => onExpand(id))} onPointerDown={(ev) => ev.stopPropagation()} data-testid="ncv-folded" data-data={id}>
                <title>{`${id} is folded into ${e.path}: expand`}</title>
                <path d={`M0,0 h${b.w - 16} v${ROW - 2} h-${b.w - 16} z`} />
                <text x={4} y={ROW - 5} className="meta">▤ {cut(id, 20)} ⊞</text>
              </g>
            ))}
            {fold.on && loop && <FocusToggle y={fy} w={tw} open={body} node={e.path} count={inLoop} test="ncv-focus-loop" onToggle={onFoldLoop && (() => onFoldLoop(e.path))}
              label={body ? "⊟ fold" : `⊞ ${inLoop} node${inLoop === 1 ? "" : "s"} inside`}
              title={body ? `Fold the Loop ${e.path} into one node (layout only)` : `Open the Loop ${e.path}: show its ${inLoop} node${inLoop === 1 ? "" : "s"} (layout only)`} />}
            {fold.on && mineData.length > 0 && <FocusToggle y={fy + (loop ? ROW : 0)} w={tw} open={seen === mineData.length} node={e.path} count={mineData.length} test="ncv-focus-data"
              onToggle={onShowData && (() => onShowData(mineData, seen < mineData.length))}
              label={`▤ ${body ? "" : "data "}${seen}/${mineData.length} ${seen === mineData.length ? "⊟" : "⊞"}`}
              title={seen === mineData.length ? `Hide the ${mineData.length} data node${mineData.length === 1 ? "" : "s"} of ${e.path} (layout only)` : `Show the data ${e.path} reads and writes: ${mineData.join(", ")} (layout only)`} />}
            {kind === "workflowAgent" && <CallInner n={n} path={e.path} w={b.w} y={HEAD + ROW * (rows + mine.length + fr) + 4} expanded={callExpanded(layout, e.path)} source={reg.source} onToggle={onToggleCall} />}
            {grip(e.path, b)}
          </g>
        );
      })}
      <g className={`ncv-control${mode === "data" ? " dim" : ""}`} data-testid="ncv-control" data-dim={mode === "data" ? "true" : "false"}>
        {edges.map((x) => {
          const a = op[x.from];
          if (!a) return null;
          const s = x.kind === "body" ? { x: a.x, y: a.y + 14 } : portXY(g, x.from, "outcome", x.outcome);
          const t = x.to ? op[x.to] : undefined;
          const w = where.some((q) => q.node === x.from && q.outcome === x.outcome);
          let d: string, lx: number, ly: number, text = x.outcome.startsWith("arm:") ? `arm ${x.outcome.slice(4)}` : x.outcome;
          if (x.kind === "body" && t) { d = `M${t.x - 34},${t.y + 14} L${t.x - 2},${t.y + 14}`; lx = t.x - 36; ly = t.y + 9; text = "▶ entry"; }
          else if (x.kind === "repeat" && t) {
            const lb = op[parentOf(x.from)] ?? a, top = lb.y + 26, out = s.x + 12;
            d = `M${s.x},${s.y} L${out},${s.y} L${out},${top} L${t.x + 24},${top} L${t.x + 24},${t.y - 2}`;
            lx = t.x + 30; ly = top - 5; text = `↺ ${text}: repeat ${leaf(x.to ?? "")}`;
          } else if (x.kind === "exit" && t) {
            const e = portXY(g, x.to ?? "", "outcome", x.reason ?? "");
            d = curve(s.x, s.y, 1, e.x, e.y, -1); lx = s.x + 8; ly = s.y - 4; text = `${text} ⇥ exit ${x.reason}`;
          } else if (t) { d = curve(s.x, s.y, 1, t.x, t.y + 14, -1); lx = s.x + 8; ly = s.y - 4; }
          else { d = `M${s.x},${s.y} l20,0`; lx = s.x + 24; ly = s.y + 4; text = x.kind === "exit" ? `${text} ⇥ exit ${x.reason}` : `${text} → ?`; }
          const cls = x.kind === "repeat" ? "repeat" : x.kind === "exit" ? "exit" : x.kind === "open" ? "open" : "forward";
          return (
            <g key={`${x.from}>${x.outcome}`} className={`wf-edge ${cls}${w ? " bad" : ""}${dimEdge(x) ? " dim" : ""}`} data-testid="dat-route" data-from={x.from} data-to={x.to ?? ""} data-outcome={x.outcome} data-kind={x.kind}
              data-reason={x.reason} data-active={overlay ? String(!dimEdge(x)) : undefined}>
              <title>{`${x.from} — ${text}${x.to && x.kind !== "repeat" ? ` → ${x.to}` : ""}`}</title>
              <path d={d} markerEnd={x.kind === "open" ? undefined : `url(#${arrow})`} fill="none" />
              <text x={lx} y={ly} textAnchor={x.kind === "body" ? "end" : "start"}>{cut(text, 34)}</text>
            </g>
          );
        })}
        {!overlay && !only && def.entry && op[def.entry] && <g className="wf-edge forward" data-testid="ncv-start"><path d={`M${op[def.entry].x - 30},${op[def.entry].y + 14} L${op[def.entry].x - 2},${op[def.entry].y + 14}`} markerEnd={`url(#${arrow})`} fill="none" /><text x={op[def.entry].x - 30} y={op[def.entry].y + 8}>▶ start</text></g>}
      </g>
      <g className={`ncv-dataflow${mode === "control" ? " dim" : ""}`} data-dim={mode === "control" ? "true" : "false"}>
        {flows.map((f) => {
          const on = f.id === selData;
          return f.what === "feedback" ? (
            <g key={`${f.node}.${f.port}.${f.write ? "w" : "r"}`} className={`dat-flow ncv-feedback${on ? " hl" : ""}`} data-testid="ncv-feedback" data-node={f.node} data-slot={slotOf(f.port) ?? ""} data-dest={f.port.split(".")[3]} data-data={f.id}>
              <title>{`Feedback of ${f.node}: when the body repeats at ${f.port.split(".")[3]}, the slot ${slotOf(f.port)} takes ${f.id}`}</title>
              <path d={f.d} fill="none" markerEnd={`url(#${arrow}-data)`} />
              <text x={f.x + 5} y={f.y + 14}>{cut(f.label, 30)}</text>
            </g>
          ) : (
            <g key={`${f.node}.${f.port}.${f.write ? "w" : "r"}`} className={`dat-flow ${f.write ? "out" : "in"}${on ? " hl" : ""}${f.what === "publication" ? " ncv-publish" : ""}`} data-testid={f.what === "publication" ? "ncv-publish" : "dat-flow"}
              data-node={f.node} data-port={f.port} data-data={f.id} data-dir={f.write ? "out" : "in"} data-what={f.what} data-hl={on ? "true" : "false"}>
              <title>{f.write ? `${f.node}.${f.port} → ${f.id} (${f.what})` : `${f.id} → ${f.node}.${f.port} (${f.what})`}</title>
              <path d={f.d} fill="none" markerEnd={`url(#${arrow}-data)`} />
            </g>
          );
        })}
      </g>
      {data.filter((d) => dat[d.key]).map((d) => {
        const b = dat[d.key], l = layout.data?.[d.id], open = l?.folded === false, pinned = l?.pinned ?? [], parts = fieldsOf(reg, d.rec.type);
        const pr = producer.get(d.id), v = overlay?.data[d.id];
        const origin = d.rec.input ? `input ${d.rec.input}` : has(d.rec, "literal") ? `literal ${cut(show(d.rec.literal), 10)}` : pr ? "" : "no producer";
        const meta = `${d.rec.type}${origin ? ` · ${origin}` : ""}${!open && parts.length ? ` · ${parts.length} fields` : ""}`;
        const y0 = DH + (overlay ? 14 : 0), chars = Math.floor((b.w - 34) / META_CH);
        return (
          <g key={d.key} className={`wf-node dat-node${sel === `data:${d.key}` ? " selected" : ""}${badData(d.key) ? " bad" : ""}${mode === "control" || (overlay && v?.state !== "committed") ? " dim" : ""}`} transform={`translate(${b.x},${b.y})`}
            tabIndex={0} role="button" aria-pressed={sel === `data:${d.key}`} aria-label={`Data node ${d.key} (${meta})${v ? `, ${v.state === "committed" ? `value ${show(v.value)}` : v.state}` : ""}`}
            onClick={click(`data:${d.key}`)} onKeyDown={onKey(() => onSel(`data:${d.key}`))} onPointerDown={press(`data:${d.key}`)} {...menu(`data:${d.key}`)} aria-haspopup={onMenu ? "menu" : undefined} data-testid="dat-node" data-data={d.key} data-state={v?.state} data-dim={mode === "control" ? "true" : "false"}>
            <title>{`${d.key} — ${meta}${pr ? ` · produced by ${pr.node}.${pr.port}` : ""}`}</title>
            <rect width={b.w} height={b.h} rx={14} />
            <text x={12} y={16} className="name">▤ {cut(d.id, Math.floor((b.w - (fold.on ? 48 : 32)) / 7.5))}</text>
            <text x={12} y={30} className="meta">{cut(meta, Math.floor((b.w - 27) / META_CH))}</text>
            {overlay && <text x={12} y={DH + 6} className={`meta ncv-value s-${v?.state ?? "absent"}`} data-testid="ncv-value" data-state={v?.state ?? "absent"}>{v?.state === "committed" ? `= ${cut(show(v.value), chars)}` : STATE[v?.state ?? ""] ?? `· ${v?.state ?? "absent"}`}</text>}
            {open && parts.map((f, i) => <text key={f.id} x={18} y={y0 + 6 + i * 14} className="meta">{cut(`${f.id}${f.visibility && f.visibility !== "public" ? ` 🔒${f.visibility}` : ""}`, chars)}</text>)}
            {pinned.map((row, i) => <text key={row} x={18} y={y0 + 6 + (open ? parts.length * 14 : 0) + i * 14} className="meta" data-testid="dat-pinned">📌 {cut(row, chars - 4)}</text>)}
            {fold.on && <g className="ncv-folded ncv-focus-hide" transform={`translate(${b.w - 24},4)`} role="button" tabIndex={onShowData ? 0 : -1} aria-label={`Hide the data node ${d.id} (layout only)`}
              onClick={(ev) => { ev.stopPropagation(); onShowData?.([d.id], false); }} onKeyDown={onKey(() => onShowData?.([d.id], false))} onPointerDown={(ev) => ev.stopPropagation()}
              data-testid="ncv-focus-hide" data-data={d.key}>
              <title>{`Hide ${d.id}: Main flow folds it again (layout only)`}</title>
              <path d={`M0,0 h16 v14 h-16 z`} />
              <text x={8} y={11} textAnchor="middle" className="meta">−</text>
            </g>}
            {grip(`data:${d.key}`, b)}
          </g>
        );
      })}
      <g className="ncv-rings" aria-hidden="true">
        {sel && ring(sel, "selected", RING_GAP.selected)}
        {marks.map((m) => ring(m, "marked", m === sel ? RING_GAP.around : RING_GAP.selected))}
      </g>
      <g className="ncv-handles">
        {ents.flatMap((e) => {
          const p = ports[e.path], lbl = `${e.path}.`, cp = fold.compact.has(e.path);
          return [
            ...(cp ? [] : p.ins).map((x) => {
              const c = portXY(g, e.path, "in", x.name), st = stateOf(e.path, x.name), bound = boundTo(e.node, x.name);
              return (
                <g key={`i-${e.path}-${x.name}`} className={`ncv-port in${badPort(e.path, x.name) ? " bad" : ""}${bound ? " bound" : ""}`} data-testid="ncv-port" data-node={e.path} data-port={x.name} data-dir="in" data-bound={bound ?? ""} data-bad={badPort(e.path, x.name) ? "true" : "false"}>
                  <title>{`Input ${lbl}${x.name}${x.type ? ` (${x.type})` : ""}: ${bound ? `reads ${bound}` : "not connected"} — drop a data node's ◆ or an output port here`}</title>
                  <circle cx={c.x} cy={c.y} r={5.5} />
                  {st && st !== "read" && <text x={c.x - 9} y={c.y + 4} textAnchor="end" className={`ncv-input-state s-${st}`} data-testid="ncv-input-state" data-node={e.path} data-port={x.name} data-state={st}>{STATE[st] ?? `· ${st}`}</text>}
                </g>
              );
            }),
            ...(cp ? [] : p.outs).map((x) => {
              const c = portXY(g, e.path, "out", x.name), id = e.node.out?.[x.name];
              return (
                <g key={`o-${e.path}-${x.name}`} className="ncv-port out" data-testid="ncv-port" data-node={e.path} data-port={x.name} data-dir="out" data-bound={id ?? ""} onPointerDown={wire(id ? { data: id } : null, c.x, c.y)}>
                  <title>{`Output ${lbl}${x.name}${x.type ? ` (${x.type})` : ""}${id ? ` → ${id}: drag to an input port to connect` : ""}`}</title>
                  <rect x={c.x - 5} y={c.y - 5} width={10} height={10} />
                </g>
              );
            }),
            ...p.outcomes.map((x) => {
              const c = portXY(g, e.path, "outcome", x);
              return (
                <g key={`n-${e.path}-${x}`} className="ncv-port outcome" data-testid="ncv-port" data-node={e.path} data-port={x} data-dir="outcome" onPointerDown={wire({ node: e.path, outcome: x }, c.x, c.y)}>
                  <title>{`Outcome ${lbl}${x}: drag to a node to route there${e.loop ? ", or to the Loop boundary to exit" : ""}`}</title>
                  <path d={`M${c.x - 5},${c.y - 6} L${c.x + 7},${c.y} L${c.x - 5},${c.y + 6} z`} />
                </g>
              );
            }),
          ];
        })}
        {!readOnly && data.filter((d) => dat[d.key]).map((d) => {
          const b = dat[d.key], x = b.x + b.w, y = b.y + DH / 2;
          return (
            <g key={d.key} className="ncv-port data" data-testid="ncv-data-handle" data-data={d.key} onPointerDown={wire({ data: d.id }, x, y)}>
              <title>{`${d.id}: drag to an input port to connect it`}</title>
              <path d={`M${x - 6},${y} L${x},${y - 6} L${x + 6},${y} L${x},${y + 6} z`} />
            </g>
          );
        })}
      </g>
      {act?.type === "wire" && <path className="ncv-wire" d={`M${act.x1},${act.y1} L${act.x},${act.y}`} fill="none" data-testid="ncv-wire" />}
      {act?.type === "box" && moved.current && (() => { const r = boxOf(act); return <rect className="ncv-marquee" x={r.x} y={r.y} width={r.w} height={r.h} data-testid="ncv-marquee" />; })()}
    </svg>
  );
}

// --------------------------------------------------------------------------- the properties inspector
/* Everything a drag does on the canvas is a control here: a select per input port, a route kind and target per
   outcome, and the Loop / Decision / Branch / Merge / Fork / Join fields. Each control is labelled and Tab-reachable. */
const peersOf = (def: WDef, loop: string) => Object.entries((loop ? nodeAt(def, loop)?.nodes : def.nodes) ?? {}).filter(([, n]) => isObj(n));
const tid = (s: string) => s.replace(/[^A-Za-z0-9_]+/g, "_");
/** `x` when it is a plain object, else an empty one (a malformed part of a spec is read as empty, never spread). */
const objOf = <V,>(x: unknown): Record<string, V> => (isObj(x) ? x as Record<string, V> : {});
function NameField({ value, label, test, disabled, hint, onRename }: { value: string; label: string; test: string; disabled?: boolean; hint?: string; onRename: (to: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <label>{label}
      <span className="ncv-line">
        <input value={text} disabled={disabled} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && text !== value) { e.preventDefault(); onRename(text.trim()); } }} spellCheck={false} data-testid={test} />
        <button className="btn" disabled={disabled || text.trim() === value} onClick={() => onRename(text.trim())} data-testid={`${test}-apply`}>Rename</button>
      </span>
      {hint && <span className="small muted">{hint}</span>}
    </label>
  );
}
/** A text field with an Add button (Enter adds too). */
function AddField({ label, test, placeholder, disabled, children, onAdd }: { label: string; test: string; placeholder?: string; disabled?: boolean; children?: React.ReactNode; onAdd: (name: string) => void }) {
  const [text, setText] = useState("");
  const add = () => { if (text.trim()) { onAdd(text.trim()); setText(""); } };
  return (
    <label>{label}
      <span className="ncv-line">
        <input value={text} placeholder={placeholder} disabled={disabled} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} spellCheck={false} data-testid={`${test}-new`} />
        {children}
        <button className="btn" disabled={disabled || !text.trim()} onClick={add} data-testid={`${test}-add`}>Add</button>
      </span>
    </label>
  );
}
function Pick({ label, test, value, options, disabled, none, onChange }: {
  label: React.ReactNode; test: string; value: string; options: { value: string; label?: string; disabled?: boolean }[]; disabled?: boolean; none?: string | false; onChange: (v: string) => void;
}) {
  return (
    <label>{label}
      <select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} data-testid={test}>
        {none !== false && <option value="">{none ?? "— not connected —"}</option>}
        {value && !options.some((o) => o.value === value) && <option value={value}>{value} (missing)</option>}
        {options.map((o) => <option key={o.value} value={o.value} disabled={o.disabled}>{o.label ?? o.value}</option>)}
      </select>
    </label>
  );
}

/** A text kept while typing and committed on Enter (one line) or when it loses the focus (one edit each). */
function TextField({ label, value, test, disabled, multi, hint, list, type, onSave }: { label: React.ReactNode; value: string; test: string; disabled?: boolean; multi?: boolean; hint?: string; list?: string[]; type?: string; onSave: (v: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => { if (text !== value) onSave(text); };
  const dl = list && list.length ? `${test}-list` : undefined;
  return (
    <label>{label}
      {multi
        ? <textarea className="ncv-agent-text" rows={6} value={text} disabled={disabled} onChange={(e) => setText(e.target.value)} onBlur={save} data-testid={test} />
        : <input type={type} value={text} disabled={disabled} list={dl} spellCheck={false} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); save(); } }} data-testid={test} />}
      {dl && <datalist id={dl}>{list!.map((x) => <option key={x} value={x} />)}</datalist>}
      {hint && <span className="small muted">{hint}</span>}
    </label>
  );
}
const modelLists = new Map<string, Promise<ModelList>>();
export function useModelList(provider: string | null): ModelList | null {
  const [l, setL] = useState<ModelList | null>(null);
  useEffect(() => {
    setL(null);
    if (!provider) return;
    let alive = true, p = modelLists.get(provider);
    if (!p) { p = get<ModelList>(`/providers/${provider}/models`); p.catch(() => modelLists.delete(provider)); modelLists.set(provider, p); }
    p.then((x) => { if (alive) setL(x); }).catch(() => undefined);
    return () => { alive = false; };
  }, [provider]);
  return l;
}
/** The inspector of an Agent placed in the workflow: name, role, instructions, model profile, Skill, what it may do,
    its typed ports and outcomes. The spec is shared by every node that places it; each change is one edit of the draft. */
function AgentForm({ ed, reg, id, path, ro, problems }: { ed: Editor; reg: NRegistry; id: string; path: string; ro: boolean; problems: Problem[] }) {
  const capi = useContext(CanvasApiContext);
  const { opts, error: optsError, retry } = useAgentOptions(capi.library);
  const [inType, setInType] = useState(""), [outType, setOutType] = useState("");
  const spec = agentsOf(ed.def)[id];
  const model = objOf<unknown>(isObj(spec) ? spec.model : null);
  const settings = objOf<unknown>(model.settings);
  const list = useModelList(model.adapter === LIVE_ADAPTER ? String(settings.provider ?? opts?.adapters[LIVE_ADAPTER]?.settings.provider?.default ?? "opencode") : null);
  const edit = (f: (s: AgentSpec, d: WDef) => void | string) => {
    const d = clone(ed.def), s = agentsOf(d)[id];
    const err = f(s, d);
    ed.run(typeof err === "string" ? { error: err } : { def: d });
  };
  const nodesOf = (d: WDef) => entries(d).filter((e) => e.node.handler === AGENT_HANDLER + id);
  const at = (sub: string, exact = false) => problems.filter((p) => p.path === `agents.${id}${sub}` || (!exact && p.path.startsWith(`agents.${id}${sub}.`)))
    .map((p, i) => <span key={i} className="error-text small" role="alert" data-testid="ncv-agent-problem" data-path={p.path}>⚠ {p.message}{p.repair ? ` — ${p.repair}` : ""}</span>);
  if (!isObj(spec)) {
    if (!has(agentsOf(ed.def), id)) return <div className="small error-text" role="alert" data-testid="ncv-agent-missing">This workflow places no Agent <code>{id}</code>: choose another Agent or remove the node.</div>;
    return (
      <div className="ncv-agent" data-testid="ncv-agent-form" data-agent={id} data-malformed="true">
        <div className="small error-text" role="alert" data-testid="ncv-agent-malformed">The definition of the Agent <code>{id}</code> is not an Agent spec (it is <code>{show(spec)}</code>), so it can't be edited field by field.</div>
        {at("")}
        <button className="btn" disabled={ro} onClick={() => edit((_s, d) => { d.agents = { ...agentsOf(d), [id]: newAgentSpec(reg, opts) }; })} data-testid="ncv-agent-replace"
          title="Replaces the definition with a new Agent spec (the host's default live profile, one output); Undo restores it">Replace with a new Agent spec</button>
      </div>);
  }
  const users = agentUses(ed.def, id);
  const types = Object.keys(reg.types);
  const pickType = (v: string, set: (v: string) => void, test: string, what: string) =>
    <select value={has(reg.types, v) ? v : portType(reg)} disabled={ro || !types.length} onChange={(e) => set(e.target.value)} aria-label={`Type of the new ${what}`} data-testid={test}>{types.map((t) => <option key={t}>{t}</option>)}</select>;
  const inNew = has(reg.types, inType) ? inType : portType(reg), outNew = has(reg.types, outType) ? outType : portType(reg);
  const ins = Object.entries(objOf<unknown>(spec.inputs)), outs = Object.entries(objOf<unknown>(spec.outputs));
  const outcomes = Object.entries(objOf<unknown>(spec.outcomes));
  const portOf = (p: unknown) => objOf<unknown>(p) as { type?: unknown; required?: unknown };
  const listOf = (x: unknown) => (Array.isArray(x) ? x.map(String) : []);
  const adapter = typeof model.adapter === "string" ? model.adapter : "";
  const lives = liveAdapters(opts);
  const adapters = opts?.adapters ?? (adapter ? { [adapter]: { title: adapter, settings: {} } } : {});
  const contract = has(adapters, adapter) ? adapters[adapter] : undefined;
  // a new choice is one of the live adapters; the current one is shown (and can be left) when it is not
  const adapterOptions = [...(opts ? lives : adapter ? [adapter] : []).map((k) => ({ value: k, label: adapters[k]?.title ?? k })),
    ...(opts && adapter && !lives.includes(adapter) ? [{ value: adapter, label: `${adapters[adapter]?.title ?? adapter} (can't run a placed Agent)`, disabled: true }] : [])];
  const setSetting = (k: string, v: unknown) => edit((s) => { const m = objOf<unknown>(s.model); s.model = { ...m, settings: { ...objOf<unknown>(m.settings), [k]: v } } as AgentSpec["model"]; });
  const dropSetting = (k: string) => edit((s) => { const m = objOf<unknown>(s.model), st = { ...objOf<unknown>(m.settings) }; delete st[k]; s.model = { ...m, settings: st } as AgentSpec["model"]; });
  const extra = contract ? Object.keys(settings).filter((k) => !has(contract.settings, k)) : [];
  const settingField = (k: string, c: AgentSetting) => {
    const v = has(settings, k) ? settings[k] : c.default, t = `ncv-agent-setting-${tid(k)}`;
    if (c.fixed) return <div key={k} className="small muted" data-testid={t}>{k}: <code>{show(v)}</code> (fixed{c.doc ? `: ${c.doc}` : ""})</div>;
    if (c.type === "choice") return <Pick key={k} label={k === "provider" ? "Provider" : k} test={t} value={String(v ?? "")} disabled={ro} none={false} options={(c.of ?? []).map((x) => ({ value: x }))} onChange={(x) => edit((s) => { const m = objOf<unknown>(s.model); s.model = { ...m, settings: { ...objOf<unknown>(m.settings), [k]: x, ...(k === "provider" ? { model: "" } : {}) } } as AgentSpec["model"]; })} />;
    if (c.type === "boolean") return <label key={k} className="ncv-line"><input type="checkbox" checked={v === true} disabled={ro} onChange={(e) => setSetting(k, e.target.checked)} data-testid={t} /> {k}{c.doc ? <span className="small muted"> — {c.doc}</span> : null}</label>;
    if (c.type === "integer") return <TextField key={k} label={k} type="number" value={String(v ?? "")} test={t} disabled={ro} hint={c.doc} onSave={(x) => { const n = Number(x); if (x.trim() && Number.isInteger(n)) setSetting(k, n); }} />;
    if (c.type === "list") return (
      <span key={k} className="ncv-line small" data-testid={t}>{k}:
        {!Array.isArray(v) && v !== undefined && <span className="error-text"> (not a list: <code>{show(v)}</code>)</span>}
        {(c.of ?? []).map((x) => { const cur = Array.isArray(v) ? v as string[] : []; return <label key={x} className="ncv-line"><input type="checkbox" checked={cur.includes(x)} disabled={ro || (c.of ?? []).length < 2} onChange={(e) => setSetting(k, e.target.checked ? [...cur, x] : cur.filter((y) => y !== x))} /> {x}</label>; })}
      </span>);
    return <TextField key={k} label={k === "model" ? "Model" : k} value={String(v ?? "")} test={t} disabled={ro} list={k === "model" ? list?.models.map((m) => m.id) : undefined}
      hint={k === "model" ? `${c.patternDoc ?? c.doc ?? ""}${list?.default_model ? ` (the provider's default: ${list.default_model})` : ""}` : c.doc} onSave={(x) => setSetting(k, x.trim())} />;
  };
  const main = new Set(["provider", "model"]);
  const skill = typeof spec.skill === "string" && spec.skill ? spec.skill : AGENT_SKILL;
  const skills = opts?.skills ?? [{ ref: skill, package: "", release: null }];
  const live = !!contract && lives.includes(adapter);
  const chosen = listOf(spec.tools);
  const reads = listOf(objOf<unknown>(spec.access).sources);
  // the tools the host offers; a chosen one it does not offer stays shown (and can be unticked)
  const offered = [...(opts?.tools ?? []), ...chosen.filter((n) => !(opts?.tools ?? []).some((t) => t.name === n)).map((name) => ({ name, doc: opts ? "not offered by this host: untick it" : "chosen; the host's tools are not read yet", readOnly: false }))];
  const optsDown = optsError
    ? (test: string, what: string) => <div className="small error-text" role="alert" data-testid={test}>{what} could not be read from this host ({optsError}). <button className="btn small" onClick={retry} data-testid={`${test}-retry`}>Retry</button></div>
    : null;
  const hostCols = opts?.sources ?? [];
  const collections = [...hostCols, ...reads.filter((c) => !hostCols.includes(c))];
  const notOffered = Object.values(opts?.notOffered ?? {});
  return (
    <div className="ncv-agent" data-testid="ncv-agent-form" data-agent={id} data-users={users.length}>
      <div className="small muted" data-testid="ncv-agent-usage">Agent <code>{id}</code> placed in this workflow{users.length > 1 ? ` · used by ${users.length} nodes (${users.join(", ")}): a change applies to each` : ""}.</div>
      {at("", true)}
      <TextField label="Name" value={String(spec.title ?? "")} test="ncv-agent-title" disabled={ro} onSave={(v) => edit((s) => { s.title = v.trim(); })} />
      {at(".title")}
      <TextField label="Role (who the Agent is)" value={String(spec.role ?? "")} test="ncv-agent-role" disabled={ro} hint="For example: a careful reviewer of release notes. Empty: no role sentence." onSave={(v) => edit((s) => { s.role = v.trim(); })} />
      {at(".role")}
      <TextField label="Instructions" multi value={String(spec.instructions ?? "")} test="ncv-agent-instructions" disabled={ro} hint="What the Agent does with its inputs. Its inputs, outputs and outcomes are added to the prompt by the host." onSave={(v) => edit((s) => { s.instructions = v; })} />
      {at(".instructions")}
      <fieldset className="wf-fieldset" data-testid="ncv-agent-model" data-adapter={adapter}>
        <legend>Model</legend>
        {optsDown?.("ncv-agent-options-error", "The model profiles, Skills and tools")}
        <Pick label="Profile" test="ncv-agent-adapter" value={adapter} disabled={ro} none={adapter ? false : "— choose a live profile —"} options={adapterOptions}
          onChange={(v) => edit((s) => { s.model = { adapter: v, settings: {} }; })} />
        {contract?.doc && <span className="small muted">{contract.doc}</span>}
        {opts && adapter && !contract && <span className="small error-text" data-testid="ncv-agent-unknown-adapter">This host has no model profile <code>{adapter}</code>: choose a live profile.</span>}
        {extra.map((k) => (
          <span key={k} className="ncv-line small" data-testid="ncv-agent-extra-setting" data-setting={k}>
            <span className="error-text">{k}: <code>{show(settings[k])}</code> is not a setting of this profile</span>
            <button className="btn small" disabled={ro} onClick={() => dropSetting(k)} data-testid={`ncv-agent-extra-remove-${tid(k)}`}>Remove</button>
          </span>))}
        {contract && Object.entries(contract.settings).filter(([k]) => main.has(k)).map(([k, c]) => settingField(k, c))}
        {contract && Object.keys(contract.settings).some((k) => !main.has(k)) && <details data-testid="ncv-agent-limits"><summary className="small">Output, limits and capabilities</summary>
          {Object.entries(contract.settings).filter(([k]) => !main.has(k)).map(([k, c]) => settingField(k, c))}
        </details>}
        {at(".model")}
        {opts && contract && !live && <span className="small error-text" data-testid="ncv-agent-scripted">This profile never calls a model, and a placed Agent runs live only: a run that reaches this Agent is refused. Choose {lives.length ? lives.map((k) => adapters[k]?.title ?? k).join(" or ") : "a live profile"}.</span>}
        {live && opts && !opts.live && <span className="small error-text" data-testid="ncv-agent-live-off">Live model calls are off on this host ([workflows] live_models): the workflow can be saved, but not run, until they are on.</span>}
      </fieldset>
      <Pick label="Skill (the reviewed package added to the Agent's prompt)" test="ncv-agent-skill" value={skill} disabled={ro} none={false}
        options={skills.map((k) => ({ value: k.ref, label: `${k.ref}${k.default ? " (the default)" : k.release ? ` (of ${k.release})` : ""}` }))}
        onChange={(v) => edit((s, d) => { s.skill = v; for (const u of nodesOf(d)) u.node.skill = v; })} />
      {at(".skill")}
      {capi.library && <WorkflowAgentsMd value={spec.agentsMd} shared={ed.def.agentsMd} ro={ro} problems={<>{at(".agentsMd")}{problems.filter((p) => p.path === "agentsMd" || p.path.startsWith("agentsMd.")).map((p, i) => <span key={i} className="error-text small" role="alert" data-testid="ncv-agentsmd-problem" data-path={p.path}>⚠ {p.message}</span>)}</>}
        onChange={(v) => edit((s) => { if (v) s.agentsMd = v; else delete s.agentsMd; })}
        onShared={(f) => edit((_s, d) => { if (f.length) d.agentsMd = f; else delete d.agentsMd; })} />}
      <fieldset className="wf-fieldset" data-testid="ncv-agent-permissions" data-tools={chosen.join(" ")} data-sources={reads.join(" ")}>
        <legend>Tools and permissions</legend>
        <div className="small" data-testid="ncv-agent-access-summary">{chosen.length === 0
          ? <>Tools: <strong>none</strong>. The workflow gives this Agent no tool: the host sends it the values wired to its inputs, and its answer writes only its outputs, through the outcome it answers. The model's CLI runs in an empty scratch folder; whether that session is read-only depends on the provider (codex and antigravity make it read-only; opencode applies its own permission rules). The only tools it can be given are the host's read-only source tools{offered.length ? " below" : ""}.</>
          : <>Tools: <strong>{chosen.join(", ")}</strong>, run by the host (never by the model) on {reads.length ? <strong>{reads.join(", ")}</strong> : "no collection yet"}{opts?.maxToolCalls ? `, at most ${opts.maxToolCalls} calls per answer` : ""}. The model's own session still runs in an empty scratch folder (read-only for codex and antigravity; opencode applies its own permission rules there).</>}</div>
        {optsDown?.("ncv-agent-tools-error", "The tools this host offers")}
        {offered.map((t) => (
          <label key={t.name} className="ncv-line small" title={t.doc}>
            <input type="checkbox" checked={chosen.includes(t.name)} disabled={ro} data-testid={`ncv-agent-tool-${tid(t.name)}`}
              onChange={(e) => edit((s) => { const was = listOf(s.tools).filter((x) => x !== t.name), now = e.target.checked ? [...was, t.name] : was;
                s.tools = offered.map((o) => o.name).filter((n) => now.includes(n)).concat(now.filter((n) => !offered.some((o) => o.name === n)));
                if (!s.tools.length) delete s.access; })} />
            <code>{t.name}</code> <span className={t.readOnly === false ? "error-text" : "muted"}>— {t.doc}{t.readOnly === false ? "" : " (read-only, run by the host)"}</span>
          </label>))}
        {chosen.length > 0 && <div className="small" data-testid="ncv-agent-sources">Source collections it may read:
          {collections.map((c) => (
            <label key={c} className="ncv-line">
              <input type="checkbox" checked={reads.includes(c)} disabled={ro} data-testid={`ncv-agent-source-${tid(c)}`}
                onChange={(e) => edit((s) => { const cur = listOf(objOf<unknown>(s.access).sources).filter((x) => x !== c); s.access = { ...objOf<unknown>(s.access), sources: e.target.checked ? [...cur, c] : cur }; })} />
              <code>{c}</code>{opts && !hostCols.includes(c) && <span className="error-text" data-testid="ncv-agent-source-missing"> not configured on this host: a live run is refused</span>}
            </label>))}
          {opts && hostCols.length === 0 && <div className="muted" data-testid="ncv-agent-no-sources">This host configures no source collection (<code>[workflows.sources]</code> in config.toml), so the source tools have nothing to read here.</div>}
        </div>}
        {notOffered.length > 0 && <div className="small muted" data-testid="ncv-agent-not-offered">Not offered: {notOffered.join(", ")}. Each would need an approval a workflow Agent cannot ask for; use a Team for such work.</div>}
        <div className="small muted">Grants: none. An Agent placed in a workflow can never widen what the workflow may read or do: the host policy may revoke a tool, and each call is checked and recorded in the run.</div>
        {at(".tools")}
        {at(".access")}
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="ncv-agent-inputs">
        <legend>Inputs (typed ports: wire each below)</legend>
        {!isObj(spec.inputs) && spec.inputs !== undefined && <span className="small error-text" data-testid="ncv-agent-inputs-malformed">inputs is <code>{show(spec.inputs)}</code>, not a map of ports: adding an input replaces it.</span>}
        {ins.map(([port, p0]) => { const p = portOf(p0), ty = typeof p.type === "string" ? p.type : ""; return (
          <span key={port} className="ncv-line" data-testid="ncv-agent-input" data-port={port}>
            <Pick label={<code>{port}</code>} test={`ncv-agent-in-type-${tid(port)}`} value={ty} disabled={ro} none={ty ? false : "— choose a type —"} options={types.map((t) => ({ value: t }))} onChange={(v) => edit((s) => { const m = objOf<unknown>(s.inputs); s.inputs = { ...m, [port]: { ...portOf(m[port]), type: v } } as AgentSpec["inputs"]; })} />
            <label className="ncv-line small"><input type="checkbox" checked={p.required !== false} disabled={ro} onChange={(e) => edit((s) => { const m = objOf<unknown>(s.inputs), q: Record<string, unknown> = { ...portOf(m[port]) }; if (e.target.checked) delete q.required; else q.required = false; s.inputs = { ...m, [port]: q } as AgentSpec["inputs"]; })} data-testid={`ncv-agent-in-required-${tid(port)}`} /> required</label>
            <button className="btn" disabled={ro} aria-label={`Remove the input ${port}`} onClick={() => edit((s, d) => { const m = { ...objOf<unknown>(s.inputs) }; delete m[port]; s.inputs = m as AgentSpec["inputs"]; for (const u of nodesOf(d)) if (isObj(u.node.in)) delete u.node.in[port]; })} data-testid={`ncv-agent-in-remove-${tid(port)}`}>Remove</button>
            {at(`.inputs.${port}`)}
          </span>); })}
        <AddField label="New input" test="ncv-agent-in" placeholder="port name" disabled={ro || !inNew} onAdd={(name) => edit((s) => {
          const m = objOf<unknown>(s.inputs);
          if (!ID.test(name) || has(m, name)) return `${name} is not a free input name`;
          s.inputs = { ...m, [name]: { type: inNew } } as AgentSpec["inputs"];
        })}>{pickType(inType, setInType, "ncv-agent-in-new-type", "input")}</AddField>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="ncv-agent-outputs">
        <legend>Outputs (typed ports: each node writes its own data node)</legend>
        {!isObj(spec.outputs) && spec.outputs !== undefined && <span className="small error-text" data-testid="ncv-agent-outputs-malformed">outputs is <code>{show(spec.outputs)}</code>, not a map of ports: adding an output replaces it.</span>}
        {outs.map(([port, p0]) => { const ty = typeof portOf(p0).type === "string" ? String(portOf(p0).type) : ""; return (
          <span key={port} className="ncv-line" data-testid="ncv-agent-output" data-port={port}>
            <Pick label={<code>{port}</code>} test={`ncv-agent-out-type-${tid(port)}`} value={ty} disabled={ro} none={ty ? false : "— choose a type —"} options={types.map((t) => ({ value: t }))}
              onChange={(v) => edit((s, d) => { s.outputs = { ...objOf<unknown>(s.outputs), [port]: { type: v } } as AgentSpec["outputs"]; for (const u of nodesOf(d)) { const did = u.node.out?.[port]; const rec = did ? scopeAt(d, u.loop).data[did] : undefined; if (rec) rec.type = v; } })} />
            <button className="btn" disabled={ro} aria-label={`Remove the output ${port}`} onClick={() => edit((s, d) => {
              const m = { ...objOf<unknown>(s.outputs) }; delete m[port]; s.outputs = m as AgentSpec["outputs"];
              const ocs = objOf<unknown>(s.outcomes);
              s.outcomes = Object.fromEntries(Object.entries(ocs).map(([k, v]) => [k, Array.isArray(v) ? v.filter((x) => x !== port) : v])) as AgentSpec["outcomes"];
              for (const u of nodesOf(d)) {
                const did = u.node.out?.[port];
                if (!did) continue;
                delete u.node.out![port];
                if (!refsOf(d, did).length) delete scopeAt(d, u.loop).data[did];
              }
            })} data-testid={`ncv-agent-out-remove-${tid(port)}`}>Remove</button>
            {at(`.outputs.${port}`)}
          </span>); })}
        <AddField label="New output (creates its data node on each node of this Agent)" test="ncv-agent-out" placeholder="port name" disabled={ro || !outNew} onAdd={(name) => edit((s, d) => {
          const m = objOf<unknown>(s.outputs);
          if (!ID.test(name) || has(m, name)) return `${name} is not a free output name`;
          s.outputs = { ...m, [name]: { type: outNew } } as AgentSpec["outputs"];
          const ocs = objOf<unknown>(s.outcomes), keys = Object.keys(ocs);
          if (keys.length === 1 && Array.isArray(ocs[keys[0]])) s.outcomes = { ...ocs, [keys[0]]: [...listOf(ocs[keys[0]]), name] } as AgentSpec["outcomes"];
          const taken = dataIds(d);
          for (const u of nodesOf(d)) { const did = uid(taken, name); scopeAt(d, u.loop).data[did] = { type: outNew }; u.node.out = { ...(u.node.out ?? {}), [name]: did }; }
        })}>{pickType(outType, setOutType, "ncv-agent-out-new-type", "output")}</AddField>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="ncv-agent-outcomes">
        <legend>Outcomes (the Agent answers one; each writes the outputs it ticks, and routes below)</legend>
        {!isObj(spec.outcomes) && spec.outcomes !== undefined && <span className="small error-text" data-testid="ncv-agent-outcomes-malformed">outcomes is <code>{show(spec.outcomes)}</code>, not a map of outcomes: adding an outcome replaces it.</span>}
        {outcomes.map(([oc, ports]) => (
          <span key={oc} className="ncv-line" data-testid="ncv-agent-outcome" data-outcome={oc}>
            <strong className="small">{oc}</strong>
            {!Array.isArray(ports) && <span className="small error-text" data-testid="ncv-agent-outcome-malformed"> writes <code>{show(ports)}</code>, not a list of outputs: ticking an output replaces it</span>}
            {outs.map(([port]) => (
              <label key={port} className="ncv-line small"><input type="checkbox" checked={Array.isArray(ports) && ports.includes(port)} disabled={ro}
                onChange={(e) => edit((s) => { const m = objOf<unknown>(s.outcomes), cur = listOf(m[oc]).filter((x) => x !== port); s.outcomes = { ...m, [oc]: e.target.checked ? [...cur, port] : cur } as AgentSpec["outcomes"]; })} data-testid={`ncv-agent-writes-${tid(oc)}-${tid(port)}`} /> {port}</label>
            ))}
            <button className="btn" disabled={ro || outcomes.length < 2} aria-label={`Remove the outcome ${oc}`} onClick={() => edit((s, d) => { const m = { ...objOf<unknown>(s.outcomes) }; delete m[oc]; s.outcomes = m as AgentSpec["outcomes"]; for (const u of nodesOf(d)) if (isObj(u.node.next)) delete u.node.next[oc]; })} data-testid={`ncv-agent-outcome-remove-${tid(oc)}`}>Remove</button>
            {at(`.outcomes.${oc}`)}
          </span>
        ))}
        <AddField label="New outcome" test="ncv-agent-outcome" placeholder="outcome (lower case)" disabled={ro} onAdd={(name) => edit((s) => {
          const m = objOf<unknown>(s.outcomes);
          if (!OUTCOME.test(name) || name === "end" || name === "timeout" || has(m, name)) return `${name} is not a free outcome: lower-case letters, digits and _, not end or timeout`;
          s.outcomes = { ...m, [name]: [] } as AgentSpec["outcomes"];
        })} />
        {at(".outcomes", true)}
      </fieldset>
      {users.length > 1 && <button className="btn" disabled={ro} onClick={() => edit((s, d) => {
        const nid = uid(new Set(Object.keys(agentsOf(d))), id);
        d.agents = { ...agentsOf(d), [nid]: clone(s) };
        const m = nodeAt(d, path);
        if (m) { m.handler = AGENT_HANDLER + nid; m.role = AGENT_ROLE + nid; }
      })} data-testid="ncv-agent-split" title="Copy this Agent for this node only: later changes leave the other nodes as they are">Make a separate Agent for {leaf(path)}</button>}
    </div>
  );
}
/** The returns of a schema-4 workflow (what a caller routes): the statuses of its End handler. */
function ReturnsField({ ed, statuses, ro }: { ed: Editor; statuses?: string[]; ro: boolean }) {
  const cur = Array.isArray(ed.def.returns) ? ed.def.returns : [];
  const [text, setText] = useState(cur.join(", "));
  useEffect(() => setText(cur.join(", ")), [cur.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  const set = (rs: string[]) => ed.commit({ ...ed.def, returns: [...new Set(rs.filter(Boolean))] });
  const derived = statuses ?? [];
  const same = derived.length === cur.length && derived.every((x, i) => x === cur[i]);
  return (
    <fieldset className="wf-fieldset" data-testid="ncv-returns" data-returns={cur.join(",")}>
      <legend>Returns (the outcomes a caller of this workflow routes)</legend>
      <span className="ncv-line">
        <input value={text} disabled={ro} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); set(text.split(",").map((x) => x.trim())); } }}
          aria-label="Returns, comma separated" spellCheck={false} data-testid="ncv-returns-input" />
        <button className="btn" disabled={ro || text.split(",").map((x) => x.trim()).filter(Boolean).join(",") === cur.join(",")} onClick={() => set(text.split(",").map((x) => x.trim()))} data-testid="ncv-returns-apply">Apply</button>
        <button className="btn" disabled={ro || !derived.length || same} onClick={() => set(derived)} data-testid="ncv-returns-derive" title="Use the statuses the End handler declares">Use the End's statuses</button>
      </span>
      <span className="small muted">{derived.length ? `The End handler returns ${derived.join(", ")}; the returns must be exactly these.` : "The End handler declares no statuses."}</span>
    </fieldset>
  );
}
function NodeInspector({ ed, reg, path, ro, problems, askDelete, onCommitted }: { ed: Editor; reg: NRegistry; path: string; ro: boolean; problems: Problem[]; askDelete: (target: string) => void; onCommitted: (revision: number, text: string) => Promise<void> }) {
  const capi = useContext(CanvasApiContext);
  const def = ed.def, n = nodeAt(def, path);
  const [type, setType] = useState("");
  if (!n) return null;
  const openSkill = capi.openSkill ?? (capi.library ? (r: BoundSite) => openSkillPackage(boundSkillId({ host: "local", ...r, returnTo: `wf:${r.workflow}` })) : null);
  const loop = parentOf(path), id = leaf(path), kind = String(n.kind), p = portsOf(n, reg), outer = loop ? nodeAt(def, loop) : undefined;
  const configureEnd = kind === "end" && !n.handler && capi.host?.ownBar && !loop && def.schemaVersion === 4;
  const h = n.handler ? reg.handlers.find((x) => x.name === n.handler) : undefined;
  const placed = kind === "agent" ? placedId(n.handler) : null;
  const all = dataList(def), index = dataIndex(def);
  const opt = (ds: DataEnt[], want?: string) => ds.map((d) => ({ value: d.id, label: `${d.id} (${d.rec.type})${want && want !== d.rec.type ? ` — not ${want}` : ""}`, disabled: !!want && want !== d.rec.type }));
  const readable = all.filter((d) => inside(d.scope, loop)), own = all.filter((d) => d.scope === loop), body = all.filter((d) => d.scope === path);
  const peers = peersOf(def, loop).filter(([k]) => k !== id), bodyNodes = peersOf(def, path);
  const nodeOpts = (ns: [string, NNode][], only?: string) => ns.filter(([, m]) => !only || m.kind === only).map(([k, m]) => ({ value: k, label: `${k} (${m.kind})` }));
  const change = (f: (m: NNode, d: WDef) => void | string) => {
    const d = clone(def), m = nodeAt(d, path);
    if (!m) return;
    const err = f(m, d);
    ed.run(typeof err === "string" ? { error: err } : { def: d });
  };
  const where = problems.map((x) => ({ x, w: whereOf(x) })).filter((q) => q.w.node === path);
  const portProblems = (port: string) => where.filter((q) => q.w.port === port).map((q, i) => <span key={i} className="error-text small" role="alert" data-testid={`ncv-in-problem-${tid(port)}`}>⚠ {q.x.message}</span>);
  const types = Object.keys(reg.types);
  const newType = type && has(reg.types, type) ? type : types[0] ?? "";
  const typePick = <select value={newType} onChange={(e) => setType(e.target.value)} aria-label="Type of the new data node" data-testid="ncv-new-type">{types.map((t) => <option key={t}>{t}</option>)}</select>;
  const reasons = kind === "loop" ? reasonsOf(n) : [], results = Object.keys(isObj(n.out) ? n.out : {});
  const dests = [...new Set([...bodyNodes.flatMap(([, m]) => Object.values(isObj(m.next) ? m.next : {}).map(routeOf).filter((r) => r.kind === "repeat").map((r) => r.target)),
    ...Object.values(n.slots ?? {}).flatMap((s) => Object.keys(isObj(s?.feedback) ? s.feedback : {}))])];
  const branch = kind === "merge" && n.branch ? peersOf(def, loop).find(([k]) => k === n.branch)?.[1] : undefined;
  const cases = kind === "merge" ? [...new Set([...Object.keys(isObj(branch?.next) ? branch.next : {}), ...Object.keys(isObj(n.cases) ? n.cases : {})])] : [];
  const resolved = !!ed.saved && !ed.edited && !!nodeAt(ed.saved, path);
  return (
    <div className="agentsys-form ncv-inspector" data-testid="ncv-node-inspector" data-node={path} data-kind={kind}>
      {configureEnd ? <Pick label="Configure End" test="as-configure-end" value="" disabled={ro} none="Choose a result…"
        options={reg.handlers.filter((x) => x.kind === "end").map((x) => ({ value: x.name, label: x.title || x.name }))}
        onChange={(v) => { if (v) ed.run(place(def, reg, v, "", path)); }} />
        : <h4>{ICON[kind] ?? "◻"} {path} <span className="muted small">{kind === "workflowAgent" ? callLabel(n, capi) : CONTROL[kind] ?? kind}{n.handler && nameOf(reg, capi, n.handler) ? ` · ${nameOf(reg, capi, n.handler)}` : ""}</span></h4>}
      {where.filter((q) => !q.w.port).map((q, i) => <div key={i} className="error-text small" role="alert" data-testid="ncv-node-problem">⚠ {q.x.message}{q.x.repair ? ` — ${q.x.repair}` : ""}</div>)}
      <NameField value={id} label="Node id (label)" test="ncv-name" disabled={ro} hint="Renaming is an executable change: the id is renamed in the entry, every route, feedback mapping and paired node, and saved as a new revision."
        onRename={(to) => { const r = renameNode(def, ed.layout, path, to); if (ed.run(r) && "path" in r) ed.select(r.path); }} />
      {kind === "workflowAgent" ? <CallInspector ed={ed} path={path} ro={ro} onCommitted={onCommitted} />
        : placed !== null ? <AgentForm key={`${ed.stamp}:agent:${placed}`} ed={ed} reg={reg} id={placed} path={path} ro={ro} problems={problems} />
        : h ? <div className="small">{h.title} <span className="muted">({h.kind} handler of {reg.release}{h.doc ? `: ${h.doc}` : ""})</span></div>
        : n.handler ? <div className="small error-text">The release {reg.release} registers no handler {isMachineId(n.handler) ? (nameOf(reg, capi, n.handler) ?? "of this name (see Technical details)") : <code>{n.handler}</code>}.</div>
        : configureEnd ? null
        : kind === "end" ? <div className="small muted">Unconfigured End. Choose an End stencil in the palette to set its handler.</div>
          : <div className="small muted">Control node: no handler, role or Skill — the host runs this {CONTROL[kind] ?? kind} itself.</div>}
      {kind === "agent" && (isMachineId(n.role) || isMachineId(n.skill)
        ? <div className="small">Skill {nameOf(reg, capi, n.skill) ?? (n.skill ? "pinned by this Agent" : "—")}</div>
        : <div className="small">role <code>{n.role ?? "—"}</code> · Skill <code>{n.skill ?? "—"}</code></div>)}
      <TechDetails test="ncv-node-tech" rows={[["Handler", n.handler], ["Role", n.role], ["Skill", n.skill]].filter(([, v]) => isMachineId(v)) as [string, string][]} />
      {kind === "agent" && openSkill && (resolved
        ? <button className="btn" onClick={() => openSkill({ workflow: ed.id, revision: ed.saved!.revision, nodePath: path.split("/") })} data-testid="ncv-open-skill">Open bound Skill</button>
        : <div className="small muted" data-testid="ncv-skill-unresolved">unsaved graph: no resolved binding — save a revision to open the bound Skill</div>)}
      {capi.library && placed === null && (kind === "agent" || kind === "task" || kind === "workflowAgent") && ed.def.schemaVersion === 4 && <ImplementationChoice key={`${ed.stamp}:${path}`} ed={ed} path={path} kind={kind} ro={ro} onCommitted={onCommitted} />}
      {kind === "end" && !loop && ed.def.schemaVersion === 4 && !configureEnd && <ReturnsField ed={ed} statuses={h?.statuses} ro={ro} />}
      {kind === "decision" && <Pick label="Comparison (left ? right)" test="ncv-op" value={n.op ?? ""} disabled={ro} none={false} options={Object.entries(OPS).map(([value, label]) => ({ value, label }))} onChange={(v) => change((m) => { m.op = v; })} />}
      {kind === "loop" && <>
        <Pick label="Entry (first body node of each iteration)" test="ncv-loop-entry" value={n.entry ?? ""} disabled={ro} none="— none —" options={nodeOpts(bodyNodes)} onChange={(v) => change((m) => { m.entry = v; })} />
        <label>Max iterations (the budget: reaching it exits as {BUDGET})
          <input type="number" min={1} value={n.maxIterations ?? ""} disabled={ro} onChange={(e) => { const v = Number(e.target.value); if (e.target.value && Number.isFinite(v)) change((m) => { m.maxIterations = v; }); }} data-testid="ncv-loop-max" />
        </label>
        <Pick label="Iteration counter (body data)" test="ncv-loop-iteration" value={n.iteration ?? ""} disabled={ro} none="— none —" options={opt(body)} onChange={(v) => change((m) => { if (v) m.iteration = v; else delete m.iteration; })} />
        <fieldset className="wf-fieldset" data-testid="ncv-slots">
          <legend>Slots: values carried from one iteration to the next</legend>
          {Object.entries(n.slots ?? {}).map(([s, slot]) => (
            <fieldset key={s} className="wf-fieldset" data-testid="ncv-slot" data-slot={s}>
              <legend>slot {s}</legend>
              <NameField value={s} label="Name" test={`ncv-slot-name-${tid(s)}`} disabled={ro} onRename={(to) => change((m) => { if (!ID.test(to) || has(m.slots, to)) return `${to} is not a free slot name`; rekey(m.slots!, s, to); })} />
              <Pick label={`Initial value (read on entering ${id})`} test={`ncv-slot-initial-${tid(s)}`} value={slot.initial ?? ""} disabled={ro} options={opt(readable)}
                onChange={(v) => ed.run(v ? connect(def, reg, v, path, `slots.${s}`) : { def: disconnect(def, path, `slots.${s}`) })} />
              {portProblems(`slots.${s}`)}
              <Pick label="Current value (the body reads this data node)" test={`ncv-slot-current-${tid(s)}`} value={slot.current ?? ""} disabled={ro} none="— none —" options={opt(body)} onChange={(v) => change((m) => { m.slots![s].current = v; })} />
              {dests.map((dest) => (
                <Pick key={dest} label={`↺ Feedback when the body repeats at ${dest}`} test={`ncv-slot-feedback-${tid(s)}-${tid(dest)}`} value={slot.feedback?.[dest] ?? ""} disabled={ro} none="— no feedback —" options={opt(body)}
                  onChange={(v) => change((m) => { const f = { ...(m.slots![s].feedback ?? {}) }; if (v) f[dest] = v; else delete f[dest]; m.slots![s].feedback = f; })} />
              ))}
              {dests.length === 0 && <div className="small muted">No body route repeats yet: a feedback is chosen per repeat destination.</div>}
              <button className="btn" disabled={ro} onClick={() => change((m) => { delete m.slots![s]; })} data-testid={`ncv-slot-remove-${tid(s)}`}>Remove slot {s}</button>
            </fieldset>
          ))}
          <AddField label="New slot (its current value becomes a body data node of the initial value's type)" test="ncv-slot" placeholder="slot name" disabled={ro}
            onAdd={(name) => change((m, d) => {
              if (!ID.test(name) || has(m.slots, name)) return `${name} is not a free slot name`;
              const cur = uid(dataIds(d), "current");
              m.data = { ...(m.data ?? {}), [cur]: { type: newType } };
              m.slots = { ...(m.slots ?? {}), [name]: { initial: "", current: cur, feedback: {} } };
            })}>{typePick}</AddField>
        </fieldset>
        <fieldset className="wf-fieldset" data-testid="ncv-results">
          <legend>Result ports (out): what the Loop publishes to the outside</legend>
          {results.map((port) => (
            <span key={port} className="ncv-line">
              <Pick label={`${port} →`} test={`ncv-result-${tid(port)}`} value={n.out?.[port] ?? ""} disabled={ro} options={opt(own)} onChange={(v) => change((m) => { m.out = { ...(m.out ?? {}), [port]: v }; })} />
              {port !== REASON && <button className="btn" disabled={ro} aria-label={`Remove the result port ${port}`} onClick={() => change((m) => { delete m.out![port]; for (const pub of Object.values(m.publish ?? {})) delete pub[port]; })} data-testid={`ncv-result-remove-${tid(port)}`}>Remove</button>}
            </span>
          ))}
          <div className="small muted">The port <code>{REASON}</code> carries the exit reason; every other port is published by each exit below.</div>
          <AddField label="New result port (creates its outer data node)" test="ncv-result" placeholder="port name" disabled={ro}
            onAdd={(name) => change((m, d) => {
              if (!ID.test(name) || has(m.out, name)) return `${name} is not a free result port name`;
              const did = uid(dataIds(d), name);
              scopeAt(d, loop).data[did] = { type: newType };
              m.out = { ...(m.out ?? {}), [name]: did };
            })}>{typePick}</AddField>
        </fieldset>
        <fieldset className="wf-fieldset" data-testid="ncv-exits">
          <legend>Exits: reason → publication → outer destination</legend>
          {reasons.map((r) => (
            <fieldset key={r} className="wf-fieldset" data-testid="ncv-exit" data-reason={r}>
              <legend>⇥ exit {r}{r === BUDGET ? " (mandatory: the budget ran out)" : ""}</legend>
              {r !== BUDGET && <NameField value={r} label="Reason" test={`ncv-exit-name-${tid(r)}`} disabled={ro} onRename={(to) => change((m) => {
                if (!ID.test(to) || reasonsOf(m).includes(to)) return `${to} is not a free exit reason`;
                if (has(m.publish, r)) rekey(m.publish!, r, to);
                if (has(m.next, r)) rekey(m.next!, r, to);
                for (const b of Object.values(m.nodes ?? {})) for (const x of Object.values(isObj(b.next) ? b.next : {})) if (isObj(x) && x.exit === r) x.exit = to;
              })} />}
              {results.filter((port) => port !== REASON).map((port) => (
                <Pick key={port} label={`Publishes ${port} from`} test={`ncv-publish-${tid(r)}-${tid(port)}`} value={n.publish?.[r]?.[port] ?? ""} disabled={ro} none="— nothing (incomplete) —" options={opt(body)}
                  onChange={(v) => change((m) => { const pub = { ...(m.publish?.[r] ?? {}) }; if (v) pub[port] = v; else delete pub[port]; m.publish = { ...(m.publish ?? {}), [r]: pub }; })} />
              ))}
              <Pick label="Then continues at" test={`ncv-exit-next-${tid(r)}`} value={routeOf(n.next?.[r]).target} disabled={ro} none="— nowhere yet —" options={nodeOpts(peers)} onChange={(v) => ed.run(setRoute(def, path, r, v ? "node" : "none", v))} />
              {r !== BUDGET && <button className="btn" disabled={ro} onClick={() => change((m) => {
                delete m.publish?.[r]; delete m.next?.[r];
                for (const b of Object.values(m.nodes ?? {})) for (const [oc, x] of Object.entries(isObj(b.next) ? b.next : {})) if (isObj(x) && x.exit === r) { if (b.kind === "branch") b.next![oc] = { node: "" }; else delete b.next![oc]; }
              })} data-testid={`ncv-exit-remove-${tid(r)}`}>Remove exit {r}</button>}
            </fieldset>
          ))}
          <AddField label="New exit" test="ncv-exit" placeholder="reason" disabled={ro} onAdd={(name) => change((m) => { if (!ID.test(name) || reasonsOf(m).includes(name)) return `${name} is not a free exit reason`; addExit(m, name); })} />
        </fieldset>
      </>}
      {kind === "merge" && <>
        <Pick label="Matching Branch (its cases meet here)" test="ncv-merge-branch" value={n.branch ?? ""} disabled={ro} none="— none —" options={nodeOpts(peers, "branch")}
          onChange={(v) => change((m, d) => { m.branch = v; const b = peersOf(d, loop).find(([k]) => k === v)?.[1]; m.cases = Object.fromEntries(Object.keys(isObj(b?.next) ? b.next : {}).map((c) => [c, m.cases?.[c] ?? {}])); })} />
        {cases.map((c) => (
          <fieldset key={c} className="wf-fieldset" data-testid="ncv-merge-case" data-case={c}>
            <legend>case {c} → inputs</legend>
            {results.filter((port) => port !== "completion").map((port) => (
              <Pick key={port} label={`${port} from`} test={`ncv-merge-${tid(c)}-${tid(port)}`} value={n.cases?.[c]?.[port] ?? ""} disabled={ro} options={opt(readable)}
                onChange={(v) => change((m) => { const row = { ...(m.cases?.[c] ?? {}) }; if (v) row[port] = v; else delete row[port]; m.cases = { ...(m.cases ?? {}), [c]: row }; })} />
            ))}
            {results.every((port) => port === "completion") && <div className="small muted">Control only: this case carries no data (the Merge commits <code>completion</code>).</div>}
          </fieldset>
        ))}
        <AddField label="New merged port (each case maps a value to it)" test="ncv-merge-port" placeholder="port name" disabled={ro}
          onAdd={(name) => change((m, d) => {
            if (!ID.test(name) || has(m.out, name)) return `${name} is not a free port name`;
            // the first merged value replaces the control-only `completion` (a Merge carrying data has no completion)
            const done = m.out?.completion;
            if (done !== undefined) { delete m.out!.completion; if (done && !refsOf(d, done).length) delete scopeAt(d, loop).data[done]; }
            const did = uid(dataIds(d), name); scopeAt(d, loop).data[did] = { type: newType }; m.out = { ...(m.out ?? {}), [name]: did };
          })}>{typePick}</AddField>
      </>}
      {kind === "fork" && <>
        <Pick label="Matching Join (where the arms meet)" test="ncv-fork-join" value={n.join ?? ""} disabled={ro} none="— none —" options={nodeOpts(peers, "join")} onChange={(v) => change((m) => { m.join = v; })} />
        <fieldset className="wf-fieldset" data-testid="ncv-arms">
          <legend>Arms (each runs to the Join)</legend>
          {(n.arms ?? []).map((a) => (
            <span key={a.id} className="ncv-line">
              <Pick label={`arm ${a.id} starts at`} test={`ncv-arm-node-${tid(a.id)}`} value={a.node} disabled={ro} none="— nowhere yet —" options={nodeOpts(peers)} onChange={(v) => ed.run(setRoute(def, path, `arm:${a.id}`, v ? "node" : "none", v))} />
              <button className="btn" disabled={ro} aria-label={`Remove the arm ${a.id}`} onClick={() => change((m) => { m.arms = (m.arms ?? []).filter((x) => x.id !== a.id); })} data-testid={`ncv-arm-remove-${tid(a.id)}`}>Remove</button>
            </span>
          ))}
          <AddField label="New arm" test="ncv-arm" placeholder="arm id" disabled={ro} onAdd={(name) => change((m) => { if (!ID.test(name) || (m.arms ?? []).some((a) => a.id === name)) return `${name} is not a free arm id`; m.arms = [...(m.arms ?? []), { id: name, node: "" }]; })} />
        </fieldset>
      </>}
      {kind === "join" && <Pick label="Matching Fork" test="ncv-join-fork" value={n.fork ?? ""} disabled={ro} none="— none —" options={nodeOpts(peers, "fork")} onChange={(v) => change((m) => { m.fork = v; })} />}
      {kind !== "loop" && kind !== "fork" && (p.ins.length > 0 || kind === "join") && (
        <fieldset className="wf-fieldset" data-testid="ncv-inputs">
          <legend>● Inputs (data connections)</legend>
          {p.ins.map((x) => (
            <span key={x.name} className="ncv-stack">
              <Pick label={<span>{x.name}{x.type ? <span className="muted"> ({x.type})</span> : null}{x.required ? <span className="dat-tag">required</span> : <span className="dat-tag">optional</span>}</span>} test={`ncv-in-${tid(x.name)}`}
                value={boundTo(n, x.name) ?? ""} disabled={ro} options={opt(readable.filter((d) => !Object.values(n.out ?? {}).includes(d.id)), x.type)}
                onChange={(v) => ed.run(v ? connect(def, reg, v, path, x.name) : { def: disconnect(def, path, x.name) })} />
              {portProblems(x.name)}
            </span>
          ))}
          {kind === "join" && <AddField label="New input (a value an arm produced)" test="ncv-join-in" placeholder="port name" disabled={ro} onAdd={(name) => change((m) => { if (!ID.test(name) || has(m.in, name)) return `${name} is not a free port name`; m.in = { ...(m.in ?? {}), [name]: "" }; })} />}
        </fieldset>
      )}
      {kind !== "loop" && p.outs.length > 0 && (
        <fieldset className="wf-fieldset" data-testid="ncv-outputs">
          <legend>■ Outputs (each port has its own data node)</legend>
          {p.outs.map((x) => (
            <span key={x.name} className="ncv-line">
              <Pick label={<span>{x.name}{x.type ? <span className="muted"> ({x.type})</span> : null} →</span>} test={`ncv-out-${tid(x.name)}`} value={n.out?.[x.name] ?? ""} disabled={ro} none="— no data node —" options={opt(own, x.type)}
                onChange={(v) => change((m) => { const o = { ...(m.out ?? {}) }; if (v) o[x.name] = v; else delete o[x.name]; m.out = o; })} />
              {n.out?.[x.name] && index.has(n.out[x.name]) && <button className="btn" aria-label={`Select the data node ${n.out[x.name]}`} onClick={() => ed.select(`data:${index.get(n.out![x.name])!.key}`)} data-testid={`ncv-out-open-${tid(x.name)}`}>Open</button>}
              {kind === "merge" && x.name !== "completion" && <button className="btn" disabled={ro} aria-label={`Remove the port ${x.name}`} onClick={() => change((m, d) => {
                delete m.out![x.name]; for (const c of Object.values(m.cases ?? {})) delete c[x.name];
                if (!Object.keys(m.out!).length) { const did = uid(dataIds(d), "completion"); scopeAt(d, loop).data[did] = { type: "Completion" }; m.out!.completion = did; }  // control only again
              })}>Remove</button>}
            </span>
          ))}
        </fieldset>
      )}
      {kind !== "loop" && kind !== "fork" && kind !== "end" && (
        <fieldset className="wf-fieldset" data-testid="ncv-routes">
          <legend>▶ Routes (control): outcome → what runs next</legend>
          {p.outcomes.map((oc) => {
            const r = routeOf(n.next?.[oc]);
            const targets = r.kind === "exit" ? [...reasonsOf(outer ?? { kind: "loop" }).map((x) => ({ value: x, label: `exit ${x}` })), { value: "+", label: "＋ a new exit" }]
              : nodeOpts(r.kind === "repeat" ? peersOf(def, loop) : peers);
            const first = (k: string) => (k === "exit" ? reasonsOf(outer ?? { kind: "loop" }).find((x) => x !== BUDGET) ?? "" : k === "none" ? "" : (k === "repeat" ? outer?.entry : "") || nodeOpts(peers)[0]?.value || "");
            return (
              <span key={oc} className="ncv-stack" data-testid="ncv-route" data-outcome={oc}>
                <span className="ncv-line">
                  <Pick label={`${oc}:`} test={`ncv-route-kind-${tid(oc)}`} value={r.kind} disabled={ro} none={false}
                    options={[{ value: "none", label: "— not routed —" }, { value: "node", label: "node (continue)" }, ...(outer ? [{ value: "repeat", label: "repeat ↺ (next iteration)" }, { value: "exit", label: "exit ⇥ (leave the Loop)" }] : [])]}
                    onChange={(k) => { const t = first(k); if (k !== "none" && k !== "exit" && !t) ed.say({ text: `There is no other node to route ${oc} to yet`, error: true }); else ed.run(setRoute(def, path, oc, k as "node", t)); }} />
                  {r.kind !== "none" && <Pick label={r.kind === "exit" ? "reason" : r.kind === "repeat" ? "restart at" : "target"} test={`ncv-route-target-${tid(oc)}`} value={r.target} disabled={ro} none={false} options={targets}
                    onChange={(v) => ed.run(setRoute(def, path, oc, r.kind, v === "+" ? "" : v))} />}
                  {kind === "branch" && <button className="btn" disabled={ro} aria-label={`Remove the case ${oc}`} onClick={() => change((m) => { delete m.next?.[oc]; })} data-testid={`ncv-case-remove-${tid(oc)}`}>Remove</button>}
                </span>
                {where.filter((q) => q.w.outcome === oc).map((q, i) => <span key={i} className="error-text small" role="alert">⚠ {q.x.message}</span>)}
              </span>
            );
          })}
          {p.outcomes.length === 0 && <div className="small muted">No outcome{kind === "branch" ? ": add a case" : ""}.</div>}
          {kind === "branch" && <AddField label="New case (true / false for a Boolean selector, or every label of an enumeration)" test="ncv-case" placeholder="case" disabled={ro} onAdd={(name) => change((m) => { if (has(m.next, name)) return `The case ${name} exists`; m.next = { ...(m.next ?? {}), [name]: { node: "" } }; })} />}
        </fieldset>
      )}
      {!loop && kind !== "end" && <label className="wf-inline small"><input type="checkbox" checked={ed.marks.includes(path)} disabled={ro} onChange={() => ed.mark(path)} data-testid="ncv-mark" /> marked: for Group into Loop, Extract as Agent and Copilot (also Shift+ or Ctrl+click on the canvas, or drag a rectangle around nodes)</label>}
      <button className="btn danger" disabled={ro} onClick={() => askDelete(path)} data-testid="ncv-node-delete">Delete {path}…</button>
    </div>
  );
}

const resolveT = (reg: NRegistry, t: T | undefined): T => {
  let r: T = t ?? {};
  for (let i = 0; i < 10 && r.ref; i++) r = has(reg.types, r.ref) ? reg.types[r.ref] : {};
  return r;
};
/** The rows of a folded collection: it stays ONE data node on one port. A row is pinned on the canvas (layout only) or
    exposed to another consumer through a visible projection task (a new revision; access is checked by the server). */
function RowsPanel({ ed, reg, d, fixtures, onCommitted }: { ed: Editor; reg: NRegistry; d: DataEnt; fixtures: Fixture[]; onCommitted: (revision: number, text: string) => Promise<void> }) {
  const fields = fieldsOf(reg, d.rec.type).filter((f) => resolveT(reg, f.type).kind === "collection");
  const capi = useContext(CanvasApiContext);
  const [pick, setPick] = useState("");
  const [filter, setFilter] = useState("");
  const [row, setRow] = useState("");
  const [to, setTo] = useState("");
  const [res, setRes] = useState<{ key: string; added?: Added; error?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  if (fields.length === 0) return null;
  const field = fields.find((f) => f.id === pick) ?? fields[0];
  const key = resolveT(reg, field.type).key ?? "id";
  const source = d.rec.input ? [...fixtures].sort((a, b) => Number(b.workflow === ed.id) - Number(a.workflow === ed.id)).map((f) => ({ f, v: isObj(f.inputs) ? f.inputs[d.rec.input as string] : undefined }))
    .find((x) => isObj(x.v) && Array.isArray(x.v[field.id])) : undefined;
  const rows = source && isObj(source.v) ? (source.v[field.id] as unknown[]).filter(isObj) : [];
  const match = rows.filter((r) => String(r[key]).includes(filter.trim()));
  const dl = ed.layout.data?.[d.id] ?? {}, pinned = dl.pinned ?? [];
  const setPinned = (next: string[]) => ed.setLayout({ ...ed.layout, data: { ...(ed.layout.data ?? {}), [d.id]: { ...dl, pinned: next } } });
  const saved = ed.saved && !ed.edited ? ed.saved : null;
  const free = saved ? entries(saved).flatMap((e) => portsOf(e.node, reg).ins.filter((p) => !boundTo(e.node, p.name) && !p.name.startsWith("slots.")).map((p) => `${e.path}.${p.name}`)) : [];
  const theRow = pinned.includes(row) ? row : pinned[0] ?? "", consumer = free.includes(to) ? to : free[0] ?? "";
  const reqKey = `${field.id}|${theRow}|${consumer}`;
  const expose = async (dryRun: boolean) => {
    if (!saved) return;
    setBusy(true);
    try {
      const body = { source: d.id, field: field.id, row: theRow, consumer, revision: saved.revision, dryRun };
      const r = capi.expose ? await capi.expose(ed.id, body) : await post<{ definition: NativeDef; created: boolean; added: Added }>(`/workflows/${encodeURIComponent(ed.id)}/expose`, body);
      setRes({ key: reqKey, added: r.added });
      if (!dryRun) await onCommitted(r.definition.revision, `Revision ${r.definition.revision}: the row ${theRow} of ${d.id}.${field.id} is exposed to ${consumer} through the projection task ${r.added.node}.`);
    } catch (e) {
      setRes({ key: reqKey, error: errText(e) });
    } finally { setBusy(false); }
  };
  const shown = res?.key === reqKey ? res : null;
  return (
    <fieldset className="wf-fieldset" data-testid="ncv-rows" data-data={d.id}>
      <legend>Rows (the collection stays one data node on one port)</legend>
      <Pick label="Collection field" test="ncv-rows-field" value={field.id} none={false} options={fields.map((f) => ({ value: f.id, label: `${f.id}${f.visibility && f.visibility !== "public" ? ` 🔒 ${f.visibility} only` : ""}` }))} onChange={setPick} />
      <div className="small" data-testid="ncv-rows-count">{source ? `${rows.length} rows keyed by ${key} (fixture ${source.f.name})` : `No rows to list: ${field.visibility && field.visibility !== "public" ? `${field.id} is restricted (${field.visibility} only)` : "no fixture holds this input"}.`}</div>
      {rows.length > 0 && <label>Find a row<input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={`${key} contains…`} spellCheck={false} data-testid="ncv-rows-filter" /></label>}
      <ul className="ncv-list" data-testid="ncv-row-list">
        {match.slice(0, 8).map((r) => {
          const rid = String(r[key]), on = pinned.includes(rid);
          return (
            <li key={rid} data-testid="ncv-row" data-row={rid}>
              <code>{rid}</code> <span className="muted small">{cut(JSON.stringify(r), 40)}</span>
              <button className="btn small" aria-pressed={on} onClick={() => setPinned(on ? pinned.filter((x) => x !== rid) : [...pinned, rid])} data-testid="ncv-row-pin">{on ? "📌 Unpin" : "Pin"}</button>
            </li>
          );
        })}
        {match.length > 8 && <li className="muted small">… {match.length - 8} more: narrow the filter</li>}
      </ul>
      <div className="small" data-testid="ncv-pinned">Pinned (layout only, no new revision): {pinned.length ? pinned.map((x) => <code key={x}>{x} </code>) : "none"}</div>
      {(capi.library || capi.expose) && <fieldset className="wf-fieldset" data-testid="ncv-expose">
        <legend>Expose a pinned row to another consumer</legend>
        {!saved ? <div className="small muted">Exposing a row saves a new revision: publish (or discard) the unpublished graph first.</div> : <>
          <Pick label="Pinned row" test="ncv-expose-row" value={theRow} none={false} options={pinned.map((x) => ({ value: x }))} onChange={setRow} />
          <Pick label="Consumer (a free input port)" test="ncv-expose-consumer" value={consumer} none={false} options={free.map((x) => ({ value: x }))} onChange={setTo} />
          <span className="ncv-line">
            <button className="btn" disabled={busy || !theRow || !consumer} onClick={() => void expose(true)} data-testid="ncv-expose-preview">Preview</button>
            <button className="btn primary" disabled={busy || !shown?.added} onClick={() => void expose(false)} data-testid="ncv-expose-commit" title={shown?.added ? "Save a new revision with the projection task" : "Preview first"}>Commit as a new revision</button>
          </span>
          {!theRow && <div className="small muted">Pin a row first.</div>}
          {!consumer && <div className="small muted">No node of revision {saved.revision} has a free input port.</div>}
          {shown?.added && <div className="small" role="status" data-testid="ncv-expose-result">Preview (nothing saved yet): adds the projection task <code>{shown.added.node}</code> ({shown.added.handler}) with the literal <code>{shown.added.literal}</code> and the data node <code>{shown.added.data}</code> → <code>{shown.added.consumer}</code>. No port per row is created.</div>}
          {shown?.error && <div className="small error-text" role="alert" data-testid="ncv-expose-error">Refused — {shown.error}</div>}
        </>}
      </fieldset>}
    </fieldset>
  );
}

function DataProps({ ed, reg, dkey, ro, fixtures, askDelete, onCommitted, typedLiteral }: {
  typedLiteral: boolean;
  ed: Editor; reg: NRegistry; dkey: string; ro: boolean; fixtures: Fixture[]; askDelete: (target: string) => void; onCommitted: (revision: number, text: string) => Promise<void>;
}) {
  const def = ed.def, d = dataList(def).find((x) => x.key === dkey);
  const [lit, setLit] = useState<string | null>(null);
  if (!d) return null;
  const refs = refsOf(def, d.id), prod = refs.find((r) => r.write), cons = refs.filter((r) => !r.write);
  const origin = typeof d.rec.input === "string" ? "input" : has(d.rec, "literal") ? "literal" : "produced";
  const change = (f: (rec: DataRec, graph: WDef) => void) => { const c = clone(def); f(scopeAt(c, d.scope).data[d.id], c); ed.run({ def: c }); };
  // A text End's output format and its typed port must change in the same undoable edit.
  const producer = prod && nodeAt(def, prod.node);
  const textEnds = producer?.kind === "end" && prod?.port === "text" && typedLiteral
    ? reg.handlers.filter((h) => h.name === "core.text-end@1" || h.name.startsWith("core.document-") && h.name.endsWith("-end@1")) : [];
  const formatEnd = textEnds.some((h) => h.name === producer?.handler);
  const formats = textEnds.map((h) => ({ value: h.outputs![0].type, handler: h.name }));
  const free = entries(def).filter((e) => inside(d.scope, e.loop)).flatMap((e) => portsOf(e.node, reg).ins.filter((p) => !boundTo(e.node, p.name)).map((p) => ({ value: `${e.path}|${p.name}`, label: `${e.path}.${p.name}${p.type ? ` (${p.type})` : ""}`, disabled: !!p.type && p.type !== d.rec.type })));
  const literal = lit ?? (has(d.rec, "literal") ? JSON.stringify(d.rec.literal) : "");
  const mediaOf = (type: string) => reg.types[type]?.kind === "document" ? reg.types[type].mediaType : undefined;
  const mediaType = mediaOf(d.rec.type);
  const setLiteral = () => { if (lit == null) return; let v: unknown = lit; try { v = JSON.parse(lit); } catch { /* kept as text */ } change((rec) => { rec.literal = v; }); setLit(null); };
  return (
    <div className="agentsys-form ncv-inspector" data-testid="ncv-data-inspector" data-data={dkey}>
      <h4>▤ {d.id} <span className="muted small">data node{d.scope ? ` of the Loop ${d.scope}` : ""}</span></h4>
      <NameField value={d.id} label="Data id (label)" test="ncv-data-name" disabled={ro} hint="Renaming is an executable change: the id is renamed in every port, slot, feedback, publication and case that names it."
        onRename={(to) => { const r = renameData(def, ed.layout, dkey, to); if (ed.run(r) && "key" in r) ed.select(`data:${r.key}`); }} />
      <Pick label={formatEnd ? "Output format" : "Type"} test="ncv-data-type" value={d.rec.type} disabled={ro} none={false} options={formatEnd ? formats : Object.keys(reg.types).map((t) => ({ value: t }))} onChange={(v) => change((rec, graph) => {
        if (formatEnd && prod) nodeAt(graph, prod.node)!.handler = formats.find((f) => f.value === v)!.handler;
        const next = mediaOf(v);
        if (origin === "literal" && next) {
          if (typeof rec.literal === "string") rec.literal = { mediaType: next, text: rec.literal };
          else if (mediaType && rec.literal && typeof rec.literal === "object" && "text" in rec.literal) rec.literal = { ...rec.literal, mediaType: next };
        }
        rec.type = v;
      })} />
      {formatEnd && <div className="small muted">Changing the format also updates the End step. Its input stays Text.</div>}
      <Pick label="Origin" test="ncv-data-origin" value={origin} disabled={ro} none={false}
        options={[{ value: "produced", label: "produced by a node" }, { value: "input", label: "run input", disabled: !!d.scope }, { value: "literal", label: "literal (a constant)", disabled: !!d.scope }]}
         onChange={(v) => change((rec) => { if (v === "input") { rec.input = rec.input ?? d.id; delete rec.literal; } else if (v === "literal") { rec.literal = has(rec, "literal") ? rec.literal : mediaType ? { mediaType, text: "" } : ""; delete rec.input; } else { delete rec.input; delete rec.literal; } })} />
      {origin === "input" && <label>Run input name<input value={d.rec.input ?? ""} disabled={ro} onChange={(e) => change((rec) => { rec.input = e.target.value; })} spellCheck={false} data-testid="ncv-data-input" /></label>}
      {origin === "literal" && !(typedLiteral && mediaType) && <label>Literal (JSON; plain text is kept as a string)<input value={literal} disabled={ro} onChange={(e) => setLit(e.target.value)} onBlur={setLiteral} onKeyDown={(e) => { if (e.key === "Enter") setLiteral(); }} spellCheck={false} data-testid="ncv-data-literal" /></label>}
      <div className="small" data-testid="ncv-data-producer">Producer: {prod ? <><button className="link-btn" onClick={() => ed.select(prod.node)}>{prod.node}</button>.{prod.port} <span className="muted">({prod.what})</span></> : origin === "produced" ? "— none yet" : `— none (${origin === "input" ? `run input ${d.rec.input}` : "literal"})`}</div>
      <div className="small">Consumers ({cons.length}):</div>
      <ul className="ncv-list" data-testid="ncv-data-consumers">
        {cons.map((r) => (
          <li key={`${r.node}.${r.port}`} data-testid="ncv-data-consumer" data-node={r.node} data-port={r.port}>
            <button className="link-btn" onClick={() => ed.select(r.node)}>{r.node}</button>.{r.port} <span className="muted small">({r.what})</span>
            <button className="btn small" disabled={ro} aria-label={`Disconnect ${d.id} from ${r.node}.${r.port}`}
              onClick={() => { const c = clone(def); eachData(c, (x, q, set) => { if (x === d.id && !q.write && q.node === r.node && q.port === r.port) set(undefined); }); ed.run({ def: c, note: `Disconnected ${r.node}.${r.port}: only this link was removed.` }); }} data-testid="ncv-disconnect">Disconnect</button>
          </li>
        ))}
        {cons.length === 0 && <li className="muted small">nothing reads it</li>}
      </ul>
      <Pick label="Connect to a free input port" test="ncv-data-connect" value="" disabled={ro || free.length === 0} none={free.length ? "— choose a port —" : "— no free input port —"} options={free}
        onChange={(v) => { const [node, port] = v.split("|"); if (node && port) ed.run(connect(def, reg, d.id, node, port)); }} />
      <RowsPanel ed={ed} reg={reg} d={d} fixtures={fixtures} onCommitted={onCommitted} />
      <button className="btn danger" disabled={ro} onClick={() => askDelete(`data:${dkey}`)} data-testid="ncv-data-delete">Delete {d.id}…</button>
    </div>
  );
}

/** Who produces a value: a node's port, a run input or a literal. */
const producerOf = (p: RIn["producer"]) => (typeof p === "string" ? p : !p ? "" : p.input != null ? `the run input ${p.input}` : p.literal ? "a literal" : `${p.node ?? "?"}.${p.port ?? "?"}`);
/** What one iteration did at the selected node or data node (never a value of another iteration). */
function ReplayPanel({ rp, def, sel, pointer }: { rp: Replay; def: WDef; sel: string | null; pointer?: Pointer | null }) {
  const round = rp.round;
  const inIter = rp.loop ? " in this iteration" : "";
  const iterTag = rp.loop ? <span className="muted small">iteration {rp.iteration}</span> : null;
  const head = (
    <div className="small" data-testid="ncv-rp-round">
      {rp.loop && round ? <>Iteration {rp.iteration} of the Loop <code>{rp.loop}</code>: {round.start ? `${round.start.kind === "enter" ? "entered" : "repeated"} at ${round.start.at}` : "not started"};{" "}
        {round.end ? (round.end.kind === "exit" ? `left through the exit ${round.end.reason}` : `ended by repeating at ${round.end.repeat}`) : "still open"}.</>
        : "This run has no Loop: the whole run is shown."}
    </div>
  );
  if (!sel) return <div className="agentsys-form" data-testid="ncv-replay-inspector">{head}<div className="small muted">Select a node or a data node to see what this iteration read and wrote.</div></div>;
  if (sel.startsWith("data:")) {
    const id = leaf(sel.slice(5)), v = rp.data[id];
    return (
      <div className="agentsys-form" data-testid="ncv-replay-inspector" data-data={id}>
        <h4>▤ {id} {iterTag}</h4>{head}
        <div className="small" data-testid="ncv-rp-data" data-state={v?.state ?? "absent"}>
          {v?.state === "committed" ? <>Value <code data-testid="ncv-rp-value">{show(v.value)}</code> · version <code>{short(v.version)}</code>{v.iteration ? ` · written in iteration ${v.iteration}` : ""}</> : <>{STATE[v?.state ?? ""] ?? v?.state ?? "absent"}: no value{inIter}{v?.producer ? ` (produced by ${producerOf(v.producer)})` : ""}.</>}
        </div>
      </div>
    );
  }
  const st = rp.nodes[sel], n = nodeAt(def, sel), id = leaf(sel), loop = parentOf(sel);
  const here = pointer?.node === sel ? pointer : null;
  if (!st || !n) return <div className="agentsys-form" data-testid="ncv-replay-inspector">{head}<div className="small muted">The run's revision has no node {sel}.</div></div>;
  const pred = rp.routes.filter((r) => (r.route?.node === id || r.route?.repeat === id) && (r.kind === "node" ? parentOf(r.from) === loop && !r.route?.repeat : r.kind === "exit" ? !loop : r.from === loop)).pop();
  const ins = Object.entries(st.inputs), missing = ins.filter(([, v]) => v.state !== "read" && v.state !== "available").map(([k]) => k);
  const val = (port: string) => (st.inputs[port]?.state === "read" ? show(st.inputs[port].value) : `(${st.inputs[port]?.state ?? "absent"})`);
  const skipped = n.kind === "branch" ? Object.keys(n.next ?? {}).filter((c) => c !== st.case) : [];
  return (
    <div className="agentsys-form" data-testid="ncv-replay-inspector" data-node={sel} data-state={st.state}>
      <h4>{ICON[n.kind] ?? "◻"} {sel} {iterTag}</h4>{head}
      <div className="small" data-testid="ncv-rp-state" data-pointer={here?.phase}>State: {here ? <><b>▶ {here.label}</b> — the run is held at a breakpoint {here.phase} this node{here.phase === "before" ? "; it has not run yet" : ""}</>
        : <><b>{STATE[st.state] ?? st.state}</b>{st.state === "later" ? " — it runs in a later iteration, not in this one" : st.state === "skipped" ? " — this path was not taken" : ""}</>}</div>
      <div className="small" data-testid="ncv-rp-pred">Control predecessor: {pred ? <><code>{pred.from}</code>{pred.outcome ? ` — ${pred.outcome}` : ` (${pred.kind})`}</> : !loop && (st.state === "ran" || def.entry === id) ? "the workflow entry" : `— none${inIter}`}</div>
      {n.kind === "decision" && st.state === "ran" && <div className="small" data-testid="ncv-rp-decision">Decision: left <code>{val("left")}</code> {OPS[n.op ?? ""] ?? n.op} right <code>{val("right")}</code> → <b>{show(st.outputs.value?.value)}</b></div>}
      {n.kind === "branch" && st.state === "ran" && <div className="small" data-testid="ncv-rp-branch">Branch: selected case <b>{st.case ?? st.outcome}</b>; skipped: {skipped.length ? skipped.map((c) => <code key={c}>{c} </code>) : "none"}</div>}
      <div className="small">Inputs ({ins.length}):</div>
      <ul className="ncv-list">
        {ins.map(([port, v]) => (
          <li key={port} data-testid="ncv-rp-input" data-port={port} data-state={v.state}>
            <code>{port}</code> ← {v.data ?? "—"}: {v.state === "read" || v.state === "available" ? <><code>{show(v.value)}</code> <span className="muted small">version {short(v.version)}{v.state === "available" ? ` · committed by ${producerOf(v.producer)}, not read yet` : ""}</span></>
              : <span className={`ncv-input-state s-${v.state}`}>{STATE[v.state] ?? v.state}{v.state === "pending" && v.producer ? ` (waits for ${producerOf(v.producer)})` : ""}</span>}
          </li>
        ))}
      </ul>
      <div className="small" data-testid="ncv-rp-missing">Missing inputs: {missing.length ? missing.join(", ") : "none"}</div>
      <div className="small">Outputs:</div>
      <ul className="ncv-list">
        {Object.entries(st.outputs).map(([port, v]) => <li key={port} data-testid="ncv-rp-output" data-port={port}><code>{port}</code> → {v.data}: <code>{show(v.value)}</code> <span className="muted small">version {short(v.version)}</span></li>)}
        {Object.keys(st.outputs).length === 0 && <li className="muted small">none{inIter || (st.state === "pending" ? " yet" : "")}</li>}
      </ul>
      <div className="small" data-testid="ncv-rp-outcome">Chosen outcome: <b>{st.outcome ?? "—"}</b></div>
    </div>
  );
}

// --------------------------------------------------------------------------- the editor bar (draft, publish) and the canvas
/** What the working copy is (a saved revision, unsaved changes or the stored draft) and what can be done with it. */
const upper = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
export function EditorBar({ ed }: { ed: Editor }) {
  const own = !!useContext(CanvasApiContext).host?.ownBar;
  const n = ed.diag.errors.length, invalid = ed.diag.state !== "pending" && n > 0;
  if (ed.readOnly) return <div className="wfx-banner ncv-bar" role="status" data-testid="ncv-readonly"><span>{ed.readOnly}</span></div>;
  // a host with its own bar (save, freeze, discard) keeps only the notice that the stored draft changed elsewhere
  if (own) return ed.stale ? <div className="wfx-banner ncv-bar" role="status" data-testid="ncv-stale"><Stale ed={ed} /></div> : null;
  if (!ed.edited && !ed.stale) return null;
  return (
    <div className="wfx-banner ncv-bar" role="status" data-testid={ed.draft ? "wf-draft-banner" : "ncv-unsaved"} data-base={ed.base}>
      <span>{ed.draft
        ? ed.saved ? <>This is an <b>unpublished draft of revision {ed.base}</b>: the saved revisions are unchanged{ed.dirty ? " (this copy has changes the stored draft does not have)" : ""}.</>
          : <>This is an <b>unpublished draft</b>: the workflow is not published yet{ed.dirty ? " (this copy has changes the stored draft does not have)" : ""}.</>
        : <>Unsaved changes to revision {ed.base}.</>} It does not run until it has no diagnostics and is published as a revision.</span>
      {ed.stale && <Stale ed={ed} />}
      <button className="btn primary small" disabled={ed.busy || invalid || ed.diag.state === "pending"} onClick={() => void ed.publish()} data-testid="wf-save"
        title={invalid ? `Not publishable: ${n} diagnostics` : `Publish as revision ${ed.head + 1}`}>Publish</button>
      <button className="btn small" disabled={ed.busy || (ed.draft && !ed.dirty)} onClick={() => void ed.saveDraft()} data-testid="wf-save-draft" title="Store this graph as the unpublished draft (it may have diagnostics)">Save draft</button>
      {ed.dirty && <button className="btn small" onClick={() => ed.revert()} data-testid="wf-discard" title={ed.draft ? "Back to the stored draft" : `Back to revision ${ed.base}`}>Discard changes</button>}
      {ed.draft && <button className="btn small" onClick={() => void ed.discardDraft()} data-testid="wf-discard-draft">Discard draft</button>}
    </div>
  );
}
const Stale = ({ ed }: { ed: Editor }) => (
  <span className="error-text" data-testid="wf-draft-stale">The draft changed elsewhere; this copy is kept here.{" "}
    <button className="link-btn" onClick={() => ed.reload()} data-testid="wf-draft-reload">Reload the stored draft</button></span>
);
/** Whether the graph on screen can run, and which saved revision a run would start (in the host's words). */
export function execOf(ed: Editor, w: CanvasWords = CANVAS_WORDS): { blocked: boolean; runs: number | null; text: string } {
  const n = ed.diag.errors.length, runs = ed.saved ? ed.saved.revision : null;
  if (!ed.saved) return { blocked: true, runs, text: `Blocked: this draft was never ${w.published}${n ? ` and has ${n} diagnostics` : ""} — nothing runs until it is ${w.published} as a revision.` };
  if (!ed.edited) return { blocked: false, runs, text: `Revision ${ed.saved.revision} is ${w.saved}: Runs start it.` };
  if (ed.diag.state === "pending") return { blocked: true, runs, text: `Checking the graph… Runs start the ${w.saved} revision ${runs}.` };
  if (n) return { blocked: true, runs, text: `Blocked: ${n} diagnostics — this graph cannot be ${w.published} or run. Runs start the ${w.saved} revision ${runs}, not this graph.` };
  return { blocked: false, runs, text: `${upper(w.unpublished)} changes: Runs start the ${w.saved} revision ${runs} until this graph is ${w.published}.` };
}

export interface CanvasProps {
  /** The host keeps a selection of its own for design and for the replayed run (`sel` and `onSel` follow the shown
      one): leaving a view on a design ↔ run switch gives its selection back to the context it was in. */
  selectionPerContext?: boolean;
  /** `quiet`: a selection given back (no other panel is brought forward for it). */
  ed: Editor; reg: NRegistry; sel: string | null; onSel: (k: string | null, how?: { quiet?: boolean }) => void; viewer: string; fixtures: Fixture[]; runs: RunRow[]; run: string | null; setRun: (r: string) => void;
  /** The Data editor / operation details of the saved revision (null when the saved revision has no such node). */
  dataEditor: (key: string) => React.ReactNode; opDetails: (path: string) => React.ReactNode; overview: React.ReactNode;
  onCommitted: (revision: number, text: string) => Promise<void>;
  /** Controlled replay (default: the canvas's own "Replay run" choice). A host that keeps one canvas for design and
      run selection (Agent Studio's Designer) says when `run` is replayed and hears the canvas's own choice. */
  replay?: boolean; onReplay?: (on: boolean) => void;
  /** A host that follows `run` live: its state as last heard (a change reads the replay again) and where it is held. */
  followed?: string; pointer?: Pointer | null;
  /** The host's reusable definitions, listed with the stencils in one searchable palette (default: none, and the
      palette has no search). */
  defs?: PaletteDef[];
  tools?: (content: React.ReactNode) => React.ReactNode;
  /** A kept Designer can be hidden while another project component is open. */
  shown?: boolean;
  /** The host's resizable palette and inspector widths: a drag bar (focusable, the arrow keys resize) between each and
      the canvas (default: fixed widths, no bars). */
  panes?: { palette: Pane; inspector: Pane; foldCanvas: () => void };
  /** Draws the inspector where the host wants it (its side panel, which then takes the inspector's width). */
  side?: (inspector: React.ReactNode) => React.ReactNode;
  /** Drawn at the top of the canvas column, above the canvas tools (the host's workflow tabs and notices). */
  head?: React.ReactNode;
}
/** An Agent of the Component library (`/library?kind=agent`): one a workflow places (its spec), or one of a release. */
interface LibAgent { id: string; title: string; description?: string; placed?: boolean; workflow?: string; revision?: number; agent?: string; release?: string; handler?: string; spec?: AgentSpec; types?: string[] }
/** A reusable definition in the palette: its kind, revision and what it may be used for. `stencil` places it as a
    node (that stencil is shown once, in this row); `open` edits it where the host keeps it. `category`: the host's
    category it is filed under (null or absent: none); once any definition has one, the list is grouped by category. */
export interface PaletteDef { key: string; name: string; kind: string; revision: string; usage: string; stencil?: string; open?: () => void; active?: boolean; hint?: string; category?: string | null }
const clamp = (z: number) => Math.round(Math.min(2, Math.max(0.3, z)) * 100) / 100;
export function NativeCanvas({ ed, reg: release, sel, onSel, viewer, fixtures, runs, run, setRun, dataEditor, opDetails, overview, onCommitted, replay, onReplay, followed, pointer, defs, tools, shown: visible = true, panes, side, head, selectionPerContext }: CanvasProps) {
  const capi = useContext(CanvasApiContext);
  const host = capi.host ?? {}, words = wordsOf(capi);
  const agentOpts = useAgentOptions(capi.library && ed.def.schemaVersion === 4);
  const [libAgents, setLibAgents] = useState<LibAgent[] | null | string>(null);
  const [dropAgent, setDropAgent] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const [ownReplay, setOwnReplay] = useState(false);
  const replayOn = replay ?? ownReplay;
  const setReplayOn = (on: boolean) => { if (replay === undefined) setOwnReplay(on); onReplay?.(on); };
  const [iter, setIter] = useState<number | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [scopePick, setScopePick] = useState("auto");
  const [seek, setSeek] = useState<{ x: number; y: number; n: number } | null>(null);
  const box = useRef<HTMLDivElement | null>(null);
  const [hand, setHand] = useState(false);
  const pan = useRef<{ id: number; x: number; y: number } | null>(null);
  // Capture primary drags before the sheet's node, wire and background gestures.
  const startPan = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!hand || e.button !== 0) return;
    const b = e.currentTarget;
    if (e.target === b && (e.nativeEvent.offsetX >= b.clientWidth || e.nativeEvent.offsetY >= b.clientHeight)) return;
    e.stopPropagation();
    e.preventDefault();
    if (pan.current) return;
    b.setPointerCapture(e.pointerId);
    pan.current = { id: e.pointerId, x: b.scrollLeft + e.clientX, y: b.scrollTop + e.clientY };
  };
  const dragPan = (e: React.PointerEvent<HTMLDivElement>) => {
    const p = pan.current;
    if (p?.id === e.pointerId) e.currentTarget.scrollTo(p.x - e.clientX, p.y - e.clientY);
  };
  const [loopPick, setLoopPick] = useState<string | null>(null);
  const [extracting, setExtracting] = useState(false);
  useEffect(() => { setExtracting(false); }, [ed.id]);
  // View data flow only: a temporary view of its own (zoom included) over the shown graph; `back` is the view it left
  const [iso, setIso] = useState<{ key: string; zoom: number; back: { x: number; y: number; sel: string | null; onSel: CanvasProps["onSel"] } } | null>(null);
  const [ctx, setCtx] = useState<{ key: string; x: number; y: number } | null>(null);
  const rp = useReplay(replayOn ? run : null, iter, viewer, loopPick, followed);
  useEffect(() => { setIter(null); setLoopPick(null); }, [run]);
  const replaying = replayOn && !!run;
  // another graph, a reload, design ↔ replay or another run: the isolation (and its menu) ends there, back to the
  // pan it left. When design ↔ replay (or the run) changed and the host keeps a selection per context, the context
  // the isolation was in gets back the selection it had, through that context's own setter; the new one is untouched.
  const leaving = useRef<(switched: boolean) => void>(() => {});
  const stage = replaying ? `run:${run}` : "design", context = `${ed.id}|${ed.stamp}|${stage}`;
  const lastStage = useRef(stage);
  useEffect(() => {
    const switched = lastStage.current !== stage;
    lastStage.current = stage;
    leaving.current(switched && !!selectionPerContext);
  }, [context]);
  const def = replaying ? rp?.def ?? null : ed.def;
  // the Agents the shown graph places (a replay shows the run's own revision) are handlers of its release
  const reg = useMemo(() => withAgents(release, def ?? ed.def), [release, def, ed.def]);
  const overlay = replaying && rp?.def ? rp.replay : null;
  const held = overlay && (!pointer?.round || !overlay.loop || overlay.iteration === pointer.round) ? pointer ?? null : null;
  const ro = !!ed.readOnly || replaying;
  const layout = ed.layout, view = layout.view ?? {}, mode = modeOf(layout), zoom = iso ? iso.zoom : clamp(typeof view.zoom === "number" ? view.zoom : 1);
  const calls = useCallInterfaces(def);
  const fullGeo = useMemo(() => (def ? geometry(def, reg, layout, mode, !!overlay) : null), [def, reg, layout, mode, !!overlay, calls]);
  const isolated = useMemo(() => (iso && def ? isolatedGeometry(def, reg, layout, iso.key, !!overlay) : null), [iso?.key, def, reg, layout, !!overlay, calls]);
  const geo = isolated?.geo ?? fullGeo;
  const problems = replaying ? [] : ed.diag.errors;
  const exec = execOf(ed, words);
  const hideEdit = replaying && !!host.hideEditTools;

  // pan is the scroll position of the box: restored when a graph is opened, stored (layout only) when it settles.
  // Each scroll is read at once (`panned`); only its storing waits, and a canvas hidden meanwhile (another tab
  // shown) stores it right away: a hidden box reports zero offsets, not the pan
  const scrollT = useRef(0);
  const panned = useRef<{ x: number; y: number } | null>(null);
  const live = useRef({ ed, replaying, iso: !!iso });
  live.current = { ed, replaying, iso: !!iso };
  const storePan = () => {
    window.clearTimeout(scrollT.current);
    const p = panned.current, e = live.current.ed, v = e.layout.view ?? {};
    panned.current = null;
    if (!p || live.current.replaying || live.current.iso || ((v.x ?? 0) === p.x && (v.y ?? 0) === p.y)) return;
    e.setLayout({ ...e.layout, view: { ...v, x: p.x, y: p.y } });
  };
  const opened = useRef(ed.stamp);
  useEffect(() => {
    const b = box.current;
    // a pan read from the graph shown before another one was opened is not this graph's
    if (opened.current !== ed.stamp) { opened.current = ed.stamp; panned.current = null; window.clearTimeout(scrollT.current); }
    if (!visible) { storePan(); return; }
    if (b && !live.current.iso) { b.scrollLeft = view.x ?? 0; b.scrollTop = view.y ?? 0; }
  }, [ed.stamp, visible, !!defs && replaying]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const b = box.current; if (b && seek) { b.scrollLeft = seek.x; b.scrollTop = seek.y; } }, [seek]);
  const onScroll = () => {
    const b = box.current;
    if (!visible || !b || (defs && !b.clientHeight) || replaying || iso) return;
    panned.current = { x: b.scrollLeft, y: b.scrollTop };
    window.clearTimeout(scrollT.current);
    scrollT.current = window.setTimeout(storePan, 300);
  };
  useEffect(() => () => window.clearTimeout(scrollT.current), []);
  const setView = (v: NonNullable<NLayout["view"]>) => ed.setLayout({ ...layout, view: { ...view, ...v } });
  // the isolated view zooms on its own: the stored view stays the one it returns to
  const setZoom = (v: { zoom: number; x?: number; y?: number }) => (iso ? setIso({ ...iso, zoom: v.zoom }) : setView(v));
  const focusEl = (key: string | null) => {
    if (!key) return;
    const sel = key.startsWith("data:") ? `[data-testid="dat-node"][data-data="${CSS.escape(key.slice(5))}"]` : `[data-testid="dat-op"][data-node="${CSS.escape(key)}"]`;
    requestAnimationFrame(() => box.current?.querySelector<SVGGElement>(sel)?.focus({ preventScroll: true }));
  };
  const enterIso = (key: string) => {
    if (!def) return;
    const b = box.current, g = isolatedGeometry(def, reg, layout, key, !!overlay).geo;
    const z = b?.clientWidth && b.clientHeight ? clamp(Math.floor(Math.min(1, b.clientWidth / g.width, b.clientHeight / g.height) * 100) / 100) : zoom;
    setIso({ key, zoom: z, back: iso?.back ?? { x: b?.scrollLeft ?? 0, y: b?.scrollTop ?? 0, sel, onSel } });
    setSeek({ x: 0, y: 0, n: Date.now() });
    if (sel !== key) onSel(key);
    focusEl(key);
  };
  /** Back to the view the isolation left: its pan, zoom (never changed) and selection, when that still exists. */
  const leaveIso = (switched = false) => {
    setCtx(null);
    if (!iso) return;
    const { back } = iso, d = def ?? ed.def;
    const there = !back.sel || (back.sel.startsWith("data:") ? dataList(d).some((x) => x.key === back.sel!.slice(5)) : !!nodeAt(d, back.sel));
    setIso(null);
    setSeek({ x: back.x, y: back.y, n: Date.now() });
    if (switched) { back.onSel(back.sel, { quiet: true }); return; }
    if (sel !== (there ? back.sel : null)) onSel(there ? back.sel : null);
    focusEl(there ? back.sel ?? iso.key : null);
  };
  leaving.current = leaveIso;
  // the debugger stepping on to a stop the isolated flow does not draw: the full view shows it. Only a new stop does
  // this; isolating a node away from the stop it is held at stays isolated.
  const lastHeld = useRef(held?.node);
  useEffect(() => {
    const was = lastHeld.current;
    lastHeld.current = held?.node;
    if (iso && held?.node && was !== held.node && geo && !geo.op[held.node]) { setIso(null); setCtx(null); setSeek({ x: iso.back.x, y: iso.back.y, n: Date.now() }); }
  }, [held?.node]);
  const fittedView = (graph: Geo | null, most: number) => {
    const b = box.current;
    if (!b || !graph || !b.clientWidth || !b.clientHeight) return;
    // Round down to a whole percent: rounding up can put the last node behind a scrollbar.
    const ratio = Math.min(most, b.clientWidth / graph.width, b.clientHeight / graph.height);
    return { zoom: clamp(Math.floor(ratio * 100) / 100), x: 0, y: 0 };
  };
  const fit = (most = 2) => {
    const fitted = fittedView(geo, most);
    if (!fitted) return;
    setZoom(fitted);
    setSeek({ x: 0, y: 0, n: Date.now() });
  };
  const boxOf = (k: string | null) => {
    if (!geo || !k) return undefined;
    const b = k.startsWith("data:") ? geo.dat[k.slice(5)] : geo.op[k];
    return b && { ...b, x: b.x - geo.left, y: b.y - geo.top };
  };
  const selBox = boxOf(sel);
  const resize = (key: string, size?: Size) => {
    // the isolated view's boxes are its own (columns, Loops shut): never stored as a position or a size
    if (fullGeo && !ro && !iso) ed.commit(ed.def, resizeLayout(layout, fullGeo, key, size));
  };
  // Follow a selected Studio stop without changing the user's zoom or moving keyboard focus.
  useEffect(() => {
    const b = box.current;
    if (!defs || !b || !visible || !held || held.node !== sel || !selBox) return;
    const reveal = () => {
      const x = selBox.x * zoom, y = selBox.y * zoom;
      if (x < b.scrollLeft || x + selBox.w * zoom > b.scrollLeft + b.clientWidth) b.scrollLeft = x - 20;
      if (y < b.scrollTop || y + selBox.h * zoom > b.scrollTop + b.clientHeight) b.scrollTop = y - 20;
    };
    const observer = new ResizeObserver(reveal);
    observer.observe(b);
    return () => observer.disconnect();
  }, [!!defs, visible, held?.node, sel, selBox, zoom]);
  // keep in view (a host option): a graph opened without a stored viewport, a graph that was wholly in view and grew
  // out of it (a placed node, a route that moves a node on), and a node placed outside the view are fitted (≤ 100%)
  const [placed, setPlaced] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const shown = useRef<{ stamp: number; w: number; h: number } | null>(null);
  useEffect(() => {
    const b = box.current;
    if (!host.keepInView || !visible || !b?.clientWidth || !b.clientHeight || !geo || replaying || childOpen || iso) return;
    const fits = (x: number, y: number, w: number, h: number) => x * zoom >= b.scrollLeft && y * zoom >= b.scrollTop && (x + w) * zoom <= b.scrollLeft + b.clientWidth && (y + h) * zoom <= b.scrollTop + b.clientHeight;
    const before = shown.current, p = boxOf(placed);
    shown.current = { stamp: ed.stamp, w: geo.width, h: geo.height };
    if (placed) setPlaced(null);
    if (fits(0, 0, geo.width, geo.height)) return;
    const opened = !before || before.stamp !== ed.stamp;
    if (opened ? view.x == null && view.y == null && view.zoom == null : fits(0, 0, before.w, before.h) || (p && !fits(p.x, p.y, p.w, p.h))) fit(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geo, placed, ed.stamp, visible]);
  const zoomSel = (target = selBox) => {
    const b = box.current;
    if (!b || !target) return;
    const z = clamp(Math.min(b.clientWidth / (target.w + 120), b.clientHeight / (target.h + 120)));
    const x = Math.max(0, Math.round((target.x - 60) * z)), y = Math.max(0, Math.round((target.y - 60) * z));
    setZoom({ zoom: z, x, y });
    setSeek({ x, y, n: Date.now() });
  };
  const setFolded = (ids: string[], folded: boolean) => ed.setLayout({ ...layout, data: { ...(layout.data ?? {}), ...Object.fromEntries(ids.map((id) => [id, { ...(layout.data?.[id] ?? {}), folded }])) } });
  // Main flow (layout only; the mode "focus"): which Loops are open, which data nodes are shown, which calls expanded
  const focus = layout.focus ?? {}, focusing = mode === "focus", shownDef = def ?? ed.def;
  const loopPaths = (d: WDef = shownDef) => entries(d).filter((e) => e.node.kind === "loop").map((e) => e.path);
  // a call can be expanded where its child's nodes are known (and not in a replay, which offers no call toggle)
  const callPaths = (d: WDef) => (replaying ? [] : entries(d).filter((e) => e.node.kind === "workflowAgent" && !!callChildNodes(e.node, reg.source)?.length).map((e) => e.path));
  // the calls that can be expanded, found once per Main flow render
  const callable = focusing ? callPaths(shownDef) : [], callableSet = new Set(callable);
  const hiddenIn = (f: FocusLayout, k: string) => (k.startsWith("data:") ? !dataOpenIn(f, k.slice(5)) : !nodeOpenIn(f, k));
  /** The selection (and the marks) a Main flow state hides: a node goes to the folded Loop around it, data to none. */
  const keepShown = (f: FocusLayout) => {
    if (sel && hiddenIn(f, sel)) onSel(sel.startsWith("data:") ? null : loopsAbove(sel).find((l) => !(f.open ?? []).includes(l)) ?? null);
    if (!replaying) for (const m of ed.marks) if (hiddenIn(f, m)) ed.mark(m);
  };
  const setFocus = (f: FocusLayout) => { const next = { ...focus, ...f }; ed.setLayout({ ...layout, focus: next }); keepShown(next); };
  const foldLoop = (path: string) => {
    const opened = (focus.open ?? []).includes(path);
    setFocus({ open: opened ? (focus.open ?? []).filter((p) => p !== path) : [...(focus.open ?? []), path] });
  };
  const showData = (ids: string[], show: boolean) => {
    const now = new Set(focus.shown ?? []);
    for (const id of ids) if (show) now.add(id); else now.delete(id);
    setFocus({ shown: [...now] });
  };
  /** One value of the chooser: shown together with the Loops around it, or hidden by itself. */
  const pickData = (key: string, show: boolean) => (show ? setFocus(revealIn(focus, key, true)) : showData([leaf(key)], false));
  const canExpand = focusing && (loopPaths().some((p) => !(focus.open ?? []).includes(p)) || dataList(shownDef).some((d) => !dataOpenIn(focus, d.key))
    || callable.some((p) => !(focus.calls ?? []).includes(p)));
  const canFold = focusing && (loopPaths().some((p) => (focus.open ?? []).includes(p)) || dataList(shownDef).some((d) => (focus.shown ?? []).includes(d.id))
    || entries(shownDef).some((e) => e.node.kind === "workflowAgent" && (focus.calls ?? []).includes(e.path)));
  const focusAll = (open: boolean) => setFocus(open ? { open: loopPaths(), shown: dataList(shownDef).map((d) => d.id), calls: callable } : { open: [], shown: [], calls: [] });
  // Main flow never leaves the selection on something it hides. Entering it (or opening the graph in it) moves a hidden
  // selection to what is drawn; a later selection of something hidden (a diagnostic, a placed node, a held stop)
  // opens the Loops around it and shows it, even when the graph it names arrives later.
  const track = useRef<{ sel: string | null; focusing: boolean; reveal: string | null } | null>(null);
  useEffect(() => {
    // an isolated view shows what it shows: Main flow reveals nothing for its selection
    if (iso) { track.current = { sel, focusing, reveal: null }; return; }
    const was = track.current, entered = !was || (focusing && !was.focusing);
    const reveal = !entered && sel && was!.sel !== sel ? sel : entered ? null : was?.reveal ?? null;
    track.current = { sel, focusing, reveal: def ? null : reveal };
    if (!focusing || !sel || !def) return;
    const isData = sel.startsWith("data:"), key = isData ? sel.slice(5) : sel;
    if (!hiddenIn(focus, sel) || (isData ? !dataList(def).some((d) => d.key === key) : !nodeAt(def, key))) return;
    if (reveal === sel) ed.setLayout({ ...layout, focus: revealIn(focus, key, isData) });
    else keepShown(focus);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel, focusing, def, !!iso]);

  // placement: by keyboard at the next free position (inside the selected Loop), by drag where it is dropped
  const loops = entries(ed.def).filter((e) => e.node.kind === "loop").map((e) => e.path);
  const selScope = !sel ? "" : sel.startsWith("data:") ? parentOf(sel.slice(5)) : nodeAt(ed.def, sel)?.kind === "loop" ? sel : parentOf(sel);
  const scope = scopePick === "auto" ? selScope : loops.includes(scopePick) ? scopePick : "";
  const isEnd = (stencil: string) => stencil === "end" || reg.handlers.find((h) => h.name === stencil)?.kind === "end";
  const stencils = [{ id: "data", label: "▤ Data", hint: "A data node: a run input, a literal or a produced value" },
    ...reg.handlers.filter((h) => h.kind !== "agent").map((h) => ({ id: h.name, label: `${ICON[h.kind] ?? "◻"} ${h.title || h.name}`, hint: `${h.kind} handler ${isMachineId(h.name) ? h.title || "" : h.name}${h.kind === "end" ? " (an End: it closes the workflow)" : ""}` })),
    ...(reg.calls ?? []).filter((c) => c.id !== ed.id).map((c) => ({ id: `call:${c.id}@${c.revision}`, label: `${ICON.workflowAgent} ${c.title} r${c.revision}`, hint: `A call of the workflow ${c.title} revision ${c.revision} (returns ${c.returns.join(", ")})` })),
    ...Object.entries(CONTROL).filter(([k]) => k !== "end").map(([k, label]) => ({ id: k, label: `${ICON[k] ?? "◻"} ${label}`, hint: `Control node: ${label} (no handler, role or Skill)` }))];
  const claimed = new Set((defs ?? []).flatMap((d) => (d.stencil ? [d.stencil] : [])));
  const needle = query.trim().toLowerCase();
  const hit = (...t: string[]) => !needle || t.join(" ").toLowerCase().includes(needle);
  const shownStencils = stencils.filter((s) => !claimed.has(s.id) && hit(s.id, s.label, s.hint));
  const shownDefs = (defs ?? []).filter((d) => hit(d.name, d.kind, d.revision, d.usage, d.category ?? ""));
  // grouped by category (alphabetically, the uncategorized ones last) once any definition of the host has one
  const filed = (defs ?? []).some((d) => d.category);
  const defCats = [...new Set(shownDefs.flatMap((d) => (d.category ? [d.category] : [])))].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
  const defGroups = !filed ? [{ key: "all", label: "", list: shownDefs, unfiled: false }]
    : [...defCats.map((c) => ({ key: `c:${c}`, label: c, list: shownDefs.filter((d) => d.category === c), unfiled: false })),
      { key: "none", label: "Uncategorized", list: shownDefs.filter((d) => !d.category), unfiled: true }].filter((g) => g.list.length);
  // the Agents category: always shown, even when the release registers no Agent
  const own = !!capi.newAgent;
  const inlineOk = (own || (ed.def.schemaVersion === 4 && capi.library)) && !making;
  const inlineWhy = !own && ed.def.schemaVersion !== 4 ? "An Agent placed in the workflow needs a schema 4 graph" : making ? "Creating the new Agent…" : !capi.library && !own ? "This host places its own Agent components (the Definitions list)" : "";
  const libraryWhy = !capi.library ? "This host's reusable Agents are its own components: place one from the Definitions list" : "";
  const uses = (name: string) => entries(ed.def).filter((e) => e.node.handler === name).length;
  // (a Studio palette also carries the older Agent revisions this graph pins: only the latest ones are offered here)
  const existing = reg.handlers.filter((h) => h.kind === "agent" && !claimed.has(h.name) && (!reg.latest || reg.latest.includes(h.name))).map((h) => {
    const mine = placedId(h.name) !== null;
    return { id: h.name, label: `${ICON.agent} ${h.title || h.name}`, hint: mine ? `The Agent ${h.title} placed in this workflow (used by ${uses(h.name)} node(s)): another node of it shares its spec` : `The Agent ${isMachineId(h.name) ? h.title || "" : h.name} of the release ${release.release}`, mine };
  }).filter((s) => hit(s.id, s.label, s.hint, "agent"));
  // the workflow's own Agents that no node places (a malformed one included): each may be removed explicitly
  const unused = Object.entries(agentsOf(ed.def)).filter(([aid]) => !agentUses(ed.def, aid).length).map(([aid, s]) => ({
    id: aid, title: isObj(s) && typeof s.title === "string" ? s.title : aid,
    problems: ed.diag.errors.filter((p) => p.path === `agents.${aid}` || p.path.startsWith(`agents.${aid}.`)).length,
  })).filter((u) => hit(u.id, u.title, "agent unused"));
  const openLibrary = () => {
    if (libAgents !== null && typeof libAgents !== "string") return setLibAgents(null);
    setLibAgents([]);
    get<{ items: LibAgent[] }>("/library?kind=agent").then((r) => setLibAgents(r.items)).catch((e) => setLibAgents(errText(e)));
  };
  const fromLibrary = (a: LibAgent) => {
    if (a.placed && a.spec) return put(`lib:${a.id}`, scope, undefined, (into) => placeAgent(ed.def, reg, a.spec!, a.agent ?? "agent", into));
    if (a.release === release.release && a.handler) return put(a.handler, scope);
  };
  const misfit = (a: LibAgent) => (a.placed ? a.types?.find((t) => !has(reg.types, t)) : a.release !== release.release ? a.release : undefined);
  const agentsGroup = (key?: string) => !ro && (
    <div key={key} role="group" aria-label="Agents" className="as-stencils ncv-agents" data-testid="ncv-agents">
      <strong className="small ncv-pal-head">Agents</strong>
      <button className="btn small ncv-stencil" draggable={inlineOk} disabled={!inlineOk} data-testid="ncv-new-agent"
        aria-busy={making} data-making={making ? "true" : "false"}
        title={inlineOk ? own ? `A new Agent of this project: it is created and frozen as a reusable Agent (Definitions), placed${scope ? ` inside ${scope}` : ""} and opened in the inspector, where you set its name, instructions, typed ports, outcomes, Model and Skill. Drag to place it by hand.`
          : `A new Agent: name, role, instructions, model, Skill, typed ports and outcomes, set in its inspector. Enter places it${scope ? ` inside ${scope}` : ""}; drag to place it by hand.` : inlineWhy}
        onDragStart={(e) => { e.dataTransfer.setData("text/plain", `ncv:${NEW_AGENT}`); e.dataTransfer.effectAllowed = "copy"; }} onClick={() => put(NEW_AGENT, scope)}>{making ? "Creating Agent…" : "＋ New Agent"}</button>
      <div className="small muted" data-testid="ncv-existing-agents">Existing Agent{existing.length ? "" : `: none yet${needle ? " matches" : ""}`}</div>
      {existing.map((s) => stencilButton(s.id, s.label, s.hint))}
      {unused.length > 0 && <div className="ncv-unused-agents" data-testid="ncv-unused-agents">
        <div className="small muted">Not used by any node (kept for reuse until you remove it):</div>
        {unused.map((u) => (
          <span key={u.id} className="ncv-line small" data-testid="ncv-unused-agent" data-agent={u.id} data-problems={u.problems}>
            <code title={u.title}>{u.id}</code>{u.problems ? <span className="error-text"> ⚠ {u.problems} problem{u.problems > 1 ? "s" : ""}</span> : null}
            <button className="btn small" onClick={() => setDropAgent(u.id)} aria-expanded={dropAgent === u.id} data-testid="ncv-agent-remove"
              title={`Remove the Agent ${u.id} from this workflow: no node uses it. You are asked to confirm, and Undo restores it.`}>Remove…</button>
          </span>))}
      </div>}
      {dropAgent && has(agentsOf(ed.def), dropAgent) && (
        <div className="agentsys-form ncv-confirm" role="alertdialog" aria-label={`Remove the Agent ${dropAgent}?`} data-testid="ncv-agent-remove-panel" data-agent={dropAgent}>
          <strong className="small">Remove the Agent <code>{dropAgent}</code>?</strong>
          <div className="small">No node of this workflow uses it, in any scope. Its definition (name, instructions, model, ports, tools) is deleted from the working copy; Undo restores it.</div>
          <span className="ncv-line">
            <button className="btn small" onClick={() => setDropAgent(null)} data-testid="ncv-agent-remove-cancel">Cancel</button>
            <button className="btn small danger" onClick={() => {
              const id = dropAgent, d = removeAgent(ed.def, id);
              setDropAgent(null);
              ed.run(d ? { def: d, layout, note: `Removed the unused Agent ${id} (Undo restores it).` } : { error: `The Agent ${id} is used by ${agentUses(ed.def, id).join(", ")}: it was not removed.` });
            }} data-testid="ncv-agent-remove-confirm">Remove</button>
          </span>
        </div>)}
      <button className="btn small" disabled={!capi.library} aria-expanded={libAgents !== null} onClick={openLibrary} data-testid="ncv-library-agent"
        title={capi.library ? "Copy an Agent from the Component library: one placed in another workflow, or one of this release" : libraryWhy}>Agent from Library…</button>
      {libAgents !== null && (typeof libAgents === "string" ? <div className="small error-text" role="alert">{libAgents}</div>
        : <ul className="ncv-defs" data-testid="ncv-library-agents">
          {libAgents.filter((a) => (a.placed || a.release === release.release) && hit(a.title, a.id, a.description ?? "")).map((a) => {
            const bad = misfit(a) ?? (a.placed && !inlineOk ? inlineWhy : undefined);
            return (
              <li key={a.id} className="ncv-def" data-testid="ncv-library-agent-item" data-id={a.id}>
                <span className="ncv-def-name" title={a.description}>{a.title}</span>
                <span className="small muted">{a.placed ? `in ${a.workflow} r${a.revision}` : `of ${a.release}`}{a.spec?.tools?.length ? ` · tools ${a.spec.tools.join(", ")} on ${(a.spec.access?.sources ?? []).join(", ") || "no collection"}` : ""}{bad ? ` · ${a.placed ? `needs ${bad}` : bad}` : ""}</span>
                <button className="btn small" disabled={!!bad} onClick={() => fromLibrary(a)} data-testid="ncv-library-agent-place" title={bad ? `Not on ${release.release}: ${bad}` : a.placed ? "Copies its spec into this workflow (a new Agent of its own)" : "Places this release Agent"}>＋ place</button>
              </li>);
          })}
          {libAgents.length === 0 && <li className="small muted">Reading the library…</li>}
        </ul>)}
    </div>
  );
  const groups = new Map<string, typeof stencils>();
  if (defs) {
    const kinds = new Map(reg.handlers.map((h) => [h.name, h.kind]));
    for (const s of shownStencils) {
      const kind = kinds.get(s.id);
      const group = s.id === "data" ? "Data" : s.id in CONTROL ? "Control flow" : kind === "end" ? "Results" : kind === "wait" ? "Waits" : "Actions";
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group)!.push(s);
    }
  }
  const stencilButton = (id: string, label: string, hint: string) => (
    <button key={id} className="btn small ncv-stencil" draggable title={`${hint}. Enter places it at the next free position${scope ? ` inside ${scope}` : ""}; drag to place it by hand.`}
      onDragStart={(e) => { e.dataTransfer.setData("text/plain", `ncv:${id}`); e.dataTransfer.effectAllowed = "copy"; }} onClick={() => put(id, scope)} data-testid="ncv-stencil" data-stencil={id}>{label}</button>
  );
  const putOn = (e: Editor, r: Res, at?: { x: number; y: number }) => {
    if (!("error" in r) && r.sel) setPlaced(r.sel);
    if ("error" in r || !at || !r.sel) return e.run(r);
    const lay = e.layout, fl = lay.focus ?? {};
    const dxy = { x: Math.round(at.x - DW / 2), y: Math.round(at.y - DH / 2) }, nxy = { x: Math.round(at.x - NW / 2), y: Math.round(at.y - 20) };
    const l = modeOf(lay) === "focus" ? { ...lay, focus: r.sel.startsWith("data:") ? { ...fl, data: { ...(fl.data ?? {}), [leaf(r.sel)]: dxy } } : { ...fl, nodes: { ...(fl.nodes ?? {}), [r.sel]: nxy } } }
      : r.sel.startsWith("data:") ? { ...lay, data: { ...(lay.data ?? {}), [leaf(r.sel)]: { ...(lay.data?.[leaf(r.sel)] ?? {}), ...dxy } } }
      : { ...lay, nodes: { ...(lay.nodes ?? {}), [r.sel]: nxy } };
    return e.run({ def: r.def, layout: l, sel: r.sel, ...("note" in r && r.note ? { note: r.note } : {}) });
  };
  // a host that keeps its Agents as components creates (and freezes) the Agent first; the node is placed on the
  // working copy as it is then, unless another graph was opened meanwhile (the Agent stays in Definitions)
  const makeAgent = (into: string, at?: { x: number; y: number }) => {
    if (!capi.newAgent || making) return;
    const stamp = ed.stamp;
    setMaking(true);
    capi.newAgent().then((a) => {
      const cur = live.current;
      if (cur.ed.stamp !== stamp || cur.replaying) { cur.ed.say({ text: `${a.name} was created: place it from Definitions (the workflow shown changed meanwhile).` }); return; }
      const r = place(cur.ed.def, withAgents(a.registry, cur.ed.def), a.handler, into, undefined, a.name);
      if (putOn(cur.ed, "error" in r ? r : { ...r, note: `Created the Agent ${a.name} (r1, in Definitions) and placed it as ${r.sel}${into ? ` inside ${into}` : ""}: configure it in the inspector. Undo removes the node; the Agent stays reusable.` }, at)) window.setTimeout(() => details.current?.focus(), 0);
    }).catch((e) => live.current.ed.say({ text: `＋ New Agent failed — ${errText(e)}. Nothing was created or placed.`, error: true }))
      .finally(() => setMaking(false));
  };
  const put = (stencil: string, into: string, at?: { x: number; y: number }, make?: (into: string) => Res) => {
    // a placed node is not in the isolated flow: the full view shows it
    leaveIso();
    if (!make && stencil === NEW_AGENT && capi.newAgent) return makeAgent(into, at);
    const r = make ? make(into) : stencil === NEW_AGENT ? placeAgent(ed.def, reg, newAgentSpec(reg, agentOpts.opts), "agent", into) : place(ed.def, reg, stencil, isEnd(stencil) && scopePick === "auto" ? "" : into);
    return putOn(ed, r, at);
  };
  const drop = (e: React.DragEvent) => {
    const stencil = e.dataTransfer.getData("text/plain");
    if (!stencil.startsWith("ncv:") || ro || !geo || iso) return;
    e.preventDefault();
    const p = diagramPoint(e, e.currentTarget.querySelector("svg"), zoom);
    const into = loops.filter((l) => { const b = geo.op[l]; return b && p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h; }).sort((a, b) => b.length - a.length)[0] ?? "";
    put(stencil.slice(4), into, p);
  };
  const tidy = () => {
    // Drop manual geometry only in this layer. Full-view data also carries field pins and folding.
    const next = clone(layout);
    if (focusing) next.focus = { ...focus, nodes: {}, data: {} };
    else {
      next.nodes = {};
      for (const card of Object.values(next.data ?? {})) {
        delete card.x; delete card.y; delete card.w; delete card.h;
      }
    }
    const fitted = fittedView(geometry(ed.def, reg, next, mode), 1);
    if (fitted) {
      next.view = { ...view, ...fitted };
      setSeek({ x: 0, y: 0, n: Date.now() });
    }
    ed.commit(ed.def, next);
  };
  const canvasMenu = () => {
    if (!ctx || !geo || !visible) return null;
    const { key, x, y } = ctx;
    const data = key.startsWith("data:"), id = data ? leaf(key.slice(5)) : key;
    const related = [...(geo.fold.touch.get(key) ?? [])];
    const show = related.some((k) => !geo.fold.shown.has(k));
    const close = (refocus: boolean) => {
      setCtx(null);
      if (refocus) {
        if (key) focusEl(key);
        else box.current?.focus({ preventScroll: true });
      }
    };
    const item = (label: string, action: () => void, disabled = false, test?: string, title?: string) => (
      <button role="menuitem" disabled={disabled} data-testid={test} title={title} onClick={() => { close(!key); action(); }}>{label}</button>
    );
    const add = (kind: string) => put(kind, "", diagramPoint({ clientX: x, clientY: y }, box.current?.querySelector("svg") ?? null, zoom));
    return <NodeMenu at={ctx} onClose={close}>
      {key && item("View data flow only", () => enterIso(key), iso?.key === key, "ncv-menu-isolate", "Temporarily show only this item and its data connections")}
      {iso && item(`Back to ${MODES[mode]}`, leaveIso, false, "ncv-menu-back")}
      {key ? <>
        {item(data ? "Zoom to data" : "Zoom to node", () => { onSel(key); zoomSel(boxOf(key)); })}
        {!iso && focusing && <>
          {data && item("Hide data card", () => showData([id], false))}
          {!data && loopPaths().includes(key) && item(geo.fold.shut.has(key) ? "Expand Loop" : "Fold Loop", () => foldLoop(key))}
          {!!related.length && item(show ? "Show connected data" : "Hide connected data", () => showData(related, show))}
        </>}
        {!iso && !ro && item("Reset size", () => resize(key))}
      </> : <>
        {item("Fit to graph", () => fit())}
        {!iso && !ro && item("Tidy layout", tidy, false, undefined, "Restore automatic positions and sizes in this layout and fit the graph (Undo to restore)")}
        {!iso && focusing && canFold && item("Fold all", () => focusAll(false))}
        {!iso && focusing && canExpand && item("Expand all", () => focusAll(true))}
        {!iso && !ro && <>
          {inlineOk && item("Add Agent here", () => add(NEW_AGENT))}
          {item("Add data here", () => add("data"))}
        </>}
      </>}
    </NodeMenu>;
  };
  const move = (key: string, dx: number, dy: number) => {
    if (!geo || iso || (!dx && !dy)) return;
    const at = (b: Box) => ({ x: b.x + dx, y: b.y + dy });
    if (focusing) {
      // the Focus view keeps positions of its own; a folded Loop takes its hidden body with it
      const nodes = { ...(focus.nodes ?? {}) }, data = { ...(focus.data ?? {}) };
      if (key.startsWith("data:")) { const k = key.slice(5); if (geo.dat[k]) data[leaf(k)] = { ...data[leaf(k)], ...at(geo.dat[k]) }; }
      else {
        const opened = geo.fold.shut.has(key) ? geometry(ed.def, reg, { ...layout, focus: { ...focus, open: [...new Set([...(focus.open ?? []), ...loopPaths(ed.def).filter((p) => p === key || p.startsWith(`${key}/`))])] } }, mode) : geo;
        for (const [p, b] of Object.entries(opened.op)) if (p.startsWith(`${key}/`)) nodes[p] = { ...nodes[p], ...at(b) };
        if (geo.op[key]) nodes[key] = { ...nodes[key], ...at(geo.op[key]) };
        for (const d of opened.data) if ((d.scope === key || d.scope.startsWith(`${key}/`)) && opened.dat[d.key]) data[d.id] = { ...data[d.id], ...at(opened.dat[d.key]) };
      }
      ed.commit(ed.def, { ...layout, focus: { ...focus, nodes, data } });
      return;
    }
    const nodes = { ...(layout.nodes ?? {}) }, data = { ...(layout.data ?? {}) };
    if (key.startsWith("data:")) { const k = key.slice(5); if (geo.dat[k]) data[leaf(k)] = { ...(data[leaf(k)] ?? {}), ...at(geo.dat[k]) }; }
    else {
      // a Loop is drawn around its body: moving it moves every node and data node inside
      for (const [p, b] of Object.entries(geo.op)) if (p === key || p.startsWith(`${key}/`)) nodes[p] = { ...nodes[p], ...at(b) };
      for (const d of geo.data) if ((d.scope === key || d.scope.startsWith(`${key}/`)) && geo.dat[d.key]) data[d.id] = { ...(data[d.id] ?? {}), ...at(geo.dat[d.key]) };
    }
    ed.commit(ed.def, { ...layout, nodes, data });
  };
  const wire = (from: WireFrom, to: WireTo | null) => {
    if (!to) { ed.say({ text: "Not connected: drop on an input port (●), a node or the Loop boundary.", error: true }); return; }
    if ("data" in from) {
      let port = to.dir === "in" ? to.port : undefined;
      if (!port) {
        const n = nodeAt(ed.def, to.node), d = dataIndex(ed.def).get(from.data);
        const free = n ? portsOf(n, reg).ins.filter((p) => !boundTo(n, p.name) && (!p.type || p.type === d?.rec.type)) : [];
        if (free.length !== 1) { ed.say({ text: `Not connected: drop ${from.data} on one input port (●) of ${to.node} — ${free.length} of its free ports accept ${d?.rec.type ?? "it"}.`, error: true }); return; }
        port = free[0].name;
      }
      ed.run(connect(ed.def, reg, from.data, to.node, port));
      return;
    }
    const loop = parentOf(from.node);
    if (loop && to.node === loop) ed.run(setRoute(ed.def, from.node, from.outcome, "exit", to.dir === "outcome" && to.port ? to.port : ""));
    else if (parentOf(to.node) === loop && to.node !== from.node) {
      const r = setRoute(ed.def, from.node, from.outcome, "node", leaf(to.node));
      ed.run("def" in r && loop ? { ...r, note: `${from.node}.${from.outcome} continues at ${leaf(to.node)}. To restart the body there instead (a return arrow), choose “repeat” for this outcome in the inspector.` } : r);
    } else ed.say({ text: `Refused: a route stays inside its scope — ${from.node} cannot route to ${to.node}${loop ? "; leave the Loop through an exit (drop on its boundary)" : ""}.`, error: true });
  };
  const impact = pending && !replaying ? impactOf(ed.def, pending) : null;
  const picked = () => [...new Set([...ed.marks, ...(sel && !sel.startsWith("data:") && !ed.marks.length ? [sel] : [])])];
  const doGroup = () => {
    const paths = picked();
    const r = group(ed.def, layout, reg, entries(ed.def).map((e) => e.path).filter((p) => paths.includes(p)));
    if (ed.run(r)) for (const p of ed.marks) ed.mark(p);
  };
  const keys = (e: React.KeyboardEvent) => {
    const t = e.target as HTMLElement;
    if (iso && !ctx && e.key === "Escape" && t.closest?.(".ncv-box, .ncv-iso-bar")) { e.preventDefault(); leaveIso(); return; }
    if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || ro) return;
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && k === "z") { e.preventDefault(); if (e.shiftKey) ed.redo(); else ed.undo(); }
    else if ((e.ctrlKey || e.metaKey) && k === "y") { e.preventDefault(); ed.redo(); }
    else if ((e.key === "Delete" || e.key === "Backspace") && sel && t.closest("svg")) { e.preventDefault(); setPending(sel); }
  };
  const selData = sel?.startsWith("data:") ? sel.slice(5) : null;
  const inspector = useRef<HTMLDivElement>(null);
  const details = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (defs && inspector.current) inspector.current.scrollTop = 0;
  }, [sel, replaying, pending, extracting, !!defs]);
  const selected = sel && !selData && def ? nodeAt(def, sel) : null;
  const blank = defs && !sel && !ro && Object.keys(ed.def.nodes).find((id) => ed.def.nodes[id].kind === "end" && !ed.def.nodes[id].handler);
  const [dismissed, setDismissed] = useState(false);
  const starter = blank && !ed.saved && Object.keys(ed.def.nodes).length === 1;
  const configure = () => {
    if (!blank) return;
    onSel(blank);
    requestAnimationFrame(() => inspector.current?.querySelector<HTMLSelectElement>("select")?.focus());
  };
  const findNode = () => {
    setQuery("");
    if (panes?.palette.folded) panes.palette.setFolded(false);
    requestAnimationFrame(() => search.current?.focus());
  };
  const kinds = def ? [...new Set(entries(def).map((e) => String(e.node.kind)))] : [];
  const runRow = runs.find((r) => r.id === run);
  const childOpen = !replaying && (view.open ?? []).length > 0;
  const replayPick = !(defs && replaying) && <label className="small ncv-seg">Replay run
      <select value={replaying ? run ?? "" : ""} onChange={(e) => { if (e.target.value) { setRun(e.target.value); setReplayOn(true); } else setReplayOn(false); setPending(null); }} data-testid="ncv-replay">
        <option value="">off (edit)</option>
        {runs.map((r, i) => <option key={r.id} value={r.id}>Run {runs.length - i} · revision {r.revision} · {r.status}</option>)}
      </select>
    </label>;
  const secondary = <>
    <span role="group" aria-label="Data nodes" className="ncv-seg">
      <button className="btn small" disabled={focusing && !canFold} onClick={() => (focusing ? focusAll(false) : setFolded(dataList(shownDef).map((d) => d.id), true))} data-testid="ncv-fold-all"
        title={focusing ? "Fold every Loop and child workflow and hide every data node (layout only): only the main workflow stays" : "Fold every value (layout only): fields hidden; the Control view lists a produced value inside its producer"}>Fold all</button>
      <button className="btn small" disabled={focusing && !canExpand} onClick={() => (focusing ? focusAll(true) : setFolded(dataList(shownDef).map((d) => d.id), false))} data-testid="ncv-expand-all"
        title={focusing ? "Open every Loop and child workflow and show every data node, in Main flow's own positions (layout only)" : "Expand every value (layout only): its own data node, with its fields"}>Expand all</button>
    </span>
    {!hideEdit && <button className="btn small" disabled={ro || (!ed.marks.length && (!sel || sel.startsWith("data:") || sel.includes("/")))} onClick={doGroup} data-testid="ncv-group"
      title="Group the marked top-level nodes (or the selected one) into a new Loop">Group into Loop{ed.marks.length ? ` (${ed.marks.length})` : ""}</button>}
    {capi.library && !hideEdit && <button className={`btn small${extracting ? " toggle on" : ""}`} aria-pressed={extracting} disabled={ro || (!extracting && !ed.marks.length && (!sel || sel.startsWith("data:")))} onClick={() => setExtracting((x) => !x)} data-testid="ncv-extract"
      title="Move the marked nodes of one scope (or the selected one) into a new child workflow called in their place (preview first)">Extract as Agent{ed.marks.length ? ` (${ed.marks.length})` : ""}</button>}
    {!hideEdit && <button className="btn small" disabled={ro || !sel} onClick={() => setPending(sel)} data-testid="ncv-delete" title="Delete the selection (shows what it takes with it first)">Delete…</button>}
  </>;
  const compact = !!defs && !replaying;
  const modes = Object.keys(MODES) as Mode[];
  const switchMode = (m: Mode) => { leaveIso(); setView({ mode: m }); };
  const zoomSelection = <button className="btn small" disabled={!selBox} onClick={() => zoomSel()} data-testid="ncv-zoom-sel">Zoom to selection</button>;
  const more = <>{compact && zoomSelection}{secondary}{replayPick}</>;
  const legend = (
  <div className="agentsys-legend small">
    <span>▤ data node (dashed border, no control ports)</span><span>● input · ■ output · ▶ outcome</span><span>— solid arrow: control · ┄ dashed: data · ↺ repeat · ⇥ exit</span>
    <span>{kinds.map((k) => `${ICON[k] ?? "◻"} ${k}`).join(" · ")}</span><span>Runs: {runs.length}</span>
  </div>
  );
  return (
    <div className="agentsys-design ncv" onKeyDown={keys} data-testid="ncv" data-readonly={ro ? "true" : "false"}>
      {(!ro || (defs && !replaying)) && (
        <div className={`ncv-palette${defs ? " with-defs" : ""}`} role="group" aria-label="Stencils: Enter places one, or drag it onto the canvas" data-testid="ncv-palette"
          style={panes ? { width: panes.palette.size } : undefined}>
          {defs
            ? <div className="ncv-pal-top" data-testid="ncv-palette-top">
              <div className="small"><strong>Palette</strong> <code className="muted">{reg.release}</code></div>
              {!ro && <>
                <div className="small muted">Workflow inputs: {Object.values(ed.def.data ?? {}).filter((d) => d.input != null).length}</div>
                <div className="ncv-line">
                  <button className="btn small" onClick={() => put("input", "")}>Add input</button>
                  <button className="btn small" onClick={findNode}>Add Node</button>
                </div>
              </>}
              <input ref={search} type="search" value={query} onChange={(e) => { setQuery(e.target.value); e.target.closest(".ncv-palette")?.scrollTo(0, 0); }} placeholder="Find nodes or definitions" aria-label="Search stencils and definitions" data-testid="ncv-palette-search" />
            </div>
            : <div className="small muted">Stencils of <code>{reg.release}</code></div>}
          {!ro && (!defs || loops.length > 0) && <label className="small">Place into
            <select value={scopePick === "auto" || loops.includes(scopePick) ? scopePick : "auto"} onChange={(e) => setScopePick(e.target.value)} data-testid="ncv-place-scope">
              <option value="auto">{scope && scopePick === "auto" ? `the selected Loop (${scope})` : "the selection's scope"}</option>
              <option value="">the top level</option>
              {loops.map((l) => <option key={l} value={l}>Loop {l}</option>)}
            </select>
          </label>}
          {defs && <>
            <div className="small muted ncv-pal-head">Definitions</div>
            <div data-testid="ncv-defs" data-grouped={filed ? "true" : "false"}>
              {defGroups.map((g) => (
                <div key={g.key} role={filed ? "group" : undefined} aria-label={filed ? g.unfiled ? "Uncategorized definitions" : `Category ${g.label}` : undefined}
                  className="ncv-def-group" data-testid="ncv-def-group" data-category={g.unfiled ? "" : g.label} data-unfiled={g.unfiled ? "true" : undefined}>
                  {filed && (g.unfiled ? <div className="small muted ncv-def-cat ncv-def-unfiled" title="Definitions without a category">— {g.label} —</div>
                    : <div className="small ncv-def-cat" title="Category">{g.label}</div>)}
                  <ul className="ncv-defs">
                    {g.list.map((d) => (
                      <li key={d.key} className={`ncv-def${d.active ? " active" : ""}`} data-testid="ncv-def" data-kind={d.kind} data-name={d.name} data-stencil={d.stencil ?? ""} data-category={d.category ?? ""}>
                        {d.open ? <button className="link-btn ncv-def-name" onClick={d.open} title={d.hint} data-testid="ncv-def-open">{d.name}</button> : <span className="ncv-def-name" title={d.hint}>{d.name}</span>}
                        <span className="small muted" data-testid="ncv-def-meta">{d.kind} · {d.revision} · {d.usage}</span>
                        {d.stencil && !ro && stencilButton(d.stencil, "＋ place", `Place ${d.name} ${d.revision} as a node`)}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              {!shownDefs.length && <div className="small muted">{query.trim() ? "No definition matches." : "No definition yet."}</div>}
            </div>
          </>}
          {!ro && !defs && agentsGroup()}
          {!ro && (defs ? ["Data", "Agents", "Actions", "Control flow", "Waits", "Results"].map((name) => name === "Agents" ? agentsGroup(name) : groups.has(name) && (
            <div key={name} role="group" aria-label={name} className="as-stencils">
              <strong className="small ncv-pal-head">{name}</strong>
              {groups.get(name)!.map((s) => stencilButton(s.id, s.label, s.hint))}
            </div>
          )) : shownStencils.map((s) => stencilButton(s.id, s.label, s.hint)))}
          {!ro && defs && !shownStencils.length && <div className="small muted">No stencil matches.</div>}
        </div>
      )}
      {panes && (!ro || (defs && !replaying)) && <Splitter dir="x" side="before" pane={panes.palette} label="palette" testId="ncv-palette-splitter" keyboard />}
      <div className="agentsys-canvas">
        {head}
        <div className={compact ? "as-viewport" : "agentsys-toolbar ncv-toolbar"} role={compact ? "group" : "toolbar"} aria-label="Canvas tools">
          {!host.ownUndo && !hideEdit && <>
            <button className="btn small" disabled={ro || !ed.canUndo} onClick={ed.undo} title="Undo (Ctrl+Z)" data-testid="ncv-undo">↶ Undo</button>
            <button className="btn small" disabled={ro || !ed.canRedo} onClick={ed.redo} title="Redo (Ctrl+Shift+Z or Ctrl+Y)" data-testid="ncv-redo">↷ Redo</button>
          </>}
          {defs && !childOpen && <span role="group" aria-label="Pointer tool" className="ncv-seg">
            <button className={`btn small${hand ? " toggle on" : ""}`} aria-pressed={hand} onClick={() => setHand(true)} data-testid="ncv-hand"
              title="Drag anywhere to pan without moving nodes"><span aria-hidden="true">✋</span> Move</button>
            <button className={`btn small${hand ? "" : " toggle on"}`} aria-pressed={!hand} onClick={() => setHand(false)} data-testid="ncv-select"
              title={ro || iso ? "Click a node to inspect it" : "Click or move nodes, connect ports, or drag on the background to select nodes"}><span aria-hidden="true">↖</span> Select</button>
          </span>}
          <span role="group" aria-label="View" className="ncv-seg">
            {compact ? <select aria-label="Canvas view" data-testid="ncv-mode" value={iso ? "" : mode} onChange={(e) => switchMode(e.target.value as Mode)}>
              {iso && <option value="" disabled>Data flow only</option>}
              {modes.map((m) => <option key={m} value={m}>{MODES[m]}</option>)}
            </select> : modes.map((m) => <button key={m} className={`btn small${mode === m ? " toggle on" : ""}`} aria-pressed={mode === m && !iso} onClick={() => switchMode(m)} data-testid={`ncv-mode-${m}`}
              title={m === "focus" ? "Main flow: the main workflow only; Loops, child workflows and data nodes stay folded until you open each one (layout only)" : m === "combined" ? "Full view: control arrows and data connectors" : m === "data" ? "Data connectors; control arrows dimmed" : "Control arrows; produced data folded into its producer"}>{MODES[m]}</button>)}
          </span>
          <span role="group" aria-label="Zoom" className="ncv-seg">
            <button className="btn small" aria-label="Zoom out" onClick={() => setZoom({ zoom: clamp(zoom - 0.1) })} data-testid="ncv-zoom-out">−</button>
            <span className="small" data-testid="ncv-zoom" aria-live="polite">{Math.round(zoom * 100)}%</span>
            <button className="btn small" aria-label="Zoom in" onClick={() => setZoom({ zoom: clamp(zoom + 0.1) })} data-testid="ncv-zoom-in">+</button>
            {!compact && zoomSelection}
            <button className="btn small" onClick={() => fit()} data-testid="ncv-fit" title="Fit to graph" aria-label="Fit to graph">{compact ? "Fit" : "Fit to graph"}</button>
          </span>
          {tools && !replaying ? tools(<>{more}{legend}</>) : !defs ? <>
            {replayPick}
            <MoreMenu float testId="ncv-more" title="Fold or expand the data nodes, group, extract or delete the selection, and the legend">{secondary}{legend}</MoreMenu>
          </> : more}
          {replaying && rp?.replay && rp.def && Object.values(rp.def.nodes ?? {}).filter((n) => n.kind === "loop").length > 1 && (
            <label className="small ncv-seg">Loop
              <select value={rp.replay.loop ?? ""} onChange={(e) => { setIter(null); setLoopPick(e.target.value); }} data-testid="ncv-replay-loop" title="The Loop whose iterations are replayed">
                {Object.entries(rp.def.nodes ?? {}).filter(([, n]) => n.kind === "loop").map(([k]) => <option key={k} value={k}>{k}</option>)}
              </select>
            </label>)}
          {replaying && rp?.replay && (rp.replay.iterations.length > 0
            ? <label className="small ncv-seg">Iteration
              <select value={rp.replay.iteration} onChange={(e) => setIter(Number(e.target.value))} data-testid="ncv-iteration">{rp.replay.iterations.map((i) => <option key={i} value={i}>{i}</option>)}</select>
            </label>
            : !defs && <span className="small muted" data-testid="ncv-no-iterations">no Loop iterations</span>)}
          {!hideEdit && !(host.ownBar && !ed.saved) && <span className={`small ncv-exec${exec.blocked ? " blocked" : ""}`} role="status" data-testid="ncv-exec" data-blocked={exec.blocked ? "true" : "false"} data-runs={exec.runs ?? ""}>{exec.blocked ? "⛔ " : "▶ "}{exec.text}</span>}
        </div>
        {replaying && (
          <div className="wfx-banner" role="status" data-testid="ncv-replay-banner" data-revision={rp?.def?.revision ?? ""}>
            <span>{rp?.error ? <span className="error-text">The run could not be replayed — {rp.error}</span> : !rp?.def ? "Loading the run…"
              : defs ? <>Replay · read-only · {runRow?.status ?? rp.replay?.status} · revision {rp.def.revision}{ed.saved?.revision !== rp.def.revision || ed.edited ? " · draft edits excluded" : ""}</>
              : <>Replay of run <code>{short(run)}</code> ({runRow?.status ?? rp.replay?.status ?? "?"}{rp.replay?.exitReason ? `, exit ${rp.replay.exitReason}` : ""}) on <b>revision {rp.def.revision}</b>, read-only
                {ed.saved?.revision !== rp.def.revision || ed.edited ? ` — the run's own revision is shown, not the graph open in the editor (${ed.edited ? `${words.unpublished} changes` : `revision ${ed.saved?.revision}`})` : ""}.
                {" "}Dimmed nodes did not run in this iteration; only this iteration's values are shown.</>}</span>
          </div>
        )}
        {ed.notice && !replaying && <div className={`small ncv-notice${ed.notice.error ? " error-text" : ""}`} role={ed.notice.error ? "alert" : "status"} data-testid="ncv-notice" data-error={ed.notice.error ? "true" : "false"}>{ed.notice.text}</div>}
        {iso && isolated && !childOpen && (() => {
          const name = iso.key.startsWith("data:") ? iso.key.slice(5) : iso.key, isData = iso.key.startsWith("data:"), i = isolated.iso;
          const n = (k: number, one: string) => `${k} ${one}${k === 1 ? "" : "s"}`;
          const what = !i.found ? <><b>{name}</b> is no longer in this graph.</>
            : isData ? (i.producers.length || i.consumers.length ? <>{n(i.producers.length, "producer")}, {n(i.consumers.length, "consumer")}.</> : <>No node writes or reads <b>{name}</b>.</>)
              : i.ins.length || i.outs.length ? <>{n(i.ins.length, "input")}, {n(i.outs.length, "output")}, {n(i.producers.length, "producer")} upstream, {n(i.consumers.length, "consumer")} downstream.</>
                : <><b>{name}</b> reads and writes no data.</>;
          return (
            <div className="small ncv-focus-bar ncv-iso-bar" role="status" data-testid="ncv-iso-bar" data-key={iso.key} data-found={i.found ? "true" : "false"}
              data-ins={i.ins.length} data-outs={i.outs.length} data-producers={i.producers.length} data-consumers={i.consumers.length}>
              <span><b>Data flow only</b> · <code>{name}</code> · <span data-testid="ncv-iso-summary">{what}</span> <span className="muted">Temporary: control routes and other nodes are hidden, and positions and sizes are locked. The view itself is never stored; edits you make in the inspector are kept as usual.</span></span>
              <button className="btn small" onClick={() => leaveIso()} data-testid="ncv-iso-exit" title="Return to the view you had: its pan, zoom and selection (Esc)">← Back to {MODES[mode]}</button>
            </div>
          );
        })()}
        {focusing && geo && !childOpen && !iso && (() => {
          const calls = geo.ents.filter((e) => e.node.kind === "workflowAgent" && !callExpanded(layout, e.path) && callableSet.has(e.path)).length;
          const parts = [geo.fold.shut.size ? `${geo.fold.shut.size} Loop${geo.fold.shut.size === 1 ? "" : "s"} (${geo.fold.hidden.nodes} node${geo.fold.hidden.nodes === 1 ? "" : "s"})` : "",
            calls ? `${calls} child workflow${calls === 1 ? "" : "s"}` : "", geo.fold.hidden.data ? `${geo.fold.hidden.data} data node${geo.fold.hidden.data === 1 ? "" : "s"}` : ""].filter(Boolean);
          const values = dataList(shownDef), on = values.filter((d) => dataOpenIn(focus, d.key)).length;
          return (
            <div className="small ncv-focus-bar" role="status" data-testid="ncv-focus-bar" data-loops={geo.fold.shut.size} data-nodes={geo.fold.hidden.nodes} data-data={geo.fold.hidden.data} data-calls={calls}>
              <span><b>Main flow</b> · {parts.length ? <>folded: {parts.join(", ")}. Click ⊞ on a node to open it.</> : "nothing is folded."}</span>
              <span className="ncv-line">
                {values.length > 0 && <FocusValues summary={`Values ${on}/${values.length}`}>
                    {values.map((d) => {
                      const loops = loopsAbove(d.key).filter((l) => !(focus.open ?? []).includes(l)), checked = dataOpenIn(focus, d.key);
                      return (
                        <label key={d.key} className="wf-inline" title={`${d.scope ? `${d.id} in the Loop ${d.scope}` : d.id}${!checked && loops.length ? `: showing it opens ${loops.join(", ")}` : ""}`}>
                          <input type="checkbox" checked={checked} onChange={(ev) => pickData(d.key, ev.target.checked)} data-testid="ncv-focus-value" data-data={d.key}
                            aria-label={`Show ${d.scope ? `${d.id} in the Loop ${d.scope}` : d.id}${!checked && loops.length ? ` (opens ${loops.join(", ")})` : ""}`} />
                          <span>{d.scope ? <span className="muted">{d.scope} / </span> : null}{d.id}</span>
                        </label>
                      );
                    })}
                </FocusValues>}
                {canExpand && <button className="btn small" onClick={() => focusAll(true)} data-testid="ncv-focus-expand-all" title="Open every Loop and child workflow and show every data node (layout only)">Expand all</button>}
                {canFold && <button className="btn small" onClick={() => focusAll(false)} data-testid="ncv-focus-fold-all" title="Fold every Loop and child workflow and hide every data node (layout only)">Fold all</button>}
                <button className="btn small" onClick={() => setView({ mode: "combined" })} data-testid="ncv-full-view" title="Show every node, Loop body and data node (the Combined view)">Full view</button>
              </span>
            </div>
          );
        })()}
        {canvasMenu()}
        {childOpen && <ChildView ed={ed} viewer={viewer} ro={ro} onSel={onSel} onCommitted={onCommitted} />}
        <div className={`agentsys-graph-box ncv-box${hand ? " ncv-hand" : ""}`} ref={box} onScroll={onScroll}
          onPointerDownCapture={startPan} onPointerMove={dragPan}
          onLostPointerCapture={(e) => { if (pan.current?.id === e.pointerId) pan.current = null; }}
          onClickCapture={(e) => { if (hand && e.detail) e.stopPropagation(); }}
          onDoubleClickCapture={(e) => { if (hand) e.stopPropagation(); }}
          onDragOver={(e) => { if (!ro) e.preventDefault(); }} onDrop={drop} data-testid="ncv-box" style={childOpen ? { display: "none" } : undefined}
          tabIndex={0} aria-label="Workflow canvas" aria-haspopup="menu"
          onContextMenu={(e) => {
            if (!geo) return;
            e.preventDefault();
            setCtx({ key: "", x: e.clientX, y: e.clientY });
          }}
          onKeyDown={(e) => {
            if (!geo || e.target !== e.currentTarget || !(e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))) return;
            e.preventDefault();
            const r = e.currentTarget.getBoundingClientRect();
            setCtx({ key: "", x: r.left + r.width / 2, y: r.top + r.height / 2 });
          }}>
          {def && geo ? <Sheet def={def} reg={reg} layout={layout} geo={geo} mode={iso ? "combined" : mode} zoom={zoom} sel={sel} marks={replaying ? [] : ed.marks} problems={problems} overlay={overlay} pointer={held} readOnly={ro || !!iso}
            onSel={onSel} onMove={move} onResize={iso ? undefined : resize} onWire={wire} onExpand={(id) => setFolded([id], false)} onMark={ed.mark} onMarks={replaying || iso ? undefined : ed.markMany}
            onOpen={replaying || iso ? undefined : (p) => openChild(capi, ed, [p])} onToggleCall={replaying || iso ? undefined : (p) => toggleCall(ed, p)}
            onFoldLoop={foldLoop} onShowData={showData} only={isolated?.iso} onMenu={(key, x, y) => setCtx({ key, x, y })} />
            : <div className="muted small" style={{ padding: 12 }}>{rp?.error ?? "Loading the run…"}</div>}
          {def && geo && !iso && geo.ents.length === 0 && geo.data.length === 0 && <div className="muted ncv-empty" data-testid="ncv-empty">An empty graph: focus a stencil on the left and press Enter, or drag it here.</div>}
        </div>
        {!defs && !replaying && (
          <div className="ncv-diagnostics" role="region" aria-label="Diagnostics" data-testid="ncv-diagnostics" data-count={ed.diag.errors.length} data-state={ed.diag.state}>
            <div className="small"><b>Diagnostics</b> {ed.diag.state === "pending" ? "— checking…" : ed.diag.state === "error" ? <span className="error-text">— the graph could not be checked: {ed.diag.error}</span>
              : ed.diag.errors.length ? `— ${ed.diag.errors.length}: the graph cannot be ${words.published} or run` : "— none: the graph is valid"}</div>
            <ul className="wf-problems inline">
              {ed.diag.errors.map((p, i) => {
                const w = whereOf(p), target = w.data && dataList(ed.def).some((d) => d.key === w.data) ? `data:${w.data}` : w.node && nodeAt(ed.def, w.node) ? w.node : null;
                return (
                  <li key={i}><button className="link-btn error-text ncv-diag" disabled={!target} onClick={() => target && onSel(target)} data-testid="ncv-diagnostic" data-code={p.code ?? ""} data-node={w.node ?? ""} data-port={w.port ?? ""}
                    title={target ? `Select ${target}` : undefined}>⚠ <code>{p.path}</code> {p.message}{p.repair ? ` — ${p.repair}` : ""}</button></li>
                );
              })}
              {ed.diag.warnings.map((p, i) => <li key={`w${i}`} className="small" data-testid="ncv-warning"><code>{p.path}</code> {p.message}</li>)}
            </ul>
          </div>
        )}
      </div>
      {panes && !panes.inspector.folded && <Splitter dir="x" side="after" pane={panes.inspector} label="side panel" testId="ncv-inspector-splitter" keyboard
        other={{ label: "canvas", onFold: panes.foldCanvas }} />}
      {(side ?? ((x: React.ReactNode) => x))(<div className="agentsys-inspector" data-testid="wf-inspector" ref={inspector} style={panes && !side ? { width: panes.inspector.size } : undefined} role={defs ? "region" : undefined} aria-label={defs ? "Inspector" : undefined}>
        {defs && <div className="as-context">
          <strong aria-live="polite">{replaying ? "Run" : selData ? "Data" : selected?.kind === "agent" ? "Agent" : sel ? "Node" : "Workflow"}{sel ? ` · ${selData ?? sel}` : ""}</strong>
          {sel && <button className="btn small" onClick={() => onSel(null)}>Overview</button>}
          {!replaying && (selData || selected?.kind === "agent") && <button className="btn small" onClick={() => details.current?.focus()}>{selData ? "Values" : "Bindings"}</button>}
        </div>}
        {starter && !dismissed ? <section className="as-guide" aria-label="First workflow">
          <div className="as-row"><strong>Build your first workflow</strong><button className="link-btn small" onClick={() => setDismissed(true)}>Dismiss</button></div>
          <ol>
            <li><button className="link-btn" onClick={() => put("input", "")}>Create an input</button> for a value supplied at run time.</li>
            <li><button className="link-btn" onClick={findNode}>Find a node</button> in the palette. Connect its inputs and route its outcome to End.</li>
            <li><button className="link-btn" onClick={configure}>Configure End</button> to choose the result.</li>
          </ol>
          <span className="small muted">Save at any time. Validate, then Freeze to run.</span>
        </section> : blank && <button className="btn primary" onClick={configure}>Configure End</button>}
        {extracting && !replaying && <ExtractPanel ed={ed} nodes={picked()} ro={ro} onClose={() => setExtracting(false)} onCommitted={onCommitted} />}
        {impact && pending && (
          <div className="agentsys-form ncv-confirm" role="alertdialog" aria-label={`Delete ${pending.replace(/^data:/, "")}?`} data-testid="ncv-delete-panel" data-target={pending}>
            <h4>Delete {pending.startsWith("data:") ? `the data node ${leaf(pending)}` : `the node ${pending}`}?</h4>
            <div className="small">It removes {impact.nodes.length ? <>the node{impact.nodes.length > 1 ? "s" : ""} {impact.nodes.map((x) => <code key={x}>{x} </code>)}</> : null}{impact.nodes.length && impact.data.length ? "and " : ""}
              {impact.data.length ? <>the data node{impact.data.length > 1 ? "s" : ""} {impact.data.map((x) => <code key={x}>{x} </code>)}</> : null}, and these bindings:</div>
            <ul className="ncv-list" data-testid="ncv-impact">
              {impact.consumers.map((r, i) => <li key={`c${i}`} data-testid="ncv-impact-consumer" data-node={r.node} data-port={r.port}>consumer <code>{r.node}.{r.port}</code> loses <code>{r.what}</code></li>)}
              {impact.feedback.map((r, i) => <li key={`f${i}`} data-testid="ncv-impact-feedback" data-node={r.node}>feedback <code>{r.node}</code> {r.port.replace(/^slots\./, "slot ").replace(".feedback.", " ↺ ")} loses <code>{r.what}</code></li>)}
              {impact.results.map((r, i) => <li key={`r${i}`} data-testid="ncv-impact-result" data-node={r.node}>binding <code>{r.node}</code> {r.port} loses its {r.what}</li>)}
              {impact.routes.map((r, i) => <li key={`n${i}`} data-testid="ncv-impact-route">route <code>{r}</code> loses its target</li>)}
              {impact.consumers.length + impact.feedback.length + impact.results.length + impact.routes.length === 0 && <li className="muted">nothing else refers to it</li>}
            </ul>
            <span className="ncv-line">
              <button className="btn" onClick={() => setPending(null)} data-testid="ncv-delete-cancel">Cancel</button>
              <button className="btn danger" onClick={() => { const t = pending; setPending(null); if (ed.run({ def: remove(ed.def, t), note: `Deleted ${t.replace(/^data:/, "")} (Undo restores it).` }) && sel === t) onSel(null); }} data-testid="ncv-delete-confirm">Delete</button>
            </span>
          </div>
        )}
        {!ro && !iso && sel && selBox && !childOpen && <div className="ncv-line ncv-size small" data-testid="ncv-size">
          {(["w", "h"] as const).map((axis) => <label key={axis}>{axis === "w" ? "Width" : "Height"} <input
            key={`${sel}:${mode}:${selBox[axis]}`} type="number" min={1} max={8192} defaultValue={selBox[axis]} data-testid={`ncv-size-${axis}`}
            onKeyDown={(e) => {
              if (e.key === "Escape") e.currentTarget.value = String(selBox[axis]);
              if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); e.stopPropagation(); e.currentTarget.blur(); }
            }} onBlur={(e) => {
              const n = e.currentTarget.valueAsNumber;
              e.currentTarget.value = String(selBox[axis]);
              if (Number.isFinite(n) && n > 0 && n !== selBox[axis]) resize(sel, { ...selBox, [axis]: n });
            }} /></label>)}
          <button className="btn small" onClick={() => resize(sel)} data-testid="ncv-size-reset">Reset size</button>
        </div>}
        {replaying ? <>
          {rp?.replay && rp.def && <ReplayPanel rp={rp.replay} def={rp.def} sel={sel} pointer={held} />}
          {sel && !selData && opDetails(sel)}
        </> : selData != null ? <>
          <DataProps key={`props:${selData}`} ed={ed} reg={reg} dkey={selData} ro={ro} typedLiteral={!!defs} fixtures={fixtures} askDelete={setPending} onCommitted={onCommitted} />
          {defs && <div tabIndex={-1} ref={details} className="as-section-title">Values and history</div>}
          {dataEditor(selData) ?? <div className="small muted" data-testid="ncv-no-data-editor">Values, mapping and history open once this data node is part of a saved revision.</div>}
        </> : sel ? <>
          <NodeInspector key={`props:${sel}`} ed={ed} reg={reg} path={sel} ro={ro} problems={problems} askDelete={setPending} onCommitted={onCommitted} />
          {defs && selected?.kind === "agent" && <div tabIndex={-1} ref={details} className="as-section-title">Agent bindings</div>}
          {opDetails(sel)}
        </> : <>
          <div className="agentsys-form ncv-inspector" data-testid="ncv-graph-inspector">
            <h4>{!defs && ed.def.id} <span className="muted small">{!defs && `schema ${ed.def.schemaVersion} · `}{entries(ed.def).length} {defs && entries(ed.def).length === 1 ? "node" : "nodes"} · {dataList(ed.def).length} data nodes</span></h4>
            <Pick label="Entry (the first node of a run)" test="ncv-entry" value={ed.def.entry ?? ""} disabled={ro} none="— none —" options={peersOf(ed.def, "").filter(([, n]) => n.kind !== "end").map(([k, n]) => ({ value: k, label: `${k} (${n.kind})` }))}
              onChange={(v) => ed.commit({ ...ed.def, entry: v })} />
            <div className="small muted">Select a node or a data node to edit its properties; every drag on the canvas has a control here.</div>
            {capi.library && ed.def.schemaVersion === 4 && <UseAsAgent ed={ed} onDone={(text) => ed.say({ text })} />}
          </div>
          {overview}
        </>}
      </div>)}
    </div>
  );
}

/** A read-only drawing of a definition (an opened child workflow): no palette, no moving, no editing. With `onWire`,
    an outcome port dragged onto a node (or released elsewhere: `to` null) is reported for the host to apply. */
export function GraphPreview({ def, reg, layout, sel, onSel, onOpen, onWire }: { def: WDef; reg: NRegistry; layout: NLayout | null; sel: string | null; onSel: (k: string | null) => void; onOpen?: (path: string) => void;
  onWire?: (from: { node: string; outcome: string }, to: string | null) => void }) {
  const calls = useCallInterfaces(def);
  // a preview has no folding controls: Focus is drawn as the full view
  const l = useMemo(() => { const x = layout ?? {}; return modeOf(x) === "focus" ? { ...x, view: { ...x.view, mode: "combined" } } : x; }, [layout]), mode = modeOf(l);
  const geo = useMemo(() => geometry(def, reg, l, mode), [def, reg, l, mode, calls]);
  const none = () => undefined;
  const wire = (from: WireFrom, to: WireTo | null) => { if (onWire && "outcome" in from) onWire(from, to?.node || null); };
  return (
    <div className="agentsys-graph-box ncv-box" data-testid="cmp-graph" data-readonly="true">
      <Sheet def={def} reg={reg} layout={l} geo={geo} mode={mode} zoom={0.85} sel={sel} marks={[]} problems={[]} overlay={null} readOnly wiring={!!onWire} onSel={onSel} onMove={none} onWire={wire} onExpand={none} onMark={none} onOpen={onOpen} />
    </div>
  );
}
