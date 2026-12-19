import { useCallback, useEffect, useRef, useState } from "react";
import type React from "react";
import { AgentSession, AnswerFormat, ApiError, Thread, get, getIn, newIdempotencyKey, post } from "../api";
import { AgentConfig, AgentPicker } from "./AgentPreferences";
import DiscussionPanel, { useJobStream } from "./DiscussionPanel";
import { Resizer } from "./Layout";
import { usePersistentState } from "../persist";
import { inputsBody, type MixedItem } from "./ComposerInputs";

/** (default_session_id: the session a new discussion in it continues, whose preferences apply to it) */
interface DiscussionDoc { workspace_id: string; path: string; document_id: string; default_session_id?: string | null }
type Lookup = { discussion: DiscussionDoc | null; workspace_id?: string | null };

/** The agent of the next discussion about one material (`materialKey`, looked up at `lookup`): over the Wiki chat
 * preferences of the wiki folder that discussion runs in and of the session it continues, both resolved for that
 * material itself (not taken from the one open before). `rev` looks them up again (after a discussion started). */
export function MaterialAgentPicker({ lookup, materialKey, rev = 0, value, onChange, singleOnly = false }: {
  lookup: string; materialKey: string | null; rev?: number; value: AgentConfig; onChange: (v: AgentConfig) => void;
  /** a single agent only (AI Radar's private discussions: no team or Studio workflow) */
  singleOnly?: boolean;
}) {
  const [at, setAt] = useState<{ key: string; project?: string; session: string | null } | null>(null);
  useEffect(() => {
    if (!materialKey) return;
    let alive = true;
    get<Lookup>(`${lookup}?key=${encodeURIComponent(materialKey)}`).then((r) => {
      if (alive) setAt({ key: materialKey, project: r.discussion?.workspace_id ?? r.workspace_id ?? undefined, session: r.discussion?.default_session_id ?? null });
    }).catch(() => undefined);
    return () => { alive = false; };
  }, [lookup, materialKey, rev]);
  const ok = !!at && at.key === materialKey;
  return <AgentPicker feature="chat" project={ok ? at.project : undefined} sessionId={ok ? at.session : null} value={value} onChange={onChange} disabled={!ok} singleOnly={singleOnly} />;
}
export type Started = DiscussionDoc & { thread_id: string; job_id: string };
/** what starts a discussion about the material: its quote / question / folders / agent (the server adds the material) */
export type DiscussBody = { quote?: string; question?: string; dirs?: string[]; answer_format?: AnswerFormat; days?: number; agent_config?: AgentConfig;
  /** the inputs going with the question (documents and pictures, in order) */
  items?: MixedItem[] };

const PENDING = ["queued", "running", "waiting_provider_permission", "waiting_for_session"];

/**
 * The discussions about one piece of Repo Insights (a report, a daily summary, the highlights of a day…), next to it
 * like a wiki page's discussion panel: each "Discuss this" (or a question about all of it) is one more discussion in
 * the panel, and the material stays in view. `key` names the material (null: nothing to discuss yet); `start` starts a
 * discussion on the server (in the document the material's discussions share).
 */
