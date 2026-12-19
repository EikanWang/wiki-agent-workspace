/* The team workflow of a task force (orchestration 'workflow' or 'hybrid'): its stages, their dependencies (all of
   them must be accepted first; stages without any start in parallel), what each stage's worker gets and delivers, its
   gates (evidence, approval, automatic retries) and its rework route back to an earlier stage. The stages are drawn
   with the Designer's own graph (GraphPreview) and edited in a properties form; a connection is made by choosing
   "Connect from" on a stage and then the stage that depends on it. Backend: studio/force_flow.py. */
import { useEffect, useMemo, useState, type DragEvent } from "react";
import { GraphPreview, type WDef } from "../NativeCanvas";
import type { Handler, NLayout, NNode, NRegistry, Route } from "../DataEditor";
import type { Msg } from "./common";
import { autoTarget, ID_RULE, LIMITS, orchestrationOf, targetIssue, type Force, type Orchestration, type Pool, type Spec, type Stage } from "./forceApi";
import { Err, IdInput, TargetSelect, type Issue } from "./ForceDesigner";
import "./ForceFlow.css";

const slotsOf = (p: Pool): string[] => Array.from({ length: Math.max(0, Math.min(p.max, LIMITS.slots)) }, (_, i) => `${p.id}:${i + 1}`);
const chars = (s: string | undefined) => [...(s ?? "").trim()].length;
const intIn = (v: number, lo: number, hi: number) => Number.isInteger(v) && v >= lo && v <= hi;
/** The most stages a force may have: one task each, within its task limit. */
export const maxStages = (f: Pick<Force, "maxTasks">) => Math.max(1, Math.min(LIMITS.stages, Number.isInteger(f.maxTasks) ? f.maxTasks : LIMITS.stages));

/** A stage as the server saves it (studio/force_flow.py): texts trimmed, dependencies once each, a pool's sole
    Git target implicit, `retries` always a number, no empty optional field or `approval: false`. */
export function cleanStage(s: Stage, pools: Pool[] = []): Stage {
  const { worker, target, input, output, evidence, approval, retries, rework, ...rest } = s;
  const text = (k: "input" | "output" | "evidence", v: string | undefined) => (v?.trim() ? { [k]: v.trim() } : {});
  const t = target || autoTarget(pools.find((p) => p.id === s.pool));
  return {
    ...rest, title: s.title.trim(), criteria: s.criteria.trim(), dependsOn: [...new Set(s.dependsOn)],
    ...(t ? { target: t } : {}), ...(worker ? { worker } : {}),
    ...text("input", input), ...text("output", output), ...text("evidence", evidence),
    ...(approval ? { approval: true } : {}), retries: retries ?? 0, ...(rework ? { rework } : {}),
  };
}
/** A force as it is saved: manager mode keeps neither the orchestration nor stages. */
export function cleanFlow(f: Force): Force {
  const { orchestration: _o, stages, ...rest } = f;
  const mode = orchestrationOf(f);
  return mode === "manager" ? rest : { ...rest, orchestration: mode, stages: (stages ?? []).map((x) => cleanStage(x, f.pools)) };
}

/** Every stage `id` waits for, directly or not. */
export function ancestors(stages: Pick<Stage, "id" | "dependsOn">[], id: string): Set<string> {
  const by = new Map(stages.map((s) => [s.id, s]));
  const out = new Set<string>();
  const todo = [...(by.get(id)?.dependsOn ?? [])];
  while (todo.length) {
    const d = todo.pop()!;
    if (out.has(d) || d === id) continue;
    out.add(d);
    todo.push(...(by.get(d)?.dependsOn ?? []));
  }
  return out;
}
/** The stages a failed `gate` sends back through its rework stage, in run order (the rework stage first): the
    rework stage, every stage after it that the gate waits for, and the gate (as the server's `segment`). */
export function reworkSegment(stages: Pick<Stage, "id" | "dependsOn" | "rework">[], gate: string): string[] {
  const g = stages.find((s) => s.id === gate);
  const start = g?.rework;
  if (!start) return [];
  const up = ancestors(stages, gate);
  const between = stages.filter((s) => s.id !== start && s.id !== gate && up.has(s.id) && ancestors(stages, s.id).has(start)).map((s) => s.id);
  const chain = [start, ...between, gate];
  const rank = new Map(chain.map((id) => [id, ancestors(stages, id).size]));
  return chain.sort((a, b) => rank.get(a)! - rank.get(b)!);
}
/** Why `gate`'s rework route is refused (null: it is fine), as the server's checks: the rework stage is one the gate
    waits for, the stages between run one after the other, and no other stage waits for one of them (the gate apart). */
