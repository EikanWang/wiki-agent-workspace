import { useCallback, useEffect, useState } from "react";
import { AgentSession, ApiError, OpenDocument, Thread, WorkspaceInfo, get, getIn, newIdempotencyKey, patch, post } from "../api";
import { wholeDocument } from "../textmodel";
import ChatView from "./ChatView";
import { NamedFileIcon } from "./FileIcon";
import { useJobStream } from "./DiscussionPanel";
import ModelChoice, { ModelChoiceValue } from "./ModelChoice";
import { AgentPicker, type AgentConfig } from "./AgentPreferences";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { usePersistentState, writePersistentState } from "../persist";
import { ComposerInputs, INPUTS_HINT, useComposerInputs, inputsBody } from "./ComposerInputs";
import { utc8 } from "../time";
import SessionPicker from "./SessionPicker";
import type { LocalQuote } from "./LocalEditor";
import { splitLocal } from "../localPath";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { useConversationFormat } from "../answerFormat";

export interface LocalChatTarget { path: string; kind: "folder" | "file" }
/** a machine of the Machines view the agent drives (`local`: this server) */
export interface DriveTarget { name: string; label: string; local: boolean }
type DriveMode = "server" | "machine";
interface LocalAbout { path: string; kind: "folder" | "file"; cwd: string; machine?: string; wiki?: string; drive?: string; mode?: DriveMode }
interface LocalChatItem { path: string; document_id: string; workspace_id: string; title: string; messages: number; updated_at: string | null; about?: LocalAbout }

/** a selected part of a file, asked about */
export interface LocalAsk extends LocalQuote { path: string; at: number }

const linesOf = (q: LocalQuote) => (q.lines ? (q.lines[0] === q.lines[1] ? `line ${q.lines[0]}` : `lines ${q.lines[0]}–${q.lines[1]}`) : "");

/** The message as sent: the selected part (quoted, with where it is) before the question. */
export function withQuote(q: LocalAsk | null, text: string): string {
  if (!q) return text;
  const name = q.path.split("/").pop() || q.path;
  const where = linesOf(q);
  const quoted = q.text.replace(/\s+$/, "").split("\n").map((l) => `> ${l}`).join("\n");
  return `About this part of \`${name}\`${where ? ` (${where})` : ""}:\n\n${quoted}\n\n${text}`;
}

const sessionLabel = (s: AgentSession) => `${s.provider} · ${s.display_name ?? "session"}${s.short_id ? ` #${s.short_id}` : ""}`;

/**
 * Chat with the agent about a folder or a file of Local files, like a wiki folder chat: the agent works in the opened
 * folder holding it, reads the files to answer and edits them when asked. Shown next to the Local files editor; the
 * chats about this path can be picked at the top (or a new one started). An existing agent session (of the app, or a
 * provider's such as a terminal conversation) can be picked to continue: the chat's next message goes to it. A wiki
 * folder of the window can be chosen as the chat's reference wiki (the agent searches and reads it, read-only).
 *
 * With `drive`, the chats of a machine of the Machines view instead: the agent drives that machine — from this server
 * through the app's ssh (mode "server", the default) or running on it (mode "machine"), switchable per chat.
 */
