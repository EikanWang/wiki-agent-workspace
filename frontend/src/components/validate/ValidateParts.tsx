/* Small pieces of the Validate & Improve panel: verdict and state badges, a score with its per-case results (error and
   unknown are never shown as a fail, fixture results carry a FIXTURE badge), gaps, and the panel's shared context. */
import { createContext, useContext } from "react";
import type { ApiError } from "../../api";
import { type AgentConfig, AgentReceipt } from "../AgentPreferences";
import type { Case, CandidateState, CandidateSummary, CaseResult, Client, Criterion, Gap, Score, SessionSummary, Target, Verdict } from "./validateApi";
import { STATE_LABEL, tally } from "./validateApi";

export type View = "discuss" | "cases" | "evaluate" | "improve" | "history";
export type What = "message" | "case" | "session" | "candidate" | "target" | "history";
export interface Ctx {
  c: Client; target: Target; cases: Case[]; candidates: CandidateSummary[];
  /** the target's sessions, newest first (null: not read yet); read once here for every view */
  sessions: SessionSummary[] | null;
  /** an agent action (send, retry, evaluate, start, evaluate a candidate): a pending change of the target's saved CLI is
      saved first (it could not be: nothing is sent, undefined); `fn` gets the one-off agent choice of the header
      (undefined: none, the target's settings apply), which is cleared once the action was accepted */
  agentAction: <T>(fn: (agent: AgentConfig | undefined) => Promise<T | undefined>) => Promise<T | undefined>;
  /** what an action runs with because of the header's one-off choice (over the target's settings); null: none made */
  agentOnce: AgentConfig | null;
  /** what an action without a one-off choice runs with now (the target's settings) */
  agentNow: AgentConfig;
  /** shows a session where it belongs (an evaluation on Evaluate, the others on Improve), read by its ID when it is
      older than the listed ones */
  openSession: (sid: string) => Promise<void>;
  /** nothing can be changed (the workflow or force was deleted) */
  readOnly: string | null;
  /** a change of this kind is being sent */
  busy: string | null;
  /** run a change, show its failure (returns undefined then) and reload what it touched; `fn` gets the request id,
      kept for the same label and body until it succeeds (a retry after a lost answer is not applied twice) */
  act: <T>(label: string, fn: (rid: string) => Promise<T>, reload?: What[], body?: unknown) => Promise<T | undefined>;
  ids: (kind: string, body: unknown) => { id: string; done: () => void };
  reload: (...what: What[]) => void;
  /** bumped by every change of that kind (a reload is due) */
  ticks: Record<What, number>;
  shown: boolean;
  go: (view: View, focus?: { session?: string; candidate?: string; message?: string; case?: string }) => void;
  focus: { session?: string; candidate?: string; message?: string; case?: string; at: number } | null;
  apply: (k: CandidateSummary) => Promise<void>;
  caseTitle: (id: string) => string;
  setMsg: (m: { text: string; error?: boolean } | null) => void;
  test: string;
  /** the panel's own key (targetKey) for state kept in the browser */
  key: string;
}
export const ViContext = createContext<Ctx | null>(null);
export const useVi = (): Ctx => {
  const v = useContext(ViContext);
  if (!v) throw new Error("Validate & Improve context missing");
  return v;
};

export const codeOf = (e: unknown): string | null => (e && typeof e === "object" && "code" in e ? String((e as ApiError).code) : null);

const VERDICT_LABEL: Record<Verdict, string> = { pass: "Pass", fail: "Fail", error: "Error", unknown: "Unknown" };
const VERDICT_HINT: Record<Verdict, string> = {
  pass: "Every criterion passed", fail: "At least one criterion failed",
  error: "The case could not be run or scored: this is not a pass", unknown: "There was not enough evidence to decide: this is not a pass",
};
export function VerdictBadge({ v, test }: { v: Verdict | "pass" | "fail" | "unknown"; test?: string }) {
  return <span className={`vi-badge vi-v-${v}`} title={VERDICT_HINT[v]} data-testid={test} data-verdict={v}>{VERDICT_LABEL[v]}</span>;
}
export const HoldoutBadge = () => <span className="vi-badge vi-holdout" title="Never shown to the discussing or fixing agent; only scored in baselines and final checks (a separate judge turn scoring its judged criteria sees it alone)" data-testid="vi-holdout">Holdout</span>;
export const FixtureBadge = () => <span className="vi-badge vi-fixture" title="A fixture run: the data is synthetic" data-testid="vi-fixture">FIXTURE</span>;
export function StateBadge({ s }: { s: CandidateState }) {
  return <span className={`vi-badge vi-s-${s}`} data-testid="vi-candidate-state" data-state={s}>{STATE_LABEL[s]}</span>;
}

