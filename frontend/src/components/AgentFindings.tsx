import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnswerFormat, ApiError, get } from "../api";
import { useConversationFormat } from "../answerFormat";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { type MixedItem } from "./ComposerInputs";

/** Evidence-linked findings of the agent review (backend/app/evidence.py): review rounds, the evidence panel. */

export type Status = "observed" | "inferred" | "unverified";
export type Action = "block_merge" | "verify_before_merge" | "optional_improvement";

export interface Evidence {
  kind: "source" | "spec" | "runtime" | "test";
  label: string;
  supports: string;
  commit?: string | null;
  path?: string;
  start_line?: number;
  end_line?: number;
  reused?: { from: string; commit: string | null; reason: string };
  // spec
  name?: string; version?: string; clause?: string; url?: string | null; prohibits?: boolean;
  // runtime / test
  command?: string; artifact?: string; artifact_url?: string | null; environment?: string; inputs?: string; result?: string;
  ran?: boolean; observed?: boolean; expected?: string;
}
export interface Step { id: string; text: string; status: Status; claim: string; evidence: Evidence[]; note?: string }
export interface MappingEntry { field: string; value: string | null; spec_term: string; evidence: Evidence[]; status: Status }
export interface Contract {
  api: string; call: string; combination: string; applies: string; observed_behavior: string;
  spec: { name: string; version: string; clause: string; url: string | null; prohibits: boolean };
  spec_evidence: Evidence[]; entries: MappingEntry[];
  conclusion: "violation" | "allowed" | "mapping_needs_verification" | "clause_needs_confirmation";
}
export interface Dependency {
  name: string; kind: string; relies_on: string; contract: string; version: string; assumption: string; enforced_by: string;
  finding: "contract_gap" | "contract_violation" | "ok" | null; impact: string; status: Status; evidence: Evidence[];
}
export interface Finding {
  id: string; summary: string; status: Status; action: Action; conditions: string[]; verify: { check: string; would_change: string };
  steps: Step[]; evidence: Evidence[]; state: "open" | "resolved"; dependencies: Dependency[]; coverage: { examined: string[]; gaps: string[] };
  change_note: string; contract?: Contract; first_round?: string;
  fix?: { options: string[]; constraints: string[] };
  resolution?: { argument: string; commit: string; evidence: Evidence[]; basis: string; note?: string; covers?: string[]; test?: string;
    unchecked?: { id: string; text: string }[] };
  was?: { state?: string; action?: Action; status?: Status; summary?: string | null };
  carried?: boolean; carried_from?: string; carried_commit?: string;
}
export interface Round {
  id: string; created_at: string; target_commit: string; previous_round: string | null; previous_commit: string | null; summary: string;
  findings: Finding[]; warnings: string[]; source: string; handoff_commit: string | null;
  changes: { new: string[]; resolved: string[]; changed: string[]; unchanged: string[]; outstanding: string[]; reopened: string[] };
}
export interface Handoff { commit: string; received_at: string; source: string; tree_matches: boolean | null; warnings: string[]; handoff: { summary: string; unverified_scope: string[] } }
interface EvidenceData { rounds: Round[]; handoffs: Handoff[]; head_sha: string | null }
interface Snippet { commit: string; path: string; start_line: number; end_line: number; first_line: number; last_line: number; total_lines: number; lines: string[]; from: string }

export const STATUS_LABEL: Record<Status, string> = { observed: "Observed", inferred: "Inferred", unverified: "Needs verification" };
export const ACTION_LABEL: Record<Action, string> = { block_merge: "Block merge", verify_before_merge: "Verify before merge", optional_improvement: "Optional improvement" };
const CONCLUSION_LABEL: Record<Contract["conclusion"], string> = {
  violation: "Violation", allowed: "Allowed", mapping_needs_verification: "Mapping needs verification", clause_needs_confirmation: "Clause needs confirmation",
};
const DEP_LABEL = { contract_gap: "Contract gap", contract_violation: "Contract violation", ok: "Honors the contract" } as const;
const CONTEXT = 5;
const short = (sha: string | null | undefined) => (sha ? sha.slice(0, 12) : "?");
const sameCommit = (a?: string | null, b?: string | null) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));

/** One evidence item as the panel navigates them (across the steps and files of a finding). */
interface Item { ev: Evidence; step: Step | null; group: string }

