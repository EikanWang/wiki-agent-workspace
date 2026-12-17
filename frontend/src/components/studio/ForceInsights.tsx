/* Task Forces → Insights: what the project's mission history says (counts over the missions read, with their sample),
   how each force, template and role fared, improvement suggestions that quote their evidence, and the lessons the
   owner curates from a mission's feedback, errors and result. Only lessons switched on reach later launches (as the
   mission's notes); history is never added on its own. The panel keeps it mounted and says when it is shown
   (`active`): it reads again each time it is shown. Unsaved lesson text is never replaced without asking.
   Backend: studio/force_insights.py. */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { confirmAction } from "../Confirm";
import { timeAgo, utc8 } from "../../time";
import { requestId, studioHeaders } from "../agentStudioApi";
import { errText } from "./common";
import type { MissionStatus } from "./forceApi";
import "./ForceInsights.css";

type Rate = number | null;
interface Evidence { mission: string; objective: string; task?: string; taskTitle?: string; attempt?: string; run?: string; text?: string }
interface Suggestion {
  id: string; severity: "warning" | "info"; target: { kind: "template" | "force" | "role"; id: string; name: string };
  title: string; detail: string; metric: { label: string; value: number; sample: number }; evidence: Evidence[];
}
interface TemplateStat {
  id: string; name: string; role: string; roleName: string; workflow: string; missions: number; attempts: number; completed: number;
  failed: number; cancelled: number; open: number; revisions: number; accepted: number; firstPass: number; managerTurns: number;
  managerFailures: number; roleNames: string[]; failureRate: Rate; revisionRate: Rate; firstPassRate: Rate; medianSeconds: number | null; timed: number;
}
interface ForceStat {
  id: string; name: string; missions: number; completed: number; failed: number; cancelled: number; active: number; tasks: number;
  accepted: number; failedTasks: number; firstPass: number; exhausted: number; managerTurns: number; managerFailures: number;
  failureRate: Rate; acceptRate: Rate; medianSeconds: number | null; timed: number; lastMission: string | null;
}
interface RoleStat { role: string; name: string; templates: string[]; attempts: number; completed: number; failed: number; revisions: number; failureRate: Rate; revisionRate: Rate }
interface Lesson { id: string; mission: string | null; body: string; enabled: boolean; created: number; missionStatus?: string | null; missionObjective?: string | null }
interface Snippet { kind: "feedback" | "error" | "manager"; task?: string; text: string }
interface HistoryItem {
  id: string; objective: string; status: MissionStatus; forceName: string; created: number; updated: number; tasks: number;
  accepted: number; failedTasks: number; snippets: Snippet[]; lessons: number; result?: string;
}
interface Insights {
  generated: number;
  scope: { missions: number; analyzed: number; unreadable: number; limit: number; since: number | null; until: number | null };
  statuses: Partial<Record<MissionStatus, number>>;
  totals: { tasks: number; accepted: number; failedTasks: number; attempts: number; completedAttempts: number; failedAttempts: number; cancelledAttempts: number; revisions: number; managerTurns: number; managerFailures: number };
  forces: ForceStat[]; templates: TemplateStat[]; roles: RoleStat[]; suggestions: Suggestion[]; lessons: Lesson[]; history: HistoryItem[];
  limits: { lessons: number; enabled: number; body: number; contextChars: number; minAttempts: number; minReviews: number; minMissions: number };
}
type LessonChange = { action: "add"; mission: string; body: string; enabled: boolean } | { action: "edit"; lesson: string; body?: string; enabled?: boolean } | { action: "remove"; lesson: string };

const STATUS_LABEL: Record<MissionStatus, string> = {
  planning: "Planning", running: "Running", paused: "Paused", attention: "Needs attention", summarizing: "Summarizing",
  completed: "Completed", cancelled: "Cancelled", failed: "Failed",
};
const STATUS_ORDER: MissionStatus[] = ["completed", "failed", "cancelled", "attention", "running", "planning", "paused", "summarizing"];

