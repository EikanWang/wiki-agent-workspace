/* A target's own saved agent CLI, model and reasoning level (an explicit choice made before agent preferences):
   one of the CLIs this host enables, a model from its list, its default or an ID typed under Other…, and one of that
   model's reasoning levels (or the default). New targets follow the agent preferences instead. */
import { useEffect, useState } from "react";
import { type ModelList, variantsFor } from "../../api";
import { providerModels } from "../ModelChoice";

export interface CliChoice { provider: string; model: string; variant: string }

export default function ValidateCli({ providers, configured, value, onChange, disabled, test }: {
  /** `configured`: what a saved provider "" (the configured default, with its default model and level) runs with */
  providers: string[]; configured?: string; value: CliChoice; onChange: (v: CliChoice) => void; disabled: boolean;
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
  // a saved model ID the list does not offer (or a list that could not be read) stays shown and editable as Other…
  const id = model.trim();
  const unlisted = !!id && (listFailed || (!!catalog && !catalog.models.some((m) => m.id === id)));
  const other = custom || unlisted;
  // a reasoning level the newly chosen model does not offer goes back to the default
  const pickModel = (id: string) => onChange({ provider, model: id,
    variant: catalog && variantsFor(catalog, id.trim()).includes(variant) ? variant : "" });
  return <>
    <label className="small">Saved for this target{" "}
      <select value={provider} disabled={disabled} onChange={(e) => {
        setCustom(false); setCatalog(null); setListFailed(false);
        onChange({ provider: e.target.value, model: "", variant: "" });
      }} data-testid={`${test}-provider`} aria-label="Agent CLI that answers">
        <option value="">The configured default{configured ? ` (${configured})` : ""}</option>
        {providers.map((p) => <option key={p} value={p}>{p}</option>)}
        {provider && !providers.includes(provider) && <option value={provider}>{provider} (not enabled here)</option>}
      </select>
    </label>
    {provider && <label className="small">Model{" "}
      <select value={other ? "__custom__" : model} disabled={disabled || (!catalog && !listFailed) || catalog?.can_select_model === false}
        onChange={(e) => {
          const other = e.target.value === "__custom__";
          setCustom(other); pickModel(other ? "" : e.target.value);
        }} data-testid={`${test}-model`} aria-label="Model">
        <option value="">{!catalog && !listFailed ? "Loading models…" : "Default"}{catalog?.default_model ? ` (${catalog.default_model})` : ""}</option>
        {!catalog && !listFailed && id && <option value={model}>{model}</option>}
        {catalog?.models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
        <option value="__custom__">Other…</option>
      </select>
    </label>}
    {other && <input value={model} disabled={disabled} onChange={e => { setCustom(true); pickModel(e.target.value); }} placeholder="Model ID" size={24} data-testid={`${test}-model-id`} aria-label="Model ID" />}
    {levels.length > 0 && <label className="small">Reasoning{" "}
      <select value={variant} disabled={disabled} onChange={e => onChange({ provider, model, variant: e.target.value })} data-testid={`${test}-variant`} aria-label="Reasoning level">
        <option value="">Default{catalog?.default_variant ? ` (${catalog.default_variant})` : ""}</option>
        {levels.map(level => <option key={level} value={level}>{level}</option>)}
      </select>
    </label>}
    {listFailed && <span className="small muted" role="status">Couldn’t load models. Use Default or enter an ID under Other…</span>}
  </>;
}
