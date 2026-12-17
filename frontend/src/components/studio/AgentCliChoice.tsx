/* The agent CLI, model and reasoning level that answer a New Project / Agent conversation: one of the CLIs this host enables, a model from its list, its default or an ID typed under
   Other…, and one of that model's reasoning levels (or the default). */
import { useEffect, useState } from "react";
import { type ModelList, variantsFor } from "../../api";
import { providerModels } from "../ModelChoice";

export interface CliChoice { provider: string; model: string; variant: string }

export default function AgentCliChoice({ providers, value, onChange, disabled, test }: {
  providers: string[]; value: CliChoice; onChange: (v: CliChoice) => void; disabled: boolean;
  /** data-testid prefix: `<test>-provider`, `<test>-model`, `<test>-model-id`, `<test>-variant` */
  test: string;
}) {
  const { provider, model, variant } = value;
  const [custom, setCustom] = useState(false);
  const [catalog, setCatalog] = useState<ModelList | null>(null);
  const [listFailed, setListFailed] = useState(false);
  useEffect(() => {
    if (!provider) return;
    let active = true;
    providerModels(provider).then(list => { if (active) setCatalog(list); })
      .catch(() => { if (active) setListFailed(true); });
    return () => { active = false; };
  }, [provider]);
  const levels = catalog ? variantsFor(catalog, model.trim()) : [];
  // a reasoning level the newly chosen model does not offer goes back to the default
  const pickModel = (id: string) => onChange({ provider, model: id,
    variant: catalog && variantsFor(catalog, id.trim()).includes(variant) ? variant : "" });
  return <>
    <label className="small">Answered by{" "}
      <select value={provider} disabled={disabled} onChange={(e) => {
        setCustom(false); setCatalog(null); setListFailed(false);
        onChange({ provider: e.target.value, model: "", variant: "" });
      }} data-testid={`${test}-provider`} aria-label="Agent CLI that answers">
        <option value="">Choose an agent CLI…</option>
        {providers.map((p) => <option key={p} value={p}>{p}</option>)}
      </select>
    </label>
    {provider && <label className="small">Model{" "}
      <select value={custom ? "__custom__" : model} disabled={disabled || (!catalog && !listFailed) || catalog?.can_select_model === false}
        onChange={(e) => {
          const other = e.target.value === "__custom__";
          setCustom(other); pickModel(other ? "" : e.target.value);
        }} data-testid={`${test}-model`} aria-label="Model">
        <option value="">{!catalog && !listFailed ? "Loading models…" : "Default"}{catalog?.default_model ? ` (${catalog.default_model})` : ""}</option>
        {catalog?.models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
        <option value="__custom__">Other…</option>
      </select>
    </label>}
    {custom && <input value={model} disabled={disabled} onChange={e => pickModel(e.target.value)} placeholder="Model ID" size={24} data-testid={`${test}-model-id`} aria-label="Model ID" />}
    {levels.length > 0 && <label className="small">Reasoning{" "}
      <select value={variant} disabled={disabled} onChange={e => onChange({ provider, model, variant: e.target.value })} data-testid={`${test}-variant`} aria-label="Reasoning level">
        <option value="">Default{catalog?.default_variant ? ` (${catalog.default_variant})` : ""}</option>
        {levels.map(level => <option key={level} value={level}>{level}</option>)}
      </select>
    </label>}
    {listFailed && <span className="small muted" role="status">Couldn’t load models. Use Default or enter an ID under Other…</span>}
  </>;
}

/** "provider · model · Reasoning: level", as the conversation and its list name who answers. */
export const answeringWith = (t: { provider: string; model: string; variant?: string }) =>
  [t.provider, t.model, t.variant && `Reasoning: ${t.variant}`].filter(Boolean).join(" · ");
