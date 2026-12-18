/* The Designer's agent discussion (backend: studio/discussion.py): a discussion like every other one of the app — the
   same messages, composer, agent / model / reasoning picker, streaming, Cancel and Retry — about the workflow open
   in this Designer. The author describes what they want in their own words; a message talks it through, Generate /
   Propose change returns a design, previewed under the answer (what changes, the Agents it makes or changes, the
   problems the validator found, the callers whose call no longer fits). Only Apply changes anything: the Agents are
   frozen at once (an Undo of the graph does not remove them) and the graph goes into this Designer's working copy as
   one undoable change. The workflow itself is not saved, frozen or run. A message can carry inputs, in order (MixedInputs:
   documents and pictures, chosen, dropped, pasted or written), or be inputs only; the sent message names them. */
import { useCallback, useEffect, useRef, useState } from "react";
import { AgentSession, ApiError, Message as ChatMessage, get, post } from "../../api";
import { MessageView, useJobStream } from "../DiscussionPanel";
import ModelChoice, { type ModelChoiceValue } from "../ModelChoice";
import { AgentPicker, loadAgentPreferences, useGeneration, type AgentConfig } from "../AgentPreferences";
import { agentConfigOf, syncedChoice } from "../agentChoice";
import { COMPOSER_HINT, composerKeyDown } from "../keys";
import { usePersistentState, writePersistentState } from "../../persist";
import { type Diag, requestId, sget, spost, storePath } from "../agentStudioApi";
import { cap, errText } from "./common";
import { useLive } from "./useLive";
import { MixedInputs, isImage, type MixedItem } from "./MixedInputs";

export const DISCUSSION_EXAMPLE = "I want to ask questions about our documents. Show me where the answer came from. If the documents disagree, tell me. Have somebody double-check the facts and the wording before I see it.";

interface ProviderOption { name: string; available: boolean; reason: string | null; behaviour: unknown; liveAgents: boolean; images?: boolean }
interface Options { providers: ProviderOption[]; default: string | null; liveRuns: boolean; liveReason: string | null }
interface ProposalAgent { name: string; change: "new" | "changed"; instructions: string; interface: { inputs?: Record<string, unknown>; outputs?: Record<string, unknown>; outcomes?: Record<string, string[]> }; fields: string[]; from?: { number: number }; number?: number; live?: boolean }
interface Proposal {
  valid: boolean; diff: { item: string; change: string; text: string }[]; diagnostics: Diag[]; agents: ProposalAgent[];
  callers: { interfaceChanges: string[]; callers: { name: string; site: string; pins: number; revision: number }[]; affected: boolean };
  users: { agent: string; name: string; revision: number; pins: number }[]; target: string | null;
  /** the agent and model that made it; `live`: they, when this host runs live calls with them now (else none) */
  agent: { provider: string; model: string } | null; live: { provider: string; model: string } | null; liveReason: string | null;
}
interface Choice { provider: string | null; model: string | null; variant: string | null }
interface Message {
  message: string; seq: number; role: "author" | "agent"; mode: "discuss" | "propose"; text: string; target: string | null; targets?: string[]; status: "pending" | "done" | "failed"; error: string | null;
  meta: { questions?: string[]; ready?: boolean; assumptions?: string[]; unrealised?: boolean; diagnostics?: Diag[] } | null;
  proposal: (Proposal & { base?: Record<string, unknown> }) | null; proposalStatus: "open" | "applied" | "discarded" | null;
  id: string; content: string; created_at: string | null; job_id: string | null; session_id: string | null; error_code: string | null; error_message: string | null;
  choice: Choice | null; turn_model: ChatMessage["turn_model"];
  /** what the answer ran with (agent_prefs "studio"): agent, model, reasoning level, extra instructions */
  agent_config?: AgentConfig | null;
  /** the inputs sent with an author's message, in order (their names and types; the agent was given them with it) */
  items?: { name: string; mediaType: string }[] | null;
}
interface Thread { thread: string; title: string; provider: string | null; model: string | null; variant: string | null; session: string | null; messages: Message[] }
interface ThreadItem { thread: string; title: string; provider: string | null; model: string | null; messages: number; first: string }
export interface DiscussionApplied { body: Record<string, unknown>; agents: ProposalAgent[]; replayed?: boolean }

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
  onApply: (a: DiscussionApplied, base: Record<string, unknown>) => Promise<void>;
  shown: boolean;
}

const TERMINAL = new Set(["completed", "failed", "cancelled", "interrupted"]);

