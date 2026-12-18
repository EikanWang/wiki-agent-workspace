/* Validate & Improve (/api/v1/improve, contract v1): what the panel is about (a project workflow, a task force or a
   shared versioned workflow) and every record the server keeps about it. Studio targets send the store principal's
   token as every Studio request does; a shared workflow uses the app's own sign-in only. Every value shown comes from
   the server: the panel never scores a case or decides a verdict itself. */
import { api } from "../../api";
import { requestId, studioHeaders } from "../agentStudioApi";
import type { AgentConfig, AgentReceiptConfig } from "../AgentPreferences";

export type ValidateTarget =
  /** a workflow of a Studio project (its definition id) */
  | { kind: "studio-workflow"; store: string; project: string; definition: string; name: string }
  /** a task force of a Studio project */
  | { kind: "task-force"; store: string; project: string; force: string; name: string }
  /** a shared, standalone versioned workflow (Studio → Workflows) */
  | { kind: "workflow"; workflow: string; name: string };

/** One stable key per target: its view and unsent text are never shown for another one. */
export const targetKey = (t: ValidateTarget): string =>
  t.kind === "workflow" ? `wf:${t.workflow}` : t.kind === "task-force" ? `tf:${t.store}|${t.project}|${t.force}` : `sw:${t.store}|${t.project}|${t.definition}`;

export const targetKindLabel = (t: ValidateTarget | TargetRef): string =>
  t.kind === "task-force" ? "Task force" : t.kind === "workflow" ? "Shared workflow" : "Project workflow";

export type TargetRef =
  | { kind: "studio-workflow"; store: string; project: string; defId: string }
  | { kind: "task-force"; store: string; project: string; forceId: string }
  | { kind: "workflow"; wfId: string };
export const refOf = (t: ValidateTarget): TargetRef =>
  t.kind === "workflow" ? { kind: "workflow", wfId: t.workflow }
    : t.kind === "task-force" ? { kind: "task-force", store: t.store, project: t.project, forceId: t.force }
      : { kind: "studio-workflow", store: t.store, project: t.project, defId: t.definition };

/** How far the agent goes on its own: talk only, propose each fix for approval, or iterate up to a bound. */
export type ImproveMode = "discuss" | "assisted" | "autopilot";
export const MODES: { id: ImproveMode; label: string; hint: string }[] = [
  { id: "discuss", label: "Discuss", hint: "The agent analyses the failing cases and proposes one change; nothing is run on it until you evaluate it" },
  { id: "assisted", label: "Assisted", hint: "After each round the agent waits: you add guidance and continue, or stop" },
  { id: "autopilot", label: "Autopilot", hint: "The agent fixes and re-runs the cases on its own until they pass, it stops making progress or the round limit is reached" },
];
export const MAX_ITERATIONS = 5;

export type Verdict = "pass" | "fail" | "error" | "unknown";
export type ExecKind = "studio-run" | "workflow-fixture" | "workflow-native" | "force-plan" | "none";
export interface Version {
  version: string | null; digest: string | null; label: string; draftPending?: boolean;
  /** the pending draft as it is now: an apply that replaces it names it, so a draft changed since is not replaced */
  draftToken?: string | null;
}
/** The agent CLI, model, reasoning level (and the extra instructions) an agent turn uses. */
export interface AgentSettings { provider: string; model: string; variant: string; instructions?: string }
/** What an agent turn ran with (kept on its message, session or judged result: never changed afterwards). */
export type AgentUsed = AgentReceiptConfig | null;
export interface Schedule {
  enabled: boolean; everyHours: number; mode: "evaluate" | "discuss" | "autopilot"; maxIterations: number;
  nextAt: number | null; lastAt: number | null; lastSessionId: string | null; lastSkip: string | null;
}
export interface SessionSummary {
  id: string; mode: SessionMode; trigger: "user" | "schedule"; status: SessionStatus; iteration: number; maxIterations: number;
  outcome: Outcome | null; bestCandidateId: string | null; created: number; finished: number | null;
  /** the agent fixed when the session was created (every turn until its end, continues included) */
  agent?: AgentUsed;
}
export interface Target {
  id: string; ref: TargetRef; title: string; exists: boolean;
  current: Version & { draftPending: boolean };
  execution: { available: boolean; kind: ExecKind; reason: string | null; notes: string[] };
  /** `settings`: what the next turn uses (the agent preferences, then the target's own saved CLI and instructions,
      `saved`, when `custom`; a saved CLI this host does not enable is skipped); `configuredProvider`: what an action's
      cleared agent (`provider: ""`) runs with; `scheduleSettings`: what a scheduled check runs with (the preferences
      of the schedule's own workspace) */
  agent: { available: boolean; reason: string | null; providers: string[]; settings: AgentSettings; custom?: boolean; saved?: Partial<AgentSettings>;
    configuredProvider?: string; scheduleSettings?: AgentSettings | null };
  counts: { cases: number; holdouts: number; messages: number; sessions: number };
  lastSession: SessionSummary | null; schedule: Schedule | null; created: number; updated: number;
}
/** Where the target's settings come from, by field presence in its saved settings: its own agent CLI (provider ""
    included: the configured default with its default model and level; one this host does not enable is skipped,
    `cliOff`) and its own instructions ("" included: none, over the preferences' ones). */
