/* The Task Forces designer: the project's engineer library (templates: a Studio role and a frozen workflow, with
   instructions and a workspace), its task forces (a manager and a hierarchy of pools whose slots can be overridden
   with other engineers, and optionally a team workflow of stages: ForceFlow) and the launch of a mission (the manager
   plans, a hand-written task graph, or one task per stage of a team workflow). Edits stay a
   local draft until Save; a newer saved catalog replaces the draft only while it has no edits of its own. */
import { useEffect, useMemo, useRef, useState } from "react";
import { autoTarget, choiceLabel, cleanSpec, ID_RULE as ID_RE, LIMITS, orchestrationOf, setForceDirty, targetIssue, type Catalog, type Choice, type Force, type ForceProps, type Orchestration, type Pool, type PoolTarget, type Spec, type Stage, type Template } from "./forceApi";
import { Status, type Msg } from "./common";
import { confirmAction } from "../Confirm";
import "./ForceDesigner.css";
import { useMachines } from "./StudioMachine";
import { cleanFlow, FlowEditor, FlowGraph, flowExplain, pinned, seedStages, stageIssues, stagePlan, stagePlanIssues } from "./ForceFlow";
import { ResourceEditor, effectiveIssues, effectiveResources, normalizeOverride, normalizeRoleResources, resourceIssues, takenResourceIds, type RoleResources, type ResourceOverride } from "./ForceResources";

export interface Issue { path: string; message: string }
export interface Draft { templates: Template[]; forces: Force[]; roleResources?: RoleResources }
const taken = (d: Draft) => takenResourceIds(d.roleResources ?? {}, d.templates, d.forces.flatMap(f => f.pools));

const rand = () => Math.random().toString(36).slice(2, 8);
/** A fresh id `${prefix}-xxxxxx` not in `taken`. */
function freshId(prefix: string, taken: Iterable<string>): string {
  const t = new Set(taken);
  for (;;) { const id = `${prefix}-${rand()}`; if (!t.has(id)) return id; }
}
/** A readable id from a name (`Backend engineers` → `backend-engineers`), unique in `taken`. */
export function slug(name: string, taken: Iterable<string>, fallback = "pool"): string {
  const t = new Set(taken);
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || fallback;
  if (!t.has(base)) return base;
  for (let n = 2; ; n++) if (!t.has(`${base}-${n}`)) return `${base}-${n}`;
}
export const slotIds = (p: Pool): string[] => Array.from({ length: Math.max(0, Math.min(p.max, LIMITS.slots)) }, (_, i) => `${p.id}:${i + 1}`);

/** Each pool's depth below the manager (1: reports to the manager); null when its chain breaks or loops. */
export function poolDepths(pools: Pool[]): Record<string, number | null> {
  const by = new Map(pools.map((p) => [p.id, p]));
  const out: Record<string, number | null> = {};
  for (const p of pools) {
    let d = 1, cur: Pool | undefined = p;
    const seen = new Set<string>();
    while (cur?.reportsTo) {
      if (seen.has(cur.id)) { d = -1; break; }
      seen.add(cur.id);
      cur = by.get(cur.reportsTo);
      if (!cur) { d = -1; break; }
      d++;
    }
    out[p.id] = d < 0 ? null : d;
  }
  return out;
}
/** The pools below `id` (all levels). */
export function descendants(pools: Pool[], id: string): Set<string> {
  const out = new Set<string>();
  let grew = true;
  while (grew) {
    grew = false;
    for (const p of pools) if (p.reportsTo && (p.reportsTo === id || out.has(p.reportsTo)) && !out.has(p.id)) { out.add(p.id); grew = true; }
  }
  return out;
}
const subtreeHeight = (pools: Pool[], id: string): number => {
  const kids = pools.filter((p) => p.reportsTo === id);
  return 1 + (kids.length ? Math.max(...kids.map((k) => subtreeHeight(pools, k.id))) : 0);
};

export const MAX_TEMPLATES = 200, MAX_FORCES = 100;
/** A Git branch, tag or SHA as typed for a target (the server resolves it): no leading '-', no '..', no '.lock' end. */
const REVISION_RE = /^(?!-)(?!.*\.\.)(?!.*\.lock$)[A-Za-z0-9_./@{}~^+-]{1,256}$/;
/** A pool's targets as saved: trimmed, no empty revision, no frozen commit (missions only). */
const cleanTargets = (l: PoolTarget[] | undefined): PoolTarget[] => (l ?? []).map(({ id, repo, revision }) =>
  ({ id: id.trim(), repo: repo.trim(), ...(revision?.trim() ? { revision: revision.trim() } : {}) }));
/** A pool's copy that shares no nested list with it (overrides, targets). */
const copyPool = (p: Pool): Pool => ({ ...p, overrides: { ...(p.overrides ?? {}) }, ...(p.targets ? { targets: cleanTargets(p.targets) } : {}) });
const intIn = (v: number, lo: number, hi: number) => Number.isInteger(v) && v >= lo && v <= hi;
const nameIssue = (n: string) => (!n.trim() ? "Give it a name." : n.trim().length > LIMITS.name ? `At most ${LIMITS.name} characters.` : null);

/** Everything Save would be refused for, by path (`templates.<id>.name`, `forces.<id>.pools.<pool>.max`). */
export function validateDraft(d: Draft, c: Pick<Catalog, "roles" | "workflows" | "sources">): Issue[] {
  const out: Issue[] = [];
  for (const [rev, list] of Object.entries(d.roleResources ?? {})) {
    const path = `roleResources.${rev}`;
    out.push(...resourceIssues(list, path, c.sources), ...effectiveIssues(list, path, undefined));
  }
  const add = (path: string, message: string) => out.push({ path, message });
  if (d.templates.length > MAX_TEMPLATES) add("templates", `At most ${MAX_TEMPLATES} worker templates (now ${d.templates.length}).`);
  if (d.forces.length > MAX_FORCES) add("forces", `At most ${MAX_FORCES} task forces (now ${d.forces.length}).`);
  const tids = new Set<string>();
  for (const t of d.templates) {
    const p = `templates.${t.id}`;
    out.push(...resourceIssues(t.resources?.add ?? [], `${p}.resources`, c.sources),
      ...effectiveIssues(effectiveResources(d.roleResources ?? {}, t), `${p}.resources`, t.workspace));
    if (!ID_RE.test(t.id)) add(`${p}.id`, "The id may use letters, digits, - and _ (1–64).");
    if (tids.has(t.id)) add(`${p}.id`, "Another worker template has this id.");
    tids.add(t.id);
    const n = nameIssue(t.name); if (n) add(`${p}.name`, n);
    if (!t.role) add(`${p}.role`, "Choose a role.");
    else if (!c.roles.some((r) => r.revision === t.role)) add(`${p}.role`, "This role revision is not in the project any more.");
    if (!t.workflow) add(`${p}.workflow`, "Choose a workflow.");
    else if (!c.workflows.some((w) => w.revision === t.workflow)) add(`${p}.workflow`, "This workflow revision is not in the project (or does not take a task text).");
    if (t.instructions.length > LIMITS.instructions) add(`${p}.instructions`, `At most ${LIMITS.instructions} characters.`);
    if (t.workspace === "worktree" && !(t.repo ?? "").startsWith("/")) add(`${p}.repo`, "A worktree needs the absolute path of a local Git checkout.");
  }
  const fids = new Set<string>();
  for (const f of d.forces) {
    const p = `forces.${f.id}`;
    if (!ID_RE.test(f.id) || fids.has(f.id)) add(`${p}.id`, "The id is not valid or is used twice.");
    fids.add(f.id);
    const n = nameIssue(f.name); if (n) add(`${p}.name`, n);
    if (!tids.has(f.manager)) add(`${p}.manager`, "Choose the manager's template.");
    else if (d.templates.find((t) => t.id === f.manager)?.workspace !== "scratch") add(`${p}.manager`, "The manager works in a scratch folder: choose a template whose workspace is Scratch.");
    if (!intIn(f.concurrency, 1, LIMITS.concurrency)) add(`${p}.concurrency`, `A whole number 1–${LIMITS.concurrency}.`);
    if (!intIn(f.budget, 1, LIMITS.budget)) add(`${p}.budget`, `A whole number 1–${LIMITS.budget}.`);
    if (!intIn(f.maxTasks, 1, LIMITS.maxTasks)) add(`${p}.maxTasks`, `A whole number 1–${LIMITS.maxTasks}.`);
    if (!intIn(f.maxAttempts, 1, LIMITS.maxAttempts)) add(`${p}.maxAttempts`, `A whole number 1–${LIMITS.maxAttempts}.`);
    if (!f.pools.length) add(`${p}.pools`, "Add at least one pool of workers.");
    const pids = new Set<string>();
    const depths = poolDepths(f.pools);
    let total = 0;
    for (const pool of f.pools) {
      const q = `${p}.pools.${pool.id}`;
      if (!ID_RE.test(pool.id)) add(`${q}.id`, "The id may use letters, digits, - and _ (1–64).");
      if (pids.has(pool.id)) add(`${q}.id`, "Another pool has this id.");
      pids.add(pool.id);
      const pn = nameIssue(pool.name); if (pn) add(`${q}.name`, pn);
      if (!tids.has(pool.template)) add(`${q}.template`, "Choose the pool's worker template.");
      if (!intIn(pool.max, 1, LIMITS.slots)) add(`${q}.max`, `A whole number 1–${LIMITS.slots}.`);
      if (!intIn(pool.min, 0, Math.max(0, pool.max))) add(`${q}.min`, "A whole number from 0 to the maximum.");
      if (!intIn(pool.concurrency, 1, Math.max(1, pool.max))) add(`${q}.concurrency`, "A whole number from 1 to the maximum.");
      total += Number.isFinite(pool.max) ? Math.max(0, pool.max) : 0;
      if (pool.reportsTo === pool.id) add(`${q}.reportsTo`, "A pool cannot report to itself.");
      else if (pool.reportsTo && !f.pools.some((x) => x.id === pool.reportsTo)) add(`${q}.reportsTo`, "It reports to a pool that is gone.");
      else if (depths[pool.id] === null) add(`${q}.reportsTo`, "The reporting lines loop.");
      else if ((depths[pool.id] ?? 0) > LIMITS.depth) add(`${q}.reportsTo`, `At most ${LIMITS.depth} levels below the manager.`);
      const targets = pool.targets ?? [];
      if (targets.length > LIMITS.targets) add(`${q}.targets`, `At most ${LIMITS.targets} Git targets (now ${targets.length}).`);
      const seenTargets = new Set<string>();
      targets.forEach((t, i) => {
        const r = `${q}.targets.${i}`;
        if (!ID_RE.test(t.id)) add(`${r}.id`, "The id may use letters, digits, - and _ (1–64).");
        else if (seenTargets.has(t.id)) add(`${r}.id`, "Another target of this pool has this id.");
        seenTargets.add(t.id);
        const repo = t.repo.trim();
        const parts = repo.slice(repo.startsWith("//") ? 2 : 1);
        if (!repo.startsWith("/") || repo.includes("\0") || [...repo].length > 1024 ||
            (parts && parts.split("/").some((part) => !part || part === "." || part === "..")))
          add(`${r}.repo`, "Use a normalized absolute checkout path (up to 1,024 characters).");
        const rev = (t.revision ?? "").trim();
        if (rev.length > LIMITS.revision) add(`${r}.revision`, `At most ${LIMITS.revision} characters.`);
        else if (rev && !REVISION_RE.test(rev)) add(`${r}.revision`, "A branch, tag or commit SHA: letters, digits and _ . / @ { } ~ ^ + -, not starting with -, without .. and not ending in .lock.");
      });
      for (const [slot, o] of Object.entries(pool.slotResources ?? {})) {
        const path = `${q}.slotResources.${slot}`;
        if (Number(slot) > pool.max) add(path, `Resources assigned beyond the pool's ${pool.max} slots.`);
        const t = d.templates.find(x => x.id === (pool.overrides?.[slot] ?? pool.template));
        out.push(...resourceIssues(o.add ?? [], path, c.sources));
        if (t) out.push(...effectiveIssues(effectiveResources(d.roleResources ?? {}, t, pool, Number(slot)), path, t.workspace));
      }
      for (const [slot, tid] of Object.entries(pool.overrides ?? {})) {
        const k = Number(slot);
        if (!/^[1-9]\d*$/.test(slot) || k > pool.max) add(`${q}.overrides.${slot}`, `Slot ${slot} is beyond the pool's ${pool.max} slots.`);
        if (!tids.has(tid)) add(`${q}.overrides.${slot}`, `Slot ${slot}'s worker template is gone.`);
      }
    }
    if (total > LIMITS.totalSlots) add(`${p}.pools`, `At most ${LIMITS.totalSlots} slots in all (now ${total}).`);
    const targets = f.pools.reduce((n, pool) => n + (pool.targets?.length ?? 0), 0);
    if (targets > LIMITS.forceTargets) add(`${p}.pools`, `At most ${LIMITS.forceTargets} Git targets in all pools together (now ${targets}).`);
    out.push(...stageIssues(f));
  }
  return out;
}

