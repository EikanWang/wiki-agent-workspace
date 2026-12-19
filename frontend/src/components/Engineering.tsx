/* Engineering: the owner's workspace from backlog to reviewed change (DESIGN.md "Engineering", docs/ENGINEERING.md).
   One server state (GET /engineering: repositories, backlog items, Studio teams) is read on open, then again while
   shown (sooner while work is queued or running) and after every change. The server lists admitted actions and
   checks every one. Actions that start agents, write to GitHub or widen automation ask first. */
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type React from "react";
import { ApiError, type ModelList, variantsFor } from "../api";
import { EngineeringTriage, type WithItems } from "../EngineeringTriage";
import { confirmAction } from "./Confirm";
import { providerModels } from "./ModelChoice";
import { usePersistentState } from "../persist";
import {
  BASE_RE, type Candidate, createTeam, dispatch, disputedIdentity, missingLaunch, projects, type Projects, releases, removeRepo, replaceCheckout, unlanded, usage, type Usage,
  ACTION_LABEL, type Action, act, active, addTask, blockers, byPriority, can, ciTone, clip, connect, done, draftTask, type Item, itemRef,
  load, MODE_RANK, MODES, type Mode, modeLabel, PRIORITIES, type Priority, type Repo, type RepoSettings, saveRepo, schedulePatch, shortSha, SLUG_RE, STATUSES,
  STATUS_LABEL, type State, type Status, severalWorkspaces, stale, stats, storeOf, syncRepo, type Team, teamKey, teamOf, workspacesOf,
} from "./engineeringApi";
import { workspaceLabel } from "./agentStudioApi";
import { attemptLimit, nextStep } from "./engineeringNotices";
import "./Engineering.css";

const SECTIONS = [
  { id: "overview", label: "Overview" },
  { id: "repos", label: "Repositories" },
  { id: "backlog", label: "Backlog" },
  { id: "teams", label: "Teams" },
  { id: "missions", label: "Missions" },
  { id: "prs", label: "Pull Requests" },
  { id: "automation", label: "Automation" },
  { id: "analytics", label: "Analytics" },
] as const;
type Section = (typeof SECTIONS)[number]["id"];
const recoveryWarning = "Engineering recovery failed. Scheduling and changes are disabled until restart.";

const errText = (e: unknown) => (e instanceof ApiError ? e.message || e.code : e instanceof Error ? e.message : String(e));

function sameItems(items: Item[], snapshot: State | null) {
  if (snapshot?.recovery_failed) return false;
  const current = new Map(snapshot?.items.map(i => [i.id, i]));
  return items.every(i => JSON.stringify(i) === JSON.stringify(current.get(i.id)));
}

/** The server state, read while the view is shown: every 15 s, every 4 s while work is queued or running. */
function useEngineering(shown: boolean) {
  const latest = useRef<State | null>(null);
  const awaiting = useRef(new Set<string>());
  const [uncertain, setUncertain] = useState(new Set<string>());
  const dialog = useRef<{ items: Item[]; controller: AbortController } | null>(null);
  const confirmItems = useCallback(async (items: Item[], options: Parameters<typeof confirmAction>[0]) => {
    if (!sameItems(items, latest.current)) return false;
    const controller = new AbortController();
    dialog.current = { items, controller };
    const ok = await confirmAction(options, controller.signal);
    if (dialog.current?.controller === controller) dialog.current = null;
    return ok && sameItems(items, latest.current);
  }, []);
  useEffect(() => () => dialog.current?.controller.abort(), []);
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState<{ text: string; status: number } | null>(null);
  const [loadedAt, setLoadedAt] = useState<number | null>(null);
  const seq = useRef(0);
  const [loading, setLoading] = useState(false);
  const install = useCallback((snapshot: State) => {
    latest.current = snapshot;
    if (dialog.current && !sameItems(dialog.current.items, snapshot)) dialog.current.controller.abort();
    setState(snapshot);
  }, []);
  // Discard reads started before the write settled. An error or ID-only result
  // needs a subsequent successful read before another write is safe.
  const settle = useCallback((ids: string[], result?: Item) => {
    ++seq.current;
    setLoading(false);
    const s = latest.current;
    if (result?.id === ids[0] && result.status && s) install({ ...s, items: s.items.map(i => i.id === result.id ? result : i) });
    else {
      ids.forEach(id => awaiting.current.add(id));
      setUncertain(new Set(awaiting.current));
    }
  }, [install]);
  const reload = useCallback(async () => {
    const n = ++seq.current;
    setLoading(true);
    try {
      const s = await load();
      if (n !== seq.current) return;
      const store = s.default_store || "default";
      const snapshot = { recovery_failed: s.recovery_failed, repos: s.repos ?? [], items: s.items ?? [], default_store: store, stores: s.stores ?? [],
        teams: (s.teams ?? []).map((t) => ({ ...t, store: t.store || store })), errors: s.errors ?? [] };
      install(snapshot);
      awaiting.current.clear();
      setUncertain(new Set());
      setError(null);
      setLoadedAt(Date.now());
      return snapshot;
    } catch (e) {
      if (n === seq.current) setError({ text: errText(e), status: e instanceof ApiError ? e.status : 0 });
    } finally {
      if (n === seq.current) setLoading(false);
    }
  }, [install]);
  const busyWork = !state?.recovery_failed && !!state?.items.some((i) => !i.actions.length || active(i.status) || i.intent || i.publication_pending);
  useEffect(() => {
    if (!shown) return;
    void reload();
    const again = () => { if (document.visibilityState === "visible") void reload(); };
    document.addEventListener("visibilitychange", again);
    return () => document.removeEventListener("visibilitychange", again);
  }, [shown, reload]);
  useEffect(() => {
    if (!shown || loading) return;
    const t = window.setTimeout(() => { if (document.visibilityState === "visible") void reload(); }, busyWork ? 4000 : 15000);
    return () => window.clearTimeout(t);
  }, [shown, loading, busyWork, state, error, reload]);
  return { state, error, loadedAt, reload, settle, latest, uncertain, awaiting, confirmItems };
}

type Notice = { tone: "ok" | "error" | "warn"; text: string };
interface Ctx {
  state: State;
  repos: Repo[];
  items: Item[];
  repoOf: (id: string) => Repo | undefined;
  busy: (key: string) => boolean;
  run: <T>(key: string, fn: () => Promise<T>, ok?: string | ((result: T) => string | Notice)) => Promise<boolean>;
  bulk: (label: string, items: Item[], operation: "dispatch" | ((i: Item) => Promise<Item>)) => Promise<void>;
  confirmItems: ReturnType<typeof useEngineering>["confirmItems"];
  withItems: WithItems;
  reload: () => void;
  go: (s: Section) => void;
  /** Agent Studio on a project (none: the project list) of `store` (none: the configured workspace). */
  onOpenStudio: (projectId: string, teamId?: string, store?: string) => void;
}

