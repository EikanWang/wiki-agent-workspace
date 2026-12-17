/* New Project / Agent (backend: studio/planner.py): describe a project in your own words to one of this host's agent
   CLIs. The agent asks what is unclear as questions with choices (pick one or several, or type your own answer), then
   plans the project: its workflows (each a complete graph of steps) and the Agents they share, previewed and
   validated here. Only Create project changes anything: a new project with its Agents frozen and each workflow saved
   as a draft, opened in the Designer. The conversation is kept in the workspace, so it can be continued later. */
import { useCallback, useEffect, useRef, useState } from "react";
import { type Diag, requestId, sget, spost, storePath } from "../agentStudioApi";
import { type AgentConfig, AgentPicker, AgentReceipt } from "../AgentPreferences";
import { answeringWith, useStudioAgent } from "./AgentCliChoice";
import { cap, errText } from "./common";

export const PROJECT_EXAMPLE = "A project for our support team: answer customer questions from the documents we paste in, with the sources, and have the facts checked before I see the answer. Also a separate check of a draft reply before it is sent.";

interface Question { id: string; question: string; choices: string[]; multiple: boolean }
interface PlanWorkflow { name: string; purpose: string; inputs: string[]; outputs: string[]; steps: { item: string; text: string }[]; diagnostics: Diag[]; valid: boolean }
interface PlanAgent { name: string; instructions: string; interface: { inputs?: Record<string, unknown>; outputs?: Record<string, unknown> } }
interface Plan { valid: boolean; project: { name: string; summary: string }; workflows: PlanWorkflow[]; agents: PlanAgent[]; diagnostics: Diag[]; live: { provider: string; model: string } }
interface Message {
  message: string; seq: number; role: "author" | "agent"; mode: "discuss" | "propose"; text: string; status: "pending" | "done" | "failed"; error: string | null;
  meta: { questions?: Question[]; ready?: boolean; assumptions?: string[]; unrealised?: boolean; diagnostics?: Diag[]; created?: Created; answers?: { to: string }; agent?: AgentConfig };
  plan: Plan | null; planStatus: "open" | "created" | "discarded" | "superseded" | null; answered: boolean;
}
interface Thread { thread: string; title: string; provider: string; model: string; variant: string; project: { project: string; name: string | null } | null; messages: Message[] }
interface ThreadRow { thread: string; title: string; provider: string; model: string; variant: string; messages: number; project: string | null }
interface Status { available: boolean; reason: string | null; providers: string[]; behaviour: Record<string, unknown>; threads: ThreadRow[] }
export interface Created { project: string; name: string; first: string; workflows: { definition: string; name: string }[]; replayed?: boolean }
type Answer = { choices: string[]; custom: string };

const errorsOf = (l: Diag[] | undefined) => (l ?? []).filter((d) => (d.severity ?? "error") === "error");

/** A failed POST may already have committed. Retry the same payload against its original receipt. */
function useRetryPost<T>(tag: string, threadId?: string) {
  const attempt = useRef<{ key: string; id: string } | null>(null);
  useEffect(() => { attempt.current = null; }, [threadId]);
  return async (path: string, body: object) => {
    const key = JSON.stringify([path, body]);
    const id = attempt.current?.key === key ? attempt.current.id : requestId(tag);
    attempt.current = { key, id };
    const result = await spost<T>(path, { ...body, requestId: id });
    attempt.current = null;
    return result;
  };
}