function itemsOf(f: Finding): Item[] {
  const out: Item[] = [];
  for (const s of f.steps) for (const ev of s.evidence) out.push({ ev, step: s, group: `Step ${s.id}` });
  for (const ev of f.evidence) out.push({ ev, step: null, group: "Finding" });
  if (f.contract) {
    for (const ev of f.contract.spec_evidence) out.push({ ev, step: null, group: "Specification" });
    for (const e of f.contract.entries) for (const ev of e.evidence) out.push({ ev, step: null, group: `Mapping: ${e.field}` });
  }
  for (const d of f.dependencies) for (const ev of d.evidence) out.push({ ev, step: null, group: `Dependency: ${d.name}` });
  for (const ev of f.resolution?.evidence ?? []) out.push({ ev, step: null, group: "Resolution" });
  return out;
}

export function StatusBadge({ status }: { status: Status }) {
  return <span className={`ev-status ${status}`} data-testid="ev-status" data-status={status}>{STATUS_LABEL[status] ?? status}</span>;
}

/** What opens the findings window: the header button (all findings) or Details on an agent comment (one finding). */
export interface FindingsRequest { finding: string | null; from: HTMLElement | null; at: number }

/** The "Agent findings (N)" button of the PR tab and the window it opens: the review rounds and their findings, the
 * evidence panel. The agent's comments stay as they are; their details open here (Details → that finding). */
