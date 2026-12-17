import ModelChoice, { ModelChoiceValue } from "./ModelChoice";
import SkillsChip from "./SkillsChip";
import AgentsMdChip from "./AgentsMd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentSession, AnswerFormat, ApiError, OpenDocument, Thread, del, getWorkspace } from "../api";
import DiscussionPanel, { LiveJob, MessageView } from "./DiscussionPanel";
import { Resizer } from "./Layout";
import SelectionAsk, { focusAtEnd, withQuote } from "./SelectionAsk";
import ContextFolders from "./ContextFolders";
import { confirmAction } from "./Confirm";
import { readPersistentState, usePersistentState, writePersistentState } from "../persist";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { PASTE_HINT, PictureStrip, picturesOnly, usePictures } from "./Pictures";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { useConversationFormat } from "../answerFormat";
import { RefContext, useRefOpen } from "./Refs";
import { splitLocal } from "../localPath";
import WikiFolderPicker from "./WikiFolderPicker";
import { AgentPicker, type AgentConfig } from "./AgentPreferences";

export const CHAT_PREFIX = ".waw-chat/";
export const isChatPath = (p: string | null | undefined) => !!p && p.startsWith(CHAT_PREFIX);

type Action = "distill" | "update";

/**
 * A folder chat: an open conversation with the agent about the wiki folder (no particular document). When it has
 * produced something worth keeping, **Distill into a page** writes a new wiki page from it, or **Update source
 * pages** folds what it established back into the pages its content came from; the edits are reviewed in Diff.
 * Selecting a part of an answer asks a **side question** about it: answered in the discussion panel on the right (its
 * own session; Individual / Flat like a document's discussions), so the chat keeps its focus; a distill / update
 * includes the side questions.
 */
