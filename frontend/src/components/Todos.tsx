import { useEffect, useRef, useState } from "react";
import { AgentSession, ApiError, del, get, patch, post } from "../api";
import { Todo, TodoSource, TodoStatus, addTodos, overdue, today, todosChanged } from "../todos";
import { Columns, useColumns } from "./Insights";
import { Started, useInsightsDiscussion } from "./InsightsDiscussions";
import { GhAvatar, githubProfileUrl } from "./GhUser";
import { confirmAction } from "./Confirm";

/** What the to-do list shows: the status and assignee / source filters, and the to-do open on the right. */
export interface TodoNav { id: string | null; status: "active" | TodoStatus | "all"; assignee: string; source: "" | TodoSource }
export const TODO_NAV: TodoNav = { id: null, status: "active", assignee: "", source: "" };

const STATUS_LABEL: Record<TodoStatus, string> = { open: "Open", doing: "In progress", done: "Done" };
const SOURCE_LABEL: Record<TodoSource, string> = { insights: "Repo Insights", radar: "AI Radar", manual: "By hand" };
const avatar = (login: string) => `https://github.com/${encodeURIComponent(login)}.png`;

export function filterTodos(todos: Todo[], nav: TodoNav): Todo[] {
  return todos.filter((t) => (nav.status === "all" || (nav.status === "active" ? t.status !== "done" : t.status === nav.status))
    && (!nav.assignee || (nav.assignee === "-" ? !t.assignee : t.assignee?.toLowerCase() === nav.assignee.toLowerCase()))
    && (!nav.source || t.source === nav.source));
}

/** Overdue first, then by due date, then newest. */
function ordered(todos: Todo[]): Todo[] {
  const rank = (t: Todo) => (t.status === "done" ? 2 : overdue(t) ? 0 : 1);
  return [...todos].sort((a, b) => rank(a) - rank(b) || (a.due ?? "9999").localeCompare(b.due ?? "9999") || (b.created_at ?? "").localeCompare(a.created_at ?? ""));
}

export function DueChip({ t }: { t: Todo }) {
  if (!t.due) return null;
  const late = overdue(t);
  const now = t.status !== "done" && t.due === today();
  return <span className={`chip todo-due ${late ? "overdue" : now ? "today" : ""}`} title={late ? `Overdue: it was due ${t.due}` : `Due ${t.due}`} data-testid={late ? "todo-overdue" : "todo-due"}>
    {late ? "⚠ overdue " : now ? "due today " : "due "}{t.due}</span>;
}

/** The sidebar of the To-do list: the filters, with their counts. */
export function TodoPanel({ todos, nav, onNav }: { todos: Todo[] | null; nav: TodoNav; onNav: (n: TodoNav) => void }) {
  const all = todos ?? [];
  const count = (status: TodoNav["status"]) => filterTodos(all, { ...nav, status }).length;
  const late = all.filter(overdue).length;
  const people = [...new Set(all.filter((t) => t.assignee).map((t) => t.assignee!))].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
  const item = (on: boolean, label: React.ReactNode, n: number, go: () => void, testid: string, extra?: string) => (
    <button className={`list-item ${on ? "selected" : ""}`} onClick={go} data-testid={testid} data-value={extra}>
      <span className="row nowrap">{label}</span><span className="muted small">{n}</span>
    </button>
  );
  return (
    <div className="todo-panel" data-testid="todo-panel">
      <div className="local-head"><b>To-do list</b><span className="spacer" />
        {late > 0 && <span className="chip todo-due overdue" title="To-dos past their due date">⚠ {late} overdue</span>}</div>
      <div className="todo-filter-head muted small">Status</div>
      {(["active", "open", "doing", "done", "all"] as const).map((s) => item(nav.status === s, s === "active" ? "Not done" : s === "all" ? "All" : STATUS_LABEL[s], count(s),
        () => onNav({ ...nav, status: s }), "todo-filter-status", s))}
      <div className="todo-filter-head muted small">Assigned to</div>
      {item(nav.assignee === "", "Anyone", filterTodos(all, { ...nav, assignee: "" }).length, () => onNav({ ...nav, assignee: "" }), "todo-filter-assignee", "")}
      {item(nav.assignee === "-", <span className="muted">Nobody</span>, filterTodos(all, { ...nav, assignee: "-" }).length, () => onNav({ ...nav, assignee: "-" }), "todo-filter-assignee", "-")}
      {people.map((p) => item(nav.assignee.toLowerCase() === p.toLowerCase(), <><GhAvatar login={p} url={avatar(p)} size={16} /> {p}</>,
        filterTodos(all, { ...nav, assignee: p }).length, () => onNav({ ...nav, assignee: p }), "todo-filter-assignee", p))}
      <div className="todo-filter-head muted small">From</div>
      {(["", "insights", "radar", "manual"] as const).map((s) => item(nav.source === s, s ? SOURCE_LABEL[s] : "Anywhere", filterTodos(all, { ...nav, source: s }).length,
        () => onNav({ ...nav, source: s }), "todo-filter-source", s))}
    </div>
  );
}

