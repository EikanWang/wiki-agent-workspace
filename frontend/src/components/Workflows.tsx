/* Workflows: a visual editor for versioned workflow definitions (agents, tasks, waits, bounded loops) and the run
   view of the durable executor (backend/app/workflows, docs/WORKFLOWS.md). The canvas edits the definition; node
   positions are a separate layout and never change how a run executes. */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { ApiError, del, get, post, put } from "../api";
import NativeWorkflowView from "./DataEditor";
import MoreMenu from "./MoreMenu";
import { boundSkillId, openSkillPackage } from "./SkillPackageEditor";
import { chooseAction } from "./Confirm";
import ValidatePanel from "./validate/ValidatePanel";

/** The host keeps the editor across workspace switches. Ask only when replacing it. */
export type WorkflowLeave = React.MutableRefObject<null | { dirty: () => boolean; leave: (proceed: () => void) => void }>;
export function leaveWorkflow(ref: WorkflowLeave, proceed: () => void) {
  if (ref.current) ref.current.leave(proceed); else proceed();
}

// --------------------------------------------------------------------------- types
type Transition = { node?: string; repeat?: string; exit?: string };
interface WfNode {
  kind: "agent" | "task" | "wait" | "loop" | "end";
  handler?: string;
  role?: string;
  skill?: string;
  next?: Record<string, Transition | string>;
  inputs?: Record<string, string>;
  outputs?: Record<string, string>;
  config?: { event?: string; correlateBy?: string[]; timeoutSeconds?: number };
  entry?: string;
  maxIterations?: number;
  carry?: string[];
  nodes?: Record<string, WfNode>;
}
export interface Definition {
  schemaVersion: number; id: string; revision?: number; entry: string; title?: string; description?: string;
  registry?: string; registryDigest?: string;
  nodes: Record<string, WfNode>;
}
/** layout.json: positions keyed by node path ("loop.child"), tagged with the workflow id and revision; `data`: the
    canvas state of the derived data nodes (folded, position), keyed by field. */
interface Layout { workflow?: string; revision?: number | null; nodes?: Record<string, { x: number; y: number }>; data?: Record<string, DataLayout> }
interface DataLayout { folded?: boolean; x?: number; y?: number }
/** A derived data node of a schema-2 graph (GET /workflows/{id}/derived-data): computed from the registry, never stored. */
interface DerivedRec {
  id: string; type: string; input: boolean; visibility: string[] | null;
  producers: { version: string; node: string | null; port: string | null }[];
  readers: { node: string; port: string; via?: string; reads: string[] }[];
}
interface Problem { path: string; message: string; node?: string; edge?: { from: string; outcome?: string; to?: string; exit?: string } }
interface HandlerInfo {
  name: string; kind: string; title: string; doc: string; identity?: string | null;
  inputs: { name: string; source: string; type: string; required?: boolean }[]; writes: { name: string; type: string }[];
  outputs?: { name: string; target: string; type: string }[];
  outcomes: string[]; external: string[]; grants?: Record<string, string[]>; requires?: string[];
  role?: { id: string; title: string; skill: string; skills?: string[]; tools: string[]; resources: string[] };
  event?: { type: string; correlation: string[] }; statuses?: Record<string, string>;
}
interface Registry {
  release?: string; digest?: string; releases?: { release: string; digest: string }[]; current?: string;
  handlers: HandlerInfo[]; fields: { name: string; type: string; doc: string; input: boolean }[]; views: { name: string; type: string; doc: string }[];
}
interface Fixture { name: string; workflow: string; title: string; inputs: Record<string, unknown>; release?: string; legacy?: boolean; expected?: string[] | null; actions?: string[] }
interface LiveStatus { model: Record<string, string>; sources: string[]; bench: string[]; github: string }
interface WfRow { id: string; revision: number | null; title: string | null; runs: number; updated: string | null; draft?: boolean }
/** The unpublished working copy of a graph the server keeps (complete or not); `token` names the copy a save replaces. */
interface DraftInfo { definition: Definition; layout: Layout; baseRevision: number | null; token: string; valid: boolean; errors: Problem[]; warnings: Problem[] }
interface WfList { workflows: WfRow[]; templates: { id: string; title: string; registry?: string }[]; fixtures: Fixture[]; live: LiveStatus; releases?: string[]; currentRelease?: string }
interface RunRow {
  id: string; workflow: string; revision: number; release?: string | null; mode: "fixture" | "live"; fixture: string | null; synthetic: boolean; label: string;
  status: string; exitReason: string | null; errorCode: string | null; error: string | null; loop: string | null; node: string | null;
  iteration: number; attempt: number; autopilot: boolean; created: string; updated: string; finished: string | null;
}
interface TransitionRow {
  seq: number; at: string; kind: string; loop: string | null; iteration: number; node: string | null; handler: string | null; attempt: number;
  opId: string | null; outcome: string | null; route: Record<string, unknown> | null; patch: string[]; decision: Record<string, unknown> | null; note: string | null;
}
interface RunDetail extends RunRow {
  definition: Definition; resolved: Record<string, Record<string, unknown>>; inputs: Record<string, unknown>; state: Record<string, unknown>;
  output: Record<string, unknown> | null; seal?: { reason?: string; output?: unknown } | null; ledger?: Record<string, unknown> | null;
  transitions: TransitionRow[];
  intents?: { key: string; effect: string; status: string; opId: string; how: string | null; identity: unknown }[];
  artifacts: { id: string; kind: string; ref: string; url: string | null; version: number; iteration: number; node: string | null; opId: string | null; data: unknown }[];
  waits: { id: string; node: string; iteration: number; event: string; correlation: Record<string, unknown>; deadline: number; status: string; eventId: string | null; opId: string }[];
  events: { id: string; type: string; status: string; deliveries: number; note: string | null; payload: Record<string, unknown>; received: string;
    account?: string | null; deliveryId?: string | null; inboxSeq?: number | null; committedAt?: number | null }[];
  operations: { opId: string; node: string; iteration: number; status: string; attempts: number; external: Record<string, unknown> | null }[];
  invocations: { id: string; node: string; iteration: number; attempt: number; role: string; skill: string; skillSha256: string; tools: string[]; artifacts: unknown[]; authz: { tool: string; allowed: boolean; reason?: string }[]; outcome: string | null }[];
  world?: { kind: string; variant: string; clock: number; prs: { id: number; state: string; head: string; title: string; url?: string }[]; sources: Record<string, number>; published: number };
  actions?: string[];
}

const W = 168;
const H = 56;
const ACTIVE = (s: string) => s === "running" || s === "waiting";
const KIND_ICON: Record<string, string> = { agent: "◉", task: "⚙", wait: "⏸", loop: "↻", end: "■" };

