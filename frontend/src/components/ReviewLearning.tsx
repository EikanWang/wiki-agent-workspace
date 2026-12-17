import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, DevWorkspace, del, get, patch, post, put } from "../api";
import ModelChoice, { ModelChoiceValue } from "./ModelChoice";
import { confirmAction } from "./Confirm";
import { writeClipboard } from "../clipboard";
import { renderGithubMarkdown } from "../markdown";
import { AgentConfig, AgentPicker, AgentReceipt } from "./AgentPreferences";

/**
 * Review learning: what you do with the agent's review suggestions (apply, edit, discard with a reason) and the
 * points it missed become lessons — proposed for you to accept — that go into its next PR reviews.
 */

export interface Lesson {
  id: string; scope: string; paths: string[]; text: string; status: "proposed" | "active" | "off" | "rejected"; source: "distilled" | "taught" | "manual";
  rationale: string; evidence_cases: number; replaces: string | null; replaces_text: string | null; used: number; confirmed: number; contradicted: number;
  flagged: string | null; created_at: string | null; updated_at: string | null;
  /** How the lesson is best enforced (the distiller suggests it, you decide); lessons from before it have none: a prompt. */
  kind?: LessonKind;
  /** A newer kind the distiller suggests for a lesson whose kind is settled (null: none waits for you). */
  suggested_kind?: LessonKind | null;
  /** You decided the kind (accepting a lesson decides it); false: still the distiller's suggestion. */
  kind_reviewed?: boolean;
  /** What you recorded about its enforcement outside the app (the app runs no linter, test or CI itself). */
  enforcement?: Enforcement;
  /** The model's read-only enforcement draft (markdown), and the log of how you verified the check (`evidence`). */
  draft?: string; evidence?: string; false_positives?: number;
  /** What you saw of it: a change made on an older view is refused (409). */
  revision?: string;
}
export type LessonKind = "prompt" | "lint" | "test" | "ci";
export type Enforcement = "prompt" | "candidate" | "generated" | "warning" | "blocking";
export const KINDS: [LessonKind, string, string][] = [
  ["prompt", "Contextual", "a review prompt: needs judgement, stays in the agent's reviews"],
  ["lint", "Deterministic", "a lint rule: a pattern a linter can find"],
  ["test", "Behavioural", "a test: behaviour a test can check"],
  ["ci", "Structural", "a CI check: repository structure a CI job can verify"],
];
const kindOf = (l: Lesson): LessonKind => (l.kind && KINDS.some(([k]) => k === l.kind) ? l.kind : "prompt");
const enforcementOf = (l: Lesson): Enforcement => {
  const e = l.enforcement ?? "prompt";
  return kindOf(l) !== "prompt" && e === "prompt" ? "candidate" : e;
};
const caseCount = (l: Lesson) => l.evidence_cases ?? 0;
const proofOf = (l: Lesson) => (typeof l.evidence === "string" ? l.evidence : "");
const isEnforced = (l: Lesson) => l.enforcement === "warning" || l.enforcement === "blocking";
const kindName = (k: LessonKind) => { const x = KINDS.find(([id]) => id === k)!; return `${x[1]} — ${x[2].split(":")[0]}`; };
interface Case {
  id: string; repo: string; number: number; path: string; line: number | null; source: string; outcome: string; agent_body: string | null;
  final_body: string | null; reason_label: string | null; author: string | null; created_at: string | null;
}
interface Model { mode: "agent" | "api"; provider: string | null; model: string | null; variant: string | null }
interface Settings { enabled: boolean; auto: boolean; reviewers: boolean; model: Model; max_lessons: number; max_chars: number; examples: number; min_cases: number }
interface RepoStats { suggested: number; applied: number; edited: number; discarded: number; missed: number; taught: number }
/** What a learning turn ran with: an agent configuration, or the Repo Insights endpoint ({endpoint: "insights"}). */
type LearnedWith = AgentConfig & { endpoint?: string };

function LearnedBy({ config }: { config: LearnedWith }) {
  if (config.endpoint) return <span className="agp-receipt" data-testid="learning-endpoint-receipt">the Repo Insights model endpoint</span>;
  return <AgentReceipt config={config} />;
}

interface Overview {
  settings: Settings; state: { running: boolean; error: string | null; last_run: string | null; last: Record<string, number> | null; agent_config?: LearnedWith | null };
  pending_cases: number; lessons: Lesson[]; proposed: number; flagged: number; stats: Record<string, RepoStats>; reasons: Record<string, string>;
}