export function reworkIssue(stages: Pick<Stage, "id" | "dependsOn" | "rework">[], gate: string): string | null {
  const g = stages.find((s) => s.id === gate);
  const start = g?.rework;
  if (!g || !start) return null;
  if (!stages.some((s) => s.id === start) || !ancestors(stages, gate).has(start))
    return `Stage ${gate} can return work only to a stage it depends on, directly or not.`;
  const chain = reworkSegment(stages, gate);
  for (let i = 0; i + 1 < chain.length; i++)
    if (!ancestors(stages, chain[i + 1]).has(chain[i]))
      return `Stage ${gate} returns work to ${start}, but ${chain[i]} and ${chain[i + 1]} run in parallel between them; a rework covers a linear sequence of stages only.`;
  const inside = new Set(chain);
  for (const s of stages) {
    if (inside.has(s.id)) continue;
    const leaked = s.dependsOn.filter((d) => inside.has(d) && d !== gate);
    if (leaked.length) return `Stage ${gate} returns work to ${start}, but stage ${s.id} also depends on ${leaked.join(", ")} and may already run; a rework covers a linear sequence of stages only.`;
  }
  return null;
}

/** Everything Save would be refused for in a force's team workflow (paths `forces.<id>.stages[.<index>.<field>]`). */
export function stageIssues(f: Force): Issue[] {
  const out: Issue[] = [];
  const mode = orchestrationOf(f);
  if (mode === "manager") return out;
  const p = `forces.${f.id}.stages`;
  const add = (path: string, message: string) => out.push({ path, message });
  const stages = f.stages ?? [];
  const most = maxStages(f);
  if (!stages.length) add(p, "Add at least one stage.");
  if (stages.length > most) add(p, `At most ${most} stages (one task each, within ${LIMITS.stages} and the force's task limit); now ${stages.length}.`);
  const ids = new Set<string>();
  stages.forEach((s, i) => {
    const q = `${p}.${i}`;
    if (!ID_RULE.test(s.id)) add(`${q}.id`, "The id may use letters, digits, - and _ (1–64).");
    else if (ids.has(s.id)) add(`${q}.id`, "Another stage has this id.");
    ids.add(s.id);
    if (!s.title.trim()) add(`${q}.title`, "Say what this stage does.");
    if (s.title.length > LIMITS.title) add(`${q}.title`, `At most ${LIMITS.title} characters.`);
    if (s.criteria.length > LIMITS.criteria) add(`${q}.criteria`, `At most ${LIMITS.criteria} characters.`);
    for (const k of ["input", "output", "evidence"] as const) if (chars(s[k]) > LIMITS.artifact) add(`${q}.${k}`, `At most ${LIMITS.artifact} characters.`);
    const pool = f.pools.find((x) => x.id === s.pool);
    if (!pool) add(`${q}.pool`, "Choose the pool that does this stage.");
    else {
      if (s.worker && !slotsOf(pool).includes(s.worker)) add(`${q}.worker`, "This worker is not a slot of the pool.");
      const list = pool.targets ?? [];
      // hybrid: no target lets the manager choose one of the pool's targets
      const ti = mode === "hybrid" && !s.target ? null : targetIssue(pool, s.target);
      if (ti) add(`${q}.target`, ti === "Choose the Git target this task works in." ? `This pool has ${list.length} Git targets: choose the one this stage works in.` : ti);
    }
    const r = s.retries ?? 0;
    const top = Math.max(0, (Number.isInteger(f.maxAttempts) ? f.maxAttempts : 1) - 1);
    if (!intIn(r, 0, top)) add(`${q}.retries`, `A whole number 0–${top} (the force allows ${f.maxAttempts} attempts per task).`);
  });
  stages.forEach((s, i) => {
    for (const d of new Set(s.dependsOn)) {
      if (d === s.id) add(`${p}.${i}.dependsOn`, "A stage cannot depend on itself.");
      else if (!ids.has(d)) add(`${p}.${i}.dependsOn`, `It depends on "${d}", which is not a stage.`);
    }
  });
  const done = new Set<string>();
  for (let grew = true; grew;) {
    grew = false;
    for (const s of stages) if (!done.has(s.id) && s.dependsOn.every((d) => done.has(d) || !ids.has(d) || d === s.id)) { done.add(s.id); grew = true; }
  }
  const looped = done.size < ids.size;
  if (looped) add(p, `The dependencies loop: ${stages.filter((s) => !done.has(s.id)).map((s) => s.id).join(", ")}.`);
  stages.forEach((s, i) => {
    if (!s.rework) return;
    const q = `${p}.${i}.rework`;
    if (!ID_RULE.test(s.rework)) add(q, "The id may use letters, digits, - and _ (1–64).");
    else if (s.rework === s.id || !ids.has(s.rework)) add(q, `Stage ${s.id} can return work only to a stage it depends on, directly or not.`);
    else if (!looped) { const why = reworkIssue(stages, s.id); if (why) add(q, why); }
  });
  return out;
}

/** The tasks a workflow force's mission is made of: one per stage, with the stage's id (what the server makes). */
export function stagePlan(f: Force): Spec[] {
  return (f.stages ?? []).map((s) => {
    const target = s.target || autoTarget(f.pools.find((p) => p.id === s.pool));
    return { id: s.id, title: s.title.trim(), pool: s.pool, dependsOn: [...s.dependsOn], criteria: s.criteria, stage: s.id,
      ...(s.worker ? { worker: s.worker } : {}), ...(target ? { target } : {}) };
  });
}

