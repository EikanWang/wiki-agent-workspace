/* Validate & Improve → Evaluate and Improve. Evaluate runs the cases on the current version (a baseline). Improve
   starts a bounded session: a baseline, then rounds in which the agent sees the failing training cases (never the
   holdouts), proposes a full revised definition that the server keeps apart from the user's design and runs on the
   cases, then a final check of the best candidate with the holdouts and a regression check against the baseline.
   Assisted pauses after each round for guidance; Autopilot goes on by itself up to the round limit. A candidate is
   only ever applied by the user (the panel's Apply). */
import { useEffect, useRef, useState } from "react";
import { usePersistentState } from "../../persist";
import { confirmAction } from "../Confirm";
import MarkdownView from "../MarkdownView";
import { AgentReceipt } from "../AgentPreferences";
import { errText } from "../studio/common";
import {
  ACTIVE_SESSION, type Candidate, type CandidateSummary, type ImproveMode, MAX_ITERATIONS, MODES, MODE_LABEL, STATUS_LABEL,
  type Session, type SessionSummary, tally, when,
} from "./validateApi";
import { Gaps, ScoreView, StateBadge, show, useVi } from "./ValidateParts";

const POLL_MS = 1500;


/** One session, read again on session changes and every ~1.5 s while it is under way and on screen. */
function useSession(id: string | null, active: boolean): { s: Session | null; error: string | null } {
  const { c, ticks, reload } = useVi();
  const [s, setS] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [poll, setPoll] = useState(0);
  const last = useRef<Session | null>(null);
  useEffect(() => {
    if (!id) { setS(null); return; }
    let on = true;
    c.session(id).then((x) => {
      if (!on) return;
      const prev = last.current;
      last.current = x;
      // a session that just ended: its results, candidates and the cases' latest results are new
      if (prev && prev.id === x.id && (prev.iteration !== x.iteration || prev.status !== x.status)) reload("candidate", "message", "session");
      setS(x);
      setError(null);
    }).catch((e) => { if (on) setError(errText(e)); });
    return () => { on = false; };
  }, [id, c, ticks.session, poll, reload]);
  const running = !!s && s.id === id && (s.status === "queued" || s.status === "running");
  useEffect(() => {
    if (!active || !running) return;
    const t = window.setTimeout(() => setPoll((n) => n + 1), POLL_MS);
    return () => window.clearTimeout(t);
  }, [active, running, s]);
  return { s: s && s.id === id ? s : null, error };
}

function SessionPicker({ list, value, onChange, test }: { list: SessionSummary[]; value: string | null; onChange: (id: string) => void; test: string }) {
  if (!list.length) return null;
  return <label className="small">Session{" "}
    <select value={value ?? ""} onChange={(e) => onChange(e.target.value)} data-testid={test} aria-label="Session">
      {list.map((x) => <option key={x.id} value={x.id}>{when(x.created)} · {MODE_LABEL[x.mode]}{x.trigger === "schedule" ? " (scheduled)" : ""} · {STATUS_LABEL[x.status]}{x.outcome ? ` · ${x.outcome.verdict}` : ""}</option>)}
    </select></label>;
}