/** What Launch would be refused for in a hand-written task graph for `force`. */
export function validatePlan(given: Spec[], force: Force): Issue[] {
  // a hybrid task takes its stage's pool and pins where it names none (as the server)
  const tasks = given.map((t) => pinned(t, force));
  const out: Issue[] = [];
  const add = (path: string, message: string) => out.push({ path, message });
  if (!tasks.length) add("tasks", "Add at least one task.");
  if (tasks.length > force.maxTasks) add("tasks", `This force allows at most ${force.maxTasks} tasks.`);
  const ids = new Set<string>();
  tasks.forEach((t, i) => {
    const p = `tasks.${i}`;
    if (!ID_RE.test(t.id)) add(`${p}.id`, "The id may use letters, digits, - and _ (1–64).");
    else if (ids.has(t.id)) add(`${p}.id`, "Another task has this id.");
    ids.add(t.id);
    if (!t.title.trim()) add(`${p}.title`, "Say what to do.");
    if (t.title.length > LIMITS.title) add(`${p}.title`, `At most ${LIMITS.title} characters.`);
    if (t.criteria.length > LIMITS.criteria) add(`${p}.criteria`, `At most ${LIMITS.criteria} characters.`);
    const pool = force.pools.find((x) => x.id === t.pool);
    if (!pool) add(`${p}.pool`, "Choose a pool.");
    else if (t.worker && !slotIds(pool).includes(t.worker)) add(`${p}.worker`, "This worker is not a slot of the pool.");
    const ti = pool && targetIssue(pool, t.target);
    if (ti) add(`${p}.target`, ti);
  });
  tasks.forEach((t, i) => {
    for (const d of t.dependsOn) {
      if (d === t.id) add(`tasks.${i}.dependsOn`, "A task cannot depend on itself.");
      else if (!ids.has(d)) add(`tasks.${i}.dependsOn`, `It depends on "${d}", which is not a task.`);
    }
  });
  // a loop of dependencies: repeatedly take the tasks whose dependencies are all taken
  const done = new Set<string>();
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of tasks) if (!done.has(t.id) && t.dependsOn.every((d) => done.has(d) || !ids.has(d) || d === t.id)) { done.add(t.id); grew = true; }
  }
  if (done.size < ids.size) add("tasks", `The dependencies loop: ${tasks.filter((t) => !done.has(t.id)).map((t) => t.id).join(", ")}.`);
  // a team workflow: the stages decide the tasks (workflow) or bound them (hybrid)
  out.push(...(stagePlanIssues(tasks, force) ?? []));
  return out;
}

const SPEC_KEYS = new Set(["id", "title", "pool", "dependsOn", "criteria", "target", "worker", "stage"]);
/** A task graph typed as JSON (`{"tasks": [...]}` or the list itself) read strictly: every field has its type. For a
    team workflow `force` a task has only a task's fields, and a hybrid task may leave out the pool, worker and target
    its stage fixes (they are filled in; a different one is kept, for validation to refuse). */
export function parsePlan(text: string, pools: Pool[] = [], force?: Force | null): Spec[] {
  const orch = orchestrationOf(force);
  const v = JSON.parse(text) as unknown;
  const list = Array.isArray(v) ? v : v && typeof v === "object" ? (v as { tasks?: unknown }).tasks : undefined;
  if (!Array.isArray(list)) throw new Error('Expected {"tasks": [...]}.');
  return list.map((x: unknown, i) => {
    const at = `Task ${i + 1}`;
    if (!x || typeof x !== "object" || Array.isArray(x)) throw new Error(`${at} is not an object.`);
    const o = x as Record<string, unknown>;
    const extra = orch === "manager" ? [] : Object.keys(o).filter((k) => !SPEC_KEYS.has(k));
    if (extra.length) throw new Error(`${at} has no field ${extra.map((k) => `"${k}"`).join(", ")}.`);
    // a hybrid task with a stage: an absent (missing or null) pool comes from the stage
    const free = (k: string) => orch === "hybrid" && typeof o.stage === "string" && !!o.stage && (k === "pool") && o[k] == null;
    const str = (k: string, optional = false) => {
      if (free(k)) return "";
      // a team workflow's tasks take an absent (missing or null) optional field as empty, as the server does
      if ((o[k] === undefined || (orch !== "manager" && o[k] === null)) && optional) return "";
      if (typeof o[k] !== "string") throw new Error(`${at}: "${k}" must be text.`);
      return o[k] as string;
    };
    const deps = o.dependsOn === undefined || (orch !== "manager" && o.dependsOn === null) ? [] : o.dependsOn;
    if (!Array.isArray(deps) || deps.some((d) => typeof d !== "string")) throw new Error(`${at}: "dependsOn" must be a list of task ids.`);
    const worker = o.worker == null || o.worker === "" ? "" : str("worker");
    const stage = o.stage == null || o.stage === "" ? "" : str("stage");
    const pool = str("pool");
    const target = o.target == null || o.target === "" ? (orch === "hybrid" && stage ? undefined : autoTarget(pools.find((p) => p.id === pool))) : str("target");
    const t: Spec = { id: str("id"), title: str("title"), pool, criteria: str("criteria", true), dependsOn: deps as string[], ...(worker ? { worker } : {}), ...(target ? { target } : {}), ...(stage ? { stage } : {}) };
    return force ? pinned(t, force) : t;
  });
}

/** The draft as it is saved (and as the server answers it): names trimmed, a repo only for a worktree, overrides
    that repeat the pool's own template and empty override maps or parents dropped, overrides by slot number. */
export function normalize(d: Draft): Draft {
  return {
    roleResources: normalizeRoleResources(d.roleResources),
    templates: d.templates.map((t) => {
      const { repo, resources, ...rest } = t;
      const o = normalizeOverride(resources);
      return { ...rest, ...(o ? { resources: o } : {}), name: t.name.trim(), ...(t.workspace === "worktree" ? { repo: (repo ?? "").trim() } : {}) };
    }),
    forces: d.forces.map((f) => cleanFlow({
      ...f, name: f.name.trim(),
      pools: f.pools.map((p) => {
        const { reportsTo, overrides, slotResources, targets, ...rest } = p;
        const t = cleanTargets(targets);
        const slots: Record<string, ResourceOverride> = {};
        for (const [n, value] of Object.entries(slotResources ?? {})) {
          const normalized = normalizeOverride(value);
          if (normalized) slots[n] = normalized;
        }
        const o = Object.fromEntries(Object.entries(overrides ?? {}).filter(([, v]) => v && v !== p.template).sort(([a], [b]) => Number(a) - Number(b)));
        return { ...rest, name: p.name.trim(), ...(reportsTo ? { reportsTo } : {}), ...(Object.keys(o).length ? { overrides: o } : {}), ...(Object.keys(slots).length ? { slotResources: slots } : {}), ...(t.length ? { targets: t } : {}) };
      }),
    })),
  };
}
/** JSON with sorted object keys: equal content gives equal text whatever order the keys came in. */
export const canonical = (x: unknown): string => JSON.stringify(x, (_k, v: unknown) =>
  v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) : v);
/** The draft's content without what the server assigns (versions), for "has it changed". */
export const keyOf = (d: Draft) => canonical(normalize({ ...d, forces: d.forces.map((f) => ({ ...f, version: 0 })) }));
const draftOf = (c: Catalog): Draft => ({ templates: c.templates, forces: c.forces, roleResources: c.roleResources });

/** Copies of `pools` (a saved force's hierarchy) under `parent` (undefined: the manager) with new ids not in
    `taken`; reporting lines inside the copy and slot overrides are kept. */
export function copyPools(pools: Pool[], parent: string | undefined, taken: Iterable<string>): Pool[] {
  const used = new Set(taken);
  const map = new Map<string, string>();
  for (const p of pools) { const id = slug(p.id, used); used.add(id); map.set(p.id, id); }
  return pools.map((p) => {
    const inside = p.reportsTo && map.has(p.reportsTo);
    const reportsTo = inside ? map.get(p.reportsTo!) : parent;
    const { reportsTo: _r, ...rest } = p;
    return { ...copyPool(rest), id: map.get(p.id)!, ...(reportsTo ? { reportsTo } : {}) };
  });
}

/** Copies of template `src`, one per chosen role × workflow (an empty choice keeps the source's). */
export function variants(src: Template, roles: Choice[], workflows: Choice[], taken: Iterable<string>): Template[] {
  const used = new Set(taken);
  const rs = roles.length ? roles : [null], ws = workflows.length ? workflows : [null];
  const out: Template[] = [];
  for (const r of rs) for (const w of ws) {
    const id = freshId("eng", used); used.add(id);
    const parts = [r && r.name, w && w.name].filter(Boolean).join(" · ");
    const name = (parts ? `${src.name} · ${parts}` : `${src.name} (copy)`).slice(0, LIMITS.name);
    out.push({ ...src, id, name, role: r ? r.revision : src.role, workflow: w ? w.revision : src.workflow });
  }
  return out;
}

const MANAGER_GUIDE = `The manager's workflow gets the mission as its task text and answers in three phases:
plan: JSON {"tasks":[…]} — the tasks to do, each for a pool;
update: JSON {"tasks":[…new…],"actions":[…]} — after results or failures (actions: retry, revise, accept, cancelTask);
summary: plain text — the final report to you.`;
const HYBRID_GUIDE = `The manager's workflow gets the mission and the stages as its task text and answers in two phases:
plan: JSON {"tasks":[…]} — one or more tasks for every stage, each naming its "stage" (pool, worker and target come from the stage);
summary: plain text — the final report to you.
There is no update phase: tasks are not added, cancelled or re-planned after the plan.`;
const WORKFLOW_GUIDE = `The manager plans nothing: each mission runs one task per stage.
summary: plain text — the manager's only answer, the final report to you.`;
const HYBRID_EXAMPLE = `{"tasks": [
  {"id": "api", "stage": "build", "title": "Add the /export endpoint", "dependsOn": [], "criteria": "Tests pass; documented"},
  {"id": "ui", "stage": "build", "title": "Add the Export button", "dependsOn": ["api"], "criteria": "Works on mobile"},
  {"id": "qa", "stage": "test", "title": "Test export end to end", "dependsOn": [], "criteria": "A test report"}
]}`;
const PLAN_EXAMPLE = `{"tasks": [
  {"id": "api", "title": "Add the /export endpoint", "pool": "backend", "dependsOn": [], "criteria": "Tests pass; documented"},
  {"id": "ui", "title": "Add the Export button", "pool": "frontend", "dependsOn": ["api"], "criteria": "Works on mobile"},
  {"id": "qa", "title": "Test export end to end", "pool": "qa", "worker": "qa:1", "dependsOn": ["api", "ui"], "criteria": "A test report"}
]}`;
const UPDATE_EXAMPLE = `{"tasks": [], "actions": [
  {"action": "revise", "task": "ui", "note": "Use the existing icon set"},
  {"action": "retry", "task": "api", "worker": ""}
]}`;

const issuesAt = (list: Issue[], path: string) => list.filter((i) => i.path === path || i.path.startsWith(`${path}.`));
export function Err({ list, path }: { list: Issue[]; path: string }) {
  const mine = list.filter((i) => i.path === path);
  if (!mine.length) return null;
  return <span className="small error-text tf-err" role="alert" data-testid="tf-error" data-path={path}>{mine.map((i) => i.message).join(" ")}</span>;
}

function ChoiceSelect({ choices, value, onChange, label, test }: { choices: Choice[]; value: string; onChange: (v: string) => void; label: string; test: string }) {
  const known = choices.some((c) => c.revision === value);
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} data-testid={test}>
      <option value="">choose…</option>
      {value && !known && <option value={value}>a revision not in this project</option>}
      {choices.map((c) => <option key={c.revision} value={c.revision}>{choiceLabel(c)}</option>)}
    </select>
  );
}
function TemplateSelect({ templates, value, onChange, label, test, none = "choose…" }: { templates: Template[]; value: string; onChange: (v: string) => void; label: string; test: string; none?: string }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} data-testid={test}>
      <option value="">{none}</option>
      {value && !templates.some((t) => t.id === value) && <option value={value}>a template that is gone</option>}
      {templates.map((t) => <option key={t.id} value={t.id}>{t.name || "(unnamed)"}</option>)}
    </select>
  );
}
function Num({ value, onChange, label, test, min, max }: { value: number; onChange: (v: number) => void; label: string; test: string; min: number; max: number }) {
  return <input type="number" inputMode="numeric" step={1} min={min} max={max} value={Number.isFinite(value) ? value : ""} aria-label={label} data-testid={test}
    onChange={(e) => onChange(e.target.value === "" ? NaN : Number(e.target.value))} />;
}