/** A Studio message in the shape every discussion of the app shows (DiscussionPanel's MessageView). */
function asChat(m: Message): ChatMessage {
  const status = m.status === "pending" ? "running" : m.status === "done" ? "completed" : m.error_code === "CANCELLED" ? "cancelled" : "failed";
  const content = m.role === "author" && !m.text ? (m.items?.length ? "" : "Generate the design from our conversation.") : m.content;
  const out: ChatMessage & { agent_config?: AgentConfig | null } = { id: m.id, role: m.role === "author" ? "user" : "agent", content, status, session_id: m.session_id, job_id: m.job_id,
    created_at: m.created_at ?? "", error_code: m.error_code, error_message: m.error_message, turn_model: m.turn_model };
  out.agent_config = m.agent_config ?? null; // shown by MessageView as the answer's receipt
  return out;
}

/** The picker's label of a thread: its first words, the agent it last ran with and its length (two threads of one
 * workflow are told apart even when they start alike). */
const threadLabel = (t: ThreadItem) => `${t.first ? (t.first.length > 48 ? `${t.first.slice(0, 47)}…` : t.first) : "(no messages yet)"} — ${t.provider ? `${t.provider}${t.model ? ` · ${t.model}` : ""}` : "default agent"} · ${t.messages} message${t.messages === 1 ? "" : "s"}`;
const itemOf = (t: Thread): ThreadItem => ({ thread: t.thread, title: t.title, provider: t.provider, model: t.model, messages: t.messages.length,
  first: firstWords(t.messages.find((m) => m.role === "author" && (m.text || m.items?.length))) });
const firstWords = (m: Message | undefined) => m?.text || (m?.items?.length ? `[${m.items.map((i) => i.name).join(", ")}]` : "");
const NEW = "new";
const NO_ITEMS: MixedItem[] = [];
/** A draft's tries not yet known to be done (see `attempts`). */
interface Attempt { made?: string; thread?: string; message?: { thread: string; sig: string; items: MixedItem[]; id: string } }
/** Whether a request may have been done although its reply did not come (no answer, a server error), rather than
 * refused (then it was not done, and is not tried again with the same id). */
const replyLost = (e: unknown) => !(e instanceof ApiError) || e.status === 0 || e.status >= 500;
const draftKey = (definition: string, sel: string | null) => `studio.discussion.text.${definition}.${sel ?? NEW}`;
const choiceKey = (definition: string, sel: string | null) => `studio.discussion.model.${definition}.${sel ?? NEW}`;
const agentKey = (definition: string, sel: string | null) => `studio.discussion.agent.${definition}.${sel ?? NEW}`;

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

