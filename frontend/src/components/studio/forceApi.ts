/* Task Forces of a Studio project (backend: studio/force_*.py): the shared shapes the panel (ForcePanel), the
   Designer (ForceDesigner) and the Board (ForceBoard) use, the HTTP paths and the unsaved-edits guard. IDs are
   strings; timestamps are epoch seconds. */
import { storePath } from "../agentStudioApi";
import { confirmAction } from "../Confirm";
import { cap } from "./common";
import type { ResourceOverride, RoleResources } from "./ForceResources";

/** A frozen role or workflow revision of the project (shown as `${name} r${number}`). */
export interface Choice { revision: string; name: string; number: number }
export type Workspace = "scratch" | "shared" | "worktree";
export interface Template {
  resources?: ResourceOverride;
  id: string; name: string;
  /** a Studio role revision */
  role: string;
  /** a frozen project workflow revision */
  workflow: string;
  instructions: string; workspace: Workspace;
  /** an absolute local Git checkout (workspace 'worktree' only) */
  repo?: string;
}
/** A Git checkout approved for a pool's tasks: a task naming it works in a worktree of `repo` at `revision`
    (HEAD when absent) instead of its template's workspace. `commit` is what a mission froze it to (missions only). */
export interface PoolTarget { id: string; repo: string; revision?: string; commit?: string }
export interface Pool {
  /** the approved Git checkouts (absent or empty: tasks of this pool name none) */
  targets?: PoolTarget[];
  slotResources?: Record<string, ResourceOverride>;
  id: string; name: string; template: string; min: number; max: number; concurrency: number;
  /** the parent pool's id (absent: reports to the manager) */
  reportsTo?: string;
  /** 1-based slot ('1') → another template id */
  overrides?: Record<string, string>;
}
export interface Force {
  id: string; name: string;
  /** 0 for a force never saved */
  version: number;
  /** a Template id */
  manager: string;
  pools: Pool[]; concurrency: number; budget: number; maxTasks: number; maxAttempts: number;
  /** each successful submission needs the user's acceptance */
  review: boolean; failFast: boolean;
}
export interface Catalog {
  roles: Choice[]; workflows: Choice[]; templates: Template[]; forces: Force[]; generation: number;
  sources?: Choice[]; roleResources?: RoleResources;
}

export interface Spec {
  id: string; title: string; pool: string;
  /** an exact worker id `${pool}:${slot}` */
  worker?: string;
  /** one of the pool's target ids: required when the pool has targets, absent otherwise */
  target?: string;
  dependsOn: string[]; criteria: string;
}
/** The target a task of `pool` gets without choosing: the pool's only one. */
export const autoTarget = (pool: Pick<Pool, "targets"> | undefined): string | undefined =>
  pool?.targets?.length === 1 ? pool.targets[0].id : undefined;
/** A task as it is sent or saved: the title trimmed, no empty worker or target. */
export const cleanSpec = ({ worker, target, ...t }: Spec): Spec =>
  ({ ...t, title: t.title.trim(), ...(worker ? { worker } : {}), ...(target ? { target } : {}) });
/** Why `target` does not fit `pool` (null: it fits). */
export function targetIssue(pool: Pick<Pool, "targets"> | undefined, target: string | undefined): string | null {
  const list = pool?.targets ?? [];
  if (!list.length) return target ? "This pool has no Git targets: choose none." : null;
  if (!target) return list.length === 1 ? null : "Choose the Git target this task works in.";
  return list.some((t) => t.id === target) ? null : `"${target}" is not a Git target of the pool.`;
}
export type TaskStatus = "blocked" | "ready" | "running" | "waiting" | "submitted" | "failed" | "accepted" | "cancelled";
export type Phase = "plan" | "update" | "summary" | "work";
export interface Attempt {
  id: string; worker: string; template: string; status: string; started: number; ended?: number;
  run?: string; output?: string; error?: string; workspace?: string; feedback?: string; revisionNote?: string; phase?: Phase; prompt?: string;
}
export interface Task extends Spec { status: TaskStatus; attempts: Attempt[]; feedback?: string }
export interface Snapshot { force: Force; templates: Template[]; roleNames: Record<string, string>; roleResources?: RoleResources }
export type MissionStatus = "planning" | "running" | "paused" | "attention" | "summarizing" | "completed" | "cancelled" | "failed";
export interface Mission {
  id: string; project: string; objective: string; snapshot: Snapshot; status: MissionStatus;
  created: number; updated: number; tasks: Task[]; manager: Attempt[]; events: { at: number; message: string }[];
  result?: string; error?: string; notes?: string[];
}
export interface Summary { id: string; objective: string; status: MissionStatus; created: number; updated: number; forceName: string }
export type ActionName = "pause" | "resume" | "cancel" | "retry" | "revise" | "accept" | "cancelTask" | "add" | "message" | "replan" | "summarize";
export interface Action {
  action: ActionName; task?: string;
  /** The exact result the user reviewed (required for accept and revise). */
  expectedAttempt?: string | null;
  /** '' : assigned automatically */
  worker?: string;
  note?: string; tasks?: Spec[];
}

