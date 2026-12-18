/* Engineering: the owner's workspace from backlog to reviewed change (DESIGN.md "Engineering", docs/ENGINEERING.md).
   One server state (GET /engineering: repositories, backlog items, Studio teams) is read on open, then again while
   shown (sooner while work is queued or running) and after every change. The views only decide which actions to
   offer; the server checks every one. Actions that start agents, write to GitHub or widen automation ask first. */
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type React from "react";
import { ApiError } from "../api";
import { confirmAction } from "./Confirm";
import { usePersistentState } from "../persist";
import {
  ACTION_LABEL, type Action, act, active, addTask, blockers, byPriority, can, ciTone, clip, connect, done, draftTask, type Item, itemRef,
  load, MODE_RANK, MODES, type Mode, modeLabel, PRIORITIES, type Priority, type Repo, type RepoSettings, saveRepo, shortSha, SLUG_RE, STATUSES,
  STATUS_LABEL, type State, type Status, stale, stats, syncRepo, type Team, teamKey, teamOf,
} from "./engineeringApi";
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

const errText = (e: unknown) => (e instanceof ApiError ? e.message || e.code : e instanceof Error ? e.message : String(e));

/** The server state, read while the view is shown: every 15 s, every 4 s while work is queued or running. */
function useEngineering(shown: boolean) {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState<{ text: string; status: number } | null>(null);
  const [loadedAt, setLoadedAt] = useState<number | null>(null);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const n = ++seq.current;
    try {
      const s = await load();
      if (n !== seq.current) return;
      setState({ repos: s.repos ?? [], items: s.items ?? [], teams: s.teams ?? [], errors: s.errors ?? [] });
      setError(null);
      setLoadedAt(Date.now());
    } catch (e) {
      if (n === seq.current) setError({ text: errText(e), status: e instanceof ApiError ? e.status : 0 });
    }
  }, []);
  const busyWork = !!state?.items.some((i) => active(i.status));
  useEffect(() => {
    if (!shown) return;
    void reload();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void reload(); }, busyWork ? 4000 : 15000);
    const again = () => { if (document.visibilityState === "visible") void reload(); };
    document.addEventListener("visibilitychange", again);
    return () => { window.clearInterval(t); document.removeEventListener("visibilitychange", again); };
  }, [shown, busyWork, reload]);
  return { state, error, loadedAt, reload };
}

type Notice = { tone: "ok" | "error"; text: string } | null;
interface Ctx {
  state: State;
  repos: Repo[];
  items: Item[];
  repoOf: (id: string) => Repo | undefined;
  busy: (key: string) => boolean;
  run: (key: string, fn: () => Promise<unknown>, ok?: string) => Promise<boolean>;
  bulk: (label: string, items: Item[], fn: (i: Item) => Promise<unknown>) => Promise<void>;
  go: (s: Section) => void;
  onOpenStudio: (projectId: string) => void;
}

export default function EngineeringView({ shown, onOpenStudio }: { shown: boolean; onOpenStudio: (projectId: string) => void }) {
  const [section, setSection] = usePersistentState<Section>("engineering.section", "overview");
  const [repoFilter, setRepoFilter] = usePersistentState<string>("engineering.repo", "");
  const { state, error, loadedAt, reload } = useEngineering(shown);
  const [notice, setNotice] = useState<Notice>(null);
  const [busyKeys, setBusyKeys] = useState<ReadonlySet<string>>(new Set());
  const busyRef = useRef(new Set<string>());
  const mark = (key: string, on: boolean) => {
    if (on) busyRef.current.add(key); else busyRef.current.delete(key);
    setBusyKeys(new Set(busyRef.current));
  };
  const run = useCallback(async (key: string, fn: () => Promise<unknown>, ok?: string) => {
    if (busyRef.current.has(key)) return false;
    mark(key, true);
    try {
      await fn();
      setNotice(ok ? { tone: "ok", text: ok } : null);
      return true;
    } catch (e) {
      setNotice({ tone: "error", text: errText(e) });
      return false;
    } finally {
      mark(key, false);
      void reload();
    }
  }, [reload]);
  const bulk = useCallback(async (label: string, list: Item[], fn: (i: Item) => Promise<unknown>) => {
    if (busyRef.current.has("bulk")) return;
    mark("bulk", true);
    const failed: string[] = [];
    for (const i of list) {
      try { await fn(i); } catch (e) { failed.push(`${itemRef(i)}: ${errText(e)}`); }
    }
    mark("bulk", false);
    const okCount = list.length - failed.length;
    setNotice(failed.length
      ? { tone: "error", text: `${label} ${okCount} of ${list.length}. ${failed.join("; ")}` }
      : { tone: "ok", text: `${label} ${okCount} item${okCount === 1 ? "" : "s"}.` });
    void reload();
  }, [reload]);

  const known = state?.repos.some((r) => r.id === repoFilter);
  const filter = known ? repoFilter : "";
  const ctx: Ctx | null = useMemo(() => state && {
    state,
    repos: filter ? state.repos.filter((r) => r.id === filter) : state.repos,
    items: filter ? state.items.filter((i) => i.repo_id === filter) : state.items,
    repoOf: (id: string) => state.repos.find((r) => r.id === id),
    busy: (k: string) => busyKeys.has(k) || busyKeys.has("bulk"),
    run, bulk, go: setSection, onOpenStudio,
  }, [state, filter, busyKeys, run, bulk, setSection, onOpenStudio]);

  const current = SECTIONS.some((s) => s.id === section) ? section : "overview";
  const attention = state ? attentionOf(state.repos, state.items, state.teams).length : 0;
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
              ? `Engineering is only for the server's owner: ${error.text}` : `Cannot read Engineering: ${error.text}`}{state ? " Showing the last state read." : ""}</span>
            <button className="btn small" onClick={() => void reload()}>Retry</button>
          </div>
        )}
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
function IssueLink({ item }: { item: Item }) {
  if (item.number == null) return <span className="eng-chip local" title="A local task: it has its own ID and survives every sync">local</span>;
  return item.url ? <a href={item.url} target="_blank" rel="noreferrer">#{item.number}</a> : <span>#{item.number}</span>;
}