function SessionView({ s, error }: { s: Session | null; error: string | null }) {
  const { c, act, busy, readOnly, caseTitle, go, test, target } = useVi();
  const [guidance, setGuidance] = useState("");
  if (error) return <div className="small error-text" role="alert">The session could not be read — {error}</div>;
  if (!s) return null;
  const live = ACTIVE_SESSION.has(s.status);
  const stop = async () => {
    if (!(await confirmAction({ title: "Stop this session?", confirmLabel: "Stop", message: "Running case runs are cancelled. What was recorded so far is kept." }))) return;
    await act("Stop", (rid) => c.stopSession(s.id, rid), ["session"], { stop: s.id });
  };
  return <div className="vi-session" data-testid={`${test}-session`} data-session={s.id} data-status={s.status} data-mode={s.mode} data-phase={s.phase ?? ""}>
    <div className="as-row small">
      <b>{s.candidateId ? "Evaluate a candidate" : MODE_LABEL[s.mode]}</b>
      <span className={`vi-badge vi-st-${s.status}`} data-testid={`${test}-session-status`}>{STATUS_LABEL[s.status]}</span>
      {s.phase && live && <span className="muted">{s.phase}{s.progress.total ? ` · ${s.progress.done}/${s.progress.total}` : ""}</span>}
      {s.mode !== "evaluate" && <span className="muted">round {s.iteration}/{s.maxIterations}</span>}
      <span className="muted">on {s.base.label}{s.base.digest !== target.current.digest ? " (the design changed since)" : ""}</span>
      {s.trigger === "schedule" && <span className="muted">scheduled</span>}
      <span className="spacer" />
      {live && <button className="btn small danger" disabled={!!readOnly || !!busy} onClick={() => void stop()} data-testid={`${test}-session-stop`}>Stop</button>}
    </div>
    {s.agent && <div className="small muted" data-testid={`${test}-session-agent`}>Agent: {s.agent.provider || s.agent.system_id ? <AgentReceipt config={s.agent} /> : "default agent"}
      <span> · fixed when the session started{s.mode !== "evaluate" ? ", also for every round you continue" : ""}</span></div>}
    {live && s.progress.total > 0 && <progress max={s.progress.total} value={s.progress.done} aria-label="Progress" className="vi-progress" />}
    {s.outcome && <div className="small" data-testid={`${test}-session-outcome`} data-verdict={s.outcome.verdict}><b>{s.outcome.verdict}</b> · {s.outcome.summary}</div>}
    {s.error && <div className="small error-text">{s.error}</div>}
    {s.status === "awaiting_user" && <form className="vi-form" data-testid={`${test}-session-continue-form`} onSubmit={(e) => {
      e.preventDefault();
      void act("Continue", (rid) => c.continueSession(s.id, guidance, rid), ["session"], { continue: s.id, round: s.iteration, guidance })
        .then((r) => { if (r) setGuidance(""); });
    }}>
      <div className="small">Round {s.iteration} is done. Steer the next round, or stop here. The next round uses this session&apos;s agent.</div>
      <textarea rows={2} value={guidance} onChange={(e) => setGuidance(e.target.value)} placeholder="Optional guidance for the next round" aria-label="Guidance" data-testid={`${test}-session-guidance`} />
      <div className="as-row">
        <button className="btn small primary" disabled={!!readOnly || !!busy || s.iteration >= s.maxIterations} data-testid={`${test}-session-continue`}
          title={s.iteration >= s.maxIterations ? "The round limit is reached" : undefined}>Continue</button>
      </div>
    </form>}
    <ScoreView score={s.baseline} title="Baseline (current version)" caseTitle={caseTitle} test={`${test}-baseline`} />
    {s.final && <ScoreView score={s.final} title={s.candidateId ? "This evaluation of the candidate (training cases and holdouts)" : "Final check of the best candidate, as recorded by this session (with holdouts)"} caseTitle={caseTitle} test={`${test}-session-final`} />}
    {s.candidateId && <CandidateResults id={s.candidateId} title="The candidate now (its latest evaluation)" done={!live} />}
    {s.iterations.map((it) => <div key={it.n} className="vi-iteration" data-testid={`${test}-iteration`} data-n={it.n} data-status={it.status}>
      <div className="as-row small">
        <b>Round {it.n}</b><span className="muted">{it.status}</span>
        {it.messageId && <button className="link-btn small" onClick={() => go("discuss", { message: it.messageId! })} data-testid={`${test}-iteration-analysis`}>analysis</button>}
        {it.candidateId && <button className="link-btn small" onClick={() => go("improve", { candidate: it.candidateId! })} data-testid={`${test}-iteration-candidate`}>candidate</button>}
      </div>
      {it.note && <div className="small">{it.note}</div>}
      <Gaps gaps={it.gaps} caseTitle={caseTitle} />
      <ScoreView score={it.score} title="On the candidate" caseTitle={caseTitle} />
    </div>)}
    {!s.candidateId && s.bestCandidateId && !live && <CandidateResults id={s.bestCandidateId} title="The best candidate now (its latest evaluation)" done />}
  </div>;
}

