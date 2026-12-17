import { useEffect, useState } from "react";
import { AgentSession, ApiError, Capabilities, Preview, get, post } from "../api";
import { AgentPicker, AgentReceipt, loadAgentPreferences, resolveAction, useGeneration, type AgentConfig, type AgentPreferences } from "./AgentPreferences";
import DiffView from "./DiffView";
import MarkdownView from "./MarkdownView";
import { useJobStream } from "./DiscussionPanel";

type PreviewRun = Preview & { agent_config?: AgentConfig | null };

export default function PreviewDialog({
  docId,
  docPath,
  baseSha,
  sessions,
  defaultSessionId,
  providers,
  onApplied,
  onClose,
}: {
  docId: string;
  docPath: string;
  baseSha: string;
  sessions: AgentSession[];
  defaultSessionId: string | null;
  providers: Record<string, Capabilities>;
  onApplied: (sha: string) => void;
  onClose: () => void;
}) {
  const [instruction, setInstruction] = useState("");
  const [sessionChoice, setSessionChoice] = useState<string>(defaultSessionId ?? "__default__");
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({});
  // with no session chosen: the session whose agent and model the preview keeps (previews.document_session), so the
  // picker resolves as the run will; undefined while loading. Read again whenever preferences change (saved in the
  // picker or anywhere): the last answer stays meanwhile, so an open picker is not closed
  const gen = useGeneration();
  const [implicitSession, setImplicitSession] = useState<string | null | undefined>(undefined);
  useEffect(() => { setImplicitSession(undefined); }, [docId]);
  useEffect(() => {
    let live = true;
    get<{ session_id: string | null }>(`/documents/${docId}/previews/agent`).then((a) => { if (live) setImplicitSession(a.session_id); },
      () => { if (live) setImplicitSession(null); });
    return () => { live = false; };
  }, [docId, gen]);
  const pickerSession = sessionChoice === "__default__" ? implicitSession : sessionChoice;
  // what the preview will run (the preferences with that session's agent, the choice over them), and the app's
  // default agent for a configuration that names none
  const [prefs, setPrefs] = useState<AgentPreferences | null>(null);
  const [defaultProvider, setDefaultProvider] = useState<string | null>(null);
  useEffect(() => {
    if (pickerSession === undefined) return;
    let live = true;
    loadAgentPreferences("preview", undefined, pickerSession).then((p) => { if (live) setPrefs(p); }, () => { if (live) setPrefs(null); });
    get<{ effective_provider: string | null }>("/agent-defaults").then((d) => { if (live) setDefaultProvider(d.effective_provider); },
      () => { if (live) setDefaultProvider(null); });
    return () => { live = false; };
  }, [pickerSession, gen]);
  const [preview, setPreview] = useState<PreviewRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const job = useJobStream(preview?.job_id ?? null, () => void refresh());

  const refresh = async () => {
    if (!preview) return;
    try {
      const p = await get<PreviewRun>(`/previews/${preview.preview_id}`);
      setPreview((cur) => ({ ...p, agent_config: p.agent_config ?? cur?.agent_config }));
    } catch (e) {
      setError((e as ApiError).message);
    }
  };

  useEffect(() => {
    if (!preview || preview.status !== "pending") return;
    const t = window.setInterval(() => void refresh(), 1500);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview?.preview_id, preview?.status]);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ preview_id: string; job_id: string; base_sha256: string; agent_config?: AgentConfig | null }>(`/documents/${docId}/previews`, {
        instruction: instruction.trim(),
        base_sha256: baseSha,
        session_id: sessionChoice === "__default__" ? null : sessionChoice,
        agent_config: agentCfg,
      });
      setPreview({ preview_id: r.preview_id, document_id: docId, job_id: r.job_id, status: "pending", base_sha256: r.base_sha256, proposed_sha256: null, job_status: "queued", job_error: null, agent_config: r.agent_config ?? null });
    } catch (e) {
      const ae = e as ApiError;
      setError(ae.code === "PREVIEW_UNAVAILABLE" ? `Preview unavailable: ${ae.message}. Use the direct-edit flow (ask the agent explicitly in a discussion) or the terminal instead.` : ae.message);
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!preview) return;
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ sha256: string }>(`/previews/${preview.preview_id}/apply`, { base_sha256: preview.base_sha256 });
      onApplied(r.sha256);
      onClose();
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "DOCUMENT_VERSION_CONFLICT") {
        setError("The file was modified (e.g. in the terminal) after the preview was generated. The preview was not applied and the newer change is preserved. Refresh the document and generate a new preview.");
        void refresh();
      } else setError(ae.message);
    } finally {
      setBusy(false);
    }
  };

  const effective = prefs ? resolveAction(prefs, "preview", agentCfg).value : null;
  // a team's run is checked member by member when it starts (each one's own agent): no single agent to warn about
  const providerOf = !effective || effective.system_id ? undefined
    : effective.provider || defaultProvider || (pickerSession ? sessions.find((s) => s.id === pickerSession)?.provider : undefined);
  const caps = providerOf ? providers[providerOf] : undefined;
  const noPreview = caps ? (caps.mode === "server" ? `${providerOf} runs as a server in the workspace folder and cannot work in the isolated copy (use its CLI mode).`
    : caps.preview_isolation !== "copy" ? "The selected provider does not support isolated previews." : null) : null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} data-testid="preview-dialog">
        <div className="modal-head">
          <span>Preview a change (review the diff before applying)</span>
          <button className="icon-btn" onClick={onClose}>×</button>
        </div>
        <div className="muted small">
          The agent edits <code>{docPath}</code> in an isolated temporary copy of the workspace; your worktree is untouched until you click Apply, which verifies the file was not changed externally. Apply never commits or pushes.
          {noPreview && <span className="warn" data-testid="preview-provider-warning"> {noPreview}</span>}
        </div>
        {!preview && (
          <>
            <textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={4} placeholder="Describe the change to make…" data-testid="preview-instruction" />
            <div className="row">
              <select value={sessionChoice} onChange={(e) => setSessionChoice(e.target.value)}>
                <option value="__default__">Default provider (new isolated session)</option>
                {sessions.filter((s) => s.origin !== "preview" && s.origin !== "priority" && s.origin !== "render").map((s) => (
                  <option key={s.id} value={s.id}>Provider of {s.provider}</option>
                ))}
              </select>
              {pickerSession === undefined ? <span className="muted small">Loading the agent…</span>
                : <AgentPicker feature="preview" sessionId={pickerSession} value={agentCfg} onChange={setAgentCfg} disabled={busy} />}
              <button className="btn primary" disabled={busy || !instruction.trim() || pickerSession === undefined} onClick={() => void start()} data-testid="preview-start">Generate preview</button>
            </div>
          </>
        )}
        {preview && (
          <div className="preview-body">
            <div className="row">
              <span className={`chip status ${preview.status}`}>{previewStatusLabel(preview.status)}</span>
              {job && job.status !== "completed" && <span className="muted small">{job.status}</span>}
              {preview.stale && <span className="chip warn">file changed after preview</span>}
              <AgentReceipt config={preview.agent_config} />
            </div>
            {job && job.activity.length > 0 && preview.status === "pending" && (
              <ul className="activity">{job.activity.slice(-5).map((a, i) => <li key={i}>{a}</li>)}</ul>
            )}
            {job?.error && <div className="error-text">{job.error.code}: {job.error.message}</div>}
            {preview.status === "ready" && (preview.identical ? <div className="muted">The agent did not modify this file.</div> : <DiffView unified={preview.unified ?? ""} />)}
            {job?.text && <MarkdownView text={job.text} className="small" />}
            <div className="row">
              {preview.status === "ready" && !preview.identical && !preview.stale && (
                <button className="btn primary" disabled={busy} onClick={() => void apply()} data-testid="preview-apply">Apply to file</button>
              )}
              <button className="btn" onClick={onClose}>{preview.status === "ready" ? "Discard" : "Close"}</button>
            </div>
          </div>
        )}
        {error && <div className="error-text" role="alert">{error}</div>}
      </div>
    </div>
  );
}

function previewStatusLabel(s: string) {
  return { pending: "generating…", ready: "preview ready", applied: "applied", failed: "failed", stale: "stale" }[s] ?? s;
}