export default function AgentFindings({ apiBase, repo, number, reloadKey, canAsk, onAsk, request, onRequest }: {
  apiBase: string;
  repo: string;
  number: number;
  /** changes when an agent review finished (its findings become a round) */
  reloadKey: string;
  canAsk: boolean;
  onAsk: (quote: string, label: string, question: string, items?: MixedItem[], format?: AnswerFormat) => Promise<void>;
  /** the window is open (on that finding) while set */
  request: FindingsRequest | null;
  onRequest: (r: FindingsRequest | null) => void;
}) {
  const [data, setData] = useState<EvidenceData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [roundId, setRoundId] = useState<string | null>(null);
  const [panel, setPanel] = useState<{ finding: Finding; round: Round; index: number } | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const scrollBox = useRef<{ el: HTMLElement; top: number } | null>(null);
  const win = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState<Record<string, string>>({}); // finding id → the step last opened
  const [showOutstanding, setShowOutstanding] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await get<EvidenceData>(`${apiBase}/evidence`));
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [apiBase]);
  useEffect(() => { void load(); }, [load, reloadKey]);

  const rounds = data?.rounds ?? [];
  const latest = rounds[rounds.length - 1] ?? null;
  const round = rounds.find((r) => r.id === roundId) ?? latest;
  const isOpen = !!request;
  const focus = request?.finding ?? null;

  // opened on a finding (Details on a comment): the latest round, the finding scrolled to and marked
  useEffect(() => {
    if (!request) return;
    setPanel(null);
    if (request.finding) {
      setRoundId(null);
      if (latest?.changes.outstanding.includes(request.finding)) setShowOutstanding(true);
    }
    window.requestAnimationFrame(() => {
      const card = request.finding ? body.current?.querySelector<HTMLElement>(`[data-testid="ev-finding"][data-finding="${CSS.escape(request.finding)}"]`) : null;
      if (card) card.scrollIntoView({ block: "start" });
      else if (body.current) body.current.scrollTop = 0;
      (card ?? win.current)?.focus({ preventScroll: true });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request?.at]);

  const open = (finding: Finding, rnd: Round, index: number, from: HTMLElement | null) => {
    if (!panel) {
      trigger.current = from;
      const box = from?.closest(".ev-window-body") as HTMLElement | null;
      scrollBox.current = box ? { el: box, top: box.scrollTop } : null;
    }
    const it = itemsOf(finding)[index];
    if (it?.step) setSelected((s) => ({ ...s, [finding.id]: it.step!.id }));
    setPanel({ finding, round: rnd, index });
  };
  const closePanel = useCallback(() => {
    setPanel(null);
    const t = trigger.current;
    const sb = scrollBox.current;
    window.requestAnimationFrame(() => {
      if (sb) sb.el.scrollTop = sb.top; // the reading position in the window
      t?.focus({ preventScroll: true });
    });
  }, []);
  const closeWindow = useCallback(() => {
    const from = request?.from;
    setPanel(null);
    onRequest(null);
    window.requestAnimationFrame(() => from?.focus({ preventScroll: true })); // back to the comment or the button
  }, [request, onRequest]);

  const openCount = latest ? latest.findings.filter((f) => f.state === "open").length : 0;
  if (!data && !err) return null;
  if (data && rounds.length === 0) return null;
  const button = (
    <button className={`btn small ev-open ${isOpen ? "toggle on" : ""}`} aria-haspopup="dialog" aria-expanded={isOpen} data-testid="ev-open"
      onClick={(e) => (isOpen ? closeWindow() : onRequest({ finding: null, from: e.currentTarget, at: Date.now() }))}
      title="The agent review's findings: steps, evidence at the reviewed commit, review rounds">
      Agent findings{latest ? ` (${openCount})` : ""}
    </button>
  );
  if (!isOpen) return button;

  let content: React.ReactNode;
  if (!round) {
    content = <div className="small del" data-testid="ev-load-error">{err} <button className="btn small" onClick={() => void load()}>Retry</button></div>;
  } else {
    const head = data!.head_sha;
    const byId = new Map(round.findings.map((f) => [f.id, f]));
    const ch = round.changes;
    const ordered = [...ch.new, ...ch.reopened, ...ch.changed, ...ch.resolved, ...ch.unchanged].map((id) => byId.get(id)).filter(Boolean) as Finding[];
    const outstanding = ch.outstanding.map((id) => byId.get(id)).filter(Boolean) as Finding[];
    const changeOf = (id: string) => (ch.new.includes(id) ? "new" : ch.resolved.includes(id) ? "resolved" : ch.changed.includes(id) ? "changed"
      : ch.reopened.includes(id) ? "reopened" : ch.outstanding.includes(id) ? "outstanding" : null);
    const handoff = data!.handoffs.find((h) => sameCommit(h.commit, round.target_commit));
    const card = (f: Finding) => (
      <FindingCard key={f.id} f={f} round={round} change={round.previous_round ? changeOf(f.id) : null} repo={repo} number={number} canAsk={canAsk} onAsk={onAsk}
        focused={f.id === focus} selectedStep={selected[f.id] ?? null} onOpen={(i, el) => open(f, round, i, el)}
        activeIndex={panel && panel.finding.id === f.id && panel.round.id === round.id ? panel.index : null} />
    );
    content = (
      <>
        <div className="small muted" data-testid="ev-round-target">
          Round {round.id} reviewed <code data-testid="ev-target-commit">{short(round.target_commit)}</code>
          {round.previous_round && <> · compared with {round.previous_round} at <code>{short(round.previous_commit)}</code></>}
          {handoff ? <> · with the implementation handoff for this commit</> : round.handoff_commit ? null : <> · no implementation handoff</>}
        </div>
        {head && !sameCommit(head, round.target_commit) && (
          <div className="banner warn small ev-stale" data-testid="ev-stale">The PR head is now <code>{short(head)}</code>; this round's evidence is pinned to <code>{short(round.target_commit)}</code>. Run Agent review for the new commit.</div>
        )}
        {round.previous_round && (
          <div className="ev-changes small" data-testid="ev-changes">
            {ch.new.length > 0 && <span className="chip ev-chg new">{ch.new.length} new</span>}
            {ch.resolved.length > 0 && <span className="chip ev-chg resolved">{ch.resolved.length} resolved</span>}
            {ch.changed.length > 0 && <span className="chip ev-chg changed">{ch.changed.length} changed</span>}
            {ch.reopened.length > 0 && <span className="chip ev-chg changed">{ch.reopened.length} reopened</span>}
            {ch.outstanding.length > 0 && <span className="chip">{ch.outstanding.length} outstanding</span>}
          </div>
        )}
        {round.summary && <div className="small ev-round-summary">{round.summary}</div>}
        <div className="ev-list">{ordered.map(card)}</div>
        {outstanding.length > 0 && (
          <details className="ev-outstanding" data-testid="ev-outstanding" open={showOutstanding} onToggle={(e) => setShowOutstanding((e.currentTarget as HTMLDetailsElement).open)}>
            <summary className="small">Outstanding from earlier rounds ({outstanding.length})</summary>
            <div className="ev-list">{outstanding.map(card)}</div>
          </details>
        )}
        {round.warnings.length > 0 && (
          <details className="small muted ev-warnings" data-testid="ev-warnings">
            <summary>{round.warnings.length} correction(s) to the agent's output</summary>
            <ul>{round.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
          </details>
        )}
        {panel && <EvidencePanel apiBase={apiBase} finding={panel.finding} round={panel.round} index={panel.index} head={head}
          onIndex={(i) => open(panel.finding, panel.round, i, null)} onClose={closePanel} />}
      </>
    );
  }
  return (
    <>
      {button}
      {createPortal(
        <>
          <div className="ev-window-backdrop" onClick={closeWindow} aria-hidden />
          <div className="ev-window" role="dialog" aria-modal="true" aria-label="Agent findings" tabIndex={-1} ref={win} data-testid="ev-findings"
            onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); closeWindow(); } }}>
            <div className="ev-window-head">
              <h3>Agent findings</h3>
              {rounds.length > 1 && round && (
                <label className="small muted">Round{" "}
                  <select value={round.id} onChange={(e) => { setRoundId(e.target.value); setPanel(null); }} data-testid="ev-round-select">
                    {rounds.map((r) => <option key={r.id} value={r.id}>{r.id} · {short(r.target_commit)}</option>)}
                  </select>
                </label>
              )}
              <span className="spacer" />
              <button className="icon-btn" onClick={closeWindow} aria-label="Close agent findings (Esc)" data-testid="ev-findings-close">×</button>
            </div>
            <div className="ev-window-body" ref={body}>{content}</div>
          </div>
        </>,
        document.body,
      )}
    </>
  );
}

