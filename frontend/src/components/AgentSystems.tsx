import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { ApiError, MachineInfo, del, get, post, put } from "../api";
import { AgentsMdList, atMachine, onMachine, ticked, type AgentsMdFile } from "./AgentsMd";
import FolderPicker from "./FolderPicker";
import MarkdownView from "./MarkdownView";
import ModelChoice from "./ModelChoice";
import { Splitter, usePane } from "./Split";
import { usePersistentState } from "../persist";

export type LinkKind = "delegate" | "handoff" | "review";
/** A node of a system: an agent, or a module (type "module") that runs another saved system (system_id) and works as
 * one agent; in a run's snapshot a module carries the copy of that system (system). */
export interface AgentDef {
  id: string; name: string; role: string; instructions: string; provider: string | null; model: string | null; variant: string | null;
  machine: string; skills: string[]; web_search: boolean; read_only: boolean; approval: boolean; x: number; y: number;
  type?: "agent" | "module"; system_id?: string | null; max_turns?: number | null; system?: SystemDef;
  /** it delegates before its final answer: an answer given alone is sent back once, asking it to delegate */
  must_delegate?: boolean;
  /** folders it reads as background (on its machine): their skills are offered in its list only, unticked */
  references?: string[];
  /** folders on this server whose skills are its own: listed in its skills, ticked when the folder is added */
  skill_folders?: string[];
  /** the AGENTS.md files it is given, in order; null: those its CLI would load by itself */
  agents_md?: string[] | null;
}
export interface LinkDef { id: string; source: string; target: string; kind: LinkKind; note: string }
export interface SystemDef {
  id: string; name: string; description: string; agents: AgentDef[]; edges: LinkDef[]; entry: string | null;
  limits: { max_turns: number; max_rounds: number }; updated?: string; used_by?: { id: string; name: string }[];
}
interface SystemRow { id: string; name: string; description: string; agents: number; modules?: number; updated: string | null }
interface Template { id: string; title: string; about: string }

// A departing editor queues its last edit before
// the next editor reads, including when another PUT is already in flight. Keep rejected
// changes in this signed-in window so the user can correct them on reopening the team.
export function createTeamSession() {
  let tail = Promise.resolve();
  const failed = new Map<string, { draft: SystemDef; error: string }>();
  function write<T>(action: () => Promise<T>) {
    const result = tail.then(action);
    tail = result.then(() => undefined, () => undefined);
    return result;
  }
  return {
    ready: () => tail, write, failed,
    editor: null as null | { id: string; rename: (name: string) => void },
    save: (draft: SystemDef) => write(async () => {
      const { id, agents, edges, entry, limits, name, description } = draft;
      try {
        await put(`/agent-systems/${id}`, { name, description, agents, edges, entry, limits });
        failed.delete(id);
      } catch (e) {
        failed.set(id, { draft, error: (e as ApiError).message });
        throw e;
      }
    }),
  };
}
export const TeamSession = createContext<ReturnType<typeof createTeamSession> | null>(null);
/** `own`: a skill of the app's own, made in the designer (offered to every agent); `reference`: the reference folder of
 * the agent it was found in (offered to that agent only) */
interface Skill { name: string; description: string; path: string; folder: string; own?: boolean; reference?: string; skillFolder?: string; single?: boolean }
/** (`error`: a folder on a machine that cannot be read now) */
interface RefFolder { folder: string; exists: boolean; skills: Skill[]; error?: string }
type SkillFile = Partial<Skill> & { path: string; exists: boolean; error?: string };
interface Options {
  skills: Skill[]; skills_dir?: string; providers: string[]; default_provider: string | null;
  /** the window's open and connected folders (suggested as skill folders); the skills ticked in the saved systems */
  open_folders?: string[]; ticked?: Skill[];
  /** per agent CLI: what of its own AGENTS.md / skills lookup cannot be turned off (null: all of it can) */
  isolation?: Record<string, string | null>;
}
interface Step {
  n: number; agent: string; path?: string; key?: string; kind: string; source: string | null; message: string; status: string; text: string;
  error: string | null; route: Record<string, unknown> | null; started: string; ended: string | null; job_id: string | null;
}
interface Waiting { step?: number; agent: string; path?: string; key?: string; kind: string; message: string }
interface Run {
  id: string; system_id: string; name: string; task: string; status: string; created: string; finished: string | null; turns: number;
  steps: Step[]; result: string | null; error: string | null; folder: string; system: SystemDef;
  waiting: Waiting | null; waitings?: Waiting[];
  /** what the run could not do but went on without (files on a machine it could not copy) */
  notices?: string[];
  /** a run answering a discussion: the question (title), where it was asked, the run it continues */
  title?: string | null; discussion?: { thread_id: string; document_path: string; side?: boolean } | null; resumed_from?: string | null;
}
type RunRow = Pick<Run, "id" | "task" | "title" | "status" | "created" | "finished" | "turns" | "error">;

const W = 176;
const H = 66;
const KIND_TEXT: Record<LinkKind, string> = {
  delegate: "delegates to — sends a task, gets the answer back, goes on",
  handoff: "hands off to — passes the work on and stops",
  review: "is reviewed by — approves or sends back with feedback",
};
const STEP_TEXT: Record<string, string> = {
  task: "the task", delegated: "delegated", handoff: "handed off", results: "the answers of its delegates", review: "review",
  revise: "revision", fix: "asked to fix its route", nudge: "asked to delegate",
};
const RUNNING = (s: string) => s === "running" || s === "waiting";
const isModule = (a: AgentDef) => a.type === "module";

/** The level of a run's snapshot reached by following the module nodes of `path`. */
function levelAt(tree: SystemDef, path: string[]): SystemDef {
  let s = tree;
  for (const id of path) {
    const n = s.agents.find((a) => a.id === id);
    if (!n?.system) break;
    s = n.system;
  }
  return s;
}

/** The names along the address of a node of a run (`build/test/tester` → "Build › Test › Tester"). */
function nameAt(tree: SystemDef, key: string): string {
  let s: SystemDef | undefined = tree;
  const names: string[] = [];
  for (const id of key.split("/")) {
    const n: AgentDef | undefined = s?.agents.find((a) => a.id === id);
    names.push(n?.name ?? id);
    s = n?.system;
  }
  return names.join(" › ");
}