export function agentSources(agent: Target["agent"]) {
  const saved = agent.custom ? agent.saved ?? agent.settings : {};
  const hasCli = typeof saved.provider === "string";
  const cliOff = hasCli && !!saved.provider && !agent.providers.includes(saved.provider!);
  const cli: "target" | "preferences" = hasCli && !cliOff ? "target" : "preferences";
  const instructions: "target" | "preferences" = typeof saved.instructions === "string" ? "target" : "preferences";
  return { saved, hasCli, cliOff, cli, instructions, own: cli === "target" || instructions === "target" };
}
/** "saved for this target", "your agent preferences" or both, by field */
export function sourcesText(s: { cli: string; instructions: string }, prefs = "your agent preferences") {
  if (s.cli === s.instructions) return s.cli === "target" ? "saved for this target" : prefs;
  return s.cli === "target" ? `agent saved for this target, instructions from ${prefs}` : `agent from ${prefs}, instructions saved for this target`;
}
export interface Gap { id: string; title: string; detail: string; caseIds: string[]; severity: "high" | "medium" | "low" }

export type CriterionKind = "status" | "exit" | "output" | "no-errors" | "judge" | "max-usage";
export type OutputOp = "equals" | "contains" | "exists" | "matches" | "gte" | "lte";
export interface Criterion {
  id: string; kind: CriterionKind;
  expected?: unknown; path?: string; op?: OutputOp; text?: string; metric?: "calls" | "tokens" | "seconds"; limit?: number;
}
export interface CaseDraft { title: string; input: Record<string, unknown>; criteria: Criterion[]; holdout: boolean; enabled: boolean; notes: string }
export interface CaseResult {
  id: string; caseId: string; holdout: boolean; subject: "baseline" | "candidate"; candidateId: string | null; version: string; digest: string;
  execution: { kind?: ExecKind; runId?: string | null; status?: string | null; seconds?: number | null; error?: string | null };
  verdict: Verdict; exit?: string | null; errors?: string[]; output?: unknown; usage?: Record<string, number>;
  criteria: { id: string; verdict: "pass" | "fail" | "unknown"; basis: "deterministic" | "agent"; detail: string }[];
  synthetic: boolean; created: number;
  /** the agent that judged its judged criteria */
  agent?: AgentUsed;
}
export interface Case extends CaseDraft {
  id: string; generation: number;
  source: { kind: "user" | "agent" | "run"; messageId?: string; runId?: string; observed?: unknown };
  last: CaseResult | null; created: number; updated: number;
}
export interface Message {
  id: string; seq: number; role: "user" | "agent" | "system"; mode: "discuss" | "find-gaps" | "session";
  status: "done" | "pending" | "failed"; text: string; error: string | null;
  gaps: Gap[]; suggestedCases: CaseDraft[]; sessionId: string | null; agent: AgentUsed; created: number;
}

