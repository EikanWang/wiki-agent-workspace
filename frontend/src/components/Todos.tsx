import { useCallback, useEffect, useRef, useState } from "react";
import { AgentSession, ApiError, del, get, patch, post } from "../api";
import { Todo, TodoPriority, TodoSource, TodoStatus, addTodos, overdue, today, todosChanged } from "../todos";
import { Columns, useColumns } from "./Columns";
import { DiscussBody, Started, useInsightsDiscussion } from "./InsightsDiscussions";
import { GhAvatar, githubProfileUrl } from "./GhUser";
import { confirmAction } from "./Confirm";
import { utc8 } from "../time";
import { tabGet, tabSet } from "../tabState";
import MarkdownView from "./MarkdownView";

export type TodoSort = "smart" | "due" | "priority" | "newest" | "updated" | "title";
/** What the to-do list shows: the filters (status, assignee, source, priority, overdue only, a search), the order,
 * and the to-do open on the right. `reveal`: once that to-do is loaded, the filters that would hide it are cleared. */
export interface TodoNav {
  id: string | null; status: "active" | TodoStatus | "all"; assignee: string; source: "" | TodoSource;
  priority: "" | TodoPriority; overdue: boolean; q: string; sort: TodoSort; reveal?: boolean;
}
export const TODO_NAV: TodoNav = { id: null, status: "active", assignee: "", source: "", priority: "", overdue: false, q: "", sort: "smart" };

const STATUS_LABEL: Record<TodoStatus, string> = { open: "Open", doing: "In progress", done: "Done" };
const SOURCE_LABEL: Record<TodoSource, string> = { insights: "Repo Insights", radar: "AI Radar", manual: "By hand" };
const PRIORITY_LABEL: Record<TodoPriority, string> = { high: "High", normal: "Normal", low: "Low" };
const SORT_LABEL: Record<TodoSort, string> = { smart: "Overdue, priority, due", due: "Due date", priority: "Priority", newest: "Newest", updated: "Last changed", title: "Title" };
const PRIO_RANK: Record<TodoPriority, number> = { high: 0, normal: 1, low: 2 };
const avatar = (login: string) => `https://github.com/${encodeURIComponent(login)}.png`;
const REPO = /^[\w.-]+\/[\w.-]+$/;
const login = (v: string) => v.trim().replace(/^@/, "");

function matchesQuery(t: Todo, q: string): boolean {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = [t.title, t.notes, t.context, t.repo, t.source_label, t.assignee, t.issue_url].filter(Boolean).join("\n").toLowerCase();
  return words.every((w) => hay.includes(w));
}

const statusOk = (t: Todo, s: TodoNav["status"]) => s === "all" || (s === "active" ? t.status !== "done" : t.status === s);
const assigneeOk = (t: Todo, a: string) => !a || (a === "-" ? !t.assignee : t.assignee?.toLowerCase() === a.toLowerCase());

export function filterTodos(todos: Todo[], nav: TodoNav): Todo[] {
  return todos.filter((t) => statusOk(t, nav.status) && assigneeOk(t, nav.assignee) && (!nav.source || t.source === nav.source)
    && (!nav.priority || (t.priority ?? "normal") === nav.priority) && (!nav.overdue || overdue(t)) && matchesQuery(t, nav.q ?? ""));
}

/** The filters with those that would hide `t` cleared (a to-do just added, or opened from elsewhere). */
export function revealIn(nav: TodoNav, t: Todo): TodoNav {
  return {
    ...nav,
    status: statusOk(t, nav.status) ? nav.status : t.status === "done" ? "all" : "active",
    assignee: assigneeOk(t, nav.assignee) ? nav.assignee : "",
    source: !nav.source || t.source === nav.source ? nav.source : "",
    priority: !nav.priority || (t.priority ?? "normal") === nav.priority ? nav.priority : "",
    overdue: nav.overdue && overdue(t),
    q: matchesQuery(t, nav.q ?? "") ? nav.q : "",
  };
}

/** In the order chosen; the default: what is not done first, overdue first, then by priority, due date, newest. */
export function ordered(todos: Todo[], sort: TodoSort = "smart"): Todo[] {
  const rank = (t: Todo) => (t.status === "done" ? 2 : overdue(t) ? 0 : 1);
  const prio = (t: Todo) => PRIO_RANK[t.priority ?? "normal"] ?? 1;
  const due = (a: Todo, b: Todo) => a.due.localeCompare(b.due);
  const newest = (a: Todo, b: Todo) => (b.created_at ?? "").localeCompare(a.created_at ?? "");
  const smart = (a: Todo, b: Todo) => rank(a) - rank(b) || prio(a) - prio(b) || due(a, b) || newest(a, b);
  const by: Record<TodoSort, (a: Todo, b: Todo) => number> = {
    smart,
    due: (a, b) => due(a, b) || smart(a, b),
    priority: (a, b) => prio(a) - prio(b) || smart(a, b),
    newest,
    updated: (a, b) => (b.updated_at ?? "").localeCompare(a.updated_at ?? "") || newest(a, b),
    title: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" }) || newest(a, b),
  };
  return [...todos].sort(by[sort] ?? smart);
}