export default function EngineeringView({ shown, onOpenStudio }: { shown: boolean; onOpenStudio: Ctx["onOpenStudio"] }) {
  const [section, setSection] = usePersistentState<Section>("engineering.section", "overview");
  const [repoFilter, setRepoFilter] = usePersistentState<string>("engineering.repo", "");
  const { state, error, loadedAt, reload, settle, latest, uncertain, awaiting, confirmItems } = useEngineering(shown);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busyKeys, setBusyKeys] = useState<ReadonlySet<string>>(new Set());
  const busyRef = useRef(new Set<string>());
  const acquire = useCallback((keys: string[]) => {
    if (latest.current?.recovery_failed || keys.some(k => busyRef.current.has(k) || (k.startsWith("item:") && awaiting.current.has(k.slice(5))))) return false;
    keys.forEach(k => busyRef.current.add(k));
    setBusyKeys(new Set(busyRef.current));
    return true;
  }, [awaiting, latest]);
  const release = useCallback((keys: string[]) => {
    keys.forEach(k => busyRef.current.delete(k));
    setBusyKeys(new Set(busyRef.current));
  }, []);
  const write = useCallback(async (id: string, fn: () => Promise<Item>) => {
    try {
      if (latest.current?.recovery_failed) throw new Error(recoveryWarning);
      const item = await fn();
      settle([id], item);
      return item;
    } catch (e) { settle([id]); throw e; }
  }, [latest, settle]);
  const withItems = useCallback<Ctx["withItems"]>(async (ids, work) => {
    const keys = ids.map(id => `item:${id}`);
    if (!acquire(keys)) return false;
    try {
      await work(id => latest.current?.items.find(i => i.id === id), write);
      return true;
    } finally { release(keys); void reload(); }
  }, [acquire, latest, release, reload, write]);
  const run = useCallback<Ctx["run"]>(async (key, fn, ok) => {
    if (!acquire([key])) return false;
    try {
      const result = await fn();
      if (key.startsWith("item:")) settle([key.slice(5)], result as Item);
      const message = typeof ok === "function" ? ok(result) : ok;
      setNotice(typeof message === "string" ? { tone: "ok", text: message } : message ?? null);
      return true;
    } catch (e) {
      if (key.startsWith("item:")) settle([key.slice(5)]);
      const marker = e instanceof ApiError && e.details?.marker;
      const text = errText(e);
      setNotice({ tone: "error", text: text + (typeof marker === "string" && !text.includes(marker) ? ` Expected marker: ${marker}` : "") });
      return false;
    } finally {
      release([key]);
      void reload();
    }
  }, [acquire, release, reload, settle]);
  const bulk = useCallback<Ctx["bulk"]>(async (label, list, operation) => {
    const keys = ["bulk", ...list.map(i => `item:${i.id}`)];
    if (!acquire(keys)) return;
    const failed: string[] = [];
    let okCount = 0;
    let released = 0, merged = 0;
    if (operation !== "dispatch") {
      for (const i of list) {
        try { await write(i.id, () => operation(i)); okCount++; } catch (e) { failed.push(`${itemRef(i)}: ${errText(e)}`); }
      }
    } else {
      for (const id of new Set(list.map((i) => i.repo_id))) {
        const group = list.filter((i) => i.repo_id === id);
        for (let start = 0; start < group.length; start += 5000) {
          const batch = group.slice(start, start + 5000);
          try {
            // Earlier repository requests can span a poll after confirmation.
            if (!sameItems(batch, latest.current)) {
              failed.push(`${batch.map(itemRef).join(", ")}: Selection changed. Review and confirm again.`);
              continue;
            }
            const ids = batch.map(i => i.id);
            const result = await dispatch(id, batch).finally(() => settle(ids));
            okCount += result.queued.length;
            released += result.released.length;
            merged += result.merged.length;
            for (const skip of result.skipped) {
              const item = batch.find((i) => i.id === skip.id);
              const status = result.statuses[skip.id];
              const prefix = status === null ? "Deleted. " : status === "held" ? "Nothing changed yet. Held: " : "";
              failed.push(`${item ? itemRef(item) : skip.id}: ${prefix}${skip.message || skip.code}`);
            }
          } catch (e) { failed.push(`${batch.map(itemRef).join(", ")}: ${errText(e)}`); }
        }
      }
    }
    release(keys);
    if (operation === "dispatch") {
      const counts = `Queued ${okCount}. Released ${released}. Merged ${merged}.`;
      setNotice({ tone: failed.length ? "warn" : "ok", text: counts + (failed.length ? ` Skipped: ${failed.join("; ")}` : "") });
    } else {
      setNotice(failed.length
        ? { tone: "error", text: `${label} ${okCount} of ${list.length}. ${failed.join("; ")}` }
        : { tone: "ok", text: `${label} ${okCount} item${okCount === 1 ? "" : "s"}.` });
    }
    void reload();
  }, [acquire, latest, release, reload, settle, write]);

  const known = state?.repos.some((r) => r.id === repoFilter);
  const filter = known ? repoFilter : "";
  const ctx: Ctx | null = useMemo(() => state && {
    state,
    repos: filter ? state.repos.filter((r) => r.id === filter) : state.repos,
    items: filter ? state.items.filter((i) => i.repo_id === filter) : state.items,
    repoOf: (id: string) => state.repos.find((r) => r.id === id),
    busy: (k: string) => state.recovery_failed || busyKeys.has(k) || (k.startsWith("item:") && uncertain.has(k.slice(5))),
    run, bulk, reload, confirmItems, withItems, go: setSection, onOpenStudio,
  }, [state, filter, busyKeys, uncertain, run, bulk, reload, confirmItems, withItems, setSection, onOpenStudio]);

  const current = SECTIONS.some((s) => s.id === section) ? section : "overview";
  const attention = state ? attentionOf(state.repos, state.items, state).length : 0;
  const headingId = useId();

  return (
    <div className="eng" data-testid="engineering">
      <header className="eng-head">
        <h1 id={headingId}>Engineering</h1>
        {state && state.repos.length > 1 && (
          <label className="eng-inline">
            <span>Repository</span>
            <select value={filter} onChange={(e) => setRepoFilter(e.target.value)} data-testid="eng-repo-filter">
              <option value="">All repositories</option>
              {state.repos.map((r) => <option key={r.id} value={r.id}>{r.slug}</option>)}
            </select>
          </label>
        )}
        <span className="spacer" />
        {loadedAt && <span className="muted small" title={new Date(loadedAt).toLocaleString()}>Updated {new Date(loadedAt).toLocaleTimeString()}</span>}
        <button className="btn small" onClick={() => void reload()} data-testid="eng-reload">Refresh</button>
      </header>
      <nav className="eng-nav" aria-labelledby={headingId}>
        {SECTIONS.map((s) => (
          <button key={s.id} className={current === s.id ? "active" : ""} aria-current={current === s.id ? "page" : undefined}
            onClick={() => setSection(s.id)} data-testid={`eng-nav-${s.id}`}>
            {s.label}
            {s.id === "overview" && attention > 0 && <span className="eng-count alarm" aria-label={`${attention} need attention`}>{attention}</span>}
            {s.id === "backlog" && state && <span className="eng-count">{state.items.filter((i) => i.status === "backlog").length}</span>}
          </button>
        ))}
      </nav>
      <div className="eng-main">
        <div aria-live="polite" className="eng-live">
          {notice && (
            <div className={`eng-notice ${notice.tone}`} role={notice.tone === "error" ? "alert" : "status"} data-testid="eng-notice">
              <span>{notice.text}</span>
              <button className="icon-btn" aria-label="Dismiss" onClick={() => setNotice(null)}>×</button>
            </div>
          )}
        </div>
        {error && (
          <div className="eng-notice error" role="alert" data-testid="eng-load-error">
            <span>{error.status === 404 ? "Engineering is not available on this server." : error.status === 403
              ? "Sign in with GitHub as the server's owner to use Engineering. An access token alone cannot open this view." : `Cannot read Engineering: ${error.text}`}{state ? " Showing the last state read." : ""}</span>
            <button className="btn small" onClick={() => void reload()}>Retry</button>
          </div>
        )}
        {state?.recovery_failed && <div className="eng-notice warn" role="alert" data-testid="eng-recovery-failed">
          {recoveryWarning}
        </div>}
        {state?.errors?.map((e, k) => <div key={k} className="eng-notice warn" role="status" data-testid="eng-server-error">{e}</div>)}
        {!ctx ? (!error && <p className="muted" role="status">Loading…</p>) : (
          <>
            {current === "overview" && <Overview ctx={ctx} />}
            {current === "repos" && <Repositories ctx={ctx} />}
            {current === "backlog" && <Backlog ctx={ctx} />}
            {current === "teams" && <Teams ctx={ctx} />}
            {current === "missions" && <Missions ctx={ctx} />}
            {current === "prs" && <PullRequests ctx={ctx} />}
            {current === "automation" && <Automation ctx={ctx} />}
            {current === "analytics" && <Analytics ctx={ctx} />}
          </>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------------ shared parts

function StatusChip({ status }: { status: Status }) {
  return <span className={`eng-chip status-${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}
function PriorityChip({ p }: { p: Priority }) {
  return <span className={`eng-chip prio-${p}`} title={`${p} priority`}>{p}</span>;
}
function Ci({ ci }: { ci: string }) {
  const tone = ciTone(ci);
  return <span className={`eng-chip ci-${tone}`}>{tone === "none" ? "no checks" : `CI ${ci.toLowerCase()}`}</span>;
}
function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return <div className="eng-empty"><strong>{title}</strong>{children && <div className="muted">{children}</div>}</div>;
}
function Part({ title, actions, children, test }: { title: string; actions?: React.ReactNode; children: React.ReactNode; test?: string }) {
  const id = useId();
  return (
    <section className="eng-section" aria-labelledby={id} data-testid={test}>
      <div className="eng-section-head"><h2 id={id}>{title}</h2>{actions}</div>
      {children}
    </section>
  );
}
const githubUrl = (url: string) => /^https:\/\/github\.com\//i.test(url);
function IssueLink({ item }: { item: Item }) {
  if (item.number == null) return <span className="eng-chip local" title="A local task: it has its own ID and survives every sync">local</span>;
  return githubUrl(item.url) ? <a href={item.url} target="_blank" rel="noreferrer">#{item.number}</a> : <span>#{item.number}</span>;
}

/** Team · project (with its workspace when teams are in several) · provider. */
function teamLabel(t: Team, state: State) {
  const project = t.project_name || t.project_id;
  return [t.name, severalWorkspaces(state) ? `${workspaceLabel(t.store)} / ${project}` : project,
    t.rehearsal ? "Rehearsal (simulated)" : t.provider].filter(Boolean).join(" · ");
}
const rehearsalWarning = "Rehearsal (simulated): the team changes no code, so this run cannot produce a verified commit or a PR.";

function actionLabel(item: Item, action: Action) {
  if (action !== "queue" || !releases(item)) return ACTION_LABEL[action];
  return item.held_from === "merged" ? "Release to accept merge" : "Release";
}

/** The confirmation an action needs before it runs (null: none). */
function confirmFor(action: Action, item: Item, repo: Repo | undefined, state: State): Parameters<typeof confirmAction>[0] | null {
  const where = repo ? repo.slug : "the repository";
  const limit = attemptLimit(item);
  if (action === "queue" && releases(item)) return {
    title: `Release ${itemRef(item)}?`, confirmLabel: actionLabel(item, action), danger: false,
    message: item.held_from === "merged" ? mergeConfirmation(item)
      : `Restores ${item.held_from} status without starting another attempt. Automation may resume.`,
  };
  switch (action) {
    case "abandon": {
      if (item.candidates.length || (disputedIdentity(item) && item.pr_number)) return {
        title: `Detach candidate PRs from ${itemRef(item)}?`, confirmLabel: "Abandon", danger: true,
        message: [item.detail,
          "Inspect every candidate. Engineering rechecks GitHub and detaches only an unchanged, previously observed set. This clears the operation and releases conflict keys without changing GitHub. Dependent items stay blocked. The item stays held and attempts stay counted."].join("\n"),
      };
      const disputed = item.pr_state === "merged";
      const explanation = !item.pr_number
        ? "Engineering forgets the verified or failed result and its branch reference, and releases its conflict keys. Nothing is deleted from the checkout or GitHub. If publication may have started, Engineering first checks GitHub and keeps any PR it finds."
        : disputed
          ? `Engineering rechecks PR #${item.pr_number} on ${where}. If the merge is still disputed, Engineering forgets the branch and PR and releases the conflict keys. This does not undo the merge on GitHub or satisfy dependent items. Nothing is deleted from the checkout or GitHub.`
          : `Engineering checks ${where} again. If the PR is still closed, it stays closed on GitHub. Engineering forgets the branch and PR for this item and releases its conflict keys. The checkout, GitHub branches and issues are untouched.`;
      return {
        title: item.publication_pending ? `Abandon unresolved publication of ${itemRef(item)}?` : !item.pr_number ? `Abandon unpublished work on ${itemRef(item)}?` : disputed ? `Abandon disputed merge of PR #${item.pr_number}?` : `Abandon PR #${item.pr_number}?`,
        confirmLabel: "Abandon", danger: true,
        message: (item.pr_number && !item.observation_data.pr_number ? `Last observation: ${item.pr_state}, head ${item.head_sha || "unknown"}, base ${item.pr_base || "unknown"}. ` : item.observation ? `${item.detail}\n\n` : "")
          + explanation + (item.pr_number || item.publication_pending ? " A new or changed observation keeps the work on hold. Inspect the result before choosing Abandon again to confirm. Without enough evidence, nothing is abandoned." : "")
          + " Attempt history and the attempt count are kept. Abandoned items stay held. "
          + (limit || (item.issue_closed ? "Reopen the issue on GitHub and sync before starting over." : "The next Queue starts over with a new branch and, after verification and publication, a new PR.")),
      };
    }
    case "release-launch":
      return {
        title: `Release launch of attempt ${item.attempt} for ${itemRef(item)}?`, confirmLabel: "Release launch", danger: true,
        message: "Engineering gives up this launch only if Studio confirms there is no mission."
          + " It frees the slot and holds the item. The attempt stays counted. History and diagnostics are kept. Existing work and PRs keep their conflict protection. "
          + (limit || (item.issue_closed ? "Reopen the issue on GitHub and sync before starting over." : "Retry starts the next attempt.")),
      };
    case "refresh":
      if (missingLaunch(item) && !item.attempt) return {
        title: "Check launch reservation?", confirmLabel: "Refresh", danger: false,
        message: "Refresh records that the attempt is unknown. Repair the reservation before checking Studio.",
      };
      return missingLaunch(item) ? {
        title: `Recover attempt ${item.attempt} of ${itemRef(item)}?`, confirmLabel: "Refresh", danger: false,
        message: "This looks for the mission in Studio. If possible, it retries the same launch with its original inputs and may start the team. It does not use another attempt.",
      } : null;
    case "queue":
    case "retry":
      return {
        title: action === "queue" ? `Queue ${itemRef(item)}?` : `Retry ${itemRef(item)}?`,
        message: (repo && teamOf(repo, state)?.rehearsal ? rehearsalWarning : `The team of ${where} will work on it in its own worktree of ${repo?.path || "the checkout"}. Its text is sent to the team's model provider.`)
          + (action === "queue" && item.source === "github" ? " Queue overrides automatic selection and label filters only. Closed, locked or transferred issues cannot start." : "")
          + (item.reason_code === "branch_taken" ? " This starts a fresh attempt on a new branch." : "")
          + (action === "retry" ? ` Attempts remaining: ${item.attempts_left}.` : ""),
        confirmLabel: ACTION_LABEL[action], danger: false,
      };
    case "publish":
      return {
        title: `Publish ${itemRef(item)}?`,
        message: `Pushes the verified commit ${shortSha(item.commit)} to branch ${item.branch} and ${item.pr_number ? `updates PR #${item.pr_number}` : "opens a draft pull request"} on ${where}.`
          + (item.pr_number ? " This can replace an edited PR title and body and return the PR to draft." : "")
          + (item.number == null ? " This shares the local task's title and description on GitHub." : "")
          + ` The PR body includes the description and verification evidence. Long bodies may be truncated.\n\nTitle: ${item.title}\n\nDescription:\n${item.body || "(none)"}\n\nVerification evidence:\n${item.evidence || "(none)"}`,
        confirmLabel: item.pr_number ? "Update PR" : "Publish draft PR", danger: false,
      };
    case "ready":
      return { title: `Mark PR #${item.pr_number} ready for review?`, message: `Takes this PR out of draft on ${where}. GitHub may notify reviewers.`, confirmLabel: ACTION_LABEL.ready, danger: false };
    case "merge":
      return {
        title: `Merge PR #${item.pr_number}?`,
        message: `Requests a merge into ${item.pr_base || "the PR's base branch (unknown)"} of ${where}. CI: ${item.ci}; ${item.approved ? "approved" : "not approved"}. GitHub may queue the merge. This cannot be undone here.`,
        confirmLabel: "Merge", danger: true,
      };
    default:
      return null;
  }
}

function branchEvidence(head: string | null | undefined) {
  return head === undefined ? "branch not checked" : head === null ? "branch absent" : `branch head ${shortSha(head)}`;
}

function observationEvidence(item: Item) {
  const data = item.observation_data;
  if (!Object.keys(data).length) return "";
  const prs = data.candidates ?? (data.pr_number ? [data] : []);
  return ["", `GitHub observation for ${itemRef(item)}:`,
    ...prs.map(pr => `#${pr.pr_number} ${pr.pr_state}, head ${pr.head_sha}, base ${pr.pr_base}${ownership(pr)} ${pr.pr_url}`),
    ...(data.absent ? ["No PR found."] : []),
    branchEvidence(data.remote_head) + (data.remote_head ? ` (${data.remote_head})` : ""),
    ...(data.payload ? [`Payload digest: ${data.payload}`] : []),
  ].join("\n");
}

function mergeConfirmation(item: Item) {
  return (item.reason_code === "merge_description_changed" ? "The title or body was changed on GitHub. The merged commit is the verified one. " : `${item.detail} `)
    + (item.observation_data.pr_number ? "" : `Last observation: ${item.pr_state}, head ${item.head_sha || "unknown"}, base ${item.pr_base || "unknown"}. `)
    + `Engineering rechecks PR #${item.pr_number} on GitHub and accepts the verified merge only if the observation is unchanged. Dependent items may start. No new attempt is used.`;
}

function ownership(pr: Partial<Candidate>) {
  return pr.marked == null ? "" : pr.marked ? " · marker and branch match" : " · ownership unconfirmed";
}

function ItemActions({ ctx, item, actions }: { ctx: Ctx; item: Item; actions: Action[] }) {
  const { candidates } = item;
  const [number, setNumber] = useState("");
  useEffect(() => setNumber(""), [item.id, item.publication_pending, item.branch, item.attempt, item.observation]);
  const invalid = item.publication_pending && !!number && (!/^\d+$/.test(number) || !Number.isSafeInteger(+number) || +number < 1);
  const shown = actions.filter((a) => can(item, a));
  const label = (a: Action) => actionLabel(item, a);
  const data = item.observation_data;
  if (!shown.length && !Object.keys(data).length) return null;
  const run = async (a: Action) => {
    const { observation } = item;
    const c = confirmFor(a, item, ctx.repoOf(item.repo_id), ctx.state);
    if (c && (a === "queue" || a === "abandon")) c.message += observationEvidence(item);
    if (c && !(await ctx.confirmItems([item], c))) return;
    const selection = a === "refresh" && item.publication_pending && number ? { pr_number: +number }
      : (a === "queue" || a === "abandon") && observation ? { observation } : {};
    await ctx.run(`item:${item.id}`, () => act(item.id, a, selection), (result): string | Notice => {
      if (["observation_changed", "observation_stale"].includes(result.reason_code)) return { tone: "warn", text: `${itemRef(item)} · Nothing changed yet. ${STATUS_LABEL[result.status]}: ${result.detail}` };
      if (a === "abandon") {
        if (result.reason_code === "abandoned" && !unlanded(result)) return `Abandoned work on ${itemRef(item)}.`;
        return { tone: "warn", text: `Nothing was abandoned. ${result.pr_number ? `Kept PR #${result.pr_number}. ` : ""}${result.detail}`
          + (can(result, "abandon") ? " Inspect GitHub before choosing Abandon again to confirm." : "") };
      }
      if (a === "release-launch" && result.reason_code === "launch_released") return result.detail;
      if (result.status === "held" && a !== "hold") return { tone: "warn", text: `${itemRef(item)} · Nothing changed yet. Held: ${result.detail}` };
      if (result.merge_queued || missingLaunch(result)) return { tone: "warn", text: `${itemRef(item)} · ${STATUS_LABEL[result.status]}: ${result.detail || nextStep(result, ctx.repoOf(item.repo_id))}` };
      return `${label(a)}: ${itemRef(item)}`;
    });
  };
  return (
    <div className="eng-actions">
      {!!Object.keys(data).length && <div className="small">
        {data.absent && "No PR found. "}<span title={data.remote_head ?? undefined}>{branchEvidence(data.remote_head)}</span>
        {data.payload && <div>Payload digest: {data.payload}</div>}
      </div>}
      {candidates.map(pr => <div className="small" key={pr.pr_number}>
        {githubUrl(pr.pr_url) ? <a href={pr.pr_url} target="_blank" rel="noreferrer">#{pr.pr_number}</a> : `#${pr.pr_number}`} · {pr.pr_state} · head {pr.head_sha} · base {pr.pr_base}{ownership(pr)}
        {item.publication_pending && shown.includes("refresh") && <button className="btn small" disabled={ctx.busy(`item:${item.id}`)} onClick={() => setNumber(String(pr.pr_number))}>Use #{pr.pr_number} for Refresh</button>}
      </div>)}
      {(item.publication_pending || item.pr_number || candidates.length > 0) && <div className="small">Expected marker: <code>{item.marker}</code></div>}
      {item.publication_pending && shown.includes("refresh") && <label className="eng-field">PR number for Refresh (optional)
        <input inputMode="numeric" value={number} aria-invalid={invalid} onChange={(e) => setNumber(e.target.value.trim())} data-testid={`eng-pr-number-${item.id}`} />
        {invalid && <span className="eng-error">Enter a positive PR number.</span>}
      </label>}
      {shown.map((a) => (
        <button key={a} className={`btn small ${a === "merge" || a === "abandon" || a === "release-launch" ? "danger" : a === "publish" ? "primary" : ""}`} disabled={ctx.busy(`item:${item.id}`) || (a === "refresh" && invalid)}
          onClick={() => void run(a)} aria-label={`${label(a)} ${itemRef(item)}`} data-testid={`eng-${a}-${item.id}`}>{label(a)}</button>
      ))}
    </div>
  );
}

function ItemNotice({ item, repo }: { item: Item; repo?: Repo }) {
  const step = nextStep(item, repo);
  return step ? <div className="small warn">{step}</div> : null;
}

// Links in diagnostics are for display only.
function diagnostic(item: Item) {
  if (!disputedIdentity(item)) return item.detail;
  return item.detail.split(/(https:\/\/github\.com\/[^\s]+)/i).map((part, index) => githubUrl(part)
    ? <a key={index} href={part} target="_blank" rel="noreferrer">{part}</a> : part);
}

function TeamLink({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const team = teamOf(repo, ctx.state);
  if (!repo.team_id) return <span className="warn">no team</span>;
  return (
    <button className="link-btn" onClick={() => ctx.onOpenStudio(repo.project_id, repo.team_id, storeOf(repo, ctx.state))} title="Open the team in Agent Studio" data-testid={`eng-team-link-${repo.id}`}>
      {team ? teamLabel(team, ctx.state) : `${repo.team_id} (missing)`}
    </button>
  );
}

// ------------------------------------------------------------------------------------------------------ overview

interface Attention { key: string; text: string; tone: "bad" | "wait"; section: Section; item?: Item }
function attentionOf(repos: Repo[], items: Item[], state: State): Attention[] {
  const out: Attention[] = [];
  for (const r of repos) {
    if (r.error) out.push({ key: `re:${r.id}`, text: `${r.slug}: ${r.error}`, tone: "bad", section: "repos" });
    if (!r.team_id) out.push({ key: `rt:${r.id}`, text: `${r.slug} has no team: choose one before queueing work.`, tone: "wait", section: "teams" });
    else if (!teamOf(r, state)) out.push({ key: `rm:${r.id}`, text: `${r.slug}: its team is no longer in Agent Studio.`, tone: "bad", section: "teams" });
  }
  for (const i of items) {
    if (!i.actions.length) continue;
    const repo = repos.find(r => r.id === i.repo_id);
    const slug = repo?.slug ?? "";
    const launch = missingLaunch(i) && !i.launching && (!i.run_key || !!i.reason_code);
    if (launch || i.publication_pending || (i.status === "held" && (i.reason_code !== "owner_hold" || i.issue_closed))) {
      const section = launch ? "missions" : i.pr_number || i.publication_pending ? "prs" : "backlog";
      out.push({ key: `recover:${i.id}`, text: `${slug} ${itemRef(i)}: ${i.detail ? i.detail + " · " : ""}${nextStep(i, repo) ?? ""}`, tone: "wait", section });
    } else if (i.status === "failed") out.push({ key: `f:${i.id}`, text: `${slug} ${itemRef(i)} failed${i.detail ? `: ${i.detail}` : ""}`, tone: "bad", section: "missions", item: i });
    else if (can(i, "publish")) out.push({ key: `p:${i.id}`, text: `${slug} ${itemRef(i)} is verified and waits to be published.`, tone: "wait", section: "prs", item: i });
    else if (i.status === "review" && ciTone(i.ci) === "bad") out.push({ key: `c:${i.id}`, text: `${slug} PR #${i.pr_number}: checks fail.`, tone: "bad", section: "prs", item: i });
    else if (i.status === "review" && (i.feedback || i.feedback_oversized || i.feedback_omitted)) out.push({ key: `r:${i.id}`, text: `${slug} PR #${i.pr_number} has review feedback.`, tone: "wait", section: "prs", item: i });
  }
  return out;
}

function Overview({ ctx }: { ctx: Ctx }) {
  const { repos, items } = ctx;
  if (!ctx.state.repos.length) {
    return (
      <Empty title="No repository connected yet">
        Connect a GitHub repository to a local checkout to import its issues. Connecting never starts an agent.
        <div><button className="btn primary" onClick={() => ctx.go("repos")} disabled={ctx.state.recovery_failed} data-testid="eng-overview-connect">Connect a repository</button></div>
      </Empty>
    );
  }
  const n = (f: (i: Item) => boolean) => items.filter(f).length;
  const cards: { label: string; value: number; section: Section; tone?: string }[] = [
    { label: "Backlog", value: n((i) => i.status === "backlog" || i.status === "held"), section: "backlog" },
    { label: "Queued", value: n((i) => i.status === "queued"), section: "missions" },
    { label: "Running", value: n((i) => i.status === "running"), section: "missions" },
    { label: "Failed", value: n((i) => i.status === "failed"), section: "missions", tone: "bad" },
    { label: "Ready to publish", value: n((i) => can(i, "publish")), section: "prs" },
    { label: "In review", value: n((i) => i.status === "review"), section: "prs" },
    { label: "Merged", value: n((i) => i.status === "merged"), section: "analytics" },
  ];
  const att = attentionOf(repos, items, ctx.state);
  return (
    <>
      <div className="eng-cards" data-testid="eng-overview-cards">
        {cards.map((c) => (
          <button key={c.label} className={`eng-card ${c.tone === "bad" && c.value ? "bad" : ""}`} onClick={() => ctx.go(c.section)}>
            <span className="eng-card-value">{c.value}</span><span className="eng-card-label">{c.label}</span>
          </button>
        ))}
      </div>
      <Part title="Needs attention" test="eng-attention">
        {att.length ? (
          <ul className="eng-list">
            {att.map((a) => (
              <li key={a.key} className={`eng-row tone-${a.tone}`}>
                <span className="eng-grow">{a.text}</span>
                {a.item && <ItemActions ctx={ctx} item={a.item} actions={["retry", "publish"]} />}
                <button className="btn small" onClick={() => ctx.go(a.section)}>Open {SECTIONS.find((s) => s.id === a.section)?.label}</button>
              </li>
            ))}
          </ul>
        ) : <p className="muted">Nothing needs you right now.</p>}
      </Part>
      <Part title="Repositories">
        <table className="eng-table">
          <thead><tr><th>Repository</th><th>Policy</th><th>Team</th><th>Active</th><th>Open</th></tr></thead>
          <tbody>
            {repos.map((r) => {
              const mine = ctx.state.items.filter((i) => i.repo_id === r.id);
              return (
                <tr key={r.id}>
                  <td data-label="Repository"><strong>{r.slug}</strong>{r.paused && <span className="eng-chip warn">paused</span>}{r.error && <span className="eng-chip bad">error</span>}</td>
                  <td data-label="Policy">{modeLabel(r.mode)}</td>
                  <td data-label="Team"><TeamLink ctx={ctx} repo={r} /></td>
                  <td data-label="Active">{mine.filter((i) => active(i.status)).length} / {r.concurrency}</td>
                  <td data-label="Open">{mine.filter((i) => !done(i.status)).length}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Part>
    </>
  );
}

// ------------------------------------------------------------------------------------------------------ repositories

function Repositories({ ctx }: { ctx: Ctx }) {
  const [adding, setAdding] = useState(!ctx.state.repos.length);
  return (
    <>
      <Part title="Repositories" test="eng-repos"
        actions={!adding && <button className="btn small primary" onClick={() => setAdding(true)} disabled={ctx.state.recovery_failed} data-testid="eng-connect-open">Connect repository</button>}>
        {adding && <ConnectForm ctx={ctx} onDone={() => setAdding(false)} cancellable={ctx.state.repos.length > 0} />}
        {ctx.repos.length ? <div className="eng-stack">{ctx.repos.map((r) => <RepoCard key={r.id} ctx={ctx} repo={r} />)}</div>
          : !adding && <Empty title="No repository connected" />}
      </Part>
    </>
  );
}

function ConnectForm({ ctx, onDone, cancellable }: { ctx: Ctx; onDone: () => void; cancellable: boolean }) {
  const [slug, setSlug] = useState("");
  const [path, setPath] = useState("");
  const [base, setBase] = useState("main");
  const [tried, setTried] = useState(false);
  const problems = {
    slug: !SLUG_RE.test(slug.trim()) ? "Use owner/repository." : ctx.state.repos.some((r) => r.slug.toLowerCase() === slug.trim().toLowerCase()) ? "Already connected." : "",
    path: !path.trim().startsWith("/") && !path.trim().startsWith("~") ? "An absolute path to an existing local checkout." : "",
    base: !BASE_RE.test(base.trim()) ? "Enter a valid branch name." : "",
  };
  const bad = Object.values(problems).some(Boolean);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (bad) return;
    const body = { slug: slug.trim(), path: path.trim(), base: base.trim() };
    const ok = await confirmAction({
      title: `Connect ${body.slug}?`,
      message: `Engineering will use ${body.path} (base ${body.base}) and the host's Git and GitHub CLI sign-in to read ${body.slug}'s open issues. Check that its remote is ${body.slug}. Connecting does not start an agent.`,
      confirmLabel: "Connect", danger: false,
    });
    if (ok && await ctx.run("connect", () => connect(body), `Connected ${body.slug}.`)) onDone();
  };
  const field = (id: keyof typeof problems, label: string, value: string, set: (v: string) => void, hint: string, placeholder?: string) => (
    <label className="eng-field">
      <span>{label}</span>
      <input value={value} onChange={(e) => set(e.target.value)} placeholder={placeholder} aria-invalid={tried && !!problems[id]}
        aria-describedby={`eng-connect-${id}-hint`} data-testid={`eng-connect-${id}`} spellCheck={false} autoComplete="off" />
      <span id={`eng-connect-${id}-hint`} className={tried && problems[id] ? "eng-error" : "hint"}>{tried && problems[id] ? problems[id] : hint}</span>
    </label>
  );
  return (
    <form className="eng-form eng-panel" onSubmit={(e) => void submit(e)} aria-label="Connect a repository" data-testid="eng-connect-form">
      <div className="eng-grid3">
        {field("slug", "GitHub repository", slug, setSlug, "owner/repository on GitHub", "owner/repository")}
        {field("path", "Local checkout", path, setPath, "An existing clone on this server", "/home/me/src/repository")}
        {field("base", "Base branch", base, setBase, "Pull requests target this branch")}
      </div>
      <div className="eng-actions">
        <button className="btn primary" type="submit" disabled={ctx.busy("connect")} data-testid="eng-connect-submit">{!ctx.state.recovery_failed && ctx.busy("connect") ? "Connecting…" : "Connect"}</button>
        {cancellable && <button className="btn" type="button" onClick={onDone}>Cancel</button>}
      </div>
    </form>
  );
}

function RepoCard({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const [editing, setEditing] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const items = ctx.state.items.filter((i) => i.repo_id === repo.id);
  const running = items.some((i) => i.status === "running");
  const busy = ctx.busy(`repo:${repo.id}`);
  const inProgress = items.some((i) => i.status === "running" || i.intent || i.publication_pending);
  const remove = async () => {
    if (await confirmAction({ title: `Remove ${repo.slug}?`, confirmLabel: "Remove repository", danger: true,
      message: `Deletes this repository's Engineering settings, backlog, local tasks and attempt history. The checkout and GitHub issues and PRs stay intact.` })) {
      await ctx.run(`repo:${repo.id}`, () => removeRepo(repo.id), `Removed ${repo.slug}.`);
    }
  };
  return (
    <article className={`eng-panel ${repo.error ? "has-error" : ""}`} data-testid={`eng-repo-${repo.id}`} aria-label={repo.slug}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{repo.slug} {repo.paused && <span className="eng-chip warn">paused</span>} <span className="eng-chip">{modeLabel(repo.mode)}</span></h3>
          <div className="muted small mono">{repo.path} · {repo.base}</div>
          {repo.synced_at && <div className="muted small">Last synced {new Date(repo.synced_at).toLocaleString()}</div>}
          <div className="small">Team: <TeamLink ctx={ctx} repo={repo} /> · {items.filter((i) => i.number != null).length} issues, {items.filter((i) => i.number == null).length} local tasks{repo.auto_sync ? " · syncs on its own" : ""}</div>
        </div>
        <div className="eng-actions">
          <button className="btn small" disabled={busy} onClick={() => void ctx.run(`repo:${repo.id}`, () => syncRepo(repo.id), `Synced ${repo.slug}.`)} data-testid={`eng-sync-${repo.id}`}>
            {!ctx.state.recovery_failed && busy ? "Working…" : "Sync issues"}</button>
          <button className="btn small" aria-expanded={editing} disabled={ctx.state.recovery_failed} onClick={() => setEditing(!editing)} data-testid={`eng-repo-edit-${repo.id}`}>Settings</button>
          <button className="btn small" aria-expanded={replacing} disabled={ctx.state.recovery_failed} onClick={() => setReplacing(!replacing)} data-testid={`eng-replace-${repo.id}`}>Replace checkout</button>
          <button className="btn small danger" disabled={busy || inProgress} title={inProgress ? "Wait for runs and GitHub actions to finish" : undefined} onClick={() => void remove()}>Remove repository</button>
        </div>
      </div>
      {repo.error && <div className="eng-error" role="status" data-testid={`eng-repo-error-${repo.id}`}>{repo.error}</div>}
      {replacing && <ReplaceCheckout ctx={ctx} repo={repo} running={running} onDone={() => setReplacing(false)} />}
      {editing && <RepoSettingsForm ctx={ctx} repo={repo} onDone={() => setEditing(false)} />}
    </article>
  );
}

function ReplaceCheckout({ ctx, repo, running, onDone }: { ctx: Ctx; repo: Repo; running: boolean; onDone: () => void }) {
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const busy = ctx.busy(`repo:${repo.id}`);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (running || busy || !path.trim()) return;
    setError("");
    if (await ctx.run(`repo:${repo.id}`, async () => {
      try { return await replaceCheckout(repo.id, path.trim()); }
      catch (err) { setError(errText(err)); throw err; }
    }, `Replaced checkout for ${repo.slug}.`)) onDone();
  };
  return <form className="eng-form" onSubmit={(e) => void save(e)} aria-label={`Replace checkout for ${repo.slug}`}>
    <label className="eng-field">
      <span>Replacement checkout path</span>
      <input value={path} disabled={busy} spellCheck={false} onChange={(e) => { setPath(e.target.value); setError(""); }} data-testid={`eng-replace-path-${repo.id}`} />
      <span className="hint">Enter an absolute path on this server. Engineering switches only after checking the GitHub repository and every commit needed by outstanding work. The old checkout is untouched.</span>
    </label>
    {running && <div className="small warn">Wait for running missions or recover blocked launches before replacing the checkout.</div>}
    {error && <div className="eng-error" role="alert" data-testid={`eng-replace-error-${repo.id}`}>{error}</div>}
    <div className="eng-actions">
      <button className="btn primary small" disabled={running || busy || !path.trim()} data-testid={`eng-replace-save-${repo.id}`}>Validate and replace</button>
      <button type="button" className="btn small" disabled={busy} onClick={onDone}>Cancel</button>
    </div>
  </form>;
}

function RepoSettingsForm({ ctx, repo, onDone }: { ctx: Ctx; repo: Repo; onDone: () => void }) {
  const locked = ctx.state.items.some((i) => i.repo_id === repo.id && unlanded(i));
  const [pathDraft, setPath] = useState<{ original: string; value: string }>();
  const path = pathDraft?.original === repo.path ? pathDraft.value : repo.path;
  const [base, setBase] = useState(repo.base);
  const [setup, setSetup] = useState(repo.setup);
  const change: RepoSettings = {};
  if (!locked && path.trim() !== repo.path) change.path = path.trim();
  if (!locked && base.trim() !== repo.base) change.base = base.trim();
  if (setup !== repo.setup) change.setup = setup;
  const dirty = Object.keys(change).length > 0;
  const invalid = (!locked && (!/^[~/]/.test(path.trim()) || !BASE_RE.test(base.trim()))) || setup.length > 20000;
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || invalid) return;
    if (ctx.state.items.some((i) => i.repo_id === repo.id && active(i.status))
      && !(await confirmAction({ title: "Change repository settings?", message: change.path || change.base
        ? "Running missions keep their original inputs. Queued and future missions use the new checkout, base and setup."
        : "Running missions keep their original inputs. Queued and future missions use the new setup.", confirmLabel: "Save", danger: false }))) return;
    if (await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, change), `Saved ${repo.slug}.`)) onDone();
  };
  const id = useId();
  return (
    <form className="eng-form" onSubmit={(e) => void save(e)} aria-label={`Settings of ${repo.slug}`}>
      <div className="eng-grid3">
        <label className="eng-field"><span>Local checkout</span><input disabled={locked} value={locked ? repo.path : path} onChange={(e) => setPath({ original: repo.path, value: e.target.value })} spellCheck={false} data-testid="eng-settings-path" /></label>
        <label className="eng-field"><span>Base branch</span><input disabled={locked} value={locked ? repo.base : base} onChange={(e) => setBase(e.target.value)} spellCheck={false} data-testid="eng-settings-base" /></label>
      </div>
      {locked && <div className="small warn">Land or abandon outstanding work before changing the base or checkout here. To switch to another checkout of the same repository, choose Replace checkout. You can still change setup.</div>}
      <label className="eng-field">
        <span>Setup in each worktree</span>
        <textarea rows={3} value={setup} onChange={(e) => setSetup(e.target.value)} className="mono" spellCheck={false} aria-describedby={id} data-testid="eng-settings-setup"
          placeholder="e.g. python -m venv .venv && .venv/bin/pip install -e ." />
        <span id={id} className="hint">Runs with your account's permissions before the team starts. Never put credentials here.</span>
      </label>
      <div className="eng-actions">
        <button className="btn primary small" type="submit" disabled={!dirty || invalid || ctx.busy(`repo:${repo.id}`)} data-testid="eng-settings-save">Save</button>
        <button className="btn small" type="button" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------------ backlog

type StatusFilter = "open" | "all" | Status;

function Backlog({ ctx }: { ctx: Ctx }) {
  const [q, setQ] = usePersistentState("engineering.backlog.q", "");
  const [status, setStatus] = usePersistentState<StatusFilter>("engineering.backlog.status", "open");
  const [prio, setPrio] = usePersistentState<"" | Priority>("engineering.backlog.priority", "");
  const [label, setLabel] = usePersistentState("engineering.backlog.label", "");
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const labels = useMemo(() => [...new Set(ctx.items.flatMap((i) => i.labels))].sort(), [ctx.items]);
  const needle = q.trim().toLowerCase();
  const shown = ctx.items.filter((i) =>
    (status === "all" || (status === "open" ? !done(i.status) : i.status === status))
    && (!prio || i.priority === prio)
    && (!label || i.labels.includes(label))
    && (!needle || i.title.toLowerCase().includes(needle) || i.body.toLowerCase().includes(needle) || (i.number != null && `#${i.number}`.includes(needle))),
  ).sort(byPriority);
  const picked = shown.filter((i) => selected.has(i.id));
  const toggle = (id: string, on: boolean) => setSelected((s) => { const n = new Set(s); if (on) n.add(id); else n.delete(id); return n; });
  const all = shown.length > 0 && picked.length === shown.length;
  const allRef = useRef<HTMLInputElement>(null);
  useEffect(() => { if (allRef.current) allRef.current.indeterminate = picked.length > 0 && !all; }, [picked.length, all]);

  const queueable = picked.filter((i) => can(i, "queue"));
  const pending = picked.filter(i => ctx.busy(`item:${i.id}`));
  const blockedSelection = !!pending.length || ctx.busy("bulk");
  const protectedItems = picked.filter(i => !can(i, "edit"));
  const readOnly = !!protectedItems.length;
  const triageProblem = picked.some((i) => i.repo_id !== picked[0].repo_id) ? "Select items from one repository for AI triage."
    : picked.length > 40 ? "Select at most 40 items for AI triage." : "";
  const holdable = picked.filter((i) => can(i, "hold"));
  const bulkQueue = async () => {
    const blocked = queueable.filter((i) => blockers(i, ctx.state.items).length).length;
    const rehearsals = ctx.repos.filter((r) => teamOf(r, ctx.state)?.rehearsal && queueable.some((i) => i.repo_id === r.id && !releases(i)));
    const noTeam = [...new Set(queueable.map((i) => ctx.repoOf(i.repo_id)).filter((r) => r && !r.team_id).map((r) => r!.slug))];
    const ok = await ctx.confirmItems(picked, {
      title: `Queue ${queueable.length} item${queueable.length === 1 ? "" : "s"}?`,
      message: `New attempts start by priority within each repository's concurrency limit. Live teams send item text to their model provider.`
        + rehearsals.map((r) => ` ${r.slug}: ${rehearsalWarning}`).join("")
        + queueable.filter((i) => i.held_from === "merged").map((i) => ` ${mergeConfirmation(i)}`).join("")
        + (queueable.some((i) => releases(i) && i.held_from !== "merged") ? " Held verified or review items return to their previous status and automation may resume. Check GitHub first." : "")
        + queueable.map(observationEvidence).join("")
        + (blocked ? ` ${blocked} wait for prerequisites or a shared conflict key.` : "")
        + (noTeam.length ? ` ${noTeam.join(", ")} has no team yet.` : "")
        + (picked.length > queueable.length ? ` Skipped: ${picked.filter(i => !queueable.includes(i)).map(itemRef).join(", ")}.` : ""),
      confirmLabel: "Queue", danger: false,
    });
    if (!ok) return;
    await ctx.bulk("Queued", queueable, "dispatch");
    setSelected(new Set());
  };
  const bulkHold = async () => { await ctx.bulk("Held", holdable, (i) => act(i.id, "hold")); setSelected(new Set()); };
  const bulkPriority = async (p: Priority) => {
    const list = picked.filter((i) => i.priority !== p);
    if (!list.length) return;
    await ctx.bulk(`Set ${p} priority on`, list, (i) => act(i.id, "edit", { priority: p }));
  };
  const filtered = !!(needle || prio || label || status !== "open");

  return (
    <>
      <Part title="Backlog" test="eng-backlog"
        actions={<button className="btn small primary" aria-expanded={creating} onClick={() => setCreating(!creating)} disabled={ctx.state.recovery_failed || !ctx.state.repos.length} data-testid="eng-task-open">New task</button>}>
        {creating && <NewTask ctx={ctx} onDone={() => setCreating(false)} />}
        <div className="eng-filters" role="search" aria-label="Filter the backlog">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search title, text or #number" aria-label="Search the backlog" data-testid="eng-filter-q" />
          <select value={status} onChange={(e) => setStatus(e.target.value as StatusFilter)} aria-label="Status" data-testid="eng-filter-status">
            <option value="open">Open (not merged or closed)</option>
            <option value="all">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}
          </select>
          <select value={prio} onChange={(e) => setPrio(e.target.value as "" | Priority)} aria-label="Priority" data-testid="eng-filter-priority">
            <option value="">Any priority</option>
            {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          {labels.length > 0 && (
            <select value={label} onChange={(e) => setLabel(e.target.value)} aria-label="Label" data-testid="eng-filter-label">
              <option value="">Any label</option>
              {labels.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          )}
          {filtered && <button className="btn small" onClick={() => { setQ(""); setStatus("open"); setPrio(""); setLabel(""); }}>Clear filters</button>}
          {shown.length > 0 && (
            <label className="eng-check-label eng-select-all">
              <input ref={allRef} type="checkbox" checked={all} onChange={(e) => setSelected(e.target.checked ? new Set(shown.map((i) => i.id)) : new Set())} data-testid="eng-select-all" />
              <span>Select all {shown.length} shown</span>
            </label>
          )}
        </div>
        {picked.length > 0 && (
          <div className="eng-bulk" role="toolbar" aria-label="Selected items" data-testid="eng-bulk">
            <strong>{picked.length} selected</strong>
            {!ctx.state.recovery_failed && !!pending.length && <span className="small warn">Waiting for: {pending.map(itemRef).join(", ")}</span>}
            {readOnly && <span className="small warn">Protected from edits: {protectedItems.map(itemRef).join(", ")}</span>}
            {queueable.length < picked.length && <span className="small muted">Cannot queue: {picked.filter(i => !queueable.includes(i)).map(itemRef).join(", ")}</span>}
            {holdable.length < picked.length && <span className="small muted">Cannot hold: {picked.filter(i => !holdable.includes(i)).map(itemRef).join(", ")}</span>}
            <button className="btn small primary" disabled={!queueable.length || blockedSelection} onClick={() => void bulkQueue()} data-testid="eng-bulk-queue">Queue {queueable.length}</button>
            <button className="btn small" disabled={!holdable.length || blockedSelection} onClick={() => void bulkHold()} data-testid="eng-bulk-hold">Hold {holdable.length}</button>
            <label className="eng-inline">
              <span>Priority</span>
              <select value="" disabled={readOnly || blockedSelection} onChange={(e) => { if (e.target.value) void bulkPriority(e.target.value as Priority); }} data-testid="eng-bulk-priority">
                <option value="">Set…</option>
                {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <button className="btn small" onClick={() => setSelected(new Set())}>Clear selection</button>
          </div>
        )}
        {!picked.length && shown.length > 0 && <p className="small muted">Select up to 40 items from one repository for AI triage.</p>}
        {picked.length > 0 && (triageProblem ? <p className="small muted">{triageProblem}</p> :
          <EngineeringTriage key={JSON.stringify([[...selected], needle, status, prio, label, ctx.state.recovery_failed])} repoId={picked[0].repo_id} items={picked} disabled={blockedSelection || readOnly}
            names={Object.fromEntries(ctx.items.map((i) => [i.id, i.title]))} withItems={ctx.withItems} />)}
        {!ctx.items.length ? (
          <Empty title="The backlog is empty">{ctx.state.repos.length ? "Sync a repository to import its open issues, or describe a new task." : "Connect a repository first."}</Empty>
        ) : !shown.length ? <Empty title="Nothing matches these filters" /> : (
          <table className="eng-table eng-backlog" data-testid="eng-backlog-table">
            <thead>
              <tr>
                <th className="eng-check"><span className="sr-only">Selected</span></th>
                <th>Item</th><th>Priority</th><th>Status</th><th>Order</th><th><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((i) => <BacklogRow key={i.id} ctx={ctx} item={i} checked={selected.has(i.id)} onCheck={(on) => toggle(i.id, on)}
                open={open === i.id} onOpen={() => setOpen(open === i.id ? null : i.id)} />)}
            </tbody>
          </table>
        )}
      </Part>
    </>
  );
}

function BacklogRow({ ctx, item, checked, onCheck, open, onOpen }: { ctx: Ctx; item: Item; checked: boolean; onCheck: (on: boolean) => void; open: boolean; onOpen: () => void }) {
  const repo = ctx.repoOf(item.repo_id);
  const detail = diagnostic(item);
  const why = blockers(item, ctx.state.items);
  const detailId = `eng-item-detail-${item.id}`;
  return (
    <>
      <tr className={checked ? "selected" : ""} data-testid={`eng-item-${item.id}`}>
        <td className="eng-check"><input type="checkbox" checked={checked} onChange={(e) => onCheck(e.target.checked)} aria-label={`Select ${itemRef(item)}`} /></td>
        <td data-label="Item" className="eng-title-cell">
          <button className="link-btn eng-title" aria-expanded={open} aria-controls={detailId} onClick={onOpen}>{item.title || "(untitled)"}</button>
          <div className="small muted">
            <IssueLink item={item} />{ctx.state.repos.length > 1 && repo ? ` · ${repo.slug}` : ""}
            {item.labels.map((l) => <span key={l} className="eng-chip tag">{l}</span>)}
          </div>
        </td>
        <td data-label="Priority"><PriorityChip p={item.priority} /></td>
        <td data-label="Status"><StatusChip status={item.status} />{item.attempt > 0 && <span className="small muted"> try {item.attempt}</span>}{!ctx.state.recovery_failed && <ItemNotice item={item} repo={repo} />}
          {detail && (item.reason_code || item.status === "held" || item.publication_pending) && <div className="small">{detail}</div>}</td>
        <td data-label="Order" className="small">
          {item.depends_on.length > 0 && <div>after {item.depends_on.map((d) => { const x = ctx.state.items.find((i) => i.id === d); return x ? itemRef(x) : d; }).join(", ")}</div>}
          {item.conflicts.length > 0 && <div>apart: {item.conflicts.join(", ")}</div>}
          {why.length > 0 && !done(item.status) && <div className="warn" title={why.join("\n")}>blocked</div>}
        </td>
        <td data-label="Actions"><ItemActions ctx={ctx} item={item} actions={["queue", "hold", "retry", "refresh", "release-launch", "abandon"]} /></td>
      </tr>
      {open && (
        <tr className="eng-detail-row" id={detailId}>
          <td colSpan={6}>
            <div className="eng-detail">
              {item.body ? <pre className="eng-body">{item.body}</pre> : <p className="muted">No description.</p>}
              {detail && !item.reason_code && item.status !== "held" && !item.publication_pending && <p className="small"><strong>Status:</strong> {detail}</p>}
              {why.length > 0 && <ul className="small warn">{why.map((w) => <li key={w}>{w}</li>)}</ul>}
              <Triage ctx={ctx} item={item} />
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

/** Whether `from` (transitively) depends on `target`. */
function reaches(from: string, target: string, items: Item[], seen = new Set<string>()): boolean {
  if (from === target) return true;
  if (seen.has(from)) return false;
  seen.add(from);
  return (items.find((i) => i.id === from)?.depends_on ?? []).some((d) => reaches(d, target, items, seen));
}

/** Remember the saved values at the first edit. A poll can update a clean form but never replaces a draft. */
function useDraft<T>(saved: T) {
  const [edit, setEdit] = useState<{ original: T; value: T } | null>(null);
  const sig = JSON.stringify(saved);
  const reset = () => setEdit((current) => current === edit ? null : current);
  const update = (value: T) => setEdit(JSON.stringify(value) === sig ? null : { original: edit?.original ?? saved, value });
  const warning = edit && JSON.stringify(edit.original) !== sig && <div className="small warn" role="status">
    Saved values changed. Your draft is still here. Review your changes before saving.{" "}
    <button type="button" className="btn small" onClick={reset}>Reload saved values</button>
  </div>;
  return [edit?.value ?? saved, update, warning, reset, edit?.original ?? saved] as const;
}

function Triage({ ctx, item }: { ctx: Ctx; item: Item }) {
  const [draft, update, warning, reset, original] = useDraft({ priority: item.priority, deps: item.depends_on, keys: item.conflicts.join(", ") });
  const { priority, deps, keys } = draft;
  const [find, setFind] = useState("");
  const peers = ctx.state.items.filter((i) => i.repo_id === item.repo_id && i.id !== item.id).sort(byPriority);
  const candidates = peers.filter((i) => !find || i.title.toLowerCase().includes(find.toLowerCase()) || `#${i.number}`.includes(find));
  const conflicts = [...new Set(keys.split(",").map((k) => k.trim()).filter(Boolean))];
  const tooMany = deps.length > 50 || conflicts.length > 20 || conflicts.some((k) => k.length > 100);
  const cycle = deps.find((d) => reaches(d, item.id, ctx.state.items.map((i) => (i.id === item.id ? { ...i, depends_on: deps } : i))) && d !== item.id);
  const known = [...new Set(ctx.state.items.filter((i) => i.repo_id === item.repo_id).flatMap((i) => i.conflicts))];
  const patch = schedulePatch({ priority: original.priority, depends_on: original.deps, conflicts: original.keys ? original.keys.split(", ") : [] }, { priority, depends_on: deps, conflicts });
  const dirty = Object.keys(patch).length > 0;
  const listId = useId();
  const save = (e: React.FormEvent) => {
    e.preventDefault();
    if (!can(item, "edit") || !dirty || cycle || tooMany) return;
    void ctx.run(`item:${item.id}`, () => act(item.id, "edit", patch), `Saved triage of ${itemRef(item)}.`).then((ok) => { if (ok) reset(); });
  };
  return (
    <form className="eng-form eng-triage" onSubmit={save} aria-label={`Triage ${itemRef(item)}`} data-testid={`eng-triage-${item.id}`}>
      {warning}
      <div className="eng-grid3">
        <label className="eng-field">
          <span>Priority</span>
          <select value={priority} onChange={(e) => update({ ...draft, priority: e.target.value as Priority })} data-testid="eng-triage-priority">
            {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        <label className="eng-field">
          <span>Conflict keys</span>
          <input value={keys} onChange={(e) => update({ ...draft, keys: e.target.value })} list={listId} placeholder="e.g. migrations, api-schema" spellCheck={false} data-testid="eng-triage-conflicts" />
          <datalist id={listId}>{known.map((k) => <option key={k} value={k} />)}</datalist>
          <span className="hint">Items sharing a key never run at the same time. Separate keys with commas.</span>
        </label>
      </div>
      <fieldset className="eng-deps">
        <legend>Must land first</legend>
        {peers.length > 8 && <input type="search" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find an item" aria-label="Find a prerequisite" />}
        {peers.length ? (
          <div className="eng-deps-list">
            {candidates.map((p) => (
              <label key={p.id} className="eng-check-label">
                <input type="checkbox" checked={deps.includes(p.id)} onChange={(e) => update({ ...draft, deps: e.target.checked ? [...deps, p.id] : deps.filter((d) => d !== p.id) })}
                  data-testid={`eng-triage-dep-${p.id}`} />
                <span>{itemRef(p)} {p.number != null && clip(p.title, 60)} <StatusChip status={p.status} /></span>
              </label>
            ))}
          </div>
        ) : <span className="muted small">No other item in this repository.</span>}
      </fieldset>
      {cycle && <div className="eng-error" role="alert">That makes a cycle: {itemRef(ctx.state.items.find((i) => i.id === cycle) ?? { number: null, title: cycle })} already waits for this item.</div>}
      {tooMany && <div className="eng-error" role="alert">Use at most 50 prerequisites and 20 conflict keys of up to 100 characters each.</div>}
      <div className="eng-actions">
        <button className="btn primary small" type="submit" disabled={!can(item, "edit") || !dirty || !!cycle || tooMany || ctx.busy(`item:${item.id}`)} data-testid="eng-triage-save">Save triage</button>
        {dirty && <button className="btn small" type="button" onClick={reset}>Reset</button>}
      </div>
    </form>
  );
}

function NewTask({ ctx, onDone }: { ctx: Ctx; onDone: () => void }) {
  const [repo, setRepo] = useState(() => (ctx.repos.length === 1 ? ctx.repos[0].id : ""));
  const [text, setText] = usePersistentState("engineering.task.draft", "");
  const [title, setTitle] = useState<string | null>(null);
  const draft = draftTask(text);
  const finalTitle = (title ?? draft.title).trim();
  const ready = !!ctx.repoOf(repo) && !!finalTitle && finalTitle.length <= 500 && draft.body.length <= 100000;
  const textId = useId();
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    const r = ctx.repoOf(repo);
    if (await ctx.run("task", () => addTask(repo, { title: finalTitle, body: draft.body }), `Added a local task to ${r?.slug ?? "the repository"}.`)) {
      setText("");
      setTitle(null);
      onDone();
    }
  };
  return (
    <form className="eng-form eng-panel" onSubmit={(e) => void submit(e)} aria-label="New local task" data-testid="eng-task-form">
      <label className="eng-field">
        <span>Repository</span>
        <select value={repo} onChange={(e) => setRepo(e.target.value)} data-testid="eng-task-repo" required>
          <option value="" disabled>Choose a repository…</option>
          {ctx.state.repos.map((r) => <option key={r.id} value={r.id}>{r.slug}</option>)}
        </select>
      </label>
      <label className="eng-field">
        <span>Describe the task</span>
        <textarea id={textId} rows={4} value={text} onChange={(e) => { setText(e.target.value); setTitle(null); }} data-testid="eng-task-text"
          placeholder={"Reject non-Boolean feasibility values before ranking.\n\nTrue and false pass; strings, null and numbers raise a validation error with the field name."} />
        <span className="hint">Write it as you would to a colleague: the first line becomes the title, the rest the description. It stays a local task, not a GitHub issue.</span>
      </label>
      {draft.title && (
        <div className="eng-preview" data-testid="eng-task-preview">
          <label className="eng-field">
            <span>Title</span>
            <input value={title ?? draft.title} onChange={(e) => setTitle(e.target.value)} data-testid="eng-task-title" />
          </label>
          {draft.body && <div className="small"><span className="muted">Description</span><pre className="eng-body">{draft.body}</pre></div>}
        </div>
      )}
      <div className="eng-actions">
        <button className="btn primary" type="submit" disabled={!ready || ctx.busy("task")} data-testid="eng-task-submit">{!ctx.state.recovery_failed && ctx.busy("task") ? "Adding…" : "Add task"}</button>
        <button className="btn" type="button" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------------ teams

/** A team among those of its project: its name and how it works. */
const teamOption = (t: Team) => [t.name, t.rehearsal ? "Rehearsal (simulated)" : t.provider].filter(Boolean).join(" · ");

/** A Studio workspace among the others: whether it is the configured one, and whether it can be used now. */
function workspaceOption(name: string, state: State) {
  const status = state.stores.find((s) => s.name === name);
  return workspaceLabel(name) + (name === state.default_store && name !== "default" ? " (default)" : "")
    + (state.stores.length && !status?.ready ? " (unavailable)" : "");
}

function Teams({ ctx }: { ctx: Ctx }) {
  const order = workspacesOf(ctx.state);
  const teams = [...ctx.state.teams].sort((a, b) => order.indexOf(a.store) - order.indexOf(b.store));
  return (
    <>
      <Part title="Team of each repository" test="eng-teams">
        <p className="muted small">A team is a saved Task Force of an Agent Studio project. Each repository can use a team from any Studio workspace. Open Studio to change its roles, models or workflow.</p>
        {!ctx.repos.length ? <Empty title="No repository connected" /> : (
          <div className="eng-stack">{ctx.repos.map((r) => <TeamPicker key={r.id} ctx={ctx} repo={r} />)}</div>
        )}
      </Part>
      <Part title="Available teams" test="eng-team-list">
        {teams.length ? (
          <ul className="eng-list">
            {teams.map((t) => {
              const users = ctx.state.repos.filter((r) => storeOf(r, ctx.state) === t.store && r.project_id === t.project_id && r.team_id === t.team_id);
              return (
                <li key={teamKey(t.store, t.project_id, t.team_id)} className="eng-row">
                  <div className="eng-grow">
                    <strong>{teamLabel(t, ctx.state)}</strong>
                    {t.description && <div className="small muted">{t.description}</div>}
                    {users.length > 0 && <div className="small">Works on {users.map((u) => u.slug).join(", ")}</div>}
                  </div>
                  <button className="btn small" onClick={() => ctx.onOpenStudio(t.project_id, t.team_id, t.store)}>Open in Studio</button>
                </li>
              );
            })}
          </ul>
        ) : (
          <Empty title="No saved team in Agent Studio">
            Create a Task Force in an Agent Studio project, then come back to choose it.
            <div><button className="btn" onClick={() => ctx.onOpenStudio("")} data-testid="eng-open-studio">Open Agent Studio</button></div>
          </Empty>
        )}
      </Part>
    </>
  );
}

/** A repository's team being chosen: a Studio workspace, one of its projects with a team, then a team of that
    project ("": no team). `null`: the first one there. */
type TeamChoice = { store: string; project: string | null; team: string | null };

function TeamPicker({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const { state } = ctx;
  const [creating, setCreating] = useState(false);
  const store = storeOf(repo, state);
  const team = teamOf(repo, state);
  const [pick, setPick] = useState<TeamChoice>({ store, project: repo.project_id || null, team: repo.team_id });
  useEffect(() => setPick({ store, project: repo.project_id || null, team: repo.team_id }), [store, repo.project_id, repo.team_id]);
  const id = useId();
  const workspaces = workspacesOf(state);
  const here = state.teams.filter((t) => t.store === pick.store);
  const own = pick.store === store;
  const projectList = [...new Map(here.map((t) => [t.project_id, t.project_name || t.project_id])).entries()];
  // The saved team, gone from Studio, stays in its workspace and project until another is chosen.
  const missing = own && repo.project_id && repo.team_id && !team ? repo.project_id : null;
  if (missing && !projectList.some(([p]) => p === missing)) projectList.push([missing, `${missing} (no team available)`]);
  const project = projectList.find(([p]) => p === pick.project)?.[0] ?? projectList[0]?.[0] ?? "";
  const options = here.filter((t) => t.project_id === project);
  const values = [...(missing === project ? [repo.team_id] : []), ...options.map((t) => t.team_id)];
  // "No team" ("") is chosen in the saved workspace; elsewhere it only says there is no team to choose.
  const first = options[0]?.team_id ?? "";
  const choice = pick.team === null ? first : values.includes(pick.team) ? pick.team : own ? "" : first;
  const chosen = options.find((t) => t.team_id === choice) ?? null;
  const changed = choice ? !own || project !== repo.project_id || choice !== repo.team_id : own && !!repo.team_id;
  // Back in the saved workspace or project, the saved team is chosen again; elsewhere the first team there.
  const pickStore = (s: string) => setPick(s === store ? { store, project: repo.project_id || null, team: repo.team_id } : { store: s, project: null, team: null });
  const pickProject = (p: string) => setPick({ store: pick.store, project: p, team: own && p === repo.project_id ? repo.team_id : null });
  const save = async () => {
    const label = chosen ? teamLabel(chosen, state) : "no team";
    const running = state.items.filter((i) => i.repo_id === repo.id && active(i.status)).length;
    if (running && !(await confirmAction({
      title: `Change the team of ${repo.slug}?`, confirmLabel: "Change team", danger: false,
      message: `Running missions keep their team and workspace. Queued and future missions use ${label}.`,
    }))) return;
    await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, chosen
      ? { studio_store: chosen.store, project_id: chosen.project_id, team_id: chosen.team_id } : { project_id: "", team_id: "" }),
    chosen ? `${repo.slug} now works with ${label}.` : `${repo.slug} has no team now.`);
  };
  return (
    <div className="eng-panel" role="group" aria-labelledby={`${id}-repo`} data-testid={`eng-team-${repo.id}`}>
      <strong id={`${id}-repo`}>{repo.slug}</strong>
      <div className="eng-grid3">
        {workspaces.length > 1 && <label className="eng-field"><span>Studio workspace</span>
          <select value={pick.store} onChange={(e) => pickStore(e.target.value)} data-testid={`eng-team-store-${repo.id}`}>
            {workspaces.map((s) => <option key={s} value={s}>{workspaceOption(s, state)}</option>)}
          </select>
        </label>}
        <label className="eng-field"><span>Project</span>
          <select value={project} disabled={!projectList.length} onChange={(e) => pickProject(e.target.value)} data-testid={`eng-team-project-${repo.id}`}>
            {projectList.length ? projectList.map(([p, name]) => <option key={p} value={p}>{name}</option>) : <option value="">No project with a team</option>}
          </select>
        </label>
        <label className="eng-field"><span>Team</span>
          <select value={choice} disabled={!own && !options.length} onChange={(e) => setPick({ ...pick, project, team: e.target.value })} data-testid={`eng-team-select-${repo.id}`}>
            {(own || !options.length) && <option value="">{own ? "No team" : "No team yet"}</option>}
            {missing === project && <option value={repo.team_id}>{repo.team_id} (no longer in Studio)</option>}
            {options.map((t) => <option key={t.team_id} value={t.team_id}>{teamOption(t)}</option>)}
          </select>
        </label>
      </div>
      {repo.project_id && repo.team_id && !team && <span className="eng-error">This team is no longer in Agent Studio: choose another before queueing.</span>}
      {workspaces.length > 1 && !here.length && <p className="small muted" data-testid={`eng-team-empty-${repo.id}`}>
        The {workspaceLabel(pick.store)} workspace has no team yet: create a ready-made team, or design one
        in <button className="link-btn" onClick={() => ctx.onOpenStudio("", undefined, pick.store)}>Agent Studio</button>.</p>}
      <div className="eng-actions">
        <button className="btn small primary" disabled={!changed || ctx.busy(`repo:${repo.id}`)} onClick={() => void save()} data-testid={`eng-team-save-${repo.id}`}>Use this team</button>
        <button className="btn small" aria-expanded={creating} disabled={state.recovery_failed} onClick={() => setCreating(!creating)}>Create a ready-made team</button>
        {repo.project_id && <button className="btn small" onClick={() => ctx.onOpenStudio(repo.project_id, repo.team_id, store)} data-testid={`eng-team-design-${repo.id}`}>Open in designer</button>}
      </div>
      {creating && <CreateTeam key={pick.store} ctx={ctx} repo={repo} store={pick.store} project={project} close={() => setCreating(false)} />}
    </div>
  );
}

// The Model menu's entry for an ID the provider's list lacks ("" is the provider's default).
const OTHER_MODEL = "__custom__";
// The seconds one agent call of a live team may take: what a live Model allows, and the team's default.
const CALL_LIMIT = { min: 10, max: 3500, default: 3500 };

/** A ready-made team for `repo` in a project of the Studio workspace `store`, by default `project` as it was when
    the form opened (the picker opens the form again for another workspace). */
function CreateTeam({ ctx, repo, store, project: preferred, close }: { ctx: Ctx; repo: Repo; store: string; project: string; close: () => void }) {
  const [options, setOptions] = useState<Projects>();
  const [error, setError] = useState("");
  const [wanted] = useState(preferred);
  const [project, setProject] = useState("");
  const [name, setName] = useState("");
  const [live, setLive] = useState(false);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [typed, setTyped] = useState(false);
  const [variant, setVariant] = useState("");
  const [limit, setLimit] = useState(String(CALL_LIMIT.default));
  const [list, setList] = useState<ModelList>();
  const [listError, setListError] = useState("");
  useEffect(() => {
    let current = true;
    projects(store).then((result) => {
      if (!current) return;
      setOptions(result);
      setProject(result.projects.find((p) => p.project_id === wanted)?.project_id ?? result.projects[0]?.project_id ?? "");
      setProvider(result.providers[0] ?? "");
    }).catch((e) => {
      if (!current) return;
      if (e instanceof ApiError && e.status === 404 && e.code === "store_missing") setOptions({ projects: [], providers: [], live_enabled: false });
      else setError(errText(e));
    });
    return () => { current = false; };
  }, [store, wanted]);
  useEffect(() => {
    if (!live || !provider) return;
    let current = true;
    providerModels(provider).then((result) => {
      if (current) { setList(result); setListError(""); }
    }).catch((e) => {
      if (current) { setList(undefined); setListError(errText(e)); }
    });
    return () => { current = false; };
  }, [live, provider]);
  if (error) return <div role="alert" className="eng-error">{error}</div>;
  if (!options) return <p>Loading projects…</p>;
  const where = workspacesOf(ctx.state).length > 1 ? ` in the ${workspaceLabel(store)} workspace` : "";
  if (!options.projects.length) return <p>No project yet{where}. Open Agent Studio to {store === ctx.state.default_store ? "set up the default workspace and " : ""}create
    a project first. <button className="btn" onClick={() => ctx.onOpenStudio("", undefined, store)}>Open Agent Studio</button></p>;
  const canLive = options.live_enabled && !!options.providers.length;
  const busy = ctx.busy(`repo:${repo.id}`);
  const loadingModels = !list && !listError;
  const levels = list ? variantsFor(list, model.trim()) : [];
  const pickProvider = (p: string) => { setProvider(p); setModel(""); setTyped(false); setVariant(""); setList(undefined); setListError(""); };
  // a reasoning level the new model does not offer goes back to the default
  const changeModel = (id: string) => {
    setModel(id);
    if (list && !variantsFor(list, id.trim()).includes(variant)) setVariant("");
  };
  const pickModel = (v: string) => { setTyped(v === OTHER_MODEL); changeModel(v === OTHER_MODEL ? "" : v); };
  const modelNote = listError ? `Couldn’t load the models of ${provider} (${listError}). Use Provider default or enter an ID under Other…` : list?.note;
  const seconds = Number(limit);
  const badLimit = live && (!Number.isInteger(seconds) || seconds < CALL_LIMIT.min || seconds > CALL_LIMIT.max);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (badLimit) return;
    if (live && !(await confirmAction({ title: `Use a live team on ${repo.slug}?`, confirmLabel: "Create and use team", danger: false,
      message: `Queued and future assignments may send issue text and code to ${provider}. Agents can change code with your account's permissions.` }))) return;
    await ctx.run(`repo:${repo.id}`, async () => {
      const team = await createTeam({ store, project_id: project, name: name.trim() || undefined, ...(live ? { provider, model: model.trim() || undefined, variant: variant || undefined, timeoutSeconds: seconds } : {}) });
      close();
      try { await saveRepo(repo.id, { studio_store: team.store, project_id: team.project_id, team_id: team.team_id }); }
      catch (e) { throw new Error(`Created ${teamLabel(team, ctx.state)} in Studio. Select it with Use this team. ${errText(e)}`); }
    }, `${repo.slug} now uses a ${live ? "live" : "simulated rehearsal"} team.`);
  };
  return <form className="eng-form" onSubmit={submit}>
    <p className="small">Create an engineer and independent QA{where} for queued and future assignments. Running missions keep their team.</p>
    <div className="eng-grid3">
      <label className="eng-field">Studio project<select value={project} onChange={(e) => setProject(e.target.value)}>
        {options.projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
      </select></label>
      <label className="eng-field">Team name<input value={name} onChange={(e) => setName(e.target.value)} placeholder="Optional" /></label>
      <label className="eng-field">Team type<select value={live ? "live" : "rehearsal"} onChange={(e) => setLive(e.target.value === "live")}>
        <option value="rehearsal">Rehearsal (simulated)</option><option value="live" disabled={!canLive}>Live</option>
      </select></label>
      {live && <>
        <label className="eng-field">Provider<select value={provider} onChange={(e) => pickProvider(e.target.value)}>
          {options.providers.map((p) => <option key={p}>{p}</option>)}
        </select></label>
        <label className="eng-field">Model<select value={typed ? OTHER_MODEL : model} disabled={loadingModels || list?.can_select_model === false} onChange={(e) => pickModel(e.target.value)}>
          <option value="">{loadingModels ? "Loading models…" : `Provider default${list?.default_model ? ` (${list.default_model})` : ""}`}</option>
          {list?.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          <option value={OTHER_MODEL}>Other…</option>
        </select></label>
        {typed && <label className="eng-field">Model ID<input value={model} onChange={(e) => changeModel(e.target.value)} placeholder="Provider default" /></label>}
        {levels.length > 0 && <label className="eng-field">Reasoning level<select value={variant} onChange={(e) => setVariant(e.target.value)}>
          <option value="">{`Default${list?.default_variant ? ` (${list.default_variant})` : ""}`}</option>
          {levels.map((v) => <option key={v} value={v}>{v}</option>)}
        </select></label>}
        <label className="eng-field"><span>Time limit per call</span>
          <input type="number" min={CALL_LIMIT.min} max={CALL_LIMIT.max} value={limit} onChange={(e) => setLimit(e.target.value)} aria-invalid={badLimit} />
          <span className={badLimit ? "eng-error" : "hint"}>{badLimit ? `${CALL_LIMIT.min} to ${CALL_LIMIT.max} seconds` : "Seconds each agent call may take"}</span></label>
      </>}
    </div>
    {live && modelNote && <p className="small" role="status">{modelNote}</p>}
    {!live && <p className="small">Rehearsal replies are simulated. The team changes no code.{!canLive && " Live providers are unavailable."}</p>}
    <div className="eng-actions"><button className="btn primary" disabled={busy || badLimit}>Create and use team</button>
      <button className="btn" type="button" onClick={close}>Cancel</button></div>
  </form>;
}

// Usage is a snapshot on entry, filter change or explicit refresh. Polls replace repo objects every few seconds.
function useUsage(repos: Repo[]) {
  const key = JSON.stringify(repos.map((r) => r.id).sort());
  const [version, setVersion] = useState(0);
  const [data, setData] = useState<Record<string, Usage>>({});
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let current = true;
    setLoading(true);
    setErrors([]);
    setData({});
    const ids: string[] = JSON.parse(key);
    void Promise.allSettled(ids.map(usage)).then((results) => {
      if (!current) return;
      const items: Record<string, Usage> = {};
      const failures: string[] = [];
      results.forEach((r, index) => {
        if (r.status === "fulfilled") Object.assign(items, r.value.items);
        else failures.push(`Usage unavailable for ${ids[index]}: ${errText(r.reason)}`);
      });
      setErrors(failures);
      setData(items);
      setLoading(false);
    });
    return () => { current = false; };
  }, [key, version]);
  const controls = <div className="eng-actions">
    <button className="btn small" disabled={loading} onClick={() => setVersion((v) => v + 1)}>{loading ? "Loading usage…" : "Refresh usage"}</button>
    {errors.map((e) => <span className="eng-error small" key={e}>{e}</span>)}
  </div>;
  return { data, controls };
}

function measured(rows: (Usage | undefined)[], field: "tokens" | "cost_usd") {
  const values = rows.flatMap((r) => r?.[field] == null ? [] : [r[field]]);
  if (!values.length) return "unknown";
  const total = values.reduce((a, b) => a + b, 0);
  const complete = values.length === rows.length && rows.every((r) => field === "tokens" ? r?.tokens_complete : r?.complete);
  const text = field === "tokens" ? String(total) : total.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 8 });
  return text + (complete ? "" : " (partial)");
}

// ------------------------------------------------------------------------------------------------------ missions

const MISSION_ORDER: Status[] = ["running", "queued", "failed", "verified", "review", "held", "backlog", "merged", "closed"];

function Missions({ ctx }: { ctx: Ctx }) {
  const { data, controls } = useUsage(ctx.repos);
  const [scope, setScope] = usePersistentState<"current" | "all">("engineering.missions.scope", "current");
  const list = ctx.items.filter((i) => i.mission_id || i.attempt > 0 || active(i.status) || i.status === "held")
    .filter((i) => scope === "all" || !done(i.status))
    .sort((a, b) => MISSION_ORDER.indexOf(a.status) - MISSION_ORDER.indexOf(b.status) || byPriority(a, b));
  return (
    <Part title="Missions" test="eng-missions" actions={
      <label className="eng-inline">
        <span>Show</span>
        <select value={scope} onChange={(e) => setScope(e.target.value as "current" | "all")} data-testid="eng-missions-scope">
          <option value="current">Current work</option>
          <option value="all">Including merged and closed</option>
        </select>
      </label>
    }>
      {controls}
      {!list.length ? <Empty title="No mission yet">Queue work in the Backlog: each attempt shows here with its revision, checks and evidence.</Empty> : (
        <div className="eng-stack">{list.map((i) => <MissionCard key={i.id} ctx={ctx} item={i} meter={data[i.id]} />)}</div>
      )}
    </Part>
  );
}

function MissionCard({ ctx, item, meter }: { ctx: Ctx; item: Item; meter?: Usage }) {
  const repo = ctx.repoOf(item.repo_id);
  const detail = diagnostic(item);
  // The current attempt's mission stays in its workspace (before one was recorded: the configured one), whatever the
  // repository uses now.
  const entry = item.missions.find((m) => m.run_key === item.run_key);
  const [store, project] = entry?.project_id ? [entry.store || ctx.state.default_store, entry.project_id]
    : [repo ? storeOf(repo, ctx.state) : ctx.state.default_store, repo?.project_id];
  const why = blockers(item, ctx.state.items);
  return (
    <article className={`eng-panel mission status-${item.status}`} data-testid={`eng-mission-${item.id}`} aria-label={`${itemRef(item)} ${item.title}`}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{item.title} <StatusChip status={item.status} /></h3>
          <div className="small muted"><IssueLink item={item} /> · {repo?.slug ?? "unknown repository"} · attempt {item.attempt} · Attempts remaining: {item.attempts_left}
            {item.mission_id && <> · mission <span className="mono">{item.mission_id}</span></>}</div>
        </div>
        <ItemActions ctx={ctx} item={item} actions={["queue", "retry", "hold", "publish", "refresh", "release-launch", "abandon"]} />
        {project && <button className="btn small" onClick={() => ctx.onOpenStudio(project, undefined, store)}>Open in Studio</button>}
      </div>
      {!ctx.state.recovery_failed && <ItemNotice item={item} repo={repo} />}
      {detail && <p className={item.status === "failed" ? "eng-error" : "small"}>{detail}</p>}
      <div className="small">Tokens: {measured([meter], "tokens")} · Cost: {measured([meter], "cost_usd")}
        {meter?.reasons.map((reason) => <div className="muted" key={reason}>{reason}</div>)}</div>
      {(!!item.missions.length || !!item.abandoned_prs.length) && <details><summary>Attempt history ({item.missions.length})</summary>
        <ol className="small">{item.missions.map((m) => <li key={m.run_key}>
          <strong>Attempt {m.attempt} · {m.kind} · {m.status === "recovery_blocked" ? "recovery blocked" : m.status}</strong> · {m.mission_id || m.run_key}
          {m.authority && <div>Authorized by: {m.authority === "owner" ? "owner" : `automatic ${m.authority}`}</div>}
          {m.candidate && <div>Unverified candidate: <span className="mono">{m.candidate}</span></div>}
          {m.reselect && <div>Feedback was not delivered. It will be selected again before retry.</div>}
          <div className="muted">{m.started_at && new Date(m.started_at).toLocaleString()}{m.finished_at && ` – ${new Date(m.finished_at).toLocaleString()}`}</div>
          {m.detail && <div>{m.detail}</div>}
        </li>)}</ol>
        {item.abandoned_prs.map((pr, index) => <div className="small" key={index}>
          Attempt {pr.attempt} · Abandoned PR {githubUrl(pr.pr_url) ? <a href={pr.pr_url} target="_blank" rel="noreferrer">#{pr.pr_number}</a> : `#${pr.pr_number}`} · {pr.pr_state} · head {pr.head_sha} · base {pr.pr_base}{ownership(pr)}
          <div title={pr.remote_head ?? undefined}>{branchEvidence(pr.remote_head)}</div>
          {pr.payload && <div>Payload digest: {pr.payload}</div>}
          <div>{pr.detail}</div>
        </div>)}
      </details>}
      {!ctx.state.recovery_failed && item.status === "queued" && why.length > 0 && <p className="small warn">Waiting: {why.join("; ")}</p>}
      <dl className="eng-facts">
        {item.base_sha && <><dt>Base</dt><dd className="mono">{shortSha(item.base_sha)}</dd></>}
        {item.branch && <><dt>Branch</dt><dd className="mono">{item.branch}</dd></>}
        {item.commit && <><dt>Verified commit</dt><dd className="mono" title={item.commit}>{shortSha(item.commit)}</dd></>}
        {item.pr_number != null && <><dt>Pull request</dt><dd>{githubUrl(item.pr_url) ? <a href={item.pr_url} target="_blank" rel="noreferrer">#{item.pr_number}</a> : `#${item.pr_number}`}</dd></>}
      </dl>
      <Feedback item={item} />
      {item.evidence && <details data-testid={`eng-evidence-${item.id}`}><summary>Evidence: commands and test results</summary><pre className="eng-body">{item.evidence}</pre></details>}
    </article>
  );
}

// ------------------------------------------------------------------------------------------------------ pull requests

function Feedback({ item }: { item: Item }) {
  const pending = (item.status === "queued" || item.status === "held") && item.revision_instructions;
  if (!pending && !item.feedback && !item.feedback_omitted && !item.feedback_oversized) return null;
  return <div className="small">
    {pending && <details open><summary>Pending revision instructions</summary><pre className="eng-body">{pending}</pre></details>}
    {item.feedback && <details open><summary>Latest feedback</summary><pre className="eng-body">{item.feedback}</pre></details>}
    {item.feedback_omitted > 0 && <div className="warn">{item.feedback_omitted} feedback observations omitted</div>}
    {item.feedback_oversized > 0 && <div className="warn">{item.feedback_oversized} oversized feedback event{item.feedback_oversized === 1 ? "" : "s"}</div>}
    {githubUrl(item.pr_url) && <a href={item.pr_url} target="_blank" rel="noreferrer">Review feedback on GitHub</a>}
  </div>;
}

function PullRequests({ ctx }: { ctx: Ctx }) {
  const ready = ctx.items.filter((i) => can(i, "publish")).sort(byPriority);
  const branches = ctx.items.filter((i) => !i.pr_number && !can(i, "publish") && (i.publication_pending || i.intent === "publish" || can(i, "revise") || (["held", "failed", "verified"].includes(i.status) && i.branch)));
  const finished = (i: Item) => done(i.status) || ["closed", "merged"].includes(i.pr_state);
  const open = ctx.items.filter((i) => i.pr_number != null && !finished(i) && !ready.includes(i)).sort(byPriority);
  const closed = ctx.items.filter((i) => i.pr_number != null && finished(i) && !ready.includes(i));
  return (
    <>
      <Part title="Ready to publish" test="eng-prs-ready">
        {ready.length ? <div className="eng-stack">{ready.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div>
          : <p className="muted">No verified change waits to be published.</p>}
      </Part>
      {!!branches.length && <Part title="Held and failed branches"><div className="eng-stack">{branches.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div></Part>}
      <Part title="Open pull requests" test="eng-prs-open">
        {open.length ? <div className="eng-stack">{open.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div>
          : <p className="muted">No open pull request from Engineering.</p>}
      </Part>
      {closed.length > 0 && (
        <Part title="Merged and closed">
          <div className="eng-stack">{closed.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div>
        </Part>
      )}
    </>
  );
}

function PrCard({ ctx, item }: { ctx: Ctx; item: Item }) {
  const repo = ctx.repoOf(item.repo_id);
  const detail = diagnostic(item);
  const [revising, setRevising] = useState(false);
  const [feedback, setFeedback] = useState("");
  const auto = repo && (repo.paused ? "Paused" : MODES.find((m) => m.id === repo.mode)?.text);
  const revisable = can(item, "revise");
  const revise = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!revisable || !feedback.trim()) return;
    if (await ctx.run(`item:${item.id}`, () => act(item.id, "revise", { feedback: feedback.trim() }), `Asked for a revision of ${itemRef(item)}.`)) {
      setFeedback("");
      setRevising(false);
    }
  };
  return (
    <article className="eng-panel" data-testid={`eng-pr-${item.id}`} aria-label={item.pr_number != null ? `Pull request #${item.pr_number}` : item.title}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{item.pr_number != null && (githubUrl(item.pr_url) ? <a href={item.pr_url} target="_blank" rel="noreferrer">#{item.pr_number}</a> : `#${item.pr_number}`)} {item.title}</h3>
          <div className="small muted"><IssueLink item={item} /> · {repo?.slug} · {item.branch && <span className="mono">{item.branch}</span>} {item.commit && <>at <span className="mono">{shortSha(item.commit)}</span></>}</div>
          <div className="eng-chips">
            <StatusChip status={item.status} />
            {item.pr_state && <span className="eng-chip">{item.pr_state.toLowerCase()}</span>}
            {item.pr_number != null && <Ci ci={item.ci} />}
            {item.pr_number != null && <span className={`eng-chip ${item.approved ? "ci-ok" : ""}`}>{item.approved ? "approved" : "not approved"}</span>}
            {stale(item) ? <span className="eng-chip bad" title={`PR head ${shortSha(item.head_sha)}, published ${shortSha(item.published_sha)}`}>head changed since publication</span>
              : item.status === "verified" && item.pr_number && item.commit !== item.published_sha && <span className="eng-chip">Verified revision awaiting publication</span>}
          </div>
          {repo && auto && <div className="small muted">{modeLabel(repo.mode)}: {auto}</div>}
        </div>
        <div className="eng-actions">
          <ItemActions ctx={ctx} item={item} actions={["queue", "hold", "retry", "publish", "refresh", "release-launch", "ready", "merge", "abandon"]} />
          {revisable && <button className="btn small" disabled={ctx.busy(`item:${item.id}`)} aria-expanded={revising} onClick={() => { if (!revising && !feedback) setFeedback(item.revision_instructions); setRevising(!revising); }} data-testid={`eng-revise-open-${item.id}`}>Request revision</button>}
        </div>
      </div>
      {!ctx.state.recovery_failed && <ItemNotice item={item} repo={repo} />}
      {detail && <div className="small">{detail}</div>}
      <Feedback item={item} />
      {revising && revisable && (
        <form className="eng-form" onSubmit={(e) => void revise(e)} aria-label={`Revision of ${itemRef(item)}`}>
          <label className="eng-field">
            <span>What should change?</span>
            <textarea rows={3} maxLength={50000} value={feedback} onChange={(e) => setFeedback(e.target.value)} data-testid={`eng-revise-text-${item.id}`} />
            <span className="hint">The team's provider receives this feedback. The revision needs fresh verification before publication.</span>
          </label>
          <div className="eng-actions">
            <button className="btn primary small" type="submit" disabled={!feedback.trim() || ctx.busy(`item:${item.id}`)} data-testid={`eng-revise-submit-${item.id}`}>Send revision</button>
            <button className="btn small" type="button" onClick={() => setRevising(false)}>Cancel</button>
          </div>
        </form>
      )}
    </article>
  );
}

// ------------------------------------------------------------------------------------------------------ automation

function Automation({ ctx }: { ctx: Ctx }) {
  return (
    <Part title="Automation" test="eng-automation">
      <p className="muted small">Start with one trusted repository, one assignment and explicit publication; review the result before you widen the policy or the concurrency. Pausing stops new dispatches; running work goes on.</p>
      {!ctx.repos.length ? <Empty title="No repository connected" /> : <div className="eng-stack">{ctx.repos.map((r) => <AutomationCard key={r.id} ctx={ctx} repo={r} />)}</div>}
    </Part>
  );
}

function AutomationCard({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const [d, setD, warning, reset] = useDraft({ mode: repo.mode, concurrency: String(repo.concurrency), max_attempts: String(repo.max_attempts), token_limit: String(repo.token_limit ?? 0), labels: repo.labels.join(", "), auto_sync: repo.auto_sync });
  const conc = Number(d.concurrency);
  const att = Number(d.max_attempts);
  const labels = [...new Set(d.labels.split(",").map((l) => l.trim()).filter(Boolean))];
  const tokens = Number(d.token_limit);
  const bad = { concurrency: !Number.isInteger(conc) || conc < 1 || conc > 16, attempts: !Number.isInteger(att) || att < 1 || att > 20,
    tokens: !d.token_limit || !Number.isSafeInteger(tokens) || tokens < 0, labels: labels.length > 50 || labels.some((l) => l.length > 100) };
  const change: RepoSettings = {};
  if (!bad.tokens && tokens !== (repo.token_limit ?? 0)) change.token_limit = tokens;
  if (d.mode !== repo.mode) change.mode = d.mode;
  if (!bad.concurrency && conc !== repo.concurrency) change.concurrency = conc;
  if (!bad.attempts && att !== repo.max_attempts) change.max_attempts = att;
  if (labels.join() !== repo.labels.join()) change.labels = labels;
  if (d.auto_sync !== repo.auto_sync) change.auto_sync = d.auto_sync;
  const dirty = Object.keys(change).length > 0;
  const name = useId();
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || Object.values(bad).some(Boolean)) return;
    const queues = MODE_RANK[d.mode] >= MODE_RANK.maintenance;
    const moreIssues = queues && (change.auto_sync || (repo.labels.length > 0 && (!labels.length || labels.some((l) => !repo.labels.includes(l)))));
    const moreSpend = att > repo.max_attempts || conc > repo.concurrency || (repo.token_limit > 0 && (!tokens || tokens > repo.token_limit));
    const wider = MODE_RANK[d.mode] >= MODE_RANK.development && (MODE_RANK[d.mode] > MODE_RANK[repo.mode] || moreIssues || moreSpend);
    if (wider && !(await confirmAction({
      title: `${modeLabel(d.mode)} for ${repo.slug}?`,
      message: MODES.find((m) => m.id === d.mode)!.text + (d.mode === "automatic"
        ? " Merges into the base branch happen without you, under GitHub's protection rules." : " Verified work is published to GitHub without asking each time.")
        + ` Eligible issues: ${queues ? labels.length ? `any of these labels: ${labels.join(", ")}` : "every open issue" : "only work you queue"}.`
        + ` Issue text goes to the team's model provider. At once: ${conc}. Attempts per item: ${att}. Token limit per issue: ${tokens || "none"}.`,
      confirmLabel: "Allow", danger: d.mode === "automatic",
    }))) return;
    if (!wider && change.concurrency && change.concurrency > repo.concurrency && change.concurrency > 2 && !(await confirmAction({
      title: `Run up to ${change.concurrency} at once?`, message: "Each assignment uses its own worktree, setup and model requests.", confirmLabel: "Allow", danger: false,
    }))) return;
    if (await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, change), `Saved the automation of ${repo.slug}.`)) reset();
  };
  const pause = async () => {
    if (repo.paused) {
      const waiting = ctx.state.items.filter((i) => i.repo_id === repo.id && i.status === "queued").length;
      if (!(await confirmAction({ title: `Resume ${repo.slug}?`, message: `${waiting ? `${waiting} queued item${waiting === 1 ? "" : "s"} may start right away. ` : ""}New work is dispatched under ${modeLabel(repo.mode)}.`, confirmLabel: "Resume", danger: false }))) return;
    }
    await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, { paused: !repo.paused }), repo.paused ? `${repo.slug} resumed.` : `${repo.slug} paused: no new dispatches.`);
  };
  return (
    <form className="eng-panel eng-form" onSubmit={(e) => void save(e)} aria-label={`Automation of ${repo.slug}`} data-testid={`eng-auto-${repo.id}`}>
      <div className="eng-row">
        <h3 className="eng-grow">{repo.slug} {repo.paused && <span className="eng-chip warn">paused</span>}</h3>
        <button type="button" className={`btn small ${repo.paused ? "primary" : ""}`} disabled={ctx.busy(`repo:${repo.id}`)} onClick={() => void pause()} data-testid={`eng-pause-${repo.id}`}>
          {repo.paused ? "Resume" : "Pause"}</button>
      </div>
      {warning}
      <fieldset className="eng-modes">
        <legend>Policy</legend>
        {MODES.map((m) => (
          <label key={m.id} className={`eng-mode ${d.mode === m.id ? "on" : ""}`}>
            <input type="radio" name={name} value={m.id} checked={d.mode === m.id} onChange={() => setD({ ...d, mode: m.id as Mode })} data-testid={`eng-mode-${repo.id}-${m.id}`} />
            <span><strong>{m.label}{m.id === "assisted" && " (default)"}</strong><span className="small muted">{m.text}</span></span>
          </label>
        ))}
      </fieldset>
      <div className="eng-grid3">
        <label className="eng-field"><span>At once</span>
          <input type="number" min={1} max={16} value={d.concurrency} onChange={(e) => setD({ ...d, concurrency: e.target.value })} aria-invalid={bad.concurrency} data-testid={`eng-concurrency-${repo.id}`} />
          <span className={bad.concurrency ? "eng-error" : "hint"}>{bad.concurrency ? "1 to 16" : "Assignments running in parallel"}</span></label>
        <label className="eng-field"><span>Attempts per item</span>
          <input type="number" min={1} max={20} value={d.max_attempts} onChange={(e) => setD({ ...d, max_attempts: e.target.value })} aria-invalid={bad.attempts} data-testid={`eng-attempts-${repo.id}`} />
          <span className={bad.attempts ? "eng-error" : "hint"}>{bad.attempts ? "1 to 20" : "Repeated failures stop here"}</span></label>
        <label className="eng-field"><span>Token limit per issue</span>
          <input type="number" min={0} value={d.token_limit} onChange={(e) => setD({ ...d, token_limit: e.target.value })} aria-invalid={bad.tokens} />
          <span className={bad.tokens ? "eng-error" : "hint"}>Whole tokens across all attempts. 0 means no limit. A limit holds the issue if usage cannot be measured.</span></label>
        <label className="eng-field"><span>Eligible labels</span>
          <input value={d.labels} onChange={(e) => setD({ ...d, labels: e.target.value })} placeholder="e.g. good first issue, bug" data-testid={`eng-labels-${repo.id}`} />
          <span className={bad.labels ? "eng-error" : "hint"}>{bad.labels ? "Up to 50 labels of 100 characters each" : "Maintenance and fully automated modes queue issues matching any label (empty: all)"}</span></label>
      </div>
      <label className="eng-check-label">
        <input type="checkbox" checked={d.auto_sync} onChange={(e) => setD({ ...d, auto_sync: e.target.checked })} data-testid={`eng-autosync-${repo.id}`} />
        <span>Sync issues on a schedule <span className="muted small">(reading only; running work is the policy's decision)</span></span>
      </label>
      <div className="eng-actions">
        <button className="btn primary small" type="submit" disabled={!dirty || Object.values(bad).some(Boolean) || ctx.busy(`repo:${repo.id}`)} data-testid={`eng-auto-save-${repo.id}`}>Save</button>
        {dirty && <button className="btn small" type="button" onClick={reset}>Discard changes</button>}
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------------ analytics

const pct = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);

function Analytics({ ctx }: { ctx: Ctx }) {
  const { data, controls } = useUsage(ctx.repos);
  const rows = ctx.items.filter((i) => i.attempt > 0 || data[i.id]).map((i) => data[i.id]);
  const s = stats(ctx.items);
  const max = Math.max(1, ...Object.values(s.byStatus));
  const shown = STATUSES.filter((x) => s.byStatus[x] > 0);
  return (
    <>
      <div className="eng-cards" data-testid="eng-analytics">
        <div className="eng-card"><span className="eng-card-value">{s.total}</span><span className="eng-card-label">Items ({s.local} local)</span></div>
        <div className="eng-card"><span className="eng-card-value">{s.merged}</span><span className="eng-card-label">Merged</span></div>
        <div className="eng-card"><span className="eng-card-value" data-testid="eng-merge-rate">{pct(s.mergeRate)}</span><span className="eng-card-label">Reach merge (of finished)</span></div>
        <div className="eng-card"><span className="eng-card-value">{s.attemptsPerMerge == null ? "—" : s.attemptsPerMerge.toFixed(1)}</span><span className="eng-card-label">Attempts per merge</span></div>
        <div className="eng-card"><span className="eng-card-value">{pct(s.firstTime)}</span><span className="eng-card-label">Merged on first attempt</span></div>
        <div className="eng-card"><span className="eng-card-value">{measured(rows, "tokens")}</span><span className="eng-card-label">Tokens</span></div>
        <div className="eng-card"><span className="eng-card-value">{measured(rows, "cost_usd")}</span><span className="eng-card-label">Cost</span></div>
      </div>
      {controls}
      <p className="muted small">Partial totals include only measured usage. See Missions for details by item.</p>
      <Part title="Items by status">
        {shown.length ? (
          <ul className="eng-bars" aria-label="Items by status">
            {shown.map((x) => (
              <li key={x}>
                <span className="eng-bar-label">{STATUS_LABEL[x]}</span>
                <span className="eng-bar-track" aria-hidden="true"><span className={`eng-bar status-${x}`} style={{ width: `${(s.byStatus[x] / max) * 100}%` }} /></span>
                <span className="eng-bar-value">{s.byStatus[x]}</span>
              </li>
            ))}
          </ul>
        ) : <p className="muted">No item yet.</p>}
      </Part>
      {ctx.repos.length > 0 && (
        <Part title="By repository">
          <table className="eng-table">
            <thead><tr><th>Repository</th><th>Open</th><th>Active</th><th>Failed</th><th>Merged</th><th>Reach merge</th><th>Attempts per merge</th></tr></thead>
            <tbody>
              {ctx.repos.map((r) => {
                const x = stats(ctx.state.items.filter((i) => i.repo_id === r.id));
                return (
                  <tr key={r.id}>
                    <td data-label="Repository">{r.slug}</td>
                    <td data-label="Open">{x.total - x.byStatus.merged - x.byStatus.closed}</td>
                    <td data-label="Active">{x.byStatus.queued + x.byStatus.running}</td>
                    <td data-label="Failed">{x.byStatus.failed}</td>
                    <td data-label="Merged">{x.merged}</td>
                    <td data-label="Reach merge">{pct(x.mergeRate)}</td>
                    <td data-label="Attempts per merge">{x.attemptsPerMerge == null ? "—" : x.attemptsPerMerge.toFixed(1)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Part>
      )}
    </>
  );
}