/** The confirmation an action needs before it runs (null: none). */
function confirmFor(action: Action, item: Item, repo: Repo | undefined): Parameters<typeof confirmAction>[0] | null {
  const where = repo ? repo.slug : "the repository";
  switch (action) {
    case "queue":
    case "retry":
      return {
        title: action === "queue" ? `Queue ${itemRef(item)}?` : `Retry ${itemRef(item)}?`,
        message: `The team of ${where} will work on it in its own worktree of ${repo?.path || "the checkout"}. Its text is sent to the team's model provider.`
          + (action === "retry" ? ` This starts attempt ${item.attempt + 1}${repo?.max_attempts ? ` of ${repo.max_attempts}` : ""}.` : ""),
        confirmLabel: ACTION_LABEL[action], danger: false,
      };
    case "publish":
      return {
        title: `Publish ${itemRef(item)}?`,
        message: `Pushes the verified commit ${shortSha(item.commit) || ""} to ${item.branch ? `branch ${item.branch}` : "a dedicated branch"} and opens a draft pull request on ${where}.`,
        confirmLabel: "Publish draft PR", danger: false,
      };
    case "merge":
      return {
        title: `Merge PR #${item.pr_number}?`,
        message: `Merges into ${repo?.base || "the base branch"} of ${where}. CI: ${item.ci || "unknown"}; ${item.approved ? "approved" : "not approved"}`
          + `${stale(item) ? "; the head is not the verified commit" : ""}. GitHub's branch rules still apply. This cannot be undone here.`,
        confirmLabel: "Merge", danger: true,
      };
    default:
      return null;
  }
}

function ItemActions({ ctx, item, actions }: { ctx: Ctx; item: Item; actions: Action[] }) {
  const shown = actions.filter((a) => can(item, a));
  if (!shown.length) return null;
  const run = async (a: Action) => {
    const c = confirmFor(a, item, ctx.repoOf(item.repo_id));
    if (c && !(await confirmAction(c))) return;
    await ctx.run(`item:${item.id}`, () => act(item.id, a), `${ACTION_LABEL[a]}: ${itemRef(item)}`);
  };
  return (
    <div className="eng-actions">
      {shown.map((a) => (
        <button key={a} className={`btn small ${a === "merge" ? "danger" : a === "publish" ? "primary" : ""}`} disabled={ctx.busy(`item:${item.id}`)}
          onClick={() => void run(a)} aria-label={`${ACTION_LABEL[a]} ${itemRef(item)}`} data-testid={`eng-${a}-${item.id}`}>{ACTION_LABEL[a]}</button>
      ))}
    </div>
  );
}

