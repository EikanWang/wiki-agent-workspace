/* Engineering (backend: /engineering): repositories connected to local checkouts, their backlog of GitHub issues
   and local tasks, the Studio teams that work on them, and what the UI derives from that state (eligibility of
   actions, blockers, analytics). IDs are strings; fields the contract leaves untyped are strings. */
import { api } from "../api";

export type Mode = "manual" | "assisted" | "development" | "maintenance" | "automatic";
export type Priority = "high" | "medium" | "low";
export type Status = "backlog" | "queued" | "running" | "failed" | "verified" | "review" | "merged" | "closed" | "held";
export type Action = "queue" | "hold" | "retry" | "publish" | "refresh" | "merge" | "revise" | "edit";

export interface Repo {
  id: string; slug: string; path: string; base: string; project_id: string; team_id: string; setup: string;
  mode: Mode; paused: boolean; concurrency: number; max_attempts: number; labels: string[]; auto_sync: boolean; error: string;
}
export interface Item {
  id: string; repo_id: string; title: string; body: string; number: number | null; url: string; labels: string[];
  priority: Priority; depends_on: string[]; conflicts: string[]; status: Status; detail: string; mission_id: string;
  attempt: number; commit: string; branch: string; base_sha: string; evidence: string; pr_number: number | null;
  pr_url: string; pr_state: string; ci: string; feedback: string; head_sha: string; approved: boolean;
}
export interface Team { project_id: string; team_id: string; name: string; description: string }
export interface State { repos: Repo[]; items: Item[]; teams: Team[]; errors?: string[] }
export type RepoSettings = Partial<Omit<Repo, "id" | "slug" | "error">>;

export const MODES: { id: Mode; label: string; text: string }[] = [
  { id: "manual", label: "Manual", text: "You queue each assignment and publish and merge each pull request yourself." },
  { id: "assisted", label: "Assisted", text: "Planning suggestions to review; you queue work, and publishing and merging need your action." },
  { id: "development", label: "Autonomous development", text: "Queued work goes through implementation and verification to a draft pull request on its own." },
  { id: "maintenance", label: "Autonomous maintenance", text: "Eligible issues enter the queue on their own and get bounded revisions from CI or review feedback." },
  { id: "automatic", label: "Fully automated", text: "Also merges once the current revision is approved and its checks pass, within GitHub's protection rules." },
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
  queue: "Queue", hold: "Hold", retry: "Retry", publish: "Publish", refresh: "Refresh", merge: "Merge", revise: "Request revision", edit: "Save triage",
};

/** Whether the action applies to the item in its current state (the server decides in the end). */
export function can(item: Item, action: Action): boolean {
  switch (action) {
    case "queue": return item.status === "backlog" || item.status === "held";
    case "hold": return item.status === "backlog" || item.status === "queued" || item.status === "failed";
    case "retry": return item.status === "failed";
    case "publish": return item.status === "verified" && item.pr_number == null;
    case "refresh": return item.pr_number != null;
    case "merge": return item.status === "review" && item.pr_number != null;
    case "revise": return (item.status === "review" || item.status === "verified") && item.pr_number != null;
    case "edit": return item.status !== "merged" && item.status !== "closed";
  }
}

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
    const other = items.find((i) => i.id !== item.id && i.repo_id === item.repo_id && i.status === "running" && i.conflicts.includes(key));
    if (other) out.push(`shares “${key}” with running ${itemRef(other)}`);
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

/** The verified commit is not what the pull request has now: approvals and checks may describe another revision. */
export const stale = (i: Item) => !!(i.head_sha && i.commit && !i.head_sha.startsWith(i.commit) && !i.commit.startsWith(i.head_sha));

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

export const teamKey = (p: string, t: string) => (p && t ? `${p}::${t}` : "");
export const teamOf = (repo: Repo, teams: Team[]) => teams.find((t) => t.project_id === repo.project_id && t.team_id === repo.team_id) ?? null;

export const SLUG_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

export const load = () => api<State>("GET", "/engineering");
export const connect = (b: { slug: string; path: string; base: string }) => api<unknown>("POST", "/engineering/repos", b);
export const saveRepo = (id: string, b: RepoSettings) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}`, b);
export const syncRepo = (id: string) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}/sync`, {});
export const addTask = (id: string, b: { title: string; body: string }) => api<unknown>("POST", `/engineering/repos/${encodeURIComponent(id)}/tasks`, b);
export const act = (id: string, action: Action, body: Record<string, unknown> = {}) =>
  api<unknown>("POST", `/engineering/items/${encodeURIComponent(id)}/${action}`, body);

/** Numbers of the Analytics view (from the items alone: usage and cost are not metered). */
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