/** Why a suggestion is discarded: one click after Discard. */
export const DISCARD_REASONS: [string, string][] = [["wrong", "Wrong"], ["nitpick", "Nitpick"], ["minor", "Not important"], ["discussed", "Already discussed"], ["scope", "Out of scope"], ["other", "Other"]];

// the ⚙ badge: proposed lessons (and flagged ones) wait for you. Whenever the summary says a distill is running —
// started here by a publish, or already going when the page loaded — it is asked again every few seconds until the
// run ends, so its lessons show up on their own. Bounded: one window of POLL_MAX per run seen.
type Summary = { proposed: number; flagged: number; running?: boolean };
let summary: Summary = { proposed: 0, flagged: 0 };
const listeners = new Set<(s: Summary) => void>();
let poll: number | undefined;
const POLL_MS = 2500;
const POLL_MAX = 10 * 60_000; // a distill (one agent turn per repository) is given up on after this
let pollUntil = 0;
let wasRunning = false;
/** `follow`: a publish just started a distill in the background (it may not be running yet at the first answer). */
export async function refreshLearningSummary(follow = false): Promise<void> {
  if (follow) pollUntil = Date.now() + POLL_MAX;
  try {
    summary = await get<Summary>("/review-learning/summary");
    listeners.forEach((f) => f(summary));
  } catch {
    /* not the GitHub owner, or offline */
  }
  const running = !!summary.running;
  if (running && !wasRunning && !follow && pollUntil < Date.now()) pollUntil = Date.now() + POLL_MAX; // a run this page did not start
  wasRunning = running;
  window.clearTimeout(poll);
  poll = undefined;
  if ((running || follow) && Date.now() < pollUntil) poll = window.setTimeout(() => void refreshLearningSummary(), POLL_MS);
}
export function useLearningSummary(active: boolean) {
  const [s, setS] = useState(summary);
  useEffect(() => {
    listeners.add(setS);
    if (active) void refreshLearningSummary();
    return () => { listeners.delete(setS); };
  }, [active]);
  return s;
}

const pct = (n: number, d: number) => (d ? `${Math.round((100 * n) / d)}%` : "–");
const scopeLabel = (s: string) => (s === "*" ? "every repository" : s);
const toChoice = (m: Model): ModelChoiceValue | null => (m.provider || m.model || m.variant ? { provider: m.provider ?? undefined, model: m.model ?? undefined, variant: m.variant ?? undefined } : null);