/** A hybrid task with what its stage fixes where it says nothing: the stage's pool, its pinned worker and target
    (or the pool's sole target). An explicit different value is kept, for validation to refuse. */
export function pinned(t: Spec, f: Force): Spec {
  if (orchestrationOf(f) !== "hybrid" || !t.stage) return t;
  const s = (f.stages ?? []).find((x) => x.id === t.stage);
  if (!s) return t;
  const pool = t.pool || s.pool;
  const worker = t.worker || s.worker;
  const target = t.target || s.target || (pool === s.pool ? autoTarget(f.pools.find((p) => p.id === pool)) : undefined);
  return { ...t, pool, ...(worker ? { worker } : {}), ...(target ? { target } : {}) };
}

/** What a hand-written task graph breaks of a structured force's workflow (null: a manager force, nothing to add). */
export function stagePlanIssues(tasks: Spec[], f: Force): Issue[] | null {
  const mode = orchestrationOf(f);
  if (mode === "manager") return null;
  const out: Issue[] = [];
  const add = (path: string, message: string) => out.push({ path, message });
  const stages = f.stages ?? [];
  if (mode === "workflow") {
    const want = new Map(stagePlan(f).map((t) => [t.id, t]));
    // only an absent stage, pool, worker or target takes the stage's (as the server)
    const same = (a: Spec, b: Spec) => a.title.trim() === b.title.trim() && (a.pool || b.pool) === b.pool && a.criteria.trim() === b.criteria.trim()
      && (a.worker || b.worker || "") === (b.worker ?? "") && (a.target || b.target || "") === (b.target ?? "") && (a.stage || b.stage) === b.stage
      && [...new Set(a.dependsOn)].sort().join("\n") === [...b.dependsOn].sort().join("\n");
    if (tasks.length !== want.size || tasks.some((t) => !want.has(t.id) || !same(t, want.get(t.id)!)))
      add("tasks", "This task force follows its team workflow: its tasks are made from the stages, one each, and cannot be planned by hand.");
    return out;
  }
  const by = new Map(stages.map((s) => [s.id, s]));
  const stageOf = new Map(tasks.map((t) => [t.id, t.stage ?? ""]));
  const count = new Map<string, number>();
  tasks.forEach((t, i) => {
    const q = `tasks.${i}`;
    const s = t.stage ? by.get(t.stage) : undefined;
    if (!t.stage) { add(`${q}.stage`, "Choose the stage this task does."); return; }
    if (!s) { add(`${q}.stage`, `"${t.stage}" is not a stage of this task force.`); return; }
    count.set(s.id, (count.get(s.id) ?? 0) + 1);
    if (t.pool && t.pool !== s.pool) add(`${q}.pool`, `Stage "${s.id}" is done by the pool "${s.pool}".`);
    if (s.worker && t.worker && t.worker !== s.worker) add(`${q}.worker`, `Stage "${s.id}" is pinned to ${s.worker}.`);
    if (s.target && t.target && t.target !== s.target) add(`${q}.target`, `Stage "${s.id}" works in the Git target "${s.target}".`);
    const before = ancestors(stages, s.id);
    for (const d of t.dependsOn) {
      const ds = stageOf.get(d);
      if (ds === undefined || !ds || ds === s.id || before.has(ds)) continue;
      add(`${q}.dependsOn`, `It depends on "${d}" of stage "${ds}", which is not stage "${s.id}" or a stage before it.`);
    }
  });
  for (const s of stages) if (!count.get(s.id)) add("tasks", `Stage "${s.id}" has no task: each stage needs at least one.`);
  for (const s of stages) {
    if (!s.rework || reworkIssue(stages, s.id)) continue;
    for (const id of reworkSegment(stages, s.id)) {
      const n = count.get(id) ?? 0;
      if (n > 1) add("tasks", `Stage ${s.id} returns work to ${s.rework}, so stage ${id} on the way needs exactly one task (it has ${n}).`);
    }
  }
  return out;
}

const EXPLAIN: Record<Orchestration, string> = {
  manager: "The manager plans the tasks of each mission, can add tasks and decide on retries, and writes the summary.",
  workflow: "Each mission does every stage below, once, in this order: a stage starts when all the stages it depends on are accepted; stages with no dependency start in parallel. The manager plans nothing and only writes the summary. Missions cannot add, cancel or re-plan tasks; you can retry, accept, revise, pause, resume or cancel.",
  hybrid: "The manager (or you, with a hand-written graph) plans one or more tasks for each stage below, in the stage's pool. Tasks wait for every task of the stages before theirs, and stage gates (evidence, approval, retries, rework) apply to each. Missions cannot add, cancel or re-plan tasks afterwards.",
};
export const flowExplain = (m: Orchestration) => EXPLAIN[m];