function TeamLink({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const team = teamOf(repo, ctx.state.teams);
  if (!repo.team_id) return <span className="warn">no team</span>;
  return (
    <button className="link-btn" onClick={() => ctx.onOpenStudio(repo.project_id)} title="Open the team in Agent Studio" data-testid={`eng-team-link-${repo.id}`}>
      {team?.name ?? `${repo.team_id} (missing)`}
    </button>
  );
}

// ------------------------------------------------------------------------------------------------------ overview

interface Attention { key: string; text: string; tone: "bad" | "wait"; section: Section; item?: Item }
function attentionOf(repos: Repo[], items: Item[], teams: Team[]): Attention[] {
  const out: Attention[] = [];
  for (const r of repos) {
    if (r.error) out.push({ key: `re:${r.id}`, text: `${r.slug}: ${r.error}`, tone: "bad", section: "repos" });
    if (!r.team_id) out.push({ key: `rt:${r.id}`, text: `${r.slug} has no team: choose one before queueing work.`, tone: "wait", section: "teams" });
    else if (!teamOf(r, teams)) out.push({ key: `rm:${r.id}`, text: `${r.slug}: its team is no longer in Agent Studio.`, tone: "bad", section: "teams" });
  }
  for (const i of items) {
    const slug = repos.find((r) => r.id === i.repo_id)?.slug ?? "";
    if (i.status === "failed") out.push({ key: `f:${i.id}`, text: `${slug} ${itemRef(i)} failed${i.detail ? `: ${i.detail}` : ""}`, tone: "bad", section: "missions", item: i });
    else if (can(i, "publish")) out.push({ key: `p:${i.id}`, text: `${slug} ${itemRef(i)} is verified and waits to be published.`, tone: "wait", section: "prs", item: i });
    else if (i.status === "review" && ciTone(i.ci) === "bad") out.push({ key: `c:${i.id}`, text: `${slug} PR #${i.pr_number}: checks fail.`, tone: "bad", section: "prs", item: i });
    else if (i.status === "review" && i.feedback) out.push({ key: `r:${i.id}`, text: `${slug} PR #${i.pr_number} has review feedback.`, tone: "wait", section: "prs", item: i });
  }
  return out;
}

function Overview({ ctx }: { ctx: Ctx }) {
  const { repos, items } = ctx;
  if (!ctx.state.repos.length) {
    return (
      <Empty title="No repository connected yet">
        Connect a GitHub repository to a local checkout to import its issues. Connecting never starts an agent.
        <div><button className="btn primary" onClick={() => ctx.go("repos")} data-testid="eng-overview-connect">Connect a repository</button></div>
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
  const att = attentionOf(repos, items, ctx.state.teams);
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
        actions={!adding && <button className="btn small primary" onClick={() => setAdding(true)} data-testid="eng-connect-open">Connect repository</button>}>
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
    base: !base.trim() ? "The branch pull requests target." : "",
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
        <button className="btn primary" type="submit" disabled={ctx.busy("connect")} data-testid="eng-connect-submit">{ctx.busy("connect") ? "Connecting…" : "Connect"}</button>
        {cancellable && <button className="btn" type="button" onClick={onDone}>Cancel</button>}
      </div>
    </form>
  );
}

function RepoCard({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const [editing, setEditing] = useState(false);
  const items = ctx.state.items.filter((i) => i.repo_id === repo.id);
  const busy = ctx.busy(`repo:${repo.id}`);
  return (
    <article className={`eng-panel ${repo.error ? "has-error" : ""}`} data-testid={`eng-repo-${repo.id}`} aria-label={repo.slug}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{repo.slug} {repo.paused && <span className="eng-chip warn">paused</span>} <span className="eng-chip">{modeLabel(repo.mode)}</span></h3>
          <div className="muted small mono">{repo.path} · {repo.base}</div>
          <div className="small">Team: <TeamLink ctx={ctx} repo={repo} /> · {items.filter((i) => i.number != null).length} issues, {items.filter((i) => i.number == null).length} local tasks{repo.auto_sync ? " · syncs on its own" : ""}</div>
        </div>
        <div className="eng-actions">
          <button className="btn small" disabled={busy} onClick={() => void ctx.run(`repo:${repo.id}`, () => syncRepo(repo.id), `Synced ${repo.slug}.`)} data-testid={`eng-sync-${repo.id}`}>
            {busy ? "Working…" : "Sync issues"}</button>
          <button className="btn small" aria-expanded={editing} onClick={() => setEditing(!editing)} data-testid={`eng-repo-edit-${repo.id}`}>Settings</button>
        </div>
      </div>
      {repo.error && <div className="eng-error" role="status" data-testid={`eng-repo-error-${repo.id}`}>{repo.error}</div>}
      {editing && <RepoSettingsForm ctx={ctx} repo={repo} onDone={() => setEditing(false)} />}
    </article>
  );
}

function RepoSettingsForm({ ctx, repo, onDone }: { ctx: Ctx; repo: Repo; onDone: () => void }) {
  const [path, setPath] = useState(repo.path);
  const [base, setBase] = useState(repo.base);
  const [setup, setSetup] = useState(repo.setup);
  const change: RepoSettings = {};
  if (path.trim() !== repo.path) change.path = path.trim();
  if (base.trim() !== repo.base) change.base = base.trim();
  if (setup !== repo.setup) change.setup = setup;
  const dirty = Object.keys(change).length > 0;
  const invalid = !path.trim() || !base.trim();
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || invalid) return;
    if ((change.path || change.base) && ctx.state.items.some((i) => i.repo_id === repo.id && active(i.status))
      && !(await confirmAction({ title: "Change the checkout or base?", message: "Work already queued or running keeps the revision it started from; new missions use the new settings.", confirmLabel: "Save", danger: false }))) return;
    if (await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, change), `Saved ${repo.slug}.`)) onDone();
  };
  const id = useId();
  return (
    <form className="eng-form" onSubmit={(e) => void save(e)} aria-label={`Settings of ${repo.slug}`}>
      <div className="eng-grid3">
        <label className="eng-field"><span>Local checkout</span><input value={path} onChange={(e) => setPath(e.target.value)} spellCheck={false} data-testid="eng-settings-path" /></label>
        <label className="eng-field"><span>Base branch</span><input value={base} onChange={(e) => setBase(e.target.value)} spellCheck={false} data-testid="eng-settings-base" /></label>
      </div>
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
  const holdable = picked.filter((i) => can(i, "hold"));
  const editable = picked.filter((i) => can(i, "edit"));
  const bulkQueue = async () => {
    const blocked = queueable.filter((i) => blockers(i, ctx.state.items).length).length;
    const noTeam = [...new Set(queueable.map((i) => ctx.repoOf(i.repo_id)).filter((r) => r && !r.team_id).map((r) => r!.slug))];
    const ok = await confirmAction({
      title: `Queue ${queueable.length} item${queueable.length === 1 ? "" : "s"}?`,
      message: `They start by priority within each repository's concurrency limit; their text goes to the team's model provider.`
        + (blocked ? ` ${blocked} wait for prerequisites or a shared conflict key.` : "")
        + (noTeam.length ? ` ${noTeam.join(", ")} has no team yet.` : "")
        + (picked.length > queueable.length ? ` ${picked.length - queueable.length} selected cannot be queued in their state and are skipped.` : ""),
      confirmLabel: "Queue", danger: false,
    });
    if (!ok) return;
    await ctx.bulk("Queued", queueable, (i) => act(i.id, "queue"));
    setSelected(new Set());
  };
  const bulkHold = async () => { await ctx.bulk("Held", holdable, (i) => act(i.id, "hold")); setSelected(new Set()); };
  const bulkPriority = async (p: Priority) => {
    const list = editable.filter((i) => i.priority !== p);
    if (!list.length) return;
    await ctx.bulk(`Set ${p} priority on`, list, (i) => act(i.id, "edit", { priority: p, depends_on: i.depends_on, conflicts: i.conflicts }));
  };
  const filtered = !!(needle || prio || label || status !== "open");

  return (
    <>
      <Part title="Backlog" test="eng-backlog"
        actions={<button className="btn small primary" aria-expanded={creating} onClick={() => setCreating(!creating)} disabled={!ctx.state.repos.length} data-testid="eng-task-open">New task</button>}>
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
            <button className="btn small primary" disabled={!queueable.length || ctx.busy("bulk")} onClick={() => void bulkQueue()} data-testid="eng-bulk-queue">Queue {queueable.length}</button>
            <button className="btn small" disabled={!holdable.length || ctx.busy("bulk")} onClick={() => void bulkHold()} data-testid="eng-bulk-hold">Hold {holdable.length}</button>
            <label className="eng-inline">
              <span>Priority</span>
              <select value="" disabled={!editable.length || ctx.busy("bulk")} onChange={(e) => { if (e.target.value) void bulkPriority(e.target.value as Priority); }} data-testid="eng-bulk-priority">
                <option value="">Set…</option>
                {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <button className="btn small" onClick={() => setSelected(new Set())}>Clear selection</button>
          </div>
        )}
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
        <td data-label="Status"><StatusChip status={item.status} />{item.attempt > 0 && <span className="small muted"> try {item.attempt}</span>}</td>
        <td data-label="Order" className="small">
          {item.depends_on.length > 0 && <div>after {item.depends_on.map((d) => { const x = ctx.state.items.find((i) => i.id === d); return x ? itemRef(x) : d; }).join(", ")}</div>}
          {item.conflicts.length > 0 && <div>apart: {item.conflicts.join(", ")}</div>}
          {why.length > 0 && !done(item.status) && <div className="warn" title={why.join("\n")}>blocked</div>}
        </td>
        <td data-label="Actions"><ItemActions ctx={ctx} item={item} actions={["queue", "hold", "retry"]} /></td>
      </tr>
      {open && (
        <tr className="eng-detail-row" id={detailId}>
          <td colSpan={6}>
            <div className="eng-detail">
              {item.body ? <pre className="eng-body">{item.body}</pre> : <p className="muted">No description.</p>}
              {item.detail && <p className="small"><strong>Status:</strong> {item.detail}</p>}
              {why.length > 0 && <ul className="small warn">{why.map((w) => <li key={w}>{w}</li>)}</ul>}
              {can(item, "edit") && <Triage ctx={ctx} item={item} />}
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

function Triage({ ctx, item }: { ctx: Ctx; item: Item }) {
  const [priority, setPriority] = useState<Priority>(item.priority);
  const [deps, setDeps] = useState<string[]>(item.depends_on);
  const [keys, setKeys] = useState(item.conflicts.join(", "));
  const [find, setFind] = useState("");
  const peers = ctx.state.items.filter((i) => i.repo_id === item.repo_id && i.id !== item.id && (!done(i.status) || deps.includes(i.id))).sort(byPriority);
  const candidates = peers.filter((i) => !find || i.title.toLowerCase().includes(find.toLowerCase()) || `#${i.number}`.includes(find));
  const conflicts = [...new Set(keys.split(",").map((k) => k.trim()).filter(Boolean))];
  const cycle = deps.find((d) => reaches(d, item.id, ctx.state.items.map((i) => (i.id === item.id ? { ...i, depends_on: deps } : i))) && d !== item.id);
  const known = [...new Set(ctx.state.items.filter((i) => i.repo_id === item.repo_id).flatMap((i) => i.conflicts))];
  const dirty = priority !== item.priority || deps.join() !== item.depends_on.join() || conflicts.join() !== item.conflicts.join();
  const listId = useId();
  const save = (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || cycle) return;
    void ctx.run(`item:${item.id}`, () => act(item.id, "edit", { priority, depends_on: deps, conflicts }), `Saved triage of ${itemRef(item)}.`);
  };
  return (
    <form className="eng-form eng-triage" onSubmit={save} aria-label={`Triage ${itemRef(item)}`} data-testid={`eng-triage-${item.id}`}>
      <div className="eng-grid3">
        <label className="eng-field">
          <span>Priority</span>
          <select value={priority} onChange={(e) => setPriority(e.target.value as Priority)} data-testid="eng-triage-priority">
            {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        <label className="eng-field">
          <span>Conflict keys</span>
          <input value={keys} onChange={(e) => setKeys(e.target.value)} list={listId} placeholder="e.g. migrations, api-schema" spellCheck={false} data-testid="eng-triage-conflicts" />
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
                <input type="checkbox" checked={deps.includes(p.id)} onChange={(e) => setDeps(e.target.checked ? [...deps, p.id] : deps.filter((d) => d !== p.id))}
                  data-testid={`eng-triage-dep-${p.id}`} />
                <span>{itemRef(p)} {p.number != null && clip(p.title, 60)} <StatusChip status={p.status} /></span>
              </label>
            ))}
          </div>
        ) : <span className="muted small">No other open item in this repository.</span>}
      </fieldset>
      {cycle && <div className="eng-error" role="alert">That makes a cycle: {itemRef(ctx.state.items.find((i) => i.id === cycle) ?? { number: null, title: cycle })} already waits for this item.</div>}
      <div className="eng-actions">
        <button className="btn primary small" type="submit" disabled={!dirty || !!cycle || ctx.busy(`item:${item.id}`)} data-testid="eng-triage-save">Save triage</button>
        {dirty && <button className="btn small" type="button" onClick={() => { setPriority(item.priority); setDeps(item.depends_on); setKeys(item.conflicts.join(", ")); }}>Reset</button>}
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
  const ready = !!repo && !!finalTitle;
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
        <button className="btn primary" type="submit" disabled={!ready || ctx.busy("task")} data-testid="eng-task-submit">{ctx.busy("task") ? "Adding…" : "Add task"}</button>
        <button className="btn" type="button" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------------ teams