export default function StudioProjectAgent({ store, onCreated, onOpen, onClose }: {
  store: string;
  /** A project was created from a plan: refresh the projects and open its first workflow. */
  onCreated: (c: Created) => void;
  /** Open a project an earlier conversation created. */
  onOpen: (project: string) => void;
  onClose: () => void;
}) {
  const base = storePath(store);
  const [status, setStatus] = useState<Status | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const startThread = useRetryPost<Thread>("planner-thread", thread?.thread);
  const postTurn = useRetryPost<{ answer: string }>("planner-msg", thread?.thread);
  // the agent of the next conversation: this action's own choice over the Studio agent preferences
  const [agent, setAgent] = useState<AgentConfig>({});
  const chosen = useStudioAgent(agent, status?.providers);
  const [text, setText] = useState("");
  // the author's choices and own answers to the questions of the agent's last answer (`to`), sent with any message
  const [draft, setDraft] = useState<{ to: string; by: Record<string, Answer> } | null>(null);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [pollFailed, setPollFailed] = useState(0);
  // the answer just asked for: waited for even when the read after sending failed (the thread shown is older)
  const [awaiting, setAwaiting] = useState<string | null>(null);
  const [agents, setAgents] = useState<"live" | "local">("live");
  const log = useRef<HTMLDivElement | null>(null);
  // the conversation the author wants shown: undefined until they choose (the newest open one is then resumed), null
  // for the start screen. A read answered after another choice is dropped.
  const want = useRef<string | null | undefined>(undefined);

  const load = useCallback(async (id: string) => {
    const t = await sget<Thread>(`${base}/planner/threads/${cap(id)}`);
    if (want.current === id) setThread(t);
    return t;
  }, [base]);
  const open = (id: string) => {
    want.current = id; setError(null); setDraft(null); setText(""); setAwaiting(null);
    load(id).catch((e) => { if (want.current === id) setError(errText(e)); });
  };
  const refreshList = useCallback(() => {
    sget<Status>(`${base}/planner`).then((s) => setStatus(s)).catch(() => undefined);
  }, [base]);
  useEffect(() => {
    let live = true;
    sget<Status>(`${base}/planner`).then(async (s) => {
      if (!live) return;
      setStatus(s);
      // continue the newest conversation that has not created its project yet, unless the author chose meanwhile
      const resume = s.threads.find((t) => !t.project);
      if (resume && want.current === undefined) {
        want.current = resume.thread;
        await load(resume.thread);
      }
    }).catch((e) => { if (live) setError(errText(e)); });
    return () => { live = false; };
  }, [base, load]);
  const waiting = !!thread && (thread.messages.some((m) => m.status === "pending")
    || (awaiting !== null && !thread.messages.some((m) => m.message === awaiting)));
  useEffect(() => {
    if (!waiting || !thread) return;
    const id = thread.thread;
    // a failed read is tried again, later each time (at most every 10 s), until the answer is in
    const t = window.setTimeout(() => {
      load(id).then(() => setPollFailed(0)).catch(() => { if (want.current === id) setPollFailed((n) => n + 1); });
    }, pollFailed ? Math.min(10000, 1000 * 2 ** pollFailed) : 800);
    return () => window.clearTimeout(t);
  }, [waiting, thread, load, pollFailed]);
  const wasWaiting = useRef(false);
  useEffect(() => {
    if (wasWaiting.current && !waiting) refreshList();  // the list's titles and counts follow the answer
    wasWaiting.current = waiting;
  }, [waiting, refreshList]);
  const count = thread?.messages.length ?? 0;
  useEffect(() => { log.current?.scrollTo?.({ top: log.current.scrollHeight }); }, [count, waiting]);

  const done = !!thread?.project;
  const lastAgent = thread ? [...thread.messages].reverse().find((m) => m.role === "agent") : undefined;
  const asking = !!lastAgent && !done && !lastAgent.answered && lastAgent.status === "done" && !!lastAgent.meta.questions?.length ? lastAgent : undefined;
  const answersOf = asking && draft?.to === asking.message ? draft.by : {};
  const items = (asking?.meta.questions ?? []).map((q) => ({ question: q.id, choices: answersOf[q.id]?.choices ?? [], custom: answersOf[q.id]?.custom ?? "" }))
    .filter((a) => a.choices.length || a.custom.trim());
  const canSend = (mode: "discuss" | "propose") => !!thread && !done && !busy && !waiting
    && (!!text.trim() || !!items.length || (mode === "propose" && !!thread.messages.length));

  const start = async () => {
    setError(null); setBusy(true);
    try {
      const t = await startThread(`${base}/planner/threads`, { agent });
      want.current = t.thread;
      setThread(t); setDraft(null); setAwaiting(null);
      setAgent({});  // a one-off choice: the next conversation starts from the preferences again
      setStatus((s) => s && { ...s, threads: [{ thread: t.thread, title: t.title, provider: t.provider, model: t.model, variant: t.variant, messages: 0, project: null }, ...s.threads] });
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  /** Send the message box and every answer chosen or typed to the open questions, whichever button or key sends. */
  const send = async (mode: "discuss" | "propose") => {
    if (!thread || sending.current || !canSend(mode)) return;
    const id = thread.thread, sent = text;
    sending.current = true; setError(null); setBusy(true);
    try {
      const r = await postTurn(`${base}/planner/threads/${cap(id)}/messages`, { text: text.trim(), mode,
        ...(asking && items.length ? { answers: { to: asking.message, items } } : {}) });
      // only what was sent leaves the box: words typed while it was being sent stay
      setText((cur) => cur === sent ? "" : cur.startsWith(sent) ? cur.slice(sent.length).trimStart() : cur);
      setDraft(null); setPollFailed(0);
      if (want.current === id) setAwaiting(r.answer);
      refreshList();
      await load(id).catch(() => { if (want.current === id) setPollFailed(1); });
    } catch (e) { setError(errText(e)); } finally { sending.current = false; setBusy(false); }
  };
  const create = async (m: Message, name: string) => {
    if (!thread || sending.current) return;
    const id = thread.thread;
    sending.current = true; setError(null); setBusy(true);
    try {
      const c = await spost<Created>(`${base}/planner/messages/${cap(m.message)}/create`, { name: name.trim(), agents, requestId: requestId("planner-create") });
      // the conversation and the list show the project whether or not it is opened now (opening can be declined)
      refreshList();
      void load(id).catch(() => undefined);
      onCreated(c);
    } catch (e) {
      setError(errText(e));
      await load(id).catch(() => undefined);
    } finally { sending.current = false; setBusy(false); }
  };
  const discard = async (m: Message) => {
    if (!thread) return;
    setError(null);
    try { await spost(`${base}/planner/messages/${cap(m.message)}/discard`, {}); await load(thread.thread); } catch (e) { setError(errText(e)); }
  };
  /** Read the answer again now; the conversation, the awaited answer and the unsent words stay as they are. */
  const retry = () => {
    if (!thread) return;
    const id = thread.thread;
    load(id).then(() => setPollFailed(0)).catch(() => { if (want.current === id) setPollFailed((n) => n + 1); });
  };
  const fix = (m: Message) => {
    const errs = errorsOf(m.plan?.diagnostics ?? m.meta.diagnostics);
    setText(`Fix these problems of your last plan and keep everything else: ${errs.map((d) => `${d.path}: ${d.message}`).join("; ")}`);
  };

  const head = (
    <div className="as-row as-pa-head">
      <strong>New project with an agent</strong>
      {thread && <button className="btn small" disabled={busy} onClick={() => { want.current = null; setThread(null); setText(""); setDraft(null); setError(null); setAwaiting(null); refreshList(); }} data-testid="as-pa-new"
        title="Start another conversation (this one is kept)">New conversation</button>}
      <button className="btn small" onClick={onClose} data-testid="as-pa-close">Close</button>
    </div>
  );
  if (!status) return <section className="as-pa" aria-label="New project with an agent" data-testid="as-pa" data-state="loading">
    {head}<div className="small muted">{error ?? "Loading…"}</div></section>;
  if (!thread) return (
    <section className="as-pa" aria-label="New project with an agent" data-testid="as-pa" data-state={status.available ? "choose" : "unavailable"}>
      {head}
      <p className="small muted" data-testid="as-pa-intro">Describe what you need in your own words — you don&apos;t need to know how Studio works. The agent
        asks about what is unclear (pick an answer or type your own), then plans a project: its workflows, step by step, and the Agents they use. You review the plan;
        nothing is created until you choose Create project.</p>
      {!status.available ? <div className="small error-text" role="alert" data-testid="as-pa-unavailable">The Project Agent is unavailable: {status.reason}</div> : (
        <form className="as-row as-pa-choose" onSubmit={(e) => { e.preventDefault(); if (chosen.ok && !busy) void start(); }}>
          <span className="small">Answered by</span>
          <AgentPicker feature="studio" value={agent} onChange={setAgent} disabled={busy} />
          <button className="btn small primary" disabled={!chosen.ok || busy} data-testid="as-pa-start"
            title="Start a conversation: each message is sent to this agent CLI on this host">Start</button>
          {chosen.problem && <span className="small muted" data-testid="as-pa-agent-problem">{chosen.problem}</span>}
        </form>
      )}
      {status.available && <p className="small muted" data-testid="as-pa-scope">By starting, you opt in to sending each message to the agent CLI you choose, on this
        host, together with the conversation so far and what Studio&apos;s workflows can do. The conversation is kept in this workspace, so you can come back to it.</p>}
      {status.available && chosen.ok && <p className="small muted">{String(status.behaviour[chosen.provider] ?? "")}</p>}
      {!!status.threads.length && <div className="small muted" data-testid="as-pa-threads">Earlier conversations:
        <ul>{status.threads.map((t) => <li key={t.thread} data-testid="as-pa-thread-row" data-thread={t.thread}>
          <button className="link-btn" disabled={busy} onClick={() => open(t.thread)} data-testid="as-pa-thread" data-project={t.project ?? ""}>{t.title}</button>
          {" "}<span data-testid="as-pa-thread-info">({answeringWith(t)}, {t.messages} messages{t.project ? ", project created" : ""})</span>
        </li>)}</ul>
      </div>}
      {error && <div className="small error-text" role="alert" data-testid="as-pa-error">{error}</div>}
    </section>
  );
  const enter = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void send("discuss"); }
  };
  return (
    <section className="as-pa" aria-label="New project with an agent" data-testid="as-pa" data-state={waiting ? "answering" : done ? "created" : "ready"} data-thread={thread.thread}>
      {head}
      <div className="small muted" data-testid="as-pa-who">{thread.title} · answered by {answeringWith(thread)}</div>
      <div className="as-pa-log" ref={log} data-testid="as-pa-log">
        {!thread.messages.length && <p className="small muted">Start by describing the project: what it should do, what you will give it and what you want back.</p>}
        {thread.messages.map((m) => <PlannerMessage key={m.message} m={m} busy={busy || waiting} agents={agents} onAgents={setAgents}
          closed={done} latest={m === lastAgent}
          questions={m === asking ? <Questions questions={m.meta.questions ?? []} busy={busy || waiting} answers={answersOf} ready={canSend("discuss") && !!items.length}
            onChange={(by) => setDraft({ to: m.message, by })} onSend={(mode) => void send(mode)} onKey={enter} /> : null}
          onCreate={(name) => void create(m, name)} onDiscard={() => void discard(m)} onFix={() => fix(m)}
          onOpen={thread.project?.name ? () => onOpen(thread.project!.project) : undefined} />)}
      </div>
      {waiting && pollFailed > 0 && <div className="as-row small error-text" role="alert" data-testid="as-pa-poll-failed">Couldn&apos;t read the answer; trying again…
        <button className="btn small" onClick={retry} data-testid="as-pa-poll-retry">Retry now</button></div>}
      {done ? <div className="as-row small" data-testid="as-pa-done">{thread.project?.name ? `This conversation created the project ${thread.project.name}.` : "This project was removed."}
        <button className="btn small primary" disabled={!thread.project?.name} onClick={() => onOpen(thread.project!.project)} data-testid="as-pa-open">Open project</button></div> : (
        <form className="as-pa-compose" onSubmit={(e) => { e.preventDefault(); void send("discuss"); }}>
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} placeholder={thread.messages.length ? "Add details or answer in your own words…" : `e.g. ${PROJECT_EXAMPLE}`}
            aria-label="Message to the Project Agent" data-testid="as-pa-text" onKeyDown={enter} />
          <div className="as-row">
            <button className="btn small" disabled={!canSend("discuss")} data-testid="as-pa-discuss"
              title="The agent answers and asks about what is unclear (no plan yet); your answers to its questions are sent too">Discuss</button>
            <button type="button" className="btn small primary" disabled={!canSend("propose")} onClick={() => void send("propose")}
              data-testid="as-pa-propose" title="Ask for the plan of the whole project from this conversation (your answers to its questions are sent too; you review the plan before anything is created)">Plan project</button>
            {!!items.length && <span className="small muted" data-testid="as-pa-with-answers">with your {items.length} answer{items.length === 1 ? "" : "s"}</span>}
            {waiting && <span className="small muted" role="status" data-testid="as-pa-waiting">the agent is answering…</span>}
          </div>
        </form>
      )}
      {error && <div className="small error-text" role="alert" data-testid="as-pa-error">{error}</div>}
    </section>
  );
}

