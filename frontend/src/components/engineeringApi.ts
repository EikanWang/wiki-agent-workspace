/* Engineering (backend: /engineering): repositories connected to local checkouts, their backlog of GitHub issues
   and local tasks, the Studio teams that work on them, and what the UI derives from that state (eligibility of
   actions, blockers, analytics). IDs are strings; fields the contract leaves untyped are strings. */
import { api } from "../api";

export type Mode = "manual" | "assisted" | "development" | "maintenance" | "automatic";
export type Priority = "high" | "medium" | "low";
export type Status = "backlog" | "queued" | "running" | "failed" | "verified" | "review" | "merged" | "closed" | "held";
export type Action = "queue" | "hold" | "retry" | "publish" | "ready" | "refresh" | "merge" | "revise" | "edit" | "abandon" | "release-launch";

export interface Repo {
  synced_at: string; token_limit: number;
  /** The Agent Studio workspace (store) of its project and team ("": the configured one, see `storeOf`). */
  studio_store: string;
  id: string; slug: string; path: string; base: string; project_id: string; team_id: string; setup: string;
  mode: Mode; paused: boolean; concurrency: number; max_attempts: number; labels: string[]; auto_sync: boolean; error: string;
}
export interface Candidate { pr_number: number; pr_url: string; pr_state: string; head_sha: string; pr_base: string; marked?: boolean }
export type Observation = Partial<Candidate> & { candidates?: Candidate[]; absent?: boolean; remote_head?: string | null; payload?: string };
export interface Item {
  observation_data: Observation; revision_instructions: string;
  actions: Action[]; observation: string; candidates: Candidate[]; marker: string;
  attempts_left: number; feedback_oversized: number;
  reason_code: string; issue_closed: boolean; feedback_omitted: number;
  launching: boolean; publication_pending: boolean;
  abandoned_prs: (Candidate & Observation & { attempt: number; detail: string })[];
  merge_queued?: boolean; pr_base?: string; run_key?: string;
  source: "github" | "manual"; held_from: Status | ""; intent: "publish" | "ready" | "merge" | "";
  published_sha: string; created_at: string; updated_at: string;
  missions: { attempt: number; run_key: string; store?: string; project_id?: string; mission_id: string; kind: "run" | "revision"; status: string;
    authority?: "owner" | "queue" | "retry" | "revise"; candidate?: string; reselect?: boolean; started_at: string; finished_at: string; detail?: string }[];
  id: string; repo_id: string; title: string; body: string; number: number | null; url: string; labels: string[];
  priority: Priority; depends_on: string[]; conflicts: string[]; status: Status; detail: string; mission_id: string;
  attempt: number; commit: string; branch: string; base_sha: string; evidence: string; pr_number: number | null;
  pr_url: string; pr_state: string; ci: string; feedback: string; head_sha: string; approved: boolean;
}
/** A Task Force of a project of the Studio workspace (store) `store` that can work on engineering items. */
export interface Team { store: string; project_id: string; team_id: string; name: string; description: string; rehearsal?: boolean; provider?: string; project_name?: string }
/** `default_store`: the configured Studio workspace; `stores`: every workspace on this server. */
export interface State {
  recovery_failed: boolean; repos: Repo[]; items: Item[]; teams: Team[]; default_store: string;
  stores: { name: string; ready: boolean }[]; errors?: string[];
}
export type RepoSettings = Partial<Omit<Repo, "id" | "slug" | "error" | "synced_at">>;
export interface Usage { tokens: number | null; tokens_complete: boolean; cost_usd: number | null; complete: boolean; reasons: string[] }
export interface Projects { projects: { project_id: string; name: string }[]; live_enabled: boolean; providers: string[] }

const refresh = "Refreshes PR status.";
const development = `${refresh} Publishes verified work as draft PRs and updates PRs after verified revisions.`;
const maintenance = `${development} Queues eligible backlog issues, retries failed runs and revises for CI or review feedback within the attempt limit.`;

export const MODES: { id: Mode; label: string; text: string }[] = [
  { id: "manual", label: "Manual", text: "You queue each assignment and publish and merge each pull request yourself." },
  { id: "assisted", label: "Assisted", text: `${refresh} You queue, publish and merge.` },
  { id: "development", label: "Autonomous development", text: development },
  { id: "maintenance", label: "Autonomous maintenance", text: maintenance },
  { id: "automatic", label: "Fully automated", text: `${maintenance} Merges with current approval and passing checks under GitHub's protection rules.` },
];
export const modeLabel = (m: Mode) => MODES.find((x) => x.id === m)?.label ?? m;
export const MODE_RANK: Record<Mode, number> = { manual: 0, assisted: 1, development: 2, maintenance: 3, automatic: 4 };