/** A short description of a stage's gates, as the graph and list show it. */
export function gatesOf(s: Stage): string[] {
  return [s.input ? "input" : "", s.output ? "output" : "", s.evidence ? "evidence" : "", s.approval ? "approval" : "",
    s.retries ? `${s.retries} ${s.retries === 1 ? "retry" : "retries"}` : "", s.rework ? `rework → ${s.rework}` : ""].filter(Boolean);
}

const dict = <T,>(): Record<string, T> => Object.create(null) as Record<string, T>;
/** The outcome ports an edited graph gives every stage: drag `then` onto the stage that waits for this one, `REWORK`
    onto the earlier stage a failed check returns the work to. */
export const THEN = "then", REWORK = "REWORK";
/** The stages as a definition the Designer's graph draws: a card per stage, an arrow per dependency, a ↺ arrow per
    rework route. Nothing of it is saved or run. `editing` adds the ports a wire starts from. */
export function flowDefinition(f: Force, editing = false): { def: WDef; reg: NRegistry } {
  const stages = f.stages ?? [];
  const ids = new Set(stages.map((s) => s.id));
  const handlers: Handler[] = [];
  // stage ids are the graph's keys: dictionaries without a prototype, so ids like "constructor" are plain keys
  const nodes = dict<NNode>();
  for (const s of stages) {
    if (!s.id || Object.prototype.hasOwnProperty.call(nodes, s.id)) continue;
    const pool = f.pools.find((p) => p.id === s.pool);
    const next = dict<Route>();
    for (const d of stages.filter((x) => x.dependsOn.includes(s.id) && x.id !== s.id)) next[`→ ${d.id}`] = d.id;
    if (s.rework && ids.has(s.rework) && s.rework !== s.id) next[REWORK] = { repeat: s.rework };
    const who = [pool?.name ?? (s.pool ? `${s.pool} (gone)` : "no pool"), s.worker, s.target ? `@${s.target}` : ""].filter(Boolean).join(" ");
    const outcomes = editing ? [THEN, ...(s.dependsOn.length ? [REWORK] : [])] : undefined;
    handlers.push({ name: `stage:${s.id}`, kind: "agent", title: who, ...(outcomes ? { outcomes } : {}) });
    const gates = gatesOf(s).filter((g) => !g.startsWith("rework"));
    if (gates.length) handlers.push({ name: `gates:${s.id}`, kind: "agent", title: gates.join(" · ") });
    nodes[s.id] = { kind: "agent", handler: `stage:${s.id}`, ...(gates.length ? { role: `gates:${s.id}` } : {}), next };
  }
  return {
    def: { schemaVersion: 4, id: f.name || f.id, registry: "task-force", entry: "", data: dict(), nodes },
    reg: { release: "task-force", digest: "", family: "task-force", types: {}, principals: {}, handlers },
  };
}

/** The team workflow drawn read-only (a launch preview, a mission's stages), or with `onWire` the editor's graph: a
    stage's outcome port dragged onto another stage is reported. */
export function FlowGraph({ force, sel = null, onSel, onWire, test = "tf-flow-graph" }: { force: Force; sel?: string | null; onSel?: (id: string | null) => void;
  onWire?: (from: { node: string; outcome: string }, to: string | null) => void; test?: string }) {
  const editing = !!onWire;
  const { def, reg } = useMemo(() => flowDefinition(force, editing), [force, editing]);
  const layout = useMemo((): NLayout => ({ nodes: dict(), data: dict() }), []);
  return (
    <div className="tf-flow-graph" data-testid={test} data-editing={editing ? "true" : "false"} aria-label={`Team workflow of ${force.name}: ${(force.stages ?? []).length} stages; arrows go from a stage to the stages that wait for it`}>
      <GraphPreview def={def} reg={reg} layout={layout} sel={sel} onSel={(k) => onSel?.(k)} onWire={onWire} />
    </div>
  );
}

const POOL_DRAG = "tf-pool:";

const newStageId = (stages: Stage[]) => {
  const used = new Set(stages.map((s) => s.id));
  for (let n = stages.length + 1; ; n++) if (!used.has(`stage-${n}`)) return `stage-${n}`;
};
/** A first stage for each pool (in order, one after the other) when a force turns to a team workflow. */
export function seedStages(f: Force): Stage[] {
  const out: Stage[] = [];
  for (const p of f.pools.slice(0, maxStages(f))) {
    const target = autoTarget(p);
    out.push({ id: newStageId(out), title: p.name, pool: p.id, dependsOn: out.length ? [out[out.length - 1].id] : [], criteria: "", ...(target ? { target } : {}) });
  }
  if (!out.length) out.push({ id: "stage-1", title: "", pool: "", dependsOn: [], criteria: "" });
  return out;
}