// --------------------------------------------------------------------------- helpers
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
const LOOP = "__loop"; // the "add a node" value of a loop (the handlers are the other values)
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
/** A draft is any JSON object of the right schema: the canvas needs its node maps to be maps. */
function drawable(d: Definition): Definition {
  const ok = isObj(d.nodes) && typeof d.entry === "string" && Object.values(d.nodes).every((n) => isObj(n) && (n.kind !== "loop" || isObj(n.nodes)));
  if (ok) return d;
  const c = clone(d);
  if (!isObj(c.nodes)) c.nodes = {};
  if (typeof c.entry !== "string") c.entry = "";
  for (const [k, n] of Object.entries(c.nodes)) {
    if (!isObj(n)) delete c.nodes[k];
    else if (n.kind === "loop" && !isObj(n.nodes)) n.nodes = {};
  }
  return c;
}
/** A problem that only says the revision is missing: the server assigns it when the graph is published. */
const noRevision = (p: Problem) => p.path === "revision";
const tr = (t: Transition | string | undefined): Transition => (typeof t === "string" ? { node: t } : t ?? {});
/** The canvas key of the node a validation problem is about: "loop.child", or a top-level id. */
function problemKey(p: Problem): string | null {
  if (p.edge?.from) return p.edge.from;
  const m = /^nodes\.([^.]+)(?:\.nodes\.([^.]+))?/.exec(p.path);
  if (!m) return null;
  return m[2] ? `${m[1]}.${m[2]}` : m[1];
}
function download(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function short(v: unknown, max = 90): string {
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
function readFile(): Promise<string | null> {
  return new Promise((resolve) => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".json,application/json";
    inp.onchange = () => {
      const f = inp.files?.[0];
      if (!f) return resolve(null);
      void f.text().then(resolve);
    };
    inp.click();
  });
}

/** Order the nodes of a scope from its entry along forward edges (then the rest), for the automatic layout. */
function order(nodes: Record<string, WfNode>, entry: string, loopTargets = false): string[] {
  const seen: string[] = [];
  const visit = (id: string) => {
    if (!nodes[id] || seen.includes(id)) return;
    seen.push(id);
    const n = nodes[id];
    for (const t of Object.values(n.next ?? {})) {
      if (n.kind === "loop" && loopTargets && typeof t === "string") visit(t);
      else if (tr(t).node) visit(tr(t).node!);
    }
  };
  visit(entry);
  for (const id of Object.keys(nodes)) if (!seen.includes(id)) seen.push(id);
  return seen;
}

interface Box { key: string; x: number; y: number; w: number; h: number; node: WfNode; loop?: string }
interface Geometry { boxes: Record<string, Box>; ports: Record<string, { x: number; y: number }>; width: number; height: number }

/** Where everything is drawn: the stored layout, or an automatic one (loop bodies in rows of three). */
function geometry(d: Definition, layout: Layout): Geometry {
  const pos = layout.nodes ?? {};
  const boxes: Record<string, Box> = {};
  const ports: Record<string, { x: number; y: number }> = {};
  let x = 40;
  let width = 0;
  let height = 0;
  for (const id of order(d.nodes, d.entry, true)) {
    const n = d.nodes[id];
    if (n.kind === "loop") {
      const body = order(n.nodes ?? {}, n.entry ?? "");
      const inner: Record<string, { x: number; y: number }> = {};
      body.forEach((c, i) => {
        inner[c] = pos[`${id}.${c}`] ?? { x: 30 + (i % 3) * (W + 70), y: 60 + Math.floor(i / 3) * (H + 100) };
      });
      const iw = Math.max(...Object.values(inner).map((p) => p.x + W), 200) + 230;
      const ih = Math.max(...Object.values(inner).map((p) => p.y + H), 100) + 60;
      const o = pos[id] ?? { x, y: 40 };
      boxes[id] = { key: id, x: o.x, y: o.y, w: iw, h: ih, node: n };
      for (const c of body) boxes[`${id}.${c}`] = { key: `${id}.${c}`, x: o.x + inner[c].x, y: o.y + inner[c].y, w: W, h: H, node: n.nodes![c], loop: id };
      Object.keys(n.next ?? {}).forEach((r, i) => { ports[`${id}:${r}`] = { x: o.x + iw, y: o.y + 40 + i * 26 }; });
      x = o.x + iw + 160;
    } else {
      const o = pos[id] ?? { x, y: 80 };
      boxes[id] = { key: id, x: o.x, y: o.y, w: W, h: H, node: n };
      x = o.x + W + 80;
    }
  }
  for (const b of Object.values(boxes)) { width = Math.max(width, b.x + b.w + 120); height = Math.max(height, b.y + b.h + 80); }
  for (const p of Object.values(ports)) { width = Math.max(width, p.x + 220); height = Math.max(height, p.y + 40); }
  if (!Object.keys(boxes).length) { width = 640; height = 240; } // an empty graph still has a canvas
  return { boxes, ports, width, height };
}

/** Where the segment from (ax, ay) to the centre of box b enters it. */
function clip(ax: number, ay: number, b: Box): [number, number] {
  const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
  const dx = ax - cx, dy = ay - cy;
  if (!dx && !dy) return [cx, cy];
  const s = Math.min(Math.abs((b.w / 2) / (dx || 1e-9)), Math.abs((b.h / 2) / (dy || 1e-9)));
  return [cx + dx * s, cy + dy * s];
}

// --------------------------------------------------------------------------- canvas
type NodeState = "active" | "waiting" | "visited" | "failed" | undefined;

const DATA_PREFIX = "data:";
const DW = 150, DH = 28, DWX = 250;

/** Where the derived data nodes are drawn: their layout position, or a row under the graph. */
function dataBoxes(data: DerivedRec[], layout: Layout, g: Geometry): Record<string, Box & { rec: DerivedRec; folded: boolean }> {
  const out: Record<string, Box & { rec: DerivedRec; folded: boolean }> = {};
  const top = g.height;
  data.forEach((rec, i) => {
    const l = layout.data?.[rec.id] ?? {};
    const folded = l.folded !== false;
    const h = folded ? DH : 40 + 14 * (rec.producers.length + rec.readers.length + 1);
    const x = typeof l.x === "number" ? l.x : 40 + (i % 6) * (DW + 20);
    const y = typeof l.y === "number" ? l.y : top + Math.floor(i / 6) * (DH + 18);
    out[DATA_PREFIX + rec.id] = { key: DATA_PREFIX + rec.id, x, y, w: folded ? DW : DWX, h, node: { kind: "task" }, rec, folded };
  });
  return out;
}

function Canvas({ d, layout, sel, onSel, onMove, problems, states, readOnly, data, onFold }: {
  d: Definition; layout: Layout; sel: string | null; onSel: (k: string | null) => void;
  onMove?: (key: string, x: number, y: number, done: boolean, moved: boolean) => void; problems: Problem[]; states?: Record<string, NodeState>; readOnly?: boolean;
  data?: DerivedRec[] | null; onFold?: (id: string) => void;
}) {
  const g0 = useMemo(() => geometry(d, layout), [d, layout]);
  const dboxes = useMemo(() => (data ? dataBoxes(data, layout, g0) : {}), [data, layout, g0]);
  const g = useMemo(() => {
    let { width, height } = g0;
    for (const b of Object.values(dboxes)) { width = Math.max(width, b.x + b.w + 40); height = Math.max(height, b.y + b.h + 40); }
    return { ...g0, width, height };
  }, [g0, dboxes]);
  const bad = useMemo(() => {
    const s = new Set<string>();
    for (const p of problems) { const k = problemKey(p); if (k) s.add(k); }
    return s;
  }, [problems]);
  const badEdges = useMemo(() => new Set(problems.filter((p) => p.edge?.outcome).map((p) => `${p.edge!.from}:${p.edge!.outcome}`)), [problems]);
  const drag = useRef<{ key: string; dx: number; dy: number; base: { x: number; y: number }; loop?: Box; moved?: boolean } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const pt = (e: React.PointerEvent) => {
    const r = svg.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const down = (e: React.PointerEvent, b: Box) => {
    e.stopPropagation();
    onSel(b.key);
    if (readOnly || !onMove) return;
    const p = pt(e);
    const loop = b.loop ? g.boxes[b.loop] : undefined;
    drag.current = { key: b.key, dx: p.x - b.x, dy: p.y - b.y, base: loop ? { x: loop.x, y: loop.y } : { x: 0, y: 0 }, loop };
    (e.target as Element).setPointerCapture?.(e.pointerId);
  };
  const move = (e: React.PointerEvent, done = false) => {
    const dr = drag.current;
    if (!dr || !onMove) return;
    const p = pt(e);
    const nx = Math.max(dr.loop ? 10 : 0, Math.round(p.x - dr.dx - dr.base.x)), ny = Math.max(dr.loop ? 40 : 0, Math.round(p.y - dr.dy - dr.base.y));
    const b = g.boxes[dr.key] ?? dboxes[dr.key];
    if (!b || nx !== b.x - dr.base.x || ny !== b.y - dr.base.y) dr.moved = true; // a click leaves the node in its place
    onMove(dr.key, nx, ny, done, !!dr.moved);
    if (done) drag.current = null;
  };
  const edges: React.ReactNode[] = [];
  const arrow = (id: string, x1: number, y1: number, x2: number, y2: number, cls: string, label: string, curve = 0) => {
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2 + curve;
    const path = curve ? `M${x1},${y1} Q${mx},${my + curve} ${x2},${y2}` : `M${x1},${y1} L${x2},${y2}`;
    edges.push(
      <g key={id} className={`wf-edge ${cls}`} data-testid="wf-edge" data-edge={id}>
        <path d={path} markerEnd={`url(#wf-arrow-${cls.split(" ")[0]})`} fill="none" />
        <text x={mx} y={curve ? my + curve / 2 + 4 : my - 5} textAnchor="middle">{label}</text>
      </g>,
    );
  };
  for (const b of Object.values(g.boxes)) {
    const n = b.node;
    if (n.kind === "loop") {
      for (const [reason, target] of Object.entries(n.next ?? {})) {
        const p = g.ports[`${b.key}:${reason}`];
        const t = g.boxes[typeof target === "string" ? target : tr(target).node ?? ""];
        if (!p || !t) continue;
        const [x2, y2] = clip(p.x, p.y, t);
        arrow(`${b.key}:${reason}`, p.x + 6, p.y, x2, y2, "exit" + (badEdges.has(`${b.key}:${reason}`) ? " bad" : ""), "");
      }
      continue;
    }
    const scope = b.loop ? `${b.loop}.` : "";
    for (const [outcome, raw] of Object.entries(n.next ?? {})) {
      const t = tr(raw);
      const id = `${b.key}:${outcome}`;
      const bad = badEdges.has(id) ? " bad" : "";
      const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
      if (t.node !== undefined) {
        const target = g.boxes[scope + t.node];
        if (!target) continue;
        const [x1, y1] = clip(target.x + target.w / 2, target.y + target.h / 2, b);
        const [x2, y2] = clip(cx, cy, target);
        arrow(id, x1, y1, x2, y2, "forward" + bad, outcome);
      } else if (t.repeat !== undefined) {
        const target = g.boxes[scope + t.repeat];
        if (!target) continue;
        arrow(id, cx, b.y + b.h, target.x + target.w / 2, target.y + target.h, "repeat" + bad, `↻ ${outcome}`, 34);
      }
    }
  }
  const box = (b: Box) => {
    const n = b.node;
    const st = states?.[b.key];
    const cls = `wf-node k-${n.kind} ${sel === b.key ? "selected" : ""} ${bad.has(b.key) ? "bad" : ""} ${st ? "st-" + st : ""}`;
    const name = b.key.split(".").pop()!;
    if (n.kind === "loop") {
      return (
        <g key={b.key} className={cls} onPointerDown={(e) => down(e, b)} data-testid="wf-node" data-node={b.key}>
          <rect x={b.x} y={b.y} width={b.w} height={b.h} rx={14} />
          <text x={b.x + 14} y={b.y + 22} className="name">↻ {name}</text>
          <text x={b.x + 14} y={b.y + 38} className="meta">loop · at most {n.maxIterations} iterations · carries {(n.carry ?? []).length} fields</text>
          {Object.keys(n.next ?? {}).map((r) => {
            const p = g.ports[`${b.key}:${r}`];
            return <g key={r}><circle cx={p.x} cy={p.y} r={6} className="wf-port" /><text x={p.x - 10} y={p.y + 4} textAnchor="end" className="meta port-label">exit {r}</text></g>;
          })}
        </g>
      );
    }
    const h = n.handler ?? "";
    // loop exits are labels under the node (the loop's ports on its border lead on): no edges across the loop
    const exits = Object.entries(n.next ?? {}).filter(([, t]) => tr(t).exit !== undefined);
    return (
      <g key={b.key} className={cls} onPointerDown={(e) => down(e, b)} data-testid="wf-node" data-node={b.key}>
        <rect x={b.x} y={b.y} width={b.w} height={b.h} rx={n.kind === "end" ? 28 : 8} />
        <text x={b.x + 10} y={b.y + 21} className="name">{KIND_ICON[n.kind]} {name}</text>
        <text x={b.x + 10} y={b.y + 39} className="meta">{n.kind === "agent" && n.skill ? `${n.skill}` : `${n.kind} · ${h}`}<title>{[h, n.role && `role ${n.role}`, n.skill && `Skill ${n.skill}`,
          n.inputs && `inputs ${Object.entries(n.inputs).map(([p, v]) => `${p}←${v}`).join(", ")}`,
          n.outputs && `outputs ${Object.entries(n.outputs).map(([p, v]) => `${p}→${v}`).join(", ")}`].filter(Boolean).join("\n")}</title></text>
        {exits.map(([o, t], i) => (
          <text key={o} x={b.x + 6} y={b.y + b.h + 14 + i * 14} className={`wf-exit-chip ${badEdges.has(`${b.key}:${o}`) ? "bad" : ""}`}
            data-testid="wf-exit" data-edge={`${b.key}:${o}`}>⇥ {o} → exit {tr(t).exit || "?"}</text>
        ))}
      </g>
    );
  };
  const loops = Object.values(g.boxes).filter((b) => b.node.kind === "loop");
  const rest = Object.values(g.boxes).filter((b) => b.node.kind !== "loop");
  // derived data: a dashed connector from each producer node and to each reader of an expanded data node
  const dataEdges: React.ReactNode[] = [];
  for (const b of Object.values(dboxes)) {
    if (b.folded) continue;
    const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    const ends: [string, "from" | "to"][] = [
      ...[...new Set(b.rec.producers.map((p) => p.node).filter((n): n is string => !!n))].map((n): [string, "from"] => [n, "from"]),
      ...[...new Set(b.rec.readers.map((r) => r.node))].map((n): [string, "to"] => [n, "to"])];
    for (const [n, dir] of ends) {
      const t = g.boxes[n];
      if (!t) continue;
      const [x1, y1] = clip(cx, cy, t);
      const [x2, y2] = clip(t.x + t.w / 2, t.y + t.h / 2, b);
      dataEdges.push(<path key={`${b.key}:${dir}:${n}`} className={`wf-data-edge ${dir}`} data-testid="wf-data-edge" data-edge={`${b.rec.id}:${dir}:${n}`}
        d={dir === "from" ? `M${x1},${y1} L${x2},${y2}` : `M${x2},${y2} L${x1},${y1}`} fill="none" markerEnd="url(#wf-arrow-forward)" />);
    }
  }
  const dataBox = (b: (typeof dboxes)[string]) => {
    const r = b.rec;
    const lines = b.folded ? [] : [
      ...r.producers.map((p) => `← ${p.version}`),
      ...r.readers.map((x) => `→ ${x.node}.${x.port}${x.via ? ` (${x.via})` : ""} reads ${x.reads.join(" | ")}`),
    ];
    return (
      <g key={b.key} className={`wf-data ${b.folded ? "folded" : "expanded"} ${sel === b.key ? "selected" : ""}`} data-testid="wf-data" data-data={r.id}
        data-folded={b.folded ? "true" : "false"} onPointerDown={(e) => down(e, b)}>
        <rect x={b.x} y={b.y} width={b.w} height={b.h} rx={12} />
        <text x={b.x + 10} y={b.y + 18} className="name">◇ {r.id}<title>{`derived data: ${r.type}${r.input ? " (run input)" : ""}`}</title></text>
        <text x={b.x + b.w - 20} y={b.y + 18} className="wf-data-fold" data-testid="wf-data-fold"
          onPointerDown={(e) => { e.stopPropagation(); onFold?.(r.id); }}>{b.folded ? "+" : "−"}</text>
        {!b.folded && <text x={b.x + 10} y={b.y + 34} className="meta">{r.type}{r.visibility ? ` · readers ${r.visibility.join(", ")}` : ""}</text>}
        {lines.map((l, i) => <text key={i} x={b.x + 10} y={b.y + 48 + i * 14} className="meta" data-testid="wf-data-line">{short(l, 40)}<title>{l}</title></text>)}
      </g>
    );
  };
  return (
    <div className="agentsys-graph-box wf-graph-box">
      <svg ref={svg} width={g.width} height={g.height} className="agentsys-graph wf-graph" data-testid="wf-canvas"
        onPointerMove={(e) => move(e)} onPointerUp={(e) => move(e, true)} onPointerDown={() => onSel(null)}>
        <defs>
          {["forward", "repeat", "toexit", "exit"].map((k) => (
            <marker key={k} id={`wf-arrow-${k}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" className={`wf-arrowhead ${k}`} />
            </marker>
          ))}
        </defs>
        {loops.map(box)}
        {edges}
        {dataEdges}
        {rest.map(box)}
        {Object.values(dboxes).map(dataBox)}
      </svg>
    </div>
  );
}

// --------------------------------------------------------------------------- the sidebar list
export function WorkflowsList({ active, onOpen, version }: { active: string | null; onOpen: (id: string) => void; version: number }) {
  const [list, setList] = useState<WfList | null>(null);
  const [tpl, setTpl] = useState("");
  const [err, setErr] = useState<{ text: string; code?: string } | null>(null);
  const [form, setForm] = useState<{ id: string; release: string; schema: number } | null>(null);
  const [native, setNative] = useState<Record<string, boolean>>({}); // by release, once its registry answered
  const fail = (e: unknown) => setErr({ text: (e as ApiError).message, code: (e as ApiError).code });
  const load = useCallback(async () => {
    try {
      const r = await get<WfList>("/workflows");
      setList(r);
      setTpl((t) => t || r.templates[0]?.id || "");
    } catch (e) {
      fail(e);
    }
  }, []);
  useEffect(() => { void load(); }, [load, version]);
  // a workflow opened from another view (Composition: a fork, the child of a call, the caller an Agent is used in)
  const opener = useRef(onOpen);
  opener.current = onOpen;
  useEffect(() => {
    const on = (e: Event) => { const id = (e as CustomEvent<{ id: string }>).detail?.id; if (id) void load().then(() => opener.current(id)); };
    window.addEventListener("waw:open-workflow", on);
    return () => window.removeEventListener("waw:open-workflow", on);
  }, [load]);
  // a native release (its registry says so) makes schema 3 / 4 graphs; any other one schema 2
  const release = form?.release;
  useEffect(() => {
    if (!release || native[release] !== undefined) return;
    let on = true;
    get<{ native?: boolean }>(`/workflows/registry?release=${encodeURIComponent(release)}`).then((r) => {
      if (!on) return;
      setNative((n) => ({ ...n, [release]: !!r.native }));
      setForm((f) => (f && f.release === release ? { ...f, schema: r.native ? 3 : 2 } : f));
    }).catch((e) => { if (on) fail(e); });
    return () => { on = false; };
  }, [release, native]);
  const create = async () => {
    if (!form || native[form.release] === undefined) return;
    const nid = form.id.trim();
    setErr(null);
    try {
      const cur = await get<WfList>("/workflows");
      if (cur.workflows.some((w) => w.id === nid)) { setErr({ text: `A workflow ${nid} exists already: open it, or choose another id.`, code: "EXISTS" }); return; }
      const definition = native[form.release] ? { schemaVersion: form.schema, id: nid, registry: form.release, entry: "", data: {}, nodes: {} }
        : { schemaVersion: 2, id: nid, registry: form.release, entry: "", nodes: {} };
      // an empty graph is not a valid revision yet: it starts as an unpublished draft
      await put(`/workflows/${encodeURIComponent(nid)}/draft`, { definition, layout: {}, baseRevision: 0 });
      setForm(null);
      await load();
      onOpen(nid);
    } catch (e) {
      fail(e);
    }
  };
  const install = async () => {
    setErr(null);
    try {
      const r = await post<{ definition: Definition }>(`/workflows/templates/${tpl}`);
      await load();
      onOpen(r.definition.id);
    } catch (e) {
      fail(e);
    }
  };
  const doImport = async () => {
    const text = await readFile();
    if (text == null) return;
    setErr(null);
    try {
      // sent as text: the server reports a key given twice at its path
      const r = await post<{ definition: Definition }>("/workflows/import", { text });
      await load();
      onOpen(r.definition.id);
    } catch (e) {
      fail(e);
    }
  };
  const schemas = form && native[form.release] !== undefined ? (native[form.release] ? [3, 4] : [2]) : [];
  return (
    <div className="wf-list" data-testid="wf-list">
      <div className="panel-head"><span className="panel-title">Workflows</span></div>
      <div className="agentsys-new">
        <select value={tpl} onChange={(e) => setTpl(e.target.value)} aria-label="Workflow template" data-testid="wf-template">
          {list?.templates.map((t) => <option key={t.id} value={t.id}>{t.title}{t.registry ? ` (${t.registry})` : ""}</option>)}
        </select>
      </div>
      <div className="agentsys-new">
        <button className="btn primary" onClick={() => void install()} disabled={!tpl} data-testid="wf-install" title="Add the template as a workflow (an unchanged template adds no revision)">+ Add</button>
        <button className="btn" onClick={() => void doImport()} data-testid="wf-import" title="Import a workflow.json definition (schema 2, or schema 1 resolved once through the compatibility manifest), or an exported project {workflow.json, layout.json}">Import…</button>
        <button className="btn" onClick={() => { setErr(null); setForm((f) => (f ? null : { id: "", release: list?.currentRelease ?? list?.releases?.[0] ?? "", schema: 2 })); }}
          disabled={!list} aria-expanded={!!form} data-testid="wf-new" title="Start an empty workflow: it is an unpublished draft until its graph is valid and saved">New…</button>
      </div>
      {form && (
        <form className="wfx-new" onSubmit={(e) => { e.preventDefault(); void create(); }} data-testid="wf-new-form">
          <label>Id<input value={form.id} maxLength={64} placeholder="lower-case letters, digits, - and _" autoFocus spellCheck={false}
            onChange={(e) => setForm({ ...form, id: e.target.value })} data-testid="wf-new-id" /></label>
          <label>Registry release
            <select value={form.release} onChange={(e) => setForm({ ...form, release: e.target.value })} data-testid="wf-new-release">
              {(list?.releases ?? []).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
          <label>Graph schema
            <select value={schemas.includes(form.schema) ? form.schema : ""} onChange={(e) => setForm({ ...form, schema: Number(e.target.value) })} disabled={schemas.length < 2} data-testid="wf-new-schema">
              {schemas.length === 0 && <option value="">…</option>}
              {schemas.map((v) => <option key={v} value={v}>{v}{v === 2 ? " (routes drawn on the canvas)" : " (native data flow)"}</option>)}
            </select>
          </label>
          <div className="row">
            <button type="submit" className="btn primary small" disabled={!form.id.trim() || !form.release || !schemas.includes(form.schema)} data-testid="wf-new-create">Create</button>
            <button type="button" className="btn small" onClick={() => setForm(null)} data-testid="wf-new-cancel">Cancel</button>
          </div>
        </form>
      )}
      {err && <div className="error-text wfx-list-error" role="alert" data-testid="wf-list-error" data-code={err.code}>{err.text}</div>}
      {list?.workflows.length === 0 && <div className="muted small agentsys-about">No workflow yet: add a template, import a definition, or start a new one.</div>}
      {list?.workflows.map((w) => (
        <div key={w.id} className={`list-item agentsys-item ${`wf:${w.id}` === active ? "selected" : ""}`} role="button" tabIndex={0}
          onClick={() => onOpen(w.id)} onKeyDown={(e) => { if (e.key === "Enter") onOpen(w.id); }} data-testid="wf-item" data-wf={w.id}>
          <span className="terminals-text">
            <span className="terminals-label">{w.title || w.id}{w.draft && <span className="chip wfx-draft-chip" data-testid="wf-item-draft" title="Has an unpublished draft">draft</span>}</span>
            <span className="muted small">{w.revision == null ? "not published yet" : `revision ${w.revision}`} · {w.runs} run{w.runs === 1 ? "" : "s"}</span>
          </span>
        </div>
      ))}
    </div>
  );
}

// --------------------------------------------------------------------------- the editor
export default function WorkflowView({ id, onChanged, onDeleted, leaveRef, shown = true }: {
  id: string; onChanged: () => void; onDeleted: () => void; leaveRef?: WorkflowLeave; shown?: boolean;
}) {
  const [reg, setReg] = useState<Registry | null>(null);
  const [meta, setMeta] = useState<WfList | null>(null);
  const [def, setDef] = useState<Definition | null>(null);
  const [saved, setSaved] = useState<string>(""); // the saved revision shown ("": the workflow is not published yet)
  // the unpublished draft the server keeps: the working copy is opened from it (`stored` / `layout`: as last saved)
  const [draft, setDraft] = useState<{ token: string; baseRevision: number | null; stored: string; layout: string } | null>(null);
  const [stale, setStale] = useState(false); // the draft was saved, published or discarded elsewhere
  const [layout, setLayout] = useState<Layout>({});
  const [revs, setRevs] = useState<{ revision: number; source: string; created: string }[]>([]);
  const [problems, setProblems] = useState<{ errors: Problem[]; warnings: Problem[] }>({ errors: [], warnings: [] });
  const [sel, setSel] = useState<string | null>(null);
  const [tab, setTab] = useState<"design" | "json" | "runs" | "validate">("design");
  const [msg, setMsg] = useState<{ text: string; error?: boolean; code?: string } | null>(null);
  const [json, setJson] = useState("");

  const load = useCallback(async (revision?: number) => {
    try {
      const [r, m] = await Promise.all([
        get<{ definition: Definition | null; layout: Layout; revisions: typeof revs; errors: Problem[]; warnings: Problem[]; draft?: DraftInfo | null }>(`/workflows/${id}${revision ? `?revision=${revision}` : ""}`),
        get<WfList>("/workflows"),
      ]);
      // an unpublished draft is the working copy; a workflow that is only a draft has no saved definition
      const dr = r.draft ?? null;
      const shown = dr?.definition ?? r.definition;
      if (!shown) throw new ApiError(404, "NO_WORKFLOW", `no workflow ${id}`);
      // the editor offers the capabilities of the release the definition names
      const g = await get<Registry>(`/workflows/registry${shown.registry ? `?release=${encodeURIComponent(shown.registry)}` : ""}`).catch(() => get<Registry>("/workflows/registry"));
      setDef(drawable(shown));
      setSaved(r.definition ? JSON.stringify(r.definition) : "");
      setDraft(dr ? { token: dr.token, baseRevision: dr.baseRevision, stored: JSON.stringify(dr.definition), layout: JSON.stringify(dr.layout ?? {}) } : null);
      setStale(false);
      setLayout((dr ? dr.layout : r.layout) ?? {});
      setRevs(r.revisions);
      setProblems(dr ? { errors: dr.errors.filter((p) => !noRevision(p)), warnings: dr.warnings } : { errors: r.errors, warnings: r.warnings });
      setReg(g);
      setMeta(m);
      setMsg(null);
    } catch (e) {
      setMsg({ text: (e as ApiError).message, error: true });
    }
  }, [id]);
  useEffect(() => { setSel(null); void load(); }, [load]);
  const head = revs.reduce((a, r) => Math.max(a, r.revision), 0); // the latest saved revision (0: none)

  // validate as it is edited
  useEffect(() => {
    if (!def) return;
    const t = window.setTimeout(() => {
      // a graph that was never saved has no revision yet: it is checked as the revision a save would make it
      void post<{ errors: Problem[]; warnings: Problem[] }>("/workflows/validate", { definition: def.revision ? def : { ...def, revision: head + 1 } })
        .then((r) => setProblems({ errors: r.errors, warnings: r.warnings })).catch(() => undefined);
    }, 250);
    return () => window.clearTimeout(t);
  }, [def, head]);
  useEffect(() => { if (tab === "json" && def) setJson(JSON.stringify(def, null, 2)); }, [tab]);

  const text = def ? JSON.stringify(def) : "";
  const dirty = !!def && text !== saved; // not a saved revision: it does not run and has no resolved binding
  const changed = !!def && (draft ? text !== draft.stored || JSON.stringify(layout) !== draft.layout : dirty); // differs from what the server keeps
  const base = draft ? draft.baseRevision ?? 0 : head; // the revision this edit was made on
  // Validate & Improve applies a candidate: the working copy as it is now (read after an await)
  const copyNow = useRef({ mark: "", changed: false });
  copyNow.current = { mark: JSON.stringify([text, layout]), changed };
  const edit = (f: (d: Definition) => void) => {
    setMsg((m) => (m?.error ? m : null)); // "saved …" is no longer true of what is shown
    setDef((d) => { if (!d) return d; const c = clone(d); f(c); return c; });
  };
  const handlers = useMemo(() => Object.fromEntries((reg?.handlers ?? []).map((h) => [h.name, h])), [reg]);

  const save = async () => {
    if (!def) return;
    try {
      const r = await put<{ definition: Definition; created: boolean }>(`/workflows/${id}`, { definition: def, layout, baseRevision: base });
      setDef(r.definition);
      setSaved(JSON.stringify(r.definition));
      setDraft(null); // a saved revision replaces the draft
      setStale(false);
      setMsg({ text: r.created ? `saved as revision ${r.definition.revision}` : "no change: the latest revision is the same" });
      const g = await get<{ revisions: typeof revs }>(`/workflows/${id}`);
      setRevs(g.revisions);
      onChanged();
    } catch (e) {
      const err = e as ApiError;
      const ps = (err.details?.problems as Problem[] | undefined) ?? [];
      if (ps.length) setProblems({ errors: ps, warnings: [] });
      setMsg({ text: err.code === "STALE_REVISION" ? `${err.message} (This copy is kept in the editor.)` : err.message, error: true, code: err.code });
    }
  };
  const saveDraft = async () => {
    if (!def) return false;
    const kept = { stored: text, layout: JSON.stringify(layout) };
    try {
      const r = await put<DraftInfo>(`/workflows/${id}/draft`, { definition: def, layout, baseRevision: base, token: draft?.token ?? null });
      setDraft({ token: r.token, baseRevision: r.baseRevision, ...kept });
      setStale(false);
      setMsg({ text: "draft saved (unpublished: Save publishes it as a revision once it is valid)" });
      onChanged();
      return true;
    } catch (e) {
      const err = e as ApiError;
      if (err.code === "DRAFT_CONFLICT") setStale(true);
      setMsg({ text: err.message, error: true, code: err.code });
      return false;
    }
  };
  useLayoutEffect(() => {
    if (!leaveRef || !def || def.schemaVersion === 3 || def.schemaVersion === 4) return;
    const raw = tab === "json" && json !== JSON.stringify(def, null, 2);
    if (!changed && !raw) return;
    leaveRef.current = { dirty: () => true, leave: async (proceed) => {
      const choice = await chooseAction({ title: "Unsaved workflow changes",
        message: raw ? `Apply the JSON in ${id} before saving, or discard the edits.` : `Keep the edits to ${id} as an unpublished draft?`,
        actions: [{ key: "discard", label: "Discard", danger: true }, ...(raw ? [] : [{ key: "save", label: "Save draft" }])],
      });
      if (choice === "discard" || (choice === "save" && await saveDraft())) proceed();
    } };
    return () => { leaveRef.current = null; };
  });
  const discardDraft = async () => {
    if (!window.confirm(saved ? `Discard the unpublished draft of ${id}? The saved revisions stay.` : `Discard the unpublished draft ${id}? It was never published: nothing of it stays.`)) return;
    try {
      await del(`/workflows/${id}/draft`);
      if (!saved) { onDeleted(); return; }
      await load();
      onChanged();
    } catch (e) {
      setMsg({ text: (e as ApiError).message, error: true });
    }
  };
  const layoutTimer = useRef<number | undefined>();
  // a draft keeps its own layout (saved with it); the layout of a saved workflow is stored as it is drawn
  const ownLayout = !!saved && !draft;
  const onMove = (key: string, x: number, y: number, done: boolean, moved: boolean) => {
    if (!ownLayout) {
      if (!moved) return; // selecting a node of a draft is not a change of the draft
      if (done) setMsg((m) => (m?.error ? m : null));
    }
    setLayout((l) => {
      const n = key.startsWith(DATA_PREFIX)
        ? { ...l, data: { ...(l.data ?? {}), [key.slice(DATA_PREFIX.length)]: { ...(l.data?.[key.slice(DATA_PREFIX.length)] ?? {}), x, y } } }
        : { ...l, nodes: { ...(l.nodes ?? {}), [key]: { x, y } } };
      if (done && ownLayout) {
        window.clearTimeout(layoutTimer.current);
        layoutTimer.current = window.setTimeout(() => void put(`/workflows/${id}/layout`, { layout: n }).catch(() => undefined), 200);
      }
      return n;
    });
  };
  // the derived data view of the saved revision (schema 2): folding and moving a data node is a layout change only
  const [showData, setShowData] = useState(false);
  const [derived, setDerived] = useState<DerivedRec[] | null>(null);
  const savedRev = saved ? def?.revision : undefined;
  useEffect(() => {
    if (!showData || !savedRev) { setDerived(null); return; }
    let live = true;
    get<{ data: DerivedRec[] }>(`/workflows/${encodeURIComponent(id)}/derived-data?revision=${savedRev}`)
      .then((r) => { if (live) setDerived(r.data); })
      .catch((e) => { if (live) { setDerived(null); setMsg({ text: (e as ApiError).message, error: true }); } });
    return () => { live = false; };
  }, [showData, savedRev, id]);
  const fold = (did: string) => {
    setLayout((l) => {
      const cur = l.data?.[did] ?? {};
      const n = { ...l, data: { ...(l.data ?? {}), [did]: { ...cur, folded: cur.folded === false } } };
      if (ownLayout) { // the latest layout wins over a move still waiting to be stored
        window.clearTimeout(layoutTimer.current);
        layoutTimer.current = window.setTimeout(() => void put(`/workflows/${id}/layout`, { layout: n }).catch(() => undefined), 0);
      }
      return n;
    });
  };
  const exportIt = async () => {
    try {
      // a portable project: workflow.json (the executable definition) and layout.json, in one file
      const r = await get<{ project: Record<string, unknown> }>(`/workflows/${id}/export${def?.revision ? `?revision=${def.revision}` : ""}`);
      download(`${id}-r${def?.revision ?? ""}.project.json`, r.project);
    } catch (e) {
      setMsg({ text: (e as ApiError).message, error: true });
    }
  };
  const remove = async () => {
    if (!window.confirm(saved ? `Delete the workflow ${id} and all its revisions? Its runs stay (each kept the revision it ran).` : `Delete the unpublished draft ${id}? It was never published.`)) return;
    try {
      await del(`/workflows/${id}`);
    } catch (e) {
      // a workflow that is only a draft: the draft is what there is to delete
      if ((e as ApiError).status !== 404) { setMsg({ text: (e as ApiError).message, error: true }); return; }
      await del(`/workflows/${id}/draft`).catch(() => undefined);
    }
    onDeleted();
  };
  const addNode = (handler: string) => {
    if (!def) return;
    if (handler === LOOP) { // loops do not nest: a loop is a top-level node
      let nid = "loop";
      for (let i = 2; def.nodes[nid]; i++) nid = `loop_${i}`;
      edit((d) => { d.nodes[nid] = { kind: "loop", entry: "", maxIterations: 1, carry: [], nodes: {}, next: { budget_exhausted: "" } }; });
      setSel(nid);
      return;
    }
    const h = handlers[handler];
    if (!h) return;
    const loopKey = sel ? sel.split(".")[0] : null;
    const inLoop = loopKey && def.nodes[loopKey]?.kind === "loop" ? loopKey : null;
    edit((d) => {
      const scope = inLoop ? (d.nodes[inLoop].nodes ??= {}) : d.nodes;
      const base = handler.split(".").pop()!.replace(/[^a-z0-9_]/g, "_");
      let nid = base;
      for (let i = 2; scope[nid]; i++) nid = `${base}_${i}`;
      const n: WfNode = { kind: h.kind as WfNode["kind"], handler };
      if (h.kind === "agent" && h.role) { n.role = h.role.id; n.skill = h.role.skill; }
      if (h.kind !== "end") n.next = Object.fromEntries(h.outcomes.map((o) => [o, { node: "" }]));
      if (h.kind === "wait" && h.event) n.config = { event: h.event.type, correlateBy: [...h.event.correlation], timeoutSeconds: 86400 };
      scope[nid] = n;
      setSel(inLoop ? `${inLoop}.${nid}` : nid);
    });
  };

  if (!def) return <div className="agentsys-view">{msg && <div className={msg.error ? "error-text" : "muted"} style={{ padding: 12 }}>{msg.text}</div>}</div>;
  // schema 3 / 4 (native data-flow graphs): the Data editor
  if (def.schemaVersion === 3 || def.schemaVersion === 4) return <NativeWorkflowView id={id} onChanged={onChanged} onDeleted={onDeleted} leaveRef={leaveRef} shown={shown} />;
  const release = def.registry ?? meta?.currentRelease;
  const fixtures = meta?.fixtures.filter((f) => f.workflow === id && (!f.release || f.release === release)) ?? [];
  return (
    <div className="agentsys-view wf-view" data-testid="wf-view">
      <div className="agentsys-head wf-bar" role="toolbar" aria-label="Workflow">
        <span className="agentsys-name wf-title" data-testid="wf-title">{def.title || def.id}</span>
        <div className="agentsys-tabs">
          {(["design", "json", "runs", "validate"] as const).map((t) => (
            <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)} data-testid={`wf-tab-${t}`}>{t === "json" ? "JSON" : t === "design" ? "Design" : t === "runs" ? "Runs" : "Validate"}</button>
          ))}
        </div>
        <label className="muted small">revision{" "}
          <select value={def.revision ?? ""} onChange={(e) => void load(Number(e.target.value))} data-testid="wf-revision" disabled={dirty || !!draft}
            title={draft ? "Save the draft as a revision, or discard it, first" : dirty ? "Save or discard the changes first" : "Open an earlier revision (runs pin the revision they started on)"}>
            {revs.map((r) => <option key={r.revision} value={r.revision}>{r.revision} ({r.source})</option>)}
            {!revs.some((r) => r.revision === def.revision) && <option value={def.revision ?? ""}>{def.revision ? `${def.revision} (unsaved)` : "none yet"}</option>}
          </select>
        </label>
        <span className={`agentsys-save ${msg?.error ? "error" : ""} small`} data-testid="wf-msg" data-code={msg?.code}>{msg?.text ?? (changed ? "unsaved changes" : "")}</span>
        <button className="btn small primary" disabled={!dirty || problems.errors.length > 0} onClick={() => void save()} data-testid="wf-save"
          title={problems.errors.length ? "Fix the validation errors first (Save draft keeps an incomplete graph)" : draft ? "Publish the draft as a new revision" : "Save as a new revision"}>Save</button>
        {(dirty || draft) && <button className="btn small" disabled={!changed} onClick={() => void saveDraft()} data-testid="wf-save-draft"
          title="Keep this graph as an unpublished draft, complete or not; it does not run until it is saved as a revision">Save draft</button>}
        {changed && <button className="btn small" onClick={() => void load(draft ? undefined : def.revision)} data-testid="wf-discard"
          title={draft ? "Drop the changes made since the draft was saved" : "Drop the changes"}>Discard</button>}
        <MoreMenu float className="anchored" testId="wf-more" title="Registry, export and delete">
          <span className="muted small" data-testid="wf-release" title={reg?.digest ? `manifest digest ${reg.digest}` : undefined}>
            registry <code>{def.registry ?? "?"}</code></span>
          <button className="btn small" onClick={() => void exportIt()} disabled={!saved} data-testid="wf-export"
            title={saved ? "Download the portable project: workflow.json and layout.json (keyed by workflow id, revision and node path)" : "Only a saved revision is exported"}>Export</button>
          <button className="btn small danger" onClick={() => void remove()} data-testid="wf-delete">Delete</button>
        </MoreMenu>
      </div>
      {draft && (
        <div className="wfx-banner" role="status" data-testid="wf-draft-banner" data-base={draft.baseRevision ?? 0}>
          <span>{saved ? <>This is an <b>unpublished draft</b> of revision {draft.baseRevision ?? head}: the saved revisions are unchanged.</>
            : <>This is an <b>unpublished draft</b>: the workflow is not published yet.</>} It does not run until it is valid and saved as a revision.</span>
          {stale && <span className="error-text" data-testid="wf-draft-stale">The draft changed elsewhere; this copy is kept here.{" "}
            <button className="link-btn" onClick={() => void load()} data-testid="wf-draft-reload">Reload the stored draft</button></span>}
          <button className="btn small" onClick={() => void discardDraft()} data-testid="wf-discard-draft">Discard draft</button>
        </div>
      )}
      {!draft && stale && (
        <div className="wfx-banner" role="status" data-testid="wf-draft-stale">A draft of this workflow was saved elsewhere; this copy is kept here.{" "}
          <button className="link-btn" onClick={() => void load()} data-testid="wf-draft-reload">Reload</button></div>
      )}
      {tab !== "runs" && tab !== "validate" && (problems.errors.length > 0 || problems.warnings.length > 0) && (
        <ul className="wf-problems" data-testid="wf-problems">
          {problems.errors.map((p, i) => (
            <li key={`e${i}`} className="error-text" data-testid="wf-problem" onClick={() => setSel(problemKey(p))}>
              <code>{p.path}</code> {p.message}{p.edge ? ` (edge ${p.edge.from}${p.edge.outcome ? ` · ${p.edge.outcome}` : ""}${p.edge.to ? ` → ${p.edge.to}` : ""}${p.edge.exit ? ` ⇥ ${p.edge.exit}` : ""})` : ""}
            </li>
          ))}
          {problems.warnings.map((p, i) => <li key={`w${i}`} className="wf-warning" onClick={() => setSel(problemKey(p))}><code>{p.path}</code> {p.message}</li>)}
        </ul>
      )}
      {tab === "design" && (
        <div className="agentsys-design">
          <div className="agentsys-canvas">
            <div className="agentsys-toolbar">
              <select value="" onChange={(e) => { addNode(e.target.value); e.currentTarget.value = ""; }} aria-label="Add a node" data-testid="wf-add-node">
                <option value="">+ Add a node{sel && def.nodes[sel.split(".")[0]]?.kind === "loop" ? ` to ${sel.split(".")[0]}` : ""}…</option>
                <optgroup label="loop"><option value={LOOP}>Loop (bounded iterations)</option></optgroup>
                {(["agent", "task", "wait", "end"] as const).filter((k) => reg?.handlers.some((h) => h.kind === k)).map((k) => (
                  <optgroup key={k} label={k}>
                    {reg?.handlers.filter((h) => h.kind === k).map((h) => <option key={h.name} value={h.name}>{h.title} ({h.name})</option>)}
                  </optgroup>
                ))}
              </select>
              <button className="btn small" onClick={() => { setLayout({}); if (ownLayout) void put(`/workflows/${id}/layout`, { layout: {} }).catch(() => undefined); }}
                title="Forget the node positions and lay the graph out again" data-testid="wf-relayout">Auto layout</button>
              <label className="small" title={saved ? "Draw the data each node reads and writes, derived from the registry release (never stored or run); fold, expand and move them: the layout keeps it" : "Only a saved revision has a derived data view"}>
                <input type="checkbox" checked={showData} disabled={!saved} onChange={(e) => setShowData(e.target.checked)} data-testid="wf-show-data" /> data (derived)</label>
              <span className="muted small">Drag nodes to move them; positions are a layout, not part of the definition.</span>
            </div>
            <Canvas d={def} layout={layout} sel={sel} onSel={setSel} onMove={onMove} problems={problems.errors}
              data={showData && !changed ? derived : null} onFold={fold} />
            {showData && changed && <div className="muted small" data-testid="wf-data-unsaved">The derived data view shows a saved revision: save or discard the changes first.</div>}
            <div className="agentsys-legend small">
              <span><span className="wf-swatch forward" /> next node</span>
              <span><span className="wf-swatch repeat" /> repeat (next iteration)</span>
              <span><span className="wf-swatch toexit" /> ⇥ loop exit (through the loop's port)</span>
              <span>◉ agent · ⚙ task · ⏸ wait · ■ end</span>
            </div>
          </div>
          <div className="agentsys-inspector" data-testid="wf-inspector">
            {sel?.startsWith(DATA_PREFIX) ? <DataInspector rec={derived?.find((r) => DATA_PREFIX + r.id === sel) ?? null} onSel={setSel} />
              : sel && reg ? <Inspector d={def} k={sel} reg={reg} handlers={handlers} edit={edit} problems={problems.errors} onSel={setSel}
              revision={!dirty && !draft && def.revision ? def.revision : null} />
              : <WorkflowForm d={def} edit={edit} />}
          </div>
        </div>
      )}
      {tab === "json" && (
        <div className="wf-json">
          <p className="muted small">The definition as it is saved and exported (the layout is kept apart). Apply checks it on the canvas; Save stores a new revision.
            Closed formats: <a href="/api/v1/workflows/schemas/workflow-schema-2" target="_blank" rel="noreferrer">workflow-schema-2</a> ·{" "}
            <a href="/api/v1/workflows/schemas/workflow-schema-1" target="_blank" rel="noreferrer">workflow-schema-1</a> ·{" "}
            <a href="/api/v1/workflows/schemas/layout" target="_blank" rel="noreferrer">layout</a>.</p>
          <textarea value={json} onChange={(e) => setJson(e.target.value)} spellCheck={false} data-testid="wf-json" />
          <div><button className="btn" onClick={() => {
            try {
              const v = JSON.parse(json) as Definition;
              if (!isObj(v)) throw new Error("a definition is a JSON object");
              setDef(drawable(v));
              setMsg({ text: "applied (not saved yet)" });
            } catch (e) { setMsg({ text: `not JSON: ${(e as Error).message}`, error: true }); }
          }} data-testid="wf-json-apply">Apply</button></div>
        </div>
      )}
      {tab === "validate" && <ValidatePanel key={id} target={{ kind: "workflow", workflow: id, name: def.title || def.id }} shown={shown} test="wf-validate"
        beforeApply={async () => {
          // unsaved edits are stored as the draft first, so the server asks before the candidate replaces them
          if (copyNow.current.changed) {
            const choice = await chooseAction({ title: "Unsaved workflow changes",
              message: `${id} has edits that are not saved. Save them as the draft first; applying the candidate then asks before it replaces that draft.`,
              actions: [{ key: "save", label: "Save draft and continue" }] });
            if (choice !== "save" || !(await saveDraft())) return false;
          }
          return copyNow.current.mark;
        }}
        onApplied={(a, mark) => {
          onChanged();
          // the applied revision is read in, unless the working copy was edited while the apply ran
          if (copyNow.current.mark === mark && !copyNow.current.changed) void load();
          else setMsg({ text: `A candidate was applied as ${a.label}; the editor keeps the edits made meanwhile, on the earlier revision.`, error: true });
        }} />}
      {tab === "runs" && <Runs wf={id} def={def} fixtures={fixtures} live={meta?.live ?? null} dirty={dirty} onChanged={onChanged} inputFields={reg?.fields.filter((f) => f.input) ?? []}
        blocked={!dirty ? null : !saved ? "This workflow is an unpublished draft: only a saved, valid revision runs. Finish the graph and Save it as a revision first."
          : draft ? `The graph shown is an unpublished draft of revision ${draft.baseRevision ?? head}: Save it as a revision (or discard the draft) to run it.`
          : "The graph has unsaved changes: a run pins a saved revision. Save it (or discard the changes) first."} />}
    </div>
  );
}

function WorkflowForm({ d, edit }: { d: Definition; edit: (f: (d: Definition) => void) => void }) {
  return (
    <div className="agentsys-form" data-testid="wf-form">
      <h4>Workflow <code>{d.id}</code></h4>
      <label>Title<input value={d.title ?? ""} onChange={(e) => edit((x) => { x.title = e.target.value; })} data-testid="wf-title-input" /></label>
      <label>Description<textarea rows={4} value={d.description ?? ""} onChange={(e) => edit((x) => { x.description = e.target.value; })} /></label>
      <label>Entry node
        <select value={d.entry} onChange={(e) => edit((x) => { x.entry = e.target.value; })} data-testid="wf-entry">
          {!d.nodes[d.entry] && <option value={d.entry}>{d.entry ? `${d.entry} (no such node)` : "…"}</option>}
          {Object.keys(d.nodes).map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <p className="muted small">Select a node to edit it. Agents return a registered outcome and data; only the routes drawn here decide where the run goes next.</p>
    </div>
  );
}

/** A derived data node of a schema-2 graph: read-only, it is computed from the registry's port maps. */
function DataInspector({ rec, onSel }: { rec: DerivedRec | null; onSel: (k: string | null) => void }) {
  if (!rec) return <div className="muted">This data node is not in the derived view.</div>;
  return (
    <div className="wf-inspector" data-testid="wf-data-inspector">
      <h4>◇ {rec.id} <span className="muted small">derived data · {rec.type}{rec.input ? " · run input" : ""}</span></h4>
      <p className="muted small">Derived from the registry release's port maps: it is not stored in the definition and is not
        a step of the run. Folding and moving it change the layout only.{rec.visibility ? ` Readers: ${rec.visibility.join(", ")}.` : ""}</p>
      <div className="small"><b>Versions</b> (one per producer port)</div>
      <ul className="small">{rec.producers.map((p) => <li key={p.version}>{p.node
        ? <a href="#" onClick={(e) => { e.preventDefault(); onSel(p.node); }}><code>{p.version}</code></a> : <code>{p.version}</code>}</li>)}</ul>
      <div className="small"><b>Read by</b> (the versions that may reach the read along the routes)</div>
      <ul className="small" data-testid="wf-data-readers">{rec.readers.map((r) => (
        <li key={`${r.node}.${r.port}`}><a href="#" onClick={(e) => { e.preventDefault(); onSel(r.node); }}><code>{r.node}.{r.port}</code></a>
          {r.via && <span className="muted"> via {r.via}</span>} reads {r.reads.map((x) => <code key={x}>{x} </code>)}</li>))}</ul>
    </div>
  );
}

function Inspector({ d, k, reg, handlers, edit, problems, onSel, revision }: {
  d: Definition; k: string; reg: Registry; handlers: Record<string, HandlerInfo>; edit: (f: (d: Definition) => void) => void; problems: Problem[]; onSel: (k: string | null) => void;
  /** The saved revision the graph shown is (null: edited, a draft or never saved — its nodes have no resolved binding). */
  revision: number | null;
}) {
  const [loopId, childId] = k.includes(".") ? k.split(".") : [null, k];
  const loop = loopId ? d.nodes[loopId] : null;
  const n = loop ? loop.nodes?.[childId] : d.nodes[childId];
  if (!n) return <div className="muted">The node {k} is gone.</div>;
  const at = (x: Definition): WfNode => (loopId ? x.nodes[loopId].nodes![childId] : x.nodes[childId]);
  const mine = problems.filter((p) => problemKey(p) === k);
  const remove = () => {
    edit((x) => { if (loopId) delete x.nodes[loopId].nodes![childId]; else delete x.nodes[childId]; });
    onSel(null);
  };
  const errs = mine.length > 0 && <ul className="wf-problems inline">{mine.map((p, i) => <li key={i} className="error-text"><code>{p.path.split(".").slice(-2).join(".")}</code> {p.message}</li>)}</ul>;
  if (n.kind === "loop") return <LoopInspector id={childId} n={n} d={d} reg={reg} edit={(f) => edit((x) => f(x.nodes[childId]))} errs={errs} onRemove={remove} />;
  const h = handlers[n.handler ?? ""];
  const siblings = Object.keys(loop ? loop.nodes ?? {} : d.nodes).filter((x) => x !== childId);
  const reasons = Object.keys(loop?.next ?? {});
  return (
    <div className="agentsys-form" data-testid="wf-node-form">
      <h4>{KIND_ICON[n.kind]} <code>{k}</code> <span className="muted small">{n.kind}</span>
        <button className="btn small" style={{ marginLeft: "auto" }} onClick={remove} data-testid="wf-node-remove">Remove</button></h4>
      {errs}
      <label>Handler
        <select value={n.handler} onChange={(e) => edit((x) => {
          const t = at(x);
          t.handler = e.target.value;
          const nh = handlers[e.target.value];
          if (nh && t.kind !== "end") t.next = Object.fromEntries(nh.outcomes.map((o) => [o, t.next?.[o] ?? { node: "" }]));
          delete t.inputs;
          delete t.outputs;
          if (nh?.role) { t.role = nh.role.id; t.skill = nh.role.skill; } else { delete t.role; delete t.skill; }
        })} data-testid="wf-handler">
          {reg.handlers.filter((x) => x.kind === n.kind).map((x) => <option key={x.name} value={x.name}>{x.title} ({x.name})</option>)}
          {!h && <option value={n.handler}>{n.handler} (not registered)</option>}
        </select>
      </label>
      {h && <p className="muted small">{h.doc}</p>}
      {h?.role && (
        <div className="wf-facts small" data-testid="wf-role">
          <div><b>Role</b> {h.role.title} <code data-testid="wf-role-id">{n.role ?? h.role.id}</code>
            {n.role && n.role !== h.role.id && <span className="error-text"> (the handler runs as {h.role.id})</span>}</div>
          <div><b>Skill</b>{" "}
            <select value={n.skill ?? h.role.skill} aria-label="Skill revision" data-testid="wf-skill"
              onChange={(e) => edit((x) => { const t = at(x); t.role = h.role!.id; t.skill = e.target.value; })}>
              {[...new Set([...(h.role.skills ?? [h.role.skill]), n.skill ?? h.role.skill])].map((r) => <option key={r} value={r}>{r}</option>)}
            </select> (pinned, with its content hash, when a run starts)</div>
          <div><b>Tools</b> {h.role.tools.length ? h.role.tools.map((t) => <code key={t}>{t} </code>) : "none"}</div>
          {h.role.resources.length > 0 && <div><b>Resources</b> {h.role.resources.join(", ")}</div>}
        </div>
      )}
      {n.kind === "agent" && (
        <div className="wfx-bound" data-testid="wf-bound-skill">
          {revision != null ? <button className="btn small" data-testid="wf-open-skill" title={`Open the Skill this node binds in revision ${revision}, read-only (a draft made from it is separate: the workflow keeps its Skill)`}
            onClick={() => openSkillPackage(boundSkillId({ host: "local", workflow: d.id, revision, nodePath: k.split("."), returnTo: `wf:${d.id}` }))}>Open bound Skill</button>
            : <span className="muted small" data-testid="wf-skill-unresolved">unsaved graph: no resolved binding — save a revision first</span>}
        </div>
      )}
      {h?.identity && <div className="wf-facts small"><b>Runs as</b> {h.identity}</div>}
      {h && h.inputs.length > 0 && (
        <fieldset className="wf-fieldset" data-testid="wf-inputs"><legend>Inputs {n.inputs ? "(explicit map: replaces the defaults)" : "(defaults)"}</legend>
          {h.inputs.map((p) => {
            const fixed = p.source.startsWith("view.");
            const options = fixed ? [p.source] : [...reg.fields.filter((f) => f.type === p.type).map((f) => `${f.input ? "input" : "state"}.${f.name}`)];
            // an explicit map replaces the defaults: a port missing from it is unbound
            const cur = n.inputs ? n.inputs[p.name] ?? "" : p.source;
            return (
              <label key={p.name} className="wf-inline" data-testid="wf-input" data-port={p.name}>{p.name}{p.required === false ? <span className="muted small"> optional</span> : <span className="small"> required</span>} <span className="muted small">{p.type}</span>
                <select value={cur} disabled={fixed} onChange={(e) => edit((x) => {
                  const t = at(x);
                  const base = t.inputs ?? Object.fromEntries(h.inputs.filter((q) => !q.source.startsWith("view.")).map((q) => [q.name, q.source]));
                  const v = { ...base };
                  if (e.target.value) v[p.name] = e.target.value; else delete v[p.name];
                  t.inputs = v;
                })}>
                  {n.inputs && <option value="">(not bound)</option>}
                  {[...new Set([p.source, ...options, cur].filter(Boolean))].map((o) => <option key={o} value={o}>{o}{o === p.source ? " (default)" : ""}</option>)}
                </select>
              </label>
            );
          })}
          {n.inputs && <button className="btn small" onClick={() => edit((x) => { delete at(x).inputs; })} data-testid="wf-inputs-reset">Use the defaults</button>}
        </fieldset>
      )}
      {h && (h.outputs?.length ?? 0) > 0 && (
        <fieldset className="wf-fieldset" data-testid="wf-outputs"><legend>Outputs {n.outputs ? "(explicit map)" : "(defaults)"}</legend>
          {h.outputs!.map((o) => {
            const options = reg.fields.filter((f) => !f.input && f.type === o.type).map((f) => `state.${f.name}`);
            const cur = n.outputs ? n.outputs[o.name] ?? "" : o.target;
            return (
              <label key={o.name} className="wf-inline" data-testid="wf-output" data-port={o.name}>{o.name} <span className="muted small">{o.type}</span>
                <select value={cur} onChange={(e) => edit((x) => {
                  const t = at(x);
                  const v = { ...(t.outputs ?? Object.fromEntries(h.outputs!.map((q) => [q.name, q.target]))) };
                  if (e.target.value) v[o.name] = e.target.value; else delete v[o.name];
                  t.outputs = v;
                })}>
                  {n.outputs && <option value="">(not written)</option>}
                  {[...new Set([o.target, ...options, cur].filter(Boolean))].map((x) => <option key={x} value={x}>{x}{x === o.target ? " (default)" : ""}</option>)}
                </select>
              </label>
            );
          })}
          {n.outputs && <button className="btn small" onClick={() => edit((x) => { delete at(x).outputs; })}>Use the defaults</button>}
        </fieldset>
      )}
      {h && !h.outputs?.length && h.writes.length > 0 && <div className="wf-facts small"><b>Writes</b> {h.writes.map((w) => <code key={w.name}>{w.name} </code>)}</div>}
      {h && Object.keys(h.grants ?? {}).length > 0 && (
        <div className="wf-facts small" data-testid="wf-grants"><b>Tool grants</b> {Object.entries(h.grants!).map(([t, g]) => <span key={t}><code>{t}</code>: {g.join(", ") || "—"} </span>)}</div>
      )}
      {n.kind === "wait" && (
        <fieldset className="wf-fieldset" data-testid="wf-wait-form"><legend>Wait</legend>
          <label>Event<input value={n.config?.event ?? ""} onChange={(e) => edit((x) => { at(x).config = { ...at(x).config, event: e.target.value }; })} data-testid="wf-wait-event" /></label>
          <div className="agentsys-checks"><span className="small">Correlate by</span>
            {(h?.event?.correlation ?? n.config?.correlateBy ?? []).map((c) => (
              <label key={c}><input type="checkbox" checked={(n.config?.correlateBy ?? []).includes(c)} onChange={(e) => edit((x) => {
                const cur = new Set(at(x).config?.correlateBy ?? []);
                if (e.target.checked) cur.add(c); else cur.delete(c);
                at(x).config = { ...at(x).config, correlateBy: (h?.event?.correlation ?? [...cur]).filter((v) => cur.has(v)) };
              })} />{c}</label>
            ))}
          </div>
          <label>Timeout (seconds)<input type="number" min={1} value={n.config?.timeoutSeconds ?? ""} data-testid="wf-wait-timeout"
            onChange={(e) => edit((x) => { at(x).config = { ...at(x).config, timeoutSeconds: Number(e.target.value) }; })} /></label>
          <p className="muted small">The wait is registered before the run yields; an event that arrives first is kept and matched. When the timeout passes, the node takes its <code>timeout</code> outcome.</p>
        </fieldset>
      )}
      {n.kind === "end" && h?.statuses && (
        <div className="wf-facts small" data-testid="wf-statuses"><b>Terminal status by exit reason</b>
          <table className="wf-table"><tbody>{Object.entries(h.statuses).map(([r, s]) => <tr key={r}><td><code>{r}</code></td><td>{s}</td></tr>)}</tbody></table>
        </div>
      )}
      {n.kind !== "end" && (
        <fieldset className="wf-fieldset" data-testid="wf-routes"><legend>Routes (one per outcome)</legend>
          {Object.keys({ ...Object.fromEntries((h?.outcomes ?? []).map((o) => [o, 1])), ...(n.next ?? {}) }).map((o) => {
            const t = tr(n.next?.[o]);
            const type = t.repeat !== undefined ? "repeat" : t.exit !== undefined ? "exit" : "node";
            const target = t.node ?? t.repeat ?? t.exit ?? "";
            const unknown = h && !h.outcomes.includes(o);
            const set = (nt: Transition) => edit((x) => { at(x).next = { ...(at(x).next ?? {}), [o]: nt }; });
            return (
              <div key={o} className={`wf-route ${unknown ? "bad" : ""}`} data-testid="wf-route" data-outcome={o}>
                <code>{o}</code>
                {unknown ? <button className="btn small" onClick={() => edit((x) => { delete at(x).next![o]; })}>remove (not an outcome of {n.handler})</button> : <>
                  <select value={n.next?.[o] === undefined ? "" : type} onChange={(e) => set({ [e.target.value || "node"]: "" })} aria-label={`Route kind for ${o}`}>
                    {n.next?.[o] === undefined && <option value="">(no route)</option>}
                    <option value="node">next node</option>
                    {loop && <option value="repeat">repeat (next iteration)</option>}
                    {loop && <option value="exit">exit the loop</option>}
                  </select>
                  {type === "exit" ? (
                    <select value={target} onChange={(e) => set({ exit: e.target.value })} aria-label={`Exit reason for ${o}`} data-testid="wf-route-target">
                      <option value="">…</option>
                      {[...new Set([...reasons, target].filter(Boolean))].map((r) => <option key={r} value={r}>{r}{reasons.includes(r) ? "" : " (no loop exit)"}</option>)}
                    </select>
                  ) : (
                    <select value={target} onChange={(e) => set({ [type]: e.target.value })} aria-label={`Target for ${o}`} data-testid="wf-route-target">
                      <option value="">…</option>
                      {[...new Set([...(type === "repeat" ? Object.keys(loop?.nodes ?? {}) : siblings), target].filter(Boolean))].map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  )}
                </>}
              </div>
            );
          })}
        </fieldset>
      )}
    </div>
  );
}

function LoopInspector({ id, n, d, reg, edit, errs, onRemove }: {
  id: string; n: WfNode; d: Definition; reg: Registry; edit: (f: (n: WfNode) => void) => void; errs: React.ReactNode; onRemove: () => void;
}) {
  const [reason, setReason] = useState("");
  const tops = Object.keys(d.nodes).filter((x) => x !== id);
  return (
    <div className="agentsys-form" data-testid="wf-loop-form">
      <h4>↻ <code>{id}</code> <span className="muted small">loop</span>
        <button className="btn small" style={{ marginLeft: "auto" }} onClick={onRemove} data-testid="wf-loop-remove">Remove</button></h4>
      {errs}
      <div className="agentsys-row">
        <label>Max iterations<input type="number" min={1} max={50} value={n.maxIterations ?? ""} data-testid="wf-loop-max"
          onChange={(e) => edit((x) => { x.maxIterations = Number(e.target.value); })} /></label>
        <label>Entry
          <select value={n.entry ?? ""} onChange={(e) => edit((x) => { x.entry = e.target.value; })} data-testid="wf-loop-entry">
            {!n.nodes?.[n.entry ?? ""] && <option value={n.entry ?? ""}>{n.entry ? `${n.entry} (no such node)` : "…"}</option>}
            {Object.keys(n.nodes ?? {}).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
      </div>
      <p className="muted small">A repeat past the last iteration leaves through <code>budget_exhausted</code>; no further iteration starts.
        Each repeat starts the next iteration with only the carried fields.</p>
      <fieldset className="wf-fieldset"><legend>Carried into the next iteration</legend>
        <div className="agentsys-checks wf-carry" data-testid="wf-loop-carry">
          {reg.fields.filter((f) => !f.input).map((f) => (
            <label key={f.name} title={f.doc}><input type="checkbox" checked={(n.carry ?? []).includes(f.name)} onChange={(e) => edit((x) => {
              const c = new Set(x.carry ?? []);
              if (e.target.checked) c.add(f.name); else c.delete(f.name);
              x.carry = reg.fields.map((g) => g.name).filter((g) => c.has(g));
            })} />{f.name} <span className="muted small">{f.type}</span></label>
          ))}
        </div>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="wf-loop-exits"><legend>Exits (reason → next node)</legend>
        {Object.entries(n.next ?? {}).map(([r, t]) => (
          <div key={r} className="wf-route" data-testid="wf-loop-exit" data-reason={r}>
            <code>{r}</code>
            <select value={typeof t === "string" ? t : tr(t).node ?? ""} onChange={(e) => edit((x) => { x.next = { ...(x.next ?? {}), [r]: e.target.value }; })}
              aria-label={`Next node after the exit ${r}`} data-testid="wf-loop-exit-target">
              <option value="">…</option>
              {tops.map((s) => <option key={s}>{s}</option>)}
            </select>
            {r !== "budget_exhausted" && <button className="icon-btn small" title="Remove this exit" onClick={() => edit((x) => { delete x.next![r]; })}>×</button>}
          </div>
        ))}
        <div className="wf-route">
          <input value={reason} placeholder="new exit reason" onChange={(e) => setReason(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))} aria-label="New exit reason" data-testid="wf-loop-exit-new" />
          <button className="btn small" disabled={!reason || n.next?.[reason] !== undefined} onClick={() => { edit((x) => { x.next = { ...(x.next ?? {}), [reason]: tops[0] ?? "" }; }); setReason(""); }} data-testid="wf-loop-exit-add">Add exit</button>
        </div>
      </fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- runs
function Badge({ r }: { r: RunRow }) {
  return r.synthetic
    ? <span className="wf-badge fixture" data-testid="wf-badge" title="Seeded fixture: scripted models, synthetic sources, fake GitHub and benchmark, controllable clock">FIXTURE · {r.fixture} · synthetic data</span>
    : <span className="wf-badge live" data-testid="wf-badge" title="Live adapters: real models, sources, GitHub and benchmarks">LIVE</span>;
}

/** What a typed-inputs form starts with: every input field of the release, with a value of its type to replace. */
function blankInputs(fields: Registry["fields"]): string {
  const zero = (t: string) => (/^(int|float|number)/.test(t) ? 0 : /^bool/.test(t) ? false : /^str/.test(t) ? "" : /^(list|tuple)/.test(t) ? [] : null);
  return JSON.stringify(Object.fromEntries(fields.map((f) => [f.name, zero(f.type)])), null, 2);
}

function Runs({ wf, def, fixtures, live, dirty, onChanged, inputFields, blocked }: {
  wf: string; def: Definition; fixtures: Fixture[]; live: LiveStatus | null; dirty: boolean; onChanged: () => void;
  inputFields: Registry["fields"]; /** Why the graph shown cannot run (it is not a saved revision), or null. */ blocked: string | null;
}) {
  const [inputs, setInputs] = useState(() => blankInputs(inputFields));
  const [rows, setRows] = useState<RunRow[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [run, setRun] = useState<RunDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [autopilot, setAutopilot] = useState(true);
  const [liveInputs, setLiveInputs] = useState<string | null>(null);
  // whose view of a run is shown: the host's whole record, or one simulated principal's (the author's leaves out the
  // role-private material of trusted steps: views2.py)
  const [viewer, setViewer] = useState<"" | "author" | "reviewer">("");
  const loadRows = useCallback(async () => {
    try {
      const r = await get<{ runs: RunRow[] }>(`/workflows/runs/list?workflow=${encodeURIComponent(wf)}`);
      setRows(r.runs);
      setOpen((o) => o ?? r.runs[0]?.id ?? null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [wf]);
  useEffect(() => { void loadRows(); }, [loadRows]);
  const refresh = useCallback(async (rid: string) => {
    const r = await get<RunDetail>(`/workflows/runs/${rid}${viewer ? `?as=${viewer}` : ""}`);
    setRun(r);
    setRows((rs) => rs.map((x) => (x.id === r.id ? { ...x, ...r } : x)));
    return r;
  }, [viewer]);
  useEffect(() => {
    if (!open) { setRun(null); return; }
    let alive = true;
    let t: number | undefined;
    const tick = async () => {
      try {
        const r = await refresh(open);
        if (alive && ACTIVE(r.status) && !(r.status === "waiting" && r.mode === "fixture" && !r.autopilot)) t = window.setTimeout(() => void tick(), 1200);
      } catch (e) {
        if (alive) setErr((e as ApiError).message);
      }
    };
    void tick();
    return () => { alive = false; window.clearTimeout(t); };
  }, [open, refresh]);
  const start = async (body: Record<string, unknown>) => {
    setErr(null);
    try {
      const r = await post<RunRow>(`/workflows/${wf}/runs`, { revision: def.revision, ...body });
      setRows((rs) => [r, ...rs]);
      setOpen(r.id);
      onChanged();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const act = async (path: string, body: Record<string, unknown> = {}) => {
    if (!run) return;
    setErr(null);
    try {
      await post(`/workflows/runs/${run.id}/${path}`, body);
      await refresh(run.id);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const startInputs = () => {
    let v: unknown;
    try { v = JSON.parse(inputs); } catch (e) { setErr(`inputs are not JSON: ${(e as Error).message}`); return; }
    if (!isObj(v)) { setErr("inputs are a JSON object: input name → value"); return; }
    void start({ mode: "fixture", inputs: v });
  };
  // the reference releases need the world of one of their fixtures (sources, a benchmark, GitHub); any other
  // release runs an authored graph in a bare world with the inputs typed here
  const bareWorld = !!def.registry && !/^reference@/.test(def.registry);
  const liveReady = !!live && !!(live.model.provider || live.model.model) && (wf !== "kernel-performance-optimization" || live.bench.length > 0) && (wf !== "wiki-evidence-review" || live.sources.length > 0);
  return (
    <div className="wf-runs" data-testid="wf-runs">
      {blocked && <div className="wfx-banner" role="status" data-testid="wf-run-blocked">{blocked}</div>}
      <div className="wf-start">
        <span className="small"><b>Seeded fixtures</b> (synthetic data, deterministic{def.registry ? `, ${def.registry}` : ""}):</span>
        {fixtures.length === 0 && <span className="muted small" data-testid="wf-no-fixture">{bareWorld ? "none for this release"
          : `none for this workflow: the handlers of ${def.registry} run in the worlds of its shipped fixtures, or live`}</span>}
        {fixtures.map((f) => (
          <button key={f.name} className="btn small wf-fixture-btn" disabled={dirty} onClick={() => void start({ mode: "fixture", fixture: f.name, autopilot })}
            title={dirty ? "Save the definition first (runs pin a saved revision)" : `${f.title}${f.expected ? ` — expected: ${f.expected.join(" / ")}` : ""}`}
            data-testid="wf-start-fixture" data-fixture={f.name}>▶ {f.name}</button>
        ))}
        <label className="small" title="The synthetic world merges the PRs and delivers its events by itself; off: use the fixture controls of the run">
          <input type="checkbox" checked={autopilot} onChange={(e) => setAutopilot(e.target.checked)} data-testid="wf-autopilot" /> autopilot</label>
        <span className="wf-sep" />
        <button className="btn small" disabled={dirty} onClick={() => setLiveInputs((v) => (v == null ? JSON.stringify(fixtures[0]?.inputs ?? {}, null, 2) : null))}
          data-testid="wf-live-toggle" title={liveReady ? "Start a run on the live adapters" : "The live adapters are not configured: see [workflows] in docs/CONFIGURATION.md"}>▶ Live run…</button>
      </div>
      {fixtures.length === 0 && bareWorld && (
        <div className="wf-live-form" data-testid="wf-run-inputs-form">
          <p className="small"><b>Run with typed inputs</b>: {def.registry ?? "this release"} ships no fixture for this workflow, so the graph runs with the inputs given here
            {inputFields.length > 0 && <> ({inputFields.map((f) => `${f.name}: ${f.type}`).join(", ")})</>}. The run pins revision {def.revision ?? "—"}.</p>
          <textarea rows={Math.min(10, Math.max(3, inputFields.length + 2))} value={inputs} onChange={(e) => setInputs(e.target.value)} spellCheck={false} aria-label="Run inputs (JSON)" data-testid="wf-run-inputs" />
          <div><button className="btn primary small" disabled={dirty} onClick={startInputs} data-testid="wf-start-inputs"
            title={dirty ? "Save the definition first (runs pin a saved revision)" : `Start a run of revision ${def.revision} with these inputs`}>▶ Run with these inputs</button></div>
        </div>
      )}
      {liveInputs != null && (
        <div className="wf-live-form" data-testid="wf-live-form">
          <p className="small">{liveReady ? "Live adapters" : <b className="error-text">Live adapters not fully configured</b>}: model {live?.model.provider ?? "default"}{live?.model.model ? ` / ${live.model.model}` : ""}
            · sources {live?.sources.join(", ") || "none"} · bench {live?.bench.join(", ") || "none"} · GitHub {live?.github}. The inputs below are the fixture's: replace them with real ones.</p>
          <textarea rows={8} value={liveInputs} onChange={(e) => setLiveInputs(e.target.value)} spellCheck={false} data-testid="wf-live-inputs" />
          <button className="btn primary" onClick={() => {
            try { void start({ mode: "live", inputs: JSON.parse(liveInputs) }); setLiveInputs(null); } catch (e) { setErr(`inputs are not JSON: ${(e as Error).message}`); }
          }} data-testid="wf-live-start">Start live run</button>
        </div>
      )}
      {err && <div className="error-text" data-testid="wf-run-error">{err}</div>}
      <div className="small wf-run-viewer">
        <label title="Show the run as the host keeps it, or as a simulated principal may see it: the author's view leaves out the reviewer's reasons, the researcher's queries and tool-call arguments">
          view as{" "}<select value={viewer} onChange={(e) => setViewer(e.target.value as typeof viewer)} data-testid="wf-run-viewer">
            <option value="">host (whole run)</option><option value="author">author</option><option value="reviewer">reviewer</option>
          </select></label>
        {viewer === "author" && <span className="muted"> · role-private material of trusted steps is shown as <code>restricted</code></span>}
      </div>
      <div className="wf-runs-body">
        <div className="wf-run-list">
          {rows.length === 0 && <div className="muted small">No run yet.</div>}
          {rows.map((r) => (
            <div key={r.id} className={`list-item wf-run-item ${r.id === open ? "selected" : ""}`} role="button" tabIndex={0} onClick={() => setOpen(r.id)}
              onKeyDown={(e) => { if (e.key === "Enter") setOpen(r.id); }} data-testid="wf-run-item">
              <span className={`wf-status s-${r.status}`}>{r.status}</span>
              <span className={`small wf-mode ${r.synthetic ? "fixture" : "live"}`} data-testid="wf-run-mode">{r.synthetic ? `FIXTURE · ${r.fixture}` : "LIVE"} · r{r.revision}{r.release ? ` · ${r.release}` : ""}</span>
              <span className="muted small">{new Date(r.created).toLocaleString()}</span>
            </div>
          ))}
        </div>
        {run && <RunView run={run} act={act} />}
      </div>
    </div>
  );
}

const FIXTURE_ACTIONS: Record<string, { label: string; title?: string; testid: string }> = {
  merge: { label: "Merge the waiting PR", testid: "wf-fx-merge" },
  push: { label: "Push a changed head", title: "Push a new head to the PR (the merge then is not of the gated head)", testid: "wf-fx-push" },
  advance_clock: { label: "Advance the clock 1 day", testid: "wf-fx-clock" },
  continue: { label: "Continue", testid: "wf-fx-continue" },
};

function decisionText(d: Record<string, unknown> | null): string {
  if (!d) return "";
  return Object.entries(d).filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => `${k}: ${short(v, 70)}`).join(" · ");
}

function RunView({ run, act }: { run: RunDetail; act: (path: string, body?: Record<string, unknown>) => Promise<void> }) {
  const [sel, setSel] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const loopDef = run.loop ? run.definition.nodes[run.loop] : null;
  const wait = run.waits.find((w) => w.status === "active");
  const retries = run.transitions.filter((t) => t.kind === "retry").length;
  const states = useMemo(() => {
    const s: Record<string, NodeState> = {};
    for (const t of run.transitions) if (t.node && t.kind !== "start") s[t.loop ? `${t.loop}.${t.node}` : t.node] = "visited";
    const key = run.node ? (run.loop ? `${run.loop}.${run.node}` : run.node) : null;
    if (key) s[key] = run.status === "failed" ? "failed" : run.status === "waiting" ? "waiting" : ACTIVE(run.status) ? "active" : "visited";
    if (run.loop) s[run.loop] = ACTIVE(run.status) ? "active" : "visited";
    return s;
  }, [run]);
  const iterations = useMemo(() => {
    const m = new Map<number, TransitionRow[]>();
    for (const t of run.transitions) m.set(t.iteration, [...(m.get(t.iteration) ?? []), t]);
    return [...m.entries()];
  }, [run.transitions]);
  const shown = sel ? run.transitions.filter((t) => (t.loop ? `${t.loop}.${t.node}` : t.node) === sel || (!sel.includes(".") && t.loop === sel)) : null;
  const denied = (i: RunDetail["invocations"][number]) => i.authz.filter((a) => !a.allowed);
  return (
    <div className="wf-run" data-testid="wf-run">
      <div className="wf-run-head">
        <Badge r={run} />
        <span className={`wf-status s-${run.status}`} data-testid="wf-run-status">{run.status}</span>
        {run.exitReason && <span className="small">exit <code data-testid="wf-run-exit">{run.exitReason}</code></span>}
        {run.errorCode && <span className="error-text small" data-testid="wf-run-errorcode">{run.errorCode}: {run.error}</span>}
        <span className="muted small">{run.workflow} r{run.revision}{run.release ? <> · registry <code data-testid="wf-run-release">{run.release}</code></> : null} · <code>{run.id.slice(0, 8)}</code></span>
      </div>
      <div className="wf-facts-grid small" data-testid="wf-run-facts">
        <div><b>Active node</b> <span data-testid="wf-run-node">{!ACTIVE(run.status) ? `none (${run.status} at ${run.node ?? "—"})` : run.node ? `${run.loop ? run.loop + " › " : ""}${run.node}` : "—"}</span></div>
        <div><b>Iteration</b> <span data-testid="wf-run-iteration">{run.iteration}{loopDef?.maxIterations ? ` of at most ${loopDef.maxIterations}` : ""}</span></div>
        <div><b>Attempt</b> {run.attempt} · {retries} retr{retries === 1 ? "y" : "ies"} in this run</div>
        <div><b>Waiting for</b> <span data-testid="wf-run-wait">{wait ? `${wait.event} (${Object.entries(wait.correlation).map(([k, v]) => `${k}=${v}`).join(", ")}) until ${run.world ? `fixture clock ${wait.deadline}` : new Date(wait.deadline * 1000).toLocaleString()}` : "—"}</span></div>
      </div>
      {(run.status === "waiting" || ACTIVE(run.status)) && (
        <div className="wf-controls" data-testid="wf-controls">
          {run.mode === "fixture" ? <>
            <span className="small muted">Synthetic world:</span>
            {(run.actions ?? ["merge", "push", "advance_clock", "continue"]).map((a) => {
              const known = FIXTURE_ACTIONS[a];
              const needsWait = a === "merge" || a === "push";
              return (
                <button key={a} className="btn small" disabled={needsWait && !wait} title={known?.title ?? `Fixture action ${a}`}
                  onClick={() => void act("fixture", a === "advance_clock" ? { action: a, seconds: 86401 } : { action: a })}
                  data-testid={known?.testid ?? "wf-fx-action"} data-action={a}>{known?.label ?? a.replace(/_/g, " ")}</button>
              );
            })}
          </> : <>
            <button className="btn small" disabled={!wait} onClick={() => void act("poll")} data-testid="wf-poll" title="Ask GitHub whether the PR is merged">Check the merge on GitHub</button>
          </>}
        </div>
      )}
      <Canvas d={run.definition} layout={{}} sel={sel} onSel={setSel} problems={[]} states={states} readOnly />
      {sel && <div className="small muted" style={{ padding: "4px 12px" }}>Showing the transitions of <code>{sel}</code> — <button className="link-btn" onClick={() => setSel(null)}>show all</button></div>}
      <h4 className="wf-h">Iteration trace</h4>
      <div className="wf-trace" data-testid="wf-trace">
        {iterations.map(([it, ts]) => {
          const list = shown ? ts.filter((t) => shown.includes(t)) : ts;
          if (!list.length) return null;
          return (
            <div key={it} className="wf-iteration" data-testid="wf-iteration" data-iteration={it}>
              <div className="wf-iteration-head">{it ? `Iteration ${it}` : "Outside the loop"}</div>
              <table className="wf-table">
                <thead><tr><th>#</th><th>kind</th><th>node</th><th>outcome</th><th>route</th><th>decision used</th><th>note</th></tr></thead>
                <tbody>
                  {list.map((t) => (
                    <tr key={t.seq} className={`k-${t.kind}`} onClick={() => setExpanded(expanded === t.seq ? null : t.seq)} data-testid="wf-transition" data-kind={t.kind}>
                      <td>{t.seq}</td><td>{t.kind}{t.attempt > 1 ? ` (attempt ${t.attempt})` : ""}</td><td><code>{t.node}</code></td><td>{t.outcome}</td>
                      <td>{t.route ? short(t.route, 50) : ""}</td>
                      <td className="wf-decision">{expanded === t.seq ? <pre>{JSON.stringify({ decision: t.decision, patch: t.patch, opId: t.opId }, null, 1)}</pre> : decisionText(t.decision)}</td>
                      <td>{t.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        })}
      </div>
      <h4 className="wf-h">Artifacts</h4>
      <table className="wf-table" data-testid="wf-artifacts">
        <thead><tr><th>kind</th><th>reference</th><th>iteration</th><th>node</th><th>data</th></tr></thead>
        <tbody>{run.artifacts.map((a) => (
          <tr key={a.id}><td>{a.kind}</td><td>{a.url && !run.synthetic ? <a href={a.url} target="_blank" rel="noreferrer">{a.ref}</a> : <code>{a.ref}</code>}{run.synthetic ? <span className="muted small"> (synthetic)</span> : ""}</td>
            <td>{a.iteration}</td><td>{a.node}</td><td className="wf-decision">{short(a.data, 120)}</td></tr>
        ))}</tbody>
      </table>
      <h4 className="wf-h">Agent invocations</h4>
      <table className="wf-table" data-testid="wf-invocations">
        <thead><tr><th>iteration</th><th>node</th><th>role</th><th>skill (pinned)</th><th>tools</th><th>denied calls</th><th>outcome</th></tr></thead>
        <tbody>{run.invocations.map((i) => (
          <tr key={i.id}><td>{i.iteration}{i.attempt > 1 ? ` · attempt ${i.attempt}` : ""}</td><td>{i.node}</td><td><code>{i.role}</code></td>
            <td><code>{i.skill}</code> <span className="muted small">{i.skillSha256.slice(0, 10)}</span></td><td>{i.tools.join(", ")}</td>
            <td>{denied(i).length ? denied(i).map((a) => a.tool).join(", ") : "—"}</td><td>{i.outcome}</td></tr>
        ))}</tbody>
      </table>
      {(run.intents?.length ?? 0) > 0 && <>
        <h4 className="wf-h">External effects</h4>
        <p className="muted small">Each effect is keyed by the operation that made it; a retry or a restart reconciles the key instead of repeating the effect.</p>
        <table className="wf-table" data-testid="wf-intents">
          <thead><tr><th>effect</th><th>key</th><th>status</th><th>operation</th><th>reconciled by</th><th>identity</th></tr></thead>
          <tbody>{run.intents!.map((x) => <tr key={x.key} data-status={x.status}><td>{x.effect}</td><td><code>{x.key}</code></td><td>{x.status}</td>
            <td><code>{x.opId}</code></td><td>{x.how ?? "—"}</td><td className="wf-decision">{short(x.identity, 80)}</td></tr>)}</tbody>
        </table>
      </>}
      {run.events.length > 0 && <>
        <h4 className="wf-h">Events</h4>
        <table className="wf-table" data-testid="wf-events">
          <thead><tr><th>#</th><th>type</th><th>status</th><th>account · delivery</th><th>deliveries</th><th>payload</th><th>note</th></tr></thead>
          <tbody>{run.events.map((e) => <tr key={e.id}><td>{e.inboxSeq ?? ""}</td><td>{e.type}</td><td>{e.status}</td>
            <td>{e.account || e.deliveryId ? <code>{e.account ?? "—"} · {e.deliveryId ?? "—"}</code> : "—"}</td><td>{e.deliveries}</td>
            <td className="wf-decision">{short(e.payload, 100)}</td><td>{e.note}</td></tr>)}</tbody>
        </table>
      </>}
      {run.world && (
        <div className="wf-world small" data-testid="wf-world">
          <b>Synthetic world</b> ({run.world.kind}{run.world.variant ? ` · ${run.world.variant}` : ""}) · clock {run.world.clock}
          {(run.world.prs?.length ?? 0) > 0 && <> · fake PRs: {run.world.prs.map((p) => `#${p.id} ${p.state} @${p.head}`).join(", ")}</>}
          {run.world.published > 0 && <> · published answers: {run.world.published}</>}
        </div>
      )}
      {run.seal && !run.output && <>
        <h4 className="wf-h">Sealed result</h4>
        <p className="muted small">The end node's result is sealed before the terminal status is written; a restart reuses it.</p>
        <pre className="wf-output" data-testid="wf-seal">{JSON.stringify(run.seal, null, 2)}</pre>
      </>}
      {run.output && <>
        <h4 className="wf-h">Result</h4>
        <pre className="wf-output" data-testid="wf-output">{JSON.stringify(run.output, null, 2)}</pre>
      </>}
    </div>
  );
}
