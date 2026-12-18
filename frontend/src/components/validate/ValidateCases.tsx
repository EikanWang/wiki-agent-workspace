/* Validate & Improve → Cases: real inputs with the criteria a good result meets. A case is written here, adopted from
   the agent's suggestions (Discuss) or imported from a real past run or mission (its recorded outcome is kept as what
   was observed: it may itself have been wrong). A holdout is never shown to the discussing or fixing agent; it only
   checks, in baselines and final checks, that a fix generalises (its judged criteria are scored by a separate judge
   turn that sees that one case and nothing of the improvement). An edit names the generation it was made on: a case changed meanwhile is
   refused and read again. */
import { useEffect, useState } from "react";
import { get } from "../../api";
import { confirmAction } from "../Confirm";
import { errText } from "../studio/common";
import type { Case, CaseDraft, CaseResult, Criterion, CriterionKind, OutputOp, ValidateTarget } from "./validateApi";
import { FixtureBadge, HoldoutBadge, ResultRow, VerdictBadge, codeOf, criterionText, parseValue, show, useVi, valueText } from "./ValidateParts";

type Kind = ValidateTarget["kind"];
const CRITERIA: { id: CriterionKind; label: string }[] = [
  { id: "status", label: "Run status" }, { id: "exit", label: "Exit reason" }, { id: "output", label: "Output value" },
  { id: "no-errors", label: "No errors" }, { id: "judge", label: "Judged by the agent" }, { id: "max-usage", label: "Usage limit" },
];
const STATUSES = ["completed", "partial", "failed", "blocked", "waiting"];
const OPS: OutputOp[] = ["equals", "contains", "exists", "matches", "gte", "lte"];
const MAX_CRITERIA = 20;

const blankInput = (kind: Kind): Record<string, unknown> =>
  kind === "task-force" ? { objective: "" } : kind === "workflow" ? { mode: "fixture", fixture: "" } : { inputs: {} };
const blank = (kind: Kind): CaseDraft => ({ title: "", input: blankInput(kind), criteria: [{ id: "c1", kind: "status", expected: "completed" }], holdout: false, enabled: true, notes: "" });
const nextId = (list: Criterion[]) => { let n = list.length + 1; while (list.some((c) => c.id === `c${n}`)) n++; return `c${n}`; };
const inputText = (kind: Kind, input: Record<string, unknown>): string => {
  if (kind === "task-force") return String(input.objective ?? "");
  if (kind === "workflow") return input.mode === "native" ? "native inputs" : input.fixture ? `fixture ${String(input.fixture)}` : "the default fixture";
  return Object.keys((input.inputs as object) ?? {}).join(", ") || "no inputs";
};