/** The editor of a force's team workflow: the graph, a list of the stages and the selected stage's properties. */
export function FlowEditor({ force, issues, disabled, setStages, setMsg, save, canSave }: {
  force: Force; issues: Issue[]; disabled: boolean; setStages: (f: (l: Stage[]) => Stage[]) => void; setMsg: (m: Msg) => void;
  save: () => void; canSave: boolean;
}) {
  const stages = force.stages ?? [];
  const mode = orchestrationOf(force);
  const [sel, setSel] = useState<string | null>(stages[0]?.id ?? null);
  const [from, setFrom] = useState<string | null>(null);
  useEffect(() => { setSel(force.stages?.[0]?.id ?? null); setFrom(null); }, [force.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // a stage gone (a discarded draft, a removal elsewhere) is neither selected nor the start of a connection
  // (functional updates: they check the latest selection, e.g. the first stage just chosen for another force)
  const stageKey = stages.map((s) => s.id).join("\n");
  useEffect(() => {
    const has = (id: string | null) => !!id && stages.some((s) => s.id === id);
    setFrom((x) => (x && !has(x) ? null : x));
    setSel((x) => (x && !has(x) ? null : x));
  }, [stageKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const index = stages.findIndex((s) => s.id === sel);
  const stage = index >= 0 ? stages[index] : null;
  const p = `forces.${force.id}.stages`;
  const most = maxStages(force);
  const bad = (i: number) => issues.some((x) => x.path.startsWith(`${p}.${i}.`));
  const upd = (i: number, patch: Partial<Stage>) => setStages((l) => l.map((s, n) => (n === i ? { ...s, ...patch } : s)));

  /** A new stage done by `poolId` (default: the selected stage's pool) that waits for `after` (default: the selected
      stage; null: it starts at once). */
  const add = (poolId?: string, after: string | null | undefined = stage?.id) => {
    if (stages.length >= most) { setMsg({ text: `At most ${most} stages.`, error: true }); return; }
    const id = newStageId(stages);
    const pool = force.pools.find((x) => x.id === (poolId ?? stage?.pool)) ?? force.pools[0];
    const target = autoTarget(pool);
    const deps = after && stages.some((x) => x.id === after) ? [after] : [];
    setStages((l) => [...l, { id, title: "", pool: pool?.id ?? "", dependsOn: deps, criteria: "", ...(target ? { target } : {}) }]);
    setSel(id);
    setMsg({ text: `Added the stage ${id} for ${pool?.name ?? "no pool"}${deps.length ? `, after ${deps[0]}` : ", starting at once"}.` });
  };
  /** A failed check of `gate` returns the work to `to` (or no longer does, when it already did). */
  const setRework = (gate: string, to: string) => {
    const g = stages.find((x) => x.id === gate);
    if (!g) return;
    if (g.rework === to) {
      setStages((l) => l.map((x) => { if (x.id !== gate) return x; const { rework: _r, ...rest } = x; return rest; }));
      setMsg({ text: `${gate} no longer returns work to ${to}.` });
      return;
    }
    if (!ancestors(stages, gate).has(to)) { setMsg({ text: `${gate} can return work only to a stage it waits for, directly or not.`, error: true }); return; }
    setStages((l) => l.map((x) => (x.id === gate ? { ...x, rework: to } : x)));
    setMsg({ text: `On a REWORK line ${gate} now returns the work to ${to}.` });
  };
  /** `was` waits for `src` no more and `to` does instead (an existing arrow dragged onto another stage). */
  const reroute = (src: string, was: string, to: string) => {
    const t = stages.find((x) => x.id === to);
    if (!t) return;
    if (!t.dependsOn.includes(src) && ancestors(stages, src).has(to)) { setMsg({ text: `${to} cannot wait for ${src}: ${src} already waits for ${to}.`, error: true }); return; }
    setStages((l) => l.map((x) => (x.id === was ? { ...x, dependsOn: x.dependsOn.filter((d) => d !== src) }
      : x.id === to && !x.dependsOn.includes(src) ? { ...x, dependsOn: [...x.dependsOn, src] } : x)));
    setMsg({ text: t.dependsOn.includes(src) ? `${was} no longer waits for ${src}; ${to} already did.` : `${to} now waits for ${src} instead of ${was}.` });
  };
  const wire = (w: { node: string; outcome: string }, to: string | null) => {
    if (disabled || !to || to === w.node || !stages.some((x) => x.id === to)) return;
    const was = w.outcome.startsWith("→ ") ? w.outcome.slice(2) : null;
    if (w.outcome === REWORK) setRework(w.node, to);
    else if (was && stages.some((x) => x.id === was && x.dependsOn.includes(w.node))) { if (was !== to) reroute(w.node, was, to); }
    else connect(w.node, to);
  };
  const drop = (e: DragEvent) => {
    const data = e.dataTransfer.getData("text/plain");
    if (disabled || !data.startsWith(POOL_DRAG)) return;
    e.preventDefault();
    // onto a stage's card in the graph or its row in the list: the new stage waits for it
    const hit = (e.target as Element).closest?.('[data-testid="dat-op"], [data-testid="tf-flow-stage"]');
    const on = hit?.getAttribute("data-node") ?? hit?.getAttribute("data-id") ?? null;
    add(data.slice(POOL_DRAG.length), on);
  };
  const duplicate = (s: Stage) => {
    const used = new Set(stages.map((x) => x.id));
    let id = `${s.id}-copy`.slice(0, 60);
    for (let n = 2; used.has(id); n++) id = `${s.id.slice(0, 56)}-copy-${n}`;
    // a copy runs in parallel with its original: it waits for the same stages, and nothing sends work back to it
    const { rework: _r, ...rest } = s;
    setStages((l) => [...l, { ...rest, id, dependsOn: [...s.dependsOn] }]);
    setSel(id);
  };
  const remove = (s: Stage) => {
    setStages((l) => l.filter((x) => x.id !== s.id).map((x) => {
      const deps = x.dependsOn.filter((d) => d !== s.id);
      // a removed stage's dependents keep waiting for what it waited for
      const kept = x.dependsOn.includes(s.id) ? [...deps, ...s.dependsOn.filter((d) => !deps.includes(d) && d !== x.id)] : deps;
      const { rework, ...rest } = x;
      return rework && rework !== s.id ? { ...rest, rework, dependsOn: kept } : { ...rest, dependsOn: kept };
    }));
    setSel(null); setFrom(null);
    setMsg({ text: `Removed the stage ${s.id}; the stages that waited for it now wait for what it waited for.` });
  };
  const rename = (i: number, id: string) => {
    const old = stages[i].id;
    setStages((l) => l.map((x, n) => ({ ...x, ...(n === i ? { id } : {}), dependsOn: x.dependsOn.map((d) => (d === old ? id : d)), ...(x.rework === old ? { rework: id } : {}) })));
    setSel(id);
    if (from === old) setFrom(id);
  };
  /** `to` waits for `src` (or no longer does, when it already did). */
  const connect = (src: string, to: string) => {
    setFrom(null);
    if (!stages.some((x) => x.id === src)) { setMsg({ text: `The stage ${src} no longer exists; choose a stage and connect again.`, error: true }); return; }
    if (src === to) { setMsg({ text: "Choose another stage: a stage cannot depend on itself.", error: true }); return; }
    const t = stages.find((x) => x.id === to);
    if (!t) { setMsg({ text: `The stage ${to} no longer exists.`, error: true }); return; }
    if (t.dependsOn.includes(src)) {
      setStages((l) => l.map((x) => (x.id === to ? { ...x, dependsOn: x.dependsOn.filter((d) => d !== src) } : x)));
      setMsg({ text: `${to} no longer waits for ${src}.` });
      return;
    }
    if (ancestors(stages, src).has(to)) { setMsg({ text: `${to} cannot wait for ${src}: ${src} already waits for ${to}.`, error: true }); return; }
    setStages((l) => l.map((x) => (x.id === to ? { ...x, dependsOn: [...x.dependsOn, src] } : x)));
    setMsg({ text: `${to} now waits for ${src}.` });
  };
  const pick = (id: string | null) => {
    if (from && id) { connect(from, id); return; }
    setSel(id);
  };
  const pool = stage ? force.pools.find((x) => x.id === stage.pool) : undefined;
  const before = stage ? ancestors(stages, stage.id) : new Set<string>();
  const after = stage ? new Set(stages.filter((x) => ancestors(stages, x.id).has(stage.id)).map((x) => x.id)) : new Set<string>();
  const top = Math.max(0, (Number.isInteger(force.maxAttempts) ? force.maxAttempts : 1) - 1);
  return (
    <section className="tf-flow" aria-label="Team workflow" data-testid="tf-flow" data-mode={mode}>
      <div className="tf-row tf-flow-bar">
        <strong>Team workflow</strong>
        <span className={`small ${stages.length > most ? "error-text" : "muted"}`} data-testid="tf-flow-count">{stages.length}/{most} stages</span>
        <span className="spacer" />
        <button type="button" className="btn small" onClick={() => add()} disabled={disabled || stages.length >= most} data-testid="tf-flow-add">+ Stage{stage ? " after the selected" : ""}</button>
        {!from && <button type="button" className="btn small" onClick={() => stage && setFrom(stage.id)} disabled={disabled || !stage || stages.length < 2} data-testid="tf-flow-connect"
          title="Then choose the stage that waits for the selected one (choose a connected one to remove the connection)">Connect from {stage ? stage.id : "the selected stage"}…</button>}
        <button type="button" className="btn small primary" onClick={save} disabled={disabled || !canSave} data-testid="tf-flow-save">Save</button>
      </div>
      {from && (
        <div className="tf-banner tf-flow-connecting" role="status" data-testid="tf-flow-connecting" data-from={from}>
          Choose the stage that waits for <strong>{from}</strong>, in the graph or the list (one already waiting for it is disconnected).
          <button type="button" className="btn small" onClick={() => setFrom(null)} data-testid="tf-flow-connect-cancel">Cancel</button>
        </div>
      )}
      <Err list={issues} path={p} />
      <div className="tf-flow-body">
        <div className="tf-flow-palette" role="group" aria-label="Pools: Enter adds a stage for the pool, or drag the pool onto the graph" data-testid="tf-flow-palette">
          <strong className="small">Add a stage for</strong>
          {force.pools.map((x) => (
            <button key={x.id} type="button" className="btn small ncv-stencil" draggable={!disabled && stages.length < most} disabled={disabled || stages.length >= most}
              title={`A stage done by ${x.name}${stage ? `, after ${stage.id}` : ""}. Drag onto the graph to start at once, or onto a stage to wait for it.`}
              onDragStart={(e) => { e.dataTransfer.setData("text/plain", `${POOL_DRAG}${x.id}`); e.dataTransfer.effectAllowed = "copy"; }}
              onClick={() => add(x.id)} data-testid="tf-flow-pool-stencil" data-pool={x.id}>＋ {x.name}</button>
          ))}
          {!force.pools.length && <span className="small muted">Add pools in Organisation first.</span>}
          <p className="small muted tf-flow-hint">Drag a stage's <strong>{THEN}</strong> ▸ onto the stage that waits for it (again to disconnect), an arrow's <strong>→</strong> ▸ onto another stage to move it, and <strong>{REWORK}</strong> ▸ onto the earlier stage a failed check returns the work to.</p>
        </div>
        <div className="tf-flow-canvas" onDragOver={(e) => { if (!disabled && e.dataTransfer.types.includes("text/plain")) e.preventDefault(); }} onDrop={drop} data-testid="tf-flow-drop">
          <FlowGraph force={force} sel={sel} onSel={pick} onWire={disabled ? undefined : wire} />
          <ol className="tf-flow-list" aria-label="Stages">
            {stages.map((s, i) => (
              <li key={i}>
                <button type="button" className={s.id === sel ? "active" : ""} aria-current={s.id === sel} onClick={() => pick(s.id)} data-testid="tf-flow-stage" data-id={s.id} data-bad={bad(i) ? "true" : "false"}>
                  <span className="mono">{s.id}</span>
                  {bad(i) && <span className="tf-dot" aria-label="has problems" title="Has problems" />}
                  <span className="small">{s.title || "(no title)"}</span>
                  <span className="small muted">{force.pools.find((x) => x.id === s.pool)?.name ?? "no pool"}{s.dependsOn.length ? ` · after ${s.dependsOn.join(", ")}` : " · starts at once"}{gatesOf(s).length ? ` · ${gatesOf(s).join(" · ")}` : ""}</span>
                </button>
              </li>
            ))}
          </ol>
        </div>
        {!stage ? <p className="small muted tf-empty">Choose a stage in the graph or the list to edit it.</p> : (
          <section className="tf-flow-form" aria-label={`Stage ${stage.id}`} data-testid="tf-flow-stage-form" data-id={stage.id}>
            <div className="tf-row">
              <strong className="grow">Stage</strong>
              <button type="button" className="btn small" onClick={() => setSel(null)} aria-label="Close the stage" data-testid="tf-flow-close">✕</button>
            </div>
            <div className="tf-row">
              <label className="tf-field"><span>Id (the task's id)</span><IdInput value={stage.id} taken={(id) => stages.some((x, n) => n !== index && x.id === id)} onCommit={(id) => rename(index, id)} what="stage" test="tf-flow-id" /><Err list={issues} path={`${p}.${index}.id`} /></label>
              <label className="tf-field"><span>Pool</span>
                <select value={stage.pool} onChange={(e) => upd(index, { pool: e.target.value, worker: undefined, target: autoTarget(force.pools.find((x) => x.id === e.target.value)) })} data-testid="tf-flow-pool">
                  <option value="">choose…</option>
                  {stage.pool && !force.pools.some((x) => x.id === stage.pool) && <option value={stage.pool}>{stage.pool} (gone)</option>}
                  {force.pools.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
                <Err list={issues} path={`${p}.${index}.pool`} />
              </label>
              <label className="tf-field"><span>Worker</span>
                <select value={stage.worker ?? ""} onChange={(e) => upd(index, { worker: e.target.value || undefined })} disabled={!pool} data-testid="tf-flow-worker">
                  <option value="">any free slot</option>
                  {stage.worker && !(pool && slotsOf(pool).includes(stage.worker)) && <option value={stage.worker}>{stage.worker} (not a slot)</option>}
                  {pool && slotsOf(pool).map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <Err list={issues} path={`${p}.${index}.worker`} />
              </label>
              {(!!pool?.targets?.length || !!stage.target) && (
                <label className="tf-field"><span>Git target{mode === "hybrid" ? " (none: the manager chooses)" : ""}</span>
                  <TargetSelect pool={pool} value={stage.target} onChange={(v) => upd(index, { target: v })} test="tf-flow-target" />
                  <Err list={issues} path={`${p}.${index}.target`} />
                </label>
              )}
            </div>
            <label className="tf-field"><span>What to do</span><textarea rows={2} value={stage.title} maxLength={LIMITS.title} onChange={(e) => upd(index, { title: e.target.value })} data-testid="tf-flow-title" /><Err list={issues} path={`${p}.${index}.title`} /></label>
            <label className="tf-field"><span>Acceptance criteria</span><textarea rows={2} value={stage.criteria} maxLength={LIMITS.criteria} onChange={(e) => upd(index, { criteria: e.target.value })} data-testid="tf-flow-criteria" /><Err list={issues} path={`${p}.${index}.criteria`} /></label>
            <fieldset className="tf-field tf-flow-artifacts">
              <legend>Hand-offs <span className="small muted">(text; optional, up to {LIMITS.artifact} characters each)</span></legend>
              <label className="tf-field"><span>Input: what the worker gets</span><textarea rows={2} value={stage.input ?? ""} onChange={(e) => upd(index, { input: e.target.value })} placeholder="e.g. the API design of the design stage" data-testid="tf-flow-input" /><Err list={issues} path={`${p}.${index}.input`} /></label>
              <label className="tf-field"><span>Output: what it delivers <span className="muted">(the result must not be empty)</span></span><textarea rows={2} value={stage.output ?? ""} onChange={(e) => upd(index, { output: e.target.value })} placeholder="e.g. a summary of the change and the branch" data-testid="tf-flow-output" /><Err list={issues} path={`${p}.${index}.output`} /></label>
              <label className="tf-field"><span>Evidence required <span className="muted">(the result needs a line “Evidence: …”; you check its substance)</span></span><textarea rows={2} value={stage.evidence ?? ""} onChange={(e) => upd(index, { evidence: e.target.value })} placeholder="e.g. the test command run and its outcome" data-testid="tf-flow-evidence" /><Err list={issues} path={`${p}.${index}.evidence`} /></label>
            </fieldset>
            <fieldset className="tf-field tf-flow-gates">
              <legend>Gates</legend>
              <label className="tf-check"><input type="checkbox" checked={!!stage.approval} onChange={(e) => upd(index, { approval: e.target.checked })} data-testid="tf-flow-approval" /> I approve this stage's result myself <span className="small muted">(even when submissions are otherwise accepted automatically)</span></label>
              <label className="tf-field"><span>Automatic retries of a failed attempt</span>
                <input type="number" inputMode="numeric" step={1} min={0} max={top} value={Number.isFinite(stage.retries ?? 0) ? stage.retries ?? 0 : ""} aria-label="Automatic retries" data-testid="tf-flow-retries"
                  onChange={(e) => upd(index, { retries: e.target.value === "" ? NaN : Number(e.target.value) })} />
                <span className="small muted">0–{top}; then you decide{force.failFast ? " (the force stops the mission at a failed task)" : ""}.</span>
                <Err list={issues} path={`${p}.${index}.retries`} />
              </label>
              <label className="tf-field"><span>On a “REWORK: reason” line in the result, send the work back to</span>
                <select value={stage.rework ?? ""} onChange={(e) => upd(index, { rework: e.target.value || undefined })} data-testid="tf-flow-rework">
                  <option value="">no rework (a failed check needs you)</option>
                  {stage.rework && !before.has(stage.rework) && <option value={stage.rework}>{stage.rework} (not before this stage)</option>}
                  {stages.filter((x) => before.has(x.id)).map((x) => <option key={x.id} value={x.id}>{x.id}{x.title ? ` · ${x.title.slice(0, 40)}` : ""}</option>)}
                </select>
                <span className="small muted">Only along one unbranched chain of stages; the stages in between run again, within the attempts allowed.</span>
                <Err list={issues} path={`${p}.${index}.rework`} />
              </label>
            </fieldset>
            {stages.length > 1 && (
              <fieldset className="tf-deps"><legend className="small">Waits for (all of them)</legend>
                {stages.filter((_, n) => n !== index).map((d) => (
                  <label key={d.id} className="tf-check small"><input type="checkbox" checked={stage.dependsOn.includes(d.id)} disabled={!stage.dependsOn.includes(d.id) && after.has(d.id)}
                    title={after.has(d.id) ? `${d.id} already waits for this stage` : undefined} data-testid="tf-flow-dep" data-dep={d.id}
                    onChange={(e) => upd(index, { dependsOn: e.target.checked ? [...stage.dependsOn, d.id] : stage.dependsOn.filter((x) => x !== d.id) })} /> {d.id}</label>
                ))}
              </fieldset>
            )}
            <Err list={issues} path={`${p}.${index}.dependsOn`} />
            <div className="tf-row">
              <button type="button" className="btn small" onClick={() => duplicate(stage)} disabled={disabled || stages.length >= most} data-testid="tf-flow-duplicate">Duplicate stage</button>
              <button type="button" className="btn small danger" onClick={() => remove(stage)} disabled={disabled} data-testid="tf-flow-remove">Remove stage</button>
            </div>
          </section>
        )}
      </div>
    </section>
  );
}
