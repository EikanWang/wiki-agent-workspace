/* The runs of a Studio workflow: launch one on a frozen revision (typed inputs, normal or debug with breakpoint and
   assertion rules from a form), follow its event log (SSE, or paged with a principal token), answer its waits, act
   on its gate, show its verdicts and Rounds and fork one from a recorded Round boundary. */
import { useCallback, useEffect, useRef, useState } from "react";
import type { RunRow, T } from "../DataEditor";
import { DocumentSource } from "../DocumentSource";
import {
  type Boundary, type DefView, type Event, type ForkPreview, requestId, type Rule, type RunView, sget, spost, storePath, studioToken, type Verdict, type Wait,
} from "../agentStudioApi";
import { type Base, baseOf, cap, errText, j, type Msg, runName, short, Status, TechDetails, ValueInput } from "./common";
import { RunPins } from "./StudioCatalog";
import { type Assignment, LaunchMachinePick, launchMachine, MachineAssignment, RunMachineTrace } from "./StudioMachine";
import { setHostLive, useLive } from "./useLive";
import type { ValueVersion } from "./StudioData";

export const TERMINAL = new Set(["completed", "failed", "cancelled", "partial"]);
interface InputPort { name: string; type: string }
const inputsOf = (body: Record<string, unknown> | null): InputPort[] =>
  Object.values((body?.data ?? {}) as Record<string, { input?: string; type: string }>).filter((d) => typeof d.input === "string").map((d) => ({ name: d.input!, type: d.type }));
/** Every node of a graph (also inside Loops), as `Loop/A` paths. */
function sitesOf(body: Record<string, unknown> | null): string[] {
  const out: string[] = [];
  const walk = (nodes: Record<string, { nodes?: Record<string, unknown> }> | undefined, pre: string) => {
    for (const [k, n] of Object.entries(nodes ?? {})) { out.push(pre + k); if (n?.nodes) walk(n.nodes as Record<string, { nodes?: Record<string, unknown> }>, `${pre}${k}/`); }
  };
  walk(body?.nodes as Record<string, { nodes?: Record<string, unknown> }>, "");
  return out;
}
const parseOther = (t: string): unknown => { try { return JSON.parse(t); } catch { return t; } };
const external = (w: Wait): boolean => !!w.event && w.event !== "studio.reply";