export function ValidateCases({ kind, workflow }: { kind: Kind; workflow: string | null }) {
  const { c, target, cases, readOnly, act, busy, focus, test, ticks, reload } = useVi();
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [trend, setTrend] = useState<{ id: string; results: CaseResult[] | null; error?: string } | null>(null);
  useEffect(() => { if (focus?.case) setEditing(focus.case); }, [focus?.case, focus?.at]);
  // a trend shown is read again when the cases change (a new result)
  useEffect(() => {
    if (!trend) return;
    let on = true;
    c.caseResults(trend.id).then((r) => { if (on) setTrend((t) => t && t.id === trend.id ? { id: t.id, results: r } : t); })
      .catch((e) => { if (on) setTrend((t) => t && t.id === trend.id ? { ...t, error: errText(e) } : t); });
    return () => { on = false; };
  }, [trend?.id, ticks.case, c]); // eslint-disable-line react-hooks/exhaustive-deps
  const editable = !readOnly && !busy;
  const toggle = (x: Case, field: "enabled" | "holdout") =>
    void act("Change case", async (rid) => {
      try { return await c.editCase(x.id, { [field]: !x[field], generation: x.generation }, rid); } catch (e) {
        if (codeOf(e) === "stale_case") { reload("case"); throw new Error("the case was changed elsewhere meanwhile; it was read again, check it and try once more"); }
        throw e;
      }
    }, ["case", "target"], { id: x.id, [field]: !x[field], g: x.generation });
  const remove = async (x: Case) => {
    if (!(await confirmAction({ title: `Remove the case “${x.title}”?`, confirmLabel: "Remove case", message: "It is no longer run or shown to the agent. Its past results stay in the history." }))) return;
    await act("Remove case", () => c.deleteCase(x.id), ["case", "target"]);
    if (editing === x.id) setEditing(null);
  };
  const training = cases.filter((x) => !x.holdout).length;
  return <div className="vi-cases">
    <div className="as-row">
      <button className="btn small" disabled={!editable} onClick={() => { setImporting(false); setEditing("new"); }} data-testid={`${test}-case-new`}>New case</button>
      <button className="btn small" disabled={!editable} aria-expanded={importing} onClick={() => { setEditing(null); setImporting(!importing); }} data-testid={`${test}-case-from-run`}
        title={kind === "task-force" ? "Turn a past mission of this task force into a case" : "Turn a past run of this workflow into a case"}>From a {kind === "task-force" ? "mission" : "run"}…</button>
      <span className="small muted">{training} training · {cases.length - training} holdout{cases.length - training === 1 ? "" : "s"}</span>
    </div>
    {importing && <FromRun kind={kind} onDone={() => setImporting(false)} />}
    {editing === "new" && <CaseEditor kind={kind} workflow={workflow} onDone={() => setEditing(null)} />}
    {cases.length === 0 && editing !== "new" && <div className="agentsys-empty small muted" data-testid={`${test}-cases-empty`}>No cases yet. A case is a real input and the criteria a good result meets. Keep an independent one as a holdout before you begin: the discussing and fixing agent never sees it (only a judge turn scoring its judged criteria does, one case at a time).</div>}
    <ul className="vi-case-list">{cases.map((x) => <li key={x.id} className="vi-case" data-testid={`${test}-case`} data-case={x.id} data-holdout={x.holdout ? "true" : "false"} data-enabled={x.enabled ? "true" : "false"}>
      <div className="as-row">
        {x.last ? <VerdictBadge v={x.last.verdict} test={`${test}-case-verdict`} /> : <span className="vi-badge" title="Not run on the current version yet">Not run</span>}
        <b>{x.title}</b>
        {x.holdout && <HoldoutBadge />}
        {!x.enabled && <span className="vi-badge">Off</span>}
        {x.last?.synthetic && <FixtureBadge />}
        {x.source.kind !== "user" && <span className="small muted">{x.source.kind === "run" ? `from ${x.source.runId ?? "a run"}` : "suggested by the agent"}</span>}
        <span className="spacer" />
        <label className="small" title="Only enabled cases are run"><input type="checkbox" checked={x.enabled} disabled={!editable} onChange={() => toggle(x, "enabled")} data-testid={`${test}-case-enabled`} /> on</label>
        <label className="small" title="Never shown to the discussing or fixing agent; a judge turn scoring its judged criteria sees it alone"><input type="checkbox" checked={x.holdout} disabled={!editable} onChange={() => toggle(x, "holdout")} data-testid={`${test}-case-holdout`} /> holdout</label>
        <button className="btn small" disabled={!!readOnly} onClick={() => setEditing(editing === x.id ? null : x.id)} aria-expanded={editing === x.id} data-testid={`${test}-case-edit`}>Edit</button>
        <button className="btn small" aria-expanded={trend?.id === x.id} onClick={() => setTrend(trend?.id === x.id ? null : { id: x.id, results: null })} data-testid={`${test}-case-trend`}>Results</button>
        <button className="btn small danger" disabled={!editable} onClick={() => void remove(x)} data-testid={`${test}-case-remove`}>Remove</button>
      </div>
      <div className="small muted">{inputText(kind, x.input)} · {x.criteria.map(criterionText).join(" · ")}</div>
      {x.source.observed !== undefined && <details className="small"><summary>What was observed in the original {kind === "task-force" ? "mission" : "run"}</summary><pre className="as-pre">{show(x.source.observed)}</pre></details>}
      {editing === x.id && <CaseEditor kind={kind} workflow={workflow} existing={x} onDone={() => setEditing(null)} />}
      {trend?.id === x.id && <div className="vi-trend" data-testid={`${test}-case-results`}>
        {trend.error ? <div className="small error-text">{trend.error}</div> : !trend.results ? <div className="small muted">Reading…</div>
          : !trend.results.length ? <div className="small muted">Not run yet.</div>
          : trend.results.map((r) => <ResultRow key={r.id} r={r} caseTitle={() => new Date(r.created * 1000).toLocaleString()} />)}
      </div>}
    </li>)}</ul>
    {target.counts.cases > cases.length && <div className="small muted">Some cases are not shown to you.</div>}
  </div>;
}

