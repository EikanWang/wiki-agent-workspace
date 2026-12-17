/* Task Forces → Board: the project's missions (newest first) and the one open — its status and controls (pause,
   resume, cancel, replan, summarize, a message to the manager), the task graph with a drilldown of one task (its
   attempts, outputs, workspaces and runs; accept, ask for a revision, retry on another worker, cancel), the manager's
   turns, the team (pools, slots and what each is doing) and the mission's history. Every change is an Action posted
   by the panel (ForcePanel.tsx); the panel polls the open mission and passes it back in. */
import { useEffect, useMemo, useRef, useState } from "react";
import MarkdownView from "../MarkdownView";
import { confirmAction } from "../Confirm";
import { timeAgo, utc8 } from "../../time";
import { documentationLabel } from "../../resourceLabels";
import { effectiveResources } from "./ForceResources";
import { type Action, type Attempt, type ForceProps, ID_RULE, LIMITS, autoTarget, cleanSpec, targetIssue, type Mission, type MissionStatus, type Pool, type Spec, type Summary, type Task, type TaskStatus, type Template, workerId } from "./forceApi";
import { TargetSelect } from "./ForceDesigner";
import "./ForceBoard.css";

const TASK_LABEL: Record<TaskStatus, string> = {
  blocked: "Blocked", ready: "Ready", running: "Running", waiting: "Waiting for input", submitted: "Submitted",
  failed: "Failed", accepted: "Accepted", cancelled: "Cancelled",
};
const TASK_ORDER: TaskStatus[] = ["accepted", "submitted", "running", "waiting", "ready", "blocked", "failed", "cancelled"];
const MISSION_LABEL: Record<MissionStatus, string> = {
  planning: "Planning", running: "Running", paused: "Paused", attention: "Needs attention", summarizing: "Summarizing",
  completed: "Completed", cancelled: "Cancelled", failed: "Failed",
};
const PHASE_LABEL: Record<NonNullable<Attempt["phase"]>, string> = { plan: "Plan", update: "Update", summary: "Summary", work: "Work" };
const MISSION_DONE = new Set<MissionStatus>(["completed", "cancelled", "failed"]);
const TASK_ACTIVE = new Set<TaskStatus>(["running", "waiting"]);
const ATTEMPT_ACTIVE = new Set(["running", "waiting"]);