function Teams({ ctx }: { ctx: Ctx }) {
  const { teams } = ctx.state;
  return (
    <>
      <Part title="Team of each repository" test="eng-teams">
        <p className="muted small">A team is a saved Task Force of an Agent Studio project. Open Studio to change its roles, models or workflow; Engineering only chooses which one works here.</p>
        {!ctx.repos.length ? <Empty title="No repository connected" /> : (
          <div className="eng-stack">{ctx.repos.map((r) => <TeamPicker key={r.id} ctx={ctx} repo={r} />)}</div>
        )}
      </Part>
      <Part title="Available teams">
        {teams.length ? (
          <ul className="eng-list">
            {teams.map((t) => {
              const users = ctx.state.repos.filter((r) => r.project_id === t.project_id && r.team_id === t.team_id);
              return (
                <li key={teamKey(t.project_id, t.team_id)} className="eng-row">
                  <div className="eng-grow">
                    <strong>{t.name}</strong>
                    {t.description && <div className="small muted">{t.description}</div>}
                    {users.length > 0 && <div className="small">Works on {users.map((u) => u.slug).join(", ")}</div>}
                  </div>
                  <button className="btn small" onClick={() => ctx.onOpenStudio(t.project_id)}>Open in Studio</button>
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

function TeamPicker({ ctx, repo }: { ctx: Ctx; repo: Repo }) {
  const current = teamKey(repo.project_id, repo.team_id);
  const [choice, setChoice] = useState(current);
  useEffect(() => setChoice(current), [current]);
  const team = teamOf(repo, ctx.state.teams);
  const selectId = useId();
  const save = async () => {
    const t = ctx.state.teams.find((x) => teamKey(x.project_id, x.team_id) === choice);
    const running = ctx.state.items.filter((i) => i.repo_id === repo.id && active(i.status)).length;
    if (running && !(await confirmAction({
      title: `Change the team of ${repo.slug}?`, confirmLabel: "Change team", danger: false,
      message: `${running} queued or running item${running === 1 ? " keeps" : "s keep"} the team ${running === 1 ? "it" : "they"} started with; new missions use ${t?.name ?? "no team"}.`,
    }))) return;
    await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, { project_id: t?.project_id ?? "", team_id: t?.team_id ?? "" }),
      t ? `${repo.slug} now works with ${t.name}.` : `${repo.slug} has no team now.`);
  };
  return (
    <div className="eng-panel" data-testid={`eng-team-${repo.id}`}>
      <div className="eng-row">
        <label className="eng-field eng-grow" htmlFor={selectId}>
          <span>{repo.slug}</span>
          <select id={selectId} value={choice} onChange={(e) => setChoice(e.target.value)} data-testid={`eng-team-select-${repo.id}`}>
            <option value="">No team</option>
            {current && !team && <option value={current}>{repo.team_id} (no longer in Studio)</option>}
            {ctx.state.teams.map((t) => <option key={teamKey(t.project_id, t.team_id)} value={teamKey(t.project_id, t.team_id)}>{t.name}</option>)}
          </select>
          {current && !team && <span className="eng-error">This team is no longer in Agent Studio: choose another before queueing.</span>}
        </label>
        <div className="eng-actions">
          <button className="btn small primary" disabled={choice === current || ctx.busy(`repo:${repo.id}`)} onClick={() => void save()} data-testid={`eng-team-save-${repo.id}`}>Use this team</button>
          {repo.project_id && <button className="btn small" onClick={() => ctx.onOpenStudio(repo.project_id)} data-testid={`eng-team-design-${repo.id}`}>Open in designer</button>}
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------------ missions

const MISSION_ORDER: Status[] = ["running", "queued", "failed", "verified", "review", "held", "backlog", "merged", "closed"];

function Missions({ ctx }: { ctx: Ctx }) {
  const [scope, setScope] = usePersistentState<"current" | "all">("engineering.missions.scope", "current");
  const list = ctx.items.filter((i) => i.mission_id || i.attempt > 0 || active(i.status))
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
      {!list.length ? <Empty title="No mission yet">Queue work in the Backlog: each attempt shows here with its revision, checks and evidence.</Empty> : (
        <div className="eng-stack">{list.map((i) => <MissionCard key={i.id} ctx={ctx} item={i} />)}</div>
      )}
    </Part>
  );
}

function MissionCard({ ctx, item }: { ctx: Ctx; item: Item }) {
  const repo = ctx.repoOf(item.repo_id);
  const why = blockers(item, ctx.state.items);
  return (
    <article className={`eng-panel mission status-${item.status}`} data-testid={`eng-mission-${item.id}`} aria-label={`${itemRef(item)} ${item.title}`}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{item.title} <StatusChip status={item.status} /></h3>
          <div className="small muted"><IssueLink item={item} /> · {repo?.slug ?? "unknown repository"} · attempt {item.attempt}{repo?.max_attempts ? ` of ${repo.max_attempts}` : ""}
            {item.mission_id && <> · mission <span className="mono">{item.mission_id}</span></>}</div>
        </div>
        <ItemActions ctx={ctx} item={item} actions={["retry", "hold", "publish"]} />
        {repo?.project_id && <button className="btn small" onClick={() => ctx.onOpenStudio(repo.project_id)}>Open in Studio</button>}
      </div>
      {item.detail && <p className={item.status === "failed" ? "eng-error" : "small"}>{item.detail}</p>}
      {item.status === "queued" && why.length > 0 && <p className="small warn">Waiting: {why.join("; ")}</p>}
      <dl className="eng-facts">
        {item.base_sha && <><dt>Base</dt><dd className="mono">{shortSha(item.base_sha)}</dd></>}
        {item.branch && <><dt>Branch</dt><dd className="mono">{item.branch}</dd></>}
        {item.commit && <><dt>Commit</dt><dd className="mono" title={item.commit}>{shortSha(item.commit)}</dd></>}
        {item.pr_number != null && <><dt>Pull request</dt><dd>{item.pr_url ? <a href={item.pr_url} target="_blank" rel="noreferrer">#{item.pr_number}</a> : `#${item.pr_number}`}</dd></>}
      </dl>
      {item.feedback && <details><summary>Feedback carried into the next attempt</summary><pre className="eng-body">{item.feedback}</pre></details>}
      {item.evidence && <details data-testid={`eng-evidence-${item.id}`}><summary>Evidence: commands and test results</summary><pre className="eng-body">{item.evidence}</pre></details>}
    </article>
  );
}

// ------------------------------------------------------------------------------------------------------ pull requests

function PullRequests({ ctx }: { ctx: Ctx }) {
  const ready = ctx.items.filter((i) => can(i, "publish")).sort(byPriority);
  const open = ctx.items.filter((i) => i.pr_number != null && !done(i.status)).sort(byPriority);
  const closed = ctx.items.filter((i) => i.pr_number != null && done(i.status));
  return (
    <>
      <Part title="Ready to publish" test="eng-prs-ready">
        {ready.length ? <div className="eng-stack">{ready.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div>
          : <p className="muted">No verified change waits to be published.</p>}
      </Part>
      <Part title="Open pull requests" test="eng-prs-open">
        {open.length ? <div className="eng-stack">{open.map((i) => <PrCard key={i.id} ctx={ctx} item={i} />)}</div>
          : <p className="muted">No open pull request from Engineering.</p>}
      </Part>
      {closed.length > 0 && (
        <Part title="Merged and closed">
          <ul className="eng-list">
            {closed.map((i) => (
              <li key={i.id} className="eng-row">
                <span className="eng-grow">{i.pr_url ? <a href={i.pr_url} target="_blank" rel="noreferrer">#{i.pr_number}</a> : `#${i.pr_number}`} {i.title}</span>
                <StatusChip status={i.status} />
              </li>
            ))}
          </ul>
        </Part>
      )}
    </>
  );
}

function PrCard({ ctx, item }: { ctx: Ctx; item: Item }) {
  const repo = ctx.repoOf(item.repo_id);
  const [revising, setRevising] = useState(false);
  const [feedback, setFeedback] = useState("");
  const auto = repo && (repo.mode === "automatic" ? "Merges on its own once approved with passing checks."
    : repo.mode === "maintenance" ? "CI and review feedback start bounded revisions on their own."
      : repo.mode === "development" ? "Verified work opens draft pull requests on its own; merging is yours." : "Publishing and merging wait for you.");
  const revise = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!feedback.trim()) return;
    if (await ctx.run(`item:${item.id}`, () => act(item.id, "revise", { feedback: feedback.trim() }), `Asked for a revision of ${itemRef(item)}.`)) {
      setFeedback("");
      setRevising(false);
    }
  };
  return (
    <article className="eng-panel" data-testid={`eng-pr-${item.id}`} aria-label={item.pr_number != null ? `Pull request #${item.pr_number}` : item.title}>
      <div className="eng-row">
        <div className="eng-grow">
          <h3>{item.pr_number != null && (item.pr_url ? <a href={item.pr_url} target="_blank" rel="noreferrer">#{item.pr_number}</a> : `#${item.pr_number}`)} {item.title}</h3>
          <div className="small muted"><IssueLink item={item} /> · {repo?.slug} · {item.branch && <span className="mono">{item.branch}</span>} {item.commit && <>at <span className="mono">{shortSha(item.commit)}</span></>}</div>
          <div className="eng-chips">
            <StatusChip status={item.status} />
            {item.pr_state && <span className="eng-chip">{item.pr_state.toLowerCase()}</span>}
            {item.pr_number != null && <Ci ci={item.ci} />}
            {item.pr_number != null && <span className={`eng-chip ${item.approved ? "ci-ok" : ""}`}>{item.approved ? "approved" : "not approved"}</span>}
            {stale(item) && <span className="eng-chip bad" title={`PR head ${shortSha(item.head_sha)}, verified ${shortSha(item.commit)}`}>head changed since verification</span>}
          </div>
          {auto && <div className="small muted">{modeLabel(repo!.mode)}: {auto}</div>}
        </div>
        <div className="eng-actions">
          <ItemActions ctx={ctx} item={item} actions={["publish", "refresh", "merge"]} />
          {can(item, "revise") && <button className="btn small" aria-expanded={revising} onClick={() => setRevising(!revising)} data-testid={`eng-revise-open-${item.id}`}>Request revision</button>}
        </div>
      </div>
      {item.feedback && <details><summary>Latest feedback</summary><pre className="eng-body">{item.feedback}</pre></details>}
      {revising && (
        <form className="eng-form" onSubmit={(e) => void revise(e)} aria-label={`Revision of ${itemRef(item)}`}>
          <label className="eng-field">
            <span>What should change?</span>
            <textarea rows={3} value={feedback} onChange={(e) => setFeedback(e.target.value)} data-testid={`eng-revise-text-${item.id}`} />
            <span className="hint">The team gets this with the previous commit; the new revision is verified again and updates this pull request.</span>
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
  const init = () => ({ mode: repo.mode, concurrency: String(repo.concurrency), max_attempts: String(repo.max_attempts), labels: repo.labels.join(", "), auto_sync: repo.auto_sync });
  const [d, setD] = useState(init);
  const sig = JSON.stringify([repo.mode, repo.concurrency, repo.max_attempts, repo.labels, repo.auto_sync]);
  useEffect(() => setD(init()), [sig]); // eslint-disable-line react-hooks/exhaustive-deps
  const conc = Number(d.concurrency);
  const att = Number(d.max_attempts);
  const labels = [...new Set(d.labels.split(",").map((l) => l.trim()).filter(Boolean))];
  const bad = { concurrency: !Number.isInteger(conc) || conc < 1 || conc > 32, attempts: !Number.isInteger(att) || att < 1 || att > 20 };
  const change: RepoSettings = {};
  if (d.mode !== repo.mode) change.mode = d.mode;
  if (!bad.concurrency && conc !== repo.concurrency) change.concurrency = conc;
  if (!bad.attempts && att !== repo.max_attempts) change.max_attempts = att;
  if (labels.join() !== repo.labels.join()) change.labels = labels;
  if (d.auto_sync !== repo.auto_sync) change.auto_sync = d.auto_sync;
  const dirty = Object.keys(change).length > 0;
  const name = useId();
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || bad.concurrency || bad.attempts) return;
    const wider = change.mode && MODE_RANK[change.mode] > MODE_RANK[repo.mode] && MODE_RANK[change.mode] >= MODE_RANK.development;
    if (wider && !(await confirmAction({
      title: `${modeLabel(change.mode!)} for ${repo.slug}?`,
      message: MODES.find((m) => m.id === change.mode)!.text + (change.mode === "automatic"
        ? " Merges into the base branch happen without you, under GitHub's protection rules." : " Agents start and write to GitHub without asking each time.")
        + (change.mode === "maintenance" || change.mode === "automatic" ? ` Eligible issues: ${labels.length ? `labelled ${labels.join(", ")}` : "every open issue"}.` : ""),
      confirmLabel: "Allow", danger: change.mode === "automatic",
    }))) return;
    if (change.concurrency && change.concurrency > repo.concurrency && change.concurrency > 2 && !(await confirmAction({
      title: `Run up to ${change.concurrency} at once?`, message: "Each assignment uses its own worktree, setup and model requests.", confirmLabel: "Allow", danger: false,
    }))) return;
    await ctx.run(`repo:${repo.id}`, () => saveRepo(repo.id, change), `Saved the automation of ${repo.slug}.`);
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
          <input type="number" min={1} max={32} value={d.concurrency} onChange={(e) => setD({ ...d, concurrency: e.target.value })} aria-invalid={bad.concurrency} data-testid={`eng-concurrency-${repo.id}`} />
          <span className={bad.concurrency ? "eng-error" : "hint"}>{bad.concurrency ? "1 to 32" : "Assignments running in parallel"}</span></label>
        <label className="eng-field"><span>Attempts per item</span>
          <input type="number" min={1} max={20} value={d.max_attempts} onChange={(e) => setD({ ...d, max_attempts: e.target.value })} aria-invalid={bad.attempts} data-testid={`eng-attempts-${repo.id}`} />
          <span className={bad.attempts ? "eng-error" : "hint"}>{bad.attempts ? "1 to 20" : "Repeated failures stop here"}</span></label>
        <label className="eng-field"><span>Eligible labels</span>
          <input value={d.labels} onChange={(e) => setD({ ...d, labels: e.target.value })} placeholder="e.g. good first issue, bug" data-testid={`eng-labels-${repo.id}`} />
          <span className="hint">Maintenance queues only issues with one of these (empty: all)</span></label>
      </div>
      <label className="eng-check-label">
        <input type="checkbox" checked={d.auto_sync} onChange={(e) => setD({ ...d, auto_sync: e.target.checked })} data-testid={`eng-autosync-${repo.id}`} />
        <span>Sync issues on a schedule <span className="muted small">(reading only; running work is the policy's decision)</span></span>
      </label>
      <div className="eng-actions">
        <button className="btn primary small" type="submit" disabled={!dirty || bad.concurrency || bad.attempts || ctx.busy(`repo:${repo.id}`)} data-testid={`eng-auto-save-${repo.id}`}>Save</button>
        {dirty && <button className="btn small" type="button" onClick={() => setD(init())}>Discard changes</button>}
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------------ analytics

const pct = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);

function Analytics({ ctx }: { ctx: Ctx }) {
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
        <div className="eng-card"><span className="eng-card-value">unknown</span><span className="eng-card-label">Cost</span></div>
      </div>
      <p className="muted small">Cost and model requests are not metered for agent CLI runs, so they show as unknown rather than estimated.</p>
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