type Tab = "library" | "forces" | "ideas" | "launch";
/** The tabs of a task force's form: its name and limits, its organisation (pools and reporting lines) and its team workflow. */
export type ForceTab = "general" | "org" | "flow";
const emptyTemplate = (id: string, c: Catalog): Template => ({ id, name: "New worker", role: c.roles[0]?.revision ?? "", workflow: c.workflows[0]?.revision ?? "", instructions: "", workspace: "scratch" });

export function ForceDesigner({ catalog, missions, busy, save, launch, openMission, starter, ideas, openWorkflow, link }: ForceProps & {
  link?: { force?: string };
  ideas: (active: boolean, selected: string | null, dirty: boolean, openLaunch: (forceId: string) => void) => React.ReactNode;
  openWorkflow: (revision: string) => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(catalog));
  const [base, setBase] = useState<Catalog>(catalog);
  const [conflict, setConflict] = useState(false);
  const [tab, setTab] = useState<Tab>(catalog.forces.length ? "forces" : "library");
  const [ideasSeen, setIdeasSeen] = useState(false);
  // bumped by openLaunch: Launch takes the force even when it is the one already selected in the designer
  const [launchPick, setLaunchPick] = useState(0);
  const [selT, setSelT] = useState<string | null>(catalog.templates[0]?.id ?? null);
  const [selF, setSelF] = useState<string | null>(catalog.forces[0]?.id ?? null);
  const [selP, setSelP] = useState<string | null>(null);
  const [fTab, setFTab] = useState<ForceTab>("general");
  useEffect(() => {
    if (!link?.force) return;
    setTab("forces");
    setSelF(link.force);
    setSelP(null);
  }, [link]);
  const [msg, setMsg] = useState<Msg>(null);
  const [working, setWorking] = useState(false);
  const dirty = keyOf(draft) !== keyOf(draftOf(base));
  const issues = useMemo(() => validateDraft(draft, catalog), [draft, catalog]);
  const startedWith = useRef<Set<string> | null>(null);
  // the content of a save on its way: its answer is our own change, not one made elsewhere (edits made meanwhile stay)
  const sent = useRef<string | null>(null);
  useEffect(() => { setForceDirty(dirty, "draft"); }, [dirty]);
  useEffect(() => () => { setForceDirty(false, "draft"); setForceDirty(false, "launch"); }, []);

  // a newer saved catalog: taken over while the draft has no edits (or already is what was saved); the answer to our
  // own save becomes the base while the edits made since stay in the draft (with the versions the server gave)
  useEffect(() => {
    if (catalog.generation === base.generation && catalog === base) return;
    const theirs = keyOf(draftOf(catalog));
    const same = theirs === keyOf(draft);
    if (!same && sent.current !== null && theirs === sent.current) {
      sent.current = null;
      setBase(catalog); setConflict(false);
      setDraft((d) => ({ ...d, forces: d.forces.map((f) => ({ ...f, version: catalog.forces.find((x) => x.id === f.id)?.version ?? f.version })) }));
      return;
    }
    if (same) sent.current = null;
    if (!dirty || same) {
      setDraft(draftOf(catalog)); setBase(catalog); setConflict(false);
      const before = startedWith.current;
      if (before) {
        startedWith.current = null;
        const added = catalog.forces.find((f) => !before.has(f.id));
        if (added) { setSelF(added.id); setSelP(null); setTab("forces"); }
      }
    } else if (catalog.generation !== base.generation) setConflict(true);
    else setBase(catalog);
  }, [catalog]); // eslint-disable-line react-hooks/exhaustive-deps

  const disabled = busy || working;
  const run = async (what: string, f: () => Promise<boolean>, ok: string): Promise<boolean> => {
    setWorking(true); setMsg({ text: `${what}…` });
    try {
      const done = await f();
      setMsg(done ? { text: ok } : { text: `${what} did not succeed; see the message above.`, error: true });
      return done;
    } catch (e) { setMsg({ text: e instanceof Error ? e.message : String(e), error: true }); return false; }
    finally { setWorking(false); }
  };
  const doSave = () => {
    if (conflict) { setMsg({ text: "The saved task forces changed elsewhere: choose to load them or keep your edits first.", error: true }); return; }
    if (issues.length) { setMsg({ text: `Fix ${issues.length} problem${issues.length === 1 ? "" : "s"} first.`, error: true }); return; }
    const body = normalize(draft);
    sent.current = keyOf(body);
    void run("Saving", async () => {
      const ok = await save(body.templates, body.forces, body.roleResources);
      if (ok) setConflict(false); else sent.current = null;
      return ok;
    }, "Saved.");
  };
  const discard = () => { setDraft(draftOf(catalog)); setBase(catalog); setConflict(false); setMsg({ text: "Edits discarded." }); };
  const overwrite = () => { setBase(catalog); setConflict(false); };

  const setTemplates = (f: (l: Template[]) => Template[]) => setDraft((d) => ({ ...d, templates: f(d.templates) }));
  const setForces = (f: (l: Force[]) => Force[]) => setDraft((d) => ({ ...d, forces: f(d.forces) }));
  const updT = (id: string, patch: Partial<Template>) => setTemplates((l) => l.map((t) => (t.id === id ? { ...t, ...patch } : t)));
  const updF = (id: string, f: (x: Force) => Force) => setForces((l) => l.map((x) => (x.id === id ? f(x) : x)));
  const tName = (id: string) => draft.templates.find((t) => t.id === id)?.name ?? "a worker template that is gone";

  const usesOf = (tid: string): string[] => draft.forces.flatMap((f) => [
    ...(f.manager === tid ? [`${f.name}: manager`] : []),
    ...f.pools.filter((p) => p.template === tid || Object.values(p.overrides ?? {}).includes(tid)).map((p) => `${f.name}: ${p.name}`),
  ]);

  /** Select `forceId` and open Launch a mission with it. */
  const openLaunch = (forceId: string) => { setSelF(forceId); setSelP(null); setLaunchPick((n) => n + 1); setTab("launch"); };
  const tabs: [Tab, string][] = [["library", `Worker templates (${draft.templates.length})`], ["forces", `Task forces (${draft.forces.length})`], ["ideas", "Discuss an idea"], ["launch", "Launch a mission"]];
  return (
    <div className="tf-designer" data-testid="tf-designer">
      <div className="tf-bar">
        <div className="tf-tabs" role="tablist" aria-label="Task force designer">
          {tabs.map(([k, l]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} className={`btn small toggle${tab === k ? " on" : ""}`} onClick={() => { if (k === "ideas") setIdeasSeen(true); setTab(k); }} data-testid={`tf-tab-${k}`}>{l}</button>
          ))}
        </div>
        <span className="spacer" />
        {dirty && <span className="small warn" data-testid="tf-dirty">Unsaved edits</span>}
        {dirty && <button type="button" className="btn small" onClick={discard} disabled={disabled} data-testid="tf-discard">Discard</button>}
        <button type="button" className="btn small primary" onClick={doSave} disabled={disabled || !dirty || conflict} data-testid="tf-save"
          title={issues.length ? `${issues.length} problem(s) to fix` : undefined}>Save</button>
        <Status msg={msg} test="tf-msg" />
      </div>
      {conflict && (
        <div className="tf-banner warn" role="alert" data-testid="tf-conflict">
          The saved worker templates and task forces changed elsewhere while you were editing.
          <button type="button" className="btn small" onClick={discard} data-testid="tf-conflict-discard">Load the saved ones (drop my edits)</button>
          <button type="button" className="btn small" onClick={overwrite} data-testid="tf-conflict-keep">Keep my edits and save over them</button>
        </div>
      )}
      <Starter compact={draft.forces.length > 0} blocked={dirty || conflict} disabled={disabled} start={async (live) => void await run("Adding the example team", async () => {
        startedWith.current = new Set(catalog.forces.map((f) => f.id));
        const ok = await starter(live);
        if (!ok) startedWith.current = null;
        return ok;
      }, "The example team is ready.")} />
      {tab === "library" && (
        <Library draft={draft} catalog={catalog} issues={issues} sel={selT} setSel={setSelT} updT={updT} setTemplates={setTemplates} setForces={setForces}
          updateRoles={(roleResources) => setDraft(d => ({ ...d, roleResources }))}
          usesOf={usesOf} disabled={disabled} forceId={selF} setMsg={setMsg} openWorkflow={openWorkflow} />
      )}
      {tab === "forces" && (
        <Forces draft={draft} catalog={catalog} issues={issues} sel={selF} setSel={(id) => { setSelF(id); setSelP(null); }} selP={selP} setSelP={setSelP}
          updF={updF} setForces={setForces} tName={tName} disabled={disabled} setMsg={setMsg} save={doSave} canSave={dirty && !conflict} tab={fTab} setTab={setFTab} />
      )}
      {ideasSeen && <div hidden={tab !== "ideas"} data-testid="tf-ideas-pane">{ideas(tab === "ideas", selF, dirty || conflict || disabled, openLaunch)}</div>}
      {/* always mounted: the launch being written survives the other tabs */}
      <div hidden={tab !== "launch"} data-testid="tf-launch-pane">
        <Launch catalog={catalog} draft={draft} missions={missions} disabled={disabled} initial={selF} pick={launchPick} openMission={openMission} save={doSave} canSave={dirty && !conflict}
          onLaunch={(fid, objective, tasks) => run("Launching", () => launch(fid, objective, tasks), "Mission launched.")} />
      </div>
    </div>
  );
}

/** The example team: a prominent quick start while the project has no task force, later a collapsed section (to add
    another one, e.g. a live variant after trying the local one). Never while there are unsaved edits. */
function Starter({ compact, blocked, disabled, start }: { compact: boolean; blocked: boolean; disabled: boolean; start: (live?: { provider: string; model: string }) => Promise<void> }) {
  const [live, setLive] = useState(false);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const ready = !live || (provider.trim() && model.trim());
  const go = () => void start(live ? { provider: provider.trim(), model: model.trim() } : undefined);
  if (blocked && !compact) return null;
  const body = (
    <>
      <p className="small muted">Add an example team to this project: a manager, three engineers and a QA engineer, with their roles and workflows frozen. By default they answer with deterministic local outputs (no model calls), so you can try a mission at once. Adding it again adds another team.</p>
      <label className="small tf-check"><input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} data-testid="tf-starter-live" /> Use a live model instead (makes real model calls)</label>
      {live && (
        <div className="tf-row">
          <label className="tf-field"><span>Provider</span><input value={provider} onChange={(e) => setProvider(e.target.value)} placeholder="e.g. opencode" data-testid="tf-starter-provider" /></label>
          <label className="tf-field"><span>Model</span><input value={model} onChange={(e) => setModel(e.target.value)} placeholder="e.g. provider/model" data-testid="tf-starter-model" /></label>
        </div>
      )}
      <div className="tf-row">
        <button type="button" className={`btn ${compact ? "small" : ""} primary`} onClick={go} disabled={disabled || blocked || !ready} data-testid="tf-starter-add">Add example team</button>
        {blocked && <span className="small muted">Save or discard your edits first.</span>}
      </div>
    </>
  );
  if (compact) {
    return <details className="tf-starter compact" data-testid="tf-starter"><summary className="small">Add an example team</summary>{body}</details>;
  }
  return <section className="tf-starter" data-testid="tf-starter" aria-label="Quick start"><strong>Quick start</strong>{body}</section>;
}