/** The candidate as it is now (its latest evaluation, which may be newer than the session shown): its score with the
    holdouts, the cases it fixes and the ones it breaks, whether it is verified, and the way to its diff. The
    session's own record is its `final` score above. */
function CandidateResults({ id, title, done }: { id: string; title: string; done: boolean }) {
  const { candidates, caseTitle, go, test } = useVi();
  const k = candidates.find((x) => x.id === id);
  if (!k) return done ? <div className="small muted">The candidate is not listed.</div> : null;
  return <div className="vi-candidate-result" data-testid={`${test}-candidate-result`} data-candidate={k.id} data-state={k.state}>
    <div className="as-row small">
      <StateBadge s={k.state} /> <b>{k.summary || "Candidate"}</b> <span className="muted">· from {k.base.label}</span>
      <span className="spacer" />
      <button className="link-btn small" onClick={() => go("improve", { candidate: k.id })} data-testid={`${test}-candidate-result-diff`}>Changes and Apply…</button>
    </div>
    {!done ? <div className="small muted">Running the cases on the candidate…</div> : <>
      {k.fixed.length > 0 && <div className="small" data-testid={`${test}-candidate-result-fixed`}><b>Fixed:</b> {k.fixed.map(caseTitle).join(", ")}</div>}
      {k.regressions.length > 0 && <div className="small error-text" data-testid={`${test}-candidate-result-regressions`}><b>Regressions</b> (passed before, no longer pass: fail, error or unknown): {k.regressions.map(caseTitle).join(", ")}</div>}
      {!k.fixed.length && !k.regressions.length && k.final && <div className="small muted">No case was fixed and none that passed stopped passing{(k.unsure ?? []).length ? "; some could not be compared" : ""}. Other verdicts may still differ from the baseline: compare the scores.</div>}
      <Verification k={k} />
      <ScoreView score={k.final} title={title} caseTitle={caseTitle} test={`${test}-candidate-result-final`} />
    </>}
  </div>;
}

export function ValidateEvaluate({ active }: { active: boolean }) {
  const { c, target, cases, act, busy, readOnly, test, focus, sessions: list, agentAction } = useVi();
  const evals = (list ?? []).filter((x) => x.mode === "evaluate");
  const [chosen, setChosen] = useState<string | null>(null);
  const [holdouts, setHoldouts] = useState(false);
  useEffect(() => { if (focus?.session) setChosen(focus.session); }, [focus?.session, focus?.at]);
  const id = chosen && evals.some((x) => x.id === chosen) ? chosen : evals[0]?.id ?? null;
  const { s, error } = useSession(id, active);
  const enabled = cases.filter((x) => x.enabled && (holdouts || !x.holdout)).length;
  const blocked = readOnly ?? (!target.execution.available ? `Cases cannot be run here${target.execution.reason ? `: ${target.execution.reason}` : "."}` : !enabled ? "Add or enable a case first." : null);
  const run = async () => {
    const r = await agentAction((agent) => act("Evaluate", (rid) => c.evaluate(target.id, { includeHoldouts: holdouts }, rid, agent), ["session"], { evaluate: target.id, holdouts, agent }));
    if (r) setChosen(r.id);
  };
  return <div className="vi-evaluate">
    <div className="as-row">
      <button className="btn small primary" disabled={!!blocked || !!busy} title={blocked ?? `Run ${enabled} case${enabled === 1 ? "" : "s"} on ${target.current.label}`} onClick={() => void run()} data-testid={`${test}-evaluate`}>Run all cases</button>
      <label className="small" title="Holdouts are scored but never shown to the discussing or fixing agent; a judged criterion is scored by a separate judge turn that sees that one case alone"><input type="checkbox" checked={holdouts} onChange={(e) => setHoldouts(e.target.checked)} data-testid={`${test}-evaluate-holdouts`} /> include holdouts</label>
      <span className="small muted">on {target.current.label}</span>
      <SessionPicker list={evals} value={id} onChange={setChosen} test={`${test}-evaluate-session`} />
    </div>
    {blocked && <div className="small muted">{blocked}</div>}
    {!evals.length && <div className="agentsys-empty small muted" data-testid={`${test}-evaluations-empty`}>No evaluation yet. Each run of the cases is checked against their criteria: failed criteria are the gaps to fix. An error means the case could not be run or scored, an unknown verdict that there was not enough evidence: neither is a pass.</div>}
    <SessionView s={s} error={error} />
  </div>;
}

