/* Validate & Improve (one panel for a project workflow, a task force or a shared versioned workflow): a persistent
   discussion with an agent CLI about real cases, the cases themselves (each with its criteria, some held out), their
   runs and evaluations, bounded iterative fixes (Discuss, Assisted or Autopilot) made to an isolated candidate copy
   with regression checks, the history of every attempt, and an explicit Apply. Nothing changes the target itself
   until Apply. The panel opens the server's target for its ref and reads again on the server's improve.changed
   events, and every ~1.5 s while an agent reply or a session is under way. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, subscribeGlobal } from "../../api";
import { usePersistentState } from "../../persist";
import { chooseAction, confirmAction } from "../Confirm";
import { type AgentConfig, AgentPicker, AgentReceipt, resolveAction, resolvedOf, useGeneration } from "../AgentPreferences";
import ValidateCli, { type CliChoice } from "./ValidateCli";
import { errText } from "../studio/common";
import {
  ACTIVE_SESSION, type AgentSettings, type Applied, type CandidateSummary, type Case, type SessionSummary, type Target, type ValidateTarget,
  agentSources, client, refOf, requestIds, sourcesText, targetKey, targetKindLabel,
} from "./validateApi";
import { type Ctx, StateBadge, ViContext, type View, type What, codeOf } from "./ValidateParts";
import { ValidateDiscuss } from "./ValidateDiscuss";
import { ValidateCases } from "./ValidateCases";
import { ValidateEvaluate, ValidateImprove } from "./ValidateSessions";
import { ValidateHistory } from "./ValidateHistory";
import "./ValidatePanel.css";

const VIEWS: { id: View; label: string; hint: string }[] = [
  { id: "discuss", label: "Discuss", hint: "Talk real cases through with an agent: what went wrong and why" },
  { id: "cases", label: "Cases", hint: "Real inputs with the criteria a good result meets; holdouts are kept out of fixing" },
  { id: "evaluate", label: "Evaluate", hint: "Run the cases on the current version and see which criteria pass" },
  { id: "improve", label: "Improve", hint: "Let the agent fix the gaps in a candidate copy, checked against every case" },
  { id: "history", label: "History", hint: "Every evaluation, fix attempt and apply, and scheduled checks" },
];
const WHAT: What[] = ["message", "case", "session", "candidate", "target", "history"];
const ZERO = Object.fromEntries(WHAT.map((w) => [w, 0])) as Record<What, number>;
const APPLY_EFFECT: Record<ValidateTarget["kind"], string> = {
  "studio-workflow": "a new frozen revision of this workflow",
  "task-force": "this task force saved in the project catalog",
  workflow: "a new saved revision of this workflow",
};
/** the best candidate to offer above the tabs: recommended first, then the newest one still open */
const TARGET_REFRESH_MS = 20_000;
const OPEN_STATES = ["applying", "recommended", "evaluated", "regressed", "proposed"];
const bestOf = (list: CandidateSummary[], preferred: string | null | undefined) => {
  const open = list.filter((k) => OPEN_STATES.includes(k.state));
  return open.find((k) => k.state === "applying") ?? open.find((k) => k.id === preferred && k.state === "recommended") ?? open.find((k) => k.state === "recommended")
    ?? open.find((k) => k.id === preferred) ?? [...open].sort((a, b) => b.created - a.created)[0] ?? null;
};