export const STATUSES: Status[] = ["backlog", "queued", "running", "failed", "verified", "review", "merged", "closed", "held"];
export const STATUS_LABEL: Record<Status, string> = {
  backlog: "Backlog", queued: "Queued", running: "Running", failed: "Failed", verified: "Verified", review: "In review",
  merged: "Merged", closed: "Closed", held: "Held",
};
export const PRIORITIES: Priority[] = ["high", "medium", "low"];
const PRIORITY_RANK: Record<Priority, number> = { high: 0, medium: 1, low: 2 };
export const byPriority = (a: Item, b: Item) =>
  (PRIORITY_RANK[a.priority] ?? 1) - (PRIORITY_RANK[b.priority] ?? 1) || (a.number ?? Infinity) - (b.number ?? Infinity) || a.title.localeCompare(b.title);

export const ACTION_LABEL: Record<Action, string> = {
  ready: "Mark ready for review", abandon: "Abandon", "release-launch": "Release launch",
  queue: "Queue", hold: "Hold", retry: "Retry", publish: "Publish", refresh: "Refresh", merge: "Merge", revise: "Request revision", edit: "Save triage",
};

/** Presentation only. Admission comes exclusively from the server. */
export const releases = (i: Item) => i.status === "held" && ["verified", "review", "merged"].includes(i.held_from);
export const issueBlocked = (i: Item) => i.status === "closed" || i.issue_closed;
export const disputedIdentity = (i: Item) => ["identity_unconfirmed", "candidate_confirmation"].includes(i.reason_code);
export const baseMismatch = (i: Item, r?: Repo) => !!(i.pr_number && !done(i.status) && (i.pr_base
  ? r && i.pr_base !== r.base : i.reason_code === "target_changed"));
export const unlanded = (i: Item) => !done(i.status) && !!(["running", "verified", "review"].includes(i.status)
  || i.publication_pending || i.branch || i.pr_number || i.commit || i.intent);
export const missingLaunch = (i: Item) => i.status === "running" && !i.mission_id;
export const verifiedHead = (i: Item) => !!i.commit && i.commit === i.published_sha && i.commit === i.head_sha;
export const can = (item: Item, action: Action) => item.actions.includes(action);

export const done = (s: Status) => s === "merged" || s === "closed";
export const active = (s: Status) => s === "queued" || s === "running";

/** Why an item cannot start yet: prerequisites that have not landed, conflict keys reserved by active work. */
export function blockers(item: Item, items: Item[]): string[] {
  const out: string[] = [];
  for (const id of item.depends_on) {
    const dep = items.find((i) => i.id === id);
    if (!dep) out.push(`waits for an unknown item (${id})`);
    else if (dep.status !== "merged") out.push(`waits for ${itemRef(dep)} to merge`);
  }
  for (const key of item.conflicts) {
    const other = items.find((i) => i.id !== item.id && i.repo_id === item.repo_id && i.conflicts.includes(key) && unlanded(i));
    if (other) out.push(`shares “${key}” with unlanded work on ${itemRef(other)}`);
  }
  return out;
}

export const itemRef = (i: Pick<Item, "number" | "title">) => (i.number != null ? `#${i.number}` : `“${clip(i.title, 40)}”`);
export const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s);
export const shortSha = (s: string) => (s ? s.slice(0, 8) : "");

export type Tone = "ok" | "bad" | "wait" | "none";
export function ciTone(ci: string): Tone {
  const c = (ci || "").toLowerCase();
  if (!c) return "none";
  if (/(success|pass|green|ok)/.test(c)) return "ok";
  if (/(fail|error|red|cancel|timed)/.test(c)) return "bad";
  return "wait";
}

/** A verified revision can be newer than the PR. Only a change from the last published head is unexpected. */
export const stale = (i: Item) => !!(i.head_sha && i.published_sha && i.head_sha !== i.published_sha);

/** A task described in plain words: a first short line becomes the title, the rest the description; one paragraph
    gives its first sentence as the title. */
