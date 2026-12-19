import { SessionOptions } from "./SessionOptions";
import SkillsChip from "./SkillsChip";
import AgentsMdChip from "./AgentsMd";
import { useEffect, useMemo, useRef, useState } from "react";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { AgentSession, AnswerFormat, AnswerForms, AnswerSystem, ApiError, JobEvent, Message, Thread, get, openAgentRun, post, subscribeJob, getWorkspace } from "../api";
import DiffView from "./DiffView";
import { AgentPicker, AgentReceipt, useGeneration, type AgentConfig } from "./AgentPreferences";
import { AgentAnswer, AnswerFormatSwitch, proseOf } from "./HtmlAnswer";
import { RefsMenu } from "./Refs";
import { usePersistentState } from "../persist";
import { useConversationFormat } from "../answerFormat";

/** An agent review's machine-readable comment list (```waw-review JSON) is for the app: its comments go to the
 * diff as suggestions. The server replaces it by a note once imported; until then it is hidden here too. */
export function hideReviewBlock(text: string): string {
  return text.replace(/```waw-review[ \t]*\n[\s\S]*?(\n```|$)/g, "*Suggested comments → added to the diff (Files) as suggestions to apply or discard.*");
}
import ModelPicker from "./ModelPicker";
import { utc8 } from "../time";
import { PlusIcon } from "./Icons";
import SelectionAsk, { focusAtEnd, quotedQuestion, withQuote } from "./SelectionAsk";
import { MessageImages } from "./Pictures";
import { ComposerInputs, INPUTS_HINT, MessageInputs, useComposerInputs, type MixedItem } from "./ComposerInputs";

export interface LiveJob {
  jobId: string;
  threadId: string | null;
  status: string;
  text: string;
  parts: Record<string, string>;
  order: string[];
  activity: string[];
  error: { code: string; message: string; hint?: string } | null;
  permission: Record<string, any> | null;
  lastSeq: number;
  /** an agent system's run gives this answer */
  system?: AnswerSystem | null;
}