export default function ValidatePanel({ target: subject, shown, test = "vi", beforeApply, onApplied }: {
  target: ValidateTarget;
  /** the panel is on screen (polling only then; it stays mounted so its unsent text survives) */
  shown: boolean;
  /** data-testid prefix */
  test?: string;
  /** the user confirmed an apply: the host makes its working copy safe (stores its unsaved edits, so the server's
      draft check covers them) and returns a mark of it, handed back to onApplied; false cancels the apply */
  beforeApply?: () => Promise<unknown>;
  /** a candidate was applied: the host reads the target again (unless its working copy changed since `mark`) */
  onApplied?: (a: Applied["applied"], mark: unknown) => void;
}) {
  const key = targetKey(subject);
  const studio = subject.kind !== "workflow";
  const c = useMemo(() => client(studio), [studio]);
  const ids = useMemo(() => requestIds(), []);
  const [view, setView] = usePersistentState<View>(`validate.view.${key}`, "discuss");
  const [target, setTarget] = useState<Target | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [cases, setCases] = useState<Case[]>([]);
  const [candidates, setCandidates] = useState<CandidateSummary[]>([]);
  const [listed, setSessions] = useState<SessionSummary[] | null>(null);
  // sessions older than the listed ones (the server lists the latest 100), read by ID when a link asks for one
  const [older, setOlder] = useState<SessionSummary[]>([]);
  const sessions = useMemo(() => listed && [...listed, ...older.filter((x) => !listed.some((y) => y.id === x.id))], [listed, older]);
  const sessionsNow = useRef(sessions);
  sessionsNow.current = sessions;
  const [ticks, setTicks] = useState<Record<What, number>>(ZERO);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [focus, setFocus] = useState<Ctx["focus"]>(null);
  const tid = target?.id ?? null;
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  // open (create or get) the server's target for this ref
  useEffect(() => {
    let on = true;
    const ref = refOf(subject);
    const req = ids("open", ref);
    setOpenError(null);
    c.open(ref, req.id).then((t) => { req.done(); if (on) setTarget(t); })
      .catch((e) => { if (on) setOpenError(errText(e)); });
    return () => { on = false; };
  }, [key, attempt]); // eslint-disable-line react-hooks/exhaustive-deps

  // reloads asked for within a moment of each other (an action's own and the server's event for it) read once
  const due = useRef(new Set<What>());
  const flushTimer = useRef<number | null>(null);
  const reload = useCallback((...what: What[]) => {
    what.forEach((w) => due.current.add(w));
    // a candidate's verification depends on the cases: a case change reads the candidates again
    if (what.includes("case")) due.current.add("candidate");
    if (flushTimer.current !== null) return;
    flushTimer.current = window.setTimeout(() => {
      flushTimer.current = null;
      const list = [...due.current];
      due.current.clear();
      if (live.current) setTicks((t) => {
        const n = { ...t };
        for (const w of list) n[w]++;
        return n;
      });
    }, 120);
  }, []);
  useEffect(() => () => { if (flushTimer.current !== null) window.clearTimeout(flushTimer.current); }, []);
  // the server announces every change of this target (a session's end is noticed by the sessions list below)
  useEffect(() => {
    if (!tid) return;
    return subscribeGlobal((ev) => {
      if (ev.type !== "improve.changed" || ev.target !== tid) return;
      const w = ev.what as What;
      reload(...(WHAT.includes(w) ? [w, "history" as What] : WHAT));
    });
  }, [tid, reload]);
  // coming back on screen: read everything again (events may have been missed while hidden)
  const wasShown = useRef(shown);
  useEffect(() => { if (shown && !wasShown.current) reload(...WHAT); wasShown.current = shown; }, [shown, reload]);

  // the design itself can change without an event of this panel (an edit in another window or tab): while shown, its
  // version and draft are read again now and then, and when the window comes back into focus
  useEffect(() => {
    if (!tid || !shown) return;
    const again = () => { if (document.visibilityState === "visible") reload("target"); };
    const timer = window.setInterval(again, TARGET_REFRESH_MS);
    window.addEventListener("focus", again);
    document.addEventListener("visibilitychange", again);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", again); document.removeEventListener("visibilitychange", again); };
  }, [tid, shown, reload]);
  const lastCurrent = useRef<string | null>(null);
  useEffect(() => {
    if (!tid || ticks.target === 0) return;
    let on = true;
    c.target(tid).then((t) => {
      if (!on) return;
      setTarget(t);
      // another version or draft: the candidates' stale state and verification change with it
      const now = JSON.stringify([t.current.digest, t.current.version, t.current.draftPending ?? false, t.current.draftToken ?? null]);
      if (lastCurrent.current !== null && lastCurrent.current !== now) reload("candidate");
      lastCurrent.current = now;
    }).catch((e) => { if (on) setMsg({ text: errText(e), error: true }); });
    return () => { on = false; };
  }, [tid, ticks.target, c, reload]);
  useEffect(() => {
    if (!tid) return;
    let on = true;
    c.cases(tid).then((l) => { if (on) setCases(l); }).catch((e) => { if (on) setMsg({ text: errText(e), error: true }); });
    return () => { on = false; };
  }, [tid, ticks.case, c]);
  useEffect(() => {
    if (!tid) return;
    let on = true;
    c.candidates(tid).then((l) => { if (on) setCandidates(l); }).catch((e) => { if (on) setMsg({ text: errText(e), error: true }); });
    return () => { on = false; };
  }, [tid, ticks.candidate, c]);
  // the sessions, read once for every view; one that ended since the last read has new results, candidates and
  // latest case results
  const lastSessions = useRef<SessionSummary[] | null>(null);
  useEffect(() => {
    if (!tid) return;
    let on = true;
    c.sessions(tid).then((l) => {
      if (!on) return;
      const before = lastSessions.current;
      lastSessions.current = l;
      setSessions(l);
      // a session that ended since the last read (also one that started and ended between two reads)
      if (before && l.some((x) => !ACTIVE_SESSION.has(x.status) && !before.some((y) => y.id === x.id && !ACTIVE_SESSION.has(y.status)))) reload("case", "candidate", "target", "history");
    }).catch((e) => { if (on) { setSessions((x) => x ?? []); setMsg({ text: errText(e), error: true }); } });
    return () => { on = false; };
  }, [tid, ticks.session, c, reload]);

  const act = useCallback(async <T,>(label: string, fn: (rid: string) => Promise<T>, after: What[] = [], body: unknown = null): Promise<T | undefined> => {
    setBusy(label);
    setMsg(null);
    const req = ids(label, body);
    try {
      const r = await fn(req.id);
      req.done();
      if (after.length) reload(...after, "history");
      return r;
    } catch (e) {
      if (live.current) setMsg({ text: `${label} failed — ${errText(e)}`, error: true });
      return undefined;
    } finally { if (live.current) setBusy(null); }
  }, [reload, ids]);

  // the agent that answers: the target's settings (the Studio agent preferences: all features, Agent Studio, this
  // project) — or the target's own saved CLI, kept from before (changed here or reset to the preferences) — and over
  // them a one-off choice for the next agent action only. Saves of the saved CLI go one after another (a typed model
  // ID after a pause); only the answer to the newest choice replaces what is shown, and an agent action first waits for
  // it.
  const [agent, setAgentShown] = useState<AgentConfig>({});
  const agentNow = useRef(agent);
  agentNow.current = agent;
  const setAgent = useCallback((a: AgentConfig) => { agentNow.current = a; setAgentShown(a); }, []);
  // a one-off choice is for this target only
  useEffect(() => { setAgent({}); }, [key, setAgent]);
  // the preferences changed (saved from the picker or anywhere): the target's settings follow them
  const gen = useGeneration();
  const firstGen = useRef(gen);
  useEffect(() => { if (gen !== firstGen.current) reload("target"); }, [gen, reload]);
  const [cli, setCliShown] = useState<CliChoice | null>(null);
  // (by presence: a saved provider "" is the configured default, a saved instructions "" clears the preferences' ones)
  const own = target ? agentSources(target.agent) : null;
  const savedCli = own?.saved ?? null;
  const shownCli: CliChoice = cli ?? (own?.hasCli ? { provider: savedCli?.provider ?? "", model: savedCli?.model ?? "", variant: savedCli?.variant ?? "" } : null)
    ?? target?.agent.settings ?? { provider: "", model: "", variant: "" };
  // (a saved CLI is replaced whole: the instructions saved with it stay)
  const savedInstructions = useRef<string | undefined>(undefined);
  savedInstructions.current = savedCli?.instructions;
  const tidNow = useRef(tid);
  tidNow.current = tid;
  const choice = useRef<{ seq: number; body: AgentSettings } | null>(null);
  const choiceSeq = useRef(0);
  const failedSeq = useRef(-1);
  const saving = useRef<Promise<void>>(Promise.resolve());
  const cliTimer = useRef<number | null>(null);
  const saveCli = useCallback((): Promise<void> => {
    if (cliTimer.current !== null) { window.clearTimeout(cliTimer.current); cliTimer.current = null; }
    const p = choice.current;
    const at = tidNow.current;
    if (!p || !at) return saving.current;
    choice.current = null;
    saving.current = saving.current.then(async () => {
      const req = ids("agent", p.body);
      try {
        const t = await c.setAgent(at, p.body, req.id);
        req.done();
        if (!live.current) return;
        setTarget(t);
        if (choiceSeq.current === p.seq) setCliShown(null);
      } catch (e) {
        if (choiceSeq.current !== p.seq || !live.current) return;
        failedSeq.current = p.seq;
        setCliShown(null);
        setMsg({ text: `The agent was not changed — ${errText(e)}`, error: true });
      }
    });
    return saving.current;
  }, [c, ids]);
  const setCli = (v: CliChoice) => {
    // (provider "": the configured default agent CLI, saved with its default model and level)
    const body = v.provider ? { provider: v.provider, model: v.model.trim(), variant: v.variant } : { provider: "", model: "", variant: "" };
    setCliShown(body);
    choice.current = { seq: ++choiceSeq.current, body: { ...body,
      ...(savedInstructions.current !== undefined ? { instructions: savedInstructions.current } : {}) } };
    failedSeq.current = -1;
    if (cliTimer.current !== null) window.clearTimeout(cliTimer.current);
    cliTimer.current = window.setTimeout(() => void saveCli(), 600);
  };
  const agentReady = useCallback(async (): Promise<boolean> => {
    const asked = choiceSeq.current;
    await saveCli();
    if (failedSeq.current === asked) {
      // reported once: the next action goes ahead with the agent the server keeps (shown again)
      failedSeq.current = -1;
      return false;
    }
    return true;
  }, [saveCli]);
  // a choice not saved yet when the panel closes is still saved
  useEffect(() => () => { void saveCli(); }, [saveCli]);
  const agentAction = useCallback(async <T,>(fn: (a: AgentConfig | undefined) => Promise<T | undefined>): Promise<T | undefined> => {
    if (!(await agentReady())) return undefined;
    const sent = agentNow.current;
    const r = await fn(Object.keys(sent).length ? sent : undefined);
    // a one-off choice: once used, the next action follows the target's settings again (unless it was changed since)
    if (r !== undefined && live.current && agentNow.current === sent && Object.keys(sent).length) setAgent({});
    return r;
  }, [agentReady, setAgent]);
  const resetCli = useCallback(async () => {
    if (!tid) return;
    if (cliTimer.current !== null) { window.clearTimeout(cliTimer.current); cliTimer.current = null; }
    choice.current = null;
    const seq = ++choiceSeq.current;
    await saving.current;
    const r = await act("Use preferences", (rid) => c.setAgent(tid, {}, rid), [], { agent: "reset" });
    if (r && live.current) { setTarget(r); if (choiceSeq.current === seq) setCliShown(null); }
  }, [tid, act, c]);

  const caseTitle = useCallback((id: string) => cases.find((x) => x.id === id)?.title ?? "a removed case", [cases]);
  const go = useCallback((v: View, f?: Omit<NonNullable<Ctx["focus"]>, "at">) => { setView(v); setFocus(f ? { ...f, at: Date.now() } : null); }, [setView]);
  const openSession = useCallback(async (sid: string) => {
    const known = sessionsNow.current?.find((x) => x.id === sid);
    if (known) { go(known.mode === "evaluate" ? "evaluate" : "improve", { session: sid }); return; }
    try {
      const s = await c.session(sid);
      if (!live.current) return;
      if (s.targetId !== tid) { setMsg({ text: "That session belongs to another target.", error: true }); return; }
      const sum: SessionSummary = { id: s.id, mode: s.mode, trigger: s.trigger, status: s.status, iteration: s.iteration, maxIterations: s.maxIterations,
        outcome: s.outcome, bestCandidateId: s.bestCandidateId, created: s.created, finished: s.finished };
      setOlder((l) => [...l.filter((x) => x.id !== sid), sum]);
      go(s.mode === "evaluate" ? "evaluate" : "improve", { session: sid });
    } catch (e) { if (live.current) setMsg({ text: `The session could not be read — ${errText(e)}`, error: true }); }
  }, [c, tid, go]);

  const apply = useCallback(async (k: CandidateSummary) => {
    if (!target || !tid || k.state === "applying") return;
    const stale = k.base.digest !== target.current.digest;
    const unverified = k.state === "proposed" || k.state === "regressed";
    const reasons = k.verification && !k.verification.verified ? k.verification.reasons : [];
    const ok = await confirmAction({
      title: "Apply this candidate?", confirmLabel: "Apply", danger: false,
      message: `“${k.summary || "This candidate"}” becomes ${APPLY_EFFECT[subject.kind]}. It was made from ${k.base.label}; the current version is ${target.current.label}.`
        + `${stale ? " The current version has changed since: the server will refuse it." : ""}`
        + `${k.regressions.length ? ` ${k.regressions.length} case${k.regressions.length === 1 ? " that passed before no longer passes" : "s that passed before no longer pass"} on it (fail, error or unknown).` : ""}`
        + `${reasons.length ? ` It is not verified: ${reasons.join("; ")}.` : unverified && !k.regressions.length ? " It was never run on the cases." : ""}`,
    });
    if (!ok) return;
    let mark: unknown = null;
    if (beforeApply) {
      try { mark = await beforeApply(); } catch (e) { setMsg({ text: `Apply cancelled — ${errText(e)}`, error: true }); return; }
      if (mark === false) return;
    }
    // the draft as it is now (the host may just have stored its edits as the draft)
    let knownDraft: string | null = target.current.draftToken ?? null;
    try { const t = await c.target(tid); if (live.current) setTarget(t); knownDraft = t.current.draftToken ?? null; } catch { /* the apply reports it */ }
    let overwriteDraft = false, acceptRisk = false;
    // the draft the user agreed to replace: the server refuses to replace another one (a draft changed meanwhile)
    let draftToken: string | null = null;
    for (;;) {
      const body = { expectedDigest: k.base.digest, overwriteDraft, ...(overwriteDraft ? { draftToken } : {}), ...(acceptRisk ? { acceptRisk: true } : {}) };
      const req = ids(`apply:${k.id}`, body);
      setBusy("Apply");
      setMsg(null);
      try {
        const r = await c.apply(k.id, body, req.id);
        req.done();
        if (!live.current) return;
        setTarget(r.target);
        setMsg({ text: `Applied: ${target.title} is now at ${r.applied.label}` });
        reload("candidate", "history", "session", "case");
        onApplied?.(r.applied, mark);
        return;
      } catch (e) {
        if (!live.current) return;
        setBusy(null);
        const code = codeOf(e);
        if (code === "draft_pending" || code === "draft_changed") {
          const cur = e instanceof ApiError ? (e.details?.current as { draftToken?: string | null } | undefined) : undefined;
          const token = cur?.draftToken ?? (overwriteDraft ? null : knownDraft);
          // a second refusal after the confirmation: the draft changed since (or no token tells which one it is)
          const again = overwriteDraft;
          reload("target");
          if (again && (!token || token === draftToken)) { setMsg({ text: `Apply refused — ${errText(e)}`, error: true }); return; }
          if (!(await confirmAction({ title: again ? "The draft changed: replace it?" : "Replace your unsaved draft?", confirmLabel: "Apply and replace the draft",
            message: again ? `The draft of ${target.title} was changed after you agreed to replace it. Applying now replaces this newer draft; its edits are lost.`
              : `${target.title} has a draft that is not saved as a revision yet. Applying replaces it with the candidate; your draft edits are lost.` }))) return;
          overwriteDraft = true;
          draftToken = token;
          continue;
        }
        if (code === "not_verified" && !acceptRisk) {
          // the server's reasons, as of now (the cases or the version may have changed since the list was read)
          const det = e instanceof ApiError ? e.details ?? {} : {};
          const why = Array.isArray(det.reasons) ? (det.reasons as unknown[]).map(String) : [];
          const regs = Array.isArray(det.regressions) ? (det.regressions as unknown[]).map(String) : k.regressions;
          reload("candidate");
          if (!(await confirmAction({ title: "Apply an unverified candidate?", confirmLabel: "Apply anyway",
            message: `Nothing shows that this candidate works on the current cases${why.length ? `: ${why.join("; ")}` : ""}.`
              + `${regs.length ? ` Cases that passed before and no longer pass on it (fail, error or unknown): ${regs.map(caseTitle).join(", ")}.` : ""}`
              + " Evaluate it first to verify it, or apply it at your own risk." }))) return;
          acceptRisk = true;
          continue;
        }
        if (code === "stale_target") {
          const current = e instanceof ApiError ? (e.details?.current as { label?: string } | undefined) : undefined;
          reload("target", "candidate");
          const choice = await chooseAction({ title: "The design changed", message: `${target.title} changed since this candidate was made (now ${current?.label ?? "a newer version"}). It cannot be applied. Evaluate the current version and improve from there.`,
            actions: [{ key: "evaluate", label: "Evaluate the current version" }] });
          // a judged criterion is scored by the chosen agent: its pending choice is saved first
          if (choice === "evaluate") {
            const s = await agentAction((a) => act("Evaluate", (rid) => c.evaluate(tid, {}, rid, a), ["session"], { evaluate: tid, agent: a }));
            if (s) go("evaluate", { session: s.id });
          }
          return;
        }
        setMsg({ text: `Apply failed — ${errText(e)}`, error: true });
        return;
      } finally { if (live.current) setBusy(null); }
    }
  }, [target, tid, subject.kind, c, ids, reload, beforeApply, onApplied, act, go, agentAction, caseTitle]);

  const tabKey = (e: React.KeyboardEvent, i: number) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = VIEWS[(i + d + VIEWS.length) % VIEWS.length];
    setView(next.id);
    document.getElementById(`${test}-tab-${next.id}`)?.focus();
  };

  if (!target) return <section className="vi-panel" aria-label="Validate & Improve" data-testid={test} data-target={key} data-kind={subject.kind} data-state={openError ? "error" : "opening"}>
    <div className="agentsys-empty as-start">
      {openError ? <>
        <strong>Validate &amp; Improve could not open {subject.name}</strong>
        <span className="muted" role="alert" data-testid={`${test}-open-error`}>{openError}</span>
        <button className="btn primary" onClick={() => setAttempt((n) => n + 1)} data-testid={`${test}-open-retry`}>Try again</button>
      </> : <span data-testid={`${test}-opening`}>Opening Validate &amp; Improve…</span>}
    </div>
  </section>;

  const readOnly = target.exists ? null : `${target.title} no longer exists: its cases and history are read-only.`;
  const best = bestOf(candidates, target.lastSession?.bestCandidateId);
  const custom = !!target.agent.custom;
  const settings = target.agent.settings;
  const providers = target.agent.providers;
  // field by field: the target's own CLI and/or instructions, or the preferences (a saved CLI this host does not
  // enable is skipped: the server's settings are the inherited ones then)
  const src = agentSources(target.agent);
  const savedProvider = src.saved.provider ?? "";
  const savedOff = src.cliOff;
  const ownSettings = src.own;
  const configured = target.agent.configuredProvider || "";
  // what the next agent action runs with: the target's settings (with an unsaved change of its saved CLI: "" is the
  // configured default with its default model and level), then the one-off choice over them (a cleared agent: the
  // configured default, without the inherited model and level)
  const unsaved = src.hasCli && cli ? (cli.provider === "" ? { provider: configured, model: "", variant: "" }
    : providers.includes(cli.provider) ? { provider: cli.provider, model: cli.model.trim(), variant: cli.variant } : null) : null;
  const before: AgentConfig = { provider: settings.provider, model: settings.model, variant: settings.variant, instructions: settings.instructions ?? "", ...unsaved };
  const oneOff = Object.keys(agent).length > 0;
  const fieldSources = { provider: src.cli, model: src.cli, variant: src.cli, instructions: src.instructions };
  const baseSource = ownSettings ? "target" : "preferences";
  const overrides: ("provider" | "model" | "variant" | "instructions")[] = [
    ...(src.cli === "target" ? ["provider", "model", "variant"] as const : []), ...(src.instructions === "target" ? ["instructions"] as const : [])];
  const effective: AgentConfig = oneOff
    ? resolveAction(null, "studio", agent, true, { below: resolvedOf(before, fieldSources), configured }).value
    : before;
  const agentSource = oneOff ? "action" : baseSource;
  const agentProblem = !effective.provider ? "Choose the agent CLI that answers."
    : target.agent.providers.length && !target.agent.providers.includes(effective.provider) ? `${effective.provider} cannot answer here: choose another agent.` : null;
  const ctx: Ctx = { c, target, cases, candidates, sessions, agentAction, agentOnce: oneOff ? effective : null, agentNow: before, openSession, readOnly, busy, act, ids, reload, ticks, shown, go, focus, apply, caseTitle, setMsg, test, key };
  const pane = (id: View) => ({ id: `${test}-pane-${id}`, role: "tabpanel", "aria-labelledby": `${test}-tab-${id}`, className: "vi-pane", hidden: view !== id, "data-testid": `${test}-pane-${id}` });
  return (
    <ViContext.Provider value={ctx}>
    <section className="vi-panel" aria-label="Validate & Improve" data-testid={test} data-target={key} data-target-id={target.id} data-kind={subject.kind} data-view={view}
      data-shown={shown ? "true" : "false"} data-state="open" data-busy={busy ? "true" : "false"}>
      <div className="vi-head">
        <strong>Validate &amp; Improve</strong>
        <span className="small muted" data-testid={`${test}-target`}>{targetKindLabel(subject)} · {target.title || subject.name} · <span data-testid={`${test}-version`} data-version={target.current.version}>{target.current.label}</span></span>
        <span className="vi-cli" data-testid={`${test}-agent`} data-custom={custom ? "true" : "false"}>
          <span className="small">Answered by</span>
          <AgentPicker feature="studio" singleOnly value={agent} onChange={setAgent} disabled={!!readOnly}
            base={{ config: before, source: fieldSources, configured, label: ownSettings ? "this target's saved settings" : "your preferences", overrides, owner: "This target" }} />
          {src.hasCli && <ValidateCli providers={target.agent.providers} configured={configured} value={shownCli} onChange={setCli} disabled={!!readOnly || !target.agent.providers.length} test={`${test}-cli`} />}
          {custom && <button type="button" className="btn small" disabled={!!readOnly || !!busy} onClick={() => void resetCli()} data-testid={`${test}-agent-reset`}
            title="Forget the agent saved for this target: it follows your agent preferences again">Use preferences</button>}
        </span>
      </div>
      <div className="small muted vi-agent-effective" data-testid={`${test}-agent-effective`} data-source={agentSource}
        data-cli-source={oneOff ? "" : src.cli} data-instructions-source={oneOff ? "" : src.instructions}
        data-provider={effective.provider ?? ""} data-model={effective.model ?? ""} data-variant={effective.variant ?? ""} data-instructions={effective.instructions ? "true" : "false"}>
        Next agent action runs with {effective.provider ? <AgentReceipt config={effective} /> : "no agent yet"}
        {" "}({agentSource === "action" ? "your choice for the next action only" : sourcesText(src)})
        {savedOff && <span className="error-text" data-testid={`${test}-agent-saved-off`}> · the saved {savedProvider} is not enabled here, so your agent preferences apply</span>}
        {agentProblem && <span className="error-text" data-testid={`${test}-agent-problem`}> · {agentProblem}</span>}
      </div>
      {readOnly && <div className="banner warn small vi-note" role="status" data-testid={`${test}-gone`}>{readOnly}</div>}
      {target.current.draftPending && <div className="banner small vi-note" data-testid={`${test}-draft`}>There are unsaved edits: cases run on the saved version ({target.current.label}), and applying a candidate asks before it replaces the draft.</div>}
      {!target.agent.available && <div className="banner warn small vi-note" data-testid={`${test}-agent-off`}>No agent can answer here{target.agent.reason ? `: ${target.agent.reason}` : "."}</div>}
      {(!target.execution.available || target.execution.reason || target.execution.notes.length > 0) && <div className={`banner small vi-note${target.execution.available ? "" : " warn"}`} data-testid={`${test}-execution`} data-available={target.execution.available ? "true" : "false"}>
        <span>{target.execution.available ? "" : "Cases cannot be run here. "}{target.execution.reason}{target.execution.notes.map((n) => <span key={n}> {n}</span>)}</span>
      </div>}
      <div className="vi-candidate small" data-testid={`${test}-candidate`} data-state={best?.state ?? "none"} data-candidate={best?.id ?? ""}>
        {best ? <>
          <StateBadge s={best.state} />
          <span className="vi-candidate-text"><b>{best.summary || "Candidate"}</b> · from {best.base.label}
            {best.fixed.length > 0 && ` · fixes ${best.fixed.length}`}{best.regressions.length > 0 && <span className="error-text" title="Cases that passed before and no longer pass (fail, error or unknown)"> · {best.regressions.length} regression{best.regressions.length === 1 ? "" : "s"}</span>}
            {best.base.digest !== target.current.digest && <span className="error-text"> · the design changed since</span>}</span>
          <span className="spacer" />
          <button className="btn small" onClick={() => go("improve", { candidate: best.id })} data-testid={`${test}-candidate-review`}>Review</button>
          <button className="btn small primary" disabled={!!readOnly || !!busy || best.state === "applying"} onClick={() => void apply(best)} data-testid={`${test}-apply`}
            title={best.state === "applying" ? "It is being applied now" : "Make this candidate the saved design"}>Apply…</button>
        </> : <span className="muted">No candidate yet. Fixes go to a separate candidate copy; this {targetKindLabel(subject).toLowerCase()} changes only when you apply one.</span>}
      </div>
      {msg && <div className={`small ${msg.error ? "error-text" : "muted"}`} role={msg.error ? "alert" : "status"} data-testid={`${test}-msg`} data-error={msg.error ? "true" : "false"}>
        {msg.text} <button className="link-btn" onClick={() => setMsg(null)} aria-label="Dismiss">✕</button></div>}
      <div role="tablist" aria-label="Validate & Improve views" className="vi-tabs">
        {VIEWS.map((v, i) => <button key={v.id} id={`${test}-tab-${v.id}`} role="tab" type="button" className="btn small" aria-selected={view === v.id}
          aria-controls={`${test}-pane-${v.id}`} tabIndex={view === v.id ? 0 : -1} title={v.hint} onClick={() => go(v.id)} onKeyDown={(e) => tabKey(e, i)}
          data-testid={`${test}-tab-${v.id}`}>{v.label}{v.id === "cases" ? ` (${cases.length})` : ""}</button>)}
      </div>
      <div className="small muted vi-hint">{VIEWS.find((v) => v.id === view)?.hint}</div>
      <div className="vi-body">
        <div {...pane("discuss")}><ValidateDiscuss active={shown && view === "discuss"} /></div>
        <div {...pane("cases")}><ValidateCases kind={subject.kind} workflow={subject.kind === "workflow" ? subject.workflow : null} /></div>
        <div {...pane("evaluate")}><ValidateEvaluate active={shown && view === "evaluate"} /></div>
        <div {...pane("improve")}><ValidateImprove active={shown && view === "improve"} /></div>
        <div {...pane("history")}><ValidateHistory active={shown && view === "history"} /></div>
      </div>
    </section>
    </ViContext.Provider>
  );
}