export type SessionMode = "evaluate" | ImproveMode;
export type SessionStatus = "queued" | "running" | "awaiting_user" | "completed" | "stopped" | "failed" | "stale";
export const ACTIVE_SESSION = new Set<SessionStatus>(["queued", "running", "awaiting_user"]);
export interface Tally { pass: number; fail: number; error: number; unknown: number; total: number }
export interface Score { training: Tally; holdout: Tally; results: CaseResult[] }
export interface Outcome { verdict: "improved" | "no-improvement" | "regressed" | "invalid" | "evaluated" | "error"; summary: string }
export interface Iteration { n: number; status: "done" | "running" | "invalid" | "failed"; messageId: string | null; gaps: Gap[]; candidateId: string | null; score: Score | null; note: string }
export interface Session {
  id: string; targetId: string; mode: SessionMode; trigger: "user" | "schedule"; status: SessionStatus;
  phase: "baseline" | "analysing" | "candidate" | "executing" | "final" | null;
  progress: { done: number; total: number }; maxIterations: number; iteration: number;
  base: Version; caseIds: string[]; holdoutIds: string[]; baseline: Score | null; iterations: Iteration[];
  bestCandidateId: string | null; outcome: Outcome | null; error: string | null; created: number; updated: number; finished: number | null;
  /** an evaluation of one stored candidate (its results are on the candidate: score, final, fixed, regressions) */
  candidateId?: string | null; goal?: string;
  /** the final check this session recorded (training and holdouts), as it was then: a candidate's own `final` is
      replaced by its latest evaluation */
  final?: Score | null;
  /** the agent fixed when the session was created (every turn until its end, continues included) */
  agent?: AgentUsed;
}
export type CandidateState = "proposed" | "invalid" | "evaluated" | "recommended" | "regressed" | "applying" | "applied" | "stale" | "discarded";
/** A candidate as the list returns it (GET …/candidates leaves out the rationale, gaps, diff and diagnostics). */
export interface CandidateSummary {
  id: string; sessionId: string | null; iteration: number; state: CandidateState; base: Version; digest: string;
  summary: string; score: Score | null; final: Score | null; regressions: string[]; fixed: string[];
  /** cases that gave an error or an unknown verdict in its final check (not comparable) */
  unsure?: string[];
  /** whether it may be applied as verified now (a complete final check on the current version and cases) */
  verification?: { verified: boolean; reasons: string[] };
  applied: null | { at: number; version: string | null; label: string | null; acceptedRisk?: boolean }; created: number;
}
export interface Candidate extends CandidateSummary {
  targetId: string; rationale: string; gaps: Gap[];
  diff: { path: string; op: "change" | "add" | "remove"; before?: unknown; after?: unknown }[];
  diagnostics: { severity: "error" | "warning"; location: string; message: string }[];
  definition?: Record<string, unknown>;
}
export interface HistoryEntry { at: number; kind: "session" | "applied" | "case" | "schedule" | "stale"; sessionId?: string; candidateId?: string; caseId?: string; summary: string; version?: string }
export interface Applied { candidate: Candidate; applied: Version; target: Target }