export function draftTask(text: string): { title: string; body: string } {
  const t = text.replace(/\r\n/g, "\n").trim();
  if (!t) return { title: "", body: "" };
  const lines = t.split("\n");
  const first = lines[0].replace(/^\s*(#+|[-*]|task:|todo:)\s*/i, "").trim();
  const rest = lines.slice(1).join("\n").trim();
  if (rest && first.length <= 120) return { title: clip(first, 120), body: rest };
  const sentence = first.match(/^(.+?[.!?])(\s|$)/)?.[1] ?? first;
  const title = clip(sentence.replace(/[.!]$/, ""), 100);
  return { title, body: title === t ? "" : t };
}

/** The Studio workspace of a repository's team: its own, else (a repository from before it could be chosen) the
    configured one. */
export const storeOf = (repo: Repo, state: Pick<State, "default_store">) => repo.studio_store || state.default_store;
export const teamKey = (store: string, p: string, t: string) => (p && t ? `${store}::${p}::${t}` : "");
export const teamOf = (repo: Repo, state: Pick<State, "default_store" | "teams">) => {
  const store = storeOf(repo, state);
  return state.teams.find((t) => t.store === store && t.project_id === repo.project_id && t.team_id === repo.team_id) ?? null;
};
/** The workspaces a repository can take a team from: the configured one first, then by name every other ready one
    and those of teams and repositories. */
export function workspacesOf(state: State): string[] {
  const names = new Set([...state.stores.filter((s) => s.ready).map((s) => s.name), ...state.teams.map((t) => t.store),
    ...state.repos.map((r) => storeOf(r, state))]);
  names.delete(state.default_store);
  return [state.default_store, ...[...names].sort()];
}
/** Whether teams and repositories are in more than one workspace (then names say which). */
export const severalWorkspaces = (state: Pick<State, "default_store" | "teams" | "repos">) =>
  new Set([...state.teams.map((t) => t.store), ...state.repos.filter((r) => r.team_id).map((r) => storeOf(r, state))]).size > 1;

export const SLUG_RE = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/;
export const BASE_RE = /^(?!-)(?!.*\.\.)(?!.*\/\/)(?!.*@\{)[A-Za-z0-9._/-]{1,200}(?<!\/)(?<!\.lock)$/;

export const load = () => api<State>("GET", "/engineering");
export const connect = (b: { slug: string; path: string; base: string }) => api<unknown>("POST", "/engineering/repos", b);
export const saveRepo = (id: string, b: RepoSettings) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}`, b);
export const replaceCheckout = (id: string, path: string) => api<Repo>("POST", `/engineering/repos/${encodeURIComponent(id)}/replace-checkout`, { path });
export const syncRepo = (id: string) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}/sync`, {});
export const addTask = (id: string, b: { title: string; body: string }) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}/tasks`, { ...b, queue: false });
export const removeRepo = (id: string) => api<unknown>("DELETE", `/engineering/repos/${encodeURIComponent(id)}`);
export function dispatch(id: string, batch: Item[]) {
  const observation = Object.fromEntries(batch.filter(i => i.observation).map(i => [i.id, i.observation]));
  return api<{ queued: string[]; released: string[]; merged: string[]; statuses: Record<string, Status | null>;
    skipped: { id: string; code: string; message: string }[] }>("POST", `/engineering/repos/${encodeURIComponent(id)}/dispatch`,
    { ids: batch.map(i => i.id), observation });
}
export const usage = (id: string) => api<{ items: Record<string, Usage> }>("GET", `/engineering/repos/${encodeURIComponent(id)}/usage`);
export const projects = (store: string) => api<Projects>("GET", `/engineering/projects?store=${encodeURIComponent(store)}`);
export const createTeam = (body: {
  store: string; project_id: string; name?: string; provider?: string; model?: string; variant?: string; timeoutSeconds?: number;
}) => api<Team>("POST", "/engineering/teams", body);
export const act = (id: string, action: Action, body: Record<string, unknown> = {}) =>
  api<Item>("POST", `/engineering/items/${encodeURIComponent(id)}/${action}`, action === "release-launch" ? undefined : body);

type Schedule = Pick<Item, "priority" | "depends_on" | "conflicts">;
export function schedulePatch(before: Schedule, after: Schedule) {
  return Object.fromEntries((["priority", "depends_on", "conflicts"] as const)
    .filter(k => JSON.stringify(before[k]) !== JSON.stringify(after[k])).map(k => [k, after[k]]));
}

/** Item counts and rates, independent of usage metering. */
export function stats(items: Item[]) {
  const count = (s: Status) => items.filter((i) => i.status === s).length;
  const merged = items.filter((i) => i.status === "merged");
  const attempted = items.filter((i) => i.attempt > 0);
  const finished = merged.length + count("closed") + count("failed");
  return {
    total: items.length,
    byStatus: Object.fromEntries(STATUSES.map((s) => [s, count(s)])) as Record<Status, number>,
    merged: merged.length,
    mergeRate: finished ? merged.length / finished : null,
    attemptsPerMerge: merged.length ? merged.reduce((n, i) => n + Math.max(1, i.attempt), 0) / merged.length : null,
    firstTime: merged.length ? merged.filter((i) => i.attempt <= 1).length / merged.length : null,
    attempted: attempted.length,
    prs: items.filter((i) => i.pr_number != null).length,
    local: items.filter((i) => i.number == null).length,
  };
}