export function Gaps({ gaps, caseTitle }: { gaps: Gap[]; caseTitle: (id: string) => string }) {
  if (!gaps.length) return null;
  return <ul className="vi-gaps" data-testid="vi-gaps">{gaps.map((g) => <li key={g.id} data-severity={g.severity}>
    <span className={`vi-badge vi-sev-${g.severity}`}>{g.severity}</span> <b>{g.title}</b>
    {g.detail && <div className="small">{g.detail}</div>}
    {g.caseIds.length > 0 && <div className="small muted">Cases: {g.caseIds.map(caseTitle).join(", ")}</div>}
  </li>)}</ul>;
}

export function ResultRow({ r, caseTitle }: { r: CaseResult; caseTitle: (id: string) => string }) {
  return <details className="vi-result" data-testid="vi-result" data-case={r.caseId} data-verdict={r.verdict}>
    <summary>
      <VerdictBadge v={r.verdict} test="vi-result-verdict" /> {caseTitle(r.caseId)} {r.holdout && <HoldoutBadge />} {r.synthetic && <FixtureBadge />}
      <span className="small muted"> · {r.subject === "candidate" ? "candidate" : "current version"}{r.execution.status ? ` · run ${r.execution.status}` : ""}{r.execution.seconds !== null && r.execution.seconds !== undefined ? ` · ${r.execution.seconds.toFixed(1)} s` : ""}</span>
    </summary>
    {r.execution.error && <div className="small error-text">{r.execution.error}</div>}
    {r.exit && <div className="small muted">exit <code>{r.exit}</code></div>}
    {r.errors && r.errors.length > 0 && <ul className="small error-text vi-criteria-results">{r.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
    <ul className="vi-criteria-results">{r.criteria.map((c) => <li key={c.id} data-criterion={c.id} data-verdict={c.verdict}>
      <VerdictBadge v={c.verdict} /> <code>{c.id}</code> <span className="small muted">{c.basis === "agent" ? "judged by the agent" : "checked"}</span> {c.detail && <span className="small">{c.detail}</span>}
    </li>)}</ul>
    {r.agent && r.criteria.some((c) => c.basis === "agent") && <div className="small muted" data-testid="vi-result-judge">Judged with <AgentReceipt config={r.agent} /></div>}
    {r.output !== undefined && r.output !== null && <details className="small"><summary>Output</summary><pre className="as-pre vi-json">{JSON.stringify(r.output, null, 2)}</pre></details>}
    <div className="small muted">{r.execution.kind ?? ""}{r.execution.runId ? <> · run <code>{r.execution.runId}</code></> : ""} · version <code>{r.version}</code></div>
  </details>;
}

export function ScoreView({ score, title, caseTitle, test }: { score: Score | null; title: string; caseTitle: (id: string) => string; test?: string }) {
  if (!score) return null;
  return <div className="vi-score" data-testid={test ?? "vi-score"}>
    <div className="small"><b>{title}</b> · training {tally(score.training)} · holdouts {tally(score.holdout)}</div>
    {score.results.map((r) => <ResultRow key={r.id} r={r} caseTitle={caseTitle} />)}
  </div>;
}

/** A value of a diff or a criterion as short text. */
export const show = (v: unknown): string => (v === undefined ? "—" : typeof v === "string" ? v : JSON.stringify(v));

const isJson = (t: string): boolean => { try { JSON.parse(t); return true; } catch { return false; } };
/** An expected value as typed: JSON when it reads as JSON (3, true, null, "3", [1]), otherwise the text itself. */
export const parseValue = (t: string): unknown => { try { return JSON.parse(t); } catch { return t; } };
/** The text that parses back to `v`: a string that would read as another JSON value is shown quoted. */
export const valueText = (v: unknown): string => v === undefined ? "" : typeof v === "string" ? (isJson(v) ? JSON.stringify(v) : v) : JSON.stringify(v);


export const criterionText = (c: Criterion): string => {
  switch (c.kind) {
    case "status": return `status is ${show(c.expected)}`;
    case "exit": return `exit is ${show(c.expected)}`;
    case "output": return `${c.path ?? "?"} ${c.op ?? "equals"}${c.op === "exists" ? "" : ` ${c.op === "matches" || c.expected === undefined ? show(c.expected) : JSON.stringify(c.expected)}`}`;
    case "no-errors": return "no errors";
    case "judge": return `judged: ${c.text ?? ""}`;
    case "max-usage": return `${c.metric ?? "calls"} ≤ ${c.limit ?? "?"}`;
    default: return String((c as Criterion).kind);
  }
};