export function useJobStream(jobId: string | null, onFinished: (job: LiveJob) => void): LiveJob | null {
  const [job, setJob] = useState<LiveJob | null>(null);
  const ref = useRef<LiveJob | null>(null);
  useEffect(() => {
    if (!jobId) {
      setJob(null);
      ref.current = null;
      return;
    }
    const init: LiveJob = { jobId, threadId: null, status: "queued", text: "", parts: {}, order: [], activity: [], error: null, permission: null, lastSeq: 0 };
    ref.current = init;
    setJob(init);
    const unsub = subscribeJob(
      jobId,
      0,
      (ev: JobEvent) => {
        const cur = ref.current;
        if (!cur || ev.seq <= cur.lastSeq) return;
        const next: LiveJob = { ...cur, lastSeq: ev.seq, parts: { ...cur.parts }, order: [...cur.order], activity: [...cur.activity] };
        const p = ev.payload;
        if (p.thread_id) next.threadId = p.thread_id;
        switch (ev.type) {
          case "queued":
          case "running":
          case "started":
            next.status = p.status ?? "running";
            if (p.message) next.activity.push(p.message);
            break;
          case "waiting":
            next.status = "waiting_for_session";
            next.activity.push(p.message ?? "Waiting for the session to become free…");
            break;
          case "delta": {
            const pid = p.part_id ?? "t";
            if (!(pid in next.parts)) next.order.push(pid);
            next.parts[pid] = p.replace ? p.text : (next.parts[pid] ?? "") + p.text;
            next.text = next.order.map((k) => next.parts[k]).join("");
            break;
          }
          case "tool_activity":
            next.activity.push(`${p.tool ?? "tool"}${p.status ? ` · ${p.status}` : ""}${p.title ? ` · ${String(p.title).slice(0, 80)}` : ""}`);
            break;
          case "notice":
          case "lock_violation":
            next.activity.push(p.message ?? "");
            break;
          case "agent_system":
            next.system = { system_id: p.system_id, name: p.name, run_id: p.run_id };
            break;
          case "permission_request":
            next.status = "waiting_provider_permission";
            next.permission = p;
            break;
          case "completed":
            next.status = "completed";
            next.text = p.text ?? next.text;
            next.permission = null;
            break;
          case "failed":
            next.status = "failed";
            next.error = { code: p.code, message: p.message, hint: p.hint };
            next.permission = null;
            break;
          case "cancelled":
            next.status = "cancelled";
            next.permission = null;
            break;
        }
        ref.current = next;
        setJob(next);
      },
      () => {
        if (ref.current) onFinished(ref.current);
      },
    );
    return unsub;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);
  return job;
}

export default function DiscussionPanel({
  thread,
  threads,
  sessions,
  defaultSessionId,
  liveJob,
  onReply,
  onRetry,
  onCancel,
  onPermission,
  onSelectThread,
  docId,
  askDraftKey,
  onRequestReanchor,
  reanchorArmed,
  onCollapse,
  resizer,
  mode = "individual",
  onModeChange,
  onSessionChanged,
  onAskDocument,
  docFormat,
  side = false,
  onShowQuote,
  centerFolded,
  onFoldCenter,
  context,
  agentFeature = "discussion",
  agentProject,
}: {
  thread: Thread | null;
  threads: Thread[];
  sessions: AgentSession[];
  defaultSessionId: string | null;
  liveJob: LiveJob | null;
  /** `items`: the inputs going with the message (documents and pictures, in order) */
  onReply: (threadId: string, text: string, sessionChoice: string | null, items?: MixedItem[], agentConfig?: AgentConfig) => Promise<void>;
  onRetry: (threadId: string, messageId: string, sessionChoice: string | null) => Promise<void>;
  onCancel: (jobId: string) => Promise<void>;
  onPermission: (jobId: string, requestId: string, decision: string) => Promise<void>;
  onSelectThread: (id: string | null) => void;
  docId: string | null;
  /** where the ask box keeps its unsent question and inputs (default: per document); a material whose document is
   * made by its first question needs its own (the same before and after) */
  askDraftKey?: string;
  /** the agent preferences (agent_prefs feature) the composers' agent picker shows: "discussion", "chat", "local",
   * "machine", "development" (a diff comment's thread: "diff") */
  agentFeature?: string;
  /** the project (workspace id) of the pickers' preferences, when the discussion is in another wiki folder */
  agentProject?: string;
  onRequestReanchor: () => void;
  reanchorArmed: boolean;
  onCollapse?: () => void;
  resizer?: React.ReactNode;
  mode?: "individual" | "flat";
  onModeChange?: (mode: "individual" | "flat") => void;
  /** Called after a session's model/variant was changed so the caller can refresh its session list. */
  onSessionChanged?: (s: AgentSession) => void;
  /** Ask a question about the open document as a whole (no passage). */
  /** `answerFormat`: the form chosen for the new conversation's answers */
  onAskDocument?: (question: string, items?: MixedItem[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => Promise<void>;
  docFormat?: string;
  /** a chat's side questions (each about a part of one of its answers) instead of a document's discussions */
  side?: boolean;
  /** the middle (document / PR) column is folded: this panel takes its width; onFoldCenter toggles it */
  centerFolded?: boolean;
  onFoldCenter?: () => void;
  /** show the part of the chat a side question is about */
  onShowQuote?: (t: Thread) => void;
  /** what the discussions are about (a pull request: "#123 owner/repo"), shown under the header */
  context?: string;
}) {
  const [focusAsk, setFocusAsk] = useState(0); // bumped by "＋ New question": focus the box
  const askBox = onAskDocument ? <AskDocument onAsk={onAskDocument} format={docFormat} focusKey={focusAsk} draftKey={askDraftKey ?? `ask.${docId ?? ""}`} agentFeature={agentFeature} agentProject={agentProject} sessionId={defaultSessionId} /> : null;
  const [text, setText] = usePersistentState(`reply.${thread?.id ?? ""}`, ""); // an unsent reply survives a reload
  const replyRef = useRef<HTMLTextAreaElement>(null);
  const pics = useComposerInputs(`reply.${thread?.id ?? ""}`); // (its inputs too, while the page is open)
  const [sessionChoice, setSessionChoice] = useState<string>("__last__");
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({}); // this reply's agent action, over the preferences
  useEffect(() => setAgentCfg({}), [thread?.id, agentFeature, agentProject]); // (an action is for one discussion)
  const [quoteAgent, setQuoteAgent] = useState<AgentConfig>({}); // a quoted follow-up's agent action (one question)
  useEffect(() => setQuoteAgent({}), [thread?.id, agentFeature, agentProject]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [diff, setDiff] = useState<{ unified: string; identical: boolean; from: string } | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<HTMLElement>(null);
  const sessionsById = useMemo(() => Object.fromEntries(sessions.map((s) => [s.id, s])), [sessions]);

  useEffect(() => {
    setSessionChoice("__last__");
    setAgentCfg({});
    setError(null);
    setDiff(null);
  }, [thread?.id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [thread?.messages.length, liveJob?.text, liveJob?.status]);

  const foldBtn = onFoldCenter ? (
    <button className="icon-btn" onClick={onFoldCenter} title={centerFolded ? "Show the document / PR again" : "Fold the document / PR: this panel takes its width"}
      aria-pressed={!!centerFolded} data-testid="center-fold">{centerFolded ? "⇥" : "⇤"}</button>
  ) : null;
  const modeSwitch = onModeChange ? (
    <>{foldBtn}{!side && <SkillsChip workspace={getWorkspace()} docId={docId} />}{!side && docId && <AgentsMdChip workspace={getWorkspace()} docId={docId} />}<span className="mode-switch" role="tablist" aria-label="Discussion panel mode">
      <button role="tab" aria-selected={mode === "individual"} className={mode === "individual" ? "active" : ""} onClick={() => onModeChange("individual")} title={side ? "One side question at a time" : "One discussion at a time"} data-testid="mode-individual">Individual</button>
      <button role="tab" aria-selected={mode === "flat"} className={mode === "flat" ? "active" : ""} onClick={() => onModeChange("flat")} title={side ? "All side questions of this chat as one stream" : "All discussions of this document as one stream"} data-testid="mode-flat">Flat</button>
    </span></>
  ) : foldBtn;

  if (mode === "flat") {
    return (
      <FlatPanel
        threads={threads}
        sessions={sessions}
        sessionsById={sessionsById}
        defaultSessionId={defaultSessionId}
        liveJob={liveJob}
        activeThreadId={thread?.id ?? null}
        onReply={onReply}
        onRetry={onRetry}
        onCancel={onCancel}
        onPermission={onPermission}
        onSelectThread={onSelectThread}
        onCollapse={onCollapse}
        resizer={resizer}
        modeSwitch={modeSwitch}
        onSessionChanged={onSessionChanged}
        askBox={askBox}
        side={side}
        context={context}
        agentFeature={agentFeature}
        agentProject={agentProject}
      />
    );
  }

  if (!thread) {
    return (
      <aside className={`discussion ${side ? "side" : ""}`} data-testid="discussion-panel">
        {resizer}
        <div className="panel-head">
          <span>{side ? "Side questions" : "Discussions"}</span>
          <span className="muted">{threads.length} total{side ? " · included when you distill" : ""}</span>
          <span className="spacer" />
          {modeSwitch}
          {onCollapse && <button className="icon-btn" onClick={onCollapse} title="Hide discussions panel" aria-label="Hide the discussions panel" aria-expanded={true} data-testid="panel-collapse">›</button>}
        </div>
        {context && <div className="panel-context muted small" data-testid="panel-context">Agent discussion · <strong>{context}</strong></div>}
        {askBox}
        <div className="thread-list">
          {threads.length === 0 && <div className="muted pad">{side ? "Select a part of an answer in the chat and ask about it: the side question is answered here, and the chat keeps its focus." : "Ask above about the whole document, or select text in it to ask about a passage."}</div>}
          {threads.map((t, i) => (
            <button key={t.id} className="thread-item" onClick={() => onSelectThread(t.id)} data-testid="thread-item">
              <div className="thread-title">{side ? "Side question" : "Discussion"} {i + 1} · {t.messages[0]?.content.slice(0, 50)}</div>
              <div className="thread-quote">{quoteLabel(t, 80)}</div>
              <div className="thread-meta">
                <AnchorBadge state={badgeState(t)} />
                <span className="muted">{t.messages.length} messages</span>
              </div>
            </button>
          ))}
        </div>
      </aside>
    );
  }

  const idx = threads.findIndex((t) => t.id === thread.id);
  const lastSess = thread.last_session_id ? sessionsById[thread.last_session_id] : undefined;
  const differs = thread.last_session_id && defaultSessionId && thread.last_session_id !== defaultSessionId;
  const running = liveJob && liveJob.threadId === thread.id && !["completed", "failed", "cancelled"].includes(liveJob.status);
  const liveMessageId = thread.messages.find((m) => m.job_id === liveJob?.jobId)?.id;

  const send = async () => {
    const q = pics.message(text);
    if (!pics.canSend(text)) return;
    setBusy(true);
    setError(null);
    try {
      await onReply(thread.id, q, sessionChoice === "__last__" ? null : sessionChoice, pics.items, agentCfg);
      setText("");
      setAgentCfg({});
      pics.clear();
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  const showDiff = async () => {
    if (!docId) return;
    try {
      const from = thread.anchor.version_sha256;
      const r = await get<{ unified: string; identical: boolean }>(`/documents/${docId}/diff?from=${from}&to=current`);
      setDiff({ unified: r.unified, identical: r.identical, from });
    } catch (e) {
      setError((e as ApiError).message);
    }
  };

  return (
    <aside className={`discussion ${side ? "side" : ""}`} data-testid="discussion-panel">
      {resizer}
      <div className="panel-head">
        <button className="icon-btn" onClick={() => onSelectThread(null)} title={side ? "Back to the side questions" : "Back to the discussion list"} data-testid="thread-back">‹</button>
        <span className="panel-title">{side ? "Side question" : "Discussion"} {idx + 1}/{threads.length}</span>
        {onAskDocument && (
          <button className="icon-btn" onClick={() => { onSelectThread(null); setFocusAsk((k) => k + 1); }} title="New question about this document" aria-label="New question" data-testid="new-doc-question"><PlusIcon size={15} /></button>
        )}
        <span className="spacer" />
        {modeSwitch}
        {!side && <button className="btn small nowrap" onClick={showDiff} title="Show the diff between the version this discussion was created on and the current file" data-testid="thread-diff">Diff</button>}
        {onCollapse && <button className="icon-btn" onClick={onCollapse} title="Hide discussions panel" aria-label="Hide the discussions panel" aria-expanded={true} data-testid="panel-collapse">›</button>}
      </div>
      {context && <div className="panel-context muted small" data-testid="panel-context">Agent discussion · <strong>{context}</strong></div>}
      <div className="thread-body">
        <section className="quote-box">
          {thread.target?.kind === "side" ? (
            <>
              <div className="label">About this part of the chat <AnchorBadge state="side" /></div>
              <blockquote className={onShowQuote ? "clickable" : ""} onClick={() => onShowQuote?.(thread)} title={onShowQuote ? "Show this part in the chat" : undefined} data-testid="thread-quote">{thread.anchor.quote}</blockquote>
            </>
          ) : thread.anchor_state === "page" ? (
            <div data-testid="thread-target">
              <div className="label">{targetLabel(thread.target)} <AnchorBadge state={thread.anchor_state} /></div>
              {thread.target?.attachments?.map((n) => (
                <a key={n} href={`/api/v1/threads/${thread.id}/attachments/${n}`} target="_blank" rel="noreferrer" title="Open the attached image">
                  <img className="thread-attachment" src={`/api/v1/threads/${thread.id}/attachments/${n}`} alt="attached to this discussion" data-testid="thread-attachment" />
                </a>
              ))}
              {thread.anchor.quote && <blockquote data-testid="thread-quote">{thread.anchor.quote}</blockquote>}
            </div>
          ) : thread.anchor_state === "document" ? (
            <div className="label" data-testid="thread-whole-document">About the whole document <AnchorBadge state={thread.anchor_state} /></div>
          ) : (
            <>
              <div className="label">Quoted passage <AnchorBadge state={thread.anchor_state} /></div>
              <blockquote data-testid="thread-quote">{thread.anchor.quote}</blockquote>
            </>
          )}
          {thread.anchor.heading && <div className="muted small">Section: {thread.anchor.heading}</div>}
          {(thread.anchor_state === "orphaned" || thread.anchor_state === "ambiguous") && (
            <div className="warn small">
              {thread.anchor_state === "orphaned" ? "The original text was modified or deleted; the discussion is not attached to any passage." : `The same text occurs several times (${thread.candidates ?? ""} candidates); the position cannot be determined uniquely.`}
              <button className={`btn small ${reanchorArmed ? "primary" : ""}`} onClick={onRequestReanchor}>
                {reanchorArmed ? "Select the new passage in the document…" : "Reanchor manually"}
              </button>
            </div>
          )}
          {thread.original_anchor.quote !== thread.anchor.quote && <div className="muted small">Original quote: "{thread.original_anchor.quote.slice(0, 80)}"</div>}
          {thread.diff && (
            <div className="diff-origin small" data-testid="thread-diff-origin">
              <span className="chip">diff comment</span> on {{ deleted: "removed", added: "added", context: "unchanged", mixed: "changed" }[thread.diff.side] ?? thread.diff.side}{" "}
              {thread.diff.line_end && thread.diff.line_end !== thread.diff.line_no ? `lines ${thread.diff.line_no}–${thread.diff.line_end}` : `line ${thread.diff.line_no ?? "?"}`} ({thread.diff.base} → {thread.diff.target}):
              <code className={`diff-origin-line ${thread.diff.side}`}>{thread.diff.line_text.split("\n").map((l, i) => <span key={i} className="diff-origin-ln">{thread.diff!.side === "deleted" ? "−" : thread.diff!.side === "added" ? "+" : " "}{l}{"\n"}</span>)}</code>
              {!thread.diff.anchored && <span className="muted"> · this line is not in the current file; the discussion is attached to the document, not to a passage</span>}
            </div>
          )}
        </section>
        <section className="session-box">
          <span className="label">Session for this thread</span>
          <SessionChip session={lastSess} />
          {differs && <span className="chip warn">differs from the document session</span>}
          {lastSess && onSessionChanged && <ModelPicker session={lastSess} onChanged={onSessionChanged} compact />}
        </section>
        <section className="messages" ref={messagesRef}>
          {thread.messages.map((m) => (
            <MessageView key={m.id} m={m} session={m.session_id ? sessionsById[m.session_id] : undefined} live={m.id === liveMessageId ? liveJob : null} onRetry={(sid) => onRetry(thread.id, m.id, sid)} onCancel={onCancel} onPermission={onPermission} sessions={sessions} />
          ))}
          <div ref={bottomRef} />
        </section>
        {/* (one per discussion: an open box, its quote and inputs, never go to another one) */}
        <SelectionAsk key={thread.id} container={messagesRef} hint={side ? "Added to this side question" : "Added to this discussion"} testId="thread-sel-ask" conversation={() => thread}
          quote={{ label: "Quote in reply", onQuote: (p) => { setText((t) => withQuote(t, p.quote)); focusAtEnd(replyRef); } }}
          extra={<AgentPicker feature={thread.diff ? "diff" : agentFeature} project={agentProject}
            sessionId={sessionChoice === "new" ? null : sessionChoice === "__last__" ? thread.last_session_id : sessionChoice} value={quoteAgent} onChange={setQuoteAgent} />}
          onAsk={async (p, q, items) => {
            await onReply(thread.id, quotedQuestion(p.quote, q), sessionChoice === "__last__" ? null : sessionChoice, items, quoteAgent);
            setQuoteAgent({});
          }} />
        {diff && (
          <section className="diff-box">
            <div className="label">
              Diff ({diff.from.slice(0, 8)} → current)
              <button className="icon-btn" onClick={() => setDiff(null)}>×</button>
            </div>
            {diff.identical ? <div className="muted small">No changes.</div> : <DiffView unified={diff.unified} />}
          </section>
        )}
      </div>
      <div className="composer">
        <ComposerInputs pics={pics} />
        <textarea
          ref={replyRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={running ? "The agent is answering… you can keep typing" : `Type your message (${COMPOSER_HINT}; ${INPUTS_HINT})`}
          onKeyDown={(e) => composerKeyDown(e, () => void send(), setText)}
          rows={3}
          data-testid="reply-input"
        />
        <div className="composer-row">
          <select value={sessionChoice} onChange={(e) => setSessionChoice(e.target.value)} data-testid="reply-session">
            <option value="__last__">Last session of this thread{lastSess ? ` · ${lastSess.provider} ${lastSess.short_id ?? lastSess.status}` : ""}</option>
            <option value="new">New session</option>
            <SessionOptions sessions={sessions.filter((s) => s.id !== thread.last_session_id && s.origin !== "preview" && s.origin !== "priority" && s.origin !== "render")} render={(s) => (
              <option key={s.id} value={s.id}>
                {s.provider} · {s.display_name ?? s.short_id ?? s.id.slice(0, 8)} {s.status !== "ready" ? `(${s.status})` : ""}
              </option>
            )} />
          </select>
          <AgentPicker feature={thread.diff ? "diff" : agentFeature} project={agentProject} sessionId={sessionChoice === "new" ? null : sessionChoice === "__last__" ? thread.last_session_id : sessionChoice}
            value={agentCfg} onChange={setAgentCfg} disabled={busy} />
          <AnswerFormatSwitch thread={thread} />
          <button className="btn primary" onClick={() => void send()} disabled={busy || !pics.canSend(text)} data-testid="reply-send">Send</button>
        </div>
        {error && <div className="error-text" role="alert">{error}</div>}
      </div>
    </aside>
  );
}

export function SessionChip({ session }: { session: AgentSession | undefined }) {
  if (!session) return <span className="chip">No session bound</span>;
  return (
    <span className={`chip session ${session.status}`} title={`${session.native_id ?? "No native session id from the provider yet"}${session.model ? `\nmodel: ${session.model}${session.variant ? ` (${session.variant})` : ""}` : "\nmodel: provider default"}`}>
      {session.provider} · {session.display_name ?? "session"} {session.short_id ? `#${session.short_id}` : `(${statusLabel(session.status)})`}
      {session.model && <span className="model-tag" data-testid="session-model-tag"> · {session.model.split("/").pop()}{session.variant ? ` (${session.variant})` : ""}</span>}
    </span>
  );
}

export function statusLabel(s: string): string {
  switch (s) {
    case "uninitialized":
      return "created on first question";
    case "ready":
      return "ready";
    case "missing":
      return "missing at provider";
    case "unavailable":
      return "unavailable";
    case "availability_unknown":
      return "availability unknown";
    default:
      return s;
  }
}

const badgeState = (t: Thread) => (t.target?.kind === "side" ? "side" : t.anchor_state);

function AnchorBadge({ state }: { state: string }) {
  const label = { attached: "attached", moved: "moved", ambiguous: "ambiguous", orphaned: "orphaned", document: "whole document", page: "attached image", side: "side question" }[state] ?? state;
  return <span className={`chip anchor ${state}`} data-testid="anchor-state">{label}</span>;
}

const REWRITING = new Set(["queued", "running", "waiting_for_session", "waiting_provider_permission"]);
const FORM_NAME: Record<AnswerFormat, string> = { markdown: "Markdown", html: "HTML" };

/** Which form of a completed answer is shown (as written, or its rewrite in the other form) and switching it: the
 * first switch to the other form has the agent rewrite the answer (renderings.py); the rewrite is kept. */
function useAnswerForms(m: Message, enabled: boolean) {
  const fromMessage = (): AnswerForms | null => (m.form ? { message_id: m.id, form: m.form, shown: m.shown ?? m.form, renderings: m.renderings ?? [] } : null);
  const [st, setSt] = useState<AnswerForms | null>(fromMessage);
  const sig = JSON.stringify([m.form, m.shown, m.renderings]);
  useEffect(() => {
    const next = fromMessage();
    if (next) setSt(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const url = `/threads/${m.thread_id}/messages/${m.id}/form`;
  const rendering = st && st.shown !== st.form ? st.renderings.find((r) => r.format === st.shown) ?? null : null;
  const rewriting = !!(enabled && rendering && rendering.job_id && REWRITING.has(rendering.status));
  // a rewrite in progress, shown or not: no other rewrite starts until it ends (followed to know when)
  const active = enabled && st ? st.renderings.find((x) => REWRITING.has(x.status)) ?? null : null;
  const live = useJobStream(rewriting ? rendering!.job_id : active?.job_id ?? null, () => {
    void get<AnswerForms>(url).then(setSt, (e) => setError((e as ApiError).message));
  });
  const choose = async (f: AnswerFormat, run?: { agent_config?: AgentConfig; rerun?: boolean }) => {
    if (!st || busy) return;
    setBusy(true);
    setError(null);
    try {
      setSt(await post<AnswerForms>(url, { format: f, ...run }));
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return { st: enabled ? st : null, rendering: enabled ? rendering : null, rewriting, anyRewriting: !!active, live, choose, busy, error, url };
}

function AnswerFormToggle({ shown, form, busy, onChoose }: { shown: AnswerFormat; form: AnswerFormat; busy: boolean; onChoose: (f: AnswerFormat) => void }) {
  const tip = (f: AnswerFormat) => f === form ? `Show this answer as written (${FORM_NAME[f]})`
    : `Show this answer as ${f === "html" ? "an HTML page" : "Markdown text"}: the agent rewrites it the first time, then it is kept (the conversation's form does not change)`;
  return (
    <span className="mode-switch answer-form" role="group" aria-label="Form of this answer" data-testid="answer-form" data-shown={shown} data-form={form}>
      {(["markdown", "html"] as const).map((f) => (
        <button key={f} type="button" className={shown === f ? "active" : ""} aria-pressed={shown === f} disabled={busy} onClick={() => shown !== f && onChoose(f)}
          title={tip(f)} data-testid={`answer-form-${f}`}>{f === "html" ? "HTML" : "MD"}</button>
      ))}
    </span>
  );
}

export function MessageView({ m, session, live, onRetry, onCancel, onPermission, sessions }: { m: Message; session: AgentSession | undefined; live: LiveJob | null; onRetry: (sid: string | null) => Promise<void>; onCancel: (jobId: string) => Promise<void>; onPermission: (jobId: string, requestId: string, decision: string) => Promise<void>; sessions: AgentSession[] }) {
  const [retrySession, setRetrySession] = useState<string>("__same__");
  const status = live ? live.status : m.status;
  // once the turn is stored, its text wins: the app may add notes after the stream ends (e.g. "Handoff recorded")
  const stored = m.status === "completed" && (m.content ?? "").length >= (live?.text.length ?? 0);
  const streamed = !!(live && live.text && !stored);
  const content = hideReviewBlock(stripAnsi(streamed ? live!.text : m.content));
  const isAgent = m.role === "agent";
  const failed = status === "failed" || status === "cancelled" || status === "interrupted";
  const forms = useAnswerForms(m, isAgent && m.status === "completed" && !streamed && !!m.thread_id);
  const r = forms.rendering;
  const [rewriteOpen, setRewriteOpen] = useState(false);
  const [rewriteCfg, setRewriteCfg] = useState<AgentConfig>({});
  // the session whose agent a new rewrite starts from (renderings.rewrite_session): the picker resolves as the run does
  // (read again when preferences change, e.g. saved in the picker: the last answer stays meanwhile)
  const prefsGen = useGeneration();
  const [rewriteSession, setRewriteSession] = useState<string | null | undefined>(undefined);
  useEffect(() => { if (!rewriteOpen) setRewriteSession(undefined); }, [rewriteOpen, forms.url]);
  useEffect(() => {
    if (!rewriteOpen) return;
    let live = true;
    get<{ session_id: string | null }>(`${forms.url}/agent`).then((a) => { if (live) setRewriteSession(a.session_id); },
      () => { if (live) setRewriteSession(null); });
    return () => { live = false; };
  }, [rewriteOpen, forms.url, prefsGen]);
  const otherForm: AnswerFormat | null = forms.st ? (forms.st.form === "html" ? "markdown" : "html") : null;
  const otherDone = !!forms.st?.renderings.some((x) => x.format === otherForm && !REWRITING.has(x.status));
  const rewrite = async () => {
    if (!otherForm) return;
    await forms.choose(otherForm, { agent_config: rewriteCfg, rerun: true });  // (explicit: always a new run)
    setRewriteOpen(false);
  };
  const receipt = r ? (r as { agent_config?: AgentConfig | null }).agent_config : null;
  const team = isAgent ? (m.agent_system ?? live?.system ?? null) : null;
  const ran = (m as Message & { agent_config?: AgentConfig | null }).agent_config ?? null;
  return (
    <div className={`msg ${m.role} ${status}`} data-testid={`message-${m.role}`} data-status={status} data-message-id={m.id}>
      <div className="msg-head">
        <span className="who">{m.role === "user" ? "You" : "Agent"}</span>
        <span className="muted small msg-time" title={m.role === "user" ? "Asked" : "Answer started"} data-testid="msg-time">{utc8(m.created_at)}</span>
        {team?.system_id.startsWith("studio:") ? (
          <span className="small msg-team" data-testid="msg-agent-system" title={`Agent Studio → ${team.system_id.split(":")[1]} → Runs & history · ${team.run_id}`}>
            <button className="link-btn small" onClick={() => openAgentRun(team)} data-testid="msg-open-run">▣ {team.name} · open Studio run</button>
          </span>
        ) : team && (
          <span className="small msg-team" data-testid="msg-agent-system" title="An agent system answered: its agents worked together on the question">
            ▣ {team.name} <button className="link-btn small" onClick={() => openAgentRun(team)} data-testid="msg-open-run">open the run</button>
          </span>
        )}
        {isAgent && !team && (m.turn_model || m.status === "completed") && <span className="muted small" data-testid="msg-model"
          title={m.turn_model?.reported ? "Reported by the provider for this answer" : "Settings recorded for the original turn"}>
          {m.turn_model ? <>{m.turn_model.reported ? "Model" : "Requested model"}: {m.turn_model.model ?? "provider default"} · Reasoning: {m.turn_model.variant ?? "provider default (level not reported)"}</> : "Model and reasoning not recorded"}
        </span>}
        {session && !team && <span className="muted small">{session.provider} #{session.short_id ?? statusLabel(session.status)}</span>}
        {isAgent && ran && <span className="small msg-agent-config" data-testid="msg-agent-config" title="The agent configuration this answer ran with"><AgentReceipt config={ran} /></span>}
        {isAgent && status !== "completed" && <span className={`chip status ${status}`}>{jobStatusLabel(status)}</span>}
        {forms.st && content && <><span className="spacer" /><AnswerFormToggle shown={forms.st.shown} form={forms.st.form} busy={forms.busy} onChoose={(f) => void forms.choose(f)} />
          <button type="button" className={`icon-btn small answer-rewrite-open ${rewriteOpen ? "active" : ""}`} aria-expanded={rewriteOpen} disabled={forms.busy || forms.anyRewriting}
            onClick={() => setRewriteOpen((o) => !o)} title="Choose the agent that rewrites this answer in the other form (or rewrites it again)" data-testid="answer-rewrite-open">⟳</button></>}
      </div>
      {forms.st && otherForm && rewriteOpen && (
        <div className="row small answer-rewrite-run" data-testid="answer-rewrite-run">
          {rewriteSession === undefined ? <span className="muted small">Loading the agent…</span>
            : <AgentPicker feature="rendering" sessionId={rewriteSession} value={rewriteCfg} onChange={setRewriteCfg} disabled={forms.busy} />}
          <button className="btn small primary" disabled={forms.busy || forms.anyRewriting || rewriteSession === undefined} onClick={() => void rewrite()} data-testid="answer-rewrite-start">
            {otherDone ? "Rewrite again" : "Rewrite"} as {FORM_NAME[otherForm]}
          </button>
          <button className="btn small" onClick={() => setRewriteOpen(false)}>Cancel</button>
        </div>
      )}
      {forms.error && <div className="error-text small" role="alert">{forms.error}</div>}
      {r && receipt && (r.status === "completed" || forms.rewriting) && <div className="small answer-rewrite-receipt" data-testid="answer-rewrite-receipt"><span className="muted">Rewritten by</span> <AgentReceipt config={receipt} /></div>}
      {r && r.status === "completed" ? <AgentAnswer text={r.content} threadId={m.thread_id} messageId={m.id} ready rendering={r.format} className="msg-body" />
        : r && forms.rewriting ? (
          <div className="answer-rewriting" data-testid="answer-rewriting">
            <div className="row muted small"><span className="spinner small-spinner" aria-hidden="true" /> Rewriting the answer as {FORM_NAME[r.format]}…</div>
            {forms.live?.text && <AgentAnswer text={forms.live.text} messageId={m.id} ready={false} className="msg-body" />}
          </div>
        ) : r ? (
          <div className="fail-box" data-testid="answer-rewrite-failed">
            <div className="error-text">Could not rewrite the answer as {FORM_NAME[r.format]}{r.error_message ? `: ${stripAnsi(r.error_message)}` : r.status !== "failed" ? ` (${jobStatusLabel(r.status)})` : ""}</div>
            <div className="row">
              <button className="btn small primary" disabled={forms.busy || forms.anyRewriting} onClick={() => void forms.choose(r.format, Object.keys(rewriteCfg).length ? { agent_config: rewriteCfg } : undefined)}
                title="Run the rewrite again with the agent chosen for it (or the one picked with ⟳)" data-testid="answer-rewrite-retry">Retry</button>
              <button className="btn small" disabled={forms.busy} onClick={() => void forms.choose(forms.st!.form)}>Show it as written</button>
            </div>
          </div>
        )
        : content && (isAgent ? <AgentAnswer text={content} threadId={m.thread_id} messageId={m.id} ready={m.status === "completed" && !streamed} className="msg-body" />
          : <UserText text={content} />)}
      <MessageInputs threadId={m.thread_id} items={m.items} />
      <MessageImages threadId={m.thread_id} names={m.images} />
      {isAgent && content && status === "completed" && <RefsMenu text={proseOf(content)} />}
      {isAgent && live && live.activity.length > 0 && status !== "completed" && (
        <ul className="activity">
          {live.activity.slice(-6).map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
      )}
      {isAgent && live?.permission && (
        <div className="permission-box" data-testid="permission-request">
          <div className="label">The agent requests a permission (the provider's own policy)</div>
          <div>{live.permission.description}</div>
          {live.permission.relay_supported ? (
            <div className="row">
              {(live.permission.options as string[]).map((opt) => (
                <button key={opt} className="btn small" onClick={() => void onPermission(live.jobId, live.permission!.request_id, opt)}>
                  {opt === "once" ? "Allow once" : opt === "always" ? "Always allow" : opt === "reject" ? "Reject" : opt}
                </button>
              ))}
            </div>
          ) : (
            <div className="warn small">{live.permission.message ?? "This mode cannot relay permission requests; answer in the terminal."}</div>
          )}
        </div>
      )}
      {isAgent && (status === "running" || status === "queued" || status === "waiting_for_session" || status === "waiting_provider_permission") && (m.job_id || live) && (
        <div className="row">
          {/* always cancel *this* message's job: the streamed job may lag behind when several turns are queued */}
          <button className="btn small" onClick={() => void onCancel(m.job_id ?? live!.jobId)} data-testid="cancel-job">Cancel</button>
        </div>
      )}
      {isAgent && failed && (
        <div className="fail-box">
          <div className="error-text">
            {(live?.error?.code ?? m.error_code) && <code>{live?.error?.code ?? m.error_code}</code>} {stripAnsi(live?.error?.message ?? m.error_message ?? (status === "cancelled" ? "cancelled" : "interrupted"))}
          </div>
          {live?.error?.hint && <div className="muted small">{live.error.hint}</div>}
          <div className="row">
            <select className="retry-select" value={retrySession} onChange={(e) => setRetrySession(e.target.value)}>
              <option value="__same__">Retry with the same session</option>
              <option value="new">Retry with a new session</option>
              <SessionOptions sessions={sessions.filter((s) => s.origin !== "preview" && s.origin !== "priority" && s.origin !== "render")} render={(s) => (
                <option key={s.id} value={s.id}>{s.provider} · {s.display_name ?? s.short_id ?? s.id.slice(0, 8)}</option>
              )} />
            </select>
            <button className="btn small primary" onClick={() => void onRetry(retrySession === "__same__" ? null : retrySession)} data-testid="retry-job">Retry</button>
          </div>
        </div>
      )}
    </div>
  );
}

/** A user's message; a question about a selected part of an answer starts with that part quoted ("> …"). */
function UserText({ text }: { text: string }) {
  const m = /^((?:> .*(?:\n|$))+)\n?/.exec(text);
  if (!m) return <div className="msg-body">{text}</div>;
  return (
    <div className="msg-body">
      <blockquote className="msg-quote" data-testid="msg-quote">{m[1].replace(/^> /gm, "").trimEnd()}</blockquote>
      {text.slice(m[0].length)}
    </div>
  );
}

export function jobStatusLabel(s: string): string {
  switch (s) {
    case "queued":
      return "queued";
    case "waiting_for_session":
      return "waiting for session";
    case "running":
      return "generating…";
    case "waiting_provider_permission":
      return "waiting for permission decision";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    case "interrupted":
      return "interrupted (server restart)";
    default:
      return s;
  }
}


/** Flat mode: every discussion of the document in one chronological stream. Each thread is a group headed by its
 *  quoted passage; messages keep their thread/session. The composer continues the selected thread (default: the
 *  most recent one) so related questions can be asked without switching threads. */
function FlatPanel({ threads, sessions, sessionsById, defaultSessionId, liveJob, activeThreadId, onReply, onRetry, onCancel, onPermission, onSelectThread, onCollapse, resizer, modeSwitch, onSessionChanged, askBox, side = false, context, agentFeature = "discussion", agentProject }: {
  context?: string;
  agentFeature?: string;
  agentProject?: string;
  askBox?: React.ReactNode;
  side?: boolean;
  threads: Thread[];
  sessions: AgentSession[];
  sessionsById: Record<string, AgentSession>;
  defaultSessionId: string | null;
  liveJob: LiveJob | null;
  activeThreadId: string | null;
  /** `items`: the inputs going with the message (documents and pictures, in order) */
  onReply: (threadId: string, text: string, sessionChoice: string | null, items?: MixedItem[], agentConfig?: AgentConfig) => Promise<void>;
  onRetry: (threadId: string, messageId: string, sessionChoice: string | null) => Promise<void>;
  onCancel: (jobId: string) => Promise<void>;
  onPermission: (jobId: string, requestId: string, decision: string) => Promise<void>;
  onSelectThread: (id: string | null) => void;
  onCollapse?: () => void;
  resizer?: React.ReactNode;
  modeSwitch: React.ReactNode;
  onSessionChanged?: (s: AgentSession) => void;
}) {
  const ordered = useMemo(() => [...threads].sort((a, b) => a.created_at.localeCompare(b.created_at)), [threads]);
  const newest = ordered.length ? ordered[ordered.length - 1] : null;
  const [targetId, setTargetId] = useState<string | null>(activeThreadId ?? newest?.id ?? null);
  useEffect(() => {
    // follow the thread the user opened from the document; otherwise stick to the newest
    if (activeThreadId && threads.some((t) => t.id === activeThreadId)) setTargetId(activeThreadId);
    else if (!threads.some((t) => t.id === targetId)) setTargetId(newest?.id ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeThreadId, threads.length]);
  const [text, setText] = usePersistentState(`reply.${targetId ?? ""}`, "");
  const [sessionChoice, setSessionChoice] = useState<string>("__last__");
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({});
  useEffect(() => setAgentCfg({}), [targetId, agentFeature, agentProject]); // (an action is for one discussion)
  const [quoteAgent, setQuoteAgent] = useState<{ threadId: string | null; config: AgentConfig }>({ threadId: null, config: {} }); // a quoted follow-up's (one question, one discussion)
  useEffect(() => setQuoteAgent({ threadId: null, config: {} }), [agentFeature, agentProject]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const streamRef = useRef<HTMLDivElement>(null);
  const totalMessages = threads.reduce((n, t) => n + t.messages.length, 0);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [totalMessages, liveJob?.text, liveJob?.status]);

  const target = threads.find((t) => t.id === targetId) ?? null;
  const targetSess = target?.last_session_id ? sessionsById[target.last_session_id] : undefined;

  const pics = useComposerInputs(`reply.${targetId ?? ""}`);
  const send = async () => {
    const q = pics.message(text);
    if (!pics.canSend(text) || !target) return;
    setBusy(true);
    setError(null);
    try {
      await onReply(target.id, q, sessionChoice === "__last__" ? null : sessionChoice, pics.items, agentCfg);
      setText("");
      setAgentCfg({});
      pics.clear();
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className={`discussion flat ${side ? "side" : ""}`} data-testid="discussion-panel" data-mode="flat">
      {resizer}
      <div className="panel-head">
        <span>{side ? "Side questions" : "Discussions"}</span>
        <span className="muted">{threads.length} · {totalMessages} messages</span>
        <span className="spacer" />
        {modeSwitch}
        {onCollapse && <button className="icon-btn" onClick={onCollapse} title="Hide discussions panel" aria-label="Hide the discussions panel" aria-expanded={true} data-testid="panel-collapse">›</button>}
      </div>
      {context && <div className="panel-context muted small" data-testid="panel-context">Agent discussion · <strong>{context}</strong></div>}
      {askBox}
      <div className="thread-body flat-stream" data-testid="flat-stream" ref={streamRef}>
        {ordered.length === 0 && <div className="muted pad">{side ? "Select a part of an answer in the chat and ask about it. In flat mode all side questions of this chat appear here as one stream." : "Ask above about the whole document, or select text in it to ask about a passage. In flat mode all discussions of this document appear here as one stream."}</div>}
        {ordered.map((t, i) => {
          const live = liveJob && liveJob.threadId === t.id ? liveJob : null;
          const liveMessageId = t.messages.find((m) => m.job_id === live?.jobId)?.id;
          const differs = t.last_session_id && defaultSessionId && t.last_session_id !== defaultSessionId;
          return (
            <section key={t.id} className={`flat-group ${t.id === targetId ? "target" : ""}`} data-testid="flat-group" data-thread-id={t.id}>
              <header className="flat-group-head">
                <button className="flat-quote" onClick={() => { setTargetId(t.id); onSelectThread(t.id); }} title={side ? "Reply to this side question and show its part in the chat" : "Reply to this discussion and scroll the document to its passage"} data-testid="flat-quote">
                  <span className="flat-index">#{i + 1}</span>
                  <AnchorBadge state={badgeState(t)} />
                  <span className="quote-text">{quoteLabel(t, 140)}</span>
                </button>
                <span className="muted small">{utc8(t.created_at)}{differs ? " · other session" : ""}</span>
              </header>
              {t.messages.map((m) => (
                <MessageView key={m.id} m={m} session={m.session_id ? sessionsById[m.session_id] : undefined} live={m.id === liveMessageId ? live : null} onRetry={(sid) => onRetry(t.id, m.id, sid)} onCancel={onCancel} onPermission={onPermission} sessions={sessions} />
              ))}
            </section>
          );
        })}
        <div ref={bottomRef} />
      </div>
      <SelectionAsk container={streamRef} hint={side ? "Added to that side question" : "Added to that discussion"} testId="thread-sel-ask"
        conversation={(p) => ordered.find((t) => t.id === p.threadId) ?? null}
        extra={(p) => {
          const t = ordered.find((x) => x.id === p.threadId);
          if (!t) return null;
          // the follow-up goes to that discussion's last session: its agent is chosen over that session's preferences
          return <AgentPicker feature={t.diff ? "diff" : agentFeature} project={agentProject} sessionId={t.last_session_id ?? null}
            value={quoteAgent.threadId === t.id ? quoteAgent.config : {}} onChange={(config) => setQuoteAgent({ threadId: t.id, config })} />;
        }}
        onAsk={async (p, q, items) => {
          if (!p.threadId) return;
          await onReply(p.threadId, quotedQuestion(p.quote, q), null, items, quoteAgent.threadId === p.threadId ? quoteAgent.config : {});
          setQuoteAgent({ threadId: null, config: {} });
        }} />
      <div className="composer">
        {target ? (
          <div className="muted small flat-target" data-testid="flat-target">
            Replying to <b>#{ordered.findIndex((t) => t.id === target.id) + 1}</b> {quoteLabel(target, 50)}
            {ordered.length > 1 && (
              <select className="flat-target-select" value={target.id} onChange={(e) => setTargetId(e.target.value)} data-testid="flat-target-select" title="Choose which discussion to continue">
                {ordered.map((t, i) => (
                  <option key={t.id} value={t.id}>#{i + 1} {quoteLabel(t, 40)}</option>
                ))}
              </select>
            )}
            <span> · select text in {side ? "the chat" : "the document"} to start a new one</span>
            {targetSess && onSessionChanged && <ModelPicker session={targetSess} onChanged={onSessionChanged} compact />}
          </div>
        ) : (
          <div className="muted small">Select text in {side ? "an answer of the chat to ask the first side question" : "the document to start the first discussion"}.</div>
        )}
        <ComposerInputs pics={pics} disabled={!target} />
        <textarea value={text} onChange={(e) => setText(e.target.value)} disabled={!target} placeholder={target ? `Continue the discussion (${COMPOSER_HINT}; ${INPUTS_HINT})` : "No discussion yet"} onKeyDown={(e) => composerKeyDown(e, () => void send(), setText)} rows={3} data-testid="flat-reply-input" />
        <div className="composer-row">
          <select value={sessionChoice} onChange={(e) => setSessionChoice(e.target.value)} data-testid="flat-reply-session">
            <option value="__last__">This discussion's last session{targetSess ? ` · ${targetSess.provider} ${targetSess.short_id ?? targetSess.status}` : ""}</option>
            <option value="new">New session</option>
            <SessionOptions sessions={sessions.filter((s) => s.id !== target?.last_session_id && s.origin !== "preview" && s.origin !== "priority" && s.origin !== "render")} render={(s) => (
              <option key={s.id} value={s.id}>{s.provider} · {s.display_name ?? s.short_id ?? s.id.slice(0, 8)} {s.status !== "ready" ? `(${s.status})` : ""}</option>
            )} />
          </select>
          <AgentPicker feature={target?.diff ? "diff" : agentFeature} project={agentProject} sessionId={sessionChoice === "new" ? null : sessionChoice === "__last__" ? target?.last_session_id : sessionChoice}
            value={agentCfg} onChange={setAgentCfg} disabled={busy || !target} />
          <AnswerFormatSwitch thread={target} />
          <button className="btn primary" onClick={() => void send()} disabled={busy || !pics.canSend(text) || !target} data-testid="flat-reply-send">Send</button>
        </div>
        {error && <div className="error-text" role="alert">{error}</div>}
      </div>
    </aside>
  );
}

/** How a discussion is named in lists: its quoted passage, or "whole document". */
function targetLabel(t: Thread["target"]): string {
  if (!t) return "";
  const where = t.page ? `${t.unit === "slide" ? "Slide" : "Page"} ${t.page}` : "";
  if (t.kind === "page") return `📑 ${where}`;
  if (t.kind === "area") return `🔲 Area of ${where.toLowerCase()}`;
  if (t.kind === "image") return `🖼 Image${where ? ` · ${where.toLowerCase()}` : ""}`;
  if (!t.page && t.label) return `📝 ${t.label}`;
  return `📑 ${where}`;
}

function quoteLabel(t: { anchor_state: string; anchor: { quote: string }; target?: Thread["target"] }, max: number): string {
  if (t.anchor_state === "page") {
    const q = t.anchor.quote;
    return targetLabel(t.target) + (q ? ` · "${q.slice(0, max)}${q.length > max ? "…" : ""}"` : "");
  }
  if (t.target?.kind !== "side" && (t.anchor_state === "document" || !t.anchor.quote)) return "📄 whole document";
  const q = t.anchor.quote;
  return `"${q.slice(0, max)}${q.length > max ? "…" : ""}"`;
}

/** "Ask about this document": a question box at the top of the panel, always about the whole open document. */
function AskDocument({ onAsk, format, focusKey = 0, draftKey = "ask", agentFeature = "discussion", agentProject, sessionId }: { onAsk: (q: string, items?: MixedItem[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => Promise<void>; format?: string; focusKey?: number; draftKey?: string; agentFeature?: string; agentProject?: string; sessionId?: string | null }) {
  const [q, setQ] = usePersistentState(draftKey, "");
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({}); // this question's agent action, over the preferences
  useEffect(() => setAgentCfg({}), [draftKey, agentFeature, agentProject]); // (an action is for one document)
  const [answerFormat, setAnswerFormat] = useConversationFormat(null);
  const pics = useComposerInputs(draftKey);
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (focusKey) box.current?.focus();
  }, [focusKey]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const what = format === "pdf" ? "this PDF" : format === "image" ? "this image" : "this document";
  const send = async () => {
    const question = pics.message(q);
    if (!pics.canSend(q) || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onAsk(question, pics.items, answerFormat, agentCfg);
      setQ("");
      setAgentCfg({});
      pics.clear();
    } catch (e) {
      const ae = e as ApiError;
      setError(ae.code === "DOCUMENT_VERSION_CONFLICT" ? "The document changed meanwhile; refresh it and send again (your question is kept)." : ae.message || "Send failed");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ask-document" data-testid="ask-document">
      <ComposerInputs pics={pics} />
      <textarea
        ref={box}
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => composerKeyDown(e, () => void send(), setQ, () => setQ(""))}
        placeholder={`Ask about ${what}… (${COMPOSER_HINT})`}
        rows={2}
        data-testid="ask-document-input"
        aria-label={`Ask about ${what}`}
      />
      <div className="ask-document-row">
        <span className="muted small">{format === "image" ? "The image is attached for the agent." : "The agent reads the whole file."} Select text to ask about a passage.</span>
        <AgentPicker feature={agentFeature} project={agentProject} sessionId={sessionId} value={agentCfg} onChange={setAgentCfg} disabled={busy} />
        <AnswerFormatSwitch value={answerFormat} onChange={setAnswerFormat} />
        <button className="btn small primary" onClick={() => void send()} disabled={busy || !pics.canSend(q)} data-testid="ask-document-send">{busy ? "Sending…" : "Ask"}</button>
      </div>
      {error && <div className="error-text small" role="alert">{error}</div>}
    </div>
  );
}

/** Error text from agent CLIs may contain terminal colour codes ("\x1b[91mError:"); show plain text. */
function stripAnsi(s: string): string {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]/g, "");
}