const cap = encodeURIComponent;
/** A one-off agent choice for this request only (none: the target's settings). */
const withAgent = (agent?: AgentConfig) => (agent && Object.keys(agent).length ? { agent } : {});
/** One client per target kind: Studio targets carry the principal's token. */
export function client(studio: boolean) {
  const opts = () => ({ headers: studio ? studioHeaders() : undefined });
  const call = <T,>(method: string, path: string, body?: unknown) => api<T>(method, `/improve${path}`, body, opts());
  const t = (id: string) => `/targets/${cap(id)}`;
  return {
    open: (ref: TargetRef, rid: string) => call<Target>("POST", "/targets", { ref, requestId: rid }),
    target: (id: string) => call<Target>("GET", t(id)),
    /** the target's own saved CLI; `{}`: none, the agent preferences apply again */
    setAgent: (id: string, a: AgentSettings | Record<string, never>, rid: string) => call<Target>("PUT", `${t(id)}/agent`, { ...a, requestId: rid }),
    /** the latest messages (at most 500), or those before seq `before` (paging back), or (`after`) the first `limit`
        after a seq; `more`: older ones exist */
    messages: (id: string, before?: number, from?: { after: number; limit?: number }) => {
      const q = new URLSearchParams();
      if (before !== undefined) q.set("before", String(before));
      if (from) { q.set("after", String(from.after)); if (from.limit !== undefined) q.set("limit", String(from.limit)); }
      const qs = q.toString();
      return call<{ messages: Message[]; more: boolean; pending: boolean }>("GET", `${t(id)}/messages${qs ? `?${qs}` : ""}`);
    },
    send: (id: string, text: string, mode: "discuss" | "find-gaps", rid: string, agent?: AgentConfig) =>
      call<{ user: Message; reply: Message }>("POST", `${t(id)}/messages`, { text, mode, ...withAgent(agent), requestId: rid }),
    retry: (message: string, rid: string, agent?: AgentConfig) => call<Message>("POST", `/messages/${cap(message)}/retry`, { ...withAgent(agent), requestId: rid }),
    cases: (id: string) => call<{ cases: Case[] }>("GET", `${t(id)}/cases`).then((r) => r.cases),
    addCase: (id: string, body: CaseDraft | { fromMessage: string; index: number; holdout?: boolean } | { fromRun: string; title?: string; holdout?: boolean }, rid: string) =>
      call<Case>("POST", `${t(id)}/cases`, { ...body, requestId: rid }),
    editCase: (c: string, body: Partial<CaseDraft> & { generation: number }, rid: string) => call<Case>("PUT", `/cases/${cap(c)}`, { ...body, requestId: rid }),
    deleteCase: (c: string) => call<{ ok: true }>("DELETE", `/cases/${cap(c)}`),
    caseResults: (c: string) => call<{ results: CaseResult[] }>("GET", `/cases/${cap(c)}/results?limit=20`).then((r) => r.results),
    evaluate: (id: string, body: { caseIds?: string[]; includeHoldouts?: boolean }, rid: string, agent?: AgentConfig) =>
      call<Session>("POST", `${t(id)}/evaluate`, { ...body, ...withAgent(agent), requestId: rid }),
    startSession: (id: string, body: { mode: ImproveMode; maxIterations: number; caseIds: string[] | null; goal: string }, rid: string, agent?: AgentConfig) =>
      call<Session>("POST", `${t(id)}/sessions`, { ...body, ...withAgent(agent), requestId: rid }),
    sessions: (id: string) => call<{ sessions: SessionSummary[] }>("GET", `${t(id)}/sessions`).then((r) => r.sessions),
    session: (s: string) => call<Session>("GET", `/sessions/${cap(s)}`),
    continueSession: (s: string, guidance: string, rid: string) => call<Session>("POST", `/sessions/${cap(s)}/continue`, { ...(guidance.trim() ? { guidance } : {}), requestId: rid }),
    stopSession: (s: string, rid: string) => call<Session>("POST", `/sessions/${cap(s)}/stop`, { requestId: rid }),
    candidates: (id: string) => call<{ candidates: CandidateSummary[] }>("GET", `${t(id)}/candidates`).then((r) => r.candidates),
    candidate: (k: string) => call<Candidate>("GET", `/candidates/${cap(k)}`),
    evaluateCandidate: (k: string, rid: string, agent?: AgentConfig) => call<Session>("POST", `/candidates/${cap(k)}/evaluate`, { ...withAgent(agent), requestId: rid }),
    apply: (k: string, body: { expectedDigest: string | null; overwriteDraft: boolean; draftToken?: string | null; acceptRisk?: boolean; note?: string }, rid: string) =>
      call<Applied>("POST", `/candidates/${cap(k)}/apply`, { ...body, requestId: rid }),
    discard: (k: string, rid: string) => call<Candidate>("POST", `/candidates/${cap(k)}/discard`, { requestId: rid }),
    history: (id: string) => call<{ entries: HistoryEntry[] }>("GET", `${t(id)}/history?limit=50`).then((r) => r.entries),
    setSchedule: (id: string, body: { enabled: boolean; everyHours: number; mode: Schedule["mode"]; maxIterations?: number }, rid: string) =>
      call<Target>("PUT", `${t(id)}/schedule`, { ...body, requestId: rid }),
    clearSchedule: (id: string) => call<Target>("DELETE", `${t(id)}/schedule`),
  };
}
export type Client = ReturnType<typeof client>;

/** One request id per kind of change while the same body is sent again (a retry after a lost answer is not applied
    twice); a different body is a new request. */
export function requestIds() {
  const last: Record<string, { body: string; id: string }> = {};
  return (kind: string, body: unknown) => {
    const key = JSON.stringify(body ?? null);
    const entry = last[kind]?.body === key ? last[kind] : { body: key, id: requestId(`vi-${kind}`) };
    last[kind] = entry;
    return { id: entry.id, done: () => { if (last[kind] === entry) delete last[kind]; } };
  };
}

export const when = (s: number | null | undefined): string => (s ? new Date(s * 1000).toLocaleString() : "");
export const tally = (t: Tally | undefined): string => (t && t.total ? `${t.pass}/${t.total} pass${t.fail ? ` · ${t.fail} fail` : ""}${t.error ? ` · ${t.error} error` : ""}${t.unknown ? ` · ${t.unknown} unknown` : ""}` : "none");
export const STATUS_LABEL: Record<SessionStatus, string> = {
  queued: "Queued", running: "Running", awaiting_user: "Waiting for you", completed: "Completed", stopped: "Stopped", failed: "Failed", stale: "Out of date",
};
export const MODE_LABEL: Record<SessionMode, string> = { evaluate: "Evaluate", discuss: "Discuss", assisted: "Assisted", autopilot: "Autopilot" };
export const STATE_LABEL: Record<CandidateState, string> = {
  proposed: "Proposed (not run)", invalid: "Invalid", evaluated: "Evaluated", recommended: "Recommended", regressed: "Regressed",
  applying: "Being applied", applied: "Applied", stale: "Out of date", discarded: "Discarded",
};