export default function LocalChat({ target, drive, sessions, workspaces, onClose, onSessionsChanged, ask, onAskTaken }: {
  target: LocalChatTarget; sessions: AgentSession[]; onClose: () => void; onSessionsChanged?: () => Promise<void>;
  drive?: DriveTarget;
  /** the window's wiki folders: one can be the chat's reference wiki */
  workspaces: WorkspaceInfo[];
  /** a selected part of a file to ask about: it goes with the next message */
  ask?: LocalAsk | null; onAskTaken?: () => void;
}) {
  const [quote, setQuote] = useState<LocalAsk | null>(null);
  useEffect(() => {
    if (!ask) return;
    setQuote(ask);
    onAskTaken?.();
    setTimeout(() => document.querySelector<HTMLTextAreaElement>(".local-chat .chat-composer textarea")?.focus(), 0);
  }, [ask?.at]); // eslint-disable-line react-hooks/exhaustive-deps
  const [chats, setChats] = useState<LocalChatItem[]>([]);
  const key = drive ? `machine.chat.${drive.name}` : `local.chat.${target.path}`;
  const base = drive ? `/machines/${encodeURIComponent(drive.name)}/chats` : "/local/chats";
  const [openPath, setOpenPath] = usePersistentState<string | null>(key, null);
  const open = chats.find((c) => c.path === openPath) ?? null;
  const [doc, setDoc] = useState<OpenDocument | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [sideJobId, setSideJobId] = useState<string | null>(null);
  const [first, setFirst] = usePersistentState(drive ? `${key}.new` : `local.chat.new.${target.path}`, "");
  const firstPics = useComposerInputs(drive ? `${key}.new` : `local.chat.new.${target.path}`);
  const [firstModel, setFirstModel] = useState<ModelChoiceValue | null>(null);
  const [firstAgent, setFirstAgent] = useState<AgentConfig>({}); // the new chat's agent action (agent picker)
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [session, setSession] = useState<AgentSession | null>(null); // the session the next message continues
  const [picking, setPicking] = useState(false);
  // the chat's own conversation (as ChatView): the session it runs when no other one is chosen for the next message
  const mainThread = threads.find((t) => t.target?.kind !== "side") ?? null;
  const name = drive ? drive.label : target.path.split("/").pop() || target.path;
  const [newMode, setNewMode] = usePersistentState<DriveMode>(`${key}.mode`, "server"); // a new chat's mode
  const mode: DriveMode = !drive || drive.local ? "server" : open ? open.about?.mode ?? "server" : newMode;
  // on a machine the agent runs there (its own CLI, over ssh): sessions of this server cannot be continued
  const machine = drive ? (mode === "machine" ? drive.name : null) : splitLocal(target.path).machine;
  const wikis = workspaces.filter((w) => w.available);
  const primary = workspaces.find((w) => w.primary)?.id; // (a new chat's document, so its preferences' project, is there)
  const [lastWiki, setLastWiki] = usePersistentState("local.chat.wiki", ""); // a new chat starts with the last choice
  const wiki = open ? open.about?.wiki ?? "" : wikis.some((w) => w.id === lastWiki) ? lastWiki : "";
  const wikiInfo = wikis.find((w) => w.id === wiki) ?? null;
  const chooseWiki = async (id: string) => {
    setLastWiki(id);
    if (!open) return;
    setErr(null);
    try {
      const r = await patch<{ about: LocalAbout }>(base, { workspace_id: open.workspace_id, path: open.path, wiki: id || null });
      setChats((cs) => cs.map((c) => (c.path === open.path ? { ...c, about: r.about } : c)));
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const chooseMode = async (m: DriveMode) => {
    setNewMode(m);
    if (!open) return;
    setErr(null);
    try {
      const r = await patch<{ about: LocalAbout }>(base, { workspace_id: open.workspace_id, path: open.path, mode: m });
      setChats((cs) => cs.map((c) => (c.path === open.path ? { ...c, about: r.about } : c)));
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };

  const loadList = useCallback(async () => {
    try {
      setChats((await get<{ chats: LocalChatItem[] }>(drive ? base : `/local/chats?path=${encodeURIComponent(target.path)}`)).chats);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setLoaded(true);
    }
  }, [target.path, base]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setLoaded(false); setErr(null); void loadList(); }, [loadList]);

  const loadThreads = useCallback(async (d: OpenDocument, ws: string) => {
    setThreads((await getIn<{ threads: Thread[] }>(ws, `/documents/${d.document_id}/threads`)).threads);
  }, []);
  useEffect(() => {
    setDoc(null);
    setThreads([]);
    if (!open) return;
    let alive = true;
    getIn<OpenDocument>(open.workspace_id, `/documents/open?path=${encodeURIComponent(open.path)}`)
      .then(async (d) => {
        if (!alive) return;
        setDoc(d);
        await loadThreads(d, open.workspace_id);
      })
      .catch((e) => alive && setErr((e as ApiError).message));
    return () => { alive = false; };
  }, [open?.path, open?.workspace_id, loadThreads]); // eslint-disable-line react-hooks/exhaustive-deps

  const ws = open?.workspace_id ?? "";
  const live = useJobStream(jobId, () => {
    if (doc && ws) void loadThreads(doc, ws);
    void loadList();
  });
  const sideLive = useJobStream(sideJobId, () => {
    if (doc && ws) void loadThreads(doc, ws);
  });
  const after = async (jid: string) => {
    if (doc && ws) await loadThreads(doc, ws);
    setJobId(jid);
  };

  const [firstFormat, setFirstFormat] = useConversationFormat(null);
  const startNew = async () => {
    const typed = firstPics.message(first);
    if (!typed) return;
    const q = withQuote(quote, typed);
    setBusy(true);
    setErr(null);
    try {
      const title = typed.replace(/\s+/g, " ").slice(0, 60) + (typed.length > 60 ? "…" : "");
      const c = drive
        ? await post<LocalChatItem>(base, { title, wiki: wiki || undefined, mode })
        : await post<LocalChatItem>("/local/chats", { path: target.path, title, wiki: wiki || undefined });
      const d = await getIn<OpenDocument>(c.workspace_id, `/documents/open?path=${encodeURIComponent(c.path)}`);
      const r = await post<{ job_id: string }>(`/documents/${d.document_id}/threads`,
        { ...wholeDocument(), version_sha256: d.sha256, question: q, model_choice: firstModel ?? undefined, ...inputsBody(firstPics.items), session_id: session?.id, answer_format: firstFormat,
          agent_config: Object.keys(firstAgent).length ? firstAgent : undefined },
        { idempotencyKey: newIdempotencyKey(), workspace: c.workspace_id });
      if (drive && firstModel) writePersistentState(`chat.model.${d.document_id}`, firstModel);
      setFirst("");
      firstPics.clear();
      setFirstAgent({});
      if (!firstModel?.agent_system) setFirstModel(null);
      setSession(null);
      setQuote(null);
      await loadList();
      setOpenPath(c.path);
      setJobId(r.job_id);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="local-chat" data-testid={drive ? "machine-chat" : "local-chat"} data-path={target.path} data-mode={drive ? mode : undefined}>
      <div className="local-chat-bar">
        {drive
          ? <span className="local-chat-about" title={`The agent drives ${name}`}>💬 Agent · <b>{name}</b></span>
          : <span className="local-chat-about mono" title={target.path}><NamedFileIcon name={target.path} dir={target.kind === "folder"} /> {name}</span>}
        <select value={open?.path ?? ""} onChange={(e) => setOpenPath(e.target.value || null)} title={drive ? `Chats with the agent driving ${name}` : "Chats about this path"} data-testid="local-chat-pick">
          <option value="">＋ New chat</option>
          {chats.map((c) => <option key={c.path} value={c.path}>{c.title} ({c.messages}{c.updated_at ? ` · ${utc8(c.updated_at, false)}` : ""})</option>)}
        </select>
        <select value={wiki} onChange={(e) => void chooseWiki(e.target.value)} data-testid="local-chat-wiki"
          title={wikiInfo ? `Reference wiki: the agent searches and reads ${wikiInfo.root} (read-only) along with the files` : "Reference wiki: a wiki folder the agent searches and reads along with the files"}>
          <option value="">No reference wiki</option>
          {wiki && !wikiInfo && <option value={wiki}>📖 (a folder no longer open)</option>}
          {wikis.map((w) => <option key={w.id} value={w.id}>📖 {w.name}</option>)}
        </select>
        {drive && !drive.local && (
          <select value={mode} onChange={(e) => void chooseMode(e.target.value as DriveMode)} data-testid="machine-chat-mode"
            title={mode === "server"
              ? `The agent runs on this server and acts on ${name} through the app's ssh connection (helper commands); switch for the next messages`
              : `The agent runs on ${name} itself (its own agent CLI, over ssh — set it up in Machines); switch for the next messages`}>
            <option value="server">🖥 From this server (ssh)</option>
            <option value="machine">⇢ On {name} (its agent CLI)</option>
          </select>
        )}
        {machine && !drive && <span className="chip" title={`The agent runs on ${machine} (its own agent CLI, over ssh), in the folder there; a reference wiki is copied there read-only`} data-testid="local-chat-machine">on {machine}</span>}
        <span className="spacer" />
        {open && doc && !machine && <button className="icon-btn small" onClick={() => setPicking(true)} title="Continue in an existing agent session" data-testid="local-chat-session">🔗</button>}
        <button className="icon-btn small" onClick={onClose} title="Close the chat" aria-label="Close the chat" data-testid="local-chat-close">×</button>
      </div>
      {err && <div className="banner warn small" role="alert">{err} <button className="icon-btn small" onClick={() => setErr(null)}>×</button></div>}
      {quote && (
        <div className="local-chat-quote" data-testid="local-chat-quote">
          <div className="sel-head">
            <span>Asking about {quote.path.split("/").pop()}{linesOf(quote) ? ` · ${linesOf(quote)}` : ""}</span>
            <button className="icon-btn small" onClick={() => setQuote(null)} title="Don't attach the selection" data-testid="local-chat-quote-clear">×</button>
          </div>
          <div className="sel-quote">{quote.text}</div>
          <div className="muted small">It goes with your {open ? "next message" : "first message"} — type the question below.</div>
        </div>
      )}
      {open && session && (
        <div className="banner small" data-testid="local-chat-session-next">
          <span>The next message continues the session <b>{sessionLabel(session)}</b> (with this conversation so far).</span>
          <button className="icon-btn small" onClick={() => setSession(null)} title="Keep the chat's own session" data-testid="local-chat-session-clear">×</button>
        </div>
      )}
      {!open && (loaded || !openPath) && (
        <div className="chat-new" data-testid="local-chat-new">
          <h2>{drive ? <>Ask the agent to drive <span className="mono">{name}</span></> : <>Chat about <span className="mono">{name}</span></>}</h2>
          {drive ? (
            <div className="muted small">
              {drive.local
                ? <>The agent runs on this server, in your home folder, and runs the commands you ask for here.</>
                : mode === "server"
                ? <>The agent runs on this server and acts on <b>{name}</b> by running commands there through the app's ssh connection (its host keys and bastions). Switch above to run the agent on {name} itself.</>
                : <>The agent runs on <b>{name}</b> itself (its own agent CLI, set up in Machines → Set up), in its home folder, and runs the commands there.</>}
              {" "}Ask it to check, install, build, test or run something; it says what it will run before anything destructive.
              {wikiInfo ? <> It also follows the wiki <b>{wikiInfo.name}</b> (read-only).</> : null}
            </div>
          ) : (
          <div className="muted small">
            An open conversation with the agent about the {target.kind} <b className="mono">{target.path}</b>. It works in the
            opened folder that holds it{machine ? <> — on <b>{machine}</b>, where it runs that machine's own agent CLI (set it up in Machines)</> : null}, reads
            the files to answer and cites them; ask for a change and it edits the files (they show up in the editor).
            {wikiInfo ? <> It also searches and reads the wiki <b>{wikiInfo.name}</b> (read-only) as its reference.</> : <> Pick a reference wiki above to have it read a wiki folder too.</>}
          </div>
          )}
          {loaded && chats.length > 0 && <div className="muted small">{chats.length} earlier chat{chats.length === 1 ? "" : "s"} {drive ? "with it" : "about it"} — pick one above to continue.</div>}
          <div className="chat-composer">
            <ComposerInputs pics={firstPics} />
            <textarea autoFocus rows={5} value={first} onChange={(e) => setFirst(e.target.value)}
              placeholder={`${drive ? `Ask the agent to do something on ${name}` : `Ask anything about ${name}`} (${COMPOSER_HINT}; ${INPUTS_HINT})`} onKeyDown={(e) => composerKeyDown(e, () => void startNew(), setFirst)} data-testid="local-chat-first" />
            <div className="chat-composer-bar">
              <ModelChoice value={firstModel} onChange={setFirstModel} session={session} systems />
              <AgentPicker feature={drive || machine ? "machine" : "local"} project={primary} sessionId={session?.id ?? null} value={firstAgent} onChange={setFirstAgent} disabled={busy} />
              <AnswerFormatSwitch value={firstFormat} onChange={setFirstFormat} />
              {session ? (
                <span className="chip" title="This chat continues that agent session (it keeps what was discussed there)" data-testid="local-chat-session-chosen">
                  ↪ {sessionLabel(session)} <button className="chip-btn" onClick={() => setSession(null)} title="Start a new session instead" data-testid="local-chat-session-clear">×</button>
                </span>
              ) : machine ? null : (
                <button className="btn small" onClick={() => setPicking(true)} title="Continue an existing agent session (of this app, or a provider's, e.g. a terminal conversation) instead of starting a new one" data-testid="local-chat-session">Continue a session…</button>
              )}
              <span className="spacer" />
              <button className="btn primary" disabled={busy || !firstPics.canSend(first)} onClick={() => void startNew()} data-testid="local-chat-send">{busy ? "Starting…" : "Send"}</button>
            </div>
          </div>
        </div>
      )}
      {open && doc && (
        <ChatView
          key={doc.document_id}
          doc={doc}
          folderName={name}
          local={drive ? undefined : target.path}
          machine={drive ? name : undefined}
          threads={threads}
          sessions={sessions}
          liveJob={live}
          workspaceId={open.workspace_id}
          pendingSessionId={session?.id ?? null}
          onStart={async (q, mc, items, fmt, agent) => {
            const r = await post<{ job_id: string }>(`/documents/${doc.document_id}/threads`, { ...wholeDocument(), version_sha256: doc.sha256, question: withQuote(quote, q), model_choice: mc ?? undefined, ...inputsBody(items), session_id: session?.id, answer_format: fmt, agent_config: agent },
              { idempotencyKey: newIdempotencyKey(), workspace: ws });
            setSession(null);
            setQuote(null);
            await after(r.job_id);
          }}
          onSend={async (tid, text, mc, items, agent) => {
            const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text: withQuote(quote, text), model_choice: mc ?? undefined, ...inputsBody(items), session_id: session?.id, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
            setSession(null);
            setQuote(null);
            await after(r.job_id);
          }}
          onAction={async () => undefined}
          onRetry={async (tid, mid, sid) => {
            const r = await post<{ job_id: string }>(`/threads/${tid}/retry`, { message_id: mid, session_id: sid ?? undefined }, { workspace: ws });
            await after(r.job_id);
          }}
          onCancel={async (j) => { await post(`/jobs/${j}/cancel`, undefined, { workspace: ws }); }}
          onPermission={async (j, rid, decision) => { await post(`/jobs/${j}/permission-decisions`, { request_id: rid, decision }, { workspace: ws }); }}
          onReviewChanges={() => undefined}
          onArchived={() => {
            setOpenPath(null);
            void loadList();
          }}
          onWatchJob={(j) => setJobId(j)}
          sideLive={sideLive}
          onSideAsk={async (mainId, messageId, quote, question, items, answerFormat, agent) => {
            const r = await post<{ job_id: string; thread_id: string }>(`/documents/${doc.document_id}/threads`, { ...wholeDocument(), version_sha256: doc.sha256, quote, question,
              side_of: mainId, side_message_id: messageId ?? undefined, ...inputsBody(items), answer_format: answerFormat, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
            await loadThreads(doc, ws);
            setSideJobId(r.job_id);
            return r.thread_id;
          }}
          onSideReply={async (tid, text, sc, items, agent) => {
            const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text, session_id: sc ?? undefined, ...inputsBody(items), agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
            await loadThreads(doc, ws);
            setSideJobId(r.job_id);
          }}
          onWatchSideJob={(j) => setSideJobId(j)}
        />
      )}
      {picking && (
        <SessionPicker workspace={open?.workspace_id ?? primary} title="Continue an agent session" defaultSessionId={session?.id ?? mainThread?.last_session_id ?? null} sessions={sessions} defaultProvider={null} feature={drive || machine ? "machine" : "local"}
          hint={`Pick the session to continue: ${open ? "the next message of this chat" : "this chat"} goes to it, so the agent keeps what was discussed there — and works on ${name}.`}
          onChanged={async () => { await onSessionsChanged?.(); }} onPick={(s) => { setSession(s); setErr(null); }} onClose={() => setPicking(false)} />
      )}
    </div>
  );
}