interface LibraryProps {
  openWorkflow: (revision: string) => void;
  draft: Draft; catalog: Catalog; issues: Issue[]; sel: string | null; setSel: (id: string | null) => void; updT: (id: string, p: Partial<Template>) => void;
  setTemplates: (f: (l: Template[]) => Template[]) => void; setForces: (f: (l: Force[]) => Force[]) => void; usesOf: (id: string) => string[];
  disabled: boolean; forceId: string | null; setMsg: (m: Msg) => void;
}
function Library({ draft, catalog, issues, sel, setSel, updT, setTemplates, setForces, usesOf, disabled, forceId, setMsg, openWorkflow, updateRoles }: LibraryProps & { updateRoles: (r: RoleResources) => void }) {
  const machines = useMachines();
  const roles = draft.roleResources ?? {};
  const shared = { machines, sources: catalog.sources, issues, disabled, taken: () => taken(draft) };
  const t = draft.templates.find((x) => x.id === sel) ?? null;
  const unusedRoles = Object.keys(roles).filter((rev) => roles[rev].length > 0 && !draft.templates.some((x) => x.role === rev));
  const [dup, setDup] = useState<{ roles: string[]; workflows: string[]; addTo: string } | null>(null);
  useEffect(() => setDup(null), [sel]);
  const add = () => {
    const id = freshId("eng", draft.templates.map((x) => x.id));
    setTemplates((l) => [...l, emptyTemplate(id, catalog)]); setSel(id);
  };
  const remove = (id: string) => {
    setTemplates((l) => l.filter((x) => x.id !== id)); setSel(null);
    setMsg({ text: "Worker template removed (Discard brings it back until you save)." });
  };
  const makeCopies = () => {
    if (!t || !dup) return;
    const n = Math.max(1, dup.roles.length) * Math.max(1, dup.workflows.length);
    if (draft.templates.length + n > MAX_TEMPLATES) { setMsg({ text: `That would make ${draft.templates.length + n} worker templates; at most ${MAX_TEMPLATES}.`, error: true }); return; }
    const copies = variants(t, catalog.roles.filter((r) => dup.roles.includes(r.revision)), catalog.workflows.filter((w) => dup.workflows.includes(w.revision)), draft.templates.map((x) => x.id));
    setTemplates((l) => [...l, ...copies]);
    let note = "";
    if (dup.addTo) {
      setForces((fs) => fs.map((f) => {
        if (f.id !== dup.addTo) return f;
        const used = f.pools.map((p) => p.id);
        const pools = copies.map((c) => { const id = slug(c.name, used); used.push(id); return { id, name: c.name.slice(0, LIMITS.name), template: c.id, min: 0, max: 1, concurrency: 1 } as Pool; });
        return { ...f, pools: [...f.pools, ...pools] };
      }));
      note = " and added a one-slot pool for each";
    }
    setMsg({ text: `Made ${copies.length} cop${copies.length === 1 ? "y" : "ies"}${note}. Save to keep them.` });
    setDup(null); setSel(copies[0]?.id ?? sel);
  };
  const toggle = (l: string[], v: string) => (l.includes(v) ? l.filter((x) => x !== v) : [...l, v]);
  const uses = t ? usesOf(t.id) : [];
  const nCopies = dup ? Math.max(1, dup.roles.length) * Math.max(1, dup.workflows.length) : 0;
  return (
    <div className="tf-split">
      <nav className="tf-list" aria-label="Worker templates">
        <p className="small muted">A worker template is one kind of worker (an engineer, analyst, writer, reviewer…): a role, a workflow and instructions.</p>
        <button type="button" className="btn small" onClick={add} disabled={disabled || draft.templates.length >= MAX_TEMPLATES} data-testid="tf-template-add">+ New worker template</button>
        {!catalog.roles.length && <p className="small muted">This project has no frozen Studio roles yet. Freeze a role first.</p>}
        {!catalog.workflows.length && <p className="small muted">No frozen workflow takes a single task text (task, question or objective) and returns text. Freeze one first.</p>}
        <ul>
          {draft.templates.map((x) => (
            <li key={x.id}>
              <button type="button" className={x.id === sel ? "active" : ""} aria-current={x.id === sel} onClick={() => setSel(x.id)} data-testid="tf-template-item" data-id={x.id}>
                <span>{x.name || "(unnamed)"}</span>
                {(issuesAt(issues, `templates.${x.id}`).length > 0 || (!!x.role && issuesAt(issues, `roleResources.${x.role}`).length > 0)) && <span className="tf-dot" aria-label="has problems" title="Has problems" />}
                <span className="small muted">{catalog.roles.find((r) => r.revision === x.role)?.name ?? "no role"} · {x.workspace}</span>
              </button>
            </li>
          ))}
        </ul>
        {unusedRoles.length > 0 && (
          <section className="tf-unused-roles" aria-label="Role resources no template uses" data-testid="tf-unused-roles">
            <p className="small muted">Role resources kept for role revisions no worker template uses. They are saved too: fix or remove them.</p>
            {unusedRoles.map((rev) => (
              <details key={rev} data-testid="tf-unused-role" data-revision={rev}>
                <summary>
                  {catalog.roles.find((r) => r.revision === rev)?.name ?? "a role revision not in this project"} ({roles[rev].length})
                  {issuesAt(issues, `roleResources.${rev}`).length > 0 && <span className="tf-dot" aria-label="has problems" title="Has problems" />}
                </summary>
                <ResourceEditor {...shared} scope="role" title="Role resources" path={`roleResources.${rev}`} effectivePath={`roleResources.${rev}`}
                  own={roles[rev]} effective={roles[rev]} setOwn={list => updateRoles({ ...roles, [rev]: list })} />
                <button type="button" className="btn small danger" disabled={disabled} data-testid="tf-unused-role-remove"
                  onClick={() => { const { [rev]: _gone, ...rest } = roles; updateRoles(rest); }}>Remove these role resources</button>
              </details>
            ))}
          </section>
        )}
      </nav>
      {!t ? <p className="muted tf-empty">Choose a worker template, or make a new one: a Studio role (who they are), a frozen workflow (how they work) and instructions.</p> : (
        <section className="tf-form" aria-label={`Worker template ${t.name}`} data-testid="tf-template-form">
          <div className="tf-row">
            <label className="tf-field grow"><span>Name</span><input value={t.name} maxLength={LIMITS.name} onChange={(e) => updT(t.id, { name: e.target.value })} data-testid="tf-template-name" /><Err list={issues} path={`templates.${t.id}.name`} /></label>
          </div>
          <div className="tf-row">
            <label className="tf-field"><span>Role</span><ChoiceSelect choices={catalog.roles} value={t.role} onChange={(v) => updT(t.id, { role: v })} label="Role" test="tf-template-role" /><Err list={issues} path={`templates.${t.id}.role`} /></label>
            <label className="tf-field"><span>Workflow</span><ChoiceSelect choices={catalog.workflows} value={t.workflow} onChange={(v) => updT(t.id, { workflow: v })} label="Workflow" test="tf-template-workflow" /><Err list={issues} path={`templates.${t.id}.workflow`} /></label>
            <button type="button" className="btn small" disabled={!t.workflow || disabled} data-testid="tf-template-open" onClick={() => openWorkflow(t.workflow)}>Open workflow in Designer</button>
          </div>
          <span className="small muted">Edit the workflow draft in Designer. Freeze a revision, then select it here and save to use it in future missions.</span>
          {t.role && <ResourceEditor {...shared} scope="role" title="Role resources" note={<span className="small muted">Shared by every template using this role revision in this project.</span>}
            path={`roleResources.${t.role}`} effectivePath={`roleResources.${t.role}`} own={roles[t.role] ?? []} effective={roles[t.role] ?? []}
            setOwn={list => updateRoles({ ...roles, [t.role]: list })} />}
          <ResourceEditor {...shared} scope="template" title="Resources for this template" inherited={roles[t.role] ?? []}
            path={`templates.${t.id}.resources`} effectivePath={`templates.${t.id}.resources`} own={t.resources?.add ?? []} removed={t.resources?.remove}
            setOwn={add => updT(t.id, { resources: { ...t.resources, add } })} setRemoved={remove => updT(t.id, { resources: { ...t.resources, remove } })}
            effective={effectiveResources(roles, t)} />
          <p className="small muted">The workflow keeps its pinned models, policy and Skills; the worker gets the role's title and these instructions with each task.</p>
          <label className="tf-field"><span>Instructions <span className="muted small">({t.instructions.length}/{LIMITS.instructions})</span></span>
            <textarea rows={6} value={t.instructions} onChange={(e) => updT(t.id, { instructions: e.target.value })} data-testid="tf-template-instructions" placeholder="How this worker works: conventions, what to check before submitting, how to report." />
            <Err list={issues} path={`templates.${t.id}.instructions`} />
          </label>
          <fieldset className="tf-field">
            <legend>Workspace</legend>
            {([["scratch", "Scratch", "a new empty folder for each attempt"], ["shared", "Shared", "one folder of the mission, shared by every worker whose template also chooses Shared"], ["worktree", "Git worktree", "a worktree of a local checkout for each task, on its own branch; a retry of the task reuses it"]] as const).map(([v, l, d]) => (
              <label key={v} className="tf-check"><input type="radio" name={`ws-${t.id}`} checked={t.workspace === v} onChange={() => updT(t.id, { workspace: v })} data-testid={`tf-template-ws-${v}`} /> {l} <span className="small muted">— {d}</span></label>
            ))}
            {t.workspace === "worktree" && (
              <label className="tf-field"><span>Repository (absolute path)</span><input value={t.repo ?? ""} onChange={(e) => updT(t.id, { repo: e.target.value })} placeholder="/home/me/src/project" data-testid="tf-template-repo" /><Err list={issues} path={`templates.${t.id}.repo`} /></label>
            )}
            <span className="small muted">A manager always works in a scratch folder, and so does a workflow assigned to another machine.</span>
          </fieldset>
          <div className="tf-row">
            <button type="button" className="btn small" onClick={() => setDup(dup ? null : { roles: [], workflows: [], addTo: "" })} aria-expanded={!!dup} disabled={disabled || draft.templates.length >= MAX_TEMPLATES} data-testid="tf-template-duplicate">Duplicate…</button>
            <button type="button" className="btn small danger" onClick={() => remove(t.id)} disabled={disabled || uses.length > 0} title={uses.length ? "Used by a task force" : undefined} data-testid="tf-template-remove">Remove</button>
            {uses.length > 0 && <span className="small muted" data-testid="tf-template-uses">Used by {uses.join("; ")}</span>}
          </div>
          {dup && (
            <section className="tf-dup" aria-label="Duplicate worker template" data-testid="tf-dup">
              <p className="small">Make copies of <strong>{t.name}</strong>, one for each role × workflow chosen (none chosen: keep this one's).</p>
              <div className="tf-row tf-dup-cols">
                <fieldset><legend>Roles</legend>{catalog.roles.map((r) => (
                  <label key={r.revision} className="tf-check"><input type="checkbox" checked={dup.roles.includes(r.revision)} onChange={() => setDup({ ...dup, roles: toggle(dup.roles, r.revision) })} data-testid="tf-dup-role" data-revision={r.revision} /> {choiceLabel(r)}</label>
                ))}</fieldset>
                <fieldset><legend>Workflows</legend>{catalog.workflows.map((w) => (
                  <label key={w.revision} className="tf-check"><input type="checkbox" checked={dup.workflows.includes(w.revision)} onChange={() => setDup({ ...dup, workflows: toggle(dup.workflows, w.revision) })} data-testid="tf-dup-workflow" data-revision={w.revision} /> {choiceLabel(w)}</label>
                ))}</fieldset>
              </div>
              <label className="tf-field"><span>Also add each copy as a pool of</span>
                <select value={dup.addTo} onChange={(e) => setDup({ ...dup, addTo: e.target.value })} data-testid="tf-dup-force">
                  <option value="">no task force</option>
                  {draft.forces.map((f) => <option key={f.id} value={f.id}>{f.name}{f.id === forceId ? " (selected)" : ""}</option>)}
                </select>
              </label>
              <div className="tf-row"><button type="button" className="btn small primary" onClick={makeCopies} data-testid="tf-dup-make">Make {nCopies} cop{nCopies === 1 ? "y" : "ies"}</button><button type="button" className="btn small" onClick={() => setDup(null)}>Cancel</button></div>
            </section>
          )}
        </section>
      )}
    </div>
  );
}

interface ForcesProps {
  draft: Draft; catalog: Catalog; issues: Issue[]; sel: string | null; setSel: (id: string | null) => void; selP: string | null; setSelP: (id: string | null) => void;
  updF: (id: string, f: (x: Force) => Force) => void; setForces: (f: (l: Force[]) => Force[]) => void; tName: (id: string) => string; disabled: boolean; setMsg: (m: Msg) => void;
  save: () => void; canSave: boolean; tab: ForceTab; setTab: (t: ForceTab) => void;
}
function Forces({ draft, catalog, issues, sel, setSel, selP, setSelP, updF, setForces, tName, disabled, setMsg, save, canSave, tab, setTab }: ForcesProps) {
  const f = draft.forces.find((x) => x.id === sel) ?? null;
  const [copyFrom, setCopyFrom] = useState("");
  const [copyUnder, setCopyUnder] = useState("");
  useEffect(() => { setCopyFrom(""); setCopyUnder(""); }, [sel]);
  const full = draft.forces.length >= MAX_FORCES;
  const add = () => {
    const id = freshId("force", draft.forces.map((x) => x.id));
    const tpl = (draft.templates.find((t) => t.workspace === "scratch") ?? draft.templates[0])?.id ?? "";
    setForces((l) => [...l, { id, name: "New task force", version: 0, manager: tpl, pools: [], concurrency: 4, budget: 64, maxTasks: 32, maxAttempts: 3, review: true, failFast: false }]);
    setSel(id); setTab("general");
  };
  const duplicate = (x: Force) => {
    const id = freshId("force", draft.forces.map((y) => y.id));
    setForces((l) => [...l, { ...x, id, name: `${x.name} (copy)`.slice(0, LIMITS.name), version: 0, pools: x.pools.map(copyPool),
      ...(x.stages ? { stages: x.stages.map((st) => ({ ...st, dependsOn: [...st.dependsOn] })) } : {}) }]);
    setSel(id); setTab("general");
  };
  const remove = (x: Force) => {
    setForces((l) => l.filter((y) => y.id !== x.id)); setSel(null);
    setMsg({ text: `Removed ${x.name} (its missions keep their own copy; Discard brings it back until you save).` });
  };
  if (!f) {
    return (
      <div className="tf-split">
        <ForceList draft={draft} issues={issues} sel={sel} setSel={setSel} add={add} disabled={disabled || full} />
        <p className="muted tf-empty">{draft.templates.length ? "Choose a task force, or make a new one: a manager and pools of workers who report to it." : "Add worker templates first."}</p>
      </div>
    );
  }
  const upd = (g: (x: Force) => Force) => updF(f.id, g);
  const set = (patch: Partial<Force>) => upd((x) => ({ ...x, ...patch }));
  const updPool = (pid: string, g: (p: Pool) => Pool) => upd((x) => ({ ...x, pools: x.pools.map((p) => (p.id === pid ? g(p) : p)) }));
  const addPool = (parent?: string) => {
    const tpl = draft.templates.find((t) => t.id !== f.manager) ?? draft.templates[0];
    const name = tpl ? tpl.name : "Workers";
    const id = slug(name, f.pools.map((p) => p.id));
    upd((x) => ({ ...x, pools: [...x.pools, { id, name, template: tpl?.id ?? "", min: 0, max: 2, concurrency: 2, ...(parent ? { reportsTo: parent } : {}) }] }));
    setSelP(id);
  };
  const dupPool = (p: Pool) => {
    const id = slug(p.id, f.pools.map((q) => q.id));
    upd((x) => ({ ...x, pools: [...x.pools, { ...copyPool(p), id, name: `${p.name} (copy)`.slice(0, LIMITS.name) }] }));
    setSelP(id);
  };
  const removePool = (p: Pool) => {
    upd((x) => ({ ...x, pools: x.pools.filter((q) => q.id !== p.id).map((q) => {
      if (q.reportsTo !== p.id) return q;
      const { reportsTo: _r, ...rest } = q;
      return p.reportsTo ? { ...rest, reportsTo: p.reportsTo } : rest;
    }) }));
    setSelP(null);
    setMsg({ text: `Removed ${p.name}; the pools under it now report to ${p.reportsTo ? f.pools.find((q) => q.id === p.reportsTo)?.name : "the manager"}.` });
  };
  /** Give the pool at `index` a new id (checked by the caller); the pools reporting to it follow when its old id
      named only it. */
  const renamePool = (index: number, id: string) => {
    if (f.pools[index]?.id === copyUnder) setCopyUnder(id);
    upd((x) => {
      const old = x.pools[index]?.id;
      const unique = x.pools.filter((q) => q.id === old).length === 1;
      // the stages done by the pool follow it, with their pinned worker
      const stages = unique && x.stages ? { stages: x.stages.map((st) => st.pool !== old ? st
        : { ...st, pool: id, ...(st.worker?.startsWith(`${old}:`) ? { worker: `${id}${st.worker.slice(old.length)}` } : {}) }) } : {};
      return { ...x, ...stages, pools: x.pools.map((q, n) => ({ ...q, ...(n === index ? { id } : {}), ...(unique && q.reportsTo === old ? { reportsTo: id } : {}) })) };
    });
    setSelP(id);
  };
  const source = catalog.forces.find((x) => x.id === copyFrom);
  // the parent to copy under, while it is still a pool of this force (else the manager)
  const copyParent = f.pools.some((p) => p.id === copyUnder) ? copyUnder : "";
  const copyTeam = () => {
    if (!source) return;
    const under = copyParent || undefined;
    const baseDepth = under ? (poolDepths(f.pools)[under] ?? 0) : 0;
    const height = Math.max(0, ...source.pools.filter((p) => !p.reportsTo).map((p) => subtreeHeight(source.pools, p.id)));
    if (baseDepth + height > LIMITS.depth) { setMsg({ text: `That would make the hierarchy ${baseDepth + height} levels deep; at most ${LIMITS.depth}.`, error: true }); return; }
    const copies = copyPools(source.pools, under, f.pools.map((p) => p.id));
    const missing = new Set(copies.flatMap((p) => [p.template, ...Object.values(p.overrides ?? {})]).filter((t) => !draft.templates.some((x) => x.id === t)));
    upd((x) => ({ ...x, pools: [...x.pools, ...copies] }));
    setMsg({ text: `Copied ${copies.length} pool${copies.length === 1 ? "" : "s"} from ${source.name}.${missing.size ? " Some of their worker templates are gone." : ""}`, error: missing.size > 0 });
    setCopyFrom("");
  };
  const mode = orchestrationOf(f);
  /** Turn the force to another orchestration: a first team workflow gets a stage per pool, one after the other. */
  const setMode = (m: Orchestration) => upd((x) => {
    const { orchestration: _o, ...rest } = x;
    if (m === "manager") return rest;
    return { ...rest, orchestration: m, stages: x.stages?.length ? x.stages : seedStages(x) };
  });
  const poolIndex = f.pools.findIndex((p) => p.id === selP);
  const pool = poolIndex >= 0 ? f.pools[poolIndex] : null;
  const fp = `forces.${f.id}`;
  const total = f.pools.reduce((n, p) => n + (Number.isFinite(p.max) ? p.max : 0), 0);
  const GENERAL = new Set(["id", "name", "manager", "concurrency", "budget", "maxTasks", "maxAttempts"]);
  const tabOf = (path: string): ForceTab | null => {
    if (!path.startsWith(`${fp}.`)) return null;
    const head = path.slice(fp.length + 1).split(".")[0];
    return head === "pools" ? "org" : head === "stages" ? "flow" : GENERAL.has(head) ? "general" : null;
  };
  const count = (t: ForceTab) => issues.filter((x) => tabOf(x.path) === t).length;
  const ftabs: [ForceTab, string][] = [["general", "Name & limits"], ["org", `Organisation (${f.pools.length})`],
    ["flow", mode === "manager" ? "Team workflow" : `Team workflow (${f.stages?.length ?? 0})`]];
  return (
    <div className="tf-split">
      <ForceList draft={draft} issues={issues} sel={sel} setSel={setSel} add={add} disabled={disabled || full} />
      <section className="tf-form" aria-label={`Task force ${f.name}`} data-testid="tf-force-form" data-tab={tab}>
        <div className="tf-row tf-force-head">
          <strong className="grow" data-testid="tf-force-title">{f.name || "(no name)"}</strong>
          {f.version > 0 && <span className="small muted">Saved version {f.version}</span>}
          <button type="button" className="btn small" onClick={() => duplicate(f)} disabled={disabled || full} data-testid="tf-force-duplicate">Duplicate task force</button>
          <button type="button" className="btn small danger" onClick={() => remove(f)} disabled={disabled} data-testid="tf-force-remove">Remove task force</button>
        </div>
        <div className="tf-tabs tf-force-tabs" role="tablist" aria-label={`Parts of ${f.name || "the task force"}`}>
          {ftabs.map(([k, l]) => {
            const n = count(k);
            return (
              <button key={k} type="button" role="tab" id={`tf-ftab-${k}`} aria-controls={`tf-fpanel-${k}`} aria-selected={tab === k} className={`btn small toggle${tab === k ? " on" : ""}`}
                onClick={() => setTab(k)} data-testid={`tf-ftab-${k}`} data-bad={n ? "true" : "false"}>
                {l}{n > 0 && <span className="tf-dot" aria-label={`${n} problem${n === 1 ? "" : "s"}`} title={`${n} problem${n === 1 ? "" : "s"} to fix`} />}
              </button>
            );
          })}
        </div>
        {tab === "general" && <div className="tf-form" role="tabpanel" id="tf-fpanel-general" aria-labelledby="tf-ftab-general" data-testid="tf-fpanel-general">
        <div className="tf-row">
          <label className="tf-field grow"><span>Name</span><input value={f.name} maxLength={LIMITS.name} onChange={(e) => set({ name: e.target.value })} data-testid="tf-force-name" /><Err list={issues} path={`${fp}.name`} /></label>
          <label className="tf-field"><span>Manager (a scratch-folder template)</span><TemplateSelect templates={draft.templates} value={f.manager} onChange={(v) => set({ manager: v })} label="Manager" test="tf-force-manager" /><Err list={issues} path={`${fp}.manager`} /></label>
        </div>
        <details className="tf-guide">
          <summary>What the manager's workflow must answer</summary>
          <pre className="small" data-testid="tf-guide-text" data-mode={mode}>{mode === "workflow" ? WORKFLOW_GUIDE : mode === "hybrid" ? HYBRID_GUIDE : MANAGER_GUIDE}</pre>
          {mode === "manager" && <>
            <p className="small"><strong>Plan</strong> (each task's pool is a pool id below; worker optional, a slot id like <code>qa:1</code>):</p>
            <pre className="small" data-testid="tf-plan-example">{PLAN_EXAMPLE}</pre>
            <p className="small"><strong>Update</strong>:</p>
            <pre className="small">{UPDATE_EXAMPLE}</pre>
          </>}
          {mode === "hybrid" && <>
            <p className="small" data-testid="tf-guide-hybrid"><strong>Plan</strong> (each task's <code>"stage"</code> is a stage id below; tasks of a stage wait for all tasks of the stages before it; a task's own dependencies name tasks of its stage or earlier ones; stages on a rework route take exactly one task):</p>
            <pre className="small" data-testid="tf-plan-example">{HYBRID_EXAMPLE}</pre>
          </>}
        </details>
        <fieldset className="tf-limits">
          <legend>Limits</legend>
          <label className="tf-field"><span>Run at once</span><Num value={f.concurrency} onChange={(v) => set({ concurrency: v })} min={1} max={LIMITS.concurrency} label="Workers running at once" test="tf-force-concurrency" /><Err list={issues} path={`${fp}.concurrency`} /></label>
          <label className="tf-field"><span>Steps per run</span><Num value={f.budget} onChange={(v) => set({ budget: v })} min={1} max={LIMITS.budget} label="Steps per workflow run, including child workflows" test="tf-force-budget" /><Err list={issues} path={`${fp}.budget`} /></label>
          <label className="tf-field"><span>Tasks</span><Num value={f.maxTasks} onChange={(v) => set({ maxTasks: v })} min={1} max={LIMITS.maxTasks} label="Most tasks" test="tf-force-maxtasks" /><Err list={issues} path={`${fp}.maxTasks`} /></label>
          <label className="tf-field"><span>Attempts per task</span><Num value={f.maxAttempts} onChange={(v) => set({ maxAttempts: v })} min={1} max={LIMITS.maxAttempts} label="Attempts per task" test="tf-force-maxattempts" /><Err list={issues} path={`${fp}.maxAttempts`} /></label>
          <label className="tf-check"><input type="checkbox" checked={f.review} onChange={(e) => set({ review: e.target.checked })} data-testid="tf-force-review" /> I accept each submission myself <span className="small muted">(off: successful submissions are accepted automatically)</span></label>
          <label className="tf-check"><input type="checkbox" checked={f.failFast} onChange={(e) => set({ failFast: e.target.checked })} data-testid="tf-force-failfast" /> Stop the mission at the first failed task</label>
        </fieldset>
        </div>}
        {tab === "org" && <div className="tf-form" role="tabpanel" id="tf-fpanel-org" aria-labelledby="tf-ftab-org" data-testid="tf-fpanel-org">
        <div className="tf-org-head">
          <strong>Organisation</strong>
          <span className={`small ${total > LIMITS.totalSlots ? "error-text" : "muted"}`} data-testid="tf-slot-total">{total}/{LIMITS.totalSlots} slots</span>
          <span className="spacer" />
          <button type="button" className="btn small" onClick={() => addPool()} disabled={disabled} data-testid="tf-pool-add">+ Pool under the manager</button>
        </div>
        <Err list={issues} path={`${fp}.pools`} />
        <OrgChart force={f} tName={tName} sel={selP} setSel={setSelP} issues={issues} addPool={addPool} />
        <div className="tf-copy" data-testid="tf-copy">
          <span className="small">Copy a saved team</span>
          <select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)} aria-label="Task force to copy pools from" data-testid="tf-copy-from">
            <option value="">choose a task force…</option>
            {catalog.forces.filter((x) => x.pools.length).map((x) => <option key={x.id} value={x.id}>{x.name} ({x.pools.length} pools)</option>)}
          </select>
          <span className="small">under</span>
          <select value={copyParent} onChange={(e) => setCopyUnder(e.target.value)} aria-label="Copy the team under" data-testid="tf-copy-under">
            <option value="">the manager</option>
            {f.pools.map((p, i) => <option key={i} value={p.id}>{p.name}</option>)}
          </select>
          <button type="button" className="btn small" onClick={copyTeam} disabled={disabled || !source} data-testid="tf-copy-go">Copy</button>
        </div>
        {pool && <PoolForm key={f.id} draft={draft} sources={catalog.sources} force={f} pool={pool} index={poolIndex} templates={draft.templates} issues={issues} updPool={updPool} renamePool={renamePool} dupPool={dupPool} removePool={removePool} close={() => setSelP(null)} />}
        </div>}
        {tab === "flow" && <div className="tf-form" role="tabpanel" id="tf-fpanel-flow" aria-labelledby="tf-ftab-flow" data-testid="tf-fpanel-flow">
        <fieldset className="tf-field tf-flow-mode" data-testid="tf-force-mode">
          <legend>How missions are organised</legend>
          {([["manager", "The manager plans", "tasks planned for each objective"], ["workflow", "Team workflow", "the same stages every time, one task each"], ["hybrid", "Hybrid", "the manager plans tasks within the stages"]] as const).map(([v, l, d]) => (
            <label key={v} className="tf-check"><input type="radio" name={`mode-${f.id}`} checked={mode === v} onChange={() => setMode(v)} disabled={disabled} data-testid={`tf-force-mode-${v}`} /> {l} <span className="small muted">— {d}</span></label>
          ))}
          <span className="small muted" data-testid="tf-flow-explain" data-mode={mode}>{flowExplain(mode)}</span>
          {mode === "manager" && !!f.stages?.length && <span className="small warn" data-testid="tf-flow-dropped">The {f.stages.length} stages of the team workflow are kept until you save; saving with the manager planning drops them.</span>}
        </fieldset>
        {mode === "manager"
          ? <p className="small muted tf-empty" data-testid="tf-flow-off">Choose Team workflow or Hybrid to design the stages every mission goes through: who does each one, what it hands on and how its result is checked.</p>
          : <FlowEditor force={f} issues={issues} disabled={disabled} setMsg={setMsg} save={save} canSave={canSave}
              setStages={(g) => upd((x) => ({ ...x, stages: g(x.stages ?? []) }))} />}
        </div>}
      </section>
    </div>
  );
}