const at = (sec: number | undefined) => (sec ? utc8(sec * 1000) : "");
const ago = (sec: number | undefined) => (sec ? timeAgo(new Date(sec * 1000).toISOString()) : "");
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
export function duration(start: number, end: number | undefined, now = Date.now() / 1000): string {
  const s = Math.max(0, Math.round((end ?? now) - start));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

/* ---------- pure helpers (layout, slots, attention) ---------- */

export interface Slot { id: string; pool: Pool; index: number; template: string }
/** Every worker slot of the force: `${pool.id}:${i}` (1-based), its template the pool's or the slot's override. */
export function slotsOf(pools: Pool[]): Slot[] {
  return pools.flatMap((pool) => Array.from({ length: pool.max }, (_, k) => ({
    id: workerId(pool.id, k + 1), pool, index: k + 1, template: pool.overrides?.[String(k + 1)] ?? pool.template,
  })));
}

export interface Layout {
  pos: Record<string, { x: number; y: number; layer: number }>; canvasW: number; canvasH: number; order: string[];
  /** the number of cards in each column */
  rows: number[];
}
// Room for the status row, two complete lines of title, and the worker label.
export const CARD_W = 208, CARD_H = 88, GAP_X = 56, GAP_Y = 20, PAD = 12;
/** A layered layout of the task graph: a task's column is the longest chain of its dependencies (unknown ids and
    cycles are ignored), the rows of a column follow the mean row of their dependencies (fewer crossings). */
export function layout(tasks: Pick<Spec, "id" | "dependsOn">[]): Layout {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const depth = new Map<string, number>();
  const visit = (id: string, path: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (path.has(id)) return 0;
    path.add(id);
    let d = 0;
    for (const dep of byId.get(id)?.dependsOn ?? []) if (byId.has(dep) && !path.has(dep)) d = Math.max(d, visit(dep, path) + 1);
    path.delete(id);
    depth.set(id, d);
    return d;
  };
  tasks.forEach((t) => visit(t.id, new Set()));
  const layers: string[][] = [];
  tasks.forEach((t) => { const d = depth.get(t.id) ?? 0; (layers[d] ??= []).push(t.id); });
  const row = new Map<string, number>();
  layers.forEach((ids, li) => {
    if (li > 0) {
      const key = (id: string) => {
        const rs = (byId.get(id)?.dependsOn ?? []).map((d) => row.get(d)).filter((r): r is number => r !== undefined);
        return rs.length ? rs.reduce((a, b) => a + b, 0) / rs.length : Number.MAX_SAFE_INTEGER;
      };
      const first = new Map(ids.map((id, i) => [id, i]));
      ids.sort((a, b) => key(a) - key(b) || first.get(a)! - first.get(b)!);
    }
    ids.forEach((id, i) => row.set(id, i));
  });
  const pos: Layout["pos"] = {};
  layers.forEach((ids, li) => ids.forEach((id, ri) => { pos[id] = { x: PAD + li * (CARD_W + GAP_X), y: PAD + ri * (CARD_H + GAP_Y), layer: li }; }));
  const rows = Math.max(1, ...layers.map((l) => l.length));
  return {
    pos, order: layers.flat(), rows: layers.map((l) => l.length),
    canvasW: PAD * 2 + Math.max(1, layers.length) * CARD_W + Math.max(0, layers.length - 1) * GAP_X,
    canvasH: PAD * 2 + rows * CARD_H + (rows - 1) * GAP_Y,
  };
}

/** The SVG path of the arrow from a dependency to its task. An arrow that skips columns passes each column in between
    through the free lane (between two cards, above the first or below the last) nearest its straight line, so no
    card hides it. */
export function edgePath(lay: Layout, from: string, to: string): string {
  const a = lay.pos[from], b = lay.pos[to];
  const x1 = a.x + CARD_W, y1 = a.y + CARD_H / 2, x2 = b.x - 2, y2 = b.y + CARD_H / 2;
  if (x2 <= x1) return `M${x1},${y1} C${x1 + 60},${y1} ${x2 - 60},${y2} ${x2},${y2}`;
  const pts: [number, number][] = [[x1, y1]];
  for (let l = a.layer + 1; l < b.layer; l++) {
    const left = PAD + l * (CARD_W + GAP_X);
    const want = y1 + ((y2 - y1) * (left + CARD_W / 2 - x1)) / (x2 - x1);
    let lane = PAD - GAP_Y / 2;
    for (let r = 0; r <= (lay.rows[l] ?? 0); r++) {
      const y = PAD - GAP_Y / 2 + r * (CARD_H + GAP_Y);
      if (Math.abs(y - want) < Math.abs(lane - want)) lane = y;
    }
    pts.push([left - GAP_X / 4, lane], [left + CARD_W + GAP_X / 4, lane]);
  }
  pts.push([x2, y2]);
  let d = `M${x1},${y1}`;
  for (let i = 1; i < pts.length; i++) {
    const [px, py] = pts[i - 1], [qx, qy] = pts[i];
    if (py === qy && i % 2 === 0 && i < pts.length - 1) { d += ` L${qx},${qy}`; continue; }
    const c = (qx - px) / 2;
    d += ` C${px + c},${py} ${qx - c},${qy} ${qx},${qy}`;
  }
  return d;
}

/** Whether a summary can be asked for now: a plan exists and every task is accepted or cancelled, no summary runs. */
export function canSummarize(m: Mission): boolean {
  const x = m as Mission & { needsPlan?: boolean };
  return !MISSION_DONE.has(m.status) && !x.needsPlan && m.tasks.length > 0
    && m.tasks.every((t) => t.status === "accepted" || t.status === "cancelled")
    && !m.manager.some((a) => a.phase === "summary" && ATTEMPT_ACTIVE.has(a.status));
}
/** The manager's turn caps of a mission (force_schedule.py: manager_turns, SUMMARY_TURNS) and what is used of them. */
export const SUMMARY_TURNS = 16;
export function managerTurns(m: Pick<Mission, "manager" | "snapshot">) {
  const planLimit = Math.min(64, 8 + m.snapshot.force.maxTasks);
  const plans = m.manager.filter((a) => a.phase === "plan" || a.phase === "update").length;
  const summaries = m.manager.filter((a) => a.phase === "summary").length;
  return { plans, planLimit, plansLeft: plans < planLimit, summaries, summaryLimit: SUMMARY_TURNS, summariesLeft: summaries < SUMMARY_TURNS };
}
/** The internal keys of the scheduler the board reads. */
const flags = (m: Mission) => m as Mission & { needsUpdate?: boolean; halted?: string };

/** The tasks that wait on the user: failed ones, and submissions when the force requires acceptance. */
export function attentionOf(m: Mission): Task[] {
  return m.tasks.filter((t) => t.status === "failed" || (t.status === "submitted" && m.snapshot.force.review));
}

/* ---------- the board ---------- */

export function ForceBoard(props: ForceProps) {
  const { missions, mission, openMission } = props;
  return (
    <div className="fb" data-testid="fb">
      <MissionList missions={missions} open={mission?.id ?? null} openMission={openMission} />
      <section className="fb-detail" aria-label="Mission" data-testid="fb-detail">
        {mission ? <MissionView key={mission.id} {...props} mission={mission} /> : (
          <div className="fb-empty" data-testid="fb-empty">
            <h3>No mission open</h3>
            <p className="muted">{missions.length ? "Choose a mission from the list to follow its tasks, review submissions and steer the manager." : "Launch a force from the Designer: give it an objective and its manager plans the tasks, or hand it a plan of your own."}</p>
          </div>
        )}
      </section>
    </div>
  );
}

function MissionList({ missions, open, openMission }: { missions: Summary[]; open: string | null; openMission: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "active" | "done">("all");
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...missions].sort((a, b) => b.created - a.created).filter((s) =>
      (filter === "all" || (filter === "done") === MISSION_DONE.has(s.status))
      && (!q || s.objective.toLowerCase().includes(q) || s.forceName.toLowerCase().includes(q)));
  }, [missions, query, filter]);
  const active = missions.filter((s) => !MISSION_DONE.has(s.status)).length;
  return (
    <nav className="fb-list" aria-label="Missions" data-testid="fb-missions">
      <div className="fb-list-head">
        <h3>Missions <span className="muted small">{missions.length ? `${missions.length} · ${active} active` : ""}</span></h3>
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a mission…" aria-label="Find a mission" data-testid="fb-mission-search" />
        <div className="fb-seg" role="group" aria-label="Show">
          {(["all", "active", "done"] as const).map((f) => (
            <button key={f} type="button" className="btn small" aria-pressed={filter === f} onClick={() => setFilter(f)} data-testid={`fb-filter-${f}`}>
              {f === "all" ? "All" : f === "active" ? "Active" : "Finished"}
            </button>
          ))}
        </div>
      </div>
      {shown.length ? (
        <ul className="fb-missions">
          {shown.map((s) => (
            <li key={s.id}>
              <button type="button" className={`fb-mission${s.id === open ? " active" : ""}`} aria-current={s.id === open ? "true" : undefined}
                onClick={() => openMission(s.id)} data-testid="fb-mission" data-id={s.id} data-status={s.status}>
                <span className="fb-mission-top">
                  <MissionChip status={s.status} />
                  <span className="muted small" title={at(s.updated)}>{ago(s.updated)}</span>
                </span>
                <span className="fb-mission-objective">{s.objective || "(no objective)"}</span>
                <span className="muted small">{s.forceName} · started {at(s.created)}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : <p className="muted small fb-list-none">{missions.length ? "No mission matches." : "No missions yet."}</p>}
    </nav>
  );
}

function MissionChip({ status }: { status: MissionStatus }) {
  return <span className="fb-chip" data-status={status} data-testid="fb-mission-status">{MISSION_LABEL[status] ?? status}</span>;
}
function TaskChip({ status }: { status: TaskStatus }) {
  return <span className="fb-chip" data-status={status} data-testid="fb-task-status">{TASK_LABEL[status] ?? status}</span>;
}
function AttemptChip({ status }: { status: string }) {
  return <span className="fb-chip" data-status={status === "completed" ? "accepted" : status} data-testid="fb-attempt-status">{status}</span>;
}

type Tab = "graph" | "list" | "manager" | "team" | "history";
const TABS: { id: Tab; label: string }[] = [
  { id: "graph", label: "Task graph" }, { id: "list", label: "Task list" }, { id: "manager", label: "Manager" },
  { id: "team", label: "Team" }, { id: "history", label: "History" },
];

interface Ctx {
  mission: Mission; templates: Map<string, Template>; slots: Slot[]; locked: boolean; pending: string | null;
  run: (key: string, a: Action, confirm?: { title: string; message: string; label: string }) => Promise<boolean>;
  openRun: (id: string) => void; templateName: (id: string) => string; workerName: (id: string) => string;
}

function MissionView(props: ForceProps & { mission: Mission }) {
  const { mission: m, busy, act, openRun } = props;
  const force = m.snapshot.force;
  const [tab, setTab] = useState<Tab>("graph");
  const [selected, setSelected] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [adding, setAdding] = useState(false);
  const [drafts, setDrafts] = useState<ReadonlyMap<string, Draft>>(() => new Map());
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const templates = useMemo(() => new Map(m.snapshot.templates.map((t) => [t.id, t])), [m.snapshot.templates]);
  const slots = useMemo(() => slotsOf(force.pools), [force.pools]);
  const templateName = (id: string) => {
    const t = templates.get(id);
    if (!t) return id;
    const role = m.snapshot.roleNames[t.role];
    return role && role !== t.name ? `${t.name} (${role})` : t.name;
  };
  const workerName = (id: string) => {
    if (!id) return "any worker";
    const s = slots.find((x) => x.id === id);
    return s ? `${s.pool.name} #${s.index}` : id === "manager" ? "Manager" : id;
  };
  const done = MISSION_DONE.has(m.status);
  const locked = busy || pending !== null;

  const run: Ctx["run"] = async (key, a, confirm) => {
    if (confirm && !(await confirmAction({ title: confirm.title, message: confirm.message, confirmLabel: confirm.label, danger: true }))) return false;
    setPending(key);
    setMsg(null);
    try {
      const ok = await act(a);
      if (alive.current) setMsg(ok ? { text: "Sent." } : { text: "The action was not applied; see the message above.", error: true });
      return ok;
    } finally { if (alive.current) setPending(null); }
  };
  const ctx: Ctx = { mission: m, templates, slots, locked: locked || done, pending, run, openRun, templateName, workerName };

  const attention = attentionOf(m);
  const counts = useMemo(() => {
    const c = Object.fromEntries(TASK_ORDER.map((s) => [s, 0])) as Record<TaskStatus, number>;
    m.tasks.forEach((t) => { c[t.status] = (c[t.status] ?? 0) + 1; });
    return c;
  }, [m.tasks]);
  const sel = m.tasks.find((t) => t.id === selected) ?? null;
  useEffect(() => { if (selected && !m.tasks.some((t) => t.id === selected)) setSelected(null); }, [m.tasks, selected]);
  const pick = (id: string) => { setSelected(id); if (tab !== "graph" && tab !== "list") setTab("graph"); };
  const managerActive = m.manager.some((a) => ATTEMPT_ACTIVE.has(a.status));
  const work = tab === "graph" || tab === "list";
  const full = m.tasks.length >= force.maxTasks;
  const turns = managerTurns(m);

  return (
    <div className="fb-mission-view" data-testid="fb-mission-view" data-status={m.status}>
      <header className="fb-head">
        <div className="fb-head-title">
          <MissionChip status={m.status} />
          <h3 data-testid="fb-objective">{m.objective}</h3>
        </div>
        <p className="muted small">
          {force.name} · v{force.version} · started {at(m.created)} · updated {ago(m.updated)}
          {managerActive ? <> · <span className="fb-live">manager working</span></> : null}
        </p>
        <Progress counts={counts} total={m.tasks.length} />
      </header>

      {m.error ? <div className="fb-banner error" role="alert" data-testid="fb-error"><strong>Problem:</strong> {m.error}</div> : null}
      {flags(m).halted === "summary" && !done ? (
        <div className="fb-banner warn" data-testid="fb-summary-failed"><strong>The final summary failed.</strong>{" "}
          {turns.summariesLeft ? `See the Manager tab, then try the summary again${turns.plansLeft ? " or replan" : ""}.` : `The manager already tried ${turns.summaryLimit} summaries; cancel the mission.`}</div>
      ) : null}
      {flags(m).halted === "plan" && !done ? (
        <div className="fb-banner warn" data-testid="fb-plan-failed"><strong>{turns.plansLeft ? "The manager's plan was not usable." : `The manager used all ${turns.planLimit} planning turns.`}</strong>{" "}
          {turns.plansLeft ? "See the Manager tab, then replan or add tasks by hand." : full ? "Cancel the mission." : "Add tasks by hand, or cancel the mission."}</div>
      ) : null}
      {attention.length && !done ? (
        <div className="fb-banner warn" data-testid="fb-attention">
          <strong>{plural(attention.length, "task")} need{attention.length === 1 ? "s" : ""} you:</strong>
          {attention.map((t) => (
            <button key={t.id} type="button" className="link-btn" onClick={() => pick(t.id)} data-testid="fb-attention-task">
              {t.id} ({t.status === "failed" ? "failed" : "review"})
            </button>
          ))}
        </div>
      ) : null}
      {m.result ? (
        <section className="fb-result" aria-label="Result" data-testid="fb-result"><h4>Result</h4><MarkdownView text={m.result} /></section>
      ) : null}
      {m.notes?.length ? <ul className="fb-notes small muted" data-testid="fb-notes">{m.notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}

      <Controls m={m} ctx={ctx} done={done} busy={locked} />
      <p className="fb-msg"><span className={`small ${msg?.error ? "error-text" : "muted"}`} role="status" aria-live="polite" data-testid="fb-msg">{msg?.text ?? ""}</span></p>

      <div className="fb-tabs" role="tablist" aria-label="Mission views">
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" id={`fb-tab-${t.id}`} aria-selected={tab === t.id} aria-controls={t.id === "graph" || t.id === "list" ? "fb-tabpanel-work" : "fb-tabpanel-more"}
            className="btn small" onClick={() => setTab(t.id)} data-testid={`fb-tab-${t.id}`}>
            {t.label}{t.id === "manager" ? ` (${m.manager.length})` : t.id === "history" ? ` (${m.events.length})` : t.id === "list" ? ` (${m.tasks.length})` : ""}
          </button>
        ))}
        {work && !done ? (
          <button type="button" className="btn small fb-add-btn" aria-expanded={adding} onClick={() => setAdding((v) => !v)} data-testid="fb-add-open"
            disabled={!adding && full} title={full ? `This force allows at most ${force.maxTasks} tasks per mission` : ""}>
            {adding ? "Close new task" : "+ Add task"}
          </button>
        ) : null}
      </div>
      {/* the task views stay mounted under the other tabs: a draft (new task, notes on a task) survives a look at them */}
      <div id="fb-tabpanel-work" role="tabpanel" aria-labelledby={`fb-tab-${work ? tab : "graph"}`} className="fb-panel" hidden={!work}>
          <>
            {adding && !done ? <AddTask ctx={ctx} onDone={() => setAdding(false)} /> : null}
            {!m.tasks.length ? (
              <p className="muted fb-none" data-testid="fb-no-tasks">{m.status === "planning" ? "The manager is planning the tasks…" : "No tasks yet."}</p>
            ) : (
              <div className={`fb-work${sel ? " with-detail" : ""}`}>
                {tab !== "list" ? <Graph tasks={m.tasks} selected={selected} onSelect={setSelected} ctx={ctx} />
                  : <TaskTable tasks={m.tasks} selected={selected} onSelect={setSelected} ctx={ctx} />}
                {sel ? <TaskDetail key={sel.id} task={sel} ctx={ctx} onSelect={setSelected} onClose={() => setSelected(null)}
                  draft={drafts.get(sel.id) ?? NO_DRAFT} setDraft={(d) => setDrafts((all) => new Map(all).set(sel.id, d))} /> : null}
              </div>
            )}
          </>
      </div>
      {!work ? (
        <div id="fb-tabpanel-more" role="tabpanel" aria-labelledby={`fb-tab-${tab}`} className="fb-panel">
          {tab === "manager" ? <ManagerView ctx={ctx} /> : tab === "team" ? <TeamView ctx={ctx} onSelect={pick} /> : <HistoryView m={m} />}
        </div>
      ) : null}
    </div>
  );
}

function Progress({ counts, total }: { counts: Record<TaskStatus, number>; total: number }) {
  if (!total) return null;
  const accepted = counts.accepted;
  return (
    <div className="fb-progress" data-testid="fb-progress">
      <div className="fb-bar" role="progressbar" aria-label="Tasks accepted" aria-valuemin={0} aria-valuemax={total} aria-valuenow={accepted}
        aria-valuetext={`${accepted} of ${total} tasks accepted`}>
        {TASK_ORDER.filter((s) => counts[s]).map((s) => <span key={s} data-status={s} style={{ flexGrow: counts[s] }} title={`${TASK_LABEL[s]}: ${counts[s]}`} />)}
      </div>
      <ul className="fb-legend small">
        {TASK_ORDER.filter((s) => counts[s]).map((s) => <li key={s}><span className="fb-dot" data-status={s} aria-hidden="true" />{TASK_LABEL[s]} {counts[s]}</li>)}
      </ul>
    </div>
  );
}

function Controls({ m, ctx, done, busy }: { m: Mission; ctx: Ctx; done: boolean; busy: boolean }) {
  const [note, setNote] = useState("");
  const send = async (action: "message" | "replan") => {
    if (await ctx.run(action, { action, note: note.trim() || undefined })) setNote("");
  };
  const paused = m.status === "paused";
  const label = (key: string, text: string) => (ctx.pending === key ? `${text}…` : text);
  if (done) return null;
  const summary = canSummarize(m);
  const summaryFailed = flags(m).halted === "summary";
  const turns = managerTurns(m);
  return (
    <div className="fb-controls" data-testid="fb-controls">
      <div className="as-row">
        {paused ? (
          <button type="button" className="btn small primary" disabled={busy} onClick={() => ctx.run("resume", { action: "resume" })} data-testid="fb-resume">{label("resume", "Resume")}</button>
        ) : (
          <button type="button" className="btn small" disabled={busy} onClick={() => ctx.run("pause", { action: "pause" })}
            title="Start no new attempts; running ones finish and their results are kept" data-testid="fb-pause">{label("pause", "Pause")}</button>
        )}
        {summary ? (
          <button type="button" className={`btn small${summaryFailed ? " primary" : ""}`} disabled={busy || !turns.summariesLeft} onClick={() => ctx.run("summarize", { action: "summarize" })}
            title={turns.summariesLeft ? "Every task is accepted or cancelled: ask the manager for the final summary" : `The manager already tried ${turns.summaryLimit} summaries`} data-testid="fb-summarize">{label("summarize", summaryFailed ? "Try the summary again" : "Summarize")}</button>
        ) : null}
        <button type="button" className="btn small danger" disabled={busy} data-testid="fb-cancel"
          onClick={() => ctx.run("cancel", { action: "cancel" }, { title: "Cancel this mission?", message: "Running attempts are stopped and no new ones start. Results so far are kept.", label: "Cancel mission" })}>
          {label("cancel", "Cancel mission")}
        </button>
      </div>
      <div className="fb-compose">
        <label htmlFor="fb-note" className="small">Tell the manager</label>
        <textarea id="fb-note" rows={2} maxLength={8000} value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} data-testid="fb-note"
          placeholder="A hint, a correction or a new constraint. Send it as a message, or replan the work still to do with it."
          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && note.trim() && !busy && turns.plansLeft) { e.preventDefault(); void send("message"); } }} />
        <div className="as-row">
          <button type="button" className="btn small" disabled={busy || !note.trim() || !turns.plansLeft} onClick={() => send("message")} data-testid="fb-message">{label("message", "Send message")}</button>
          <button type="button" className="btn small" disabled={busy || !turns.plansLeft} onClick={() => send("replan")}
            title="The manager reviews every task and may add, retry or cancel tasks" data-testid="fb-replan">{label("replan", note.trim() ? "Replan with this note" : "Replan")}</button>
          <span className="muted small" data-testid="fb-turns">{turns.plansLeft ? `Ctrl+Enter sends · ${turns.planLimit - turns.plans} of ${turns.planLimit} manager turns left`
            : `The manager used all ${turns.planLimit} planning and update turns: handle the tasks yourself (retry, revise, accept, cancel or add tasks).`}</span>
        </div>
      </div>
    </div>
  );
}

