/* The Designer's Copilot (backend: studio/copilot.py): a conversation with one of this host's agent CLIs about the
   workflow open in this Designer. The author describes what they want in their own words; Discuss talks it through,
   Generate / Propose change returns a design, previewed here (what changes, the Agents it makes or changes, the
   problems the validator found, the callers whose call no longer fits). Only Apply changes anything: the Agents are
   frozen at once (an Undo of the graph does not remove them) and the graph goes into this Designer's working copy as
   one undoable change. The workflow itself is not saved, frozen or run. */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type ModelList, variantsFor } from "../../api";
import { providerModels } from "../ModelChoice";
import { type Diag, requestId, sget, spost, storePath } from "../agentStudioApi";
import { cap, errText } from "./common";

export const COPILOT_EXAMPLE = "I want to ask questions about our documents. Show me where the answer came from. If the documents disagree, tell me. Have somebody double-check the facts and the wording before I see it.";

interface Availability { available: boolean; live: boolean; providers: string[]; reason: string | null; behaviour: Record<string, unknown> }
interface ProposalAgent { name: string; change: "new" | "changed"; instructions: string; interface: { inputs?: Record<string, unknown>; outputs?: Record<string, unknown>; outcomes?: Record<string, string[]> }; fields: string[]; from?: { number: number }; number?: number; live?: boolean }
interface Proposal {
  valid: boolean; diff: { item: string; change: string; text: string }[]; diagnostics: Diag[]; agents: ProposalAgent[];
  callers: { interfaceChanges: string[]; callers: { name: string; site: string; pins: number; revision: number }[]; affected: boolean };
  users: { agent: string; name: string; revision: number; pins: number }[]; live: { provider: string; model: string }; target: string | null;
}
interface Message { message: string; seq: number; role: "author" | "copilot"; mode: "discuss" | "propose"; text: string; target: string | null; targets?: string[]; status: "pending" | "done" | "failed"; error: string | null;
  meta: { questions?: string[]; ready?: boolean; assumptions?: string[]; unrealised?: boolean; diagnostics?: Diag[] } | null;
  proposal: (Proposal & { base?: Record<string, unknown> }) | null; proposalStatus: "open" | "applied" | "discarded" | null }
interface Thread { thread: string; title: string; provider: string; model: string; variant: string; messages: Message[] }
type Summary = Omit<Thread, "messages"> & { messages: number };
const answeringWith = (t: Thread | Summary) => [t.provider, t.model, t.variant && `Reasoning: ${t.variant}`].filter(Boolean).join(" · ");
export interface CopilotApplied { body: Record<string, unknown>; agents: ProposalAgent[]; replayed?: boolean }

/** JSON with sorted keys: two bodies are the same working copy when these are equal. */
export const canonicalJson = (x: unknown): string => JSON.stringify(x, (_k, v: unknown) =>
  v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) : v);

interface Props {
  store: string; definition: string; name: string;
  /** The working copy now (its body, as the store keeps it), whether it is empty and why it cannot be edited. */
  current: () => { body: Record<string, unknown>; empty: boolean; readOnly: string | null };
  /** The marked and selected node paths and data:<id> (none: the whole workflow). */
  selection: string[];
  /** Put an applied body into the working copy (one undoable change), only while the working copy is still `base`. */
  onApply: (a: CopilotApplied, base: Record<string, unknown>) => Promise<void>;
  shown: boolean;
}

const pendingOf = (t: Thread | null) => t?.messages.some((m) => m.status === "pending") ?? false;
const label = (k: string) => k.replace(/^data:/, "");
const targetsOf = (m: Message) => m.targets ?? (m.target ? [m.target] : []);