export function DueChip({ t }: { t: Todo }) {
  const late = overdue(t);
  const now = t.status !== "done" && t.due === today();
  return <span className={`chip todo-due ${late ? "overdue" : now ? "today" : ""}`} title={late ? `Overdue: it was due ${t.due}` : `Due ${t.due}`} data-testid={late ? "todo-overdue" : "todo-due"}>
    {late ? "⚠ overdue " : now ? "due today " : "due "}{t.due}</span>;
}

function PriorityChip({ p }: { p: TodoPriority | undefined }) {
  if (!p || p === "normal") return null;
  return <span className={`chip todo-prio ${p}`} title={`${PRIORITY_LABEL[p]} priority`} data-testid="todo-prio">{p === "high" ? "↑ high" : "↓ low"}</span>;
}

/** The sidebar of the To-do list: the filters, with their counts. */
export function TodoPanel({ todos, nav, onNav }: { todos: Todo[] | null; nav: TodoNav; onNav: (n: TodoNav) => void }) {
  const all = todos ?? [];
  const late = filterTodos(all, { ...nav, overdue: true }).length;
  const people = [...new Map(all.flatMap((t) => t.assignee ? [[t.assignee.toLowerCase(), t.assignee] as const] : [])).values()]
    .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
  const n = (patch: Partial<TodoNav>) => filterTodos(all, { ...nav, ...patch }).length;
  const item = (on: boolean, label: React.ReactNode, count: number, go: () => void, testid: string, extra?: string) => (
    <button key={`${testid}:${extra}`} className={`list-item ${on ? "selected" : ""}`} onClick={go} data-testid={testid} data-value={extra}>
      <span className="row nowrap">{label}</span><span className="muted small">{count}</span>
    </button>
  );
  return (
    <div className="todo-panel" data-testid="todo-panel">
      <div className="local-head"><b>To-do list</b><span className="spacer" />
        {(late > 0 || nav.overdue) && <button className={`chip todo-due overdue todo-overdue-toggle ${nav.overdue ? "on" : ""}`} aria-pressed={nav.overdue}
          onClick={() => onNav({ ...nav, overdue: !nav.overdue })} title={nav.overdue ? "Showing only the overdue to-dos: click to show all" : "Show only the to-dos past their due date"}
          data-testid="todo-filter-overdue">⚠ {late} overdue</button>}</div>
      <div className="todo-filter-head muted small">Status</div>
      {(["active", "open", "doing", "done", "all"] as const).map((s) => item(nav.status === s, s === "active" ? "Not done" : s === "all" ? "All" : STATUS_LABEL[s], n({ status: s }),
        () => onNav({ ...nav, status: s }), "todo-filter-status", s))}
      <div className="todo-filter-head muted small">Priority</div>
      {(["", "high", "normal", "low"] as const).map((p) => item(nav.priority === p, p ? PRIORITY_LABEL[p] : "Any", n({ priority: p }),
        () => onNav({ ...nav, priority: p }), "todo-filter-priority", p))}
      <div className="todo-filter-head muted small" title="Who it is assigned to in this list (GitHub is told only when you make an issue of it)">Assigned to</div>
      {item(nav.assignee === "", "Anyone", n({ assignee: "" }), () => onNav({ ...nav, assignee: "" }), "todo-filter-assignee", "")}
      {item(nav.assignee === "-", <span className="muted">Nobody</span>, n({ assignee: "-" }), () => onNav({ ...nav, assignee: "-" }), "todo-filter-assignee", "-")}
      {people.map((p) => item(nav.assignee.toLowerCase() === p.toLowerCase(), <><GhAvatar login={p} url={avatar(p)} size={16} /> {p}</>,
        n({ assignee: p }), () => onNav({ ...nav, assignee: p }), "todo-filter-assignee", p))}
      <div className="todo-filter-head muted small">From</div>
      {(["", "insights", "radar", "manual"] as const).map((s) => item(nav.source === s, s ? SOURCE_LABEL[s] : "Anywhere", n({ source: s }),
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
    const q = login(value);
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

/** Saves what is typed in the open to-do but not saved yet (its title and notes); false when that failed. */
type Flush = () => Promise<boolean>;

/** The To-do list: the to-dos on the left, the one open in the middle, its discussions with the agent on the right. */
export default function TodoView({ todos, err: loadErr, onRetry, nav, onNav, sessions, owner, onSource }: { todos: Todo[] | null; err?: string | null; onRetry?: () => void;
  nav: TodoNav; onNav: (n: TodoNav) => void; sessions: AgentSession[]; owner: boolean; onSource: (t: Todo) => void }) {
  const cols = useColumns("todos");
  const [deadline, setDeadline] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const flushRef = useRef<Flush>(async () => true);
  const shown = ordered(filterTodos(todos ?? [], nav), nav.sort);
  const open = (todos ?? []).find((t) => t.id === nav.id) ?? null;
  // whatever starts a discussion (the button, or a question typed in the panel) first saves what is typed in the to-do
  const start = useCallback(async (body: DiscussBody & { discussion: string }) => {
    if (!(await flushRef.current())) throw new ApiError(409, "UNSAVED", "Your changes to the to-do could not be saved, so the agent was not asked: try again.");
    return post<Started>("/todos/discuss", body);
  }, []);
  const disc = useInsightsDiscussion("@todos", open ? `todo:${open.id}` : null, sessions, start,
    { label: "to-do", onFold: () => cols.setMainFolded(true) }, "/todos/discussion", "todos");
  useEffect(() => {
    if (!nav.reveal) return;
    if (!nav.id) {
      if (cols.list.folded) cols.list.setFolded(false);
      onNav({ ...nav, reveal: undefined });
    } else if (open) onNav({ ...revealIn(nav, open), reveal: undefined });
  }, [nav, open, onNav, cols.list]);
  // another to-do is shown, or one is added, only once what is typed in the open one is saved (else it stays open, with
  // what was typed and why it was not saved)
  const select = async (id: string) => {
    if (id === nav.id || !(await flushRef.current())) return;
    onNav({ ...nav, id });
  };
  const add = async () => {
    if (!title.trim()) return;
    setErr(null);
    if (!(await flushRef.current())) return;
    try {
      const r = await addTodos([{ title: title.trim(), source: "manual" }], {
        due: deadline, assignee: nav.assignee && nav.assignee !== "-" ? nav.assignee : null, priority: nav.priority || undefined });
      setDeadline(null);
      setTitle("");
      const t = r.added[0];
      if (t) onNav({ ...revealIn(nav, t), id: t.id });
    } catch (e) { setErr((e as ApiError).message); }
  };
  const setStatus = async (t: Todo, status: TodoStatus) => {
    try { await patch(`/todos/${t.id}`, { status }); todosChanged(); } catch (e) { setErr((e as ApiError).message); }
  };
  const filtered = nav.status !== "active" || nav.assignee || nav.source || nav.priority || nav.overdue || nav.q;
  return (
    <div className="insights-view todo-view" data-testid="todo-view">
      <div className="insights-body">
        <Columns cols={cols} mainLabel="to-do" panel={disc.panel} panelShown={disc.shown} list={<>
          <form className="row todo-new" onSubmit={(e) => { e.preventDefault(); void add(); }}>
            <input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} placeholder="New to-do…" data-testid="todo-new-title" />
            <label className="row nowrap">Due <input type="date" required value={deadline ?? today(7)} onChange={(e) => setDeadline(e.target.value)} data-testid="todo-new-due" /></label>
            <button className="btn small primary" disabled={!title.trim()} data-testid="todo-new-add">Add</button>
          </form>
          <div className="row nowrap todo-search">
            <input type="search" value={nav.q ?? ""} onChange={(e) => onNav({ ...nav, q: e.target.value })} placeholder="Search title, notes, source, assignee…"
              aria-label="Search the to-dos" data-testid="todo-search" />
            <select value={nav.sort ?? "smart"} onChange={(e) => onNav({ ...nav, sort: e.target.value as TodoSort })} aria-label="Order" title="Order of the list" data-testid="todo-sort">
              {(Object.keys(SORT_LABEL) as TodoSort[]).map((k) => <option key={k} value={k}>{SORT_LABEL[k]}</option>)}
            </select>
          </div>
          {err && <div className="error-text small">{err}</div>}
          {loadErr && todos !== null && (
            <div className="banner warn small row nowrap" role="alert" data-testid="todo-load-error">
              <span>Could not refresh the list: {loadErr}</span><span className="spacer" />
              {onRetry && <button className="btn small" onClick={onRetry} data-testid="todo-load-retry">Retry</button>}
            </div>
          )}
          <div className="todo-list" data-testid="todo-list">
            {todos === null ? (loadErr
              ? <div className="pad small" role="alert" data-testid="todo-load-error"><div className="error-text">The to-dos could not be loaded: {loadErr}</div>
                {onRetry && <button className="btn small" onClick={onRetry} data-testid="todo-load-retry">Retry</button>}</div>
              : <div className="muted pad">Loading…</div>)
              : shown.length === 0 ? <div className="muted pad small" data-testid="todo-empty">{todos.length
                ? <>No to-do matches the filters.{filtered && <> <button className="link-btn small" onClick={() => onNav({ ...TODO_NAV, id: nav.id, sort: nav.sort })} data-testid="todo-clear-filters">Clear them</button></>}</>
                : "No to-dos yet. Add the new things of Repo Insights and AI Radar with their ＋ To-do button, or write one above."}</div>
              : shown.map((t) => (
                <div key={t.id} className={`list-item todo-item ${t.id === nav.id ? "selected" : ""} ${t.status}`} role="button" tabIndex={0}
                  onClick={() => void select(t.id)} onKeyDown={(e) => { if (e.key === "Enter") void select(t.id); }} data-testid="todo-item" data-id={t.id} data-status={t.status} data-priority={t.priority}>
                  <input type="checkbox" checked={t.status === "done"} title={t.status === "done" ? "Done: click to open it again" : "Mark it done"}
                    onClick={(e) => e.stopPropagation()} onChange={(e) => void setStatus(t, e.target.checked ? "done" : "open")} data-testid="todo-item-done" />
                  <span className="todo-item-body">
                    <span className="todo-item-title"><PriorityChip p={t.priority} />{t.status === "doing" && <span className="chip todo-doing">in progress</span>} {t.title}</span>
                    <span className="row nowrap small muted">
                      {t.assignee && <span className="row nowrap" title={`Assigned to ${t.assignee} (in this list)`}><GhAvatar login={t.assignee} url={avatar(t.assignee)} size={14} /> {t.assignee}</span>}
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
            {open ? <TodoDetail key={open.id} t={open} owner={owner} onSource={onSource} flushRef={flushRef} onAsk={() => disc.ask({})} agent={disc.picker} onDeleted={() => onNav({ ...nav, id: null })} />
              : <div className="muted pad">{nav.id && todos !== null ? "This to-do is not in the list any more." : "Choose a to-do."}</div>}
          </div>} />
      </div>
    </div>
  );
}

interface IssueDraft { repo: string; title: string; body: string; assignee: string; alsoLocal: boolean; preview: boolean; retry: boolean }

// Only the fields being edited belong in this tab's draft. Restoring notes should never revert
// a title changed in another tab. Keep an in-memory fallback if session storage is unavailable.
type Draft = Partial<Pick<Todo, "title" | "notes">>;
const drafts = new Map<string, Draft>();
function readDraft(id: string): Draft {
  const local = drafts.get(id);
  if (local) return local;
  try {
    const d = JSON.parse(tabGet(`waw.todo.draft.${id}`) ?? "{}");
    return { title: typeof d.title === "string" ? d.title : undefined, notes: typeof d.notes === "string" ? d.notes : undefined };
  } catch { return {}; }
}

function writeDraft(id: string, d: Draft) {
  const empty = d.title === undefined && d.notes === undefined;
  if (empty) drafts.delete(id);
  else drafts.set(id, d);
  tabSet(`waw.todo.draft.${id}`, empty ? null : JSON.stringify(d), false);
}

function TodoDetail({ t, owner, onSource, onAsk, agent, onDeleted, flushRef }: { t: Todo; owner: boolean; onSource: (t: Todo) => void; onAsk: () => Promise<void>; agent?: React.ReactNode; onDeleted: () => void;
  flushRef: React.MutableRefObject<Flush> }) {
  const [draft] = useState(() => {
    const d = readDraft(t.id);
    return { title: d.title === t.title ? undefined : d.title, notes: d.notes === t.notes ? undefined : d.notes };
  });
  useEffect(() => { writeDraft(t.id, draft); }, [t.id, draft]);
  const [title, setTitle] = useState(draft?.title ?? t.title);
  const [notes, setNotes] = useState(draft?.notes ?? t.notes);
  const [who, setWho] = useState(t.assignee ?? "");
  const [err, setErr] = useState<string | null>(draft.title !== undefined || draft.notes !== undefined ? "Restored unsaved edits from this tab. Leave the field to save them." : null);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState<IssueDraft | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  useEffect(() => setWho(t.assignee ?? ""), [t.assignee]);
  // what is typed (latest) and what the server has: the title and notes are saved when they lose focus, and before
  // anything that reads them (asking the agent, making an issue), in order
  const typed = useRef({ title, notes });
  typed.current = { title, notes };
  const saved = useRef({ title: t.title, notes: t.notes });
  const sent = useRef({ title: t.title, notes: t.notes }); // saved, or being saved (not sent twice)
  const chain = useRef<Promise<boolean>>(Promise.resolve(true));
  const edit = (field: keyof Draft, value: string) => {
    if (field === "title") setTitle(value);
    else setNotes(value);
    writeDraft(t.id, { ...readDraft(t.id), [field]: value === saved.current[field] && value === sent.current[field] ? undefined : value });
  };
  const save = useCallback((body: Record<string, unknown>) => {
    if (typeof body.title === "string") sent.current.title = body.title;
    if (typeof body.notes === "string") sent.current.notes = body.notes;
    const run = chain.current.then(async () => {
      try {
        await patch(`/todos/${t.id}`, body);
        if (typeof body.title === "string") saved.current.title = body.title;
        if (typeof body.notes === "string") saved.current.notes = body.notes;
        if (body.title !== undefined || body.notes !== undefined) {
          const d = { ...readDraft(t.id) };
          // A delayed response must not clear a newer edit.
          if (d.title === body.title) delete d.title;
          if (d.notes === body.notes) delete d.notes;
          writeDraft(t.id, d);
        }
        todosChanged();
        return true;
      } catch (e) {
        if (typeof body.title === "string") sent.current.title = saved.current.title; // to be sent again
        if (typeof body.notes === "string") sent.current.notes = saved.current.notes;
        setErr(`Not saved: ${(e as ApiError).message}`);
        return false;
      }
    });
    chain.current = run;
    return run;
  }, [t.id]);
  const flush = useCallback(async () => {
    const body: Record<string, string> = {};
    const { title: ti, notes: no } = typed.current;
    if (!ti.trim()) { setErr("Enter a title before saving."); return false; }
    if (ti !== sent.current.title) body.title = ti;
    if (no !== sent.current.notes) body.notes = no;
    if (Object.keys(body).length) {
      setErr(null);
      await save(body);
    } else await chain.current; // (a change of the status, due date… that failed does not matter here)
    const now = typed.current;
    return now.notes === saved.current.notes && now.title === saved.current.title;
  }, [save]);
  useEffect(() => {
    flushRef.current = flush;
    return () => {
      flushRef.current = async () => true;
      // closed (another view, a to-do opened from elsewhere): what was typed is saved, and kept until it is
      if (typed.current.notes !== saved.current.notes || typed.current.title !== saved.current.title) void flush();
    };
  }, [flush, flushRef, t.id]);
  // its issue being made (here or in another tab): looked at again until GitHub has answered
  useEffect(() => {
    if (t.issue_state !== "pending") return;
    const i = setInterval(() => { if (document.visibilityState !== "hidden") todosChanged(); }, 4000);
    return () => clearInterval(i);
  }, [t.issue_state]);
  const guarded = async (what: () => Promise<void>) => {
    setBusy(true); setErr(null);
    try {
      if (!(await flush())) return;
      await what();
    } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
  };
  const openIssue = () => guarded(async () => {
    const p = await get<{ title: string; body: string; assignee: string | null; repo: string | null; retry: boolean }>(`/todos/${t.id}/issue-preview`);
    setWarn(null);
    setIssue({ repo: p.repo ?? (t.repo && REPO.test(t.repo) ? t.repo : ""), title: p.title, body: p.body, assignee: p.assignee ?? "", alsoLocal: false, preview: false, retry: p.retry });
  });
  const resetText = () => guarded(async () => {
    const p = await get<{ title: string; body: string }>(`/todos/${t.id}/issue-preview?reset=true`);
    setIssue((x) => (x ? { ...x, body: p.body } : x));
  });
  const makeIssue = () => guarded(async () => {
    if (!issue) return;
    setWarn(null);
    try {
      const r = await post<{ warning: string | null }>(`/todos/${t.id}/issue`, { repo: issue.repo.trim(), title: issue.title.trim() || null, body: issue.body, assignee: login(issue.assignee), retry: issue.retry });
      setWarn(r.warning);
      setIssue(null);
      if (issue.alsoLocal && login(issue.assignee) !== (t.assignee ?? "")) await save({ assignee: login(issue.assignee) });
    } catch (e) {
      // being made elsewhere, made, or not known whether made: the GitHub issue row says what to do next
      if (["ISSUE_PENDING", "ISSUE_EXISTS", "ISSUE_UNCERTAIN"].includes((e as ApiError).code)) setIssue(null);
      throw e;
    } finally { todosChanged(); }
  });
  const where = t.source === "insights" ? `Repo Insights · ${t.repo}` : t.source === "radar" ? "AI Radar" : null;
  const gone = t.source_exists === false;
  const issueWho = issue ? login(issue.assignee) : "";
  return (
    <div className="insights-report todo-detail" data-testid="todo-detail" data-id={t.id}>
      <div className="row nowrap">
        <input className="todo-title-input" value={title} maxLength={300} onChange={(e) => edit("title", e.target.value)} onBlur={() => { void flush(); }}
          aria-label="Title" data-testid="todo-title" />
        <button className="btn small" disabled={busy} onClick={() => void guarded(onAsk)}
          title="Ask the agent how to follow it up (it reads the to-do and where it came from): a new discussion in the panel on the right" data-testid="todo-ask">💬 Ask the agent</button>
        {agent}
        <button className="icon-btn small" title={t.issue_state === "pending" ? "Its GitHub issue is being made: delete it once GitHub has answered" : "Delete this to-do"}
          disabled={t.issue_state === "pending"} data-testid="todo-delete" onClick={async () => {
          if (!(await confirmAction({ title: "Delete this to-do?", message: t.title, confirmLabel: "Delete" }))) return;
          try { await del(`/todos/${t.id}`); saved.current = { ...typed.current }; sent.current = { ...typed.current }; writeDraft(t.id, {}); todosChanged(); onDeleted(); } catch (e) { setErr((e as ApiError).message); }
        }}>🗑</button>
      </div>
      {err && <div className="error-text small" role="alert" data-testid="todo-error">{err}</div>}
      {warn && <div className="banner warn small" data-testid="todo-issue-warning">{warn}</div>}
      <div className="todo-fields">
        <label>Status
          <span className="mode-switch" role="radiogroup">
            {(["open", "doing", "done"] as const).map((s) => <button key={s} role="radio" aria-checked={t.status === s} className={t.status === s ? "active" : ""}
              onClick={() => void save({ status: s })} data-testid={`todo-status-${s}`}>{STATUS_LABEL[s]}</button>)}
          </span>
        </label>
        <label>Priority
          <span className="mode-switch" role="radiogroup">
            {(["high", "normal", "low"] as const).map((p) => <button key={p} role="radio" aria-checked={(t.priority ?? "normal") === p} className={(t.priority ?? "normal") === p ? "active" : ""}
              onClick={() => void save({ priority: p })} data-testid={`todo-priority-${p}`}>{PRIORITY_LABEL[p]}</button>)}
          </span>
        </label>
        <label>Assigned to
          <span className="todo-assignee-field">
            <span className="row nowrap">
              {t.assignee && <a href={githubProfileUrl(t.assignee)} target="_blank" rel="noopener noreferrer" title={`Open ${t.assignee} on GitHub`}><GhAvatar login={t.assignee} url={avatar(t.assignee)} size={20} /></a>}
              <AssigneeInput value={who} onChange={setWho} owner={owner} testid="todo-assignee" />
              {login(who) !== (t.assignee ?? "") && <button className="btn small" onClick={() => void save({ assignee: who })} data-testid="todo-assignee-save">Assign</button>}
              {t.assignee && <button className="btn small" onClick={() => { setWho(""); void save({ assignee: "" }); }} data-testid="todo-unassign">Unassign</button>}
            </span>
            <span className="muted small" data-testid="todo-assignee-hint">In this list only: GitHub is not told{t.issue_url ? " (the issue keeps its own assignees)" : " unless you make an issue of it"}.</span>
          </span>
        </label>
        <label>Due
          <span className="row nowrap">
            <input type="date" required value={t.due} onChange={(e) => { if (e.target.value) void save({ due: e.target.value }); }} data-testid="todo-due-input" />
            <DueChip t={t} />
          </span>
        </label>
        <label>GitHub issue
          <span className="row nowrap">
            {t.issue_url ? <>
              <a href={t.issue_url} target="_blank" rel="noopener noreferrer" data-testid="todo-issue-link">{t.issue_url.replace("https://github.com/", "")}</a>
              <button className="btn small" onClick={() => void save({ issue_url: "" })} title="Forget the link (the issue stays on GitHub)">Unlink</button>
            </> : t.issue_state === "pending" ? <span className="muted small" data-testid="todo-issue-pending"
                title="If the server stopped meanwhile, after 10 minutes you can check GitHub for it">Its issue is being made{t.issue_attempt?.at ? ` (since ${utc8(t.issue_attempt.at, false)})` : ""}…</span>
              : t.issue_state === "uncertain" ? <span className="muted small" data-testid="todo-issue-unknown">Not known whether it was made: see below</span>
              : owner ? (issue ? null : <button className="btn small" disabled={busy} onClick={() => void openIssue()}
                title="Open a GitHub issue for it (you see and can edit what is published first) and link it here" data-testid="todo-issue-new">Create issue…</button>)
              : <span className="muted small">Sign the server in to GitHub to make an issue of it.</span>}
          </span>
        </label>
      </div>
      {t.issue_state === "uncertain" && !issue && <IssueRecovery t={t} owner={owner} busy={busy} guarded={guarded} onAgain={() => void openIssue()} />}
      {issue && !t.issue_url && (
        <form className="todo-issue-form" onSubmit={(e) => { e.preventDefault(); void makeIssue(); }} data-testid="todo-issue-form">
          <div className="muted small">What is published on GitHub (as the server's GitHub account), visible to everyone who can see the repository:</div>
          {issue.retry && <div className="banner warn small" data-testid="todo-issue-retry-note">What was sent last time. If GitHub did make that issue, this makes a second one.</div>}
          <div className="row nowrap"><span className="muted small">Repository</span>
            <input value={issue.repo} onChange={(e) => setIssue({ ...issue, repo: e.target.value })} placeholder="owner/name" autoFocus data-testid="todo-issue-repo" /></div>
          <div className="row nowrap"><span className="muted small">Title</span>
            <input className="grow" maxLength={256} value={issue.title} onChange={(e) => setIssue({ ...issue, title: e.target.value })} data-testid="todo-issue-title" /></div>
          <div className="row nowrap"><span className="muted small">GitHub assignee</span>
            <AssigneeInput value={issue.assignee} onChange={(v) => setIssue({ ...issue, assignee: v })} owner={owner} repo={REPO.test(issue.repo.trim()) ? issue.repo.trim() : undefined} testid="todo-issue-assignee" />
            <span className="muted small" data-testid="todo-issue-assignee-hint">{issueWho ? "Of the issue only; GitHub assigns only people who can be assigned there." : "nobody"}</span></div>
          {issueWho !== (t.assignee ?? "") && (
            <label className="row nowrap small"><input type="checkbox" checked={issue.alsoLocal} onChange={(e) => setIssue({ ...issue, alsoLocal: e.target.checked })} data-testid="todo-issue-also-local" />
              {issueWho ? `Also assign the to-do to ${issueWho} in this list` : "Also unassign the to-do in this list"}{t.assignee ? ` (now ${t.assignee})` : ""}</label>
          )}
          <div className="row nowrap"><span className="muted small">Text</span>
            <span className="mode-switch" role="tablist">
              <button type="button" role="tab" aria-selected={!issue.preview} className={!issue.preview ? "active" : ""} onClick={() => setIssue({ ...issue, preview: false })} data-testid="todo-issue-write">Write</button>
              <button type="button" role="tab" aria-selected={issue.preview} className={issue.preview ? "active" : ""} onClick={() => setIssue({ ...issue, preview: true })} data-testid="todo-issue-preview">Preview</button>
            </span>
            <span className="spacer" />
            <button type="button" className="link-btn small" disabled={busy} onClick={() => void resetText()} title="Write the text again from the to-do (its notes, where it was seen, the due date)" data-testid="todo-issue-reset">Reset from the to-do</button>
          </div>
          {issue.preview
            ? <div className="todo-issue-preview" data-testid="todo-issue-preview-text"><MarkdownView text={issue.body || "_(no text)_"} className="insights-md" /></div>
            : <textarea rows={8} value={issue.body} onChange={(e) => setIssue({ ...issue, body: e.target.value })} data-testid="todo-issue-body" />}
          <div className="row nowrap">
            <button className="btn small primary" disabled={busy || !REPO.test(issue.repo.trim()) || !issue.title.trim()} data-testid="todo-issue-create">{busy ? "Creating…" : issue.retry ? "Create it again" : "Create issue"}</button>
            <button type="button" className="btn small" onClick={() => setIssue(null)}>Cancel</button>
          </div>
        </form>
      )}
      {where && (
        <div className="row nowrap small todo-source">
          <span className="muted">From</span> <b>{where}</b>{t.source_label && <span className="muted"> · {t.source_label}</span>}
          {gone
            ? <span className="muted" title="The summary, report or digest it was seen in was deleted or moved; the to-do keeps what it said" data-testid="todo-source-missing">(no longer there)</span>
            : <button className="btn small" onClick={() => onSource(t)} title="Open the summary, report or digest it came from, at the new thing" data-testid="todo-source">Open it ↗</button>}
        </div>
      )}
      {t.context && t.context !== t.title && <blockquote className="todo-context small" data-testid="todo-context">{t.context}</blockquote>}
      <label className="todo-notes">Notes
        <textarea value={notes} maxLength={20000} onChange={(e) => edit("notes", e.target.value)} onBlur={() => { void flush(); }} rows={6}
          placeholder="What you found, who you asked, what is next…" data-testid="todo-notes" />
      </label>
      <div className="muted small">Added {t.created_at?.slice(0, 10)}{t.done_at ? ` · done ${t.done_at.slice(0, 10)}` : ""}</div>
    </div>
  );
}

interface Candidate { url: string; number: number | null; title: string; created_at: string | null; creator: string | null; match: boolean }

/** GitHub's answer to "make the issue" was unclear or lost (or the server stopped half-way): whether it made the issue
 * is not known, so it is not made again by itself. Look on GitHub (the issues made since), link the one it made, make
 * it again (confirmed), or forget the attempt. */
function IssueRecovery({ t, owner, busy, guarded, onAgain }: { t: Todo; owner: boolean; busy: boolean; guarded: (f: () => Promise<void>) => Promise<void>; onAgain: () => void }) {
  const [found, setFound] = useState<{ repo: string; creator: string | null; candidates: Candidate[] } | null>(null);
  const [url, setUrl] = useState("");
  const a = t.issue_attempt ?? {};
  const link = (u: string) => guarded(async () => { await patch(`/todos/${t.id}`, { issue_url: u.trim() }); todosChanged(); });
  const check = () => guarded(async () => { setFound(await get(`/todos/${t.id}/issue-check`)); });
  const again = async () => {
    if (!(await confirmAction({ title: "Make the issue again?", confirmLabel: "Make it again",
      message: `If GitHub did make “${a.title ?? t.title}” in ${a.repo ?? "the repository"}, this makes a second one. Check GitHub first when you can.` }))) return;
    onAgain();
  };
  const forget = () => guarded(async () => { await del(`/todos/${t.id}/issue-attempt`); todosChanged(); });
  return (
    <div className="banner warn small todo-issue-uncertain" role="status" data-testid="todo-issue-uncertain">
      <div>GitHub did not answer clearly whether it made the issue{a.title ? <> “<b>{a.title}</b>”</> : ""}{a.repo ? <> in <b>{a.repo}</b></> : ""}
        {a.at ? ` (${utc8(a.at, false)})` : ""}, so it is not made again by itself. Check GitHub first, then link the issue it made or make it again.</div>
      <div className="row">
        {owner && a.repo && <button className="btn small" disabled={busy} onClick={() => void check()} data-testid="todo-issue-check">Check GitHub</button>}
        {a.repo && <a className="small" href={`https://github.com/${a.repo}/issues?q=${encodeURIComponent(`is:issue in:title "${a.title ?? ""}"`)}`} target="_blank" rel="noopener noreferrer">Search it on GitHub ↗</a>}
        <span className="spacer" />
        {owner && <button className="btn small" disabled={busy} onClick={() => void again()} data-testid="todo-issue-again">Make it again…</button>}
        <button className="btn small" disabled={busy} onClick={() => void forget()} title="No issue was made, or none is wanted: offer “Create issue” as usual" data-testid="todo-issue-forget">Forget it</button>
      </div>
      {found && (found.candidates.length === 0
        ? <div data-testid="todo-issue-none">GitHub shows no issue made in {found.repo}{found.creator ? ` by ${found.creator}` : ""} since then: it was most likely not made (Make it again…).</div>
        : <div className="todo-issue-candidates" data-testid="todo-issue-candidates">
          <div className="muted">Made in {found.repo}{found.creator ? ` by ${found.creator}` : ""} since then:</div>
          {found.candidates.map((c) => (
            <div key={c.url} className="row" data-testid="todo-issue-candidate" data-match={c.match}>
              <a href={c.url} target="_blank" rel="noopener noreferrer">#{c.number} {c.title}</a>
              {c.match && <span className="chip">same title</span>}
              <span className="muted">{c.created_at ? utc8(c.created_at, false) : ""}</span>
              <span className="spacer" />
              <button className="btn small" disabled={busy} onClick={() => void link(c.url)} data-testid="todo-issue-link-this">Link this</button>
            </div>
          ))}
        </div>)}
      <form className="row nowrap" onSubmit={(e) => { e.preventDefault(); if (url.trim()) void link(url); }}>
        <input className="grow" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/name/issues/123" aria-label="The issue's address" data-testid="todo-issue-link-url" />
        <button className="btn small" disabled={busy || !url.trim()} data-testid="todo-issue-link-save">Link</button>
      </form>
    </div>
  );
}
