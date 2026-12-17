import { useEffect, useState } from "react";
import { AgentSession, ApiError, ModelList, get, put, variantsFor } from "../api";
import { forgetAgentPreferences } from "./AgentPreferences";

/** Another product's own model list and saved choice (default off: an agent session's provider models). Only listed
 * ids can be chosen (no typed id); a saved id the list lacks is shown as such; `defaultLabel` names the empty choice. */
export interface ModelPickerSource {
  models: ModelList;
  model: string;
  variant?: string;
  save: (model: string, variant: string) => void | Promise<void>;
  /** test id and accessible label of the model menu */
  test?: string;
  label?: string;
  defaultLabel?: string;
  missing?: string;
}
type Props = { compact?: boolean } & ({ session: AgentSession; onChanged: (s: AgentSession) => void; source?: undefined } | { source: ModelPickerSource; session?: undefined; onChanged?: undefined });

/** Choose the model (and reasoning variant) used for future app-driven turns of one agent session. */
export default function ModelPicker({ session, onChanged, compact = false, source }: Props) {
  const [fetched, setList] = useState<ModelList | null>(null);
  const list = source ? source.models : fetched;
  const [model, setModel] = useState<string>((source ? source.model : session?.model) ?? "");
  const [variant, setVariant] = useState<string>((source ? source.variant : session?.variant) ?? "");
  const [custom, setCustom] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!session) return;
    get<ModelList>(`/providers/${session.provider}/models`).then(setList).catch((e) => setError((e as ApiError).message));
  }, [session?.provider]);
  const cur = source ? [source.model, source.variant] : [session?.model, session?.variant];
  useEffect(() => {
    setModel(cur[0] ?? "");
    setVariant(cur[1] ?? "");
  }, [session?.id, cur[0], cur[1]]);

  const save = async (m: string, v: string) => {
    setBusy(true);
    setError(null);
    try {
      if (source) await source.save(m, v);
      else {
        const s = await put<AgentSession>(`/agent-sessions/${session?.id}/model`, { model: m || null, variant: v || null });
        forgetAgentPreferences(); // the session's own model is part of what its agent pickers show
        onChanged?.(s);
      }
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  const known = list?.models ?? [];
  const inList = !model || known.some((m) => m.id === model);
  const efforts = list ? variantsFor(list, model) : [];
  return (
    <div className={`model-picker ${compact ? "compact" : ""}`} data-testid="model-picker">
      <label className="small">
        Model{" "}
        {source ? (
          <select value={model} disabled={busy} aria-label={source.label} data-testid={source.test ?? "model-select"}
            onChange={(e) => { setModel(e.target.value); void save(e.target.value, list && variant && !variantsFor(list, e.target.value).includes(variant) ? "" : variant); }}>
            <option value="">{source.defaultLabel ?? "none"}</option>
            {!inList && <option value={model}>{source.missing ?? `${model} (not in the list)`}</option>}
            {known.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select>
        ) : !custom && inList ? (
          <select
            value={model}
            disabled={busy}
            onChange={(e) => {
              if (e.target.value === "__custom__") {
                setCustom(true);
                return;
              }
              // a level the new model lacks is dropped (else its turns fail with "Variant unavailable")
              const v = list && variant && !variantsFor(list, e.target.value).includes(variant) ? "" : variant;
              setModel(e.target.value);
              setVariant(v);
              void save(e.target.value, v);
            }}
            data-testid="model-select"
          >
            <option value="">{list?.default_model ? `Provider default (${list.default_model})` : "Provider default"}</option>
            {known.map((m) => (
              <option key={m.id} value={m.id}>{m.label}{m.default && m.label === m.id ? " (configured default)" : ""}</option>
            ))}
            <option value="__custom__">Other… (type an id)</option>
          </select>
        ) : (
          <span className="stepper">
            <input value={model} disabled={busy} placeholder={session?.provider === "codex" ? "e.g. gpt-5" : session?.provider === "antigravity" ? "e.g. gemini-3.8-flash-medium" : "e.g. provider/model"} onChange={(e) => setModel(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void save(model.trim(), variant); }} data-testid="model-input" />
            <button className="btn small" disabled={busy} onClick={() => void save(model.trim(), variant)}>Use</button>
            <button className="btn small" disabled={busy} onClick={() => { setCustom(false); setModel(""); void save("", variant); }} title="Back to the provider default">Default</button>
          </span>
        )}
      </label>
      {list && efforts.length > 0 && (
        <label className="small">
          Effort{" "}
          <select value={variant} disabled={busy} onChange={(e) => { setVariant(e.target.value); void save(model, e.target.value); }} data-testid="variant-select">
            <option value="">{list.default_variant ? `default (${list.default_variant})` : "default"}</option>
            {[...efforts, ...(variant && !efforts.includes(variant) ? [variant] : [])].map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>
        </label>
      )}
      {list && list.note && !compact && <div className="muted small">{list.note}</div>}
      {error && <div className="error-text small">{error}</div>}
    </div>
  );
}
