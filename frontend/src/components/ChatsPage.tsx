import ModelChoice, { ModelChoiceValue } from "./ModelChoice";
import { AgentPicker, type AgentConfig } from "./AgentPreferences";
import { useCallback, useEffect, useState } from "react";
import { AgentSession, ApiError, OpenDocument, Thread, WorkspaceInfo, getIn, newIdempotencyKey, patch, post } from "../api";
import { wholeDocument } from "../textmodel";
import ChatView from "./ChatView";
import { useJobStream } from "./DiscussionPanel";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { usePersistentState } from "../persist";
import { PASTE_HINT, PictureStrip, picturesOnly, usePictures } from "./Pictures";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { useConversationFormat } from "../answerFormat";

interface ChatItem { path: string; title: string; messages: number; updated_at: string | null; about?: { path: string; kind: string } | null; scope?: "wiki" | "control_center"; starred?: boolean }
/** path null: a new chat (nothing sent yet); about: a sub-folder or file of the project the new chat is about */
export interface ChatTarget { ws: string; path: string | null; about?: string | null }

/**
 * The Chats page: talk with a project (a folder of this window) directly — pick the project and type; the first
 * message starts a chat. Left: every project's chats; right: the conversation, with Distill / Update.
 */
export default function ChatsPage({ workspaces, target, onTarget, sessions, onReviewChanges, onNotify }: {
  workspaces: WorkspaceInfo[];
  target: ChatTarget | null;
  onTarget: (t: ChatTarget) => void;
  sessions: AgentSession[];
  onReviewChanges: (ws: string) => void;
  onNotify: (m: string) => void;
}) {
  const projects = workspaces.filter((w) => w.available);
  const ws = target && projects.some((w) => w.id === target.ws) ? target.ws : projects[0]?.id ?? null;
  const [lists, setLists] = useState<Record<string, ChatItem[]>>({});
  const [doc, setDoc] = useState<OpenDocument | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [sideJobId, setSideJobId] = useState<string | null>(null); // a side question's turn, streamed next to the chat's
  const [first, setFirst] = usePersistentState(`chat.new.${ws ?? ""}`, "");
  const firstPics = usePictures();
  const [busy, setBusy] = useState(false);
  const [firstModel, setFirstModel] = useState<ModelChoiceValue | null>(null);
  const [firstAgent, setFirstAgent] = useState<AgentConfig>({}); // the new chat's agent action (agent picker)
  const [err, setErr] = useState<string | null>(null);
  const [scope, setScope] = useState<"wiki" | "control_center">("wiki");
  const [sources, setSources] = useState<string[]>(["reviews", "insights", "agents"]);
  useEffect(() => {
    if (!target?.path) {
      setScope("wiki");
      setSources(["reviews", "insights", "agents"]);
    }
  }, [ws, target?.path, target?.about]);

  const loadList = useCallback(async (id: string) => {
    try {
      const r = await getIn<{ chats: ChatItem[] }>(id, "/chats");
      setLists((l) => ({ ...l, [id]: r.chats }));
    } catch {
      /* the folder may be gone */
    }
  }, []);
  useEffect(() => {
    for (const w of projects) void loadList(w.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projects.map((w) => w.id).join(",")]);

  const [docVersion, setDocVersion] = useState(0);
  const loadThreads = useCallback(async (d: OpenDocument, id: string) => {
    const r = await getIn<{ threads: Thread[] }>(id, `/documents/${d.document_id}/threads`);
    setThreads(r.threads);
  }, []);
  useEffect(() => {
    setDoc(null);
    setThreads([]);
    setErr(null);
    if (!ws || !target?.path) return;
    let alive = true;
    void docVersion; // (a rename reloads the chat)
    getIn<OpenDocument>(ws, `/documents/open?path=${encodeURIComponent(target.path)}`)
      .then(async (d) => {
        if (!alive) return;
        setDoc(d);
        await loadThreads(d, ws);
      })
      .catch((e) => alive && setErr((e as ApiError).message));
    return () => { alive = false; };
  }, [ws, target?.path, loadThreads, docVersion]);

  const live = useJobStream(jobId, () => {
    if (doc && ws) {
      void loadThreads(doc, ws);
      void loadList(ws);
    }
  });
  const sideLive = useJobStream(sideJobId, () => {
    if (doc && ws) void loadThreads(doc, ws);
  });

  const [firstFormat, setFirstFormat] = useConversationFormat(null);
  const startNew = async () => {
    const mc = firstModel;
    const q = first.trim() || (firstPics.pictures.length ? picturesOnly(firstPics.pictures.length) : "");
    if (!q || !ws) return;
    setBusy(true);
    setErr(null);
    try {
      const title = q.replace(/\s+/g, " ").slice(0, 60) + (q.length > 60 ? "…" : "");
      const c = await post<{ path: string }>("/chats", { title, scope, about: target?.about || undefined,
        ...(scope === "control_center" ? { sources } : {}) }, { workspace: ws });
      const d = await getIn<OpenDocument>(ws, `/documents/open?path=${encodeURIComponent(c.path)}`);
      const r = await post<{ job_id: string }>(`/documents/${d.document_id}/threads`, { ...wholeDocument(), version_sha256: d.sha256, question: q, model_choice: mc ?? undefined, images: firstPics.urls, answer_format: firstFormat,
        agent_config: Object.keys(firstAgent).length ? firstAgent : undefined },
        { idempotencyKey: newIdempotencyKey(), workspace: ws });
      setFirst("");
      firstPics.clear();
      setFirstAgent({});
      if (!mc?.agent_system) setFirstModel(null);
      onTarget({ ws, path: c.path });
      setJobId(r.job_id);
      void loadList(ws);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const after = async (jid: string) => {
    if (doc && ws) await loadThreads(doc, ws);
    setJobId(jid);
  };
  const project = projects.find((w) => w.id === ws);

  return (
    <div className="chats-page" data-testid="chats-page">
      <div className="chats-bar" data-testid="chats-bar">
        <label className="small">Project{" "}
          <select value={ws ?? ""} onChange={(e) => onTarget({ ws: e.target.value, path: null })} data-testid="chat-project" title={project?.root}>
            {projects.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        </label>
        {!target?.path && (
          <div className="mode-switch" role="group" aria-label="Chat scope" data-testid="chat-scope-choice">
            <button type="button" className={scope === "wiki" ? "active" : ""} aria-pressed={scope === "wiki"} onClick={() => setScope("wiki")} data-testid="chat-scope-wiki">Wiki</button>
            <button type="button" className={scope === "control_center" ? "active" : ""} aria-pressed={scope === "control_center"} disabled={!!target?.about}
              onClick={() => setScope("control_center")} data-testid="chat-scope-control">Control Center</button>
          </div>
        )}
        <label className="small">Chat{" "}
          <select value={target?.path ?? ""} onChange={(e) => ws && onTarget({ ws, path: e.target.value || null })} data-testid="chat-history">
            <option value="">＋ New chat</option>
            {(() => {
              const all = ws ? lists[ws] ?? [] : [];
              const opt = (c: ChatItem) => <option key={c.path} value={c.path}>{c.scope === "control_center" ? "[Control Center] " : ""}{c.about ? `[${c.about.path}] ` : ""}{c.title} ({c.messages})</option>;
              const starred = all.filter((c) => c.starred);
              return starred.length ? <>
                <optgroup label="★ Starred">{starred.map(opt)}</optgroup>
                <optgroup label="Other chats">{all.filter((c) => !c.starred).map(opt)}</optgroup>
              </> : all.map(opt);
            })()}
          </select>
        </label>
        {target?.path && <button className="btn small" onClick={() => ws && onTarget({ ws, path: null })} data-testid="chats-new">＋ New chat</button>}
        <span className="muted small chats-root">{project?.root}</span>
      </div>
      <main className="chats-main">
        {err && <div className="banner warn small" role="alert">{err}</div>}
        {ws && !target?.path && (
          <div className="chat-new" data-testid="chat-new-page">
            <h2>{scope === "control_center" ? "Control Center" : <>Chat with {project?.name ?? "a project"}{target?.about ? <> · <span className="mono" data-testid="chat-about">{target.about}</span></> : null}</>}</h2>
            {scope === "control_center" && <fieldset className="chat-sources small" data-testid="chat-sources">
              <legend>Sources</legend>
              {[["reviews", "Reviews"], ["insights", "Insights"], ["agents", "Agent jobs"]].map(([id, label]) => (
                <label key={id}><input type="checkbox" checked={sources.includes(id)} data-testid={`chat-source-${id}`}
                  onChange={(e) => setSources((current) => e.target.checked ? [...current, id] : current.filter((source) => source !== id))} />{label}</label>
              ))}
              <span className="muted">Read-only</span>
            </fieldset>}
            {target?.about && <div className="row"><span className="chip">about {target.about}</span><button className="link-btn small" onClick={() => ws && onTarget({ ws, path: null })} data-testid="chat-about-clear">chat about the whole project instead</button></div>}
            {scope === "wiki" && <div className="muted small">
              An open conversation with the agent about {target?.about ? <><b>{target.about}</b> (and the project around it)</> : "the whole project"} — it searches and reads the files to answer and cites them.
              When the conversation is worth keeping, distill it into a page or fold it back into the pages it came from.
            </div>}
            <div className="chat-composer">
              <PictureStrip pics={firstPics} />
              <textarea autoFocus rows={4} value={first} onChange={(e) => setFirst(e.target.value)} placeholder={scope === "control_center" ? "What needs attention?" : `Ask anything about ${project?.name ?? "the project"} (${COMPOSER_HINT}; ${PASTE_HINT})`}
                {...firstPics.handlers} onKeyDown={(e) => composerKeyDown(e, () => void startNew(), setFirst)} data-testid="chat-first" />
              <div className="chat-composer-bar">
                <ModelChoice value={firstModel} onChange={setFirstModel} systems projects={scope === "wiki"} />
                <AgentPicker feature="chat" project={ws ?? undefined} value={firstAgent} onChange={setFirstAgent} disabled={busy} />
                <AnswerFormatSwitch value={firstFormat} onChange={setFirstFormat} />
                <span className="spacer" />
                <button className="btn primary" disabled={busy || (!first.trim() && !firstPics.pictures.length) || (scope === "control_center" && !sources.length)} onClick={() => void startNew()} data-testid="chat-first-send">{busy ? "Starting…" : "Send"}</button>
              </div>
            </div>
          </div>
        )}
        {ws && target?.path && doc && (
          <ChatView
            doc={doc}
            folderName={project?.name ?? ""}
            threads={threads}
            sessions={sessions}
            liveJob={live}
            onStart={async (q, mc, images, fmt, agent) => {
              const r = await post<{ job_id: string }>(`/documents/${doc.document_id}/threads`, { ...wholeDocument(), version_sha256: doc.sha256, question: q, model_choice: mc ?? undefined, images, answer_format: fmt, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
              await after(r.job_id);
            }}
            onSend={async (tid, text, mc, images, agent) => {
              const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text, model_choice: mc ?? undefined, images, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
              await after(r.job_id);
            }}
            onAction={async (tid, action, tgt, note, tws) => {
              const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text: note, chat_action: action, target_path: tgt ?? undefined, target_workspace: tws ?? undefined }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
              await after(r.job_id);
            }}
            onRetry={async (tid, mid, sid) => {
              const r = await post<{ job_id: string }>(`/threads/${tid}/retry`, { message_id: mid, session_id: sid ?? undefined }, { workspace: ws });
              await after(r.job_id);
            }}
            onCancel={async (j) => { await post(`/jobs/${j}/cancel`, undefined, { workspace: ws }); }}
            onPermission={async (j, rid, decision) => { await post(`/jobs/${j}/permission-decisions`, { request_id: rid, decision }, { workspace: ws }); }}
            onReviewChanges={(w) => onReviewChanges(w ?? ws)}
            onArchived={() => {
              onNotify("Chat archived.");
              onTarget({ ws, path: null });
              void loadList(ws);
            }}
            onWatchJob={(j) => setJobId(j)}
            starred={!!(lists[ws] ?? []).find((c) => c.path === doc.path)?.starred}
            onUpdate={async (change) => {
              await patch("/chats", { path: doc.path, ...change }, { workspace: ws });
              await loadList(ws);
              if (change.title !== undefined) setDocVersion((v) => v + 1);
            }}
            sideLive={sideLive}
            onSideAsk={async (mainId, messageId, quote, question, images, answerFormat, agent) => {
              const r = await post<{ job_id: string; thread_id: string }>(`/documents/${doc.document_id}/threads`, { ...wholeDocument(), version_sha256: doc.sha256, quote, question,
                side_of: mainId, side_message_id: messageId ?? undefined, images, answer_format: answerFormat, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
              await loadThreads(doc, ws);
              setSideJobId(r.job_id);
              return r.thread_id;
            }}
            onSideReply={async (tid, text, sc, images, agent) => {
              const r = await post<{ job_id: string }>(`/threads/${tid}/messages`, { text, session_id: sc ?? undefined, images, agent_config: agent }, { idempotencyKey: newIdempotencyKey(), workspace: ws });
              await loadThreads(doc, ws);
              setSideJobId(r.job_id);
            }}
            onWatchSideJob={(j) => setSideJobId(j)}
            workspaceId={ws}
            wikis={projects}
          />
        )}
      </main>
    </div>
  );
}