export function ValidateImprove({ active }: { active: boolean }) {
  const { c, target, cases, candidates, act, busy, readOnly, test, focus, key, sessions: list, agentAction } = useVi();
  const improving = (list ?? []).filter((x) => x.mode !== "evaluate");
  const [mode, setMode] = usePersistentState<ImproveMode>(`validate.mode.${key}`, "assisted");
  const [rounds, setRounds] = usePersistentState<number>(`validate.iterations.${key}`, 3);
  const [goal, setGoal] = useState("");
  const [chosen, setChosen] = useState<string | null>(null);
  const [candidate, setCandidate] = useState<string | null>(null);
  useEffect(() => { if (focus?.session) setChosen(focus.session); if (focus?.candidate) setCandidate(focus.candidate); }, [focus?.session, focus?.candidate, focus?.at]);
  const id = chosen && improving.some((x) => x.id === chosen) ? chosen : improving[0]?.id ?? null;
  const { s, error } = useSession(id, active);
  const running = (list ?? []).find((x) => ACTIVE_SESSION.has(x.status));
  const limit = Math.min(MAX_ITERATIONS, Math.max(1, rounds));
  const training = cases.filter((x) => x.enabled && !x.holdout).length;
  const blocked = readOnly ?? (running ? "A session of this target is under way: wait for it or stop it."
    : !target.agent.available ? `No agent can answer here${target.agent.reason ? `: ${target.agent.reason}` : "."}`
    : !target.execution.available && mode !== "discuss" ? `Cases cannot be run here${target.execution.reason ? `: ${target.execution.reason}` : "."} Discuss still proposes a change without running them.`
    : !training ? "Add or enable a training case (not a holdout) first." : null);
  const start = async () => {
    const body = { mode, maxIterations: mode === "discuss" ? 1 : limit, caseIds: null, goal: goal.trim() };
    const r = await agentAction((agent) => act("Start", (rid) => c.startSession(target.id, body, rid, agent), ["session", "message"], { ...body, agent }));
    if (r) { setChosen(r.id); setGoal(""); }
  };
  return <div className="vi-improve">
    <div className="as-row" role="radiogroup" aria-label="How far the agent goes" data-testid={`${test}-mode`}>
      {MODES.map((m) => <button key={m.id} type="button" role="radio" aria-checked={mode === m.id} className={`btn small${mode === m.id ? " toggle on" : ""}`}
        title={m.hint} onClick={() => setMode(m.id)} data-testid={`${test}-mode-${m.id}`}>{m.label}</button>)}
      {mode !== "discuss" && <label className="small">At most{" "}
        <input type="number" min={1} max={MAX_ITERATIONS} value={limit} size={3} data-testid={`${test}-iterations`} aria-label="Most rounds"
          onChange={(e) => setRounds(Math.min(MAX_ITERATIONS, Math.max(1, Math.round(Number(e.target.value) || 1))))} /> rounds</label>}
    </div>
    <div className="small muted">{MODES.find((m) => m.id === mode)?.hint}. A round may make several agent calls and case runs.</div>
    <textarea rows={2} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Optional: an extra instruction for the agent" aria-label="Goal" data-testid={`${test}-goal`} disabled={!!readOnly} />
    <div className="as-row">
      <button className="btn small primary" disabled={!!blocked || !!busy} title={blocked ?? undefined} onClick={() => void start()} data-testid={`${test}-improve-start`}>Start improving</button>
      <span className="small muted">{training} training case{training === 1 ? "" : "s"}; holdouts are added to the final check.</span>
      <SessionPicker list={improving} value={id} onChange={setChosen} test={`${test}-improve-session`} />
    </div>
    {blocked && <div className="small muted" data-testid={`${test}-improve-blocked`}>{blocked}</div>}
    {!improving.length && <div className="agentsys-empty small muted" data-testid={`${test}-iterations-empty`}>No session yet. Each round changes a candidate copy, runs the cases again and reports regressions: a case that passed before and no longer passes (it fails, gives an error or an unknown verdict). Nothing is applied without you.</div>}
    <SessionView s={s} error={error} />
    <Candidates list={candidates} open={candidate} onOpen={setCandidate} />
  </div>;
}