function FindingCard({ f, round, change, repo, number, canAsk, onAsk, onOpen, activeIndex, selectedStep, focused }: {
  f: Finding; round: Round; change: string | null; repo: string; number: number; canAsk: boolean; focused: boolean;
  onAsk: (quote: string, label: string, question: string, items?: MixedItem[], format?: AnswerFormat) => Promise<void>;
  onOpen: (index: number, el: HTMLElement) => void; activeIndex: number | null; selectedStep: string | null;
}) {
  const items = useMemo(() => itemsOf(f), [f]);
  const firstOf = (pred: (it: Item) => boolean) => items.findIndex(pred);
  const commit = f.carried ? f.carried_commit ?? round.target_commit : round.target_commit;
  const single = f.steps.length <= 1 && items.length > 0;
  const activeEv = activeIndex !== null ? items[activeIndex]?.ev : null;
  return (
    <article className={`ev-finding ${f.state} action-${f.action} ${focused ? "focused" : ""}`} data-testid="ev-finding" data-finding={f.id} data-change={change ?? ""}
      tabIndex={focused ? -1 : undefined} aria-current={focused || undefined}>
      <div className="ev-finding-top">
        <span className={`ev-action ${f.action}`} data-testid="ev-action">{f.state === "resolved" ? "Resolved" : ACTION_LABEL[f.action]}</span>
        <StatusBadge status={f.status} />
        {change === "new" && <span className="chip ev-chg new">New</span>}
        {change === "resolved" && <span className="chip ev-chg resolved" data-testid="ev-resolved">Resolved at {short(f.resolution?.commit)}</span>}
        {(change === "changed" || change === "reopened") && f.was && (
          <span className="chip ev-chg changed" data-testid="ev-changed">
            {change === "reopened" ? "Reopened" : "Changed"}{f.was.action && f.was.action !== f.action ? `: was ${ACTION_LABEL[f.was.action]}` : ""}
            {f.was.status && f.was.status !== f.status ? `${f.was.action && f.was.action !== f.action ? "," : ":"} was ${STATUS_LABEL[f.was.status]}` : ""}
          </span>
        )}
        {f.carried && <span className="chip" data-testid="ev-carried">From {f.carried_from} at {short(f.carried_commit)}</span>}
        <span className="muted small ev-id">{f.id}</span>
      </div>
      {single ? (
        <button className="ev-summary link-like" onClick={(e) => onOpen(0, e.currentTarget)} data-testid="ev-summary" aria-label={`${f.summary} — open its evidence`}>{f.summary}</button>
      ) : <div className="ev-summary" data-testid="ev-summary">{f.summary}</div>}
      {f.conditions.length > 0 && <div className="small ev-conditions" data-testid="ev-conditions">{f.conditions.map((c, i) => <span key={i} className="ev-condition">{c}</span>)}</div>}
      {f.action === "verify_before_merge" && f.state !== "resolved" && (f.verify.check || f.verify.would_change) && (
        <div className="small ev-verify" data-testid="ev-verify"><b>Check:</b> {f.verify.check || "—"}{f.verify.would_change && <> <b>Would change the recommendation:</b> {f.verify.would_change}</>}</div>
      )}
      {f.state !== "resolved" && (f.fix?.options.length ?? 0) > 0 && (
        <div className="small ev-fix" data-testid="ev-fix"><b>Fix:</b>{f.fix!.options.length === 1 ? <> {f.fix!.options[0]}</> : <ul>{f.fix!.options.map((o, i) => <li key={i}>{o}</li>)}</ul>}
          {f.fix!.constraints.length > 0 && <div><b>Constraints:</b> {f.fix!.constraints.join("; ")}</div>}</div>
      )}
      {f.change_note && <div className="small muted">{f.change_note}</div>}
      {f.state === "resolved" && f.resolution && (
        <div className="small ev-resolution" data-testid="ev-resolution">
          Resolved ({f.resolution.basis}): {f.resolution.argument}
          {f.resolution.note && <div className="muted">{f.resolution.note}</div>}
          {(f.resolution.covers?.length ?? 0) > 0 && <div>Rechecked: {f.resolution.covers!.join(", ")}</div>}
          <div data-testid="ev-resolution-test">{f.resolution.test ? <>Covered by: {f.resolution.test}</> : <span className="muted">No test covers the fix.</span>}</div>
          {(f.resolution.unchecked?.length ?? 0) > 0 && (
            <div className="ev-unchecked" data-testid="ev-resolution-unchecked"><b>Not rechecked:</b> {f.resolution.unchecked!.map((u) => `${u.id}. ${u.text}`).join(" · ")}</div>
          )}
        </div>
      )}
      {f.contract && <ContractPath c={f.contract} items={items} onOpen={onOpen} />}
      {f.steps.length > 1 && (
        <ol className="ev-steps" data-testid="ev-steps">
          {f.steps.map((s) => {
            const idx = firstOf((it) => it.step === s);
            const active = activeEv !== null && s.evidence.includes(activeEv!);
            return (
              <li key={s.id} className={`ev-step ${active ? "active" : ""} ${selectedStep === s.id ? "selected" : ""}`} data-testid="ev-step" data-step={s.id}>
                {idx >= 0 ? (
                  <button className="ev-step-btn" onClick={(e) => onOpen(idx, e.currentTarget)} aria-label={`Step ${s.id}: ${s.text} — open evidence`} data-testid="ev-step-open">
                    {s.text}
                  </button>
                ) : <span className="ev-step-text" data-testid="ev-step-plain">{s.text}</span>}
                {" "}<StatusBadge status={s.status} />
                {s.evidence.length > 1 && <span className="muted small"> · {s.evidence.length} snippets</span>}
              </li>
            );
          })}
        </ol>
      )}
      {(f.dependencies.length > 0 || f.coverage.examined.length > 0 || f.coverage.gaps.length > 0) && (
        <details className="small ev-details" data-testid="ev-details">
          <summary>Dependencies and coverage</summary>
          {f.dependencies.map((d, i) => (
            <div key={i} className="ev-dep" data-testid="ev-dep">
              <b>{d.name}</b> <span className="muted">({d.kind}{d.version ? ` ${d.version}` : ""})</span>{d.finding && <span className={`chip ev-dep-${d.finding}`}> {DEP_LABEL[d.finding]}</span>} <StatusBadge status={d.status} />
              {d.relies_on && <div>Relies on: {d.relies_on}</div>}
              {d.contract && <div>Contract: {d.contract}</div>}
              {d.assumption && <div>Assumption beyond the contract: {d.assumption}</div>}
              {d.enforced_by && <div>Enforced by: {d.enforced_by}</div>}
              {d.impact && <div>Impact: {d.impact}</div>}
            </div>
          ))}
          {f.coverage.examined.length > 0 && <div>Examined: {f.coverage.examined.join("; ")}</div>}
          {f.coverage.gaps.length > 0 && <div>Gaps that could change the conclusion: {f.coverage.gaps.join("; ")}</div>}
        </details>
      )}
      <FollowUp f={f} commit={commit} repo={repo} number={number} step={f.steps.find((s) => s.id === selectedStep) ?? null} canAsk={canAsk} onAsk={onAsk} />
    </article>
  );
}