function ForceList({ draft, issues, sel, setSel, add, disabled }: { draft: Draft; issues: Issue[]; sel: string | null; setSel: (id: string) => void; add: () => void; disabled: boolean }) {
  return (
    <nav className="tf-list" aria-label="Task forces">
      <button type="button" className="btn small" onClick={add} disabled={disabled || !draft.templates.length} data-testid="tf-force-add">+ New task force</button>
      <ul>
        {draft.forces.map((x) => (
          <li key={x.id}>
            <button type="button" className={x.id === sel ? "active" : ""} aria-current={x.id === sel} onClick={() => setSel(x.id)} data-testid="tf-force-item" data-id={x.id} data-mode={orchestrationOf(x)}>
              <span>{x.name || "(unnamed)"}</span>
              {issuesAt(issues, `forces.${x.id}`).length > 0 && <span className="tf-dot" aria-label="has problems" title="Has problems" />}
              <span className="small muted">{x.pools.length} pool{x.pools.length === 1 ? "" : "s"} · {x.pools.reduce((n, p) => n + (p.max || 0), 0)} slots{orchestrationOf(x) === "workflow" ? ` · workflow of ${x.stages?.length ?? 0} stages` : orchestrationOf(x) === "hybrid" ? ` · hybrid, ${x.stages?.length ?? 0} stages` : ""}</span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function OrgChart({ force, tName, sel, setSel, issues, addPool }: { force: Force; tName: (id: string) => string; sel: string | null; setSel: (id: string | null) => void; issues: Issue[]; addPool: (parent?: string) => void }) {
  const depths = poolDepths(force.pools);
  const detached = force.pools.filter((p) => depths[p.id] === null);
  const at = new Map(force.pools.map((p, i) => [p, i]));
  const node = (p: Pool, seen: Set<string>): JSX.Element => {
    const kids = force.pools.filter((q) => q.reportsTo === p.id && !seen.has(q.id));
    const next = new Set(seen).add(p.id);
    const bad = issuesAt(issues, `forces.${force.id}.pools.${p.id}`).length > 0;
    return (
      <li key={at.get(p)}>
        <div className={`tf-node${sel === p.id ? " sel" : ""}${bad ? " bad" : ""}`} data-testid="tf-pool-node" data-id={p.id}>
          <button type="button" className="tf-node-main" onClick={() => setSel(sel === p.id ? null : p.id)} aria-expanded={sel === p.id} aria-label={`Pool ${p.name}`}>
            <strong>{p.name || "(unnamed)"}</strong>
            <span className="small muted">{tName(p.template)} · {p.min}–{p.max} slots, {p.concurrency} at once</span>
          </button>
          <div className="tf-slots" aria-label={`Slots of ${p.name}`}>
            {slotIds(p).map((s, i) => {
              const o = p.overrides?.[String(i + 1)];
              return <span key={s} className={`tf-slot${o ? " over" : ""}${i < p.min ? " kept" : ""}`} title={`${s}: ${o ? tName(o) : tName(p.template)}${i < p.min ? " (always staffed)" : ""}`} data-testid="tf-slot" data-slot={s}>{i + 1}{o ? ` · ${tName(o)}` : ""}</span>;
            })}
          </div>
          {(depths[p.id] ?? LIMITS.depth) < LIMITS.depth && <button type="button" className="btn small tf-node-add" onClick={() => addPool(p.id)} aria-label={`Add a pool under ${p.name}`} data-testid="tf-pool-add-under">+ under</button>}
        </div>
        {kids.length > 0 && <ul>{kids.map((k) => node(k, next))}</ul>}
      </li>
    );
  };
  return (
    <div className="tf-org" data-testid="tf-org">
      <ul>
        <li>
          <div className="tf-node manager" data-testid="tf-org-manager"><strong>Manager</strong><span className="small muted">{tName(force.manager)} · plans, reviews and reports</span></div>
          {force.pools.some((p) => !p.reportsTo) && <ul>{force.pools.filter((p) => !p.reportsTo).map((p) => node(p, new Set()))}</ul>}
        </li>
      </ul>
      {detached.length > 0 && (
        <div className="tf-detached" role="alert"><span className="small error-text">Not connected to the manager:</span>
          {detached.map((p) => <button key={at.get(p)} type="button" className="btn small" onClick={() => setSel(p.id)} data-testid="tf-pool-detached">{p.name}</button>)}
        </div>
      )}
    </div>
  );
}

/** An id typed freely and applied on Enter or leaving the field, only when valid and not taken (else it stays as it
    was, with the reason); Escape puts it back. Typing never renames anything half-way. */
export function IdInput({ value, taken, onCommit, what, test }: { value: string; taken: (id: string) => boolean; onCommit: (id: string) => void; what: string; test: string }) {
  const [text, setText] = useState(value);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setText(value); setErr(null); }, [value]);
  const commit = () => {
    const id = text.trim();
    if (id === value) { setErr(null); setText(value); return; }
    const why = !ID_RE.test(id) ? "An id uses letters, digits, - and _ (1–64)." : taken(id) ? `Another ${what} is "${id}".` : null;
    setErr(why && `${why} The id stays "${value}".`);
    if (why) setText(value); else onCommit(id);
  };
  return (
    <>
      <input value={text} maxLength={64} size={14} onChange={(e) => setText(e.target.value)} onBlur={commit} aria-label={`${what} id`} data-testid={test}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } else if (e.key === "Escape") { setText(value); setErr(null); } }} />
      {err && <span className="small error-text tf-err" role="alert" data-testid={`${test}-error`}>{err}</span>}
    </>
  );
}