/** The agent systems in the sidebar, and a new one from a template. */
export function AgentSystemsPanel({ active, onOpen, version, onRenamed }: {
  active: string | null; onOpen: (id: string) => void; version: number;
  /** a system renamed from the list (✎): the open view shows the new name */
  onRenamed?: (id: string, name: string) => void;
}) {
  const session = useContext(TeamSession)!;
  const request = useRef(0);
  const mounted = useRef(false);
  useLayoutEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [rows, setRows] = useState<SystemRow[] | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [tpl, setTpl] = useState("supervisor");
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ id: string; draft: string } | null>(null);
  const rename = async (id: string, raw: string) => {
    const name = raw.trim();
    setEditing(null);
    if (!name || name === rows?.find((r) => r.id === id)?.name) return;
    setErr(null);
    try {
      if (session.editor?.id === id) {
        session.editor.rename(name);
        return;
      }
      await session.write(async () => {
        await put(`/agent-systems/${id}/name`, { name });
        const pending = session.failed.get(id);
        if (pending) pending.draft = { ...pending.draft, name };
      });
      setRows((rs) => rs?.map((r) => (r.id === id ? { ...r, name } : r)) ?? rs);
      onRenamed?.(id, name);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const load = useCallback(async () => {
    const n = ++request.current;
    try {
      await session.ready();
      const r = await get<{ systems: SystemRow[]; templates: Template[] }>("/agent-systems");
      if (n !== request.current) return;
      setRows(r.systems);
      setTemplates(r.templates);
    } catch (e) {
      if (n === request.current) setErr((e as ApiError).message);
    }
  }, [session]);
  useEffect(() => { void load(); }, [load, version]);
  const create = async () => {
    setErr(null);
    try {
      const s = await session.write(() => post<SystemDef>("/agent-systems", { template: tpl }));
      await load();
      if (mounted.current) onOpen(s.id);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  return (
    <div className="agentsys-panel" data-testid="agentsys-panel">
      <div className="panel-head"><span className="panel-title">Teams</span></div>
      <div className="agentsys-new">
        <select value={tpl} onChange={(e) => setTpl(e.target.value)} aria-label="Template" data-testid="agentsys-template"
          title={templates.find((t) => t.id === tpl)?.about}>
          {templates.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
        </select>
        <button className="btn primary" onClick={() => void create()} data-testid="agentsys-create">+ New</button>
      </div>
      {templates.find((t) => t.id === tpl) && <div className="muted small agentsys-about">{templates.find((t) => t.id === tpl)!.about}</div>}
      {err && <div className="error-text">{err}</div>}
      {rows?.length === 0 && <div className="muted small agentsys-about">No agent system yet: pick a template and click <b>+ New</b>.</div>}
      {rows?.map((r) => (
        <div key={r.id} className={`list-item agentsys-item ${r.id === active ? "selected" : ""}`} role="button" tabIndex={0} onClick={() => onOpen(r.id)}
          onKeyDown={(e) => { if (e.key === "Enter" && e.target === e.currentTarget) onOpen(r.id); }} data-testid="agentsys-item" title={r.description}>
          <span className="terminals-text">
            {editing?.id === r.id ? (
              <input className="agentsys-rename-input" value={editing.draft} maxLength={120} autoFocus aria-label="New name of the system"
                onFocus={(e) => e.currentTarget.select()} onClick={(e) => e.stopPropagation()} onChange={(e) => setEditing({ id: r.id, draft: e.target.value })}
                onKeyDown={(e) => {
                  e.stopPropagation();
                  if (e.key === "Enter") void rename(r.id, editing.draft);
                  else if (e.key === "Escape") setEditing(null);
                }}
                onBlur={() => setEditing(null)} data-testid="agentsys-rename-input" />
            ) : (
              <span className="terminals-label" onDoubleClick={(e) => { e.stopPropagation(); setEditing({ id: r.id, draft: r.name }); }}
                title="Double-click to rename">{r.name}</span>
            )}
            <span className="muted small">{r.agents - (r.modules ?? 0)} agent{r.agents - (r.modules ?? 0) === 1 ? "" : "s"}
                  {r.modules ? ` · ${r.modules} module${r.modules === 1 ? "" : "s"}` : ""}</span>
            {session.failed.has(r.id) && <span className="small error-text">Unsaved edits</span>}</span>
          {editing?.id !== r.id && (
            <button className="icon-btn small agentsys-rename" title="Rename (Enter saves, Esc cancels)" aria-label={`Rename ${r.name}`}
              onClick={(e) => { e.stopPropagation(); setEditing({ id: r.id, draft: r.name }); }} data-testid="agentsys-rename">✎</button>
          )}
        </div>
      ))}
    </div>
  );
}

/** Where the segment from (ax, ay) to the centre of the box at (bx, by) enters that box. */
function clip(ax: number, ay: number, bx: number, by: number): [number, number] {
  const dx = ax - bx;
  const dy = ay - by;
  if (!dx && !dy) return [bx, by];
  const t = Math.min(Math.abs(dx) > 0 ? W / 2 / Math.abs(dx) : Infinity, Math.abs(dy) > 0 ? H / 2 / Math.abs(dy) : Infinity);
  return [bx + dx * Math.min(1, t), by + dy * Math.min(1, t)];
}

type Sel = { t: "agent"; id: string } | { t: "edge"; id: string } | null;

/** The graph of a system: agents as boxes, links as arrows. Editable (drag boxes, drag from ● to link) or read-only with each agent's state in a run. */
function Graph({ sys, sel, onSel, onMove, onLink, kind, states, moduleText, onOpen }: {
  sys: SystemDef; sel: Sel; onSel?: (s: Sel) => void; onMove?: (id: string, x: number, y: number) => void;
  onLink?: (from: string, to: string) => void; kind?: LinkKind; states?: Record<string, string>;
  moduleText?: (a: AgentDef) => string; onOpen?: (a: AgentDef) => void;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<{ id: string; dx: number; dy: number } | null>(null);
  const [linking, setLinking] = useState<{ from: string; x: number; y: number } | null>(null);
  const linked = useRef(false); // the click that ends a link drag must not clear the new link's selection
  const box = useRef<HTMLDivElement>(null);
  const [fit, setFit] = usePersistentState("studio.teams.fit", true);
  const [room, setRoom] = useState<{ w: number; h: number } | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setRoom((r) => (r && r.w === el.clientWidth && r.h === el.clientHeight ? r : { w: el.clientWidth, h: el.clientHeight }));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const cw = Math.max(W, ...sys.agents.map((a) => a.x + W)) + 40;
  const ch = Math.max(H, ...sys.agents.map((a) => a.y + H)) + 40;
  // fit: the whole team in view (shrunk to at least 35 %, never enlarged); kept still while a box or link is dragged
  const scaleRef = useRef(1);
  if (!drag && !linking) scaleRef.current = fit && room ? Math.max(0.35, Math.min(1, room.w / cw, room.h / ch)) : 1;
  const scale = scaleRef.current;
  const width = fit && room ? Math.max(room.w, cw * scale) : Math.max(640, cw);
  const height = fit && room ? Math.max(room.h, ch * scale) : Math.max(320, ch);
  const at = (e: React.PointerEvent) => {
    const r = ref.current!.getBoundingClientRect();
    return [(e.clientX - r.left) / scale, (e.clientY - r.top) / scale] as const;
  };
  const byId = new Map(sys.agents.map((a) => [a.id, a]));
  const move = (e: React.PointerEvent) => {
    if (drag && onMove) {
      const [x, y] = at(e);
      onMove(drag.id, Math.max(0, Math.round(x - drag.dx)), Math.max(0, Math.round(y - drag.dy)));
    } else if (linking) {
      const [x, y] = at(e);
      setLinking({ ...linking, x, y });
    }
  };
  const up = () => { setDrag(null); setLinking(null); };
  return (
    <div className="agentsys-graph-wrap">
    <div className="agentsys-graph-zoom ncv-seg" role="group" aria-label="Graph size">
      <button type="button" className="btn small" aria-pressed={fit} onClick={() => setFit(true)} title="Show the whole team in the box" data-testid="agentsys-fit">Fit</button>
      <button type="button" className="btn small" aria-pressed={!fit} onClick={() => setFit(false)} title="Actual size (scroll to see the rest)" data-testid="agentsys-actual">100%</button>
    </div>
    <div ref={box} className="agentsys-graph-box" tabIndex={0} role="region" aria-label="Team graph" data-fit={fit ? "true" : "false"} data-scale={scale.toFixed(2)}>
      <svg ref={ref} width={width} height={height} viewBox={`0 0 ${width / scale} ${height / scale}`} className={`agentsys-graph ${linking ? "linking" : ""}`} onPointerMove={move} onPointerUp={up}
        onPointerLeave={up} onClick={(e) => { if (linked.current) linked.current = false; else if (e.target === ref.current) onSel?.(null); }} data-testid="agentsys-graph">
        <defs>
          {(["delegate", "handoff", "review"] as LinkKind[]).map((k) => (
            <marker key={k} id={`agentsys-arrow-${k}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0 0L10 5L0 10z" className={`agentsys-arrowhead ${k}`} />
            </marker>
          ))}
        </defs>
        {sys.edges.map((e) => {
          const a = byId.get(e.source);
          const b = byId.get(e.target);
          if (!a || !b) return null;
          const back = sys.edges.some((o) => o.source === e.target && o.target === e.source);
          const ax0 = a.x + W / 2;
          const ay0 = a.y + H / 2;
          const bx0 = b.x + W / 2;
          const by0 = b.y + H / 2;
          const len = Math.hypot(bx0 - ax0, by0 - ay0) || 1;
          const off = back ? 8 : 0;
          const ox = (-(by0 - ay0) / len) * off;
          const oy = ((bx0 - ax0) / len) * off;
          const [sx, sy] = clip(bx0 + ox, by0 + oy, ax0 + ox, ay0 + oy);
          const [tx, ty] = clip(ax0 + ox, ay0 + oy, bx0 + ox, by0 + oy);
          const selected = sel?.t === "edge" && sel.id === e.id;
          return (
            <g key={e.id} className={`agentsys-edge ${e.kind} ${selected ? "selected" : ""}`} onClick={(ev) => { ev.stopPropagation(); onSel?.({ t: "edge", id: e.id }); }}
              data-testid="agentsys-edge" data-edge={e.id}>
              <line x1={sx} y1={sy} x2={tx} y2={ty} className="hit" />
              <line x1={sx} y1={sy} x2={tx} y2={ty} markerEnd={`url(#agentsys-arrow-${e.kind})`} />
              <text x={(sx + tx) / 2 + ox} y={(sy + ty) / 2 + oy - 4} textAnchor="middle">{e.kind}</text>
            </g>
          );
        })}
        {linking && byId.get(linking.from) && (
          <line className={`agentsys-edge-draft ${kind}`} x1={byId.get(linking.from)!.x + W} y1={byId.get(linking.from)!.y + H / 2} x2={linking.x} y2={linking.y} />
        )}
        {sys.agents.map((a) => {
          const st = states?.[a.id];
          const selected = sel?.t === "agent" && sel.id === a.id;
          const mod = isModule(a);
          return (
            <g key={a.id} transform={`translate(${a.x},${a.y})`} className={`agentsys-node ${mod ? "module" : ""} ${selected ? "selected" : ""} ${st ? "st-" + st : ""}`}
              data-testid="agentsys-node" data-agent={a.id} data-module={mod ? "1" : undefined}
              tabIndex={onSel ? 0 : undefined} role={onSel ? "button" : undefined} aria-label={a.name}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSel?.({ t: "agent", id: a.id }); } }}
              onDoubleClick={(e) => { if (mod && onOpen) { e.stopPropagation(); onOpen(a); } }}
              onPointerDown={(e) => {
                if (!onMove) return;
                const [x, y] = at(e);
                setDrag({ id: a.id, dx: x - a.x, dy: y - a.y });
              }}
              onPointerUp={(e) => {
                if (linking && linking.from !== a.id) { e.stopPropagation(); linked.current = true; onLink?.(linking.from, a.id); setLinking(null); }
              }}
              onClick={(e) => { e.stopPropagation(); onSel?.({ t: "agent", id: a.id }); }}>
              <rect width={W} height={H} rx={8} />
              {mod && <rect x={4} y={4} width={W - 8} height={H - 8} rx={6} className="inner" />}
              <text x={10} y={20} className="name">{sys.entry === a.id ? "★ " : ""}{mod ? "▣ " : ""}{a.name.length > 20 ? a.name.slice(0, 19) + "…" : a.name}</text>
              <text x={10} y={38} className="role">{a.role.length > 27 ? a.role.slice(0, 26) + "…" : a.role || "(no role)"}</text>
              {mod ? (
                <text x={10} y={56} className="meta">{(moduleText?.(a) ?? "module").slice(0, 34)}{st ? ` · ${st}` : ""}</text>
              ) : (
                <text x={10} y={56} className="meta">
                  {a.machine === "local" ? "this server" : a.machine}{a.skills.length ? ` · ${a.skills.length} skill${a.skills.length > 1 ? "s" : ""}` : ""}
                  {a.approval ? " · ⏸" : ""}{a.must_delegate ? " · ⇉" : ""}{a.read_only ? " · ro" : ""}{a.web_search ? " · web" : ""}{st ? ` · ${st}` : ""}
                </text>
              )}
              {onLink && (
                <circle cx={W} cy={H / 2} r={7} className="port" data-testid="agentsys-port"
                  onPointerDown={(e) => { e.stopPropagation(); const [x, y] = at(e); setLinking({ from: a.id, x, y }); }}>
                  <title>Drag to another agent to link them</title>
                </circle>
              )}
            </g>
          );
        })}
      </svg>
    </div>
    </div>
  );
}

function slug(name: string, taken: string[]): string {
  const base = name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32) || "agent";
  let id = base;
  for (let k = 2; taken.includes(id); k++) id = `${base}-${k}`;
  return id;
}

/** An agent system: its design (agents, modules, links, skills, machines) and its runs. Opening a module shows the
 * system it runs, with breadcrumbs back to the systems it was opened from. */
export default function AgentSystemView({ id, machines, onChanged, onDeleted, onOpenSystem, openRun, renamed, studioRun, onTab }: {
  id: string; machines: MachineInfo[]; onChanged: () => void; onDeleted: () => void; onOpenSystem?: (id: string) => void;
  /** the shown view (design or runs): Studio folds the team list while runs are shown */
  onTab?: (tab: "design" | "runs") => void;
  /** a run to show (from "open the run" on a discussion's answer); `at` makes the same run open again */
  openRun?: { run: string; at: number } | null;
  /** the last system renamed from the side list: its new name replaces the old one here (title, breadcrumbs, modules) */
  renamed?: { id: string; name: string; at: number } | null;
  /** Studio remembers the selected run across workspace switches without keeping a second poller. */
  studioRun: React.MutableRefObject<{ team: string; run: string } | null>;
}) {
  const session = useContext(TeamSession)!;
  const [sys, setSys] = useState<SystemDef | null>(null);
  const [opts, setOpts] = useState<Options | null>(null);
  const [all, setAll] = useState<SystemRow[]>([]);
  const [tab, setTab] = useState<"design" | "runs">(studioRun.current?.team === id ? "runs" : "design");
  const [sel, setSel] = useState<Sel>(null);
  const [kind, setKind] = useState<LinkKind>("delegate");
  const [save, setSave] = useState<"saved" | "saving" | "dirty" | string>("saved");
  const [hint, setHint] = useState<string | null>(null);
  const [trail, setTrail] = useState<{ id: string; name: string }[]>([]);
  const inspPane = usePane("agentsys.inspector", 360, 240, 900);
  const [legend, setLegend] = usePersistentState("studio.teams.legend", false);
  useEffect(() => { onTab?.(tab); }, [tab, onTab]);
  const navTo = useRef<string | null>(null); // the system being opened from a module or a breadcrumb (keeps the trail)
  const timer = useRef<number | null>(null);
  const latest = useRef<SystemDef | null>(null);
  useLayoutEffect(() => {
    let active = true;
    latest.current = null;
    setSys(null);
    setSel(null);
    setSave("saved");
    setHint(null);
    if (navTo.current !== id) setTrail([]);
    navTo.current = null;
    const load = async () => {
      // A list rename can land while the editor is still loading. Re-read in that case.
      while (active) {
        const barrier = session.ready();
        await barrier;
        if (!active) return;
        const s = await get<SystemDef>(`/agent-systems/${id}`);
        if (!active) return;
        if (barrier !== session.ready()) continue;
        const pending = session.failed.get(id);
        latest.current = pending?.draft ?? s;
        setSys(latest.current);
        if (pending) setSave(pending.error);
        get<{ systems: SystemRow[] }>("/agent-systems").then((r) => { if (active) setAll(r.systems); }).catch(() => undefined);
        return;
      }
    };
    void load().catch((e) => { if (active) setSave((e as ApiError).message); });
    return () => { active = false; };
  }, [id, session]);
  useEffect(() => { get<Options>("/agent-systems-options").then(setOpts).catch(() => undefined); }, []);
  useEffect(() => { if (openRun) setTab("runs"); }, [openRun]);
  useEffect(() => {
    if (!renamed) return;
    const { id: rid, name } = renamed;
    setTrail((t) => t.map((x) => (x.id === rid ? { ...x, name } : x)));
    setAll((rows) => rows.map((x) => (x.id === rid ? { ...x, name } : x)));
  }, [renamed]);
  const flush = useCallback(async () => {
    const s = latest.current;
    if (!s) return;
    timer.current = null;
    setSave("saving");
    try {
      await session.save(s);
      if (latest.current === s) setSave("saved");
    } catch (e) {
      if (latest.current === s) setSave((e as ApiError).message);
    } finally {
      onChanged();
    }
  }, [onChanged, session]);
  useLayoutEffect(() => () => {
    if (timer.current) { window.clearTimeout(timer.current); void flush(); }
  }, [id, flush]);
  // A user can keep typing while a PUT is in flight. Drain the debounce and the
  // shared queue until both describe the same edit, including title edits on Runs.
  const savedForRun = async () => {
    const editor = session.editor;
    while (editor?.id === id && session.editor === editor && latest.current?.id === id) {
      if (timer.current) { window.clearTimeout(timer.current); void flush(); }
      const barrier = session.ready();
      await barrier;
      if (timer.current || barrier !== session.ready()) continue;
      return session.editor === editor && !session.failed.has(id);
    }
    return false;
  };
  const edit = useCallback((fn: (s: SystemDef) => SystemDef) => {
    if (!latest.current) return;
    latest.current = fn(latest.current);
    setSys(latest.current);
    setSave("dirty");
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void flush(), 600);
  }, [flush]);
  useLayoutEffect(() => {
    if (!sys) return;
    session.editor = { id, rename: (name) => edit((s) => ({ ...s, name })) };
    return () => { session.editor = null; };
  }, [session, id, !!sys, edit]);
  if (!sys) return <div className="agentsys-view"><div className="muted">{save !== "saved" ? save : "Loading…"}</div></div>;
  const openSystem = (target: string, nextTrail: { id: string; name: string }[]) => {
    if (!onOpenSystem || target === sys.id) return;
    setTrail(nextTrail);
    navTo.current = target;
    onOpenSystem(target);
  };
  const openModule = (a: AgentDef) => { if (a.system_id) void openSystem(a.system_id, [...trail, { id: sys.id, name: sys.name }]); };
  const others = all.filter((r) => r.id !== sys.id);
  const moduleText = (a: AgentDef) => {
    const r = all.find((x) => x.id === a.system_id);
    return `module · ${r ? r.name : "missing system"}${a.max_turns ? ` · ≤${a.max_turns} turns` : ""}`;
  };
  const addModule = () => {
    const target = others[0];
    if (!target) { setHint("Make another agent system first: a module runs a saved system as one agent."); return; }
    setHint(null);
    const n = sys.agents.length;
    const aid = slug(target.name, sys.agents.map((a) => a.id));
    const a: AgentDef = { id: aid, name: target.name.slice(0, 80), role: target.description.split("\n")[0].slice(0, 300), instructions: "", provider: null,
      model: null, variant: null, machine: "local", skills: [], web_search: false, read_only: false, approval: false, type: "module", system_id: target.id,
      max_turns: null, x: 40 + (n % 3) * 220, y: 40 + Math.floor(n / 3) * 120 };
    edit((s) => ({ ...s, agents: [...s.agents, a], entry: s.entry ?? aid }));
    setSel({ t: "agent", id: aid });
  };
  const agent = sel?.t === "agent" ? sys.agents.find((a) => a.id === sel.id) : undefined;
  const link = sel?.t === "edge" ? sys.edges.find((e) => e.id === sel.id) : undefined;
  const setAgent = (aid: string, patch: Partial<AgentDef>) => edit((s) => ({ ...s, agents: s.agents.map((a) => (a.id === aid ? { ...a, ...patch } : a)) }));
  const addAgent = () => {
    const n = sys.agents.length;
    const aid = slug(`agent ${n + 1}`, sys.agents.map((a) => a.id));
    const a: AgentDef = { id: aid, name: `Agent ${n + 1}`, role: "", instructions: "", provider: null, model: null, variant: null, machine: "local",
      skills: [], web_search: false, read_only: false, approval: false, x: 40 + (n % 3) * 220, y: 40 + Math.floor(n / 3) * 120 };
    edit((s) => ({ ...s, agents: [...s.agents, a], entry: s.entry ?? aid }));
    setSel({ t: "agent", id: aid });
  };
  const removeAgent = (aid: string) => {
    edit((s) => {
      const agents = s.agents.filter((a) => a.id !== aid);
      return { ...s, agents, edges: s.edges.filter((e) => e.source !== aid && e.target !== aid), entry: s.entry === aid ? agents[0]?.id ?? null : s.entry };
    });
    setSel(null);
  };
  const renameId = (old: string, raw: string) => {
    const nid = raw.toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 40);
    if (!nid || nid === old || sys.agents.some((a) => a.id === nid)) return;
    edit((s) => ({
      ...s, entry: s.entry === old ? nid : s.entry, agents: s.agents.map((a) => (a.id === old ? { ...a, id: nid } : a)),
      edges: s.edges.map((e) => {
        const source = e.source === old ? nid : e.source;
        const target = e.target === old ? nid : e.target;
        return { ...e, source, target, id: `${source}-${e.kind}-${target}` };
      }),
    }));
    setSel({ t: "agent", id: nid });
  };
  const addLink = (from: string, to: string) => {
    const lid = `${from}-${kind}-${to}`;
    if (!sys.edges.some((e) => e.id === lid)) edit((s) => ({ ...s, edges: [...s.edges, { id: lid, source: from, target: to, kind, note: "" }] }));
    setSel({ t: "edge", id: lid });
  };
  const remove = async () => {
    if (!window.confirm(`Delete the agent system "${sys.name}"? Its runs stay in the list of runs until you delete them.`)) return;
    try {
      if (timer.current) { window.clearTimeout(timer.current); void flush(); }
      await session.write(() => del(`/agent-systems/${sys.id}`));
      session.failed.delete(sys.id);
      onDeleted();
    } catch (e) {
      setSave((e as ApiError).message);
    }
  };
  const machineNames = machines.filter((m) => m.kind !== "bastion" && m.name !== "local").map((m) => m.name);
  return (
    <div className="agentsys-view" data-testid="agentsys-view">
      {trail.length > 0 && (
        <nav className="agentsys-crumbs small" data-testid="agentsys-crumbs">
          {trail.map((t, i) => (
            <span key={`${t.id}-${i}`}><button className="link-btn" onClick={() => void openSystem(t.id, trail.slice(0, i))}>{t.name}</button> › </span>
          ))}
          <b>{sys.name}</b> <span className="muted">(a module: edits here change every system that uses it)</span>
        </nav>
      )}
      <div className="agentsys-head">
        <input className="agentsys-name" value={sys.name} maxLength={120} onChange={(e) => edit((s) => ({ ...s, name: e.target.value }))} aria-label="Name of the system"
          data-testid="agentsys-name" />
        <nav className="agentsys-tabs" aria-label="Team views">
          <button className={tab === "design" ? "active" : ""} aria-pressed={tab === "design"} onClick={() => { studioRun.current = null; setTab("design"); }} data-testid="agentsys-tab-design">Design</button>
          <button className={tab === "runs" ? "active" : ""} aria-pressed={tab === "runs"} onClick={async () => { if (await savedForRun()) setTab("runs"); }}
            data-testid="agentsys-tab-runs">▶ Deploy &amp; runs</button>
        </nav>
        {tab === "design" && <label className="small">Find agent{" "}
          <select value={sel?.t === "agent" ? sel.id : sel ? ":link" : ""} onChange={(e) => {
            const aid = e.target.value;
            if (inspPane.folded) inspPane.setFolded(false);
            setSel(aid ? { t: "agent", id: aid } : null);
            const node = e.currentTarget.closest(".agentsys-view")?.querySelector<SVGGElement>(`[data-agent="${CSS.escape(aid)}"]`);
            requestAnimationFrame(() => node?.scrollIntoView({ block: "nearest", inline: "center" }));
          }}><option value="">Team settings</option>{link && <option disabled value=":link">Link settings</option>}
            {sys.agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
        </label>}
        <span className={`muted small agentsys-save ${save !== "saved" && save !== "saving" && save !== "dirty" ? "error" : ""}`} data-testid="agentsys-save">
          {save === "saved" ? "saved" : save === "saving" || save === "dirty" ? "saving…" : `Unsaved: ${save}`}</span>
      </div>
      {tab === "design" ? (
        <div className="agentsys-design">
          <div className="agentsys-canvas">
            <div className="agentsys-toolbar">
              <button className="btn" onClick={addAgent} data-testid="agentsys-add-agent">+ Agent</button>
              <button className="btn" onClick={addModule} data-testid="agentsys-add-module" title="Add a module: another agent system, working as one agent here">+ Module</button>
              <label className="small">New links:{" "}
                <select value={kind} onChange={(e) => setKind(e.target.value as LinkKind)} data-testid="agentsys-link-kind">
                  <option value="delegate">delegate</option><option value="handoff">handoff</option><option value="review">review</option>
                </select>
              </label>
              <span className="muted small agentsys-hint">Drag an agent to move it; drag from its ● to another agent to link them.</span>
              {hint && <span className="error-text small">{hint}</span>}
            </div>
            <Graph sys={sys} sel={sel} onSel={setSel} kind={kind} onLink={addLink} moduleText={moduleText} onOpen={openModule}
              onMove={(aid, x, y) => edit((s) => ({ ...s, agents: s.agents.map((a) => (a.id === aid ? { ...a, x, y } : a)) }))} />
            <details className="agentsys-legend small" open={legend} onToggle={(e) => setLegend(e.currentTarget.open)} data-testid="agentsys-legend">
              <summary>Legend</summary>
              {(Object.keys(KIND_TEXT) as LinkKind[]).map((k) => <span key={k}><span className={`agentsys-swatch ${k}`} /> A {KIND_TEXT[k]} B</span>)}
              <span>★ entry agent (gets the task) · ⏸ waits for your approval · ⇉ delegates before answering · ▣ module: another system working as one agent (double-click to open it)</span>
            </details>
          </div>
          <Splitter dir="x" side="after" pane={inspPane} label="inspector" testId="agentsys-inspector-splitter" keyboard />
          {!inspPane.folded && <div className="agentsys-inspector" style={{ width: inspPane.size }} data-testid="agentsys-inspector">
            {agent && isModule(agent) ? (
              <ModuleForm key={agent.id} a={agent} sys={sys} others={others} onChange={(p) => setAgent(agent.id, p)} onId={(v) => renameId(agent.id, v)}
                onEntry={() => edit((s) => ({ ...s, entry: agent.id }))} onRemove={() => removeAgent(agent.id)} onOpen={onOpenSystem ? () => openModule(agent) : undefined} />
            ) : agent ? (
              <AgentForm key={agent.id} a={agent} sys={sys} opts={opts} machines={machineNames} onChange={(p) => setAgent(agent.id, p)}
                onSkills={(skills) => setOpts((o) => (o ? { ...o, skills } : o))}
                onId={(v) => renameId(agent.id, v)} onEntry={() => edit((s) => ({ ...s, entry: agent.id }))} onRemove={() => removeAgent(agent.id)} />
            ) : link ? (
              <div className="agentsys-form">
                <h4>Link</h4>
                <p className="small">{sys.agents.find((a) => a.id === link.source)?.name} {KIND_TEXT[link.kind].split(" — ")[0]} {sys.agents.find((a) => a.id === link.target)?.name}</p>
                <label>Kind
                  <select value={link.kind} data-testid="agentsys-edge-kind" onChange={(e) => {
                    const k = e.target.value as LinkKind;
                    const nid = `${link.source}-${k}-${link.target}`;
                    if (sys.edges.some((x) => x.id === nid)) return;
                    edit((s) => ({ ...s, edges: s.edges.map((x) => (x.id === link.id ? { ...x, kind: k, id: nid } : x)) }));
                    setSel({ t: "edge", id: nid });
                  }}>
                    <option value="delegate">delegate</option><option value="handoff">handoff</option><option value="review">review</option>
                  </select>
                </label>
                <p className="muted small">{KIND_TEXT[link.kind].split(" — ")[1]}</p>
                <label>When to use it (told to the agents)
                  <input value={link.note} maxLength={500} onChange={(e) => edit((s) => ({ ...s, edges: s.edges.map((x) => (x.id === link.id ? { ...x, note: e.target.value } : x)) }))}
                    placeholder="e.g. anything about CUDA kernels" data-testid="agentsys-edge-note" />
                </label>
                <button className="btn danger" onClick={() => { edit((s) => ({ ...s, edges: s.edges.filter((x) => x.id !== link.id) })); setSel(null); }}
                  data-testid="agentsys-edge-delete">Delete the link</button>
              </div>
            ) : (
              <div className="agentsys-form">
                <h4>System</h4>
                <label>Description (told to every agent)
                  <textarea rows={3} value={sys.description} maxLength={5000} onChange={(e) => edit((s) => ({ ...s, description: e.target.value }))} />
                </label>
                <label>Entry agent (gets the task)
                  <select value={sys.entry ?? ""} onChange={(e) => edit((s) => ({ ...s, entry: e.target.value || null }))} data-testid="agentsys-entry">
                    {sys.agents.map((a) => <option key={a.id} value={a.id}>{a.name}{isModule(a) ? " (module)" : ""}</option>)}
                  </select>
                </label>
                <div className="agentsys-row">
                  <label>Turns per run, at most
                    <input type="number" min={1} max={500} value={sys.limits.max_turns} data-testid="agentsys-max-turns"
                      onChange={(e) => edit((s) => ({ ...s, limits: { ...s.limits, max_turns: Math.max(1, Math.min(500, Number(e.target.value) || 1)) } }))} />
                  </label>
                  <label>Review rounds, at most
                    <input type="number" min={1} max={20} value={sys.limits.max_rounds}
                      onChange={(e) => edit((s) => ({ ...s, limits: { ...s.limits, max_rounds: Math.max(1, Math.min(20, Number(e.target.value) || 1)) } }))} />
                  </label>
                </div>
                <p className="muted small">Click an agent or a link to edit it. Each agent keeps one agent session for the whole run; all agents
                  of a run share a working folder. When this system is run, its turn limit counts the turns of its modules too.</p>
                {!!sys.used_by?.length && (
                  <p className="small" data-testid="agentsys-used-by">Used as a module in:{" "}
                    {sys.used_by.map((u, i) => (
                      <span key={u.id}>{i ? ", " : ""}{onOpenSystem ? <button className="link-btn" onClick={() => void openSystem(u.id, [])}>{u.name}</button> : u.name}</span>
                    ))}. It works there as one agent; a run of those systems uses this design as it is when the run starts.
                  </p>
                )}
                <button className="btn danger" onClick={() => void remove()} data-testid="agentsys-delete">Delete the system</button>
              </div>
            )}
          </div>}
        </div>
      ) : (
        <Runs key={sys.id} sys={sys} openRun={openRun ?? null} studioRun={studioRun} savedForRun={savedForRun} />
      )}
    </div>
  );
}

function ModuleForm({ a, sys, others, onChange, onId, onEntry, onRemove, onOpen }: {
  a: AgentDef; sys: SystemDef; others: SystemRow[]; onChange: (p: Partial<AgentDef>) => void; onId: (v: string) => void;
  onEntry: () => void; onRemove: () => void; onOpen?: () => void;
}) {
  const [idDraft, setIdDraft] = useState(a.id);
  const mine = sys.edges.filter((e) => e.source === a.id || e.target === a.id);
  const target = others.find((r) => r.id === a.system_id);
  return (
    <div className="agentsys-form" data-testid="agentsys-module-form">
      <h4>Module {sys.entry === a.id ? <span className="chip">★ entry</span> : <button className="link-btn small" onClick={onEntry}>make it the entry</button>}</h4>
      <p className="muted small">A module runs another agent system and works here as one agent: the work given to it goes to that system's entry
        agent, whose final answer is the module's answer; the links you draw from this box are given to that entry agent.</p>
      <div className="agentsys-row">
        <label>Name<input value={a.name} maxLength={80} onChange={(e) => onChange({ name: e.target.value })} data-testid="agentsys-agent-name" /></label>
        <label>Id<input value={idDraft} maxLength={40} onChange={(e) => setIdDraft(e.target.value)} onBlur={() => { onId(idDraft); setIdDraft(a.id); }}
          className="mono" title="What the other agents call it in their routes" /></label>
      </div>
      <label>Role (one line, told to the other agents)<input value={a.role} maxLength={300} onChange={(e) => onChange({ role: e.target.value })}
        data-testid="agentsys-agent-role" /></label>
      <label>Runs the agent system
        <select value={a.system_id ?? ""} onChange={(e) => onChange({ system_id: e.target.value || null })} data-testid="agentsys-module-system">
          {!target && <option value={a.system_id ?? ""}>(missing system)</option>}
          {others.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
      </label>
      {target && <p className="muted small">{target.description || "(no description)"} · {target.agents} node{target.agents === 1 ? "" : "s"}</p>}
      <label>Turns inside it per run, at most (empty: only the run's limit)
        <input type="number" min={1} max={500} value={a.max_turns ?? ""} data-testid="agentsys-module-max-turns"
          onChange={(e) => onChange({ max_turns: e.target.value ? Math.max(1, Math.min(500, Number(e.target.value) || 1)) : null })} />
      </label>
      {onOpen && a.system_id && <button className="btn" onClick={onOpen} data-testid="agentsys-module-open">Open the module ›</button>}
      {mine.length > 0 && <p className="muted small">Links: {mine.map((e) => `${e.source} ${e.kind} → ${e.target}`).join(" · ")}</p>}
      <button className="btn danger" onClick={onRemove} data-testid="agentsys-agent-delete">Delete the module</button>
    </div>
  );
}

function AgentForm({ a, sys, opts, machines, onChange, onSkills, onId, onEntry, onRemove }: {
  a: AgentDef; sys: SystemDef; opts: Options | null; machines: string[]; onChange: (p: Partial<AgentDef>) => void; onId: (v: string) => void;
  /** the skills offered changed (one made or edited here) */
  onSkills: (skills: Skill[]) => void;
  onEntry: () => void; onRemove: () => void;
}) {
  const [q, setQ] = useState("");
  const [idDraft, setIdDraft] = useState(a.id);
  const [making, setMaking] = useState(false);
  const [editing, setEditing] = useState<string | null>(null); // the SKILL.md open in the editor
  const refs = a.references ?? [];
  const sfs = a.skill_folders ?? [];
  const local = a.machine === "local";
  const canDelegate = sys.edges.some((e) => e.source === a.id && e.kind === "delegate");
  /** how a reference folder is scanned: on the agent's machine */
  const refKey = (f: string) => atMachine(f, a.machine);
  const [info, setInfo] = useState<Record<string, RefFolder>>({});
  const [rescan, setRescan] = useState(0);
  const [pickSkill, setPickSkill] = useState(false);
  const scanKey = [...sfs, ...refs.map(refKey)].filter((f, i, all) => all.indexOf(f) === i).join("\n");
  useEffect(() => {
    if (!scanKey) { setInfo({}); return; }
    let live = true;
    get<{ folders: RefFolder[] }>(`/agent-systems-reference-skills?${folderQuery(scanKey.split("\n"))}`)
      .then((r) => { if (live) setInfo(Object.fromEntries(r.folders.map((f) => [f.folder, f]))); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [scanKey, rescan]);
  const offered = opts?.skills ?? [];
  const folderSkills = sfs.flatMap((f) => (info[f]?.skills ?? []).map((s) => ({ ...s, reference: undefined, skillFolder: f })));
  const refSkills = refs.flatMap((f) => info[refKey(f)]?.skills ?? []);
  const listed = [...offered, ...folderSkills, ...refSkills];
  const elsewhere = (opts?.ticked ?? []).filter((s) => a.skills.includes(s.path) && !listed.some((x) => x.path === s.path));
  // skills given one by one (a SKILL.md picked in the browser, here or on a machine): their name and description
  const looseKey = a.skills.filter((p) => !listed.some((x) => x.path === p) && !elsewhere.some((x) => x.path === p)).join("\n");
  const [files, setFiles] = useState<Record<string, SkillFile>>({});
  useEffect(() => {
    if (!looseKey) return;
    let live = true;
    get<{ skills: SkillFile[] }>(`/agent-systems-skill-files?${looseKey.split("\n").map((p) => `path=${encodeURIComponent(p)}`).join("&")}`)
      .then((r) => { if (live) setFiles((m) => ({ ...m, ...Object.fromEntries(r.skills.map((x) => [x.path, x])) })); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [looseKey, rescan]);
  const singles: Skill[] = (looseKey ? looseKey.split("\n") : []).map((p) => files[p]).filter((x): x is SkillFile => !!x?.exists)
    .map((x) => ({ name: x.name ?? "?", description: x.description ?? "", path: x.path, folder: x.folder ?? "", single: true }));
  const skills = [...listed, ...elsewhere, ...singles].filter((s, i, all) => all.findIndex((x) => x.path === s.path) === i);
  const known = new Set(skills.map((s) => s.path));
  /** the skills still listed without folder `f` of `kind` */
  const without = (kind: "skill" | "ref", f: string) => new Set([...offered.map((s) => s.path),
    ...sfs.filter((x) => kind !== "skill" || x !== f).flatMap((x) => (info[x]?.skills ?? []).map((s) => s.path)),
    ...refs.filter((x) => kind !== "ref" || x !== f).flatMap((x) => (info[refKey(x)]?.skills ?? []).map((s) => s.path))]);
  const addFolder = async (kind: "skill" | "ref", f: string): Promise<string | null> => {
    const list = kind === "skill" ? sfs : refs;
    if (list.includes(f)) return null;
    let found: RefFolder | null = null;
    const key = kind === "ref" ? refKey(f) : f;
    const m = onMachine(key);
    try {
      const r = await get<{ folders: RefFolder[] }>(`/agent-systems-reference-skills?${folderQuery([key])}`);
      found = r.folders[0] ?? null;
      // (a machine that cannot be reached now: the folder is added all the same, its skills listed once it can be)
      if (!found?.exists && !(kind === "ref" && found?.error)) {
        return found?.error ? `${found.error}` : `${m ? found?.folder.slice(m.length + 1) : f} is not a folder on ${m ?? "this server"}.`;
      }
      setInfo((x) => ({ ...x, [key]: found! }));
    } catch (e) { return e instanceof ApiError ? e.message : String(e); }
    if (kind === "ref") onChange({ references: [...refs, f] });
    // a skill folder's skills are the agent's own: ticked when it is added
    else onChange({ skill_folders: [...sfs, f], skills: [...a.skills, ...(found?.skills ?? []).map((s) => s.path).filter((p) => !a.skills.includes(p))] });
    return null;
  };
  const removeFolder = (kind: "skill" | "ref", f: string) => {
    // its skills go from the list, and so they are unticked (unless another folder offers them too)
    const still = without(kind, f);
    const gone = new Set((info[kind === "ref" ? refKey(f) : f]?.skills ?? []).map((s) => s.path).filter((p) => !still.has(p)));
    onChange({ ...(kind === "skill" ? { skill_folders: sfs.filter((x) => x !== f) } : { references: refs.filter((x) => x !== f) }),
      skills: a.skills.filter((p) => !gone.has(p)) });
  };
  const mdFolders = [...sfs, ...refs.map(refKey), ...(opts?.open_folders ?? [])].filter((f, i, all) => all.indexOf(f) === i);
  const [mdFiles, setMdFiles] = useState<AgentsMdFile[]>([]);
  const mdKey = mdFolders.join("\n");
  useEffect(() => {
    let live = true;
    get<{ files: AgentsMdFile[] }>(`/agents-md-candidates${mdKey ? "?" + folderQuery(mdKey.split("\n")) : ""}`)
      .then((r) => { if (live) setMdFiles(r.files); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [mdKey, rescan]);
  const isolation = opts?.isolation?.[a.provider ?? opts?.default_provider ?? ""] ?? null;
  const shown = skills.filter((s) => !q || `${s.name} ${s.description} ${s.folder}`.toLowerCase().includes(q.toLowerCase()));
  const missing = a.skills.filter((p) => !known.has(p));
  const toggle = (p: string) => onChange({ skills: a.skills.includes(p) ? a.skills.filter((x) => x !== p) : [...a.skills, p] });
  const mine = sys.edges.filter((e) => e.source === a.id || e.target === a.id);
  return (
    <div className="agentsys-form" data-testid="agentsys-agent-form">
      <h4>Agent {sys.entry === a.id ? <span className="chip">★ entry</span> : <button className="link-btn small" onClick={onEntry} data-testid="agentsys-make-entry">make it the entry</button>}</h4>
      <div className="agentsys-row">
        <label>Name<input value={a.name} maxLength={80} onChange={(e) => onChange({ name: e.target.value })} data-testid="agentsys-agent-name" /></label>
        <label>Id<input value={idDraft} maxLength={40} onChange={(e) => setIdDraft(e.target.value)} onBlur={() => { onId(idDraft); setIdDraft(a.id); }}
          className="mono" title="What the other agents call it in their routes" /></label>
      </div>
      <label>Role (one line)<input value={a.role} maxLength={300} onChange={(e) => onChange({ role: e.target.value })} placeholder="e.g. Writes and tests SYCL kernels"
        data-testid="agentsys-agent-role" /></label>
      <label>Instructions
        <textarea rows={5} value={a.instructions} maxLength={20000} onChange={(e) => onChange({ instructions: e.target.value })}
          placeholder="How it works, what it must and must not do, what its answer contains" data-testid="agentsys-agent-instructions" />
      </label>
      <label>Agent and model</label>
      <ModelChoice value={a.provider || a.model || a.variant ? { provider: a.provider ?? undefined, model: a.model ?? undefined, variant: a.variant ?? undefined } : null}
        onChange={(v) => onChange({ provider: v?.provider ?? null, model: v?.model ?? null, variant: v?.variant ?? null })}
        provider={opts?.default_provider} providers={opts?.providers.length ? opts.providers : undefined} />
      <label>Works on
        <select value={a.machine} onChange={(e) => onChange({ machine: e.target.value })} data-testid="agentsys-agent-machine">
          <option value="local">this server</option>
          {machines.map((m) => <option key={m} value={m}>{m}</option>)}
          {a.machine !== "local" && !machines.includes(a.machine) && <option value={a.machine}>{a.machine} (unknown)</option>}
        </select>
      </label>
      {a.machine !== "local" && <p className="muted small">The agent CLI runs on this server and runs its commands on {a.machine} over ssh (as a machine chat in server mode).</p>}
      <div className="agentsys-checks">
        <label><input type="checkbox" checked={a.web_search} onChange={(e) => onChange({ web_search: e.target.checked })} /> web search</label>
        <label><input type="checkbox" checked={a.read_only} onChange={(e) => onChange({ read_only: e.target.checked })} /> read only</label>
        <label><input type="checkbox" checked={a.approval} onChange={(e) => onChange({ approval: e.target.checked })} data-testid="agentsys-agent-approval" /> wait for my approval before each turn</label>
        <label title={"When it answers without delegating, it is sent back once to delegate (or to say why it did not)"
          + (canDelegate ? "" : ". It needs a delegate link to another agent.")}>
          <input type="checkbox" checked={!!a.must_delegate} onChange={(e) => onChange({ must_delegate: e.target.checked })}
            data-testid="agentsys-agent-must-delegate" /> delegate before answering
        </label>
      </div>
      <label>Skill folders</label>
      <FolderList folders={sfs} info={info} testid="agentsys-skillfolder" placeholder="/path/to/a/folder with skills, or <machine>:/path"
        suggestions={(opts?.open_folders ?? []).filter((f) => !sfs.includes(f))} onAdd={(f) => addFolder("skill", f)} onRemove={(f) => removeFolder("skill", f)}
        onRescan={() => setRescan((n) => n + 1)} anyMachine browse={{ title: "Add a skill folder", hint: "Open the folder that holds the skills, then add it.", machines }}
        note="Where this agent's own skills are: on this server, or on a machine (a run copies the skills it gives from there). Its skills are listed below and ticked when the folder is added; an open folder can be added too." />
      <label>Reference folders</label>
      <FolderList folders={refs} info={Object.fromEntries(refs.map((f) => [f, info[refKey(f)]]))} where={local ? undefined : a.machine} testid="agentsys-ref"
        placeholder={local ? "/path/to/a/folder on this server" : `/path/to/a/folder on ${a.machine}`}
        onAdd={(f) => addFolder("ref", f)} onRemove={(f) => removeFolder("ref", f)} onRescan={() => setRescan((n) => n + 1)}
        browse={{ title: "Add a reference folder", hint: "The agent reads this folder for background.", machine: a.machine }}
        note={`Read-only background for this agent${local ? "" : ` (paths on ${a.machine}, where it works)`}. Skills found in them are listed below for this agent only, unticked: tick those it should use.`} />
      <label>AGENTS.md ({ticked(mdFiles, a.agents_md ?? null).length} given{a.agents_md == null ? ", default" : ""})</label>
      <AgentsMdList files={mdFiles} chosen={a.agents_md ?? null} onChange={(n) => onChange({ agents_md: n })} testid="agentsys-agents-md" machines={machines} />
      <span className="muted small">
        The agent gets only the ticked files (their text, in this order) and only the ticked skills: its CLI&apos;s own lookup of AGENTS.md files and skills is
        turned off. Ticked by default: the files its CLI would load by itself (the global one{a.agents_md == null ? ", and in a chat's run that folder's own" : ""}).
        A file on a machine (Browse…, or <code>&lt;machine&gt;:/path</code>) is copied from there when a run starts.
      </span>
      {isolation && <p className="small warn agentsys-isolation" data-testid="agentsys-isolation">{isolation}</p>}
      <label>Skills ({a.skills.length} given)
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={`Filter the ${skills.length} skills`} data-testid="agentsys-skill-filter" />
      </label>
      <div className="agentsys-skills" data-testid="agentsys-skills">
        {missing.map((p) => (
          <label key={p} className="missing" title={p}><input type="checkbox" checked onChange={() => toggle(p)} /> {p.split("/").slice(-2, -1)[0]} <span className="muted small">(not found now)</span></label>
        ))}
        {[...shown].sort((x, y) => Number(a.skills.includes(y.path)) - Number(a.skills.includes(x.path))).slice(0, 200).map((s) => (
          <div key={s.path} className="agentsys-skill-row">
            <label title={`${s.description}\n${s.path}`}>
              <input type="checkbox" checked={a.skills.includes(s.path)} onChange={() => toggle(s.path)} data-testid="agentsys-skill" data-skill={s.name}
                data-ref={s.reference ? "1" : undefined} data-skill-folder={s.skillFolder ? "1" : undefined} /> {s.name}
              <span className="muted small"> · {s.own ? "app skill" : s.skillFolder ? `skill folder: ${tail(s.skillFolder)}` : s.reference ? `reference: ${tail(s.reference)}` : s.single ? `file: ${tail(s.folder)}` : `${tail(s.folder)} (not in its folders)`}</span>
            </label>
            {!onMachine(s.path) && <button className="icon-btn small agentsys-skill-edit" title={`Edit ${s.name}'s SKILL.md`} aria-label={`Edit ${s.name}`}
              onClick={() => { setMaking(false); setEditing(editing === s.path ? null : s.path); }} data-testid="agentsys-skill-edit" data-skill={s.name}>✎</button>}
          </div>
        ))}
        {!skills.length && <span className="muted small">No skill yet: add a skill folder, pick a SKILL.md, or make one with + New skill.</span>}
      </div>
      <div className="agentsys-row-buttons">
        {!making && <button className="btn small agentsys-new-skill" onClick={() => { setEditing(null); setMaking(true); }} data-testid="agentsys-new-skill">+ New skill</button>}
        <button className="btn small" onClick={() => setPickSkill(true)} data-testid="agentsys-pick-skill"
          title="Give this agent one skill: pick its SKILL.md on this server or on a machine">+ SKILL.md file…</button>
      </div>
      {pickSkill && (
        <FolderPicker title="Give a skill (its SKILL.md)" hint="Open the skill's folder, then click its SKILL.md." machines={machines}
          file={{ what: "SKILL.md", match: (n) => n === "SKILL.md" }} confirmLabel="Give this skill" onClose={() => setPickSkill(false)}
          onChoose={(p, m) => { setPickSkill(false); const x = atMachine(p, m); if (!a.skills.includes(x)) onChange({ skills: [...a.skills, x] }); }} />
      )}
      {making && <NewSkill dir={opts?.skills_dir} onCancel={() => setMaking(false)}
        onMade={(skill, all) => { onSkills(all); onChange({ skills: [...a.skills.filter((p) => p !== skill.path), skill.path] }); setMaking(false); }} />}
      {editing && <SkillEditor key={editing} path={editing} users={sys.agents.filter((x) => x.skills.includes(editing)).map((x) => x.name)}
        onClose={() => setEditing(null)} onSaved={(all) => { onSkills(all); setRescan((n) => n + 1); }} />}
      {mine.length > 0 && <p className="muted small">Links: {mine.map((e) => `${e.source} ${e.kind} → ${e.target}`).join(" · ")}</p>}
      <button className="btn danger" onClick={onRemove} data-testid="agentsys-agent-delete">Delete the agent</button>
    </div>
  );
}

const tail = (f: string) => f.split("/").slice(-2).join("/");
const folderQuery = (folders: string[]) => folders.map((f) => `folder=${encodeURIComponent(f)}`).join("&");

/** A list of folders of an agent (skill folders, reference folders), each with the number of skills found in it.
 * `where`: the machine its paths are on; `anyMachine`: a folder may be on a machine (`<machine>:/path`); `browse`: the
 * folder picker (on `machine`, or on this server and `machines`). */
function FolderList({ folders, info, where, anyMachine, testid, placeholder, suggestions, note, browse, onAdd, onRemove, onRescan }: {
  folders: string[]; info: Record<string, RefFolder | undefined>; where?: string; anyMachine?: boolean; testid: string; placeholder: string; suggestions?: string[]; note: string;
  browse?: { title: string; hint: string; machine?: string; machines?: string[] };
  onAdd: (f: string) => Promise<string | null>; onRemove: (f: string) => void; onRescan: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [browsing, setBrowsing] = useState(false);
  const addPath = async (f: string): Promise<boolean> => {
    setErr(null);
    if (!(f.startsWith("/") || (anyMachine && onMachine(f)))) {
      setErr(anyMachine ? "Give the folder's absolute path (starting with /), or <machine>:/path for one on a machine." : "Give the folder's absolute path (starting with /).");
      return false;
    }
    const e = await onAdd(f);
    if (e) setErr(e);
    return !e;
  };
  const add = async () => {
    const f = draft.trim().replace(/(.)\/+$/, "$1");
    if (!f) return;
    if (await addPath(f)) setDraft("");
  };
  return (
    <div className="agentsys-refs" data-testid={`${testid}s`}>
      {folders.map((f) => {
        const i = info[f];
        return (
          <div key={f} className="agentsys-ref-row" data-testid={testid} data-folder={f}>
            <span className="mono small" title={f}>{f}</span>
            <span className={`muted small${i && !i.exists ? " warn" : ""}`} title={i?.error}>
              {where ? `on ${where}${i ? " · " : ""}` : ""}{!i ? "" : i.error ? "cannot be read now" : !i.exists ? "not found now" : `${i.skills.length} skill${i.skills.length === 1 ? "" : "s"}`}
            </span>
            <button className="icon-btn small" title={`Remove ${f}`} aria-label={`Remove ${f}`} onClick={() => onRemove(f)} data-testid={`${testid}-remove`}>✕</button>
          </div>
        );
      })}
      <div className="agentsys-ref-add">
        <input value={draft} onChange={(e) => { setDraft(e.target.value); setErr(null); }} placeholder={placeholder} list={suggestions?.length ? `${testid}-suggestions` : undefined}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void add(); } }} className="mono" data-testid={`${testid}-input`} />
        {!!suggestions?.length && <datalist id={`${testid}-suggestions`}>{suggestions.map((f) => <option key={f} value={f} />)}</datalist>}
        <button className="btn small" onClick={() => void add()} disabled={!draft.trim()} data-testid={`${testid}-add`}>Add</button>
        {browse && <button className="btn small" onClick={() => setBrowsing(true)} data-testid={`${testid}-browse`}>Browse…</button>}
        {folders.length > 0 && <button className="icon-btn small" title="Look for skills in the folders again" aria-label="Rescan the folders" onClick={onRescan}>↻</button>}
      </div>
      {err && <span className="small warn" data-testid={`${testid}-error`}>{err}</span>}
      <span className="muted small">{note}</span>
      {browsing && browse && (
        <FolderPicker title={browse.title} hint={browse.hint} machine={browse.machine} machines={browse.machines} confirmLabel="Add this folder"
          onClose={() => setBrowsing(false)}
          onChoose={(p, m) => { setBrowsing(false); void addPath(browse.machine ? p : atMachine(p, m)); }} />
      )}
    </div>
  );
}

/** A new skill of the app's own: written to `<state>/agent-systems/skills/<name>/SKILL.md`, then ticked for the agent. */
function NewSkill({ dir, onMade, onCancel }: { dir?: string; onMade: (skill: Skill, all: Skill[]) => void; onCancel: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const make = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await post<{ skill: Skill; skills: Skill[] }>("/agent-system-skills", { name: name.trim(), description, instructions });
      onMade(r.skill, r.skills);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="agentsys-skill-box" data-testid="agentsys-new-skill-form">
      <b className="small">New skill</b>
      <label>Name (lower case, digits, dashes)
        <input value={name} maxLength={64} onChange={(e) => setName(e.target.value.toLowerCase().replace(/\s+/g, "-"))} placeholder="e.g. kernel-bench"
          className="mono" data-testid="agentsys-new-skill-name" />
      </label>
      <label>Description (when to use it: the agent picks a skill by it)
        <input value={description} maxLength={400} onChange={(e) => setDescription(e.target.value)} placeholder="e.g. Benchmark a GPU kernel and report the times"
          data-testid="agentsys-new-skill-description" />
      </label>
      <label>Instructions (the body of its SKILL.md, Markdown)
        <textarea rows={6} value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder="The steps, commands and checks the agent follows"
          data-testid="agentsys-new-skill-instructions" />
      </label>
      {dir && <span className="muted small">Saved in <code>{dir}</code>, offered to every agent.</span>}
      {err && <span className="error-text small">{err}</span>}
      <div className="agentsys-row-buttons">
        <button className="btn primary small" disabled={busy || !name.trim() || !description.trim()} onClick={() => void make()} data-testid="agentsys-new-skill-create">Create and give it</button>
        <button className="btn small" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

/** A skill's SKILL.md, edited in place: saved only over the version that was opened. */
function SkillEditor({ path, users, onClose, onSaved }: { path: string; users: string[]; onClose: () => void; onSaved: (all: Skill[]) => void }) {
  const [file, setFile] = useState<{ text: string; sha256: string; writable: boolean; own: boolean } | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState<{ msg: string; changed?: boolean } | null>(null);
  const [state, setState] = useState<"" | "saving" | "saved">("");
  const load = useCallback(async () => {
    setErr(null);
    try {
      const f = await get<{ text: string; sha256: string; writable: boolean; own: boolean }>(`/agent-system-skills/file?path=${encodeURIComponent(path)}`);
      setFile(f);
      setText(f.text);
    } catch (e) {
      setErr({ msg: (e as ApiError).message });
    }
  }, [path]);
  useEffect(() => { void load(); }, [load]);
  const saveIt = async () => {
    if (!file) return;
    setState("saving");
    setErr(null);
    try {
      const r = await put<{ sha256: string; skills: Skill[] }>("/agent-system-skills/file", { path, text, base_sha256: file.sha256 });
      setFile({ ...file, text, sha256: r.sha256 });
      setState("saved");
      onSaved(r.skills);
    } catch (e) {
      const ae = e as ApiError;
      setState("");
      setErr({ msg: ae.message, changed: ae.code === "FILE_CHANGED" });
    }
  };
  return (
    <div className="agentsys-skill-box" data-testid="agentsys-skill-editor">
      <b className="small">{path.split("/").slice(-2, -1)[0]} <span className="muted">· {file?.own ? "app skill" : "folder skill"}</span></b>
      <span className="muted small mono agentsys-skill-path">{path}</span>
      {users.length > 0 && <span className="muted small">Given to {users.join(", ")} here; a change applies to every agent that has it, in every system.</span>}
      {file && !file.writable && <span className="error-text small">This file is read only for the server.</span>}
      <textarea rows={12} className="mono" value={text} onChange={(e) => { setText(e.target.value); setState(""); }} disabled={!file}
        data-testid="agentsys-skill-text" />
      {err && <span className="error-text small" data-testid="agentsys-skill-error">{err.msg}{err.changed ? " Reload shows the newer version (your edits here are dropped)." : ""}</span>}
      <div className="agentsys-row-buttons">
        <button className="btn primary small" disabled={!file || !file.writable || text === file.text || state === "saving"} onClick={() => void saveIt()}
          data-testid="agentsys-skill-save">{state === "saving" ? "Saving…" : "Save"}</button>
        {err?.changed && <button className="btn small" onClick={() => void load()} data-testid="agentsys-skill-reload">Reload</button>}
        <button className="btn small" onClick={onClose}>Close</button>
        {state === "saved" && <span className="muted small" data-testid="agentsys-skill-saved">saved</span>}
      </div>
    </div>
  );
}

function routeText(r: Record<string, unknown> | null): string | null {
  if (!r) return null;
  if (Array.isArray(r.delegate)) return "→ delegates to " + (r.delegate as { to?: string }[]).map((t) => t.to).join(", ");
  if (r.handoff && typeof r.handoff === "object") return "→ hands off to " + String((r.handoff as { to?: string }).to);
  if (typeof r.verdict === "string") return r.verdict === "revise" ? "✗ asks for a revision" : "✓ approves";
  return null;
}

function Runs({ sys, openRun, studioRun, savedForRun }: {
  sys: SystemDef; openRun: { run: string; at: number } | null;
  studioRun: React.MutableRefObject<{ team: string; run: string } | null>; savedForRun: () => Promise<boolean>;
}) {
  const session = useContext(TeamSession)!;
  const detail = useRef<HTMLDivElement>(null);
  const jump = (selector: string) => {
    const target = detail.current?.querySelector<HTMLElement>(selector);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest" });
  };
  const [rows, setRows] = useState<RunRow[]>([]);
  const listPane = usePane("agentsys.runlist", 260, 160, 700);
  const [task, setTask] = useState("");
  // A remembered Studio selection is only a hint: another view may have deleted it.
  // Explicit discussion links, clicks and launches take precedence over list responses.
  const remembered = useRef(studioRun.current?.team === sys.id ? studioRun.current.run : null);
  const [open, setOpen] = useState<string | null>(openRun?.run ?? null);
  useEffect(() => { if (open) studioRun.current = { team: sys.id, run: open }; }, [studioRun, sys.id, open]);
  useEffect(() => { if (openRun) setOpen(openRun.run); }, [openRun]);
  const [loaded, setRun] = useState<Run | null>(null);
  const run = loaded?.id === open ? loaded : null;
  const [starting, setStarting] = useState(false);
  const launching = useRef(false);
  const [acting, setActing] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [runPath, setRunPath] = useState<string[]>([]);
  useEffect(() => { setRunPath([]); setNotes({}); setErr(null); }, [open]);
  const listRequest = useRef(0);
  const loadRows = useCallback(async () => {
    const request = ++listRequest.current;
    try {
      const r = await get<{ runs: RunRow[] }>(`/agent-systems/${sys.id}/runs`);
      if (request !== listRequest.current) return;
      setRows(r.runs);
      const restore = remembered.current;
      remembered.current = null;
      const fallback = r.runs.find((row) => row.id === restore) ?? r.runs[0];
      if (!fallback && studioRun.current?.team === sys.id && studioRun.current.run === restore) studioRun.current = null;
      setOpen((o) => o ?? fallback?.id ?? null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [sys.id, studioRun]);
  useEffect(() => { void loadRows(); }, [loadRows]);
  // The open run has its own detail poll; keep other live rows current while browsing history.
  const otherLive = rows.some((r) => r.id !== open && RUNNING(r.status));
  useEffect(() => {
    if (!otherLive) return;
    const timer = window.setInterval(() => void loadRows(), 4000);
    return () => window.clearInterval(timer);
  }, [loadRows, otherLive]);
  useEffect(() => {
    if (!open) { setRun(null); return; }
    if (acting) return; // invalidate the pre-approval poll; resume with a fresh read after the action
    let alive = true;
    let t: number | undefined;
    const tick = async () => {
      try {
        const r = await get<Run>(`/agent-runs/${open}`);
        if (!alive) return;
        setRun(r);
        if (RUNNING(r.status)) t = window.setTimeout(() => void tick(), 1500);
        else void loadRows();
      } catch (e) {
        if (alive) setErr((e as ApiError).message);
      }
    };
    void tick();
    return () => { alive = false; window.clearTimeout(t); };
  }, [open, loadRows, acting]);
  const start = async () => {
    if (launching.current || !task.trim() || !sys.agents.length) return;
    launching.current = true;
    setStarting(true);
    setErr(null);
    try {
      if (!(await savedForRun())) { setErr("Run not started. Correct the unsaved team settings and try again."); return; }
      // Reopening the team waits for this launch before reading history.
      const r = await session.write(() => post<Run>(`/agent-systems/${sys.id}/runs`, { task }));
      setTask("");
      setOpen(r.id);
      await loadRows();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      launching.current = false;
      setStarting(false);
    }
  };
  const act = async (fn: () => Promise<unknown>) => {
    setActing(true);
    setErr(null);
    try {
      await fn();
      await loadRows();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setActing(false);
    }
  };
  // the state of every node of the run by its address; a module takes the state of its latest turn inside, or
  // running / waiting while any turn inside it is
  const states = useMemo(() => {
    const out: Record<string, string> = {};
    const busy: Record<string, string> = {};
    for (const st of run?.steps ?? []) {
      const s = st.status === "completed" ? "done" : st.status;
      const parts = (st.key ?? st.agent).split("/");
      for (let i = 1; i <= parts.length; i++) {
        const k = parts.slice(0, i).join("/");
        out[k] = s;
        if (s === "waiting" || (s === "running" && busy[k] !== "waiting")) busy[k] = s;
      }
    }
    return { ...out, ...busy };
  }, [run]);
  const who = (key: string | null) => (key && run ? nameAt(run.system, key) : key ?? "");
  const level = run ? levelAt(run.system, runPath) : null;
  const prefix = runPath.join("/");
  const levelStates = level ? Object.fromEntries(level.agents.map((a) => [a.id, states[prefix ? `${prefix}/${a.id}` : a.id]]).filter(([, v]) => v)) : {};
  const waitings = run ? (run.waitings ?? (run.waiting ? [run.waiting] : [])) : [];
  const history = rows.map((r) => run?.id === r.id ? run : r);
  return (
    <div className="agentsys-runs" data-testid="agentsys-runs">
      <div className="agentsys-start">
        <button className="btn small" aria-expanded={!listPane.folded} onClick={() => listPane.setFolded(!listPane.folded)} data-testid="agentsys-history">{listPane.folded ? "Show" : "Hide"} history</button>
        <textarea rows={1} disabled={starting} aria-label="Task for the team" value={task} onChange={(e) => setTask(e.target.value)} placeholder={`The task for ${sys.agents.find((a) => a.id === sys.entry)?.name ?? "the entry agent"}…`}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && task.trim()) void start(); }} data-testid="agentsys-task" />
        <button className="btn primary" disabled={starting || !task.trim() || !sys.agents.length} onClick={() => void start()} data-testid="agentsys-run">{starting ? "Starting…" : "▶ Run"}</button>
      </div>
      {err && <div className="error-text" role="alert">{err}</div>}
      <div className="agentsys-runs-body">
        {!listPane.folded && <div className="agentsys-run-list" style={{ width: listPane.size }} data-testid="agentsys-run-list">
          {history.map((r) => (
            <div key={r.id} className={`list-item ${r.id === open ? "selected" : ""}`} role="button" tabIndex={0} onClick={() => setOpen(r.id)}
              onKeyDown={(e) => { if (e.key === "Enter") setOpen(r.id); }} data-testid="agentsys-run-item" data-run={r.id} data-status={r.status}>
              <span className="terminals-text"><span className="terminals-label">{(r.title ?? r.task).slice(0, 80)}</span>
                <span className="muted small"><span className={`agentsys-status ${r.status}`}>{r.status}</span> · {r.turns} turn{r.turns === 1 ? "" : "s"} · {new Date(r.created).toLocaleString()}</span></span>
            </div>
          ))}
          {!rows.length && <div className="muted small">No run yet.</div>}
        </div>}
        <Splitter dir="x" side="before" pane={listPane} label="run list" testId="agentsys-runlist-splitter" keyboard />
        {run && (
          <div key={run.id} ref={detail} className="agentsys-run" data-run={run.id} data-testid="agentsys-run-view">
            <div className="agentsys-run-head">
              <span className={`agentsys-status ${run.status}`} data-testid="agentsys-run-status">{run.status}</span>
              <span className="muted small">{run.turns} turn{run.turns === 1 ? "" : "s"}</span>
              <nav className="agentsys-run-nav" aria-label="Run navigation">
                <span className="small muted">Jump to</span>
                {!!waitings.length && <button className="btn small" onClick={() => jump(".agentsys-waiting")}>Approvals ({waitings.length})</button>}
                <button className="btn small" onClick={() => jump(".agentsys-graph-box")}>Graph</button>
                {run.result != null && <button className="btn small" onClick={() => jump(".agentsys-result")}>Result</button>}
                <button className="btn small" onClick={() => jump(".agentsys-steps")}>Steps</button>
              </nav>
              <details className="small muted"><summary>Shared folder</summary><code>{run.folder}</code></details>
              {RUNNING(run.status) && <button disabled={acting} className="btn small danger" onClick={() => void act(() => post(`/agent-runs/${run.id}/cancel`))} data-testid="agentsys-stop">■ Stop</button>}
              {!RUNNING(run.status) && <button disabled={acting} className="btn small" onClick={() => void act(async () => { await del(`/agent-runs/${run.id}`); setOpen(null); studioRun.current = null; })}>Delete the run</button>}
            </div>
            {waitings.map((w) => {
              const n = w.step ?? 0;
              const note = notes[n] ?? "";
              return (
                <div key={n} tabIndex={-1} className="agentsys-waiting" data-testid="agentsys-waiting" data-step={w.step}>
                  <b>{who(w.key ?? w.agent)}</b> waits for your approval before its turn ({STEP_TEXT[w.kind] ?? w.kind}).
                  <details><summary>What it was given</summary><pre>{w.message}</pre></details>
                  <input value={note} onChange={(e) => setNotes((v) => ({ ...v, [n]: e.target.value }))} placeholder="A note for it (optional)" />
                  <button disabled={acting} className="btn primary" onClick={() => void act(async () => {
                    await post(`/agent-runs/${run.id}/approve`, { approve: true, note, step: w.step ?? null });
                    setNotes((v) => { const c = { ...v }; delete c[n]; return c; });
                  })} data-testid="agentsys-approve">Approve</button>
                  <button disabled={acting} className="btn" onClick={() => void act(() => post(`/agent-runs/${run.id}/approve`, { approve: false, note, step: w.step ?? null }))}>Stop the run</button>
                </div>
              );
            })}
            {runPath.length > 0 && (
              <nav className="agentsys-crumbs small" data-testid="agentsys-run-crumbs">
                <button className="link-btn" onClick={() => setRunPath([])}>{run.system.name}</button>
                {runPath.map((m, i) => (
                  <span key={i}> › {i < runPath.length - 1
                    ? <button className="link-btn" onClick={() => setRunPath(runPath.slice(0, i + 1))}>{levelAt(run.system, runPath.slice(0, i)).agents.find((a) => a.id === m)?.name ?? m}</button>
                    : <b>{levelAt(run.system, runPath.slice(0, i)).agents.find((a) => a.id === m)?.name ?? m}</b>}</span>
                ))}
              </nav>
            )}
            {level && (
              <Graph sys={level} sel={null} states={levelStates}
                moduleText={(a) => `module · ${a.system?.name ?? "?"} · ${a.system?.agents.length ?? 0} nodes`}
                onSel={(x) => { const a = x?.t === "agent" ? level.agents.find((n) => n.id === x.id) : undefined; if (a && isModule(a) && a.system) setRunPath([...runPath, a.id]); }} />
            )}
            {level?.agents.some(isModule) && <p className="muted small">Click a module to see the agents inside it.</p>}
            {run.error && <div className="error-text" data-testid="agentsys-run-error">{run.error}</div>}
            {!!run.notices?.length && (
              <ul className="small warn agentsys-run-notices" data-testid="agentsys-run-notices">{run.notices.map((n, i) => <li key={i}>{n}</li>)}</ul>
            )}
            {run.result != null && (
              <div tabIndex={-1} className="agentsys-result" data-testid="agentsys-result"><h4>Result</h4><MarkdownView text={run.result} /></div>
            )}
            {run.discussion && (
              <p className="muted small" data-testid="agentsys-run-discussion">Answers a {run.discussion.side ? "side question" : "question"} asked in a discussion of <code>{run.discussion.document_path}</code>
                {run.resumed_from ? " — it goes on with the agents' sessions and folder of the discussion's earlier run" : ""}. Its result is the answer there.
                {run.discussion.side ? " The agent given a side question delegates before it answers." : ""}</p>
            )}
            <details open={!run.result && !run.discussion}><summary>{run.discussion ? "The task (the prompt the discussion built)" : "The task"}</summary><pre className="agentsys-task-text">{run.task}</pre></details>
            <ol tabIndex={-1} className="agentsys-steps">
              {run.steps.map((st) => (
                <li key={st.n} className={`agentsys-step ${st.status}`} data-testid="agentsys-step" data-agent={st.agent} data-key={st.key ?? st.agent} data-kind={st.kind}>
                  <div className="agentsys-step-head">
                    <b>{who(st.key ?? st.agent)}</b> <span className="muted small">· {STEP_TEXT[st.kind] ?? st.kind}{st.source ? ` from ${who(st.source)}` : ""}</span>
                    <span className={`agentsys-status ${st.status}`}>{st.status}</span>
                    {routeText(st.route) && <span className="chip">{routeText(st.route)}</span>}
                  </div>
                  <details><summary className="small">What it was given</summary><pre>{st.message}</pre></details>
                  {st.text ? <MarkdownView text={st.text} /> : st.status === "running" ? <span className="muted small">working…</span> : null}
                  {st.error && <div className="error-text">{st.error}</div>}
                </li>
              ))}
            </ol>
          </div>
        )}
      </div>
    </div>
  );
}