function FromRun({ kind, onDone }: { kind: Kind; onDone: () => void }) {
  const { c, target, act, busy, test } = useVi();
  const [run, setRun] = useState("");
  const [title, setTitle] = useState("");
  const [holdout, setHoldout] = useState(false);
  const what = kind === "task-force" ? "Mission ID" : "Run ID";
  const submit = async () => {
    const body = { fromRun: run.trim(), ...(title.trim() ? { title: title.trim() } : {}), holdout };
    if (!body.fromRun) return;
    if (await act("Import", (rid) => c.addCase(target.id, body, rid), ["case", "target"], body)) onDone();
  };
  return <form className="vi-form" data-testid={`${test}-from-run`} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
    <div className="small muted">Its inputs become the case input and its recorded outcome is kept as what was observed. Check it: a past {kind === "task-force" ? "mission" : "run"} may itself have been wrong. Then add the criteria.</div>
    <label className="small">{what} <input value={run} onChange={(e) => setRun(e.target.value)} autoFocus data-testid={`${test}-from-run-id`} aria-label={what} size={28} /></label>
    <label className="small">Title <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="optional" data-testid={`${test}-from-run-title`} size={28} /></label>
    <label className="small"><input type="checkbox" checked={holdout} onChange={(e) => setHoldout(e.target.checked)} data-testid={`${test}-from-run-holdout`} /> Holdout</label>
    <div className="as-row">
      <button className="btn small primary" disabled={!run.trim() || !!busy} data-testid={`${test}-from-run-go`}>Import</button>
      <button type="button" className="btn small" onClick={onDone}>Cancel</button>
    </div>
  </form>;
}

/** JSON typed for an object (empty: none); `null` while it is not a JSON object. */
const parseObj = (text: string): Record<string, unknown> | null => {
  if (!text.trim()) return {};
  try { const v = JSON.parse(text); return v && typeof v === "object" && !Array.isArray(v) ? v : null; } catch { return null; }
};
const parseArr = (text: string): unknown[] | null | undefined => {
  if (!text.trim()) return undefined;
  try { const v = JSON.parse(text); return Array.isArray(v) ? v : null; } catch { return null; }
};
const pretty = (v: unknown) => (v === undefined || (v && typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length) ? "" : JSON.stringify(v, null, 2));

const formOf = (x: CaseDraft): CaseDraft => ({ title: x.title, input: x.input, criteria: x.criteria, holdout: x.holdout, enabled: x.enabled, notes: x.notes });

