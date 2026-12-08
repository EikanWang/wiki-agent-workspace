import { useEffect, useState } from "react";
import { AgentSession, ApiError, ProviderSession, SessionList, get, post, put } from "../api";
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
  title = "Document session",
  hint = "New discussions default to the session selected here; existing discussions and their history are unchanged.",
}: {
  docId?: string;
  defaultSessionId: string | null;
  sessions: AgentSession[];
  defaultProvider: string | null;
  onChanged: () => Promise<void>;
  onClose: () => void;
  onPick?: (s: AgentSession) => void;
  title?: string;
  hint?: string;
}) {
  const [list, setList] = useState<SessionList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [manualId, setManualId] = useState("");
  const [manualProvider, setManualProvider] = useState(defaultProvider ?? "opencode");

  const load = async () => {
    try {
      setList(await get<SessionList>("/agent-sessions"));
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
      await put(`/documents/${docId}/default-session`, { session_id: sid });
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
      const s = await post<AgentSession>("/agent-sessions", { provider, display_name: `Wiki session ${new Date().toLocaleString()}`, inherit_from: defaultSessionId ?? undefined });
      if (onPick) return await choose(s);
      await put(`/documents/${docId}/default-session`, { session_id: s.id });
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
      const s = await post<AgentSession>("/agent-sessions", { provider, native_id: nativeId, display_name: title ?? undefined });
      if (onPick) return await choose(s);
      await put(`/documents/${docId}/default-session`, { session_id: s.id });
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
            {(providers.length ? providers : ["opencode", "codex"]).map((p) => {
              const cap = list?.capabilities[p];
              return (
                <button key={p} className="btn" disabled={busy || (cap ? !cap.available : false)} onClick={() => void createNew(p)} title={cap?.error ?? cap?.version ?? ""} data-testid={`new-session-${p}`}>
                  + {p}{cap && !cap.available ? " (unavailable)" : ""}
                </button>
              );
            })}
          </div>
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
            <select value={manualProvider} onChange={(e) => setManualProvider(e.target.value)}>
              <option value="opencode">opencode</option>
              <option value="codex">codex</option>
              <option value="antigravity">antigravity</option>
            </select>
            <input value={manualId} onChange={(e) => setManualId(e.target.value)} placeholder="Enter a provider session id" />
            <button className="btn" disabled={busy || !manualId.trim()} onClick={() => void link(manualProvider, manualId.trim())}>Link</button>
          </div>
        </section>
        {error && <div className="error-text" role="alert">{error}</div>}
      </div>
    </div>
  );
}