export function LearningSettings() {
  const [o, setO] = useState<Overview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState<Lesson["status"] | null>(null);
  const [adding, setAdding] = useState<{ text: string; scope: string } | null>(null);
  // the latest load wins: an older answer arriving after a newer one (a poll while a change reloaded) would show an
  // outdated lesson, whose revision the next step would then be refused for
  const loads = useRef(0);
  const [agent, setAgent] = useState<AgentConfig>({});
  const load = useCallback(async () => {
    const n = ++loads.current;
    try {
      const x = await get<Overview>("/review-learning");
      if (n !== loads.current) return;
      setO(x);
      setFilter((f) => f ?? (x.proposed ? "proposed" : "active"));
      void refreshLearningSummary();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!o?.state.running) return;
    const t = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(t);
  }, [o?.state.running, load]);
  const run = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setErr((e as ApiError).message);
      if ((e as ApiError).status === 409) await load(); // changed meanwhile: show what it is now
    }
  };
  if (!o) return <div className="muted small">{err ?? "Loading…"}</div>;
  const s = o.settings;
  const save = (p: Partial<Settings>) => {
    setO((x) => (x ? { ...x, settings: { ...x.settings, ...p } } : x)); // at once; the answer confirms it
    return run(() => put("/review-learning/settings", p));
  };
  const count = (st: Lesson["status"]) => o.lessons.filter((l) => l.status === st).length;
  const shown = o.lessons.filter((l) => l.status === filter);
  return (
    <div className="learning" data-testid="learning-settings">
      <div className="muted small">
        What you do with the agent's review suggestions — apply, edit, discard (with a reason) — and the points it missed become
        lessons. You accept them here; active ones go into its next agent reviews, with examples and its track record.
      </div>
      {err && <div className="error-text small" role="alert">{err}</div>}
      <label className="small"><input type="checkbox" checked={s.enabled} onChange={(e) => void save({ enabled: e.target.checked })} data-testid="learning-enabled" /> Use what it learned in agent reviews</label>
      <label className="small"><input type="checkbox" checked={s.auto} onChange={(e) => void save({ auto: e.target.checked })} data-testid="learning-auto" /> Learn after each published review</label>
      <label className="small"><input type="checkbox" checked={s.reviewers} onChange={(e) => void save({ reviewers: e.target.checked })} data-testid="learning-reviewers" /> Learn from other reviewers' comments where it said nothing</label>
      <div className="row small learning-model">
        Learns with
        <select value={s.model.mode} onChange={(e) => void save({ model: { ...s.model, mode: e.target.value as Model["mode"] } })} data-testid="learning-model-mode">
          <option value="agent">the app's agent</option>
          <option value="api">the Repo Insights model endpoint</option>
        </select>
        {s.model.mode === "agent" && <ModelChoice value={toChoice(s.model)} onChange={(v) => void save({ model: { mode: "agent", provider: v?.provider ?? null, model: v?.model ?? null, variant: v?.variant ?? null } })} provider={s.model.provider} />}
      </div>
      {s.model.mode === "api" && <div className="muted small">Set in Repo Insights ⚙. Your review comments and the agent's suggestions are sent to that endpoint.</div>}
      <div className="row small">
        <button className="btn small" disabled={o.state.running || !o.pending_cases} onClick={() => void run(async () => { await post("/review-learning/distill", { agent_config: agent }); setAgent({}); })} data-testid="learning-distill"
          title="Read what happened since the last time and propose lessons">{o.state.running ? "Learning…" : "Learn now"}</button>
        <span className="muted" data-testid="learning-state">
          {o.pending_cases} new case(s){o.state.last_run ? ` · last ${new Date(o.state.last_run).toLocaleString()}` : ""}
          {o.state.last ? ` (${o.state.last.added ?? 0} new, ${o.state.last.revised ?? 0} revised)` : ""}
          {o.state.agent_config && <> · <LearnedBy config={o.state.agent_config} /></>}
        </span>
      </div>
      <details className="small" data-testid="learning-agent">
        <summary>Agent for “Learn now”</summary>
        <AgentPicker feature="learning" value={agent} onChange={setAgent} disabled={o.state.running} />
      </details>
      {o.state.error && <div className="warn small" data-testid="learning-error">Last run failed: {o.state.error}</div>}
      {Object.entries(o.stats).map(([repo, x]) => (
        <div key={repo} className="small learning-stat" data-testid="learning-stats" data-repo={repo}>
          <b>{repo}</b> <span className="muted">(90 days)</span>: {x.suggested} suggested · applied {pct(x.applied, x.suggested)} · edited {pct(x.edited, x.suggested)} · discarded {pct(x.discarded, x.suggested)} · {x.missed} missed
        </div>
      ))}
      <span className="mode-switch learning-filter" role="tablist">
        {(["proposed", "active", "off", "rejected"] as const).map((st) => (
          <button key={st} role="tab" aria-selected={filter === st} className={filter === st ? "active" : ""} onClick={() => setFilter(st)} data-testid={`learning-filter-${st}`}>
            {st === "proposed" ? "Proposed" : st === "active" ? "Active" : st === "off" ? "Off" : "Rejected"} ({count(st)})
          </button>
        ))}
      </span>
      {shown.length === 0 && <div className="muted small">{filter === "proposed" ? "Nothing to decide. Lessons are proposed after you publish reviews with agent suggestions." : "None."}</div>}
      {shown.map((l) => <LessonItem key={l.id} lesson={l} run={run} />)}
      {adding === null ? (
        <button className="link-btn small" onClick={() => setAdding({ text: "", scope: "*" })} data-testid="learning-add">+ Add a lesson</button>
      ) : (
        <div className="learning-add">
          <textarea rows={2} autoFocus value={adding.text} onChange={(e) => setAdding({ ...adding, text: e.target.value })} placeholder="e.g. Ask for an XPU test when a kernel changes." data-testid="learning-add-text" />
          <div className="row small">
            for <input value={adding.scope} onChange={(e) => setAdding({ ...adding, scope: e.target.value })} placeholder="owner/repo or *" title="owner/repo, or * for every repository" data-testid="learning-add-scope" />
            <button className="btn small primary" disabled={!adding.text.trim()} onClick={() => void run(async () => { await post("/review-learning/lessons", { text: adding.text, scope: adding.scope || "*" }); setAdding(null); setFilter("active"); })} data-testid="learning-add-save">Add</button>
            <button className="btn small" onClick={() => setAdding(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}

function LessonItem({ lesson: l, run }: { lesson: Lesson; run: (fn: () => Promise<unknown>) => Promise<void> }) {
  const [edit, setEdit] = useState<string | null>(null);
  const [cases, setCases] = useState<Case[] | null>(null);
  const set = (b: Record<string, unknown>) => run(() => patch(`/review-learning/lessons/${l.id}`, { ...b, revision: l.revision }));
  const frozen = isEnforced(l) ? "A check you verified enforces this lesson: reset its enforcement first" : undefined;
  const kind = kindOf(l);
  const enf = enforcementOf(l);
  const evidence = async () => {
    if (cases) return setCases(null);
    try {
      setCases((await get<{ cases: Case[] }>(`/review-learning/lessons/${l.id}/evidence`)).cases);
    } catch {
      setCases([]);
    }
  };
  return (
    <div className={`learning-lesson ${l.status}`} data-testid="learning-lesson" data-status={l.status} data-kind={kind} data-enforcement={enf}>
      {edit === null ? <div className="learning-text" data-testid="learning-lesson-text">{l.text}</div> : (
        <textarea rows={3} autoFocus value={edit} onChange={(e) => setEdit(e.target.value)} data-testid="learning-edit-text" />
      )}
      {l.replaces_text && <div className="muted small">Revises: “{l.replaces_text}”</div>}
      {l.flagged && l.status === "active" && <div className="warn small" data-testid="learning-flagged">Recent reviews disagree: {l.flagged}</div>}
      <div className="muted small">
        <span className="chip">{scopeLabel(l.scope)}</span>{l.paths.length ? ` ${l.paths.join(", ")}` : ""} · {l.source === "distilled" ? "learned" : l.source === "taught" ? "taught" : "yours"}
        {l.used ? ` · used ${l.used}×` : ""}{l.confirmed ? ` · confirmed ${l.confirmed}` : ""}{l.contradicted ? ` · contradicted ${l.contradicted}` : ""}
      </div>
      {l.rationale && <div className="muted small">Why: {l.rationale}</div>}
      <LessonKindRow lesson={l} set={set} />
      <div className="row small learning-actions">
        {edit !== null ? (
          <>
            <button className="btn small primary" disabled={!edit.trim()} onClick={() => void set({ text: edit }).then(() => setEdit(null))} data-testid="learning-edit-save">Save</button>
            <button className="btn small" onClick={() => setEdit(null)}>Cancel</button>
          </>
        ) : (
          <>
            {l.status === "proposed" && <button className="btn small primary" onClick={() => void set({ status: "active" })} data-testid="learning-accept">{l.replaces ? "Accept revision" : "Accept"}</button>}
            {l.status === "proposed" && <button className="btn small" onClick={() => void set({ status: "rejected" })} data-testid="learning-reject">Reject</button>}
            {l.status === "active" && l.flagged && <button className="btn small" onClick={() => void set({ clear_flag: true })} data-testid="learning-keep">Keep it</button>}
            {l.status === "active" && <button className="btn small" disabled={!!frozen} title={frozen} onClick={() => void set({ status: "off" })} data-testid="learning-off">Turn off</button>}
            {l.status === "off" && <button className="btn small" onClick={() => void set({ status: "active" })} data-testid="learning-on">Turn on</button>}
            {l.status === "rejected" && <button className="btn small" onClick={() => void set({ status: "proposed" })}>Reconsider</button>}
            <button className="link-btn small" disabled={!!frozen} title={frozen} onClick={() => setEdit(l.text)} data-testid="learning-edit">Edit</button>
            {caseCount(l) > 0 && <button className="link-btn small" onClick={() => void evidence()} data-testid="learning-evidence">{cases ? "Hide" : "Evidence"} ({caseCount(l)})</button>}
            {l.status !== "proposed" && <button className="link-btn small danger" disabled={!!frozen} title={frozen} onClick={() => void run(() => del(`/review-learning/lessons/${l.id}`))} data-testid="learning-delete">Delete</button>}
          </>
        )}
      </div>
      {(l.status === "active" && kind !== "prompt") || enf === "warning" || enf === "blocking" ? <EnforcementBox lesson={l} run={run} set={set} /> : null}
      {cases && (
        <div className="learning-cases" data-testid="learning-cases">
          {cases.length === 0 && <div className="muted small">The cases are gone.</div>}
          {cases.map((c) => (
            <div key={c.id} className="small learning-case">
              <span className={`chip outcome ${c.outcome}`}>{c.outcome}{c.reason_label ? `: ${c.reason_label}` : ""}</span>{" "}
              <span className="muted">{c.repo}#{c.number} {c.path}{c.line ? `:${c.line}` : ""}{c.author ? ` · ${c.author}` : ""}</span>
              {c.agent_body && <div>Agent: {c.agent_body.slice(0, 240)}</div>}
              {c.final_body && <div>{c.outcome === "missed" || c.outcome === "taught" ? "Comment" : "Published"}: {c.final_body.slice(0, 240)}</div>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** How the lesson is enforced: the distiller's suggestion for a proposed one; you decide (and may change it later). */
function LessonKindRow({ lesson: l, set }: { lesson: Lesson; set: (b: Record<string, unknown>) => Promise<void> }) {
  const kind = kindOf(l);
  const enf = enforcementOf(l);
  const locked = enf === "warning" || enf === "blocking";
  const reviewed = l.kind_reviewed !== false;
  return (
    <div className="row small learning-kind" data-testid="learning-kind-row" data-reviewed={reviewed ? "true" : "false"}>
      <span className="muted">{reviewed ? "Enforce as:" : "Suggested enforcement:"}</span>
      <select value={kind} disabled={locked} onChange={(e) => void set({ kind: e.target.value })} data-testid="learning-kind"
        title={locked ? "Its check is recorded in the repository: reset its enforcement to change the kind" : "How this lesson is best enforced. Only a contextual lesson needs the agent's judgement; the others can become a check in the repository."}>
        {KINDS.map(([k, label, hint]) => <option key={k} value={k} title={hint}>{label} — {hint.split(":")[0]}</option>)}
      </select>
      {!reviewed && !l.suggested_kind && l.status !== "proposed" && l.status !== "rejected" && (
        <button className="link-btn small" onClick={() => void set({ kind })} data-testid="learning-kind-confirm" title="Keep this kind: your decision from now on">Confirm kind</button>
      )}
      {l.suggested_kind && l.suggested_kind !== kind && (
        <span className="learning-kind-suggestion" data-testid="learning-kind-suggestion">
          <span className="muted">Learning now suggests {kindName(l.suggested_kind)}.</span>{" "}
          <button className="link-btn small" disabled={locked} onClick={() => void set({ kind: l.suggested_kind })} data-testid="learning-kind-apply">Use it</button>{" "}
          <button className="link-btn small" onClick={() => void set({ kind })} data-testid="learning-kind-dismiss" title="Keep the current kind; the suggestion is dropped">Keep {KINDS.find(([k]) => k === kind)![1].toLowerCase()}</button>
        </span>
      )}
    </div>
  );
}

const ENFORCEMENT_TEXT: Record<Enforcement, string> = {
  prompt: "In the agent's review prompts only.",
  candidate: "Candidate: still enforced only by the agent's review prompts. Draft the check, add it to the repository as a warning, then record it here.",
  generated: "Draft ready — not in the repository yet. Still enforced only by the agent's review prompts.",
  warning: "Recorded as running as a warning (non-blocking) in the repository. It stays in the agent's review prompts until it blocks.",
  blocking: "Recorded as blocking in the repository. Left out of the agent's review prompts: the check covers it.",
};

/** The handoff to a PR Development agent: warning-first, a PR for your review, nothing merged or made blocking. */
export function enforcementTask(l: Lesson): string {
  const k = KINDS.find(([id]) => id === kindOf(l))!;
  return [
    `Add enforcement for this review lesson as ${k[2].split(":")[0]} (${k[1].toLowerCase()}).`,
    "",
    `Lesson (${l.scope === "*" ? "every repository" : l.scope}${l.paths.length ? `, files ${l.paths.join(", ")}` : ""}): ${l.text}`,
    "",
    "Rules:",
    "- Use the repository's existing linters, test framework and CI; add no new tool unless nothing fits.",
    "- Warning first: the check must report but not fail the build (non-blocking).",
    "- Include the positive and negative examples below as tests of the check, and run the validation steps.",
    "- Open a pull request for human review. Do not merge it and do not make the check blocking.",
    "",
    "Draft:",
    "",
    l.draft ?? "",
  ].join("\n");
}

function EnforcementBox({ lesson: l, run, set }: { lesson: Lesson; run: (fn: () => Promise<unknown>) => Promise<void>; set: (b: Record<string, unknown>) => Promise<void> }) {
  const enf = enforcementOf(l);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<"warning" | "blocking" | "feedback" | null>(null);
  const [proof, setProof] = useState("");
  const [fp, setFp] = useState(0);
  const [showDraft, setShowDraft] = useState(enf === "generated");
  const [copied, setCopied] = useState<string | null>(null);
  const [devs, setDevs] = useState<DevWorkspace[] | null>(null);
  const [dev, setDev] = useState("");
  const fps = l.false_positives ?? 0;
  const blockWhy = fps > 0 ? `${fps} false positive(s) are recorded: fix the check and record 0 before it blocks` : undefined;
  const [scope, setScope] = useState("");
  const proofText = proofOf(l);
  const act = (action: string, extra: Record<string, unknown> = {}) => run(async () => {
    setBusy(true);
    try {
      await post(`/review-learning/lessons/${l.id}/enforcement`, { action, revision: l.revision ?? "", ...extra });
      setForm(null);
      if (action === "generate") setShowDraft(true);
    } finally {
      setBusy(false);
    }
  });
  const open = (f: "warning" | "blocking" | "feedback") => { setForm(f); setProof(""); setFp(fps); };
  const submit = async () => {
    if (form === "feedback") {
      if (fp > 0 && enf === "blocking" && !(await confirmAction({ title: "Back to a warning?", confirmLabel: "Record and demote", danger: false,
        message: "A check with false positives must not block: the lesson goes back to a warning and into the agent's review prompts again. Make the check non-blocking in the repository too." }))) return;
      return act("feedback", { false_positives: fp, ...(proof.trim() ? { evidence: proof.trim() } : {}) });
    }
    return act(form!, { evidence: proof.trim() });
  };
  const repoScoped = l.scope !== "*";
  const copy = async () => setCopied((await writeClipboard(enforcementTask(l))) ? "Copied" : "Copy failed: select the draft and copy it");
  const pickDev = async () => {
    try {
      const list = (await get<{ workspaces: DevWorkspace[] }>("/dev/workspaces")).workspaces;
      setDevs(list);
      setDev((list.find((w) => w.github_repo && w.github_repo.toLowerCase() === l.scope.toLowerCase()) ?? list[0])?.id ?? "");
    } catch (e) {
      setCopied((e as ApiError).message);
    }
  };
  // the workspace opens with the task in its composer (asking first if it holds unsent text); nothing is sent
  const handOff = () => window.dispatchEvent(new CustomEvent("waw:open-dev", { detail: { id: dev, task: enforcementTask(l) } }));
  // the lesson changed (another tab, or a refused step reloaded it): a form opened on the old one closes
  const seen = useRef(l.revision);
  useEffect(() => {
    if (seen.current === l.revision) return;
    seen.current = l.revision;
    setForm(null);
    setProof("");
    setFp(l.false_positives ?? 0);
  }, [l.revision, l.false_positives]);
  return (
    <div className="learning-enforcement" data-testid="learning-enforcement" data-state={enf}>
      <div className="small"><span className={`chip enforcement ${enf}`} data-testid="learning-enforcement-state">{enf === "candidate" ? "candidate" : enf === "generated" ? "draft ready" : enf}</span> {ENFORCEMENT_TEXT[enf]}</div>
      <div className="muted small" data-testid="learning-enforcement-note">
        This status is what you recorded; the app does not run, watch or verify the check. Its real enforcement is the repository's own linter, tests or CI.
      </div>
      {proofText && <div className="small learning-proof" data-testid="learning-enforcement-evidence"><span className="muted">Evidence:</span>{"\n"}{proofText}</div>}
      {(enf === "warning" || enf === "blocking" || fps > 0) && <div className={`small ${fps ? "warn" : "muted"}`} data-testid="learning-false-positives">{fps} false positive(s) recorded{enf === "warning" && fps > 0 ? " — fix the check and record 0 before it can block" : ""}</div>}
      {!repoScoped && (enf === "candidate" || enf === "generated") && (
        <div className="row small" data-testid="learning-scope-required">
          <span className="warn">A check lives in one repository: give the lesson its repository first.</span>
          <input value={scope} onChange={(e) => setScope(e.target.value)} placeholder="owner/repo" data-testid="learning-scope" />
          <button className="btn small" disabled={!/^[\w.-]+\/[\w.-]+$/.test(scope.trim())} onClick={() => void set({ scope: scope.trim() })} data-testid="learning-scope-save">Set</button>
        </div>
      )}
      <div className="row small learning-actions">
        {repoScoped && (enf === "candidate" || enf === "generated") && (
          <button className="btn small" disabled={busy} onClick={() => void act("generate")} data-testid="learning-generate"
            title="The model reads the repository's existing tooling (read-only, nothing is changed) and drafts the rule, test or check with positive and negative examples and how to validate it">
            {busy ? "Drafting…" : l.draft ? "Draft again" : "Draft the check"}
          </button>
        )}
        {l.draft && <button className="link-btn small" onClick={() => setShowDraft((v) => !v)} data-testid="learning-draft-toggle">{showDraft ? "Hide draft" : "Draft"}</button>}
        {repoScoped && (enf === "candidate" || enf === "generated") && <button className="btn small" disabled={busy} onClick={() => open("warning")} data-testid="learning-mark-warning" title="After you saw the check run as a warning in the repository">Verified as warning…</button>}
        {enf === "warning" && <button className="btn small" disabled={busy || fps > 0} onClick={() => open("blocking")} data-testid="learning-mark-blocking" title={blockWhy ?? "After the warning ran clean and you made it fail builds in the repository"}>Verified as blocking…</button>}
        {enf === "blocking" && <button className="link-btn small" disabled={busy} onClick={() => open("warning")} data-testid="learning-mark-warning" title="The check was made non-blocking again in the repository">Back to warning…</button>}
        {(enf === "warning" || enf === "blocking") && <button className="link-btn small" disabled={busy} onClick={() => open("feedback")} data-testid="learning-feedback">False positives…</button>}
        {enf !== "candidate" && <button className="link-btn small" disabled={busy} onClick={() => void act("reset")} data-testid="learning-reset"
          title="Back to a candidate: the draft and the recorded enforcement are dropped; the lesson is in the review prompts again">Reset</button>}
      </div>
      {form && (
        <div className="learning-enforce-form" data-testid="learning-enforce-form">
          <div className="muted small">
            {form === "warning" && enf === "blocking" ? "Where the check was made a warning again:" : form === "warning" ? "Where you saw the check run as a warning (a merged PR, a CI run):" : form === "blocking" ? "Where you saw the check fail builds (a merged PR, a CI run):" : "False positives of the check so far, and where:"}
          </div>
          {form === "blocking" && <div className="muted small" data-testid="learning-blocking-note">Blocking leaves the lesson out of the agent's review prompts. Record it only once the warning ran clean.</div>}
          {form === "feedback" && <span className="muted small">False positives so far (the total; 0 once fixed):</span>}
          {form === "feedback" && <input type="number" min={0} value={fp} onChange={(e) => setFp(Math.max(0, Math.floor(Number(e.target.value) || 0)))} data-testid="learning-fp-count" title="The total number of false positives seen" />}
          <textarea rows={2} value={proof} onChange={(e) => setProof(e.target.value)} placeholder="e.g. https://github.com/owner/repo/pull/123" data-testid="learning-proof" />
          <div className="row small">
            <button className="btn small primary" disabled={busy || (form !== "feedback" && !proof.trim())} onClick={() => void submit()} data-testid="learning-enforce-save">
              {form === "warning" ? "Record as warning" : form === "blocking" ? "Record as blocking" : "Record"}
            </button>
            <button className="btn small" onClick={() => setForm(null)}>Cancel</button>
          </div>
        </div>
      )}
      {showDraft && l.draft && (
        <div className="learning-draft" data-testid="learning-draft">
          <div className="markdown-body" dangerouslySetInnerHTML={{ __html: renderGithubMarkdown(l.draft, l.scope === "*" ? undefined : l.scope) }} />
          <div className="row small learning-actions">
            <button className="btn small" onClick={() => void copy()} data-testid="learning-draft-copy" title="Copy the draft as a task for an agent: warning first, a PR for your review">Copy as agent task</button>
            {devs === null ? (
              <button className="btn small" onClick={() => void pickDev()} data-testid="learning-handoff" title="Put the task into a PR Development workspace's composer; you review it and send it">Hand off to PR Development…</button>
            ) : devs.length === 0 ? (
              <span className="muted" data-testid="learning-handoff-none">No PR Development workspace yet: create one for {scopeLabel(l.scope)}, then hand off again (or copy the task).</span>
            ) : (
              <>
                <select value={dev} onChange={(e) => setDev(e.target.value)} data-testid="learning-handoff-dev">
                  {devs.map((w) => <option key={w.id} value={w.id}>{w.name}{w.github_repo ? ` (${w.github_repo})` : ""}</option>)}
                </select>
                <button className="btn small primary" disabled={!dev} onClick={handOff} data-testid="learning-handoff-open">Open with the task</button>
              </>
            )}
            {copied && <span className="muted" data-testid="learning-draft-copied">{copied}</span>}
          </div>
          <div className="muted small">The task goes into the workspace's composer: nothing is sent until you do. The agent opens a PR for your review; merging it and making the check blocking stay yours.</div>
        </div>
      )}
    </div>
  );
}

/** "Remember for future reviews": a lesson from one comment (the model can word it), for this repository or all. */
export function TeachBox({ apiBase, body, path, line, lineText, author, onError }: {
  apiBase: string; body: string; path: string; line?: number | null; lineText?: string; author?: string | null; onError: (m: string) => void;
}) {
  const m = /^\/github\/pr\/([^/]+)\/([^/]+)\/(\d+)/.exec(apiBase);
  const repo = m ? `${m[1]}/${m[2]}` : "";
  const [text, setText] = useState<string | null>(null);
  const [scope, setScope] = useState<"repo" | "all">("repo");
  const [glob, setGlob] = useState("");
  const [busy, setBusy] = useState<"draft" | "save" | null>(null);
  const [done, setDone] = useState(false);
  const [agent, setAgent] = useState<AgentConfig>({});
  const [ran, setRan] = useState<LearnedWith | null>(null);
  if (!repo) return null;
  if (done) return <span className="muted small" data-testid="teach-done">Remembered for future reviews.</span>;
  if (text === null) return <button className="link-btn small" onClick={() => setText("")} title="Turn this comment into a lesson for the agent's future reviews" data-testid="teach">Remember…</button>;
  const draft = async () => {
    setBusy("draft");
    try {
      const d = await post<{ text: string; agent_config?: LearnedWith | null }>("/review-learning/teach/draft", { repo, body, path, line_text: lineText ?? "", author: author ?? null, agent_config: agent });
      setText(d.text);
      setRan(d.agent_config ?? null);
      setAgent({}); // a one-off choice
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  const save = async () => {
    setBusy("save");
    try {
      await post("/review-learning/teach", { repo, scope, text, paths: glob.trim() ? glob.split(",").map((g) => g.trim()) : [], number: Number(m![3]), path, line: line ?? null,
        line_text: lineText ?? "", body, author: author ?? null });
      setDone(true);
      void refreshLearningSummary();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="gh-reply-box teach-box" data-testid="teach-box">
      <div className="muted small">A lesson for the agent's future reviews, learned from this comment:</div>
      <textarea autoFocus rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Check the output dtype of new kernels." data-testid="teach-text" />
      {ran && <div className="muted small" data-testid="teach-drafted-by">Drafted by <LearnedBy config={ran} /></div>}
      <details className="small" data-testid="teach-agent">
        <summary>Agent for “Draft it for me”</summary>
        <AgentPicker feature="learning" value={agent} onChange={setAgent} disabled={busy !== null} />
      </details>
      <div className="row small">
        <button className="btn small" disabled={busy !== null} onClick={() => void draft()} title="Let the model word a general lesson from this comment" data-testid="teach-draft">{busy === "draft" ? "Drafting…" : "Draft it for me"}</button>
        <select value={scope} onChange={(e) => setScope(e.target.value as "repo" | "all")} data-testid="teach-scope">
          <option value="repo">for {repo}</option>
          <option value="all">for every repository</option>
        </select>
        <input value={glob} onChange={(e) => setGlob(e.target.value)} placeholder="files (optional), e.g. aten/*" title="Only for PRs that touch matching files (comma-separated globs)" data-testid="teach-paths" />
      </div>
      <div className="row">
        <button className="btn small primary" disabled={busy !== null || !text.trim()} onClick={() => void save()} data-testid="teach-save">Remember</button>
        <button className="btn small" onClick={() => setText(null)}>Cancel</button>
      </div>
    </div>
  );
}