/** One-click asks about the selection: talked through (discuss) or a design that refines it (propose). */
const ASKS: { id: string; label: string; mode: "discuss" | "propose"; title: string; text: (n: number) => string }[] = [
  { id: "explain", label: "Explain", mode: "discuss", title: "What these do and how they work together",
    text: (n) => n > 1 ? "Explain what these steps do and how they work together: what each one reads and writes, and how they route to each other." : "Explain what this step does: what it reads and writes, and where it routes." },
  { id: "review", label: "Review design", mode: "discuss", title: "What is unclear, missing, redundant or fragile, and what to improve",
    text: (n) => `Review the design of ${n > 1 ? "these steps" : "this step"}: what is unclear, missing, redundant or fragile (instructions, ports, data, routes), and what would you change? Don't change anything yet.` },
  { id: "refine", label: "Refine", mode: "propose", title: "Ask for a design that improves them (you review it before Apply)",
    text: (n) => `Refine ${n > 1 ? "these steps" : "this step"}: improve their instructions, ports, data and routes where it helps, keep what they do, and keep the rest of the workflow working.` },
];

export default function StudioCopilot({ store, definition, name, current, selection, onApply, shown }: Props) {
  const base = storePath(store);
  const [avail, setAvail] = useState<Availability | null>(null);
  const [threads, setThreads] = useState<Summary[] | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [custom, setCustom] = useState(false);
  const [catalog, setCatalog] = useState<ModelList | null>(null);
  const [variant, setVariant] = useState("");
  const levels = catalog ? variantsFor(catalog, model.trim()) : [];
  const pickModel = (id: string) => {
    setModel(id);
    if (!catalog || !variantsFor(catalog, id.trim()).includes(variant)) setVariant("");
  };
  const [listFailed, setListFailed] = useState(false);
  useEffect(() => {
    if (!provider) return;
    let active = true;
    providerModels(provider).then(list => { if (active) setCatalog(list); })
      .catch(() => { if (active) setListFailed(true); });
    return () => { active = false; };
  }, [provider]);
  const [text, setText] = useState("");
  const [about, setAbout] = useState(true);
  // a new selection is what the next message is about again
  const selKey = selection.join("\n");
  useEffect(() => { setAbout(true); }, [selKey]);
  const [agents, setAgents] = useState<"live" | "local">("live");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState<string | null>(null);
  const log = useRef<HTMLDivElement | null>(null);

  const loadThread = useCallback(async (id: string) => setThread(await sget<Thread>(`${base}/copilot/threads/${cap(id)}`)), [base]);
  const loadAll = useCallback(async () => {
    try {
      const [a, l] = await Promise.all([sget<Availability>(`${base}/copilot`), sget<{ threads: NonNullable<typeof threads> }>(`${base}/workflows/${cap(definition)}/copilot`)]);
      setAvail(a);
      setThreads(l.threads);
      if (l.threads[0]) await loadThread(l.threads[0].thread);
    } catch (e) { setError(errText(e)); }
  }, [base, definition, loadThread]);
  const started = useRef(false);
  useEffect(() => { if (shown && !started.current) { started.current = true; void loadAll(); } }, [shown, loadAll]);
  // an answer is written in the background: the thread is read again until no answer is pending
  const waiting = pendingOf(thread);
  useEffect(() => {
    if (!waiting || !thread) return;
    const t = window.setTimeout(() => { loadThread(thread.thread).catch((e) => setError(errText(e))); }, 800);
    return () => window.clearTimeout(t);
  }, [waiting, thread, loadThread]);
  const count = thread?.messages.length ?? 0;
  useEffect(() => { log.current?.scrollTo?.({ top: log.current.scrollHeight }); }, [count, waiting]);

  const start = async () => {
    setError(null); setBusy(true);
    try {
      const t = await spost<Thread>(`${base}/copilot/threads`, { workflow: definition, provider, model: model.trim(), variant, requestId: requestId("copilot-thread") });
      setThread(t);
      setThreads((l) => [{ ...t, messages: 0 }, ...(l ?? [])]);
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  const send = async (mode: "discuss" | "propose", words = text, clear = words === text) => {
    if (!thread) return;
    setError(null); setStale(null); setBusy(true);
    try {
      const now = current();
      const targets = about ? selection : [];
      await spost(`${base}/copilot/threads/${cap(thread.thread)}/messages`, { text: words.trim(), mode, ...(targets.length > 1 ? { targets } : { target: targets[0] ?? null }), workflow: now.body, requestId: requestId("copilot-msg") });
      if (clear) setText("");
      await loadThread(thread.thread);
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  const apply = async (m: Message) => {
    setError(null); setStale(null); setBusy(true);
    try {
      const now = current();
      if (now.readOnly) throw new Error(now.readOnly);
      // the server keeps what it applied: asked again on the same base (a lost reply, a failed refresh) it returns
      // the same body and freezes nothing more
      const r = await spost<CopilotApplied>(`${base}/copilot/messages/${cap(m.message)}/apply`, { workflow: now.body, agents, requestId: requestId("copilot-apply") });
      await onApply(r, now.body);
    } catch (e) {
      if (e instanceof ApiError && (e.code === "stale_proposal" || e.code === "stale_revision")) setStale(m.message);
      setError(errText(e));
    } finally {
      // whatever happened, the proposal is shown as the server has it (applied: Put into working copy recovers)
      await loadThread(thread!.thread).catch(() => undefined);
      setBusy(false);
    }
  };
  const discard = async (m: Message) => {
    setError(null);
    try { await spost(`${base}/copilot/messages/${cap(m.message)}/discard`, {}); await loadThread(thread!.thread); } catch (e) { setError(errText(e)); }
  };
  const fix = (m: Message) => {
    const errs = (m.proposal?.diagnostics ?? m.meta?.diagnostics ?? []).filter((d) => (d.severity ?? "error") === "error");
    void send("propose", `Fix these problems of your last design and keep everything else: ${errs.map((d) => `${d.path}: ${d.message}`).join("; ")}`);
  };
  const regenerate = (m: Message) => {
    const ask = thread?.messages.find((x) => x.seq === m.seq - 1);
    void send("propose", `The workflow changed since your last design. Make it again from what it is now${ask?.text ? `, for: ${ask.text}` : ""}`);
  };

  if (!avail) return <div className="small muted" data-testid="as-cp" data-state="loading">{error ?? "Loading the Copilot…"}</div>;
  const now = current();
  const designLabel = now.empty ? "Generate workflow" : "Propose change";
  const head = (
    <p className="small muted" data-testid="as-cp-intro">
      Describe what {name} should do in your own words — you don&apos;t need to know how Studio works. Discuss it first, or ask it to {now.empty ? "generate the workflow" : "change it"}.
      You review every proposal; nothing changes until you Apply it. Apply freezes the new and changed Agents at once (Undo
      of the graph does not remove them); the workflow itself is not saved, frozen or run by the Copilot.
    </p>
  );
  if (!thread) return (
    <div className="as-cp" data-testid="as-cp" data-state={avail.available ? "choose" : "unavailable"}>
      <h4>Copilot <span className="muted small">design with an agent</span></h4>
      {head}
      {!avail.available ? <div className="small error-text" role="alert" data-testid="as-cp-unavailable">The Copilot is unavailable: {avail.reason}</div> : (
        <form className="as-row as-cp-choose" onSubmit={(e) => { e.preventDefault(); if (provider) void start(); }}>
          <label className="small">Answered by{" "}
            <select value={provider} disabled={busy} onChange={(e) => {
              setProvider(e.target.value); setModel(""); setVariant(""); setCustom(false); setCatalog(null); setListFailed(false);
            }} data-testid="as-cp-provider" aria-label="Agent CLI that answers">
              <option value="">Choose an agent CLI…</option>
              {avail.providers.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
          {provider && <label className="small">Model{" "}
            <select value={custom ? "__custom__" : model} disabled={busy || (!catalog && !listFailed) || catalog?.can_select_model === false}
              onChange={(e) => {
                const other = e.target.value === "__custom__";
                setCustom(other); pickModel(other ? "" : e.target.value);
              }} data-testid="as-cp-model" aria-label="Model">
              <option value="">{!catalog && !listFailed ? "Loading models…" : "Default"}{catalog?.default_model ? ` (${catalog.default_model})` : ""}</option>
              {catalog?.models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
              <option value="__custom__">Other…</option>
            </select>
          </label>}
          {custom && <input value={model} disabled={busy} onChange={e => pickModel(e.target.value)} placeholder="Model ID" size={24} data-testid="as-cp-model-id" aria-label="Model ID" />}
          {levels.length > 0 && <label className="small">Reasoning{" "}
            <select value={variant} disabled={busy} onChange={e => setVariant(e.target.value)} data-testid="as-cp-variant" aria-label="Reasoning level">
              <option value="">Default{catalog?.default_variant ? ` (${catalog.default_variant})` : ""}</option>
              {levels.map(level => <option key={level} value={level}>{level}</option>)}
            </select>
          </label>}
          {listFailed && <span className="small muted" role="status">Couldn’t load models. Use Default or enter an ID under Other…</span>}
          <button className="btn small primary" disabled={!provider || busy} data-testid="as-cp-start"
            title="Start a conversation: each message is sent to this agent CLI on this host">Start Copilot</button>
        </form>
      )}
      {avail.available && <p className="small muted" data-testid="as-cp-scope">By starting, you opt in to sending each message to the agent CLI you choose, on this
        host, together with this workflow, the selected or marked steps, the conversation so far and the project&apos;s Agents (names, instructions, ports). The
        conversation is kept in this store, so you can come back to it.</p>}
      {avail.available && provider && <p className="small muted" data-testid="as-cp-behaviour">{String(avail.behaviour[provider] ?? "")}</p>}
      {!!threads?.length && <p className="small muted">Earlier conversations: {threads.map((t) => <button key={t.thread} className="link-btn" onClick={() => void loadThread(t.thread)} data-testid="as-cp-thread">{answeringWith(t)} ({t.messages})</button>)}</p>}
      {error && <div className="small error-text" role="alert" data-testid="as-cp-error">{error}</div>}
    </div>
  );
  return (
    <div className="as-cp" data-testid="as-cp" data-state={waiting ? "answering" : "ready"} data-thread={thread.thread}>
      <div className="as-row">
        <h4>Copilot <span className="muted small" data-testid="as-cp-who">{answeringWith(thread)}</span></h4>
        <button className="btn small" onClick={() => setThread(null)} data-testid="as-cp-new" title="Start another conversation (this one is kept)">New conversation</button>
      </div>
      {!thread.messages.length && head}
      <div className="as-cp-log" ref={log} data-testid="as-cp-log">
        {thread.messages.map((m) => <CopilotMessage key={m.message} m={m} busy={busy} readOnly={now.readOnly} stale={stale === m.message}
          canPlace={!!m.proposal?.base && canonicalJson(m.proposal.base) === canonicalJson(now.body)}
          onApply={() => void apply(m)} onDiscard={() => void discard(m)} onFix={() => fix(m)} onRegenerate={() => regenerate(m)} />)}
      </div>
      {thread.messages.some((m) => m.proposal && m.proposalStatus === "open" && m.proposal.agents.some((a) => a.change === "new")) && (
        <label className="small" title="The model the new Agents answer with when the workflow runs">New Agents answer with{" "}
          <select value={agents} onChange={(e) => setAgents(e.target.value as "live" | "local")} data-testid="as-cp-agents">
            <option value="live">{thread.provider}{thread.model ? ` · ${thread.model}` : ""} (live)</option>
            <option value="local">the local test model</option>
          </select>
        </label>
      )}
      <form className="as-cp-compose" onSubmit={(e) => { e.preventDefault(); if (text.trim()) void send("discuss"); }}>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} placeholder={now.empty ? `e.g. ${COPILOT_EXAMPLE}` : "What should change? e.g. “have a person approve the answer before it is sent”"}
          aria-label="Message to the Copilot" data-testid="as-cp-text" onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && text.trim()) { e.preventDefault(); void send("discuss"); } }} />
        <div className="as-row">
          {selection.length > 0 && <label className="small" data-testid="as-cp-about-label" data-count={selection.length}
            title={selection.length > 1 ? "The Copilot reads your message as being about these marked and selected parts together (it keeps the rest working). Shift+ or Ctrl+click nodes on the canvas to add or remove them." : "The Copilot reads your message as being about the selected step (it keeps the rest working). Shift+ or Ctrl+click more nodes to discuss several together."}>
            <input type="checkbox" checked={about} onChange={(e) => setAbout(e.target.checked)} data-testid="as-cp-about" /> about{" "}
            {selection.length > 1 ? <span data-testid="as-cp-about-list">{selection.length} selected: {selection.map((k, i) => <span key={k}>{i ? ", " : ""}<code>{label(k)}</code></span>)}</span> : <code>{label(selection[0])}</code>}</label>}
          <button className="btn small" disabled={busy || waiting || !text.trim()} data-testid="as-cp-discuss" title="Talk it through: the Copilot answers and asks about what is unclear (no design)">Discuss</button>
          <button type="button" className="btn small primary" disabled={busy || waiting || (!text.trim() && !thread.messages.length)} onClick={() => void send("propose")} data-testid="as-cp-propose"
            title={text.trim() ? "Ask for a design of this message (and the conversation so far)" : "Ask for a design from the conversation so far"}>{designLabel}</button>
          {waiting && <span className="small muted" role="status" data-testid="as-cp-waiting">the Copilot is answering…</span>}
        </div>
        {selection.length > 0 && about && !now.empty && (
          <div className="as-row small" role="group" aria-label="Ask about the selection" data-testid="as-cp-asks">
            <span className="muted">Ask about {selection.length > 1 ? `these ${selection.length}` : "it"}:</span>
            {ASKS.map((a) => <button key={a.id} type="button" className={`btn small${a.mode === "propose" ? " primary" : ""}`} disabled={busy || waiting || (a.mode === "propose" && !!now.readOnly)}
              onClick={() => void send(a.mode, text.trim() ? `${a.text(selection.length)}\n\n${text.trim()}` : a.text(selection.length), !!text.trim())} data-testid={`as-cp-ask-${a.id}`}
              title={`${a.title}${text.trim() ? " (your message is added to it)" : ""}`}>{a.label}</button>)}
          </div>
        )}
      </form>
      {error && <div className="small error-text" role="alert" data-testid="as-cp-error">{error}</div>}
    </div>
  );
}

function CopilotMessage({ m, busy, readOnly, stale, canPlace, onApply, onDiscard, onFix, onRegenerate }: { m: Message; busy: boolean; readOnly: string | null; stale: boolean; canPlace: boolean; onApply: () => void; onDiscard: () => void; onFix: () => void; onRegenerate: () => void }) {
  if (m.role === "author") return (
    <div className="as-cp-msg author" data-testid="as-cp-msg" data-role="author" data-mode={m.mode}>
      <b className="small">You{m.mode === "propose" ? " (asked for a design)" : ""}{targetsOf(m).length ? <> · about {targetsOf(m).map((k, i) => <span key={k}>{i ? ", " : ""}<code>{label(k)}</code></span>)}</> : null}</b>
      <div className="as-cp-text">{m.text || <span className="muted">Generate the design from our conversation.</span>}</div>
    </div>
  );
  const p = m.proposal;
  const errs = (p?.diagnostics ?? []).filter((d) => (d.severity ?? "error") === "error");
  const warns = (p?.diagnostics ?? []).filter((d) => d.severity && d.severity !== "error");
  return (
    <div className="as-cp-msg copilot" data-testid="as-cp-msg" data-role="copilot" data-status={m.status} data-proposal={p ? m.proposalStatus ?? "" : ""}>
      <b className="small">Copilot</b>
      {m.status === "pending" ? <div className="small muted">thinking…</div>
        : m.status === "failed" ? <div className="small error-text" data-testid="as-cp-failed">No answer: {m.error}</div>
          : <div className="as-cp-text" data-testid="as-cp-reply">{m.text}</div>}
      {!!m.meta?.questions?.length && <ul className="small" data-testid="as-cp-questions">{m.meta.questions.map((q, i) => <li key={i}>{q}</li>)}</ul>}
      {m.meta?.ready && !p && <div className="small muted" data-testid="as-cp-ready">Ready to design: choose Generate when you are.</div>}
      {!!m.meta?.assumptions?.length && <div className="small muted" data-testid="as-cp-assumptions">Assumed: {m.meta.assumptions.join("; ")}</div>}
      {!p && m.meta?.unrealised && (
        <div className="as-cp-proposal" data-testid="as-cp-unrealised" data-valid="false">
          <div className="small error-text">This design could not be previewed, so it cannot be applied. Its problems:</div>
          <ul className="as-diags small" data-testid="as-cp-diags">{(m.meta.diagnostics ?? []).map((d, i) => <li key={i} className="error-text" data-code={d.code}>
            <code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>
          <div className="as-row"><button className="btn small primary" disabled={busy} onClick={onFix} data-testid="as-cp-fix">Ask Copilot to fix</button></div>
        </div>
      )}
      {p && (
        <div className="as-cp-proposal" data-testid="as-cp-proposal" data-valid={p.valid ? "true" : "false"} data-status={m.proposalStatus ?? ""}>
          {!!p.agents.length && <div className="small" data-testid="as-cp-agents-list"><b>Agents</b><ul>{p.agents.map((a) => (
            <li key={a.name} data-testid="as-cp-agent" data-change={a.change} data-name={a.name}>
              <b>{a.name}</b> — {a.change === "new" ? "new" : `changed (${a.fields.join(", ")}), r${a.from?.number} → r${a.number}`}
              <div className="muted">{a.instructions}</div>
              <div className="muted">in: {Object.keys(a.interface.inputs ?? {}).join(", ") || "–"} · out: {Object.keys(a.interface.outputs ?? {}).join(", ") || "–"}</div>
            </li>))}</ul></div>}
          <div className="small"><b>Changes</b>
            <ul data-testid="as-cp-diff">{p.diff.map((d, i) => <li key={i} data-change={d.change} data-item={d.item}>{d.text}</li>)}{!p.diff.length && <li className="muted">the graph stays as it is</li>}</ul>
          </div>
          {(errs.length > 0 || warns.length > 0) && <ul className="as-diags small" data-testid="as-cp-diags">{[...errs, ...warns].map((d, i) => <li key={i} className={i < errs.length ? "error-text" : "muted"} data-code={d.code}><code>{d.path || "·"}</code> {d.message}</li>)}</ul>}
          {!!p.callers.interfaceChanges.length && <div className="small" data-testid="as-cp-callers" data-affected={p.callers.affected ? "true" : "false"}>
            <b>What callers see</b>: {p.callers.interfaceChanges.join("; ")}.
            {p.callers.callers.length ? <> Called by {p.callers.callers.map((c) => `${c.name} at ${c.site} (pins r${c.pins})`).join(", ")}: each keeps calling the revision it pins; once you freeze this, pinning the new revision there needs the call adjusted.</> : " No other workflow calls it."}
          </div>}
          {!!p.users.length && <div className="small muted" data-testid="as-cp-users">Also used by {p.users.map((u) => `${u.name} (${u.agent} r${u.pins})`).join(", ")}: they keep the revision they pin.</div>}
          {m.proposalStatus === "open" ? (
            <div className="as-row">
              <button className="btn small primary" disabled={busy || !p.valid || !!readOnly} onClick={onApply} data-testid="as-cp-apply"
                title={readOnly ?? (p.valid ? "Freeze the Agents above and put this graph into the working copy (Undo restores the graph; save or freeze it yourself)" : "The design has errors: ask the Copilot to fix them")}>Apply to draft</button>
              {!p.valid && <button className="btn small" disabled={busy} onClick={onFix} data-testid="as-cp-fix">Ask Copilot to fix</button>}
              {stale && <button className="btn small" disabled={busy} onClick={onRegenerate} data-testid="as-cp-regenerate" title="The workflow or an Agent changed since this proposal: ask for it again on what is there now">Regenerate</button>}
              <button className="btn small" disabled={busy} onClick={onDiscard} data-testid="as-cp-discard">Discard</button>
            </div>
          ) : <div className="as-row small muted" data-testid="as-cp-closed">{m.proposalStatus === "applied" ? "Applied: its Agents are frozen; Undo restores the graph only." : "Discarded."}
            {m.proposalStatus === "applied" && canPlace && <button className="btn small" disabled={busy || !!readOnly} onClick={onApply} data-testid="as-cp-place"
              title="The working copy is still what this proposal was made on: put its graph in (nothing is frozen again)">Put into working copy</button>}</div>}
        </div>
      )}
    </div>
  );
}