function Candidates({ list, open, onOpen }: { list: CandidateSummary[]; open: string | null; onOpen: (id: string | null) => void }) {
  const { test } = useVi();
  if (!list.length) return null;
  const sorted = [...list].sort((a, b) => b.created - a.created);
  return <div className="vi-candidates" data-testid={`${test}-candidates`}>
    <div className="small"><b>Candidates</b></div>
    {sorted.map((k) => <div key={k.id} className="vi-candidate-row" data-testid={`${test}-candidate-row`} data-candidate={k.id} data-state={k.state}>
      <button className="vi-candidate-head small" aria-expanded={open === k.id} onClick={() => onOpen(open === k.id ? null : k.id)} data-testid={`${test}-candidate-open`}>
        <StateBadge s={k.state} /> <b>{k.summary || "Candidate"}</b>
        <span className="muted"> · round {k.iteration} · from {k.base.label}{k.fixed.length ? ` · fixes ${k.fixed.length}` : ""}</span>
        {k.regressions.length > 0 && <span className="error-text" title="Cases that passed before and no longer pass (fail, error or unknown)"> · {k.regressions.length} regression{k.regressions.length === 1 ? "" : "s"}</span>}
      </button>
      {open === k.id && <CandidateView id={k.id} summary={k} />}
    </div>)}
  </div>;
}