function ContractPath({ c, items, onOpen }: { c: Contract; items: Item[]; onOpen: (index: number, el: HTMLElement) => void }) {
  const at = (pred: (it: Item) => boolean) => items.findIndex(pred);
  const callIdx = at((it) => it.group.startsWith("Mapping:"));
  const specIdx = at((it) => it.group === "Specification");
  const part = (label: string, idx: number, testid: string) => idx >= 0
    ? <button className="ev-map-part" onClick={(e) => onOpen(idx, e.currentTarget)} data-testid={testid}>{label}</button>
    : <span className="ev-map-part plain" data-testid={testid}>{label}</span>;
  const combo = c.entries.length ? c.entries.map((e) => `${e.field} = ${e.value ?? "unknown"}${e.spec_term ? ` (${e.spec_term})` : ""}`).join(", ") : c.combination || "unknown";
  const spec = [c.spec.name, c.spec.version].filter(Boolean).join(" ") + (c.spec.clause ? ` §${c.spec.clause}` : "");
  return (
    <div className="ev-contract small" data-testid="ev-contract">
      <div className="ev-map">
        {part(c.call || c.api || "Code call", callIdx, "ev-map-call")}
        <span className="ev-arrow" aria-hidden>→</span>
        {part(combo, callIdx, "ev-map-combo")}
        <span className="ev-arrow" aria-hidden>→</span>
        <span className={`ev-conclusion ${c.conclusion}`} data-testid="ev-conclusion">{CONCLUSION_LABEL[c.conclusion]}</span>
        {spec.trim() && <> {part(`under ${spec}`, specIdx, "ev-map-spec")}</>}
      </div>
      {c.applies && <div className="muted">{c.applies}</div>}
      {c.observed_behavior && <div className="muted" data-testid="ev-observed-behavior">Seen with one implementation (not the contract): {c.observed_behavior}</div>}
    </div>
  );
}