function PoolForm({ draft, sources, force, pool, index, templates, issues, updPool, renamePool, dupPool, removePool, close }: {
  draft: Draft; sources?: Choice[];
  force: Force; pool: Pool; index: number; templates: Template[]; issues: Issue[]; updPool: (id: string, g: (p: Pool) => Pool) => void; renamePool: (index: number, id: string) => void;
  dupPool: (p: Pool) => void; removePool: (p: Pool) => void; close: () => void;
}) {

  const q = `forces.${force.id}.pools.${pool.id}`;
  const machines = useMachines();
  const roles = draft.roleResources ?? {};
  const set = (patch: Partial<Pool>) => updPool(pool.id, (p) => ({ ...p, ...patch }));
  const below = descendants(force.pools, pool.id);
  const parents = force.pools.filter((p) => p.id !== pool.id && !below.has(p.id));
  const setOverride = (slot: number, tid: string) => updPool(pool.id, (p) => {
    const o = { ...(p.overrides ?? {}) };
    if (tid) o[String(slot)] = tid; else delete o[String(slot)];
    return { ...p, overrides: o };
  });
  const stray = Object.keys({ ...pool.overrides, ...pool.slotResources }).filter((k) => Number(k) > pool.max || !/^[1-9]\d*$/.test(k));
  const slotCount = Number.isInteger(pool.max) ? Math.max(0, Math.min(pool.max, LIMITS.slots)) : 0;
  return (
    <section className="tf-pool" aria-label={`Pool ${pool.name}`} data-testid="tf-pool-form">
      <div className="tf-row">
        <strong className="grow">Pool</strong>
        <button type="button" className="btn small" onClick={close} aria-label="Close the pool">✕</button>
      </div>
      <div className="tf-row">
        <label className="tf-field grow"><span>Name</span><input value={pool.name} maxLength={LIMITS.name} onChange={(e) => set({ name: e.target.value })} data-testid="tf-pool-name" /><Err list={issues} path={`${q}.name`} /></label>
        <label className="tf-field"><span>Id (in slot ids)</span><IdInput value={pool.id} taken={(id) => force.pools.some((p, n) => n !== index && p.id === id)} onCommit={(id) => renamePool(index, id)} what="pool" test="tf-pool-id" /><Err list={issues} path={`${q}.id`} /></label>
      </div>
      <div className="tf-row">
        <label className="tf-field"><span>Worker template</span><TemplateSelect templates={templates} value={pool.template} onChange={(v) => set({ template: v })} label="Pool worker template" test="tf-pool-template" /><Err list={issues} path={`${q}.template`} /></label>
        <label className="tf-field"><span>Reports to</span>
          <select value={pool.reportsTo ?? ""} onChange={(e) => { const v = e.target.value; updPool(pool.id, (p) => { const { reportsTo: _r, ...rest } = p; return v ? { ...rest, reportsTo: v } : rest; }); }} data-testid="tf-pool-reports">
            <option value="">the manager</option>
            {parents.map((p, i) => <option key={i} value={p.id}>{p.name}</option>)}
          </select>
          <Err list={issues} path={`${q}.reportsTo`} />
        </label>
      </div>
      <div className="tf-row">
        <label className="tf-field"><span>Always staffed</span><Num value={pool.min} onChange={(v) => set({ min: v })} min={0} max={pool.max} label="Slots always staffed" test="tf-pool-min" /><Err list={issues} path={`${q}.min`} /></label>
        <label className="tf-field"><span>Slots</span><Num value={pool.max} onChange={(v) => set({ max: v })} min={1} max={LIMITS.slots} label="Slots" test="tf-pool-max" /><Err list={issues} path={`${q}.max`} /></label>
        <label className="tf-field"><span>At once</span><Num value={pool.concurrency} onChange={(v) => set({ concurrency: v })} min={1} max={pool.max} label="Working at once" test="tf-pool-concurrency" /><Err list={issues} path={`${q}.concurrency`} /></label>
      </div>
      <TargetsEditor pool={pool} path={q} issues={issues} set={(targets) => updPool(pool.id, (p) => {
        const { targets: _t, ...rest } = p;
        return targets.length ? { ...rest, targets } : rest;
      })} />
      <p className="small muted">Slots are filled when there is work for them. Give a slot another worker template to mix roles or workflows in one pool.</p>
      <div className="tf-overrides" data-testid="tf-overrides">
        {Array.from({ length: slotCount }, (_, i) => (
          <label key={i} className="tf-field"><span className="mono small">{pool.id}:{i + 1}</span>
            <TemplateSelect templates={templates} value={pool.overrides?.[String(i + 1)] ?? ""} onChange={(v) => setOverride(i + 1, v)} label={`Worker template of slot ${i + 1}`} test="tf-override" none="the pool's template" />
            <Err list={issues} path={`${q}.overrides.${i + 1}`} />
          </label>
        ))}
      </div>
      {Array.from({ length: slotCount }, (_, i) => {
        const n = i + 1, path = `${q}.slotResources.${n}`;
        const t = templates.find(x => x.id === (pool.overrides?.[n] ?? pool.template));
        if (!t) return null;
        const o = pool.slotResources?.[n];
        const update = (patch: ResourceOverride) => updPool(pool.id, (p) => {
          const next = { ...p.slotResources?.[n], ...patch };
          const { [n]: _old, ...rest } = p.slotResources ?? {};
          return { ...p, slotResources: next.add?.length || next.remove?.length ? { ...rest, [n]: next } : rest };
        });
        const effective = effectiveResources(roles, t, pool, n);
        return <details key={`${pool.id}:${n}`} data-testid="tf-slot-res" data-slot={n}>
          <summary>Slot {n} · {t.name} · Resources ({effective.length})</summary>
          <ResourceEditor scope="slot" slot={n} title={`Resources for ${pool.id}:${n}`} machines={machines} sources={sources} issues={issues}
            taken={() => taken(draft)} path={path} effectivePath={path} inherited={effectiveResources(roles, t)} effective={effective}
            own={o?.add ?? []} removed={o?.remove} setOwn={add => update({ add })} setRemoved={remove => update({ remove })} />
        </details>;
      })}
      {stray.length > 0 && (
        <div className="small error-text" role="alert">Overrides for slots beyond {pool.max}: {stray.join(", ")}.
          <button type="button" className="btn small" onClick={() => updPool(pool.id, (p) => ({ ...p, overrides: Object.fromEntries(Object.entries(p.overrides ?? {}).filter(([k]) => !stray.includes(k))), slotResources: Object.fromEntries(Object.entries(p.slotResources ?? {}).filter(([k]) => !stray.includes(k))) }))} data-testid="tf-override-prune">Drop them</button>
        </div>
      )}
      <div className="tf-row">
        <button type="button" className="btn small" onClick={() => dupPool(pool)} data-testid="tf-pool-duplicate">Duplicate pool</button>
        <button type="button" className="btn small danger" onClick={() => removePool(pool)} data-testid="tf-pool-remove">Remove pool</button>
      </div>
    </section>
  );
}

