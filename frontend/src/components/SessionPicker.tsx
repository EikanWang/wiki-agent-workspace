import { useEffect, useState } from "react";
import { AgentSession, ApiError, ProviderSession, SessionList, api } from "../api";
import { SessionChip, statusLabel } from "./DiscussionPanel";
import ModelPicker from "./ModelPicker";

/**
 * Choose an agent session: a document's default session (`docId`), or — with `onPick` — a session for the caller to
 * use (an app session, a new one, or a linked provider session such as a terminal conversation).
 */
export default function SessionPicker({
  docId,
  defaultSessionId,
  sessions,
  defaultProvider,
  onChanged,
  onClose,
  onPick,
  feature = "discussion",
  title = "Document session",
  hint = "New discussions default to the session selected here; existing discussions and their history are unchanged.",
  workspace,
}: {
  docId?: string;
  defaultSessionId: string | null;
  sessions: AgentSession[];
  defaultProvider: string | null;
  onChanged: () => Promise<void>;
  onClose: () => void;
  onPick?: (s: AgentSession) => void;
  /** the agent task (agent preferences feature) a new session is for: it starts on that task's preferred model */
  feature?: string;
  title?: string;
  hint?: string;
  /** the wiki folder the sessions are for (the chat's or document's, when not the window's active one) */
  workspace?: string;
}) {
  const scope = workspace ? { workspace } : {};
  const [list, setList] = useState<SessionList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [manualId, setManualId] = useState("");
  const [manualProvider, setManualProvider] = useState(defaultProvider ?? "");

  const load = async () => {
    try {
      setList(await api<SessionList>("GET", "/agent-sessions", undefined, scope));
    } catch (e) {
      setError((e as ApiError).message);
    }
  };
  useEffect(() => {
    void load();
  }, []);

  // the chosen session: handed to onPick, else made the document's default
  const choose = async (s: AgentSession) => {
    if (onPick) {
      await onChanged();
      onPick(s);
      onClose();
      return;
    }
    await setDefault(s.id);
  };

  const setDefault = async (sid: string | null) => {
    setBusy(true);
    setError(null);
    try {
      await api("PUT", `/documents/${docId}/default-session`, { session_id: sid }, scope);
      await onChanged();
      onClose();
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  const createNew = async (provider: string) => {
    setBusy(true);
    setError(null);
    try {
      // start on the model of the current session (the backend copies it only when the provider matches)
      const s = await api<AgentSession>("POST", "/agent-sessions", { provider, display_name: `Wiki session ${new Date().toLocaleString()}`, inherit_from: defaultSessionId ?? undefined, feature }, scope);
      if (onPick) return await choose(s);
      await api("PUT", `/documents/${docId}/default-session`, { session_id: s.id }, scope);
      await onChanged();
      onClose();
    } catch (e) {
      const ae = e as ApiError;
      setError(ae.code === "PROVIDER_UNAVAILABLE" ? `${provider} unavailable：${ae.message}` : ae.message);
    } finally {
      setBusy(false);
    }
  };

  const link = async (provider: string, nativeId: string, title?: string | null) => {
    setBusy(true);
    setError(null);
    try {
      const s = await api<AgentSession>("POST", "/agent-sessions", { provider, native_id: nativeId, display_name: title ?? undefined }, scope);
      if (onPick) return await choose(s);
      await api("PUT", `/documents/${docId}/default-session`, { session_id: s.id }, scope);
      await onChanged();
      onClose();
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "SESSION_NOT_FOUND") setError(`${provider} does not report that session id; nothing was linked.`);
      else if (ae.code === "PROVIDER_CANNOT_CONFIRM") setError(ae.message);
      else setError(ae.message);
    } finally {
      setBusy(false);
    }
  };

  const providers = list ? Object.keys(list.capabilities) : [];
  // linking needs the provider to confirm the id: only available providers that list their sessions
  const linkable = providers.filter((p) => list!.capabilities[p].available && list!.capabilities[p].can_list_sessions);
  const linkProvider = linkable.includes(manualProvider) ? manualProvider : linkable[0] ?? "";
  const known = list?.sessions ?? sessions; // (freshly listed: sessions started since the app loaded are in it)
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} data-testid="session-picker">
        <div className="modal-head">
          <span>{title}</span>
          <button className="icon-btn" onClick={onClose}>×</button>
        </div>
        <div className="muted small">{hint}</div>
        <section>
          <div className="label">Current</div>
          <SessionChip session={known.find((s) => s.id === defaultSessionId)} />
          {!onPick && (() => {
            const cur = sessions.find((s) => s.id === defaultSessionId);
            return cur ? <ModelPicker session={cur} onChanged={() => void onChanged()} /> : <div className="muted small">The model can be chosen once a session exists (it is created on the first question).</div>;
          })()}
        </section>
        <section>
          <div className="label">New session</div>
          <div className="row">
            {providers.map((p) => {
              const cap = list!.capabilities[p];
              return (
                <button key={p} className="btn" disabled={busy || !cap.available} onClick={() => void createNew(p)} title={cap.error ?? cap.version ?? ""} data-testid={`new-session-${p}`}>
                  + {p}{!cap.available ? " (unavailable)" : ""}
                </button>
              );
            })}
          </div>
          {!list && !error && <div className="muted small">Checking the agent CLIs…</div>}
          {list && providers.length === 0 && <div className="muted small">No agent CLI is enabled.</div>}
          {list && Object.entries(list.errors).map(([p, e]) => <div key={p} className="warn small">{p}: {e}</div>)}
        </section>
        <section>
          <div className="label">Sessions in this app</div>
          <div className="list">
            {known.filter((s) => s.origin !== "preview" && s.origin !== "priority" && s.origin !== "render").map((s) => (
              <button key={s.id} className={`list-item ${s.id === defaultSessionId ? "selected" : ""}`} disabled={busy} onClick={() => void choose(s)} data-testid="session-pick-app" data-session={s.id}>
                <span>{s.provider} · {s.display_name ?? "session"}{s.model ? <span className="muted small"> · {s.model}{s.variant ? ` (${s.variant})` : ""}</span> : null}</span>
                <span className="muted small">{s.native_id ? `#${s.short_id}` : statusLabel(s.status)}{s.status !== "ready" && s.native_id ? ` · ${statusLabel(s.status)}` : ""}</span>
              </button>
            ))}
            {known.length === 0 && <div className="muted small">No sessions yet.</div>}
          </div>
        </section>
        <section>
          <div className="label">Link an existing provider session (e.g. the terminal conversation that created this wiki)</div>
          <div className="list tall">
            {list?.provider_sessions.map((ps: ProviderSession) => (
              <button key={ps.provider + ps.native_id} className="list-item" disabled={busy || ps.linked} onClick={() => void link(ps.provider, ps.native_id, ps.title)} title={ps.directory ?? ""}>
                <span>{ps.provider} · {ps.title ?? ps.native_id}</span>
                <span className="muted small">{ps.native_id.slice(-8)} {ps.updated_at ? `· ${ps.updated_at.slice(0, 16)}` : ""} {ps.linked ? "· linked" : ""}</span>
              </button>
            ))}
            {list && list.provider_sessions.length === 0 && <div className="muted small">The provider returned no session list (listing may be unsupported, or you are not logged in).</div>}
          </div>
          <div className="row">
            <select value={linkProvider} onChange={(e) => setManualProvider(e.target.value)} disabled={!linkable.length} data-testid="link-provider">
              {linkable.map((p) => <option key={p} value={p}>{p}</option>)}
              {!linkable.length && <option value="">{list ? "no provider can link sessions" : "loading…"}</option>}
            </select>
            <input value={manualId} onChange={(e) => setManualId(e.target.value)} placeholder="Enter a provider session id" />
            <button className="btn" disabled={busy || !linkProvider || !manualId.trim()} onClick={() => void link(linkProvider, manualId.trim())} data-testid="link-session">Link</button>
          </div>
        </section>
        {error && <div className="error-text" role="alert">{error}</div>}
      </div>
    </div>
  );
}