function FollowUp({ f, commit, repo, number, step, canAsk, onAsk }: {
  f: Finding; commit: string; repo: string; number: number; step: Step | null; canAsk: boolean;
  onAsk: (quote: string, label: string, question: string, items?: MixedItem[], format?: AnswerFormat) => Promise<void>;
}) {
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const scope = `PR ${repo}#${number} · reviewed commit ${commit} · finding ${f.id}${step ? ` · step ${step.id}` : ""}`;
  const quote = [scope, `Finding: ${f.summary} [${STATUS_LABEL[f.status]}; ${ACTION_LABEL[f.action]}]`,
    ...f.steps.map((s) => `${s.id === step?.id ? "▶ " : ""}${s.id}. ${s.text} [${STATUS_LABEL[s.status]}]` +
      s.evidence.filter((e) => e.path).map((e) => ` (${e.label}: ${e.path}:${e.start_line}-${e.end_line} @ ${short(e.commit)})`).join("")),
    "Answer about this revision (read the source with `git show " + commit + ":<path>` where you can); say when a newer commit changes the answer."].join("\n");
  const send = async () => {
    if (!text?.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      await onAsk(quote, `finding ${f.id}${step ? ` step ${step.id}` : ""} at ${short(commit)}`, text.trim(), undefined, askFormat);
      setText(null);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  if (text === null) {
    return (
      <div className="row ev-followup">
        <button className="link-btn small" disabled={!canAsk} onClick={() => setText("")} title={canAsk ? `Ask about ${scope}` : "Choose the agent's wiki first"} data-testid="ev-ask">Ask about this finding…</button>
      </div>
    );
  }
  return (
    <div className="gh-reply-box">
      <div className="muted small" data-testid="ev-ask-scope">{scope}</div>
      <textarea autoFocus rows={2} value={text} onChange={(e) => setText(e.target.value)} data-testid="ev-ask-text"
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void send(); if (e.key === "Escape") { e.stopPropagation(); setText(null); } }}
        placeholder="Ask the agent about this finding (Ctrl+Enter to send)" />
      {err && <div className="small del">{err}</div>}
      <div className="row">
        <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
        <button className="btn small primary" disabled={busy || !text.trim()} onClick={() => void send()} data-testid="ev-ask-send">Ask agent</button>
        <button className="btn small" onClick={() => setText(null)}>Cancel</button>
      </div>
    </div>
  );
}

const snippetCache = new Map<string, Snippet>();