/** A GitHub login field suggesting people (GitHub users, or who can be assigned in `repo`) when the server's GitHub is signed in. */
function AssigneeInput({ value, onChange, repo, owner, testid, autoFocus }: { value: string; onChange: (v: string) => void; repo?: string; owner: boolean; testid: string; autoFocus?: boolean }) {
  const [opts, setOpts] = useState<{ login: string; name: string | null }[]>([]);
  const id = useRef(`todo-people-${Math.random().toString(36).slice(2)}`).current;
  useEffect(() => {
    if (!owner) return;
    const q = value.trim().replace(/^@/, "");
    if (!q && !repo) { setOpts([]); return; }
    const t = setTimeout(() => {
      get<{ candidates: { login: string; name: string | null }[] }>(`/todos/assignee-candidates?q=${encodeURIComponent(q)}&repo=${encodeURIComponent(repo ?? "")}`)
        .then((r) => setOpts(r.candidates)).catch(() => setOpts([]));
    }, 250);
    return () => clearTimeout(t);
  }, [value, repo, owner]);
  return (
    <>
      <input className="todo-assignee-input" value={value} onChange={(e) => onChange(e.target.value)} placeholder="GitHub login" list={id} autoFocus={autoFocus} data-testid={testid} />
      <datalist id={id}>{opts.map((o) => <option key={o.login} value={o.login}>{o.name ?? ""}</option>)}</datalist>
    </>
  );
}