function CaseEditor({ kind, workflow, existing, onDone }: { kind: Kind; workflow: string | null; existing?: Case; onDone: () => void }) {
  const { c, target, act, busy, test, reload, setMsg } = useVi();
  const [d, setD] = useState<CaseDraft>(() => formOf(existing ?? blank(kind)));
  // the generation the form's values were read at: a newer one read meanwhile (an edit elsewhere) is not taken
  // over silently; the user keeps their edits (saved over it) or takes the case as it is now
  const [gen, setGen] = useState(existing?.generation ?? 0);
  const [conflict, setConflict] = useState(false);
  const inp = d.input;
  const [inputsText, setInputsText] = useState(pretty(inp.inputs));
  const [tasksText, setTasksText] = useState(pretty(inp.tasks));
  const newer = !!existing && existing.generation !== gen;
  const takeTheirs = () => {
    if (!existing) return;
    const f = formOf(existing);
    setD(f);
    setInputsText(pretty(f.input.inputs));
    setTasksText(pretty(f.input.tasks));
    setGen(existing.generation);
    setConflict(false);
  };
  const keepMine = () => { if (existing) setGen(existing.generation); setConflict(false); };
  const [fixtures, setFixtures] = useState<string[]>([]);
  useEffect(() => {
    if (kind !== "workflow" || !workflow) return;
    let on = true;
    get<{ fixtures: { name: string; workflow: string }[] }>("/workflows").then((r) => { if (on) setFixtures(r.fixtures.filter((f) => f.workflow === workflow).map((f) => f.name)); }).catch(() => undefined);
    return () => { on = false; };
  }, [kind, workflow]);
  const setInput = (patch: Record<string, unknown>) => setD((x) => ({ ...x, input: { ...x.input, ...patch } }));
  const setCrit = (i: number, patch: Partial<Criterion>) => setD((x) => ({ ...x, criteria: x.criteria.map((k, n) => (n === i ? { ...k, ...patch } : k)) }));
  const inputs = parseObj(inputsText);
  const tasks = parseArr(tasksText);
  const problem = !d.title.trim() ? "Give the case a title."
    : inputs === null ? "The inputs are not a JSON object."
    : tasks === null ? "The tasks are not a JSON list."
    : kind === "task-force" && !String(inp.objective ?? "").trim() ? "Describe the objective."
    : kind === "task-force" && String(inp.objective ?? "").length > 16000 ? "The objective is at most 16,000 characters."
    : !d.criteria.length ? "Add at least one criterion." : null;
  const body = (): CaseDraft => {
    // keys of the input this form does not edit (kept by the server) are sent back as they were
    const { inputs: _i, tasks: _t, objective: _o, mode: _m, fixture: _f, ...rest } = inp;
    let input: Record<string, unknown>;
    if (kind === "task-force") input = { ...rest, objective: String(inp.objective ?? "").trim(), ...(tasks ? { tasks } : {}) };
    else if (kind === "workflow") {
      const fixture = String(inp.fixture ?? "").trim();
      // a fixture case without a name runs the workflow's default (first shipped) fixture
      input = inp.mode === "native" ? { ...rest, mode: "native", inputs: inputs ?? {} }
        : { ...rest, mode: "fixture", ...(fixture ? { fixture } : {}), ...(inputs && Object.keys(inputs).length ? { inputs } : {}) };
    } else input = { ...rest, inputs: inputs ?? {} };
    return { ...d, title: d.title.trim(), input };
  };
  const save = async () => {
    if (problem) return;
    const b = body();
    if (!existing) {
      if (await act("Add case", (rid) => c.addCase(target.id, b, rid), ["case", "target"], b)) onDone();
      return;
    }
    const r = await act("Save case", async (rid) => {
      try { return await c.editCase(existing.id, { ...b, generation: gen }, rid); } catch (e) {
        if (codeOf(e) === "stale_case") { setConflict(true); reload("case"); throw new Error("this case was changed elsewhere since you opened it: keep your version or take the current one"); }
        throw e;
      }
    }, ["case", "target"], { ...b, g: gen });
    if (r) { onDone(); setMsg({ text: `Saved “${r.title}”` }); }
  };
  return <form className="vi-form" data-testid={`${test}-case-editor`} data-case={existing?.id ?? ""} data-generation={gen} onSubmit={(e) => { e.preventDefault(); void save(); }}>
    {(newer || conflict) && <div className="banner warn small" role="alert" data-testid={`${test}-case-stale`}>
      This case was changed elsewhere since you opened it{existing ? ` (now “${existing.title}”)` : ""}.{" "}
      {newer ? <>
        <button type="button" className="btn small" onClick={keepMine} data-testid={`${test}-case-keep-mine`} title="Save your values over the current case">Keep my version</button>{" "}
        <button type="button" className="btn small" onClick={takeTheirs} data-testid={`${test}-case-take-theirs`} title="Drop your edits and show the case as it is now">Use the current case</button>
      </> : <span className="muted">Reading the current case…</span>}
    </div>}
    <label className="small">Title <input value={d.title} autoFocus onChange={(e) => setD({ ...d, title: e.target.value })} data-testid={`${test}-case-title`} size={40} /></label>
    <fieldset className="vi-fieldset"><legend className="small">Input</legend>
      {kind === "task-force" ? <>
        <label className="small">Objective <textarea rows={3} maxLength={16000} value={String(inp.objective ?? "")} onChange={(e) => setInput({ objective: e.target.value })} data-testid={`${test}-case-objective`} /></label>
        <label className="small">Tasks (optional JSON list) <textarea rows={3} value={tasksText} onChange={(e) => setTasksText(e.target.value)} spellCheck={false} data-testid={`${test}-case-tasks`} /></label>
        <span className="small muted">Leave tasks blank to use the team's planning mode. A fixed workflow expands its saved stages. Hybrid tasks need a stage ID. Workers are never launched.</span>
      </> : kind === "workflow" ? <>
        <label className="small">Runs with{" "}
          <select value={inp.mode === "native" ? "native" : "fixture"} onChange={(e) => setInput({ mode: e.target.value })} data-testid={`${test}-case-mode`}>
            <option value="fixture">a fixture (synthetic data)</option>
            <option value="native">inputs (native run)</option>
          </select></label>
        {inp.mode !== "native" && <label className="small">Fixture{" "}
          <select value={String(inp.fixture ?? "")} onChange={(e) => setInput({ fixture: e.target.value })} data-testid={`${test}-case-fixture`}>
            <option value="">the workflow's default fixture</option>
            {[...new Set([...fixtures, ...(inp.fixture ? [String(inp.fixture)] : [])])].map((f) => <option key={f} value={f}>{f}{fixtures.includes(f) ? "" : " (not shipped now)"}</option>)}
          </select></label>}
        <label className="small">Inputs ({inp.mode === "native" ? "" : "optional "}JSON object) <textarea rows={4} value={inputsText} onChange={(e) => setInputsText(e.target.value)} spellCheck={false} data-testid={`${test}-case-inputs`} /></label>
      </> : <label className="small">Inputs (JSON object: one value per input port) <textarea rows={4} value={inputsText} onChange={(e) => setInputsText(e.target.value)} spellCheck={false}
        placeholder={'{"question": "…"}'} data-testid={`${test}-case-inputs`} /></label>}
    </fieldset>
    <fieldset className="vi-fieldset" data-testid={`${test}-criteria`}><legend className="small">Criteria a good result meets</legend>
      {d.criteria.map((k, i) => <div key={i} className="vi-criterion as-row small" data-testid={`${test}-criterion`} data-kind={k.kind}>
        <code>{k.id}</code>
        <select value={k.kind} aria-label="Kind of criterion" data-testid={`${test}-criterion-kind`}
          onChange={(e) => setD((x) => ({ ...x, criteria: x.criteria.map((q, n) => (n === i ? defaults(q.id, e.target.value as CriterionKind) : q)) }))}>
          {CRITERIA.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select>
        {k.kind === "status" && <select value={String(k.expected ?? "completed")} onChange={(e) => setCrit(i, { expected: e.target.value })} aria-label="Expected status" data-testid={`${test}-criterion-expected`}>
          {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}</select>}
        {k.kind === "exit" && <input value={show(k.expected ?? "")} onChange={(e) => setCrit(i, { expected: e.target.value })} placeholder="e.g. target_met" aria-label="Expected exit" data-testid={`${test}-criterion-expected`} size={16} />}
        {k.kind === "output" && <>
          <input value={k.path ?? ""} onChange={(e) => setCrit(i, { path: e.target.value })} placeholder="result.summary" aria-label="Output path" data-testid={`${test}-criterion-path`} size={18} />
          <select value={k.op ?? "equals"} onChange={(e) => setCrit(i, { op: e.target.value as OutputOp })} aria-label="Comparison" data-testid={`${test}-criterion-op`}>
            {OPS.map((o) => <option key={o} value={o}>{o}</option>)}</select>
          {k.op !== "exists" && <input value={k.op === "matches" ? show(k.expected ?? "") : valueText(k.expected)} aria-label="Expected value" data-testid={`${test}-criterion-expected`} size={16}
            data-type={k.expected === null ? "null" : Array.isArray(k.expected) ? "array" : typeof k.expected}
            placeholder={k.op === "matches" ? "regular expression" : "3, true, null, \"text\" or text"}
            title={k.op === "matches" ? "A regular expression" : "Read as JSON: 3 is a number, true/false a boolean, null is null, \"3\" (quoted) the text 3; anything else is text"}
            onChange={(e) => setCrit(i, { expected: k.op === "matches" ? e.target.value : parseValue(e.target.value) })} />}
        </>}
        {k.kind === "judge" && <textarea rows={2} value={k.text ?? ""} onChange={(e) => setCrit(i, { text: e.target.value })} placeholder="The answer cites at least two sources and admits uncertainty."
          aria-label="What the agent judges" data-testid={`${test}-criterion-text`} className="vi-grow" />}
        {k.kind === "max-usage" && <>
          <select value={k.metric ?? "calls"} onChange={(e) => setCrit(i, { metric: e.target.value as Criterion["metric"] })} aria-label="Metric" data-testid={`${test}-criterion-metric`}>
            <option value="calls">calls</option><option value="tokens">tokens</option><option value="seconds">seconds</option></select>
          ≤ <input type="number" min={0} value={k.limit ?? ""} onChange={(e) => setCrit(i, { limit: e.target.value === "" ? undefined : Number(e.target.value) })} aria-label="Limit" data-testid={`${test}-criterion-limit`} size={6} />
        </>}
        {k.kind === "judge" && <span className="muted">Without an agent its verdict is unknown, never a pass.</span>}
        <button type="button" className="btn small" aria-label={`Remove ${k.id}`} onClick={() => setD((x) => ({ ...x, criteria: x.criteria.filter((_, n) => n !== i) }))} data-testid={`${test}-criterion-remove`}>✕</button>
      </div>)}
      <button type="button" className="btn small" disabled={d.criteria.length >= MAX_CRITERIA} data-testid={`${test}-criterion-add`}
        onClick={() => setD((x) => ({ ...x, criteria: [...x.criteria, defaults(nextId(x.criteria), "output")] }))}>Add criterion</button>
    </fieldset>
    <label className="small"><input type="checkbox" checked={d.holdout} onChange={(e) => setD({ ...d, holdout: e.target.checked })} data-testid={`${test}-case-holdout-edit`} /> Holdout: never shown to the discussing or fixing agent; only scored in baselines and final checks (a judged criterion is scored by a separate judge turn that sees that one case alone)</label>
    <label className="small"><input type="checkbox" checked={d.enabled} onChange={(e) => setD({ ...d, enabled: e.target.checked })} data-testid={`${test}-case-enabled-edit`} /> Enabled</label>
    <label className="small">Notes <textarea rows={2} value={d.notes} onChange={(e) => setD({ ...d, notes: e.target.value })} data-testid={`${test}-case-notes`} /></label>
    {problem && <div className="small muted" data-testid={`${test}-case-problem`}>{problem}</div>}
    <div className="as-row">
      <button className="btn small primary" disabled={!!problem || !!busy} data-testid={`${test}-case-save`}>{existing ? "Save case" : "Add case"}</button>
      <button type="button" className="btn small" onClick={onDone} data-testid={`${test}-case-cancel`}>Cancel</button>
    </div>
  </form>;
}

function defaults(id: string, kind: CriterionKind): Criterion {
  switch (kind) {
    case "status": return { id, kind, expected: "completed" };
    case "exit": return { id, kind, expected: "" };
    case "output": return { id, kind, path: "", op: "equals", expected: "" };
    case "no-errors": return { id, kind };
    case "judge": return { id, kind, text: "" };
    case "max-usage": return { id, kind, metric: "calls", limit: 40 };
  }
}