function Questions({ questions, busy, answers, ready, onChange, onSend, onKey }: {
  questions: Question[]; busy: boolean; answers: Record<string, Answer>; ready: boolean;
  onChange: (by: Record<string, Answer>) => void; onSend: (mode: "discuss" | "propose") => void; onKey: (e: React.KeyboardEvent) => void;
}) {
  const of = (id: string): Answer => answers[id] ?? { choices: [], custom: "" };
  const set = (id: string, a: Answer) => onChange({ ...answers, [id]: a });
  return (
    <form className="as-pa-questions" data-testid="as-pa-questions" onSubmit={(e) => { e.preventDefault(); if (ready) onSend("discuss"); }}>
      {questions.map((q) => {
        const a = of(q.id);
        return <fieldset key={q.id} data-testid="as-pa-question" data-question={q.id} data-multiple={q.multiple ? "true" : "false"}>
          <legend>{q.question}</legend>
          {q.choices.map((c) => <label key={c} className="as-pa-choice">
            <input type={q.multiple ? "checkbox" : "radio"} name={`pa-${q.id}`} checked={a.choices.includes(c)} disabled={busy}
              onChange={(e) => set(q.id, { ...a, choices: q.multiple ? (e.target.checked ? [...a.choices, c] : a.choices.filter((x) => x !== c)) : [c] })}
              data-testid="as-pa-choice" data-choice={c} /> {c}</label>)}
          <input value={a.custom} disabled={busy} onChange={(e) => set(q.id, { ...a, custom: e.target.value })} onKeyDown={onKey}
            placeholder={q.choices.length ? "Or type your own answer" : "Your answer"} aria-label={`Your own answer: ${q.question}`} data-testid="as-pa-custom" />
          {!q.multiple && a.choices.length > 0 && <button type="button" className="link-btn small" disabled={busy} onClick={() => set(q.id, { ...a, choices: [] })}>clear choice</button>}
        </fieldset>;
      })}
      <div className="as-row">
        <button className="btn small" disabled={!ready} data-testid="as-pa-answer" title="Send your answers (and the message box); the agent may ask more">Send answers</button>
        <button type="button" className="btn small primary" disabled={!ready} onClick={() => onSend("propose")} data-testid="as-pa-answer-plan"
          title="Send your answers (and the message box) and ask for the plan of the project now">Send answers and plan</button>
        <span className="small muted">Unanswered questions are left to the agent.</span>
      </div>
    </form>
  );
}