/* ---------- task graph and list ---------- */

function Graph({ tasks, selected, onSelect, ctx }: { tasks: Task[]; selected: string | null; onSelect: (id: string | null) => void; ctx: Ctx }) {
  const shape = useMemo(() => tasks.map((t) => `${t.id}<${t.dependsOn.join(",")}`).join(";"), [tasks]);
  const lay = useMemo(() => layout(tasks), [shape]);
  const byId = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const related = useMemo(() => {
    const r = new Set<string>();
    if (!selected) return r;
    const t = byId.get(selected);
    t?.dependsOn.forEach((d) => r.add(d));
    tasks.forEach((x) => { if (x.dependsOn.includes(selected)) r.add(x.id); });
    return r;
  }, [selected, byId, tasks]);
  const edges = tasks.flatMap((t) => t.dependsOn.filter((d) => lay.pos[d] && lay.pos[t.id]).map((d) => ({ from: d, to: t.id })));
  const box = useRef<HTMLDivElement>(null);
  const move = (id: string, e: React.KeyboardEvent) => {
    const p = lay.pos[id];
    const dirs: Record<string, [number, number]> = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] };
    const d = dirs[e.key];
    if (!p || !d) return;
    e.preventDefault();
    const cands = lay.order.filter((o) => o !== id).map((o) => ({ o, q: lay.pos[o] }))
      .filter(({ q }) => (d[0] ? Math.sign(q.x - p.x) === d[0] : q.x === p.x && Math.sign(q.y - p.y) === d[1]));
    cands.sort((a, b) => Math.hypot(a.q.x - p.x, a.q.y - p.y) - Math.hypot(b.q.x - p.x, b.q.y - p.y));
    const next = cands[0]?.o;
    if (next) box.current?.querySelector<HTMLElement>(`[data-task="${CSS.escape(next)}"]`)?.focus();
  };
  return (
    <div className="fb-graph" ref={box} data-testid="fb-graph" aria-label="Task graph: arrows follow dependencies; arrow keys move between tasks">
      <div className="fb-graph-canvas" style={{ inlineSize: lay.canvasW, blockSize: lay.canvasH }}>
        <svg style={{ inlineSize: lay.canvasW, blockSize: lay.canvasH }} aria-hidden="true" className="fb-edges">
          <defs>
            <marker id="fb-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" /></marker>
          </defs>
          {edges.map(({ from, to }) => {
            const hot = selected !== null && (from === selected || to === selected);
            const met = byId.get(from)?.status === "accepted";
            return <path key={`${from}>${to}`} d={edgePath(lay, from, to)} markerEnd="url(#fb-arrow)"
              className={`fb-edge${met ? " met" : ""}${hot ? " hot" : ""}`} />;
          })}
        </svg>
        {lay.order.map((id) => {
          const t = byId.get(id)!;
          const p = lay.pos[id];
          const last = t.attempts[t.attempts.length - 1];
          const who = last && TASK_ACTIVE.has(t.status) ? ctx.workerName(last.worker) : t.worker ? ctx.workerName(t.worker) : poolName(ctx, t.pool);
          return (
            <button key={id} type="button" className={`fb-node${id === selected ? " selected" : ""}${related.has(id) ? " related" : ""}`}
              style={{ left: p.x, top: p.y, inlineSize: CARD_W, blockSize: CARD_H }} data-status={t.status} data-task={id} data-testid="fb-node"
              aria-pressed={id === selected} aria-label={`${id}: ${t.title}. ${TASK_LABEL[t.status]}. ${t.dependsOn.length ? `Depends on ${t.dependsOn.join(", ")}.` : ""}`}
              onClick={() => onSelect(id === selected ? null : id)} onKeyDown={(e) => move(id, e)}>
              <span className="fb-node-top"><span className="fb-dot" data-status={t.status} aria-hidden="true" /><code>{t.id}</code><span className="fb-node-state">{TASK_LABEL[t.status]}</span></span>
              <span className="fb-node-title">{t.title}</span>
              <span className="fb-node-foot muted">{who}{t.attempts.length > 1 ? ` · ${t.attempts.length} attempts` : ""}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

const poolName = (ctx: Ctx, id: string) => ctx.mission.snapshot.force.pools.find((p) => p.id === id)?.name ?? id;

function TaskTable({ tasks, selected, onSelect, ctx }: { tasks: Task[]; selected: string | null; onSelect: (id: string | null) => void; ctx: Ctx }) {
  const [status, setStatus] = useState<"" | TaskStatus>("");
  const order = useMemo(() => layout(tasks).order, [tasks]);
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const rows = order.map((id) => byId.get(id)!).filter((t) => !status || t.status === status);
  return (
    <div className="fb-table-box" data-testid="fb-table">
      <label className="small">Status{" "}
        <select value={status} onChange={(e) => setStatus(e.target.value as TaskStatus | "")} data-testid="fb-table-filter">
          <option value="">All</option>
          {TASK_ORDER.map((s) => <option key={s} value={s}>{TASK_LABEL[s]}</option>)}
        </select>
      </label>
      <table className="fb-table">
        <thead><tr><th scope="col">Task</th><th scope="col">Status</th><th scope="col">Pool / worker</th><th scope="col">Depends on</th><th scope="col">Attempts</th></tr></thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id} className={t.id === selected ? "selected" : ""} data-testid="fb-row" data-task={t.id}>
              <td><button type="button" className="link-btn" aria-pressed={t.id === selected} onClick={() => onSelect(t.id === selected ? null : t.id)}>
                <code>{t.id}</code> {t.title.length > 90 ? `${t.title.slice(0, 89)}…` : t.title}</button></td>
              <td><TaskChip status={t.status} /></td>
              <td className="small">{poolName(ctx, t.pool)}{t.worker ? ` · ${ctx.workerName(t.worker)}` : ""}{t.target ? ` · in ${t.target}` : ""}</td>
              <td className="small">{t.dependsOn.join(", ") || "—"}</td>
              <td className="small">{t.attempts.length}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length ? <p className="muted small">No task has this status.</p> : null}
    </div>
  );
}

/* ---------- one task ---------- */

function WorkerSelect({ ctx, pool, value, onChange, test, only, disabled }: { ctx: Ctx; pool: string; value: string; onChange: (v: string) => void; test: string; only?: boolean; disabled?: boolean }) {
  const mine = ctx.slots.filter((s) => s.pool.id === pool);
  // a task cannot move between pools when either has Git targets (its checkout is the pool's)
  const pinned = !!ctx.mission.snapshot.force.pools.find((p) => p.id === pool)?.targets?.length;
  const others = only || pinned ? [] : ctx.slots.filter((s) => s.pool.id !== pool && !s.pool.targets?.length);
  const opt = (s: Slot) => <option key={s.id} value={s.id}>{`${s.pool.name} #${s.index} · ${ctx.templateName(s.template)}`}</option>;
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} data-testid={test} aria-label="Worker" disabled={disabled}>
      <option value="">Any free worker of {poolName(ctx, pool)}</option>
      {mine.length ? <optgroup label={poolName(ctx, pool)}>{mine.map(opt)}</optgroup> : null}
      {others.length ? <optgroup label="Another pool (moves the task there)">{others.map(opt)}</optgroup> : null}
    </select>
  );
}

/** A note and worker choice about one task, written while `attempt` was its latest attempt. */
export interface Draft { note: string; worker: string; attempt?: string }
export const NO_DRAFT: Draft = { note: "", worker: "" };
/** A draft written about an earlier attempt than the latest: it is never sent for the new one unchanged. */
export const staleDraft = (d: Draft, latest: string | undefined) => !!(d.note.trim() || d.worker) && d.attempt !== latest;

/** What the user may do with a task now (the scheduler's rules: force_schedule.py). */
export function taskActions(m: Mission, t: Task) {
  const exhausted = t.attempts.length >= m.snapshot.force.maxAttempts;
  const used = m.tasks.filter((d) => d.dependsOn.includes(t.id) && d.attempts.length).map((d) => d.id);
  return {
    exhausted, used,
    accept: t.status === "submitted",
    retry: (t.status === "failed" || t.status === "cancelled") && !exhausted,
    revise: (t.status === "submitted" || t.status === "failed" || (t.status === "accepted" && !used.length)) && !exhausted,
    cancel: t.status !== "accepted" && t.status !== "cancelled",
  };
}

/** The fact shown for a task that used all its attempts. */
export function exhaustedHint(m: Pick<Mission, "snapshot">): string {
  const max = m.snapshot.force.maxAttempts;
  return `This task used all ${max} attempt${max === 1 ? "" : "s"}; it cannot be retried or revised.`;
}

function TaskDetail({ task: t, ctx, onSelect, onClose, draft, setDraft }: {
  task: Task; ctx: Ctx; onSelect: (id: string) => void; onClose: () => void; draft: Draft; setDraft: (d: Draft) => void;
}) {
  const { note, worker } = draft;
  const m = ctx.mission;
  const dependents = m.tasks.filter((x) => x.dependsOn.includes(t.id));
  const deps = t.dependsOn.map((id) => m.tasks.find((x) => x.id === id)).filter((x): x is Task => !!x);
  const review = m.snapshot.force.review;
  const k = (a: string) => `${a}:${t.id}`;
  const label = (a: string, text: string) => (ctx.pending === k(a) ? `${text}…` : text);
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { ref.current?.scrollIntoView?.({ block: "nearest" }); }, []);
  const attempts = [...t.attempts].reverse();
  /** the attempt shown as the latest: accept / revise apply to it only (the scheduler refuses a stale one) */
  const latestId = t.attempts[t.attempts.length - 1]?.id;
  const can = taskActions(m, t);
  const stale = staleDraft(draft, latestId);
  const edit = (d: Partial<Draft>) => setDraft({ ...draft, ...d, attempt: latestId });
  const staleNumber = t.attempts.findIndex((a) => a.id === draft.attempt) + 1;
  const run = async (a: string, body: Action, confirm?: Parameters<Ctx["run"]>[2]) => {
    if (await ctx.run(k(a), body, confirm)) setDraft(NO_DRAFT);
  };
  return (
    <aside ref={ref} className="fb-task" aria-label={`Task ${t.id}`} data-testid="fb-task" data-task={t.id} data-status={t.status}>
      <div className="fb-task-head">
        <TaskChip status={t.status} />
        <code>{t.id}</code>
        <span className="muted small">{t.attempts.length} of {m.snapshot.force.maxAttempts} attempts</span>
        <button type="button" className="btn small fb-close" onClick={onClose} aria-label="Close task details" data-testid="fb-task-close">×</button>
      </div>
      <p className="fb-task-title">{t.title}</p>
      <dl className="fb-facts small">
        <dt>Pool</dt><dd>{poolName(ctx, t.pool)}</dd>
        <dt>Worker</dt><dd>{t.worker ? ctx.workerName(t.worker) : "any free worker"}</dd>
        {t.target ? <><dt>Git target</dt><dd data-testid="fb-task-target"><TargetFacts pool={m.snapshot.force.pools.find((p) => p.id === t.pool)} id={t.target} /></dd></> : null}
        {deps.length ? <><dt>Depends on</dt><dd className="fb-links">{deps.map((d) => <button key={d.id} type="button" className="link-btn" onClick={() => onSelect(d.id)}><span className="fb-dot" data-status={d.status} aria-hidden="true" />{d.id}</button>)}</dd></> : null}
        {dependents.length ? <><dt>Needed by</dt><dd className="fb-links">{dependents.map((d) => <button key={d.id} type="button" className="link-btn" onClick={() => onSelect(d.id)}><span className="fb-dot" data-status={d.status} aria-hidden="true" />{d.id}</button>)}</dd></> : null}
      </dl>
      {t.criteria ? <section><h5>Acceptance criteria</h5><p className="fb-pre small">{t.criteria}</p></section> : null}
      {t.feedback ? <section><h5>Feedback</h5><p className="fb-pre small" data-testid="fb-feedback">{t.feedback}</p></section> : null}
      {t.status === "blocked" && deps.some((d) => d.status === "failed" || d.status === "cancelled") ? (
        <p className="small fb-hint" data-testid="fb-blocked">It cannot start: {deps.filter((d) => d.status === "failed" || d.status === "cancelled").map((d) => `${d.id} ${d.status}`).join(", ")}.</p>
      ) : null}
      {t.status === "waiting" ? <p className="small fb-hint">The attempt is waiting for an answer: open its run to reply.</p> : null}
      {can.exhausted && !MISSION_DONE.has(m.status) && (t.status === "failed" || t.status === "cancelled" || t.status === "submitted") ? (
        <p className="small fb-hint" data-testid="fb-exhausted">{exhaustedHint(m)}</p>
      ) : null}
      {t.status === "accepted" && can.used.length ? (
        <p className="small muted" data-testid="fb-used">Already used by {can.used.join(", ")}, so it can no longer be revised.</p>
      ) : null}

      {!MISSION_DONE.has(m.status) && (can.accept || can.retry || can.revise || can.cancel) ? (
        <div className="fb-task-actions" data-testid="fb-task-actions">
          {stale ? (
            <div className="fb-banner warn" role="alert" data-testid="fb-stale-draft">
              <span>A new attempt arrived after you wrote this{staleNumber ? ` about attempt #${staleNumber}` : ""}{draft.worker ? ` (worker: ${ctx.workerName(draft.worker)})` : ""}. Read the latest attempt below, then use your draft for it or discard it.</span>
              <span className="as-row">
                <button type="button" className="btn small" onClick={() => edit({})} data-testid="fb-stale-keep">Use for the latest attempt</button>
                <button type="button" className="btn small" onClick={() => setDraft(NO_DRAFT)} data-testid="fb-stale-discard">Discard draft</button>
              </span>
            </div>
          ) : null}
          {can.accept ? (
            <div className="as-row">
              <button type="button" className="btn small primary" disabled={ctx.locked || stale} onClick={() => run("accept", { action: "accept", task: t.id, note: note.trim() || undefined, expectedAttempt: latestId })} data-testid="fb-accept">{label("accept", "Accept")}</button>
              {review ? <span className="muted small">This force needs your acceptance of each submission.</span> : null}
            </div>
          ) : null}
          {can.revise || can.retry ? (
            <>
              <label htmlFor={`fb-tnote-${t.id}`} className="small">{can.retry ? "Note for the next attempt (required to ask for a revision)" : "What should change"}</label>
              <textarea id={`fb-tnote-${t.id}`} rows={3} maxLength={LIMITS.criteria} value={note} onChange={(e) => edit({ note: e.target.value })} disabled={ctx.locked} readOnly={stale} data-testid="fb-task-note" />
              <div className="as-row">
                <WorkerSelect ctx={ctx} pool={t.pool} value={worker} onChange={(w) => edit({ worker: w })} test="fb-task-worker" disabled={stale} />
                {t.target ? <span className="small muted" data-testid="fb-task-pinned">It stays in this pool: it works in one of the pool's Git targets.</span> : null}
                {can.retry ? (
                  <button type="button" className="btn small primary" disabled={ctx.locked || stale}
                    onClick={() => run("retry", { action: "retry", task: t.id, note: note.trim() || undefined, worker, expectedAttempt: latestId ?? null })} data-testid="fb-retry">{label("retry", worker ? "Retry on this worker" : "Retry")}</button>
                ) : null}
                {can.revise ? (
                  <button type="button" className="btn small" disabled={ctx.locked || stale || !note.trim()} title={note.trim() ? "The note is kept with the attempt it is about" : "Say what should change"}
                    onClick={() => run("revise", { action: "revise", task: t.id, note: note.trim(), worker, expectedAttempt: latestId })} data-testid="fb-revise">{label("revise", "Ask for a revision")}</button>
                ) : null}
              </div>
            </>
          ) : null}
          {can.cancel ? (
            <div className="as-row">
              <button type="button" className="btn small danger" disabled={ctx.locked} data-testid="fb-cancel-task"
                onClick={() => run("cancelTask", { action: "cancelTask", task: t.id, expectedAttempt: latestId ?? null },
                  { title: `Cancel task ${t.id}?`, message: dependents.length ? `Tasks that need it (${dependents.map((d) => d.id).join(", ")}) cannot start while it is cancelled.` : t.status === "failed" ? "It is no longer counted as a failure; the mission can go on or be summarized." : "Its running attempt is stopped.", label: "Cancel task" })}>
                {label("cancelTask", "Cancel task")}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <section>
        <h5>Attempts ({t.attempts.length})</h5>
        {attempts.length ? <ol className="fb-attempts" reversed>{attempts.map((a, i) => <AttemptView key={a.id} a={a} ctx={ctx} open={i === 0} number={attempts.length - i} />)}</ol>
          : <p className="muted small">{t.status === "blocked" ? "Waiting for the tasks it depends on." : "Not started yet."}</p>}
      </section>
    </aside>
  );
}

function AttemptView({ a, ctx, open, number, manager }: { a: Attempt; ctx: Ctx; open: boolean; number: number; manager?: boolean }) {
  const active = ATTEMPT_ACTIVE.has(a.status);
  return (
    <li className="fb-attempt" data-testid="fb-attempt" data-status={a.status} data-id={a.id}>
      <div className="fb-attempt-head">
        <strong>{manager && a.phase ? PHASE_LABEL[a.phase] : `#${number}`}</strong>
        <AttemptChip status={a.status} />
        <span className="small">{manager ? ctx.templateName(a.template) : `${ctx.workerName(a.worker)} · ${ctx.templateName(a.template)}`}</span>
        <span className="muted small" title={at(a.started)}>{at(a.started)} · {active ? `${duration(a.started, undefined)} so far` : duration(a.started, a.ended)}</span>
        {a.run ? <button type="button" className="btn small fb-run" onClick={() => ctx.openRun(a.run!)} data-testid="fb-open-run">Open run</button>
          : active ? <span className="muted small">starting…</span> : null}
      </div>
      {a.workspace ? <p className="small fb-ws">Workspace <code data-testid="fb-workspace">{a.workspace}</code></p> : null}
      {a.feedback ? <p className="small fb-pre"><span className="muted">Asked for: </span>{a.feedback}</p> : null}
      {a.revisionNote ? <p className="small fb-pre" data-testid="fb-revision-note"><span className="muted">Revision requested: </span>{a.revisionNote}</p> : null}
      {a.error ? <p className="error-text" data-testid="fb-attempt-error">{a.error}</p> : null}
      {a.output ? (
        <details className="fb-output" open={open}>
          <summary className="small">Output</summary>
          {manager && a.phase !== "summary" ? <pre className="fb-code">{pretty(a.output)}</pre> : <MarkdownView text={a.output} className="small" />}
        </details>
      ) : null}
      {a.prompt ? <details className="fb-prompt"><summary className="small muted">Prompt</summary><pre className="fb-code">{a.prompt}</pre></details> : null}
    </li>
  );
}
const pretty = (s: string) => { try { return JSON.stringify(JSON.parse(s), null, 2); } catch { return s; } };

/** A task's Git target as the mission froze it: the checkout, the revision asked for and the commit it resolved to. */
function TargetFacts({ pool, id }: { pool: Pool | undefined; id: string }) {
  const t = pool?.targets?.find((x) => x.id === id);
  if (!t) return <><code>{id}</code> <span className="muted">(not a target of the pool)</span></>;
  return (
    <>
      <code>{t.id}</code> · <code title={t.repo}>{t.repo}</code> @ {t.revision || "HEAD"}
      {t.commit ? <> · <code title={t.commit} data-testid="fb-task-target-commit">{t.commit.slice(0, 12)}</code></> : null}
    </>
  );
}

/* ---------- add a task ---------- */

export function specProblems(spec: Spec, m: Pick<Mission, "tasks" | "snapshot">): string[] {
  const p: string[] = [];
  const existing = m.tasks.map((t) => t.id);
  const max = m.snapshot.force.maxTasks;
  if (existing.length >= max) p.push(`A mission of this force has at most ${max} tasks.`);
  if (!ID_RULE.test(spec.id)) p.push("The id is 1–64 letters, digits, dashes or underscores.");
  else if (existing.includes(spec.id)) p.push(`A task "${spec.id}" exists already.`);
  if (!spec.title.trim()) p.push("Say what the task is.");
  if (spec.title.length > LIMITS.title) p.push("The task is longer than 4000 characters.");
  if (spec.criteria.length > LIMITS.criteria) p.push("The criteria are longer than 4000 characters.");
  if (!spec.pool) p.push("Choose a pool.");
  else if (spec.worker && !spec.worker.startsWith(`${spec.pool}:`)) p.push("The worker must belong to the task's pool.");
  if (spec.pool) {
    const ti = targetIssue(m.snapshot.force.pools.find((x) => x.id === spec.pool), spec.target);
    if (ti) p.push(ti);
  }
  const cancelled = spec.dependsOn.filter((d) => m.tasks.find((t) => t.id === d)?.status === "cancelled");
  if (cancelled.length) p.push(`It cannot start after a cancelled task (${cancelled.join(", ")}).`);
  return p;
}
const nextId = (ids: string[]) => { let n = ids.length + 1; while (ids.includes(`t${n}`)) n += 1; return `t${n}`; };

function AddTask({ ctx, onDone }: { ctx: Ctx; onDone: () => void }) {
  const m = ctx.mission;
  const ids = m.tasks.map((t) => t.id);
  const pools = m.snapshot.force.pools;
  const [spec, setSpec] = useState<Spec>(() => {
    const target = autoTarget(pools[0]);
    return { id: nextId(ids), title: "", pool: pools[0]?.id ?? "", dependsOn: [], criteria: "", ...(target ? { target } : {}) };
  });
  const [tried, setTried] = useState(false);
  const set = (p: Partial<Spec>) => setSpec((s) => ({ ...s, ...p }));
  const problems = specProblems(spec, m);
  const addPool = pools.find((p) => p.id === spec.pool);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (problems.length) return;
    const body = cleanSpec({ ...spec, criteria: spec.criteria.trim() });
    if (await ctx.run("add", { action: "add", tasks: [body] })) onDone();
  };
  if (!pools.length) return <p className="muted small">This force has no worker pools, so no task can be added.</p>;
  return (
    <form className="fb-add" onSubmit={submit} data-testid="fb-add" aria-label="New task">
      <div className="fb-add-grid">
        <label className="small">Id<input value={spec.id} onChange={(e) => set({ id: e.target.value })} maxLength={64} data-testid="fb-add-id" /></label>
        <label className="small">Pool
          <select value={spec.pool} onChange={(e) => set({ pool: e.target.value, worker: undefined, target: autoTarget(pools.find((p) => p.id === e.target.value)) })} data-testid="fb-add-pool">
            {pools.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className="small">Worker<WorkerSelect ctx={ctx} pool={spec.pool} value={spec.worker ?? ""} onChange={(v) => set({ worker: v || undefined })} test="fb-add-worker" only /></label>
        {addPool?.targets?.length ? <label className="small">Git target<TargetSelect pool={addPool} value={spec.target} onChange={(v) => set({ target: v })} test="fb-add-target" /></label> : null}
      </div>
      <label className="small">Task<textarea rows={3} maxLength={4000} value={spec.title} onChange={(e) => set({ title: e.target.value })} placeholder="What the worker should do" data-testid="fb-add-title" /></label>
      <label className="small">Acceptance criteria<textarea rows={2} maxLength={4000} value={spec.criteria} onChange={(e) => set({ criteria: e.target.value })} placeholder="How a submission is judged (optional)" data-testid="fb-add-criteria" /></label>
      {m.tasks.length ? (
        <fieldset className="fb-add-deps">
          <legend className="small">Starts after</legend>
          {m.tasks.map((t) => (
            <label key={t.id} className="small" title={t.title}>
              <input type="checkbox" checked={spec.dependsOn.includes(t.id)} data-testid="fb-add-dep" value={t.id} disabled={t.status === "cancelled" && !spec.dependsOn.includes(t.id)}
                onChange={(e) => set({ dependsOn: e.target.checked ? [...spec.dependsOn, t.id] : spec.dependsOn.filter((d) => d !== t.id) })} />
              <code>{t.id}</code> <span className="muted">{TASK_LABEL[t.status]}</span>
            </label>
          ))}
        </fieldset>
      ) : null}
      {tried && problems.length ? <ul className="error-text small" role="alert" data-testid="fb-add-problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul> : null}
      <div className="as-row">
        <button type="submit" className="btn small primary" disabled={ctx.locked} data-testid="fb-add-submit">{ctx.pending === "add" ? "Adding…" : "Add task"}</button>
        <button type="button" className="btn small" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

/* ---------- manager, team, history ---------- */

function ManagerView({ ctx }: { ctx: Ctx }) {
  const m = ctx.mission;
  const caps = managerTurns(m);
  const turns = [...m.manager].reverse();
  return (
    <section className="fb-manager" data-testid="fb-manager">
      <p className="small muted">
        Manager: {ctx.templateName(m.snapshot.force.manager)} · {plural(m.manager.length, "turn")}
        {" "}· planning and updates {caps.plans} of {caps.planLimit} · summaries {caps.summaries} of {caps.summaryLimit}
        {flags(m).needsUpdate ? " · an update is queued" : ""}
      </p>
      {turns.length ? <ol className="fb-attempts" reversed>{turns.map((a, i) => <AttemptView key={a.id} a={a} ctx={ctx} open={i === 0} number={turns.length - i} manager />)}</ol>
        : <p className="muted small">The manager has not run yet{m.tasks.length ? ": this mission started from a hand-written plan" : ""}.</p>}
    </section>
  );
}

function TeamView({ ctx, onSelect }: { ctx: Ctx; onSelect: (task: string) => void }) {
  const m = ctx.mission;
  const force = m.snapshot.force;
  const work = useMemo(() => {
    const w = new Map<string, { active?: { task: Task; a: Attempt }; done: number; failed: number }>();
    for (const task of m.tasks) for (const a of task.attempts) {
      const e = w.get(a.worker) ?? { done: 0, failed: 0 };
      if (ATTEMPT_ACTIVE.has(a.status) && task.attempts[task.attempts.length - 1] === a) e.active = { task, a };
      else if (a.status === "completed") e.done += 1;
      else if (a.status === "failed") e.failed += 1;
      w.set(a.worker, e);
    }
    return w;
  }, [m.tasks]);
  const children = (parent: string | undefined) => force.pools.filter((p) => (p.reportsTo || undefined) === parent && (parent === undefined || p.id !== parent));
  const known = new Set(force.pools.map((p) => p.id));
  const roots = force.pools.filter((p) => !p.reportsTo || !known.has(p.reportsTo));
  const managerActive = m.manager.find((a) => ATTEMPT_ACTIVE.has(a.status));
  const running = [...work.values()].filter((w) => w.active).length;
  const resources = (slot?: Slot) => {
    const template = ctx.templates.get(slot?.template ?? force.manager);
    if (!template) return null;
    const items = effectiveResources(m.snapshot.roleResources ?? {}, template, slot?.pool, slot?.index);
    if (!items.length) return null;
    return <details className="fb-resources small" data-testid="fb-resources" data-worker={slot?.id ?? "manager"}>
      <summary>Resources at launch ({items.length})</summary>
      <ul>{items.map((r) => <li key={r.id}>
        <strong>{r.name}</strong> · {r.kind === "docs" ? documentationLabel : r.kind === "knowledge" ? "Knowledge base" : r.kind}
        {r.machine ? <div>Run on machine: <code>{r.machine}</code></div>
          : r.source ? <div>Include file: <code>{r.path}</code> from Source <code>{r.source}</code></div>
          : <span className="muted"> · Reference only</span>}
        {r.description && <div>{r.description}</div>}
        {r.reference && <div className="muted">{r.reference}</div>}
      </li>)}</ul>
    </details>;
  };
  const poolNode = (pool: Pool, depth: number) => (
    <li key={pool.id} className="fb-pool" data-testid="fb-pool" data-pool={pool.id}>
      <div className="fb-pool-head">
        <strong>{pool.name}</strong>
        <span className="muted small">{ctx.templateName(pool.template)} · {pool.min}–{pool.max} workers · {pool.concurrency} at once</span>
      </div>
      <ul className="fb-slots">
        {ctx.slots.filter((s) => s.pool.id === pool.id).map((s) => {
          const w = work.get(s.id);
          const busy = w?.active;
          const text = `${s.pool.name} #${s.index}${s.template !== pool.template ? ` · ${ctx.templateName(s.template)}` : ""}`;
          return (
            <li key={s.id}>
              {busy ? (
                <button type="button" className="fb-slot busy" data-status={busy.a.status} onClick={() => onSelect(busy.task.id)} data-testid="fb-slot" data-worker={s.id}
                  title={busy.task.title}>
                  <span className="fb-dot" data-status={busy.task.status} aria-hidden="true" />{text}<span className="muted"> — {busy.a.status === "waiting" ? "waiting on" : "working on"} {busy.task.id}</span>
                </button>
              ) : (
                <span className="fb-slot" data-testid="fb-slot" data-worker={s.id}>
                  <span className="fb-dot idle" aria-hidden="true" />{text}<span className="muted"> — {s.index <= pool.min ? "idle" : "on demand"}{w ? ` · ${w.done} done${w.failed ? `, ${w.failed} failed` : ""}` : " · not used yet"}</span>
                </span>
              )}
              {resources(s)}
            </li>
          );
        })}
      </ul>
      {depth < LIMITS.depth && children(pool.id).length ? <ul className="fb-org">{children(pool.id).map((c) => poolNode(c, depth + 1))}</ul> : null}
    </li>
  );
  return (
    <section className="fb-team" data-testid="fb-team">
      <p className="small muted">
        {plural(running, "worker")} busy of at most {force.concurrency} at once · budget {force.budget} steps per run · up to {force.maxTasks} tasks, {force.maxAttempts} attempts each
        {force.review ? " · you accept each submission" : ""}{force.failFast ? " · stops at the first failure" : ""}
      </p>
      <ul className="fb-org root">
        <li className="fb-pool manager" data-testid="fb-pool-manager">
          <div className="fb-pool-head">
            <strong>Manager</strong>
            <span className="muted small">{ctx.templateName(force.manager)}{managerActive ? ` — ${managerActive.phase ? PHASE_LABEL[managerActive.phase].toLowerCase() : "working"}` : " — idle"}</span>
          </div>
          {resources()}
          {roots.length ? <ul className="fb-org">{roots.map((p) => poolNode(p, 1))}</ul> : <p className="muted small">No worker pools.</p>}
        </li>
      </ul>
    </section>
  );
}

function HistoryView({ m }: { m: Mission }) {
  const [query, setQuery] = useState("");
  const [newest, setNewest] = useState(true);
  const events = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = m.events.filter((e) => !q || e.message.toLowerCase().includes(q));
    return newest ? [...list].reverse() : list;
  }, [m.events, query, newest]);
  return (
    <section className="fb-history" data-testid="fb-history">
      <div className="as-row">
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter the history…" aria-label="Filter the history" data-testid="fb-history-filter" />
        <button type="button" className="btn small" onClick={() => setNewest((v) => !v)} data-testid="fb-history-order">{newest ? "Newest first" : "Oldest first"}</button>
        <span className="muted small">{events.length} of {m.events.length}</span>
      </div>
      {events.length ? (
        <ol className="fb-events">
          {events.map((e, i) => <li key={`${e.at}-${i}`} data-testid="fb-event"><time className="muted small" dateTime={new Date(e.at * 1000).toISOString()}>{at(e.at)}</time><span>{e.message}</span></li>)}
        </ol>
      ) : <p className="muted small">{m.events.length ? "Nothing matches." : "Nothing has happened yet."}</p>}
    </section>
  );
}