/** The To-do list: the to-dos on the left, the one open in the middle, its discussions with the agent on the right. */
export default function TodoView({ todos, nav, onNav, sessions, owner, onSource }: { todos: Todo[] | null; nav: TodoNav; onNav: (n: TodoNav) => void;
  sessions: AgentSession[]; owner: boolean; onSource: (t: Todo) => void }) {
  const cols = useColumns();
  const [title, setTitle] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const shown = ordered(filterTodos(todos ?? [], nav));
  const open = (todos ?? []).find((t) => t.id === nav.id) ?? null;
  const disc = useInsightsDiscussion("@todos", open ? `todo:${open.id}` : null, sessions, (body) => post<Started>("/todos/discuss", body),
    { label: "to-do", onFold: () => cols.setMainFolded(true) }, "/todos/discussion");
  const add = async () => {
    if (!title.trim()) return;
    setErr(null);
    try {
      const r = await addTodos([{ title: title.trim(), source: "manual" }], { assignee: nav.assignee && nav.assignee !== "-" ? nav.assignee : null });
      setTitle("");
      if (r.added[0]) onNav({ ...nav, id: r.added[0].id, status: nav.status === "done" ? "active" : nav.status });
    } catch (e) { setErr((e as ApiError).message); }
  };
  const setStatus = async (t: Todo, status: TodoStatus) => {
    try { await patch(`/todos/${t.id}`, { status }); todosChanged(); } catch (e) { setErr((e as ApiError).message); }
  };
  return (
    <div className="insights-view todo-view" data-testid="todo-view">
      <div className="insights-body">
        <Columns cols={cols} mainLabel="to-do" panel={disc.panel} panelShown={disc.shown} list={<>
          <form className="row nowrap todo-new" onSubmit={(e) => { e.preventDefault(); void add(); }}>
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="New to-do…" data-testid="todo-new-title" />
            <button className="btn small primary" disabled={!title.trim()} data-testid="todo-new-add">Add</button>
          </form>
          {err && <div className="error-text small">{err}</div>}
          <div className="todo-list" data-testid="todo-list">
            {todos === null ? <div className="muted pad">Loading…</div>
              : shown.length === 0 ? <div className="muted pad small" data-testid="todo-empty">{todos.length ? "No to-do matches the filters." : "No to-dos yet. Add the new things of Repo Insights and AI Radar with their ＋ To-do button, or write one above."}</div>
              : shown.map((t) => (
                <div key={t.id} className={`list-item todo-item ${t.id === nav.id ? "selected" : ""} ${t.status}`} role="button" tabIndex={0}
                  onClick={() => onNav({ ...nav, id: t.id })} onKeyDown={(e) => { if (e.key === "Enter") onNav({ ...nav, id: t.id }); }} data-testid="todo-item" data-id={t.id} data-status={t.status}>
                  <input type="checkbox" checked={t.status === "done"} title={t.status === "done" ? "Done: click to open it again" : "Mark it done"}
                    onClick={(e) => e.stopPropagation()} onChange={(e) => void setStatus(t, e.target.checked ? "done" : "open")} data-testid="todo-item-done" />
                  <span className="todo-item-body">
                    <span className="todo-item-title">{t.status === "doing" && <span className="chip todo-doing">in progress</span>} {t.title}</span>
                    <span className="row nowrap small muted">
                      {t.assignee && <span className="row nowrap" title={`Assigned to ${t.assignee}`}><GhAvatar login={t.assignee} url={avatar(t.assignee)} size={14} /> {t.assignee}</span>}
                      <DueChip t={t} />
                      <span title={t.source_label ?? undefined}>{t.source === "insights" ? t.repo : SOURCE_LABEL[t.source]}</span>
                      {t.issue_url && <span title={t.issue_url}>#{t.issue_url.split("/").pop()}</span>}
                    </span>
                  </span>
                </div>
              ))}
          </div>
        </>} main={
          <div className="insights-main" data-testid="todo-main">
            {open ? <TodoDetail key={open.id} t={open} owner={owner} onSource={onSource} onAsk={() => disc.ask({})} onDeleted={() => onNav({ ...nav, id: null })} />
              : <div className="muted pad">Choose a to-do.</div>}
          </div>} />
      </div>
    </div>
  );
}

function TodoDetail({ t, owner, onSource, onAsk, onDeleted }: { t: Todo; owner: boolean; onSource: (t: Todo) => void; onAsk: () => Promise<void>; onDeleted: () => void }) {
  const [title, setTitle] = useState(t.title);
  const [notes, setNotes] = useState(t.notes);
  const [who, setWho] = useState(t.assignee ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState<{ repo: string; title: string } | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  useEffect(() => setWho(t.assignee ?? ""), [t.assignee]);
  const save = async (body: Record<string, unknown>) => {
    setErr(null);
    try { await patch(`/todos/${t.id}`, body); todosChanged(); return true; } catch (e) { setErr((e as ApiError).message); return false; }
  };
  const makeIssue = async () => {
    if (!issue) return;
    setBusy(true); setErr(null); setWarn(null);
    try {
      if (who.trim().replace(/^@/, "") !== (t.assignee ?? "") && !(await save({ assignee: who }))) return;
      const r = await post<{ warning: string | null }>(`/todos/${t.id}/issue`, { repo: issue.repo.trim(), title: issue.title.trim() || null });
      setWarn(r.warning);
      setIssue(null);
      todosChanged();
    } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
  };
  const where = t.source === "insights" ? `Repo Insights · ${t.repo}` : t.source === "radar" ? "AI Radar" : null;
  return (
    <div className="insights-report todo-detail" data-testid="todo-detail" data-id={t.id}>
      <div className="row nowrap">
        <input className="todo-title-input" value={title} onChange={(e) => setTitle(e.target.value)} onBlur={() => { if (title.trim() && title !== t.title) void save({ title }); }}
          aria-label="Title" data-testid="todo-title" />
        <button className="btn small" disabled={busy} onClick={async () => { setBusy(true); setErr(null); try { await onAsk(); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); } }}
          title="Ask the agent how to follow it up (it reads the to-do and where it came from): a new discussion in the panel on the right" data-testid="todo-ask">💬 Ask the agent</button>
        <button className="icon-btn small" title="Delete this to-do" data-testid="todo-delete" onClick={async () => {
          if (!(await confirmAction({ title: "Delete this to-do?", message: t.title, confirmLabel: "Delete" }))) return;
          try { await del(`/todos/${t.id}`); todosChanged(); onDeleted(); } catch (e) { setErr((e as ApiError).message); }
        }}>🗑</button>
      </div>
      {err && <div className="error-text small" role="alert">{err}</div>}
      {warn && <div className="banner warn small" data-testid="todo-issue-warning">{warn}</div>}
      <div className="todo-fields">
        <label>Status
          <span className="mode-switch" role="radiogroup">
            {(["open", "doing", "done"] as const).map((s) => <button key={s} role="radio" aria-checked={t.status === s} className={t.status === s ? "active" : ""}
              onClick={() => void save({ status: s })} data-testid={`todo-status-${s}`}>{STATUS_LABEL[s]}</button>)}
          </span>
        </label>
        <label>Assigned to
          <span className="row nowrap">
            {t.assignee && <a href={githubProfileUrl(t.assignee)} target="_blank" rel="noopener noreferrer" title={`Open ${t.assignee} on GitHub`}><GhAvatar login={t.assignee} url={avatar(t.assignee)} size={20} /></a>}
            <AssigneeInput value={who} onChange={setWho} owner={owner} testid="todo-assignee" />
            {who.trim().replace(/^@/, "") !== (t.assignee ?? "") && <button className="btn small" onClick={() => void save({ assignee: who })} data-testid="todo-assignee-save">Assign</button>}
            {t.assignee && <button className="btn small" onClick={() => { setWho(""); void save({ assignee: "" }); }} data-testid="todo-unassign">Unassign</button>}
          </span>
        </label>
        <label>Due
          <span className="row nowrap">
            <input type="date" value={t.due ?? ""} onChange={(e) => void save({ due: e.target.value })} data-testid="todo-due-input" />
            <DueChip t={t} />
          </span>
        </label>
        <label>GitHub issue
          <span className="row nowrap">
            {t.issue_url ? <>
              <a href={t.issue_url} target="_blank" rel="noopener noreferrer" data-testid="todo-issue-link">{t.issue_url.replace("https://github.com/", "")}</a>
              <button className="btn small" onClick={() => void save({ issue_url: "" })} title="Forget the link (the issue stays on GitHub)">Unlink</button>
            </> : owner ? (issue ? null : <button className="btn small" onClick={() => setIssue({ repo: t.repo && t.repo.includes("/") ? t.repo : "", title: t.title })}
              title="Open a GitHub issue for it, assigned to its assignee, and link it here" data-testid="todo-issue-new">Create issue…</button>)
              : <span className="muted small">Sign the server in to GitHub to make an issue of it.</span>}
          </span>
        </label>
      </div>
      {issue && (
        <form className="todo-issue-form" onSubmit={(e) => { e.preventDefault(); void makeIssue(); }} data-testid="todo-issue-form">
          <div className="row nowrap"><span className="muted small">Repository</span>
            <input value={issue.repo} onChange={(e) => setIssue({ ...issue, repo: e.target.value })} placeholder="owner/name" autoFocus data-testid="todo-issue-repo" /></div>
          <div className="row nowrap"><span className="muted small">Title</span>
            <input className="grow" value={issue.title} onChange={(e) => setIssue({ ...issue, title: e.target.value })} data-testid="todo-issue-title" /></div>
          <div className="row nowrap"><span className="muted small">Assignee</span>
            <AssigneeInput value={who} onChange={setWho} owner={owner} repo={/^[\w.-]+\/[\w.-]+$/.test(issue.repo.trim()) ? issue.repo.trim() : undefined} testid="todo-issue-assignee" />
            <span className="muted small">{who.trim() ? "GitHub assigns only people who can be assigned there." : "nobody"}</span></div>
          <div className="row nowrap">
            <button className="btn small primary" disabled={busy || !/^[\w.-]+\/[\w.-]+$/.test(issue.repo.trim())} data-testid="todo-issue-create">{busy ? "Creating…" : "Create issue"}</button>
            <button type="button" className="btn small" onClick={() => setIssue(null)}>Cancel</button>
          </div>
        </form>
      )}
      {where && (
        <div className="row nowrap small todo-source">
          <span className="muted">From</span> <b>{where}</b>{t.source_label && <span className="muted"> · {t.source_label}</span>}
          <button className="btn small" onClick={() => onSource(t)} disabled={t.source === "insights" && t.source_key?.startsWith("f:") && !t.source_path}
            title="Open the summary, report or digest it came from, at the new thing" data-testid="todo-source">Open it ↗</button>
        </div>
      )}
      {t.context && t.context !== t.title && <blockquote className="todo-context small" data-testid="todo-context">{t.context}</blockquote>}
      <label className="todo-notes">Notes
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} onBlur={() => { if (notes !== t.notes) void save({ notes }); }} rows={6}
          placeholder="What you found, who you asked, what is next…" data-testid="todo-notes" />
      </label>
      <div className="muted small">Added {t.created_at?.slice(0, 10)}{t.done_at ? ` · done ${t.done_at.slice(0, 10)}` : ""}</div>
    </div>
  );
}