function PlannerMessage({ m, busy, closed, latest, questions, agents, onAgents, onCreate, onDiscard, onFix, onOpen }: {
  m: Message; busy: boolean; agents: "live" | "local"; onAgents: (a: "live" | "local") => void;
  /** the conversation created its project: no plan of it can be created, fixed or discarded any more */
  closed: boolean;
  /** the agent's last answer: only its problems can be sent back to fix (the agent sees that design) */
  latest: boolean;
  /** the open questions' form, for the agent's last answer that asks them */
  questions: React.ReactNode;
  onCreate: (name: string) => void; onDiscard: () => void; onFix: () => void; onOpen?: () => void;
}) {
  // the plan arrives after the message first renders (pending): its name is the default until the author types one
  const [typed, setName] = useState<string | null>(null);
  const name = typed ?? m.plan?.project.name ?? "";
  if (m.role === "author") return (
    <div className="as-pa-msg author" data-testid="as-pa-msg" data-role="author" data-mode={m.mode}>
      <b className="small">You{m.mode === "propose" ? " (asked for the plan)" : ""}</b>
      <div className="as-pa-text">{m.text || <span className="muted">Plan the project from our conversation.</span>}</div>
    </div>
  );
  const p = m.plan;
  const qs = m.meta.questions ?? [];
  return (
    <div className="as-pa-msg agent" data-testid="as-pa-msg" data-role="agent" data-status={m.status} data-plan={p ? m.planStatus ?? "" : ""}>
      <b className="small">Project Agent</b>
      {m.status === "pending" ? <div className="small muted">thinking…</div>
        : m.status === "failed" ? <div className="small error-text" data-testid="as-pa-failed">No answer: {m.error}</div>
          : <div className="as-pa-text" data-testid="as-pa-reply">{m.text}</div>}
      {m.status === "done" && m.meta.agent && <div className="small muted" data-testid="as-pa-answered-with">Answered with <AgentReceipt config={m.meta.agent} /></div>}
      {qs.length > 0 && (questions ?? <ul className="small" data-testid="as-pa-asked">{qs.map((q) => <li key={q.id}>{q.question}{q.choices.length ? <span className="muted"> ({q.choices.join(" · ")})</span> : null}</li>)}</ul>)}
      {m.meta.ready && !p && <div className="small muted" data-testid="as-pa-ready">The agent has what it needs: choose Plan project when you are ready.</div>}
      {!!m.meta.assumptions?.length && <div className="small muted" data-testid="as-pa-assumptions">Assumed: {m.meta.assumptions.join("; ")}</div>}
      {!p && m.meta.unrealised && <div className="as-pa-proposal" data-testid="as-pa-unrealised">
        <div className="small error-text">This plan could not be checked, so no project can be made from it. Its problems:</div>
        <DiagList list={m.meta.diagnostics ?? []} />
        {latest && !closed && <button className="btn small" disabled={busy} onClick={onFix} data-testid="as-pa-fix">Ask the agent to fix</button>}
      </div>}
      {p && <div className="as-pa-proposal as-pa-plan" data-testid="as-pa-plan" data-valid={p.valid ? "true" : "false"} data-status={m.planStatus ?? ""}>
        <div><b data-testid="as-pa-plan-name">{p.project.name}</b>{p.project.summary && <span className="muted"> — {p.project.summary}</span>}</div>
        <div className="small"><b>Workflows</b>
          <ol data-testid="as-pa-workflows">{p.workflows.map((w) => <li key={w.name} data-testid="as-pa-workflow" data-name={w.name} data-valid={w.valid ? "true" : "false"}>
            <b>{w.name}</b>{w.purpose && <span className="muted"> — {w.purpose}</span>}
            <div className="muted">You give it: {w.inputs.join(", ") || "nothing"} · You get back: {w.outputs.join(", ") || "nothing"}</div>
            <details><summary>{w.steps.length} steps</summary><ul data-testid="as-pa-steps">{w.steps.map((s) => <li key={s.item}>{s.text}</li>)}</ul></details>
            <DiagList list={w.diagnostics} />
          </li>)}</ol>
        </div>
        {!!p.agents.length && <details className="small" data-testid="as-pa-agents"><summary><b>Agents</b> ({p.agents.map((a) => a.name).join(", ")})</summary>
          <ul>{p.agents.map((a) => <li key={a.name} data-testid="as-pa-agent" data-name={a.name}><b>{a.name}</b>
            <div className="muted">{a.instructions}</div>
            <div className="muted">in: {Object.keys(a.interface.inputs ?? {}).join(", ") || "–"} · out: {Object.keys(a.interface.outputs ?? {}).join(", ") || "–"}</div>
          </li>)}</ul></details>}
        {m.planStatus === "open" && !closed ? <form className="as-pa-create" onSubmit={(e) => { e.preventDefault(); if (p.valid && name.trim()) onCreate(name); }}>
          <div className="as-row">
            <label className="small">Project name <input value={name} disabled={busy} onChange={(e) => setName(e.target.value)} aria-label="Name of the new project" data-testid="as-pa-name" /></label>
            <label className="small" title="The model the new Agents answer with when the workflows run">Agents answer with{" "}
              <select value={agents} disabled={busy} onChange={(e) => onAgents(e.target.value as "live" | "local")} data-testid="as-pa-agents-model">
                <option value="live">{p.live.provider}{p.live.model ? ` · ${p.live.model}` : ""} (live)</option>
                <option value="local">the local test model</option>
              </select>
            </label>
          </div>
          <div className="as-row">
            <button className="btn small primary" disabled={busy || !p.valid || !name.trim()} data-testid="as-pa-create"
              title={p.valid ? "Create the project: its Agents are frozen and each workflow is saved as a draft you can freeze and run" : "The plan has errors: ask the agent to fix them"}>Create project</button>
            {!p.valid && latest && <button type="button" className="btn small" disabled={busy} onClick={onFix} data-testid="as-pa-fix">Ask the agent to fix</button>}
            <button type="button" className="btn small" disabled={busy} onClick={onDiscard} data-testid="as-pa-discard">Discard</button>
          </div>
        </form> : <div className="as-row small muted" data-testid="as-pa-closed">{m.planStatus === "created" ? <>Created as {m.meta.created?.name ?? "a project"}.
          <button className="btn small" disabled={!onOpen} onClick={onOpen} data-testid="as-pa-open-plan">Open project</button></>
          : m.planStatus === "discarded" ? "Discarded." : "Not used: another plan of this conversation was created."}</div>}
      </div>}
    </div>
  );
}

function DiagList({ list }: { list: Diag[] }) {
  if (!list.length) return null;
  const errs = errorsOf(list);
  const rest = list.filter((d) => !errs.includes(d));
  return <ul className="as-diags small" data-testid="as-pa-diags">{[...errs, ...rest].map((d, i) => <li key={i} className={i < errs.length ? "error-text" : "muted"} data-code={d.code}>
    <code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>;
}