export function RunsPanel({ store, project, view, runs, run, ready, setRun, mode, setMode, onView, follow = true, values = [], replay, machineFocus = 0 }: {
  store: string; project: string; view: DefView; runs: RunRow[]; run: string | null; setRun: (r: string | null) => void;
  mode: "normal" | "debug"; setMode: (mode: "normal" | "debug") => void;
  onView: (v: RunView | null) => void; follow?: boolean; values?: ValueVersion[]; replay: boolean; ready: boolean;
  /** Bumped to open and focus the machine assignment (the Designer's machine chip). */
  machineFocus?: number;
}) {
  const base = storePath(store);
  // Follow new freezes unless the user explicitly selected a historical revision.
  const [historical, setHistorical] = useState<string | null>(null);
  const [rev, setRev] = useState<{ revision: string; body: Record<string, unknown> } | null>(null);
  const [vals, setVals] = useState<Record<string, unknown>>({});
  const [frozen, setFrozen] = useState<Record<string, string>>({});
  const [rules, setRules] = useState<Rule[]>([]);
  const [rule, setRule] = useState<{ kind: "break" | "assert"; site: string; expr: string; round: string }>({ kind: "break", site: "", expr: "", round: "" });
  const [budget, setBudget] = useState("");
  const [types, setTypes] = useState<Record<string, T>>({});
  const [msg, setMsg] = useState<Msg>(null);
  // the run this form launched: its line reads the run's status from the run list as it is followed
  const [launched, setLaunched] = useState<{ run: string; status: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [assigned, setAssigned] = useState<Assignment | null>(null);
  const [onMachine, setOnMachine] = useState("");
  const host = useLive(base);
  const [savingLive, setSavingLive] = useState(false);
  const changeLive = async (live: boolean) => {
    setSavingLive(true);
    try { await setHostLive(live); setMsg(null); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
    finally { setSavingLive(false); }
  };
  const panel = useRef<HTMLDivElement>(null);
  const jump = (selector: string) => {
    const el = panel.current?.querySelector<HTMLElement>(selector);
    if (!el) return;
    if (el instanceof HTMLDetailsElement) el.open = true;
    el.scrollIntoView({ block: "start" });
    (el.matches(".as-run") ? el : el.querySelector<HTMLElement>("summary, select"))?.focus({ preventScroll: true });
  };
  useEffect(() => {
    const body = panel.current?.closest(".as-dock-body");
    if (body) body.scrollTop = 0;
  }, [run, replay]);
  useEffect(() => { sget<{ types: Record<string, T> }>(`${base}/types`).then((r) => setTypes(r.types)).catch(() => undefined); }, [base]);
  const latest = view.revisions[view.revisions.length - 1];
  const pick = view.revisions.find((r) => r.revision === historical) ?? latest;
  useEffect(() => {
    setRev(null);
    if (!pick) return;
    let active = true;
    sget<{ revision: string; body: Record<string, unknown> }>(`${base}/revisions/${cap(pick.revision)}`)
      .then((r) => { if (active) setRev(r); }).catch((e) => { if (active) setMsg({ text: errText(e), error: true }); });
    return () => { active = false; };
  }, [base, pick?.revision]);
  const ports = inputsOf(rev?.body ?? null);
  const sites = sitesOf(rev?.body ?? null);
  const launch = async () => {
    if (!rev || rev.revision !== pick?.revision) return;
    setBusy(true); setMsg(null); setLaunched(null);
    try {
      const inputs: Record<string, string> = {};
      for (const p of ports) {
        if (frozen[p.name] && values.some((x) => x.inputVersion === frozen[p.name])) { inputs[p.name] = frozen[p.name]; continue; }
        const b = baseOf(p.type, types), v = vals[p.name];
        const value = types[p.type]?.kind === "document" ? { mediaType: types[p.type].mediaType, text: String(v ?? "") }
          : b === "other" && typeof v === "string" ? parseOther(v) : v;
        const r = await spost<{ inputVersion: string }>(`${base}/inputs`, { project, port: p.name, type: p.type, value, requestId: requestId("input") });
        inputs[p.name] = r.inputVersion;
      }
      let plan: string | undefined;
      if (mode === "debug" && rules.length) plan = (await spost<{ plan: string }>(`${base}/plans`, { project, rules })).plan;
      const body: Record<string, unknown> = { project, revision: rev.revision, inputs, mode, requestId: requestId("run"), ...(plan ? { plan } : {}), ...(budget.trim() ? { budget: Number(budget) } : {}), ...launchMachine(onMachine, assigned) };
      const r = await spost<{ run: string; status: string }>(`${base}/runs`, body);
      setRun(r.run);
      setLaunched({ run: r.run, status: r.status });
    } catch (e) { setMsg({ text: `The run was not launched — ${errText(e)}`, error: true }); }
    finally { setBusy(false); }
  };
  const addRule = () => {
    if (!rule.site) return;
    const r: Rule = { id: `${rule.kind === "break" ? "b" : "a"}${rules.length + 1}`, kind: rule.kind, site: rule.site, ...(rule.round.trim() ? { round: Number(rule.round) } : {}), ...(rule.kind === "assert" ? { expr: rule.expr } : {}) };
    setRules([...rules, r]);
  };
  return (
    <div ref={panel} className={`as-runs${replay ? " replay" : ""}`} data-testid="as-runs">
      <div className="as-row as-history">
        <label className="small">Run history{" "}
          <select value={run ?? ""} onChange={(e) => setRun(e.target.value || null)} data-testid="as-run-pick">
            <option value="">{runs.length ? "Choose a run…" : "No runs yet"}</option>
            {runs.map((r) => <option key={r.id} value={r.id}>{runName(runs, r.id)} · revision {r.revision} · {r.status}</option>)}
          </select>
        </label>
        {run && <>
          <button className="btn small" disabled={!ready} onClick={() => { if (!replay) setRun(run); jump(".as-run"); }}>Current run</button>
          <button className="btn small" disabled={!ready} onClick={() => jump(".as-events")} data-testid="as-event-log">Event log</button>
          <button className="btn small" onClick={() => jump(".as-launch")}>New run</button>
        </>}
      </div>
      <fieldset className="wf-fieldset as-launch" data-testid="as-launch">
        <legend>Launch</legend>
        {host && <div className="as-row small">
          <label><input type="checkbox" checked={host.live} disabled={busy || savingLive || !!studioToken()}
            onChange={(e) => void changeLive(e.target.checked)} /> Live model calls</label>
          <span className="muted">Host-wide until restart · uses provider credits{studioToken() ? " · owner only" : ""}</span>
        </div>}
        {view.kind === "workflow" && <MachineAssignment store={store} definition={view.definition} onChange={setAssigned} focus={machineFocus} />}
        {!view.revisions.length ? <div className="small muted">Freeze the workflow first: a run starts on a frozen revision.</div> : <>
          <label className="small">revision{" "}
            <select value={pick?.number ?? ""} onChange={(e) => {
              const selected = view.revisions.find((r) => r.number === Number(e.target.value));
              setHistorical(selected && selected !== latest ? selected.revision : null);
            }} data-testid="as-run-revision">
              {view.revisions.map((r) => <option key={r.revision} value={r.number}>{r.number}</option>)}
            </select>
          </label>
          {ports.map((p) => {
            const b: Base = baseOf(p.type, types);
            return (
              <label key={p.name} className="small as-input">{p.name} <span className="muted">{p.type}</span>
                {values.some((x) => x.port === p.name) && <select value={frozen[p.name] ?? ""} onChange={(e) => setFrozen((x) => ({ ...x, [p.name]: e.target.value }))} data-testid="as-run-version" data-port={p.name} aria-label={`${p.name}: a frozen value version`}>
                  <option value="">a new value…</option>
                  {values.filter((x) => x.port === p.name).map((x) => <option key={x.inputVersion} value={x.inputVersion}>v{x.number}</option>)}
                </select>}
                {!frozen[p.name] && (types[p.type]?.kind === "document"
                  ? <DocumentSource media={types[p.type].mediaType ?? ""} text={String(vals[p.name] ?? "")} label={`${p.name}: ${p.type} source`} onChange={(v) => setVals((x) => ({ ...x, [p.name]: v }))} test="as-run-input" port={p.name} />
                  : <ValueInput base={b === "other" ? "string" : b} value={vals[p.name]} onChange={(v) => setVals((x) => ({ ...x, [p.name]: v }))} test="as-run-input" port={p.name} />)}
              </label>
            );
          })}
          <label className="small">mode{" "}
            <select value={mode} onChange={(e) => setMode(e.target.value as "normal" | "debug")} data-testid="as-run-mode"><option value="normal">normal</option><option value="debug">debug</option></select>
          </label>
          <LaunchMachinePick value={onMachine} onChange={setOnMachine} assigned={assigned} />
          <label className="small">budget <input type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} size={6} placeholder="default" data-testid="as-run-budget" /></label>
          {mode === "debug" && (
            <div className="as-block" data-testid="as-run-rules">
              <div className="as-row small">
                <select value={rule.kind} onChange={(e) => setRule({ ...rule, kind: e.target.value as "break" | "assert" })} data-testid="as-run-rule-kind" aria-label="Rule kind"><option value="break">breakpoint</option><option value="assert">assertion</option></select>
                at <select value={rule.site} onChange={(e) => setRule({ ...rule, site: e.target.value })} data-testid="as-run-rule-site" aria-label="Rule site"><option value="">node…</option>{sites.map((s) => <option key={s} value={s}>{s}</option>)}</select>
                Round <input type="number" min={1} value={rule.round} onChange={(e) => setRule({ ...rule, round: e.target.value })} size={3} placeholder="any" data-testid="as-run-rule-round" aria-label="Round" />
                {rule.kind === "assert" && <input value={rule.expr} onChange={(e) => setRule({ ...rule, expr: e.target.value })} placeholder="left >= 0" data-testid="as-run-rule-expr" aria-label="Assertion" />}
                <button type="button" className="btn small" disabled={!rule.site || (rule.kind === "assert" && !rule.expr.trim())} onClick={addRule} data-testid="as-run-rule-add">Add rule</button>
              </div>
              {rules.map((r, i) => <div key={r.id} className="small" data-testid="as-run-rule" data-site={r.site} data-kind={r.kind}>{r.kind} at <code>{r.site}</code>{r.round ? ` Round ${r.round}` : ""}{r.expr ? `: ${r.expr}` : ""} <button type="button" className="link-btn" onClick={() => setRules(rules.filter((_, n) => n !== i))}>remove</button></div>)}
            </div>
          )}
          <button className="btn primary small" disabled={busy || savingLive || !rev || rev.revision !== pick?.revision} onClick={() => void launch()} data-testid="as-launch-go">Launch</button>
        </>}
        <Status msg={msg ?? (launched ? { text: `${runs.some((x) => x.id === launched.run) ? runName(runs, launched.run) : "The run"} launched (${runs.find((x) => x.id === launched.run)?.status ?? launched.status})` } : null)} />
      </fieldset>
      {run && <RunDetail key={run} store={store} run={run} name={runName(runs, run)} onFork={(r) => setRun(r)} onView={onView} follow={follow} replay={replay} />}
    </div>
  );
}

export function useRunEvents(store: string, run: string, onStatus: () => void, follow = true): { events: Event[]; live: boolean } {
  const [events, setEvents] = useState<Event[]>([]);
  const [live, setLive] = useState(true);
  const cb = useRef(onStatus);
  cb.current = onStatus;
  useEffect(() => {
    if (!follow) return;
    let cursor = 0, stop = false;
    const path = `${storePath(store)}/runs/${cap(run)}`;
    if (!studioToken()) {
      // the run's durable event log as server-sent events (it resumes from Last-Event-ID by itself)
      const es = new EventSource(`/api/v1/studio${path}/stream`);
      es.addEventListener("transition", (m) => { const e = JSON.parse((m as MessageEvent).data) as Event; setEvents((x) => (x.some((y) => y.cursor === e.cursor) ? x : [...x, e])); });
      es.addEventListener("status", () => cb.current());
      es.addEventListener("end", () => { cb.current(); setLive(false); es.close(); });
      return () => es.close();
    }
    // a principal token is a header, which EventSource cannot send: page the same log instead
    const poll = async () => {
      while (!stop) {
        try {
          const r = await sget<{ events: Event[]; cursor: number; status: string }>(`${path}/events?after=${cursor}`);
          if (r.events.length) { cursor = r.cursor; setEvents((x) => [...x, ...r.events]); cb.current(); }
          if (TERMINAL.has(r.status) && !r.events.length) { setLive(false); cb.current(); return; }
        } catch { /* retried */ }
        await new Promise((res) => window.setTimeout(res, 800));
      }
    };
    void poll();
    return () => { stop = true; };
  }, [store, run, follow]);
  return { events, live };
}

export function RunDetail({ store, run, name, onFork, onView, follow = true, replay }: { store: string; run: string; name?: string; onFork: (run: string) => void; onView?: (v: RunView | null) => void; follow?: boolean; replay?: boolean }) {
  const path = `${storePath(store)}/runs/${cap(run)}`;
  const [v, setV] = useState<RunView | null>(null);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [usage, setUsage] = useState<Record<string, unknown> | null>(null);
  const [bounds, setBounds] = useState<Boundary[]>([]);
  const [msg, setMsg] = useState<Msg>(null);
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [fork, setFork] = useState<{ boundary: Boundary; overrides: Record<string, string>; slots?: string[]; preview?: ForkPreview } | null>(null);
  const viewCb = useRef(onView);
  useEffect(() => { viewCb.current = onView; }, [onView]);
  // A delayed status from a previous run or stop must not move the live inspector.
  const latest = useRef(0);
  const refresh = useCallback(() => {
    const request = ++latest.current;
    sget<RunView>(path).then((x) => {
      if (latest.current !== request) return;
      setV(x); viewCb.current?.(x);
    }).catch((e) => { if (latest.current === request) setMsg({ text: errText(e), error: true }); });
    sget<{ verdicts: Verdict[] }>(`${path}/verdicts`).then((r) => setVerdicts(r.verdicts)).catch(() => undefined);
    sget<Record<string, unknown>>(`${path}/usage`).then(setUsage).catch(() => undefined);
    sget<{ boundaries: Boundary[] }>(`${path}/boundaries`).then((r) => setBounds(r.boundaries)).catch(() => undefined);
  }, [path]);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => () => { latest.current++; viewCb.current?.(null); viewCb.current = undefined; }, []);
  const { events, live } = useRunEvents(store, run, refresh, follow);
  const act = async (what: string, f: () => Promise<unknown>) => {
    setMsg(null);
    try { await f(); setMsg({ text: what }); refresh(); } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  // a reply of a structured type is typed as JSON; a reply the wait does not accept leaves it open (fenced)
  const sendReply = async (w: Wait) => {
    const raw = replies[w.wait] ?? "";
    let value: unknown = raw;
    if (w.reply && w.reply !== "Text") {
      try { value = JSON.parse(raw); } catch { throw new Error(`The answer is not valid JSON (a ${w.reply} value).`); }
    }
    const r = await spost<{ state?: string }>(`${path}/replies`, { wait: w.wait, value, requestId: requestId("reply") });
    if (r?.state === "fenced") throw new Error("The wait did not accept this reply (it does not match what the wait requires); it stays open.");
  };
  if (!v) return <div className="muted small">{msg?.text ?? "Loading the run…"}</div>;
  const overrides = (o: Record<string, string>) => Object.fromEntries(Object.entries(o).filter(([, t]) => t.trim() !== "").map(([k, t]) => [k, parseOther(t)]));
  return (
    <div className="as-run" tabIndex={-1} data-testid="as-run" data-run={run} data-status={v.status} data-live={live ? "true" : "false"}>
      <div className="as-row">
        <b>{name ?? "This run"}</b> <span data-testid="as-run-status">{v.status}</span>{v.exitReason ? <span className="muted"> ({v.exitReason})</span> : null}
        <span className="muted small">mode {v.mode} · origin {v.origin}{v.machine ? <> · on <b data-testid="as-run-on">{v.machine.name}</b></> : ""} · budget {v.budget.used}/{v.budget.limit}{v.round ? ` · ${v.loop} Round ${v.round}` : ""}</span>
        {!TERMINAL.has(v.status) && <button className="btn small" onClick={() => void act("cancelled", () => spost(`${path}/cancel`, { requestId: requestId("cancel") }))} data-testid="as-run-cancel">Cancel</button>}
        <Status msg={msg} />
      </div>
      <TechDetails rows={[["Run id", run], ["Short id", short(run)]]} test="as-run-tech" />
      {v.outputs && <pre className="as-pre" data-testid="as-run-outputs">{j(v.outputs)}</pre>}
      <RunPins store={store} run={run} version={v.status} />
      <RunMachineTrace store={store} run={run} version={`${v.status}:${events.length}`} />
      {v.gate && !replay && (
        <fieldset className="wf-fieldset" data-testid="as-gate" data-site={v.gate.site}>
          <legend>Held at {v.gate.site} ({v.gate.phase}{v.gate.round ? `, Round ${v.gate.round}` : ""}) by rule {v.gate.rule}</legend>
          {(["step", "continue", "stop"] as const).map((c) => <button key={c} className="btn small" onClick={() => void act(c, () => spost(`${path}/commands`, { command: c, gate: v.gate!.gate }))} data-testid={`as-gate-${c}`}>{c}</button>)}
        </fieldset>
      )}
      {(v.waits ?? []).map((w) => (
        <fieldset key={w.wait} className="wf-fieldset" data-testid="as-wait" data-node={w.node}>
          <legend>{w.label ?? w.node} waits for {external(w) ? <>the external event <code>{w.event}</code></> : w.grant === "approve" ? "an approval" : "an answer"}{w.round ? ` (Round ${w.round})` : ""}</legend>
          {w.prompt != null && <div className="small">{typeof w.prompt === "string" ? w.prompt : j(w.prompt)}</div>}
          {external(w) ? <div className="small" data-testid="as-wait-external">Only its provider's delivery resolves it (the operator's delivery inbox); a reply cannot.</div> : w.reply === "Boolean" ? <>
            <button className="btn small primary" onClick={() => void act("approved", () => spost(`${path}/replies`, { wait: w.wait, value: true, requestId: requestId("reply") }))} data-testid="as-wait-approve">Approve</button>
            <button className="btn small" onClick={() => void act("refused", () => spost(`${path}/replies`, { wait: w.wait, value: false, requestId: requestId("reply") }))} data-testid="as-wait-refuse">Refuse</button>
          </> : <form className="as-row" onSubmit={(e) => { e.preventDefault(); void act("answered", () => sendReply(w)); }}>
            {w.reply && w.reply !== "Text"
              ? <textarea value={replies[w.wait] ?? ""} onChange={(e) => setReplies((r) => ({ ...r, [w.wait]: e.target.value }))} aria-label={`Answer for ${w.node}`} placeholder={`a JSON value of type ${w.reply}`} rows={6} cols={60} data-testid="as-wait-answer" />
              : <input value={replies[w.wait] ?? ""} onChange={(e) => setReplies((r) => ({ ...r, [w.wait]: e.target.value }))} aria-label={`Answer for ${w.node}`} data-testid="as-wait-answer" />}
            <button className="btn small primary" data-testid="as-wait-send">Send</button>
          </form>}
        </fieldset>
      ))}
      {verdicts.length > 0 && <table className="as-table" data-testid="as-verdicts"><tbody>{verdicts.map((x, i) => <tr key={i} data-verdict={x.verdict}><td>{x.rule}</td><td>{x.site}</td><td>{x.verdict}</td><td><TechDetails summary="Operands"><code>{JSON.stringify(x.operands)}</code></TechDetails></td></tr>)}</tbody></table>}
      {bounds.length > 0 && (
        <fieldset className="wf-fieldset" data-testid="as-rounds">
          <legend>Rounds (restart boundaries)</legend>
          {bounds.map((b) => <button key={b.boundary} className="btn small" onClick={() => setFork({ boundary: b, overrides: {} })} data-testid="as-round" data-round={b.round}>{b.loop} R{b.round}</button>)}
          {fork && <div className="as-block" data-testid="as-fork">
            <div className="small">Fork from {fork.boundary.loop} Round {fork.boundary.round}: slot overrides (empty: the recorded value)</div>
            {(fork.slots ?? []).map((k) => (
              <label key={k} className="small as-input">{k}
                <input value={fork.overrides[k] ?? ""} onChange={(e) => setFork({ ...fork, overrides: { ...fork.overrides, [k]: e.target.value }, preview: undefined })} data-testid="as-fork-override" data-slot={k} size={8} />
              </label>
            ))}
            <button className="btn small" onClick={() => void act("fork previewed", async () => { const pv = await spost<ForkPreview>(`${path}/fork/preview`, { loop: fork.boundary.loop, round: fork.boundary.round, overrides: overrides(fork.overrides) }); setFork({ ...fork, slots: Object.keys(pv.slots), preview: pv }); })} data-testid="as-fork-preview">Preview</button>
            {fork.preview && <>
              <pre className="as-pre" data-testid="as-fork-preview-out">{j({ slots: fork.preview.slots, overrides: fork.preview.overrides, reused: fork.preview.reused, budget: fork.preview.budget })}</pre>
              <button className="btn small primary" onClick={() => void act("fork launched", async () => { const r = await spost<{ run: string }>(`${path}/fork`, { token: fork.preview!.token, requestId: requestId("fork") }); setFork(null); onFork(r.run); })} data-testid="as-fork-go">Launch fork</button>
            </>}
          </div>}
        </fieldset>
      )}
      {usage && <details className="small" data-testid="as-usage"><summary>usage</summary><pre className="as-pre">{j(usage)}</pre></details>}
      <details className="small as-events" open data-testid="as-events"><summary>Event log ({events.length}){live ? " · live" : ""}</summary>
        <table className="as-table"><thead><tr>{["#", "Call", "Event", "Round", "Node", "Outcome", "Note"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead><tbody>{events.map((e) => (
          <tr key={e.cursor} data-testid="as-event" data-kind={e.kind}><td>{e.cursor}</td><td>{e.callPath ?? ""}</td><td>{e.kind}</td><td>{e.loop ? `${e.loop} R${e.round}` : ""}</td><td>{e.node ?? ""}</td><td>{e.outcome ?? ""}</td><td className="muted">{e.note ?? ""}</td></tr>
        ))}</tbody></table>
      </details>
    </div>
  );
}