const CAN_EVALUATE = new Set(["proposed", "evaluated", "recommended", "regressed"]);
function CandidateView({ id, summary }: { id: string; summary: CandidateSummary }) {
  const { c, target, act, busy, readOnly, apply, caseTitle, ticks, test, go, agentAction } = useVi();
  const [k, setK] = useState<Candidate | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let on = true;
    c.candidate(id).then((x) => { if (on) { setK(x); setError(null); } }).catch((e) => { if (on) setError(errText(e)); });
    return () => { on = false; };
  }, [id, c, ticks.candidate]);
  const x: Candidate = k ?? { ...summary, targetId: target.id, rationale: "", gaps: [], diff: [], diagnostics: [] };
  const stale = x.base.digest !== target.current.digest;
  const open = !["applied", "stale", "discarded", "invalid"].includes(x.state);
  // while it is applied, nothing else may change it: no evaluation, second apply or discard
  const applying = x.state === "applying";
  const evaluate = async () => {
    const r = await agentAction((agent) => act("Evaluate candidate", (rid) => c.evaluateCandidate(x.id, rid, agent), ["session", "candidate"], { candidate: x.id, agent }));
    if (r) go("evaluate", { session: r.id });
  };
  const discard = async () => {
    if (!(await confirmAction({ title: "Discard this candidate?", confirmLabel: "Discard", message: "It stays in the history but can no longer be applied." }))) return;
    await act("Discard", (rid) => c.discard(x.id, rid), ["candidate"], { discard: x.id });
  };
  return <div className="vi-candidate-view" data-testid={`${test}-candidate-view`} data-candidate={x.id} data-state={x.state}>
    {error && <div className="small error-text">{error}</div>}
    {stale && open && <div className="small error-text">The design changed since this candidate was made ({x.base.label} → {target.current.label}): it cannot be applied.</div>}
    {applying && <div className="small" role="status" data-testid={`${test}-candidate-applying`}>This candidate is being applied now.</div>}
    {x.applied && <div className="small">Applied {when(x.applied.at)} as {x.applied.label}.</div>}
    {x.rationale && <MarkdownView text={x.rationale} />}
    <Gaps gaps={x.gaps} caseTitle={caseTitle} />
    {(x.fixed.length > 0 || x.regressions.length > 0) && <div className="small">
      {x.fixed.length > 0 && <div data-testid={`${test}-candidate-fixed`}><b>Fixed:</b> {x.fixed.map(caseTitle).join(", ")}</div>}
      {x.regressions.length > 0 && <div className="error-text" data-testid={`${test}-candidate-regressions`}><b>Regressions</b> (passed before, no longer pass: fail, error or unknown): {x.regressions.map(caseTitle).join(", ")}</div>}
    </div>}
    {x.diff.length > 0 && <table className="wf-table vi-diff small" data-testid={`${test}-candidate-diff`}>
      <thead><tr><th>Change</th><th>Where</th><th>Before</th><th>After</th></tr></thead>
      <tbody>{x.diff.map((d, i) => <tr key={i} data-op={d.op}><td>{d.op}</td><td><code>{d.path}</code></td><td><code>{d.op === "add" ? "" : show(d.before)}</code></td><td><code>{d.op === "remove" ? "" : show(d.after)}</code></td></tr>)}</tbody>
    </table>}
    {x.diagnostics.length > 0 && <ul className="as-diags small">{x.diagnostics.map((d, i) => <li key={i} className={d.severity === "error" ? "error-text" : "muted"}><code>{d.location || "·"}</code> {d.message}</li>)}</ul>}
    <ScoreView score={x.score} title="Training cases on the candidate" caseTitle={caseTitle} />
    <ScoreView score={x.final} title="Final check (with holdouts)" caseTitle={caseTitle} test={`${test}-candidate-final`} />
    {open && <Verification k={x} />}
    {k?.definition && <details className="small"><summary>Full candidate definition</summary><pre className="as-pre vi-json">{JSON.stringify(k.definition, null, 2)}</pre></details>}
    <div className="as-row">
      <button className="btn small" disabled={!!readOnly || !!busy || applying || !CAN_EVALUATE.has(x.state) || !target.execution.available} onClick={() => void evaluate()} data-testid={`${test}-candidate-evaluate`}
        title="Run it on the training cases, the holdouts and the regression check">{x.state === "proposed" ? "Evaluate" : "Evaluate again"}</button>
      <button className="btn small primary" disabled={!!readOnly || !!busy || !open || applying} onClick={() => void apply(x)} data-testid={`${test}-candidate-apply`}>Apply…</button>
      <button className="btn small" disabled={!!readOnly || !!busy || !open || applying} onClick={() => void discard()} data-testid={`${test}-candidate-discard`}>Discard</button>
      {x.score && <span className="small muted">training {tally(x.score.training)}{x.final ? ` · holdouts ${tally(x.final.holdout)}` : ""}</span>}
    </div>
  </div>;
}

/** Whether the server would apply the candidate as verified now, and if not, why (read again on every case change). */
function Verification({ k }: { k: CandidateSummary }) {
  const { caseTitle, test } = useVi();
  const v = k.verification;
  if (!v) return null;
  return <div className={`small ${v.verified ? "" : "error-text"}`} data-testid={`${test}-candidate-verification`} data-verified={v.verified ? "yes" : "no"}>
    {v.verified ? <b>Verified on the current version and cases.</b> : <><b>Not verified:</b> {v.reasons.join("; ")}.</>}
    {(k.unsure ?? []).length > 0 && <div className="muted">Not comparable (error or unknown verdict): {(k.unsure ?? []).map(caseTitle).join(", ")}</div>}
  </div>;
}