const pct = (r: Rate) => (r === null ? "—" : `${Math.round(r * 100)}%`);
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
const when = (sec: number | null | undefined) => (sec ? utc8(sec * 1000, false) : "");
const ago = (sec: number | null | undefined) => (sec ? timeAgo(new Date(sec * 1000).toISOString()) : "");
function span(sec: number | null): string {
  if (sec === null) return "—";
  if (sec < 90) return `${Math.round(sec)} s`;
  if (sec < 5400) return `${Math.round(sec / 60)} min`;
  return `${(sec / 3600).toFixed(1)} h`;
}
function metricText(s: Suggestion): string {
  const v = s.metric.value;
  return `${s.metric.label}: ${v <= 1 && s.metric.label.includes("rate") ? pct(v) : v} (of ${s.metric.sample})`;
}
const SNIPPET_LABEL: Record<Snippet["kind"], string> = { feedback: "Revision request", error: "Error", manager: "Manager reply rejected or failed" };
const statusChip = (status: string) => <span className="fi-chip" data-status={status}>{STATUS_LABEL[status as MissionStatus] ?? status}</span>;

export function ForceInsights({ base, openMission, active = true }: { base: string; openMission: (id: string) => void; active?: boolean }) {
  const [data, setData] = useState<Insights | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState<{ mission: string; body: string; enabled: boolean } | null>(null);
  const [editing, setEditing] = useState<{ id: string; body: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const seq = useRef(0);
  const pending = useRef<{ body: string; id: string } | null>(null);
  const draftRef = useRef<HTMLTextAreaElement | null>(null);

  const load = useCallback(async () => {
    const mine = ++seq.current;
    setLoading(true);
    try {
      const r = await api<Insights>("GET", `${base}/insights`, undefined, { headers: studioHeaders() });
      if (mine === seq.current) { setData(r); setLoadError(null); }
    } catch (e) {
      if (mine === seq.current) setLoadError(errText(e));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [base]);
  useEffect(() => { setData(null); setDraft(null); setEditing(null); setOpen(null); }, [base]);
  useEffect(() => { if (active) void load(); }, [active, load]);

  const change = async (body: LessonChange): Promise<boolean> => {
    const key = JSON.stringify(body);
    if (pending.current?.body !== key) pending.current = { body: key, id: requestId("force-lesson") };  // a retry keeps its id
    const id = pending.current.id;
    setSaving(true);
    setError(null);
    try {
      const r = await api<{ lessons: Lesson[] }>("POST", `${base}/insights`, { ...body, requestId: id }, { headers: studioHeaders() });
      if (pending.current?.id === id) pending.current = null;
      seq.current++;  // drop an older read still in flight
      setData((d) => (d ? { ...d, lessons: r.lessons } : d));
      void load();
      return true;
    } catch (e) {
      setError(errText(e));
      return false;
    } finally {
      setSaving(false);
    }
  };

  /** Unsaved text is kept unless the owner agrees to replace it. */
  const keepUnsaved = async (what: string) => !(await confirmAction({ title: "Discard unsaved text?", message: `Your unsaved ${what} will be lost.`, confirmLabel: "Discard", danger: true }));
  const draftDirty = () => !!draft && draft.body.trim() !== "";
  const editDirty = () => !!editing && editing.body.trim() !== (data?.lessons.find((l) => l.id === editing.id)?.body ?? "");
  const startDraft = async (mission: string, body = "") => {
    const same = draft?.mission === mission;
    if (draft && draftDirty() && (!same || (body && body !== draft.body)) && (await keepUnsaved("lesson draft"))) return;
    setDraft({ mission, body: same && !body ? draft.body : body, enabled: same ? draft.enabled : false });
    setOpen(mission);
    window.setTimeout(() => draftRef.current?.focus(), 0);
  };
  const startEdit = async (l: Lesson) => {
    if (editing && editing.id !== l.id && editDirty() && (await keepUnsaved("lesson edit"))) return;
    setEditing({ id: l.id, body: l.body });
  };
  const toggleMission = (id: string) => setOpen(open === id ? null : id);  // the draft stays in state while folded
  const remove = async (l: Lesson) => {
    if (await confirmAction({ title: "Remove lesson", message: `Remove this lesson? ${l.enabled ? "Later launches will no longer include it." : ""}`, confirmLabel: "Remove", danger: true }))
      await change({ action: "remove", lesson: l.id });
  };

  if (!data) {
    return <div className="fi fi-empty" data-testid="as-fi-loading">
      {loadError ? <>
        <strong>Insights could not be read</strong>
        <span className="muted" role="alert" data-testid="as-fi-load-error">{loadError}</span>
        <button className="btn primary" onClick={() => void load()} data-testid="as-fi-load-retry">Try again</button>
      </> : <span role="status">Reading mission history…</span>}
    </div>;
  }
  const { scope, totals, limits } = data;
  const enabled = data.lessons.filter((l) => l.enabled).length;
  const full = enabled >= limits.enabled;
  const enabledChars = data.lessons.filter((l) => l.enabled).reduce((n, l) => n + l.body.length, 0);
  const missionLink = (id: string, label: string) => <button type="button" className="link-btn fi-link" onClick={() => openMission(id)} data-testid="as-fi-open-mission" data-mission={id}>{label}</button>;

  return (
    <div className="fi" data-testid="as-fi" data-busy={saving || loading ? "true" : "false"}>
      <header className="fi-head">
        <div>
          <h3>Mission history</h3>
          <p className="small muted" data-testid="as-fi-scope">
            {scope.missions === 0 ? "No missions yet. Insights appear after the first mission of this project."
              : <>Based on {scope.analyzed === scope.missions ? `all ${plural(scope.missions, "mission")}` : `the latest ${scope.analyzed} of ${plural(scope.missions, "mission")}`}
                {scope.since ? `, ${when(scope.since)} to ${when(scope.until)}` : ""}.
                {scope.unreadable > 0 && ` ${plural(scope.unreadable, "mission")} could not be read and ${scope.unreadable === 1 ? "is" : "are"} left out.`}</>}
          </p>
        </div>
        <span className="spacer" />
        <span className="small muted">Read {when(data.generated)}</span>
        <button className="btn small" onClick={() => void load()} disabled={loading} data-testid="as-fi-refresh">{loading ? "Refreshing…" : "Refresh"}</button>
      </header>
      {loadError && <div className="banner warn small" role="alert">Refresh failed: {loadError}</div>}
      {error && <div className="banner warn small fi-error" role="alert" data-testid="as-fi-error">
        <span>{error}</span><span className="spacer" />
        <button className="btn small" aria-label="Dismiss" onClick={() => setError(null)}>Dismiss</button>
      </div>}

      {scope.analyzed > 0 && <section aria-labelledby="fi-totals-h" className="fi-section">
        <h4 id="fi-totals-h" className="fi-sr">Totals</h4>
        <dl className="fi-cards" data-testid="as-fi-totals">
          <div><dt>Missions</dt><dd>{scope.analyzed}</dd>
            <dd className="fi-chips">{STATUS_ORDER.filter((s) => data.statuses[s]).map((s) => <span key={s} className="fi-chip" data-status={s}>{data.statuses[s]} {STATUS_LABEL[s].toLowerCase()}</span>)}</dd></div>
          <div><dt>Tasks</dt><dd>{totals.tasks}</dd><dd className="small muted">{totals.accepted} accepted · {totals.failedTasks} failed</dd></div>
          <div><dt>Work attempts</dt><dd>{totals.attempts}</dd><dd className="small muted">{totals.completedAttempts} completed · {totals.failedAttempts} failed · {totals.cancelledAttempts} cancelled</dd></div>
          <div><dt>Revision requests</dt><dd>{totals.revisions}</dd><dd className="small muted">feedback on submitted work</dd></div>
          <div><dt>Manager turns</dt><dd>{totals.managerTurns}</dd><dd className="small muted">{totals.managerFailures} failed</dd></div>
        </dl>
      </section>}

      <section aria-labelledby="fi-sugg-h" className="fi-section" data-testid="as-fi-suggestions">
        <h4 id="fi-sugg-h">Suggestions</h4>
        {data.suggestions.length === 0 ? <p className="small muted">
          Nothing stands out yet. A suggestion needs enough history: {limits.minAttempts} finished attempts of a template, {limits.minReviews} completed submissions or manager turns, or {limits.minMissions} finished missions of a force.
        </p> : <ul className="fi-suggestions">
          {data.suggestions.map((s) => <li key={s.id} className="fi-suggestion" data-severity={s.severity} data-testid="as-fi-suggestion" data-id={s.id}>
            <div className="fi-sugg-head">
              <span className="fi-sev">{s.severity === "warning" ? "Needs a look" : "Idea"}</span>
              <strong>{s.title}</strong>
              <span className="small muted">{s.target.kind} · {metricText(s)}</span>
            </div>
            <p className="small">{s.detail}</p>
            {s.evidence.length > 0 && <details className="fi-evidence">
              <summary className="small">Evidence ({s.evidence.length})</summary>
              <ul>{s.evidence.map((e, i) => <li key={i} className="small">
                {missionLink(e.mission, e.objective || "Open mission")}
                {e.task && <span className="muted"> · task {e.taskTitle || e.task}</span>}
                {e.text && <q className="fi-quote">{e.text}</q>}
              </li>)}</ul>
            </details>}
          </li>)}
        </ul>}
      </section>

      {data.forces.length > 0 && <section aria-labelledby="fi-forces-h" className="fi-section">
        <h4 id="fi-forces-h">Forces</h4>
        <div className="fi-table-wrap" tabIndex={0} role="region" aria-labelledby="fi-forces-h">
          <table className="fi-table" data-testid="as-fi-forces">
            <thead><tr>
              <th scope="col">Force</th><th scope="col">Missions</th><th scope="col">Completed</th><th scope="col">Failed</th>
              <th scope="col" title="Failed of finished missions">Mission failure</th><th scope="col">Tasks</th><th scope="col" title="Accepted of all tasks">Accepted</th>
              <th scope="col" title="Tasks that failed after every allowed attempt">Out of attempts</th><th scope="col" title="Median from launch to the end of completed missions">Median time</th>
            </tr></thead>
            <tbody>{data.forces.map((f) => <tr key={f.id}>
              <th scope="row">{f.lastMission ? missionLink(f.lastMission, f.name) : f.name}{f.active > 0 && <span className="small muted"> · {f.active} active</span>}</th>
              <td>{f.missions}</td><td>{f.completed}</td><td>{f.failed}</td><td>{pct(f.failureRate)}</td><td>{f.tasks}</td>
              <td>{pct(f.acceptRate)}</td><td>{f.exhausted}</td><td title={f.timed ? `${plural(f.timed, "completed mission")}` : "No completed mission"}>{span(f.medianSeconds)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </section>}

      {data.templates.length > 0 && <section aria-labelledby="fi-tpl-h" className="fi-section">
        <h4 id="fi-tpl-h">Templates</h4>
        <p className="small muted">Grouped by template id as pinned at each launch; the name is the latest one used. A rate shows “—” until there is something to divide by.</p>
        <div className="fi-table-wrap" tabIndex={0} role="region" aria-labelledby="fi-tpl-h">
          <table className="fi-table" data-testid="as-fi-templates">
            <thead><tr>
              <th scope="col">Template</th><th scope="col">Role</th><th scope="col">Missions</th><th scope="col">Attempts</th>
              <th scope="col" title="Failed of completed and failed attempts">Failure</th><th scope="col" title="Submissions the reviewer sent back for revision">Revised</th>
              <th scope="col" title="Accepted tasks that needed only one attempt">First pass</th><th scope="col" title="Median duration of completed attempts">Median time</th>
              <th scope="col">Manager turns</th>
            </tr></thead>
            <tbody>{data.templates.map((t) => <tr key={t.id} data-testid="as-fi-template" data-id={t.id}>
              <th scope="row">{t.name}{t.open > 0 && <span className="small muted"> · {t.open} running</span>}</th>
              <td className="fi-text">{t.roleNames.length ? t.roleNames.join(", ") : <span className="muted">—</span>}</td><td>{t.missions}</td>
              <td title={`${t.completed} completed · ${t.failed} failed · ${t.cancelled} cancelled`}>{t.attempts}</td>
              <td title={`${t.failed} of ${t.completed + t.failed}`}>{pct(t.failureRate)}</td>
              <td title={`${t.revisions} of ${t.completed}`}>{pct(t.revisionRate)}</td>
              <td title={`${t.firstPass} of ${t.accepted} accepted`}>{pct(t.firstPassRate)}</td>
              <td title={t.timed ? plural(t.timed, "timed attempt") : "No completed attempt with both times"}>{span(t.medianSeconds)}</td>
              <td>{t.managerTurns ? `${t.managerTurns}${t.managerFailures ? ` (${t.managerFailures} failed)` : ""}` : "—"}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </section>}

      {data.roles.length > 0 && <section aria-labelledby="fi-roles-h" className="fi-section">
        <h4 id="fi-roles-h">Roles</h4>
        <div className="fi-table-wrap" tabIndex={0} role="region" aria-labelledby="fi-roles-h">
          <table className="fi-table" data-testid="as-fi-roles">
            <thead><tr><th scope="col">Role</th><th scope="col">Templates</th><th scope="col">Attempts</th><th scope="col">Failure</th><th scope="col">Revised</th></tr></thead>
            <tbody>{data.roles.map((r) => <tr key={r.role}>
              <th scope="row">{r.name}</th><td>{r.templates.length}</td><td>{r.attempts}</td>
              <td title={`${r.failed} of ${r.completed + r.failed}`}>{pct(r.failureRate)}</td><td title={`${r.revisions} of ${r.completed}`}>{pct(r.revisionRate)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </section>}

      <section aria-labelledby="fi-lessons-h" className="fi-section" data-testid="as-fi-lessons">
        <div className="fi-row">
          <h4 id="fi-lessons-h">Lessons for future launches</h4>
          <span className="spacer" />
          <span className="small muted" data-testid="as-fi-enabled-count">{enabled} of {limits.enabled} included · {enabledChars.toLocaleString()} of {limits.contextChars.toLocaleString()} characters</span>
        </div>
        <p className="small muted">
          A lesson is text you write. Only lessons you include are added to the notes of each new mission, which the manager and workers read. Mission output is never added on its own.
        </p>
        {data.lessons.length === 0 ? <p className="small muted">No lessons yet. Write one from a mission in the history below.</p>
          : <ul className="fi-lessons">{data.lessons.map((l) => <li key={l.id} className="fi-lesson" data-enabled={l.enabled ? "true" : "false"} data-testid="as-fi-lesson" data-id={l.id}>
            <label className="fi-include">
              <input type="checkbox" checked={l.enabled} disabled={saving || (!l.enabled && full)}
                onChange={(e) => void change({ action: "edit", lesson: l.id, enabled: e.target.checked })} data-testid="as-fi-lesson-enabled" />
              <span className="small">Include in launches</span>
            </label>
            {editing?.id === l.id ? <div className="fi-edit">
              <label className="fi-sr" htmlFor={`fi-edit-${l.id}`}>Lesson text</label>
              <textarea id={`fi-edit-${l.id}`} rows={3} maxLength={limits.body} value={editing.body} readOnly={saving} aria-busy={saving} onChange={(e) => setEditing({ id: l.id, body: e.target.value })} data-testid="as-fi-lesson-text" />
              <div className="fi-row">
                <span className="small muted">{editing.body.trim().length} / {limits.body}</span><span className="spacer" />
                <button className="btn small" disabled={saving} onClick={() => setEditing(null)}>Cancel</button>
                <button className="btn small primary" disabled={saving || !editing.body.trim()} data-testid="as-fi-lesson-save"
                  onClick={async () => { if (await change({ action: "edit", lesson: l.id, body: editing.body })) setEditing(null); }}>Save</button>
              </div>
            </div> : <p className="fi-lesson-body">{l.body}</p>}
            <div className="fi-row small muted">
              <span>Added {ago(l.created)}{l.mission && <> from {missionLink(l.mission, l.missionObjective || "a mission")}</>}</span>
              <span className="spacer" />
              {editing?.id !== l.id && <button className="btn small" disabled={saving} onClick={() => void startEdit(l)} data-testid="as-fi-lesson-edit">Edit</button>}
              <button className="btn small danger" disabled={saving} onClick={() => void remove(l)} data-testid="as-fi-lesson-remove">Remove</button>
            </div>
          </li>)}</ul>}
        {full && <p className="small muted" role="note">The limit of included lessons is reached. Switch one off to include another.</p>}
      </section>

      {data.history.length > 0 && <section aria-labelledby="fi-hist-h" className="fi-section" data-testid="as-fi-history">
        <h4 id="fi-hist-h">Learn from a mission</h4>
        <p className="small muted">The latest {plural(data.history.length, "mission")}. Open one to see its review feedback, errors and result, then write what later missions should know.</p>
        <ul className="fi-history">{data.history.map((h) => {
          const shown = open === h.id;
          return <li key={h.id} className="fi-mission" data-testid="as-fi-mission" data-id={h.id}>
            <div className="fi-row">
              <button type="button" className="fi-toggle" aria-expanded={shown} aria-controls={`fi-m-${h.id}`} onClick={() => toggleMission(h.id)} data-testid="as-fi-mission-toggle">
                <span aria-hidden="true" className="fi-caret">{shown ? "▾" : "▸"}</span>
                <span className="fi-objective">{h.objective || "(no objective)"}</span>
              </button>
              {statusChip(h.status)}
            </div>
            <div className="small muted fi-meta">
              {h.forceName && <span>{h.forceName}</span>}
              <span>{ago(h.updated)}</span>
              <span>{plural(h.tasks, "task")} · {h.accepted} accepted · {h.failedTasks} failed</span>
              {h.lessons > 0 && <span>{plural(h.lessons, "lesson")}</span>}
              {draft?.mission === h.id && !shown && <span className="fi-unsaved">Unsaved lesson draft</span>}
            </div>
            {shown && <div id={`fi-m-${h.id}`} className="fi-mission-body">
              {h.snippets.length === 0 && !h.result && <p className="small muted">This mission has no feedback, errors or result to draw from.</p>}
              {h.snippets.length > 0 && <ul className="fi-snippets">{h.snippets.map((s, i) => <li key={i} className="small" data-kind={s.kind}>
                <span className="fi-kind">{SNIPPET_LABEL[s.kind] ?? s.kind}{s.task ? ` · ${s.task}` : ""}</span>
                <q className="fi-quote">{s.text}</q>
                <button className="btn small" disabled={saving} onClick={() => void startDraft(h.id, s.text)} data-testid="as-fi-use">Start from this</button>
              </li>)}</ul>}
              {h.result && <div className="fi-result small"><span className="fi-kind">Result (excerpt)</span><p>{h.result}</p></div>}
              <div className="fi-row">
                {missionLink(h.id, "Open on the board")}
                <span className="spacer" />
                {draft?.mission !== h.id && <button className="btn small" disabled={saving} onClick={() => void startDraft(h.id)} data-testid="as-fi-write">Write a lesson</button>}
              </div>
              {draft?.mission === h.id && <form className="fi-draft" onSubmit={async (e) => {
                e.preventDefault();
                if (await change({ action: "add", mission: h.id, body: draft.body, enabled: draft.enabled })) setDraft(null);
              }}>
                <label htmlFor={`fi-draft-${h.id}`} className="small"><strong>Lesson</strong> — a short, general instruction, not a copy of the output</label>
                <textarea id={`fi-draft-${h.id}`} ref={draftRef} rows={3} maxLength={limits.body} value={draft.body} readOnly={saving} aria-busy={saving}
                  placeholder="e.g. Run the test suite before submitting and list the commands you ran."
                  onChange={(e) => setDraft({ ...draft, body: e.target.value })} data-testid="as-fi-draft" />
                <div className="fi-row">
                  <label className="fi-include small">
                    <input type="checkbox" checked={draft.enabled} disabled={saving || (full && !draft.enabled)} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} data-testid="as-fi-draft-enabled" />
                    Include in launches
                  </label>
                  <span className="small muted">{draft.body.trim().length} / {limits.body}</span>
                  <span className="spacer" />
                  <button type="button" className="btn small" disabled={saving} onClick={async () => { if (!draftDirty() || !(await keepUnsaved("lesson draft"))) setDraft(null); }}>Discard</button>
                  <button type="submit" className="btn small primary" disabled={saving || !draft.body.trim() || data.lessons.length >= limits.lessons} data-testid="as-fi-draft-save">Save lesson</button>
                </div>
                {data.lessons.length >= limits.lessons && <p className="small muted" role="note">This project keeps at most {limits.lessons} lessons. Remove one first.</p>}
              </form>}
            </div>}
          </li>;
        })}</ul>
      </section>}
    </div>
  );
}