/** What ForcePanel gives the Designer and the Board. The promises resolve false on a failure (already reported). */
export interface ForceProps {
  catalog: Catalog; missions: Summary[]; mission: Mission | null; busy: boolean;
  save: (templates: Template[], forces: Force[], roleResources?: RoleResources) => Promise<boolean>;
  launch: (forceId: string, objective: string, tasks?: Spec[]) => Promise<boolean>;
  openMission: (id: string) => void;
  act: (a: Action) => Promise<boolean>;
  openRun: (id: string) => void;
  /** Make the starter roles, workflows and force in this project (POST base/starter); the catalog is replaced like
      after save, and the project's component list is read again. */
  starter: (liveModel?: { provider: string; model: string }) => Promise<boolean>;
}

export const ACTIVE: ReadonlySet<MissionStatus> = new Set(["planning", "running", "paused", "attention", "summarizing"]);
export const LIMITS = {
  name: 100, instructions: 8000, title: 4000, criteria: 4000, slots: 32, totalSlots: 64, depth: 6,
  concurrency: 32, budget: 512, maxTasks: 128, maxAttempts: 5, targets: 16, forceTargets: 64, revision: 256,
} as const;

/** IDs the UI makes: letters, digits, '-' and '_', 1..64 (never ':' or '.'). */
export const ID_RULE = /^[A-Za-z0-9_-]{1,64}$/;
export const validId = (id: string) => ID_RULE.test(id);
/** A new id from a name (`prefix-slug`), unique among `taken`. */
export function newId(prefix: string, name: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
  const base = `${prefix}${slug ? `-${slug}` : ""}`.slice(0, 56);
  if (!used.has(base) && validId(base)) return base;
  for (let n = 2; ; n++) if (!used.has(`${base}-${n}`)) return `${base}-${n}`;
}
export const workerId = (pool: string, slot: number) => `${pool}:${slot}`;
export const choiceLabel = (c: Choice) => `${c.name} r${c.number}`;

export const forcePath = (store: string, project: string) => `${storePath(store)}/projects/${cap(project)}/task-forces`;
export const missionsPath = (store: string, project: string) => `${forcePath(store, project)}/missions`;
export const missionPath = (store: string, project: string, id: string) => `${missionsPath(store, project)}/${cap(id)}`;

/* Unsaved Designer edits. The Designer reports whether it has edits nobody saved; opening another project or
   workspace asks first, and leaving Studio keeps it mounted (hidden) while they exist. One project's panel is open at
   a time. */
/** What has unsaved edits: "draft" (the templates and forces), "launch" (a mission being prepared), … */
export type DirtyKey = "draft" | "launch" | "ideas";
const dirty = new Set<DirtyKey>();
/** Report whether `key` has unsaved edits; the owner clears it when the edits are saved, reset or unmounted. */
export const setForceDirty = (d: boolean, key: DirtyKey = "draft") => { if (d) dirty.add(key); else dirty.delete(key); };
/** Whether `key` (none: anything) has unsaved edits. */
export const forceDirty = (key?: DirtyKey) => (key ? dirty.has(key) : dirty.size > 0);
/** The panel is gone: nothing of it is unsaved any more. */
export const clearForceDirty = () => dirty.clear();
/** True when nothing unsaved would be lost, or the user agreed to discard it. Agreeing does not clear the edits'
    state: they are only gone once the panel unmounts (a navigation that then fails asks again next time). */
export async function confirmLeaveForces(what = "Opening another project"): Promise<boolean> {
  if (!dirty.size) return true;
  const parts = [dirty.has("draft") ? "changes to the task forces" : "", dirty.has("launch") ? "a mission being prepared" : "",
    dirty.has("ideas") ? "an unsent message or mission draft edits" : ""].filter(Boolean).join(" and ");
  return confirmAction({ title: "Discard unsaved task force changes?", confirmLabel: "Discard changes",
    message: `The Task Forces of this project have ${parts || "changes"} that are not saved. ${what} discards them.` });
}
export const STALE_GENERATION = "stale_generation";