/** The Git checkouts a pool's tasks may work in. With any, every task of the pool names one (the only one is chosen
    by itself) and works in a worktree of it instead of its template's workspace. */
function TargetsEditor({ pool, path, issues, set }: { pool: Pool; path: string; issues: Issue[]; set: (targets: PoolTarget[]) => void }) {
  const list = pool.targets ?? [];
  const upd = (i: number, patch: Partial<PoolTarget>) => set(list.map((t, n) => (n === i ? { ...t, ...patch } : t)));
  const add = () => set([...list, { id: slug("repo", list.map((t) => t.id), "repo"), repo: "" }]);
  return (
    <fieldset className="tf-field tf-targets" data-testid="tf-targets">
      <legend>Git targets <span className="small muted">({list.length}/{LIMITS.targets})</span></legend>
      <span className="small muted">{list.length
        ? "Each task of this pool names one of these local checkouts and works in a Git worktree of it, on its own branch, instead of the template's workspace. With only one, tasks get it by themselves."
        : "None: tasks work in their template's workspace. Add the local Git checkouts this pool may change to have each task work in a worktree of one."}</span>
      {list.map((t, i) => (
        <div key={i} className="tf-row tf-target" data-testid="tf-target" data-index={i}>
          <label className="tf-field"><span>Id</span><input value={t.id} maxLength={64} size={12} onChange={(e) => upd(i, { id: e.target.value })} aria-label={`Target ${i + 1} id`} data-testid="tf-target-id" /><Err list={issues} path={`${path}.targets.${i}.id`} /></label>
          <label className="tf-field grow"><span>Checkout (absolute path)</span><input value={t.repo} onChange={(e) => upd(i, { repo: e.target.value })} placeholder="/home/me/src/project" aria-label={`Target ${i + 1} checkout`} data-testid="tf-target-repo" /><Err list={issues} path={`${path}.targets.${i}.repo`} /></label>
          <label className="tf-field"><span>Branch, tag or SHA</span><input value={t.revision ?? ""} maxLength={LIMITS.revision} size={14} onChange={(e) => upd(i, { revision: e.target.value })} placeholder="HEAD" aria-label={`Target ${i + 1} revision`} data-testid="tf-target-revision" /><Err list={issues} path={`${path}.targets.${i}.revision`} /></label>
          <button type="button" className="btn small danger" onClick={() => set(list.filter((_, n) => n !== i))} aria-label={`Remove target ${t.id || i + 1}`} data-testid="tf-target-remove">✕</button>
        </div>
      ))}
      <Err list={issues} path={`${path}.targets`} />
      <div className="tf-row"><button type="button" className="btn small" onClick={add} disabled={list.length >= LIMITS.targets} data-testid="tf-target-add">+ Git target</button></div>
    </fieldset>
  );
}

const emptySpec = (id: string, pool: Pool | undefined): Spec => {
  const target = autoTarget(pool);
  return { id, title: "", pool: pool?.id ?? "", dependsOn: [], criteria: "", ...(target ? { target } : {}) };
};

/** Whether a force's saved version differs from the draft (itself or a template it uses): a mission would not run
    what the designer shows. A force only in the draft is unsaved too. */
export function unsaved(fid: string, draft: Draft, saved: Draft): boolean {
  const s = saved.forces.find((f) => f.id === fid), d = draft.forces.find((f) => f.id === fid);
  if (!s || !d) return true;
  const used = (f: Force) => [f.manager, ...f.pools.flatMap((p) => [p.template, ...Object.values(p.overrides ?? {})])];
  const pick = (l: Template[], ids: string[]) => ids.map((id) => l.find((t) => t.id === id) ?? null);
  const ids = [...new Set([...used(s), ...used(d)])];
  const dr = normalizeRoleResources(draft.roleResources), sr = normalizeRoleResources(saved.roleResources);
  const revs = new Set([...draft.templates, ...saved.templates].filter((t) => ids.includes(t.id)).map((t) => t.role));
  if ([...revs].some((rev) => canonical(dr[rev] ?? []) !== canonical(sr[rev] ?? []))) return true;
  return keyOf({ templates: pick(draft.templates, ids).filter((t): t is Template => !!t), forces: [d] })
    !== keyOf({ templates: pick(saved.templates, ids).filter((t): t is Template => !!t), forces: [s] });
}

function Launch({ catalog, draft, missions, disabled, initial, pick, openMission, save, canSave, onLaunch }: {
  catalog: Catalog; draft: Draft; missions: ForceProps["missions"]; disabled: boolean; initial: string | null; pick: number; openMission: (id: string) => void;
  save: () => void; canSave: boolean; onLaunch: (fid: string, objective: string, tasks?: Spec[]) => Promise<boolean>;
}) {
  // the force chosen in the designer, even before it is saved (it is launchable once saved); else the first saved one
  const [picked, setFid] = useState(() => initial && draft.forces.some((f) => f.id === initial) ? initial : catalog.forces[0]?.id ?? "");
  const known = (id: string) => catalog.forces.some((f) => f.id === id) || draft.forces.some((f) => f.id === id);
  const fid = known(picked) ? picked : catalog.forces[0]?.id ?? "";
  // a force chosen in the designer is the one to launch next
  useEffect(() => { if (initial) setFid(initial); }, [initial, pick]);
  const choices = [...catalog.forces.map((f) => ({ id: f.id, label: `${f.name} (v${f.version})` })),
    ...draft.forces.filter((f) => !catalog.forces.some((x) => x.id === f.id)).map((f) => ({ id: f.id, label: `${f.name} (not saved yet)` }))];
  const [objective, setObjective] = useState("");
  const [mode, setMode] = useState<"plan" | "manual">("plan");
  const [tasks, setTasks] = useState<Spec[]>([]);
  const [json, setJson] = useState<string | null>(null);
  const [jsonErr, setJsonErr] = useState<string | null>(null);
  // the graph as it was made for you (the first empty task); anything else in it was written by hand
  const [auto, setAuto] = useState("[]");
  const force = catalog.forces.find((f) => f.id === fid) ?? null;
  const stale = !!fid && unsaved(fid, draft, catalog);
  // a team workflow makes its own tasks: nothing is planned by hand
  const orch = orchestrationOf(force ?? draft.forces.find((f) => f.id === fid));
  const manual = orch !== "workflow" && mode === "manual";
  const planIssues = force && manual ? validatePlan(tasks, force) : [];
  const editingJson = manual && json !== null;
  // a launch being written is unsaved work (the leave guards ask), apart from the catalog's edits
  // a hand-written task graph (or JSON being written) is kept whichever mode is on, until launched or discarded
  const manualWork = json !== null || (tasks.length > 0 && canonical(tasks) !== auto);
  const pending = objective.trim() !== "" || manualWork;
  useEffect(() => { setForceDirty(pending, "launch"); }, [pending]);
  const resetGraph = () => { setTasks([]); setAuto("[]"); setJson(null); setJsonErr(null); };
  const reset = () => { setObjective(""); setMode("plan"); resetGraph(); };
  const discard = async () => {
    if (!await confirmAction({ title: "Discard this launch?", confirmLabel: "Discard", danger: true,
      message: "The objective and the task graph written here are cleared. Saved task forces are not changed." })) return;
    reset(); setKept(null);
  };
  // what the form holds now, for a launch that answers after it was edited further
  const now = useRef({ fid, objective, mode, tasks, json });
  now.current = { fid, objective, mode, tasks, json };
  // after a launch: "edited" (edits made while it was on its way are kept), "manual" (manager planning was launched;
  // the hand-written graph, not sent, is kept)
  const [kept, setKept] = useState<null | "edited" | "manual">(null);
  const ok = !!force && objective.trim().length > 0 && !stale && (!manual || (!planIssues.length && !editingJson));
  const editTasks = (next: Spec[]) => { setKept(null); setTasks(next); };
  const chooseManual = () => {
    setMode("manual");
    if (tasks.length) return;
    const first = force && orch === "hybrid" ? stagePlan(force) : [emptySpec("task-1", force?.pools[0])];
    setTasks(first); setAuto(canonical(first));
  };
  const applyJson = () => {
    try { editTasks(parsePlan(json ?? "", force?.pools, force)); setJson(null); setJsonErr(null); }
    catch (e) { setJsonErr(e instanceof Error ? e.message : String(e)); }
  };
  const go = async () => {
    if (!force || !ok) return;
    const sent = now.current, sentManual = manual;
    const launched = await onLaunch(force.id, objective.trim(), sentManual ? tasks.map((t) => cleanSpec(pinned(t, force))) : undefined);
    if (!launched) return;
    // cleared only when it is still what was launched: edits made while it was on its way stay (still unsaved work)
    const c = now.current;
    if (c.fid !== sent.fid || c.objective !== sent.objective || c.mode !== sent.mode || c.tasks !== sent.tasks || c.json !== sent.json) setKept("edited");
    else if (!sentManual && manualWork) { setObjective(""); setKept("manual"); }
    else { reset(); setKept(null); }
  };
  const discardButton = pending && <button type="button" className="btn small" onClick={() => void discard()} disabled={disabled} data-testid="tf-launch-discard">Discard this launch…</button>;
  if (!choices.length) {
    return (
      <div className="tf-empty">
        <p className="muted">Make and save a task force first; then launch it here with an objective.</p>
        {pending && <p className="small muted" data-testid="tf-launch-orphan">A launch written earlier is still kept here (its objective or task graph).</p>}
        {discardButton}
      </div>
    );
  }
  return (
    <div className="tf-launch" data-testid="tf-launch">
      <section className="tf-form" aria-label="Launch a mission">
        <div className="tf-row">
          <label className="tf-field"><span>Task force</span>
            <select value={fid} onChange={(e) => { setFid(e.target.value); setKept(null); }} data-testid="tf-launch-force">
              {choices.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
            </select>
          </label>
          {force && <span className="small muted">{force.pools.length} pools · {force.concurrency} at once · {force.budget} steps per run · {force.review ? "you accept each submission" : "submissions are accepted automatically"}</span>}
        </div>
        {stale && (
          <div className="tf-banner warn" role="alert" data-testid="tf-launch-stale">{force ? "This task force has unsaved edits; save them to launch what you see." : "This task force is not saved yet; save it to launch it."}
            <button type="button" className="btn small" onClick={save} disabled={disabled || !canSave} data-testid="tf-launch-save">Save now</button>
          </div>
        )}
        <label className="tf-field"><span>Objective</span>
          <textarea rows={4} value={objective} onChange={(e) => { setObjective(e.target.value); setKept(null); }} placeholder="What the team should achieve, and what done looks like." data-testid="tf-launch-objective" />
        </label>
        {orch === "workflow" ? (
          <section className="tf-flow-preview" aria-label="Tasks of the team workflow" data-testid="tf-launch-flow">
            <strong className="small">Tasks</strong>
            <span className="small muted">This task force follows its team workflow: the mission does each stage once, as one task with the stage's id, in the order of the stages' dependencies. Nobody plans tasks; the manager only writes the summary.</span>
            {force && <ol>{stagePlan(force).map((t) => (
              <li key={t.id} data-testid="tf-launch-flow-task" data-id={t.id}><span className="mono">{t.id}</span> · {t.title || "(no title)"} <span className="small muted">({force.pools.find((p) => p.id === t.pool)?.name ?? t.pool}{t.dependsOn.length ? `, after ${t.dependsOn.join(", ")}` : ""})</span></li>
            ))}</ol>}
            {force && <FlowGraph force={force} test="tf-launch-flow-graph" />}
            {manualWork && <span className="small warn" data-testid="tf-launch-manual-unused">A hand-written task graph written earlier is kept but not sent: this task force makes its tasks from its stages.</span>}
          </section>
        ) : (
        <fieldset className="tf-field">
          <legend>Tasks</legend>
          <label className="tf-check"><input type="radio" name="tf-mode" checked={mode === "plan"} onChange={() => setMode("plan")} data-testid="tf-launch-mode-plan" /> The manager plans them{orch === "hybrid" ? ", within the stages" : ""}</label>
          <label className="tf-check"><input type="radio" name="tf-mode" checked={mode === "manual"} onChange={chooseManual} data-testid="tf-launch-mode-manual" /> I write the task graph</label>
          {orch === "hybrid" && <span className="small muted" data-testid="tf-launch-hybrid-note">A hybrid team workflow: every task names a stage of the force and works in its pool; each stage needs at least one task. Tasks wait for every task of the stages before theirs, and after the launch tasks are not added, cancelled or re-planned.</span>}
          {mode === "plan" && manualWork && <span className="small warn" data-testid="tf-launch-manual-unused">Your hand-written task graph{json !== null ? " (with JSON not used yet)" : ""} is kept but not sent while the manager plans; choose "I write the task graph" to launch it.</span>}
        </fieldset>
        )}
        {manual && force && (
          <PlanEditor force={force} tasks={tasks} onChange={editTasks} issues={planIssues} tools={
            <button type="button" className="btn small" onClick={() => { setJson(JSON.stringify({ tasks }, null, 2)); setJsonErr(null); }} disabled={json !== null} aria-expanded={json !== null} data-testid="tf-plan-json">Edit as JSON</button>
          }>
            {json !== null && (
              <div className="tf-field">
                <textarea rows={10} className="mono small" value={json} onChange={(e) => { setJson(e.target.value); setKept(null); }} aria-label="Task graph as JSON" data-testid="tf-plan-json-text" />
                {jsonErr && <span className="small error-text" role="alert">{jsonErr}</span>}
                <div className="tf-row">
                  <button type="button" className="btn small primary" onClick={applyJson} data-testid="tf-plan-json-apply">Use this</button>
                  <button type="button" className="btn small" onClick={() => { setJson(null); setJsonErr(null); }} data-testid="tf-plan-json-cancel">Cancel</button>
                  <span className="small muted">Use it or cancel it before launching.</span>
                </div>
              </div>
            )}
          </PlanEditor>
        )}
        <div className="tf-row">
          <button type="button" className="btn primary" onClick={() => void go()} disabled={disabled || !ok} data-testid="tf-launch-go">Launch mission</button>
          {discardButton}
          {kept === "edited" && <span className="small muted" data-testid="tf-launch-kept">Launched what was here when you clicked; your later edits are kept for another launch.</span>}
          {kept === "manual" && <span className="small muted" data-testid="tf-launch-kept">Launched with manager planning; your hand-written task graph was not sent and is kept here.</span>}
          {!objective.trim() ? <span className="small muted">Write the objective first.</span>
            : editingJson ? <span className="small muted" data-testid="tf-launch-json-pending">Use or cancel the JSON task graph first.</span> : null}
        </div>
      </section>
      {missions.length > 0 && (
        <aside className="tf-recent" aria-label="Recent missions" data-testid="tf-recent">
          <strong className="small">Recent missions</strong>
          <ul>
            {missions.slice(0, 6).map((m) => (
              <li key={m.id}><button type="button" className="link-btn" onClick={() => openMission(m.id)} data-testid="tf-recent-mission" data-id={m.id}>
                <span className="tf-recent-objective" title={m.objective}>{m.objective}</span>
                <span className={`small tf-status s-${m.status}`}>{m.status}</span>
                <span className="small muted">{m.forceName}</span>
              </button></li>
            ))}
          </ul>
        </aside>
      )}
    </div>
  );
}

/** The Git target of a task of `pool` ('' for none: only while the pool has none, or before one is chosen). */
export function TargetSelect({ pool, value, onChange, test, disabled }: { pool: Pick<Pool, "targets"> | undefined; value: string | undefined; onChange: (v: string | undefined) => void; test: string; disabled?: boolean }) {
  const list = pool?.targets ?? [];
  return (
    <select value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)} aria-label="Git target" data-testid={test} disabled={disabled}>
      <option value="">{list.length ? "choose…" : "none"}</option>
      {value && !list.some((x) => x.id === value) && <option value={value}>{value} (not a target of the pool)</option>}
      {list.map((x) => <option key={x.id} value={x.id}>{`${x.id} · ${x.repo}${x.revision ? ` @ ${x.revision}` : ""}`}</option>)}
    </select>
  );
}