export function useInsightsDiscussion(repo: string, key: string | null, sessions: AgentSession[], start: (body: DiscussBody & { discussion: string }) => Promise<Started>,
  /** the panel's bar can also fold what is on its left (the report / summary) */
  foldOther?: { label: string; onFold: () => void },
  /** where the material's discussion document is looked up (default: the repository's) */
  lookup?: string,
  /** where the panel's width, fold and mode are remembered ("insights": Repo Insights and AI Radar share them) */
  prefs = "insights",
  /** the material an agent choice is for (default: `key`): another one starts from the preferences again */
  agentScope: string | null = key) {
  const [doc, setDoc] = useState<DiscussionDoc | null>(null);
  const docRef = useRef<DiscussionDoc | null>(null);
  docRef.current = doc;
  const [threads, setThreads] = useState<Thread[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [target, setTarget] = useState<string | null>(null); // the wiki folder a new discussion goes to
  const [rev, setRev] = useState(0); // (a discussion started: the picker looks up its session again)
  // the agent of the next discussion started here (a Wiki chat's preferences unless changed): for this material only,
  // and used once (reset while rendering, so that an ask right after a change of material does not take the old one)
  const [agent, setAgent] = useState<AgentConfig>({});
  const [agentFor, setAgentFor] = useState(agentScope);
  if (agentFor !== agentScope) {
    setAgentFor(agentScope);
    setAgent({});
  }
  const [open, setOpen] = usePersistentState(`${prefs}.discOpen`, true);
  const [mode, setMode] = usePersistentState<"individual" | "flat">(`${prefs}.discMode`, "individual");
  const [width, setWidth] = usePersistentState(`${prefs}.discWidth`, 420);
  const resize = useCallback((dx: number) => setWidth((w) => Math.min(900, Math.max(280, w - dx))), [setWidth]);

  const loadThreads = useCallback(async (d: DiscussionDoc) => {
    const t = (await getIn<{ threads: Thread[] }>(d.workspace_id, `/documents/${d.document_id}/threads`)).threads;
    if (docRef.current?.document_id !== d.document_id) return;
    setThreads(t);
    // follow a turn that is still running (e.g. after a reload)
    const pending = t.flatMap((x) => x.messages).find((m) => m.role === "agent" && m.job_id && PENDING.includes(m.status))?.job_id;
    if (pending) setJobId((j) => j ?? pending);
  }, []);
  useEffect(() => {
    setDoc(null);
    docRef.current = null;
    setThreads([]);
    setActive(null);
    setJobId(null);
    setErr(null);
    setTarget(null);
    if (!key) return;
    let alive = true;
    get<Lookup>(`${lookup ?? `/insights/repos/${repo}/discussion`}?key=${encodeURIComponent(key)}`)
      .then(async (r) => {
        if (!alive) return;
        setTarget(r.workspace_id ?? null);
        if (!r.discussion) return;
        docRef.current = r.discussion;
        setDoc(r.discussion);
        await loadThreads(r.discussion);
      })
      .catch((e) => { if (alive) setErr((e as ApiError).message); });
    return () => { alive = false; };
  }, [repo, key, lookup, loadThreads]);
  const live = useJobStream(jobId, () => {
    setJobId(null);
    if (docRef.current) void loadThreads(docRef.current);
  });
  const reload = async () => { if (docRef.current) await loadThreads(docRef.current); };

  /** a new discussion about the material (a selected part of it, or all of it): opened in the panel */
  const ask = async (body: DiscussBody) => {
    if (!key) return;
    const own = body.agent_config !== undefined; // (the panel's ask box: its own choice)
    const cfg = own ? body.agent_config : agent;
    const { items, ...rest } = body;
    const r = await start({ ...rest, ...inputsBody(items), agent_config: undefined, ...(cfg && Object.keys(cfg).length ? { agent_config: cfg } : {}), discussion: key });
    if (!own) setAgent({});
    setRev((n) => n + 1);
    const d: DiscussionDoc = { workspace_id: r.workspace_id, path: r.path, document_id: r.document_id };
    docRef.current = d;
    setDoc(d);
    // (the session its discussions continue from now on, for the picker)
    void get<Lookup>(`${lookup ?? `/insights/repos/${repo}/discussion`}?key=${encodeURIComponent(key)}`).then((x) => {
      if (x.discussion && docRef.current?.document_id === x.discussion.document_id) setDoc(x.discussion);
    }).catch(() => undefined);
    await loadThreads(d);
    setActive(r.thread_id);
    setOpen(true);
    setJobId(r.job_id);
  };

  /** the agent of the next discussion, for the views to show beside their own actions (Ask about all of it, a
   * selection's question, Explain, Ask the agent…: they share the choice; the panel's ask box has its own): over the
   * preferences of the wiki folder it runs in and of the session it continues (what each answer ran with is shown
   * under it in the panel) */
  const discLookup = lookup ?? `/insights/repos/${repo}/discussion`;
  const picker = <MaterialAgentPicker lookup={discLookup} materialKey={key} rev={rev} value={agent} onChange={setAgent} />;
  const inDoc = { workspace: docRef.current?.workspace_id ?? null }; // (its threads are in the wiki folder of the document)
  let panel: React.ReactNode = null;
  if (key && !open) {
    panel = (
      <button className="chat-side-tab insights-disc-tab" onClick={() => setOpen(true)} title="Show the discussions" data-testid="insights-disc-expand">
        ‹ Discussions{threads.length ? ` (${threads.length})` : ""}
      </button>
    );
  } else if (key) {
    panel = (
      <div className="insights-disc" style={{ width }} data-testid="insights-disc">
        {err && <div className="banner warn small">{err}</div>}
        <DiscussionPanel key={key} thread={threads.find((t) => t.id === active) ?? null} threads={threads} sessions={sessions} defaultSessionId={doc?.default_session_id ?? null} liveJob={live} agentFeature="chat"
          agentProject={doc?.workspace_id ?? target ?? undefined}
          onReply={async (tid, text, sc, items, agentConfig) => {
            const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text, session_id: sc ?? undefined, ...inputsBody(items), agent_config: agentConfig },
              { idempotencyKey: newIdempotencyKey(), ...inDoc });
            await reload();
            setJobId(r.job_id);
          }}
          onRetry={async (tid, mid, sc) => {
            const r = await post<{ job_id: string }>(`/threads/${tid}/retry`, { message_id: mid, session_id: sc ?? undefined }, inDoc);
            await reload();
            setJobId(r.job_id);
          }}
          onCancel={async (j) => { await post(`/jobs/${j}/cancel`, undefined, inDoc); }}
          onPermission={async (j, rid, decision) => { await post(`/jobs/${j}/permission-decisions`, { request_id: rid, decision }, inDoc); }}
          onSelectThread={setActive}
          onAskDocument={(question, items, answerFormat, agentConfig) => ask({ question, items, answer_format: answerFormat, agent_config: agentConfig ?? {} })}
          docId={doc?.document_id ?? null} askDraftKey={`ask.material.${repo}.${key}`} onRequestReanchor={() => undefined} reanchorArmed={false}
          onCollapse={() => setOpen(false)} resizer={<Resizer side="left" onResize={resize} onFold={() => setOpen(false)} label="discussions panel"
            other={foldOther ? { ...foldOther, testId: "insights-disc-fold-other" } : undefined} />}
          mode={mode} onModeChange={setMode} />
      </div>
    );
  }
  return { panel, ask, shown: !!key && open, picker };
}