export default function StudioDiscussion({ store, definition, name, current, selection, onApply, shown }: Props) {
  const base = storePath(store);
  const [opts, setOpts] = useState<Options | null>(null);
  const [threads, setThreads] = useState<ThreadItem[] | null>(null);
  // the selected thread (null: a new discussion, not stored until its first message) and what is shown of it: the
  // shown thread is always the selected one (a load that finishes after another selection is dropped)
  const [sel, setSel] = useState<string | null>(null);
  const selRef = useRef<string | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [loading, setLoading] = useState(false);
  const [sessions, setSessions] = useState<Record<string, AgentSession>>({});
  // the composer's draft and agent / model / reasoning choice belong to one thread (and the new discussion)
  const [text, setText] = usePersistentState(draftKey(definition, sel), "");
  const [modelChoice, setModelChoice] = usePersistentState<ModelChoiceValue | null>(choiceKey(definition, sel), null);
  // the next message's own agent (over the "studio" preferences), for that message only; like the draft and the
  // model choice it belongs to one thread (and the new discussion)
  const [agentCfg, setAgentCfg] = usePersistentState<AgentConfig>(agentKey(definition, sel), {});
  // the inputs of the next message, like its draft, belong to one thread (and the new discussion): another thread
  // shows its own, and a file still being read when the thread changes goes to the one it was added to (kept in
  // memory only: they can be large)
  const itemsKey = `${definition}.${sel ?? NEW}`;
  const [drafts, setDrafts] = useState<Record<string, MixedItem[]>>({});
  const [readingIn, setReadingIn] = useState<Record<string, boolean>>({});
  const items = drafts[itemsKey] ?? NO_ITEMS;
  const reading = !!readingIn[itemsKey];
  const setItemsOf = useCallback((k: string, next: MixedItem[]) => setDrafts((d) => {
    if (next.length) return { ...d, [k]: next };
    if (!(k in d)) return d;
    const rest = { ...d }; delete rest[k]; return rest;
  }), []);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  // files still being read in a discussion that was left are not added to it (nor to the one shown): said here
  const [cancelled, setCancelled] = useState<string | null>(null);
  // per draft (itemsKey: a thread, or a workflow's new discussion), until its message is stored: the thread made
  // for a new discussion's first message (`made`), and the request ids of the last try whose reply did not come (a
  // lost reply, a server error; `thread`, `message`). The same request tried again from that draft goes with the
  // same id, so that the server returns what it did then instead of storing it twice; sending from another draft
  // neither uses nor clears them.
  const attempts = useRef(new Map<string, Attempt>());
  const attemptOf = (k: string) => { let a = attempts.current.get(k); if (!a) attempts.current.set(k, (a = {})); return a; };
  // the agent the "studio" preferences give a new discussion (the server answers its first message with it), read
  // again whenever preferences are saved anywhere in the app (a superseded read is dropped)
  const prefsGen = useGeneration();
  const [preferred, setPreferred] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    void loadAgentPreferences("studio").then((p) => { if (alive) setPreferred(p.effective.provider || null); }).catch(() => undefined);
    return () => { alive = false; };
  }, [prefsGen]);
  const agentOf = () => agentConfigOf(agentCfg);
  const pickers = syncedChoice(setModelChoice, setAgentCfg); // one choice of agent / model between the two pickers
  const [about, setAbout] = useState(true);
  // a new selection is what the next message is about again
  const selKey = selection.join("\n");
  useEffect(() => { setAbout(true); }, [selKey]);
  // per proposal: whether its new Agents answer live (with that proposal's own agent) or with the local test model
  const [agentsFor, setAgentsFor] = useState<Record<string, "live" | "local">>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement | null>(null);
  const seq = useRef(0);

  const threadsRef = useRef(threads);
  threadsRef.current = threads;
  const upsertItem = useCallback((t: Thread) => setThreads((l) => {
    const item = itemOf(t), rest = (l ?? []).filter((x) => x.thread !== t.thread);
    return (l ?? []).some((x) => x.thread === t.thread) ? (l ?? []).map((x) => (x.thread === t.thread ? item : x)) : [item, ...rest];
  }), []);
  /** Read thread `id` and show it if it is still the selected one and no later read of it was asked for. */
  const loadThread = useCallback(async (id: string) => {
    const n = ++seq.current;
    const t = await sget<Thread>(`${base}/discussions/threads/${cap(id)}`);
    upsertItem(t);
    if (selRef.current !== id || n !== seq.current) return null;
    setThread(t);
    return t;
  }, [base, upsertItem]);
  const select = useCallback((id: string | null) => {
    selRef.current = id;
    setSel(id);
    setThread(null);
    setError(null); setStale(null);
    if (!id) return;
    setLoading(true);
    loadThread(id).catch((e) => { if (selRef.current === id) setError(errText(e)); }).finally(() => { if (selRef.current === id) setLoading(false); });
  }, [loadThread]);
  const loadOptions = useCallback(async () => {
    try { setOpts(await sget<Options>(`${base}/discussions`)); } catch (e) { setError(errText(e)); }
  }, [base]);
  const loadAll = useCallback(async () => {
    try {
      const [o, l] = await Promise.all([sget<Options>(`${base}/discussions`), sget<{ threads: ThreadItem[] }>(`${base}/workflows/${cap(definition)}/discussions`)]);
      setOpts(o);
      setThreads(l.threads);
      if (l.threads[0] && selRef.current === null) select(l.threads[0].thread);
    } catch (e) { setError(errText(e)); }
  }, [base, definition, select]);
  const started = useRef(false);
  useEffect(() => { if (shown && !started.current) { started.current = true; void loadAll(); } }, [shown, loadAll]);

  // the host's live setting (switched in Runs & history, or in another tab: read again on focus) decides, per
  // proposal, whether its new Agents can answer live: the options and the shown proposals are read again
  const host = useLive(base);
  const hostLive = host?.live;
  const seenLive = useRef<boolean | undefined>(undefined);
  useEffect(() => {
    if (hostLive === undefined) return;
    const before = seenLive.current;
    seenLive.current = hostLive;
    if (before === undefined || before === hostLive || !started.current) return;
    void loadOptions();
    if (selRef.current) loadThread(selRef.current).catch(() => undefined);
  }, [hostLive, loadOptions, loadThread]);
  useEffect(() => {
    const again = () => {
      if (!started.current) return;
      void loadOptions();
      if (selRef.current) loadThread(selRef.current).catch(() => undefined);
    };
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, [loadOptions, loadThread]);

  // the sessions that answered (their agent and short id on each answer; the picker's default is the last one's)
  const sids = [...new Set((thread?.messages ?? []).map((m) => m.session_id).filter((s): s is string => !!s))];
  const sidKey = sids.join(",");
  useEffect(() => {
    for (const id of sids) if (!sessions[id]) void get<AgentSession>(`/agent-sessions/${cap(id)}`).then((s) => setSessions((x) => ({ ...x, [id]: s }))).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sidKey]);

  // an answer is written in the background as one or more jobs of the app's agent runner: the running job streams
  // (its activity and permission requests; its text is the raw design, so the stored answer is shown instead) and
  // the thread is read again until no answer is pending (a design sent back for repair is a further job)
  const pending = thread?.messages.find((m) => m.status === "pending") ?? null;
  const shownId = thread?.thread ?? null;
  const reload = useCallback(() => { if (shownId) loadThread(shownId).catch((e) => { if (selRef.current === shownId) setError(errText(e)); }); }, [shownId, loadThread]);
  const live = useJobStream(pending?.job_id ?? null, reload);
  useEffect(() => {
    if (!pending) return;
    const t = window.setTimeout(reload, 1000);
    return () => window.clearTimeout(t);
  }, [pending, thread, reload]);
  const count = thread?.messages.length ?? 0;
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: "end" }); }, [count, !!pending]);

  /** Send `words` (by default the draft, then cleared) with the composer's inputs (`withItems`: by default when the
   * draft is sent; never with a message the app words itself, as Fix and Regenerate). */
  const send = async (mode: "discuss" | "propose", words = text, clear = words === text, withItems = clear) => {
    if (pending || busy || (withItems && reading)) return;
    const from = selRef.current, fromText = text, fromKey = itemsKey;
    const sent = withItems ? items : NO_ITEMS;
    if (!words.trim() && !sent.length && mode === "discuss") return;
    setError(null); setStale(null); setBusy(true);
    try {
      const now = current();
      const targets = about ? selection : [];
      const ask = { text: words.trim(), mode, ...(targets.length > 1 ? { targets } : { target: targets[0] ?? null }), workflow: now.body, model_choice: modelChoice, agent_config: agentOf() };
      const sigIn = (thread: string) => canonicalJson({ thread, ...ask });
      // the last try of this draft whose reply was lost, if this is the same message tried again unchanged
      const at = attemptOf(fromKey);
      const same = (thread: string) => !!at.message && at.message.thread === thread && at.message.sig === sigIn(thread) && at.message.items === sent;
      let id = from;
      if (!id) {
        // a new discussion is stored with its first message. The thread made for it is used again by a first
        // message refused (nothing stored: the thread is still empty), or by the same message tried again after
        // its reply was lost (the server then answers as it did); a changed message after a lost reply (which may
        // have been stored) gets a thread of its own
        const made = at.made;
        const reuse = made && (at.message ? same(made) : threadsRef.current?.find((x) => x.thread === made)?.messages === 0) ? made : null;
        if (reuse) id = reuse;
        else {
          const tryId = at.thread ?? requestId("discussion-thread");
          at.thread = tryId;
          const t = await spost<Thread>(`${base}/discussions/threads`, { workflow: definition, requestId: tryId }).catch((e: unknown) => {
            if (!replyLost(e)) delete at.thread;
            throw e;
          });
          delete at.thread;
          upsertItem(t);
          id = t.thread;
          at.made = id;
        }
      }
      const msgId = same(id) ? at.message!.id : requestId("discussion-msg");
      at.message = { thread: id, sig: sigIn(id), items: sent, id: msgId };
      await spost(`${base}/discussions/threads/${cap(id)}/messages`, { ...ask, ...(sent.length ? { items: sent } : {}), requestId: msgId }).catch((e: unknown) => {
        if (!replyLost(e)) delete at.message;
        throw e;
      });
      attempts.current.delete(fromKey);
      // the draft sent and the choice it ran with (from now on the thread's default) are cleared where they were
      // typed, even when another thread is selected meanwhile (so are the inputs sent, unless changed meanwhile)
      if (sent.length) setDrafts((d) => { if (d[fromKey] !== sent) return d; const rest = { ...d }; delete rest[fromKey]; return rest; });
      if (selRef.current === from) {
        if (clear) setText((x) => (x === fromText ? "" : x));
        setModelChoice(null);
        setAgentCfg({});
      } else {
        if (clear) writePersistentState(draftKey(definition, from), "");
        writePersistentState(choiceKey(definition, from), null);
        writePersistentState(agentKey(definition, from), {});
      }
      if (!from && selRef.current === null) select(id);
      else await loadThread(id);
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  const retry = async (m: Message, sid: string | null) => {
    if (!thread) return;
    const id = thread.thread, from = selRef.current;
    setError(null);
    try {
      await spost(`${base}/discussions/messages/${cap(m.id)}/retry`, { model_choice: modelChoice, agent_config: agentOf(), ...(sid === "new" ? { session: "new" } : {}) });
      // as for a message: the choice it was retried with is cleared in the thread it was made in, never in a thread
      // selected meanwhile
      if (selRef.current === from) {
        setModelChoice(null);
        setAgentCfg({});
      } else {
        writePersistentState(choiceKey(definition, from), null);
        writePersistentState(agentKey(definition, from), {});
      }
      if (selRef.current === id) await loadThread(id);
    } catch (e) { if (selRef.current === from) setError(errText(e)); void loadOptions(); }
  };
  const cancel = async (jobId: string) => {
    try { await post(`/jobs/${cap(jobId)}/cancel`); } catch (e) { setError(errText(e)); }
    reload();
  };
  const permission = async (jobId: string, request: string, decision: string) => {
    try { await post(`/jobs/${cap(jobId)}/permission-decisions`, { request_id: request, decision }); } catch (e) { setError(errText(e)); }
  };
  const apply = async (m: Message) => {
    if (!thread) return;
    const id = thread.thread;
    setError(null); setStale(null); setBusy(true);
    try {
      const now = current();
      if (now.readOnly) throw new Error(now.readOnly);
      // what this proposal's card shows is what is asked for: live with its own agent, or the local test model
      const agents = m.proposal?.live ? agentsFor[m.id] ?? "live" : "local";
      // the server keeps what it applied: asked again on the same base (a lost reply, a failed refresh) it returns
      // the same body and freezes nothing more
      const r = await spost<DiscussionApplied>(`${base}/discussions/messages/${cap(m.id)}/apply`,
        { workflow: now.body, agents, requestId: requestId("discussion-apply") });
      await onApply(r, now.body);
    } catch (e) {
      if (e instanceof ApiError && (e.code === "stale_proposal" || e.code === "stale_revision")) setStale(m.id);
      setError(errText(e));
    } finally {
      // whatever happened, the proposal is shown as the server has it (applied: Put into working copy recovers;
      // live switched off meanwhile: it says so)
      await Promise.all([loadThread(id).catch(() => undefined), loadOptions()]);
      setBusy(false);
    }
  };
  const discard = async (m: Message) => {
    if (!thread) return;
    setError(null);
    try { await spost(`${base}/discussions/messages/${cap(m.id)}/discard`, {}); await loadThread(thread.thread); } catch (e) { setError(errText(e)); }
  };
  const fix = (m: Message) => {
    const errs = (m.proposal?.diagnostics ?? m.meta?.diagnostics ?? []).filter((d) => (d.severity ?? "error") === "error");
    void send("propose", `Fix these problems of your last design and keep everything else: ${errs.map((d) => `${d.path}: ${d.message}`).join("; ")}`);
  };
  const regenerate = (m: Message) => {
    const ask = thread?.messages.find((x) => x.seq === m.seq - 1);
    void send("propose", `The workflow changed since your last design. Make it again from what it is now${ask?.text ? `, for: ${ask.text}` : ""}`);
  };

  if (!opts) return <div className="small muted" data-testid="as-dc" data-state="loading">{error ?? "Loading the discussion…"}</div>;
  const now = current();
  const designLabel = now.empty ? "Generate workflow" : "Propose change";
  const available = opts.providers.filter((p) => p.available);
  const session = thread?.session ? sessions[thread.session] ?? null : null;
  // a discussion keeps the agent it last answered with (shown as unavailable if it is gone); a new one starts with
  // the "studio" preference's agent, else the app's default agent when it can answer, else the first one that can
  const fallback = (available.some((p) => p.name === opts.default) ? opts.default : available[0]?.name) ?? opts.default ?? null;
  const usual = session?.provider || thread?.provider || preferred || fallback;
  // who answers the next message: the agent button's agent (a cleared one: the app's default), else the model menu's,
  // else the discussion's (the two never both name one: picking in either clears the other)
  const chosen = agentCfg.provider !== undefined ? agentCfg.provider || opts.default || fallback : modelChoice?.provider ?? usual;
  const chosenOpt = opts.providers.find((p) => p.name === chosen) ?? null;
  const chosenOk = !!chosenOpt?.available;
  const running = !!pending;
  const waiting = loading || (!!sel && !thread);
  const canAsk = !busy && !running && !waiting && chosenOk;
  // the agent that would answer says it cannot receive pictures (the server refuses such a message)
  const imagesRefused = chosenOpt?.images === false && items.some(isImage);
  const liveFor = (m: Message) => (live && m.job_id === live.jobId && !TERMINAL.has(live.status) ? { ...live, text: "" } : null);
  return (
    <div className="chat-view as-dc" data-testid="as-dc" data-state={!available.length ? "unavailable" : waiting ? "loading" : running ? "answering" : "ready"}
      data-thread={sel ?? ""} data-live={opts.liveRuns ? "true" : "false"}>
      <header className="chat-head">
        <div>
          <h2 className="chat-title" data-testid="as-dc-title">Discussion</h2>
          <div className="muted small" data-testid="as-dc-intro">
            Discuss <b>{name}</b> with an agent in your own words — you don&apos;t need to know how Studio works — or ask it to {now.empty ? "generate the workflow" : "change it"}.
            You review every proposal; nothing changes until you Apply it.
          </div>
        </div>
        <span className="spacer" />
        {!!threads?.length && (
          <select value={sel ?? ""} disabled={busy} onChange={(e) => select(e.target.value || null)} data-testid="as-dc-threads" aria-label="Discussions of this workflow">
            <option value="">New discussion</option>
            {threads.map((t) => <option key={t.thread} value={t.thread} data-thread={t.thread}>{threadLabel(t)}</option>)}
          </select>
        )}
        <button className="btn small" disabled={!sel || busy} onClick={() => select(null)} data-testid="as-dc-new" title="Start another discussion (this one is kept)">New discussion</button>
      </header>
      <div className="chat-main">
        <section className="chat-messages messages" data-testid="as-dc-log">
          {!sel && (
            <div className="chat-empty muted" data-testid="as-dc-empty">
              <p>Describe what {name} should do, discuss it first, then choose {designLabel}.</p>
              <p className="small" data-testid="as-dc-scope">Each message goes to the agent you choose below, with this workflow, the selected or marked steps, the conversation so far and the project&apos;s
                Agents (names, instructions, ports). The discussion is kept in this workspace, so you can come back to it. Apply freezes the new and changed Agents at once (Undo of
                the graph does not remove them); the workflow itself is not saved, frozen or run by the discussion.</p>
            </div>
          )}
          {waiting && <div className="small muted" data-testid="as-dc-loading">Loading the discussion…</div>}
          {thread?.messages.map((m) => (
            <div key={m.id} className="as-dc-turn" data-testid="as-dc-msg" data-role={m.role} data-mode={m.mode} data-status={m.status} data-proposal={m.proposal ? m.proposalStatus ?? "" : ""}>
              <MessageView m={asChat(m)} session={m.session_id ? sessions[m.session_id] : undefined} live={liveFor(m)}
                onRetry={(sid) => retry(m, sid)} onCancel={cancel} onPermission={permission} sessions={[]} />
              {m.role === "author" && !!m.items?.length && (
                <div className="small muted as-dc-note" data-testid="as-dc-items" data-count={m.items.length}>
                  {m.items.length === 1 ? "Input" : `${m.items.length} inputs`} sent: {m.items.map((p, i) => <span key={i}>{i ? ", " : ""}<code data-testid="as-dc-item-name" data-media-type={p.mediaType}
                    title={p.mediaType}>{p.name}</code></span>)}</div>
              )}
              {m.role === "author" && (m.mode === "propose" || targetsOf(m).length > 0) && (
                <div className="small muted as-dc-note" data-testid="as-dc-asked">{m.mode === "propose" ? "Asked for a design" : "Discussed"}{targetsOf(m).length ? <> · about {targetsOf(m).map((k, i) => <span key={k}>{i ? ", " : ""}<code>{label(k)}</code></span>)}</> : null}</div>
              )}
              {m.role === "agent" && m.status === "done" && <AnswerExtras m={m} busy={busy} readOnly={now.readOnly} stale={stale === m.id}
                canPlace={!!m.proposal?.base && canonicalJson(m.proposal.base) === canonicalJson(now.body)}
                agents={m.proposal?.live ? agentsFor[m.id] ?? "live" : "local"} onAgents={(v) => setAgentsFor((x) => ({ ...x, [m.id]: v }))}
                onApply={() => void apply(m)} onDiscard={() => void discard(m)} onFix={() => fix(m)} onRegenerate={() => regenerate(m)} />}
            </div>
          ))}
          <div ref={bottom} />
        </section>
        {error && <div className="banner warn small" role="alert" data-testid="as-dc-error">{error}</div>}
        {!available.length && <div className="banner warn small" role="alert" data-testid="as-dc-unavailable">No agent is available to answer: {opts.providers.map((p) => `${p.name}: ${p.reason}`).join("; ") || "the app enables none"}.</div>}
        {chosen && !chosenOk && available.length > 0 && <div className="banner warn small" role="alert" data-testid="as-dc-chosen-unavailable">
          {chosen} is unavailable{chosenOpt?.reason ? ` (${chosenOpt.reason})` : ""}: choose another agent below.</div>}
        <div className="chat-actions" data-testid="as-dc-actions">
          <span className="small strong">Design:</span>
          <button className="btn small primary" disabled={!canAsk || (!text.trim() && !items.length && !thread?.messages.length) || reading} onClick={() => void send("propose")} data-testid="as-dc-propose"
            title={text.trim() ? "Ask for a design of this message (and the discussion so far)" : "Ask for a design from the discussion so far"}>{designLabel}</button>
          {selection.length > 0 && <label className="small" data-testid="as-dc-about-label" data-count={selection.length}
            title={selection.length > 1 ? "The agent reads your message as being about these marked and selected parts together (it keeps the rest working). Shift+ or Ctrl+click nodes on the canvas to add or remove them." : "The agent reads your message as being about the selected step (it keeps the rest working). Shift+ or Ctrl+click more nodes to discuss several together."}>
            <input type="checkbox" checked={about} onChange={(e) => setAbout(e.target.checked)} data-testid="as-dc-about" /> about{" "}
            {selection.length > 1 ? <span data-testid="as-dc-about-list">{selection.length} selected: {selection.map((k, i) => <span key={k}>{i ? ", " : ""}<code>{label(k)}</code></span>)}</span> : <code>{label(selection[0])}</code>}</label>}
          {selection.length > 0 && about && !now.empty && (
            <span className="as-row small" role="group" aria-label="Ask about the selection" data-testid="as-dc-asks">
              <span className="muted">Ask about {selection.length > 1 ? `these ${selection.length}` : "it"}:</span>
              {ASKS.map((a) => <button key={a.id} type="button" className={`btn small${a.mode === "propose" ? " primary" : ""}`} disabled={!canAsk || reading || (a.mode === "propose" && !!now.readOnly)}
                onClick={() => void send(a.mode, text.trim() ? `${a.text(selection.length)}\n\n${text.trim()}` : a.text(selection.length), !!text.trim(), true)} data-testid={`as-dc-ask-${a.id}`}
                title={`${a.title}${text.trim() || items.length ? " (your message is added to it)" : ""}`}>{a.label}</button>)}
            </span>
          )}
          <span className="small muted" data-testid="as-dc-live" title="Switched by the host owner in Runs & history → Launch">
            {opts.liveRuns ? "Live model calls are on: a proposal's new Agents can answer with the agent that made it." : "Live model calls are off: new Agents use the local test model."}</span>
        </div>
        <div className="chat-composer">
          <MixedInputs key={itemsKey} items={items} onChange={(next) => setItemsOf(itemsKey, next)} disabled={busy}
            onBusy={(b) => setReadingIn((r) => ({ ...r, [itemsKey]: b }))} pasteTarget={composerRef}
            onCancelled={(lost) => setCancelled(`Not added to the discussion you left: ${lost.join(", ")} (still being read or written when you switched). Add ${lost.length === 1 ? "it" : "them"} again there.`)} />
          {cancelled && <div className="banner warn small row" role="alert" data-testid="as-dc-cancelled">{cancelled}<span className="spacer" />
            <button type="button" className="icon-btn small" onClick={() => setCancelled(null)} aria-label="Dismiss" data-testid="as-dc-cancelled-dismiss">×</button></div>}
          {imagesRefused && <div className="banner warn small" role="alert" data-testid="as-dc-images-unsupported">
            {chosen} cannot receive pictures here: choose another agent, or take the pictures out (documents can be sent).</div>}
          <textarea ref={composerRef} rows={3} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
            placeholder={`${now.empty ? `e.g. ${DISCUSSION_EXAMPLE}` : "What should change? e.g. “have a person approve the answer before it is sent”"} (${COMPOSER_HINT}; paste or drop files to add them as inputs)`}
            aria-label="Message to the agent"
            onKeyDown={(e) => composerKeyDown(e, () => { if ((text.trim() || items.length) && canAsk && !reading) void send("discuss"); }, setText, () => setText(""))} data-testid="chat-input" />
          <div className="chat-composer-bar">
            <ModelChoice value={modelChoice} onChange={pickers.onModelChoice} session={session} provider={usual} providers={available.map((p) => p.name)} />
            <AgentPicker feature="studio" sessionId={session?.id} value={agentCfg} onChange={pickers.onAgentConfig} disabled={busy} />
            {chosenOpt?.behaviour ? <span className="muted small as-dc-behaviour" data-testid="as-dc-behaviour" title={String(chosenOpt.behaviour)}>ⓘ what {chosenOpt.name} may do</span> : null}
            <span className="spacer" />
            <button className="btn primary" disabled={!canAsk || reading || (!text.trim() && !items.length)} onClick={() => void send("discuss")} data-testid="chat-send"
              title="Talk it through: the agent answers and asks about what is unclear (no design)">{running ? "Agent is answering…" : "Send"}</button>
          </div>
        </div>
      </div>
    </div>
  );
}

function AnswerExtras({ m, busy, readOnly, stale, canPlace, agents, onAgents, onApply, onDiscard, onFix, onRegenerate }: { m: Message; busy: boolean; readOnly: string | null; stale: boolean; canPlace: boolean;
  agents: "live" | "local"; onAgents: (v: "live" | "local") => void; onApply: () => void; onDiscard: () => void; onFix: () => void; onRegenerate: () => void }) {
  const p = m.proposal;
  const errs = (p?.diagnostics ?? []).filter((d) => (d.severity ?? "error") === "error");
  const warns = (p?.diagnostics ?? []).filter((d) => d.severity && d.severity !== "error");
  return (
    <div className="as-dc-extras">
      {!!m.meta?.questions?.length && <ul className="small" data-testid="as-dc-questions">{m.meta.questions.map((q, i) => <li key={i}>{q}</li>)}</ul>}
      {m.meta?.ready && !p && <div className="small muted" data-testid="as-dc-ready">Ready to design: choose Generate when you are.</div>}
      {!!m.meta?.assumptions?.length && <div className="small muted" data-testid="as-dc-assumptions">Assumed: {m.meta.assumptions.join("; ")}</div>}
      {!p && m.meta?.unrealised && (
        <div className="as-dc-proposal" data-testid="as-dc-unrealised" data-valid="false">
          <div className="small error-text">This design could not be previewed, so it cannot be applied. Its problems:</div>
          <ul className="as-diags small" data-testid="as-dc-diags">{(m.meta.diagnostics ?? []).map((d, i) => <li key={i} className="error-text" data-code={d.code}>
            <code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>
          <div className="row"><button className="btn small primary" disabled={busy} onClick={onFix} data-testid="as-dc-fix">Ask the agent to fix</button></div>
        </div>
      )}
      {p && (
        <div className="as-dc-proposal" data-testid="as-dc-proposal" data-valid={p.valid ? "true" : "false"} data-status={m.proposalStatus ?? ""}>
          {!!p.agents.length && <div className="small" data-testid="as-dc-agents-list"><b>Agents</b><ul>{p.agents.map((a) => (
            <li key={a.name} data-testid="as-dc-agent" data-change={a.change} data-name={a.name}>
              <b>{a.name}</b> — {a.change === "new" ? "new" : `changed (${a.fields.join(", ")}), r${a.from?.number} → r${a.number}`}
              <div className="muted">{a.instructions}</div>
              <div className="muted">in: {Object.keys(a.interface.inputs ?? {}).join(", ") || "–"} · out: {Object.keys(a.interface.outputs ?? {}).join(", ") || "–"}</div>
            </li>))}</ul></div>}
          <div className="small"><b>Changes</b>
            <ul data-testid="as-dc-diff">{p.diff.map((d, i) => <li key={i} data-change={d.change} data-item={d.item}>{d.text}</li>)}{!p.diff.length && <li className="muted">the graph stays as it is</li>}</ul>
          </div>
          {(errs.length > 0 || warns.length > 0) && <ul className="as-diags small" data-testid="as-dc-diags">{[...errs, ...warns].map((d, i) => <li key={i} className={i < errs.length ? "error-text" : "muted"} data-code={d.code}><code>{d.path || "·"}</code> {d.message}</li>)}</ul>}
          {!!p.callers.interfaceChanges.length && <div className="small" data-testid="as-dc-callers" data-affected={p.callers.affected ? "true" : "false"}>
            <b>What callers see</b>: {p.callers.interfaceChanges.join("; ")}.
            {p.callers.callers.length ? <> Called by {p.callers.callers.map((c) => `${c.name} at ${c.site} (pins r${c.pins})`).join(", ")}: each keeps calling the revision it pins; once you freeze this, pinning the new revision there needs the call adjusted.</> : " No other workflow calls it."}
          </div>}
          {!!p.users.length && <div className="small muted" data-testid="as-dc-users">Also used by {p.users.map((u) => `${u.name} (${u.agent} r${u.pins})`).join(", ")}: they keep the revision they pin.</div>}
          {m.proposalStatus === "open" && p.agents.some((a) => a.change === "new") && (p.live ? (
            <label className="small" data-testid="as-dc-agents-row" title="The model this proposal's new Agents answer with when the workflow runs">New Agents answer with{" "}
              <select value={agents} onChange={(e) => onAgents(e.target.value as "live" | "local")} data-testid="as-dc-agents">
                <option value="live">{p.live.provider}{p.live.model ? ` · ${p.live.model}` : ""} (live)</option>
                <option value="local">the local test model</option>
              </select>
            </label>
          ) : <div className="small muted" data-testid="as-dc-agents-local">New Agents use the local test model{p.liveReason ? ` (${p.liveReason})` : ""}.</div>)}
          {m.proposalStatus === "open" ? (
            <div className="row">
              <button className="btn small primary" disabled={busy || !p.valid || !!readOnly} onClick={onApply} data-testid="as-dc-apply"
                title={readOnly ?? (p.valid ? "Freeze the Agents above and put this graph into the working copy (Undo restores the graph; save or freeze it yourself)" : "The design has errors: ask the agent to fix them")}>Apply to draft</button>
              {!p.valid && <button className="btn small" disabled={busy} onClick={onFix} data-testid="as-dc-fix">Ask the agent to fix</button>}
              {stale && <button className="btn small" disabled={busy} onClick={onRegenerate} data-testid="as-dc-regenerate" title="The workflow or an Agent changed since this proposal: ask for it again on what is there now">Regenerate</button>}
              <button className="btn small" disabled={busy} onClick={onDiscard} data-testid="as-dc-discard">Discard</button>
            </div>
          ) : <div className="row small muted" data-testid="as-dc-closed">{m.proposalStatus === "applied" ? "Applied: its Agents are frozen; Undo restores the graph only." : "Discarded."}
            {m.proposalStatus === "applied" && canPlace && <button className="btn small" disabled={busy || !!readOnly} onClick={onApply} data-testid="as-dc-place"
              title="The working copy is still what this proposal was made on: put its graph in (nothing is frozen again)">Put into working copy</button>}</div>}
        </div>
      )}
    </div>
  );
}