/** Manual launches and agent proposals use the same editable task graph. */
export function PlanEditor({ force, tasks, onChange, issues: planIssues = validatePlan(tasks, force), tools, children }: {
  force: Force; tasks: Spec[]; onChange: (next: Spec[]) => void; issues?: Issue[]; tools?: React.ReactNode; children?: React.ReactNode;
}) {
  const orch = orchestrationOf(force);
  const stages = force.stages ?? [];
  const hybrid = orch === "hybrid";
  const updTask = (i: number, patch: Partial<Spec>) => onChange(tasks.map((t, n) => n === i ? { ...t, ...patch } : t));
  /** A task's fields a stage fixes: its pool, and its worker and target when the stage pins them. */
  const fromStage = (s: Stage | undefined): Partial<Spec> => {
    if (!s) return { stage: undefined };
    const target = s.target || autoTarget(force.pools.find((p) => p.id === s.pool));
    return { stage: s.id, pool: s.pool, worker: s.worker || undefined, target };
  };
  const addTask = () => {
    // hybrid: the first stage without a task yet, else the stage of the last task
    const st = hybrid ? stages.find((x) => !tasks.some((t) => t.stage === x.id)) ?? stages.find((x) => x.id === tasks[tasks.length - 1]?.stage) ?? stages[0] : undefined;
    const base = st ? st.id : `task-${tasks.length + 1}`;
    const t = emptySpec(slug(tasks.some((x) => x.id === base) ? `${base}-${tasks.length + 1}` : base, tasks.map((x) => x.id), "task"), force.pools[0]);
    onChange([...tasks, st ? { ...t, ...fromStage(st), criteria: st.criteria } : t]);
  };
  const fillFromStages = async () => {
    if (tasks.some((t) => t.title.trim() || t.criteria.trim()) && !await confirmAction({ title: "Replace the task graph?", confirmLabel: "Replace",
      message: "The tasks written here are replaced by one task per stage of the team workflow." })) return;
    onChange(stagePlan(force));
  };
  if (orch === "workflow") {
    return (
      <section className="tf-plan tf-flow-locked" aria-label="Task graph" data-testid="tf-plan-locked">
        <span className="small">This task force follows its team workflow: a mission does each of its {stages.length} stages once, as one task with the stage's id. Its tasks cannot be written or changed by hand; launch it from Launch a mission.</span>
        <ol className="small">{stagePlan(force).map((t) => <li key={t.id}><span className="mono">{t.id}</span> · {t.title || "(no title)"}</li>)}</ol>
      </section>
    );
  }
  const removeTask = (i: number) => {
    const gone = tasks[i].id;
    onChange(tasks.filter((_, n) => n !== i).map((t) => ({ ...t, dependsOn: t.dependsOn.filter((d) => d !== gone) })));
  };
  const renameTask = (i: number, id: string) => {
    const old = tasks[i].id;
    const unique = tasks.filter((t) => t.id === old).length === 1;
    onChange(tasks.map((t, n) => (n === i ? { ...t, id } : unique ? { ...t, dependsOn: t.dependsOn.map((d) => (d === old ? id : d)) } : t)));
  };
  return (
          <section className="tf-plan" aria-label="Task graph" data-testid="tf-plan">
            <div className="tf-row">
              <button type="button" className="btn small" onClick={addTask} disabled={tasks.length >= force.maxTasks} data-testid="tf-plan-add">+ Task</button>
              {hybrid && <button type="button" className="btn small" onClick={() => void fillFromStages()} disabled={!stages.length} data-testid="tf-plan-from-stages">One task per stage</button>}
              {tools}
              <span className="small muted">{tasks.length}/{force.maxTasks} tasks</span>
            </div>
            {hybrid && <span className="small muted" data-testid="tf-plan-hybrid-note">Each task does one stage of the team workflow ({stages.map((x) => x.id).join(", ")}) and works in that stage's pool; a stage may have several tasks, except on a rework chain (one each). A task waits for every task of the stages before its own; its own dependencies may only name tasks of its stage or of stages before it.</span>}
            {children}
            <Err list={planIssues} path="tasks" />
            <ol className="tf-tasks">
              {tasks.map((t, i) => {
                // what the task is given its stage (a hybrid task's absent pool, worker and target are the stage's)
                const eff = pinned(t, force);
                const pool = force.pools.find((p) => p.id === eff.pool);
                const st = hybrid && t.stage ? stages.find((x) => x.id === t.stage) : undefined;
                const fixed = (k: "pool" | "worker" | "target") => !!st?.[k] && eff[k] === st[k];
                return (
                  <li key={i} className="tf-task" data-testid="tf-plan-task">
                    <div className="tf-row">
                      <label className="tf-field"><span>Id</span><IdInput value={t.id} taken={(id) => tasks.some((x, n) => n !== i && x.id === id)} onCommit={(id) => renameTask(i, id)} what="task" test="tf-plan-id" /><Err list={planIssues} path={`tasks.${i}.id`} /></label>
                      {hybrid && (
                        <label className="tf-field"><span>Stage</span>
                          <select value={t.stage ?? ""} onChange={(e) => updTask(i, fromStage(stages.find((x) => x.id === e.target.value)))} data-testid="tf-plan-stage">
                            <option value="">choose…</option>
                            {t.stage && !stages.some((x) => x.id === t.stage) && <option value={t.stage}>{t.stage} (not a stage)</option>}
                            {stages.map((x) => <option key={x.id} value={x.id}>{x.id}{x.title ? ` · ${x.title.slice(0, 40)}` : ""}</option>)}
                          </select>
                          <Err list={planIssues} path={`tasks.${i}.stage`} />
                        </label>
                      )}
                      <label className="tf-field"><span>Pool</span>
                        <select value={eff.pool} disabled={fixed("pool")} title={fixed("pool") ? `Fixed by the stage ${st!.id}` : undefined} onChange={(e) => updTask(i, { pool: e.target.value, worker: undefined, target: autoTarget(force.pools.find((p) => p.id === e.target.value)) })} data-testid="tf-plan-pool">
                          <option value="">choose…</option>
                          {force.pools.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                        </select>
                        <Err list={planIssues} path={`tasks.${i}.pool`} />
                      </label>
                      <label className="tf-field"><span>Worker</span>
                        <select value={eff.worker ?? ""} onChange={(ev) => updTask(i, { worker: ev.target.value || undefined })} data-testid="tf-plan-worker" disabled={!pool || fixed("worker")} title={fixed("worker") ? `Fixed by the stage ${st!.id}` : undefined}>
                          <option value="">any free slot</option>
                          {eff.worker && !(pool && slotIds(pool).includes(eff.worker)) && <option value={eff.worker}>{eff.worker} (not a slot)</option>}
                          {pool && slotIds(pool).map((s) => <option key={s} value={s}>{s}</option>)}
                        </select>
                        <Err list={planIssues} path={`tasks.${i}.worker`} />
                      </label>
                      {(pool?.targets?.length || eff.target) && (
                        <label className="tf-field"><span>Git target</span>
                          <TargetSelect pool={pool} value={eff.target} onChange={(v) => updTask(i, { target: v })} test="tf-plan-target" disabled={fixed("target")} />
                          <Err list={planIssues} path={`tasks.${i}.target`} />
                        </label>
                      )}
                      <button type="button" className="btn small danger tf-task-remove" onClick={() => removeTask(i)} aria-label={`Remove task ${t.id}`} data-testid="tf-plan-remove">✕</button>
                    </div>
                    <label className="tf-field"><span>What to do</span><textarea rows={2} value={t.title} maxLength={LIMITS.title} onChange={(e) => updTask(i, { title: e.target.value })} data-testid="tf-plan-title" /><Err list={planIssues} path={`tasks.${i}.title`} /></label>
                    <label className="tf-field"><span>Acceptance criteria</span><textarea rows={2} value={t.criteria} maxLength={LIMITS.criteria} placeholder={st?.criteria ? `Empty: the stage's — ${st.criteria.slice(0, 80)}` : undefined} onChange={(ev) => updTask(i, { criteria: ev.target.value })} data-testid="tf-plan-criteria" /><Err list={planIssues} path={`tasks.${i}.criteria`} /></label>
                    {tasks.length > 1 && (
                      <fieldset className="tf-deps"><legend className="small">Depends on</legend>
                        {tasks.filter((_, n) => n !== i).map((d) => (
                          <label key={d.id} className="tf-check small"><input type="checkbox" checked={t.dependsOn.includes(d.id)} data-testid="tf-plan-dep" data-dep={d.id}
                            onChange={(e) => updTask(i, { dependsOn: e.target.checked ? [...t.dependsOn, d.id] : t.dependsOn.filter((x) => x !== d.id) })} /> {d.id || "(no id)"}</label>
                        ))}
                      </fieldset>
                    )}
                    <Err list={planIssues} path={`tasks.${i}.dependsOn`} />
                  </li>
                );
              })}
            </ol>
          </section>
  );
}