function EvidencePanel({ apiBase, finding, round, index, head, onIndex, onClose }: {
  apiBase: string; finding: Finding; round: Round; index: number; head: string | null; onIndex: (i: number) => void; onClose: () => void;
}) {
  const items = useMemo(() => itemsOf(finding), [finding]);
  const it = items[Math.min(index, items.length - 1)];
  const box = useRef<HTMLDivElement>(null);
  const [context, setContext] = useState(CONTEXT);
  const [snip, setSnip] = useState<{ key: string; data?: Snippet; error?: string; code?: string } | null>(null);
  const seq = useRef(0);
  const ev = it?.ev;
  const fetchable = !!ev && !!ev.path && !!ev.commit && !!ev.start_line;
  const key = fetchable ? `${ev!.commit}:${ev!.path}:${ev!.start_line}-${ev!.end_line}:${context}` : "";
  const fetchSnippet = useCallback(async () => {
    if (!fetchable || !ev) return;
    const my = ++seq.current; // the last selection wins: an earlier answer never replaces it
    const hit = snippetCache.get(key);
    if (hit) { setSnip({ key, data: hit }); return; }
    setSnip({ key });
    const q = new URLSearchParams({ commit: ev.commit!, path: ev.path!, start: String(ev.start_line), end: String(ev.end_line ?? ev.start_line), context: String(context) });
    try {
      const d = await get<Snippet>(`${apiBase}/evidence/source?${q}`);
      snippetCache.set(key, d);
      if (my === seq.current) setSnip({ key, data: d });
    } catch (e) {
      if (my === seq.current) setSnip({ key, error: (e as ApiError).message, code: (e as ApiError).code });
    }
  }, [apiBase, ev, fetchable, key, context]);
  useEffect(() => { setContext(CONTEXT); }, [index]);
  useEffect(() => {
    if (fetchable) void fetchSnippet();
    else { seq.current++; setSnip(null); }
  }, [fetchSnippet, fetchable]);
  useEffect(() => { box.current?.focus({ preventScroll: true }); }, []);
  const go = (d: number) => { if (items.length) onIndex((index + d + items.length) % items.length); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); return; }
    const inField = (e.target as HTMLElement).closest("input, textarea, select");
    if (inField) return;
    if (e.key === "ArrowRight" || e.key === "]" || e.key === "j") { e.preventDefault(); go(1); }
    if (e.key === "ArrowLeft" || e.key === "[" || e.key === "k") { e.preventDefault(); go(-1); }
  };
  if (!it || !ev) return null;
  const step = it.step;
  const siblings = step ? items.map((x, i) => ({ x, i })).filter(({ x }) => x.step === step) : [];
  const current = snip && snip.key === key ? snip : null;
  const files = new Set(items.map((x) => x.ev.path).filter(Boolean));
  return createPortal(
    <>
      <div className="ev-backdrop" onClick={onClose} aria-hidden />
      <div className="ev-panel" role="dialog" aria-modal="false" aria-label={`Evidence for ${finding.id}`} tabIndex={-1} ref={box} onKeyDown={onKey} data-testid="ev-panel">
        <div className="ev-panel-head">
          <div className="ev-panel-title">
            <span className="muted small">{finding.id} · {it.group}</span>
            {step ? <div className="ev-panel-step" data-testid="ev-panel-step">{step.id}. {step.text} <StatusBadge status={step.status} /></div>
              : <div className="ev-panel-step">{finding.summary}</div>}
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close evidence (Esc)" data-testid="ev-panel-close">×</button>
        </div>
        {siblings.length > 1 && (
          <div className="ev-choices" role="tablist" aria-label="Snippets of this step">
            {siblings.map(({ x, i }) => (
              <button key={i} role="tab" aria-selected={i === index} className={`btn small ${i === index ? "toggle on" : ""}`} onClick={() => onIndex(i)} data-testid="ev-choice">{x.ev.label}</button>
            ))}
          </div>
        )}
        <div className="ev-nav small">
          <button className="btn small" onClick={() => go(-1)} disabled={items.length < 2} aria-label="Previous snippet (←)" data-testid="ev-prev">← Prev</button>
          <span className="muted" data-testid="ev-position">{index + 1} / {items.length}{files.size > 1 ? ` · ${files.size} files` : ""}</span>
          <button className="btn small" onClick={() => go(1)} disabled={items.length < 2} aria-label="Next snippet (→)" data-testid="ev-next">Next →</button>
        </div>
        <div className="ev-item" data-testid="ev-item" data-kind={ev.kind}>
          <div className="ev-item-head">
            <b data-testid="ev-label">{ev.label}</b>
            {ev.path && <code className="ev-path" data-testid="ev-path">{ev.path}{ev.start_line ? `:${ev.start_line}${ev.end_line && ev.end_line !== ev.start_line ? `–${ev.end_line}` : ""}` : ""}</code>}
            {ev.commit && <span className="muted small">at <code data-testid="ev-commit">{short(ev.commit)}</code></span>}
            {ev.commit && head && !sameCommit(ev.commit, head) && <span className="chip small" title="The PR head has moved on; this is the cited revision">not the PR head</span>}
            {ev.commit && !sameCommit(ev.commit, round.target_commit) && <span className="chip small">other revision</span>}
          </div>
          {ev.supports && <div className="small ev-supports" data-testid="ev-supports">{ev.supports}</div>}
          {ev.reused && <div className="small muted" data-testid="ev-reused">Reused from the {ev.reused.from}{ev.reused.commit ? ` at ${short(ev.reused.commit)}` : ""}: {ev.reused.reason}</div>}
          {ev.kind === "spec" && (
            <div className="small" data-testid="ev-spec">
              {[ev.name, ev.version].filter(Boolean).join(" ")}{ev.clause ? ` — ${ev.clause}` : ""}{ev.prohibits ? " (prohibits)" : ""}
              {ev.url && <> · <a href={ev.url} target="_blank" rel="noreferrer">Open</a></>}
            </div>
          )}
          {(ev.kind === "runtime" || ev.kind === "test") && (
            <dl className="small ev-runtime" data-testid="ev-runtime">
              {ev.name && <><dt>Test</dt><dd>{ev.name}</dd></>}
              {ev.command && <><dt>Rerun</dt><dd><code>{ev.command}</code></dd></>}
              {ev.artifact && <><dt>Artifact</dt><dd>{ev.artifact_url ? <a href={ev.artifact_url} target="_blank" rel="noreferrer">{ev.artifact}</a> : ev.artifact}</dd></>}
              {ev.environment && <><dt>Environment</dt><dd>{ev.environment}</dd></>}
              {ev.inputs && <><dt>Inputs</dt><dd>{ev.inputs}</dd></>}
              {ev.kind === "test" && <><dt>Ran</dt><dd data-testid="ev-ran">{ev.ran ? "yes" : "no (not run)"}</dd></>}
              {ev.expected && <><dt>Expected</dt><dd>{ev.expected}</dd></>}
              {ev.result && <><dt>Result</dt><dd>{ev.result}</dd></>}
            </dl>
          )}
          {fetchable && (
            current?.data ? (
              <>
                <pre className="ev-source" data-testid="ev-source" aria-label={`${ev.path} lines ${current.data.first_line}–${current.data.last_line}`}>
                  {current.data.lines.map((ln, i) => {
                    const n = current.data!.first_line + i;
                    const hl = n >= current.data!.start_line && n <= current.data!.end_line;
                    return <div key={n} className={`ev-line ${hl ? "hl" : ""}`} data-testid={hl ? "ev-line-hl" : "ev-line"} data-line={n}><span className="ev-ln">{n}</span><span className="ev-code">{ln || " "}</span></div>;
                  })}
                </pre>
                <div className="row small">
                  {(current.data.first_line > 1 || current.data.last_line < current.data.total_lines) && (
                    <button className="btn small" onClick={() => setContext((c) => c + 20)} data-testid="ev-more">Show more context</button>
                  )}
                  <span className="muted">from {current.data.from}</span>
                </div>
              </>
            ) : current?.error ? (
              <div className="small del ev-error" role="alert" data-testid="ev-error">
                {current.error}
                {current.code === "SOURCE_UNAVAILABLE" && <div className="muted">The finding stays readable; the cited revision {short(ev.commit)} may have been removed (force push) or is not accessible.</div>}
                <button className="btn small" onClick={() => { snippetCache.delete(key); void fetchSnippet(); }} data-testid="ev-retry">Retry</button>
              </div>
            ) : <div className="muted small" data-testid="ev-loading">Loading {ev.path} at {short(ev.commit)}…</div>
          )}
        </div>
        <div className="muted small ev-keys">Esc closes · ← → previous / next snippet</div>
      </div>
    </>,
    document.body,
  );
}