export default function ChatView({ doc, folderName, threads, sessions, liveJob, sideLive = null, onStart, onSend, onAction, onRetry, onCancel, onPermission, onReviewChanges, onArchived, onWatchJob, starred, onUpdate,
  onSideAsk, onSideReply, onWatchSideJob, workspaceId, wikis = [], trend, local, machine, radar, pendingSessionId }: {
  /** the session chosen for the next message (Local / machine chat: Continue a session…): the agent picker shows its preferences */
  pendingSessionId?: string | null;
  doc: OpenDocument;
  folderName: string;
  threads: Thread[];
  sessions: AgentSession[];
  liveJob: LiveJob | null;
  /** the running side question's turn */
  sideLive?: LiveJob | null;
  /** `answerFormat`: the form chosen for the new chat's answers */
  /** `agentConfig`: this message's agent action (agent picker), over the chat's preferences */
  onStart: (question: string, modelChoice?: ModelChoiceValue | null, images?: string[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => Promise<void>;
  onSend: (threadId: string, text: string, modelChoice?: ModelChoiceValue | null, images?: string[], agentConfig?: AgentConfig) => Promise<void>;
  /** `targetWorkspace`: a distill into another open wiki folder (null: the chat's own) */
  onAction: (threadId: string, action: Action, target: string | null, note: string, targetWorkspace?: string | null) => Promise<void>;
  onRetry: (threadId: string, messageId: string, sessionChoice: string | null) => Promise<void>;
  onCancel: (jobId: string) => Promise<void>;
  onPermission: (jobId: string, requestId: string, decision: string) => Promise<void>;
  /** `workspace`: the folder a distill wrote into, when it is not the chat's own */
  onReviewChanges: (workspace?: string) => void;
  onArchived: () => void;
  /** a folder chat: rename it (its title) or star it (listed apart, first) */
  starred?: boolean;
  onUpdate?: (change: { title?: string; starred?: boolean }) => Promise<void>;
  /** follow a running turn (e.g. one started elsewhere: a change summary, or after a reload) */
  onWatchJob?: (jobId: string) => void;
  /** a side question about `quote` (a part of the answer `messageId` of the chat `mainId`): its thread's id */
  onSideAsk?: (mainId: string, messageId: string | null, quote: string, question: string, images?: string[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => Promise<string | null>;
  onSideReply?: (threadId: string, text: string, sessionChoice: string | null, images?: string[], agentConfig?: AgentConfig) => Promise<void>;
  onWatchSideJob?: (jobId: string) => void;
  /** the chat's project (folder) when it is not the window's active one */
  workspaceId?: string;
  /** the wiki folders open in the window: where a distill can put its page */
  wikis?: { id: string; name: string }[];
  /** a Trend chat about this repository (the agent reads its insights data; nothing to distill into the wiki) */
  trend?: string;
  /** a chat about a folder / file of Local files (its absolute path): the agent works there, nothing to distill */
  local?: string;
  /** a chat with the agent driving this machine (Machines view): it runs commands there, nothing to distill */
  machine?: string;
  /** an AI Radar chat (the agent reads the radar's items and digests) */
  radar?: boolean;
}) {
  const offWiki = !!trend || !!local || !!machine || !!radar;
  const thread = threads.find((t) => t.target?.kind !== "side") ?? null; // a chat is one conversation…
  const sides = thread ? threads.filter((t) => t.target?.kind === "side" && t.target.of === thread.id) : []; // …and its side questions
  const [sideOpen, setSideOpen] = usePersistentState("chat.sideOpen", true);
  const [sideMode, setSideMode] = usePersistentState<"individual" | "flat">("chat.sideMode", "individual");
  const [sideWidth, setSideWidth] = usePersistentState("chat.sideWidth", 420);
  const resizeSide = useCallback((dx: number) => setSideWidth((w) => Math.min(900, Math.max(280, w - dx))), [setSideWidth]);
  const [activeSideId, setActiveSideId] = useState<string | null>(null);
  const activeSide = sides.find((t) => t.id === activeSideId) ?? null;
  // a side question opened from elsewhere (Recent agent sessions): shown once its chat's threads are there
  const sideIds = sides.map((t) => t.id).join(",");
  const [focusAsk, setFocusAsk] = useState(0);
  useEffect(() => {
    const on = () => setFocusAsk((n) => n + 1);
    window.addEventListener("waw-focus-side", on);
    return () => window.removeEventListener("waw-focus-side", on);
  }, []);
  useEffect(() => {
    const want = readPersistentState<string | null>(`chat.focusSide.${doc.document_id}`, null);
    if (!want || !sides.some((t) => t.id === want)) return;
    writePersistentState(`chat.focusSide.${doc.document_id}`, null);
    setActiveSideId(want);
    setSideOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.document_id, sideIds, focusAsk]);
  const messagesRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const title = (doc.text.split("\n", 1)[0] || "Chat").replace(/^#\s*/, "");
  const control = doc.chat_scope === "control_center";
  const [text, setText] = usePersistentState(`chat.${doc.document_id}`, ""); // an unsent message survives a reload
  const [busy, setBusy] = useState(false);
  const [refs, setRefs] = useState<"chat" | "repo" | null>(null);
  const insightsRepo = doc.insights_repo ?? trend ?? null;
  const [err, setErr] = useState<string | null>(null);
  const pics = usePictures();
  const [action, setAction] = useState<Action | null>(null);
  const [target, setTarget] = useState("");
  const [note, setNote] = useState("");
  const [acted, setActed] = useState<{ ws: string | null } | null>(null);
  // a distill: the wiki folder the page goes into (null: the chat's own), and the page's form (its extension)
  const chatWs = workspaceId ?? getWorkspace() ?? "";
  const [destWs, setDestWs] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);
  const sessionsById = Object.fromEntries(sessions.map((s) => [s.id, s]));
  const live = liveJob && thread && liveJob.threadId === thread.id ? liveJob : null;
  const liveMessageId = thread?.messages.find((m) => m.job_id === liveJob?.jobId)?.id;
  const running = !!thread?.messages.some((m) => m.role === "agent" && ["queued", "running", "waiting_for_session"].includes(m.id === liveMessageId && live ? live.status : m.status));
  const pendingJob = thread?.messages.find((m) => m.role === "agent" && m.job_id && ["queued", "running", "waiting_provider_permission", "waiting_for_session"].includes(m.status))?.job_id ?? null;
  useEffect(() => {
    if (pendingJob && pendingJob !== liveJob?.jobId) onWatchJob?.(pendingJob);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingJob]);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [thread?.messages.length, live?.text.length]);
  const sidePending = sides.flatMap((t) => t.messages).find((m) => m.role === "agent" && m.job_id && ["queued", "running", "waiting_provider_permission", "waiting_for_session"].includes(m.status))?.job_id ?? null;
  useEffect(() => {
    if (sidePending && sidePending !== sideLive?.jobId) onWatchSideJob?.(sidePending);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sidePending]);
  const showMessage = (id: string | null | undefined) => {
    const el = id ? messagesRef.current?.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(id)}"]`) : null;
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  useEffect(() => {
    const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50) || "notes";
    setTarget((t) => t || `${slug}.md`);
  }, [title]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const [modelChoice, setModelChoice] = usePersistentState<ModelChoiceValue | null>(`chat.model.${doc.document_id}`, null);
  const [answerFormat, setAnswerFormat] = useConversationFormat(thread);
  const chatSession = thread?.last_session_id ? sessions.find((x) => x.id === thread.last_session_id) ?? null : null;
  // the team answering this chat (its last answer's): the picker shows it until another agent is chosen. Only a team
  // put there for that reason (`autoTeam`, not one chosen in the menu) follows the answers: replaced when another
  // team answers, dropped when a single agent does
  const lastAgent = [...(thread?.messages ?? [])].reverse().find((m) => m.role === "agent") ?? null;
  const team = lastAgent?.agent_system?.system_id ?? null;
  const autoTeam = useRef<string | null>(null);
  const shownTeam = (c: ModelChoiceValue | null) => !!c && Object.keys(c).length === 1 && !!c.agent_system && (c.agent_system === team || c.agent_system === autoTeam.current);
  useEffect(() => {
    if (modelChoice && !shownTeam(modelChoice)) return; // (chosen in the menu: kept)
    autoTeam.current = team;
    const next = team ? { agent_system: team } : null;
    if ((modelChoice?.agent_system ?? null) !== team) setModelChoice(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [team, lastAgent?.id]);
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({}); // this message's agent action (agent picker)
  const [sideAgent, setSideAgent] = useState<AgentConfig>({}); // a new side question's (its own new session)
  useEffect(() => { setAgentCfg({}); setSideAgent({}); }, [doc.document_id, workspaceId]); // (an action is for one chat)
  const agentFeature = machine || (local && splitLocal(local).machine) ? "machine" : local ? "local" : "chat";
  const send = () => {
    const q = text.trim() || (pics.pictures.length ? picturesOnly(pics.pictures.length) : "");
    if (!q || running) return;
    const agent = Object.keys(agentCfg).length ? agentCfg : undefined;
    const picks = !!agent && (["provider", "model", "variant", "system_id"] as const).some((k) => k in agent);
    // the team kept in the model picker only because it answers this chat gives way to the agent picker's choice
    // (which goes on with that team, its agents taking the chosen model, unless it clears the team)
    const sticky = shownTeam(modelChoice);
    // a session chosen for this message (Continue a session…): it answers, so neither the team shown only because it
    // answered here nor "default" (which would move to another session) is sent; the server then leaves out the
    // chat's team, and the preferences the picker shows (this session's included, a team of theirs too) apply
    const native = !!pendingSessionId && (sticky || !modelChoice);
    // "default" chosen in a chat a team answers: the default agent answers (no choice at all would keep the team)
    const choice = native || (picks && (sticky || !modelChoice)) ? null : modelChoice ?? (team ? {} : null);
    void run(async () => {
      if (thread) await onSend(thread.id, q, choice, pics.urls, agent);
      else await onStart(q, choice, pics.urls, answerFormat, agent);
      if (!machine && !modelChoice?.agent_system) setModelChoice(null);
      // the agent picker's choice took the place of the team shown only because it answered: not sent again with the
      // next message (the menu shows the team of the answer to this one when it comes)
      if ((picks || native) && sticky) { autoTeam.current = null; setModelChoice(null); }
      setAgentCfg({});
      setText("");
      pics.clear();
    });
  };
  const distillFormat: AnswerFormat = /\.html$/i.test(target.trim()) ? "html" : "markdown";
  const setDistillFormat = (f: AnswerFormat) => setTarget((t) => (t.trim().replace(/\.(md|html?)$/i, "") || "notes") + (f === "html" ? ".html" : ".md"));
  const otherWs = action === "distill" && destWs && destWs !== chatWs ? destWs : null;
  const startAction = (a: Action) => {
    setAction(a);
    if (a !== "distill" || action === "distill") return;
    setDistillFormat(answerFormat); // the page's form starts as the chat's
  };
  const doAction = () => {
    if (!thread || !action) return;
    void run(async () => {
      await onAction(thread.id, action, action === "distill" ? target.trim() : null, note.trim() || "-", otherWs);
      setAction(null);
      setNote("");
      setActed({ ws: otherWs });
    });
  };
  const archive = () => {
    void run(async () => {
      if (!(await confirmAction({ title: `Archive the chat "${title}"?`, message: "It leaves the folder's chat list. Its conversation is kept (and stays in Recent).", confirmLabel: "Archive chat" }))) return;
      await del(`/chats?path=${encodeURIComponent(doc.path)}`, workspaceId ? { workspace: workspaceId } : undefined);
      onArchived();
    });
  };

  // on a machine (Machines chat, or Local files chat of a machine folder) an absolute path the agent links to is the
  // machine's: `/a/b` → `machine:/a/b`, opened in Local files over ssh
  const followRef = useRefOpen();
  const onHost = machine ?? (local ? splitLocal(local).machine : null);
  const refOpen = useMemo(() => (followRef && onHost
    ? (href: string) => followRef(href.startsWith("/") ? `${onHost}:${href}` : href)
    : followRef), [followRef, onHost]);
  return (
    <RefContext.Provider value={refOpen}>
    <div className="chat-wrap">
    <div className="chat-view" data-testid="chat-view">
      <header className="chat-head">
        <div>
          <h2 className="chat-title" data-testid="chat-title">{title}</h2>
          <div className="small" data-testid="chat-scope-label">{control ? "Control Center · Read-only" : machine ? "Machine" : local ? "Local files" : radar ? "AI Radar" : "Wiki"}</div>
          {control ? <div className="muted small" data-testid="chat-enabled-sources">{(doc.chat_sources ?? []).map((source) => ({ reviews: "Reviews", insights: "Insights", agents: "Agent jobs" }[source] ?? source)).join(" · ")}</div>
            : radar
            ? <div className="muted small">Chat with the agent about <b>what is new in AI</b> — it reads AI Radar's fetched items and digests to answer.</div>
            : trend
            ? <div className="muted small">Chat with the agent about <b>{trend}</b> — it reads the daily summaries, reports and fetched issues / PRs to answer.</div>
            : machine
            ? <div className="muted small">The agent drives <b className="mono">{machine}</b> — it runs commands there to do what you ask.</div>
            : local
            ? <div className="muted small">Chat with the agent about <b className="mono" title={local}>{local}</b> — it reads the files there to answer (and edits them when asked).</div>
            : <div className="muted small">Chat with the agent about <b>{folderName}</b> — it searches and reads the wiki to answer.</div>}
        </div>
        <span className="spacer" />
        {!control && <SkillsChip workspace={workspaceId ?? getWorkspace()} docId={doc.document_id} />}
        {!control && <AgentsMdChip workspace={workspaceId ?? getWorkspace()} docId={doc.document_id} />}
        {!control && !offWiki && <button className="btn small" onClick={() => onReviewChanges()} title="Review the folder's uncommitted changes (what a distill / update wrote)" data-testid="chat-review-changes">Review changes</button>}
        {!control && <button className="btn small" onClick={() => setRefs("chat")} title="Extra folders on the server the agent reads for this chat" data-testid="chat-refs">Reference folders</button>}
        {onUpdate && <>
          <button className={`icon-btn session-star ${starred ? "on" : ""}`} aria-pressed={!!starred} disabled={busy} data-testid="chat-star"
            title={starred ? "Unstar: back among the other chats" : "Star: list it apart, first"} onClick={() => void run(() => onUpdate({ starred: !starred }))}>{starred ? "★" : "☆"}</button>
          <button className="icon-btn" disabled={busy} title="Rename this chat" aria-label="Rename this chat" data-testid="chat-rename"
            onClick={() => { const t = window.prompt("Rename this chat:", title); if (t && t.trim() && t.trim() !== title) void run(() => onUpdate({ title: t.trim() })); }}>✎</button>
        </>}
        <button className="btn small" onClick={archive} disabled={busy} data-testid="chat-archive">Archive</button>
      </header>
      {refs === "chat" && (
        <ContextFolders key="chat" scope={`chat:${workspaceId ?? getWorkspace()}:${doc.path}`} onClose={() => setRefs(null)}
          title={insightsRepo ? `For this discussion only (${insightsRepo}'s reference folders apply too).` : "For this chat only (the wiki folder's reference folders apply too)."}
          footer={insightsRepo ? <button className="link-btn small" onClick={() => setRefs("repo")} data-testid="chat-refs-repo">Folders for every {insightsRepo} discussion…</button> : undefined} />
      )}
      {refs === "repo" && insightsRepo && (
        <ContextFolders key="repo" scope={`insights:${insightsRepo}`} title={`For every discussion about ${insightsRepo}'s reports, and its trend chats.`} onClose={() => setRefs(null)}
          footer={<button className="link-btn small" onClick={() => setRefs("chat")}>Folders for this discussion only…</button>} />
      )}
      <div className="chat-main">
      <section className="chat-messages messages" ref={messagesRef}>
        {!thread && control && <div className="chat-empty muted">No messages yet.</div>}
        {!thread && radar && <div className="chat-empty muted">Ask anything about what AI Radar has seen — a topic over a month, a lab's news, the papers on something.</div>}
        {!thread && trend && <div className="chat-empty muted">Ask anything about {trend}'s activity — e.g. summarize a period from its daily summaries and reports.</div>}
        {!thread && machine && <div className="chat-empty muted">Ask the agent to do something on {machine} — check its state, install, build, test or run something, find a file.</div>}
        {!thread && local && !machine && <div className="chat-empty muted">Ask anything about {local} — what it does, how it fits together, where something is; ask for a change and the agent edits the files.</div>}
        {!thread && !control && !offWiki && <div className="chat-empty muted">Ask anything about this wiki — questions across pages, comparisons, open issues. When the conversation is worth keeping, distill it into a page or fold it back into the pages it came from.</div>}
        {thread?.messages.map((m) => (
          <MessageView key={m.id} m={m} session={m.session_id ? sessionsById[m.session_id] : undefined} live={m.id === liveMessageId ? live : null}
            onRetry={(sid) => onRetry(thread.id, m.id, sid)} onCancel={onCancel} onPermission={onPermission} sessions={sessions} />
        ))}
        <div ref={bottom} />
      </section>
      {thread && onSideAsk && (
        <SelectionAsk container={messagesRef} hint={control ? "Ask a side question" : offWiki ? "Answered in the side questions panel" : "Answered in the side questions panel; included when you distill"} testId="chat-sel-ask"
          label="Ask in side chat" startFormat={answerFormat} quote={{ label: "Ask in chat", onQuote: (p) => { setText((t) => withQuote(t, p.quote)); focusAtEnd(inputRef); } }}
          extra={<AgentPicker feature={agentFeature} project={workspaceId} sessionId={null} value={sideAgent} onChange={setSideAgent} />}
          onAsk={async (p, q, images, format) => {
            const id = await onSideAsk(thread.id, p.messageId, p.quote, q, images, format, Object.keys(sideAgent).length ? sideAgent : undefined);
            setSideAgent({});
            if (id) setActiveSideId(id);
            setSideOpen(true);
          }} />
      )}
      {err && <div className="banner warn small" role="alert" data-testid="chat-error">{err}</div>}
      {acted && !running && (
        <div className="banner small" data-testid="chat-acted">
          The agent changed {acted.ws ? <b>{wikis.find((w) => w.id === acted.ws)?.name ?? "the other wiki"}</b> : "the wiki"}: <button className="link-btn" onClick={() => onReviewChanges(acted.ws ?? undefined)} data-testid="chat-acted-review">review the changes</button> (keep, edit or revert them; commit when happy).
        </div>
      )}
      {thread && !control && !offWiki && (
        <div className="chat-actions" data-testid="chat-actions">
          <span className="small strong">Turn into wiki content:</span>
          <label className="small"><input type="radio" name="chat-action" checked={action === "distill"} onChange={() => startAction("distill")} data-testid="chat-action-distill" /> Distill into a new page</label>
          <label className="small"><input type="radio" name="chat-action" checked={action === "update"} onChange={() => startAction("update")} data-testid="chat-action-update" /> Update the pages it came from</label>
          {action && (
            <div className="chat-action-box">
              {action === "distill" && <>
                <span className="mode-switch" role="group" aria-label="Form of the page" data-testid="chat-distill-format" data-format={distillFormat}>
                  <button type="button" className={distillFormat === "markdown" ? "active" : ""} aria-pressed={distillFormat === "markdown"} onClick={() => setDistillFormat("markdown")}
                    title="A Markdown page (.md)" data-testid="chat-distill-md">MD</button>
                  <button type="button" className={distillFormat === "html" ? "active" : ""} aria-pressed={distillFormat === "html"} onClick={() => setDistillFormat("html")}
                    title="One self-contained HTML page (.html), shown in the wiki in a sandbox (no network, no access to the app)" data-testid="chat-distill-html">HTML</button>
                </span>
                <button type="button" className="btn small" onClick={() => setPicking(true)} title="Choose the folder of the page: in this wiki or another one open in this window" data-testid="chat-target-browse">
                  📁 {(otherWs && wikis.find((w) => w.id === otherWs)?.name) || folderName}
                </button>
                <label className="small">Page <input className="mono" value={target} onChange={(e) => setTarget(e.target.value)} placeholder={distillFormat === "html" ? "folder/page.html" : "folder/page.md"} data-testid="chat-target" /></label>
              </>}
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={action === "distill" ? "Optional: what to focus on, audience, structure…" : "Optional: which pages, what to leave alone…"} data-testid="chat-action-note" />
              <button className="btn small primary" disabled={busy || running || (action === "distill" && !/\.(md|html)$/i.test(target.trim()))} onClick={doAction} data-testid="chat-action-run">
                {action === "distill" ? "Distill" : "Update pages"}
              </button>
              <button className="btn small" onClick={() => setAction(null)}>Cancel</button>
            </div>
          )}
          {picking && (
            <WikiFolderPicker wikis={wikis.length ? wikis : [{ id: chatWs, name: folderName }]}
              start={{ ws: destWs ?? chatWs, folder: target.trim().includes("/") ? target.trim().slice(0, target.trim().lastIndexOf("/")) : "" }}
              onClose={() => setPicking(false)}
              onChoose={(ws, folder) => {
                setPicking(false);
                setDestWs(ws === chatWs ? null : ws);
                setTarget((t) => { const base = t.trim().split("/").pop() || "notes.md"; return folder ? `${folder}/${base}` : base; });
              }} />
          )}
        </div>
      )}
      <div className="chat-composer">
        <PictureStrip pics={pics} />
        <textarea ref={inputRef} rows={3} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
          placeholder={`${thread ? "Continue the conversation" : machine ? `Ask the agent to do something on ${machine}` : `Ask about ${radar ? "AI news" : trend ?? (local ? local.split("/").pop() || local : folderName)}`} (${COMPOSER_HINT}; ${PASTE_HINT})`}
          {...pics.handlers} onKeyDown={(e) => composerKeyDown(e, send, setText, () => setText(""))} data-testid="chat-input" autoFocus />
        <div className="chat-composer-bar">
          <ModelChoice value={pendingSessionId && shownTeam(modelChoice) ? null : modelChoice} onChange={setModelChoice}
            session={(pendingSessionId ? sessions.find((x) => x.id === pendingSessionId) : null) ?? chatSession} systems={!trend && !radar} projects={!offWiki && !control} />
          <AgentPicker feature={agentFeature} project={workspaceId} sessionId={pendingSessionId ?? thread?.last_session_id ?? doc.default_session_id ?? null} value={agentCfg} onChange={setAgentCfg} disabled={busy} />
          <AnswerFormatSwitch value={answerFormat} onChange={setAnswerFormat} />
          <span className="spacer" />
          <button className="btn primary" disabled={busy || running || (!text.trim() && !pics.pictures.length)} onClick={send} data-testid="chat-send">{running ? "Agent is answering…" : "Send"}</button>
        </div>
      </div>
      </div>
    </div>
      {sides.length > 0 && !sideOpen && (
        <button className="chat-side-tab" onClick={() => setSideOpen(true)} title="Show the side questions" data-testid="chat-side-expand">‹ Side questions ({sides.length})</button>
      )}
      {sides.length > 0 && sideOpen && (
        <div className="chat-side" style={{ width: sideWidth }} data-testid="chat-side">
          <DiscussionPanel side thread={activeSide} threads={sides} sessions={sessions} defaultSessionId={null} liveJob={sideLive}
            agentFeature={agentFeature} agentProject={workspaceId}
            onReply={(tid, q, sc, images, agent) => (onSideReply ? onSideReply(tid, q, sc, images, agent) : onSend(tid, q, null, images, agent))}
            onRetry={onRetry} onCancel={onCancel} onPermission={onPermission}
            onSelectThread={(id) => {
              setActiveSideId(id);
              const t = sides.find((x) => x.id === id);
              if (t) showMessage(t.target?.message_id);
            }}
            onShowQuote={(t) => showMessage(t.target?.message_id)}
            docId={null} onRequestReanchor={() => undefined} reanchorArmed={false}
            onCollapse={() => setSideOpen(false)} resizer={<Resizer side="left" onResize={resizeSide} onFold={() => setSideOpen(false)} label="side questions panel" />}
            mode={sideMode} onModeChange={setSideMode} />
        </div>
      )}
    </div>
    </RefContext.Provider>
  );
}
