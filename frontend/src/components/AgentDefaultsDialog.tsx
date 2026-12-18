import { useEffect, useRef, useState } from "react";
import { ApiError, ModelList, get, post, put, variantsFor } from "../api";
import { forgetModelLists } from "./ModelChoice";
import { forgetAgentPreferences } from "./AgentPreferences";

interface AgentKey { index: number; label: string; script: string; exists: boolean; active: boolean; chosen: boolean; failed: boolean; status: "unknown" | "accepted" | "failed" | null; added: boolean; private: boolean; retry_in_seconds: number | null; error: string | null }
interface AgentKeys { mode: "files" | "scripts" | null; auto_switch: boolean; active: string | null; retry_minutes: number; switch_command: string | null; target: string | null; models: string[]; keys: AgentKey[]; candidates: string[]; checked?: { in_use: string; refused: string[] } }

interface Defaults { provider: string | null; model: string | null; variant: string | null; effective_provider: string | null; configured_provider: string | null }

/** Default agent and model for every new agent session (discussions, chats, PR Development, reviews, previews …).
 * Sessions that exist keep their agent and model. */
export default function AgentDefaultsDialog({ onClose }: { onClose: () => void }) {
  const [d, setD] = useState<Defaults | null>(null);
  const [provs, setProvs] = useState<{ name: string; available: boolean }[]>([]);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [variant, setVariant] = useState("");
  const [list, setList] = useState<ModelList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [keys, setKeys] = useState<AgentKeys | null>(null);
  const [keyFile, setKeyFile] = useState("");
  const paths = keyFile.split("\n").map((p) => p.trim()).filter(Boolean);
  const [keyNote, setKeyNote] = useState<string | null>(null);
  const keyRevision = useRef(0);
  const keyAction = (path: string, body?: unknown) => {
    keyRevision.current++;
    setBusy(true);
    setErr(null);
    setKeyNote(null);
    return post<AgentKeys>(path, body).then((k) => {
      setKeys(k);
      if (path === "/agent-keys/remove") setKeyNote("Removed from the pool. The file and the key in use are unchanged.");
      if (k.checked) setKeyNote(`${k.checked.in_use} works and is in use.${k.checked.refused.length ? ` Refused: ${k.checked.refused.join("; ")}` : ""}`);
      if (path === "/agent-keys/add" || path === "/agent-keys/pool") setKeyFile("");
      if (path === "/agent-keys/pool") {
        const count = k.keys.length - (keys?.keys.length ?? 0);
        setKeyNote(count ? `Added ${count} ${count === 1 ? "file" : "files"} to the pool.` : "These files are already in the pool.");
      }
    }).catch((e) => {
      setErr((e as ApiError).message);
      return get<AgentKeys>("/agent-keys").then(setKeys).catch(() => undefined);
    }).finally(() => setBusy(false));
  };
  useEffect(() => {
    if (busy || !keys?.keys.some((k) => k.failed)) return;
    const revision = keyRevision.current;
    let live = true;
    // The API rounds down to whole seconds. Refresh after expiry or once a minute.
    const delay = Math.min(60, ...keys.keys.filter((k) => k.failed).map((k) => (k.retry_in_seconds ?? 59) + 1));
    let timer: number;
    const refresh = () => {
      if (!live || revision !== keyRevision.current) return;
      get<AgentKeys>("/agent-keys").then((result) => {
        if (live && revision === keyRevision.current) setKeys(result);
      }).catch(() => {
        if (live && revision === keyRevision.current) timer = window.setTimeout(refresh, 30000);
      });
    };
    timer = window.setTimeout(refresh, delay * 1000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [busy, keys]);
  useEffect(() => {
    let live = true;
    const revision = keyRevision.current;
    get<AgentKeys>("/agent-keys").then((result) => {
      if (live && revision === keyRevision.current) setKeys(result);
    }).catch(() => undefined);
    get<Defaults>("/agent-defaults").then((r) => { setD(r); setProvider(r.provider ?? ""); setModel(r.model ?? ""); setVariant(r.variant ?? ""); })
      .catch((e) => setErr((e as ApiError).message));
    get<{ providers: Record<string, { available: boolean }> }>("/bootstrap")
      .then((b) => setProvs(Object.entries(b.providers ?? {}).map(([name, c]) => ({ name, available: c.available })))).catch(() => undefined);
    return () => { live = false; };
  }, []);
  useEffect(() => {
    setList(null);
    if (!provider) return;
    let alive = true;
    get<ModelList>(`/providers/${provider}/models`).then((l) => { if (alive) setList(l); }).catch(() => undefined);
    return () => { alive = false; };
  }, [provider]);
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await put("/agent-defaults", { provider: provider || null, model: provider ? model || null : null, variant: provider ? variant || null : null });
      forgetModelLists();
      forgetAgentPreferences();
      onClose();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const ids = list?.models ?? [];
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Default agent and model" data-testid="agent-defaults-dialog">
        <div className="modal-head"><span>Default agent and model</span><button className="icon-btn" onClick={onClose}>×</button></div>
        <div className="muted small">Used for every <b>new</b> agent session: wiki discussions and chats, Local files and PR Development chats,
          reviews, previews, commit messages … Sessions that already exist keep the agent and model they use; you can still choose another
          per question or per session.</div>
        <label className="dev-field"><span className="label">Agent</span>
          <select value={provider} onChange={(e) => { setProvider(e.target.value); setModel(""); setVariant(""); }} data-testid="agent-defaults-provider">
            <option value="">From the configuration{d?.configured_provider ? ` (${d.configured_provider})` : " (none)"}</option>
            {provs.map((p) => <option key={p.name} value={p.name} disabled={!p.available}>{p.name}{p.available ? "" : " (not available)"}</option>)}
          </select>
        </label>
        {provider && (
          <>
            <label className="dev-field"><span className="label">Model</span>
              <input className="mono" list="agent-defaults-models" value={model} onChange={(e) => {
                const m = e.target.value.trim();
                // a level chosen for another model: kept only when the new model offers it
                if (m !== model && variant && !(list && variantsFor(list, m).includes(variant))) setVariant("");
                setModel(m);
              }}
                placeholder={list?.default_model && !model ? `the agent's own default (${list.default_model})` : "the agent's own default"} data-testid="agent-defaults-model" />
              <datalist id="agent-defaults-models">{ids.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}</datalist>
            </label>
            {list && variantsFor(list, model).length > 0 && (
              <label className="dev-field"><span className="label">Reasoning level</span>
                <select value={variant} onChange={(e) => setVariant(e.target.value)} data-testid="agent-defaults-variant">
                  <option value="">The agent's own default</option>
                  {[...variantsFor(list, model), ...(variant && !variantsFor(list, model).includes(variant) ? [variant] : [])].map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </label>
            )}
          </>
        )}
        {keys && keys.mode && (
          <div className="dev-field" data-testid="agent-keys">
            <span className="label">API keys (<code>{keys.mode === "files" ? "[agents] key_files" : "[agents] env_script"}</code>)</span>
            <label className="small key-auto"><input type="checkbox" checked={keys.auto_switch} disabled={busy} data-testid="agent-key-auto"
              onChange={(e) => void keyAction("/agent-keys/auto-switch", { on: e.target.checked })} /> Switch automatically when a key fails</label>
            <div className="muted small">{keys.auto_switch ? <>When the provider rejects a key (authorization, quota, billing, throttling), the server switches to the
              next one by itself{keys.mode === "files" ? <> by running <code>{keys.switch_command}</code> with it{keys.target ? <> (it writes <code>{keys.target}</code>)</> : null}; a key it refuses counts as failed</> : null},
              and runs the turn again if the agent had not started working.{keys.models.length ? <> Only for models starting with {keys.models.map((m) => <code key={m}> {m}</code>)}.</> : null}
              {" "}A failed key is eligible again after {keys.retry_minutes} minutes.</> : "A failed turn keeps the current key. You can still switch manually."}
              {keys.mode === "files" ? <> Status shows the last switch result or provider rejection. <b>Find a working key</b> checks the key in use and, when it does not work, tries the
              others in turn until one does.</> : null}</div>
            {keys.active && !keys.keys.some((k) => k.active) && <div className="small" data-testid="agent-key-external">In use: <b>{keys.active}</b></div>}
            {keys.keys.map((k) => (
              <div key={k.index} className="row small" data-testid={`agent-key-${k.index}`}>
                <span className="mono" title={k.script}>{k.label}</span>
                {k.active && <b>in use{k.chosen ? " (chosen)" : ""}</b>}
                {!k.exists && <span className="error-text">file missing</span>}
                {k.exists && !k.failed && keys.mode === "files" && <span className="muted">{k.status === "accepted" ? "switch accepted" : k.status === "failed" ? "last attempt failed" : "status unknown"}</span>}
                {k.failed && <span className="error-text" title={k.error ?? ""}>failed{keys.auto_switch && <> · eligible in {Math.max(1, Math.ceil((k.retry_in_seconds ?? 0) / 60))} min</>}</span>}
                {k.exists && !k.private && <span className="error-text" title={`chmod 600 ${k.script}`}>readable by others</span>}
                {k.added && <span className="muted">added here</span>}
                <span className="spacer" />
                {!k.active && <button className="btn" disabled={busy} onClick={() => void keyAction("/agent-keys/use", { index: k.index })}>Use</button>}
                {keys.mode === "files" && <button className="btn" disabled={busy} onClick={() => void keyAction("/agent-keys/remove", { index: k.index, path: k.script })}
                  title="Take it out of the pool (the file stays)" data-testid={`agent-key-remove-${k.index}`}>Remove</button>}
              </div>
            ))}
            {keys.mode === "files" && (
              <>
                <label className="small" htmlFor="agent-key-file">Key file paths (one per line). <b>Add to pool</b> saves them without switching keys.</label>
                {keys.candidates.length > 0 && <select aria-label="Choose a nearby key file" value="" disabled={busy}
                  onChange={(e) => setKeyFile([...paths, e.target.value].join("\n"))}>
                  <option value="" disabled>Choose a nearby key file…</option>
                  {keys.candidates.map((c) => <option key={c} value={c} disabled={paths.includes(c)}>{c}</option>)}
                </select>}
                <textarea className="mono" rows={3} id="agent-key-file" value={keyFile} disabled={busy} onChange={(e) => setKeyFile(e.target.value)}
                  placeholder="~/.config/bedrock-keys/key2.token" data-testid="agent-key-file" />
                <div className="row small">
                  <button className="btn" disabled={busy || !paths.length} onClick={() => void keyAction("/agent-keys/pool", { paths })}
                    data-testid="agent-key-pool">Add to pool</button>
                  <button className="btn" disabled={busy || paths.length !== 1} onClick={() => void keyAction("/agent-keys/add", { path: paths[0] })}
                    title="Add one file to the key pool and put it in use" data-testid="agent-key-add">Use file</button>
                </div>
              </>
            )}
            {keyNote && <div className="small" data-testid="agent-key-note">{keyNote}</div>}
            <div className="row"><span className="spacer" />
              {keys.mode === "files" && <button className="btn" disabled={busy} onClick={() => void keyAction("/agent-keys/check")}
                title="Check the key in use; when it does not work, try the other keys of the pool in turn until one works" data-testid="agent-key-check">Find a working key</button>}
              <button className="btn" disabled={busy} onClick={() => void keyAction("/agent-keys/reset")} title="Forget failures and your choice: the first key again">Reset</button></div>
          </div>
        )}
        {err && <div className="error-text" role="alert">{err}</div>}
        <div className="row"><span className="spacer" /><button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy} onClick={() => void save()} data-testid="agent-defaults-save">Save</button></div>
      </div>
    </div>
  );
}
