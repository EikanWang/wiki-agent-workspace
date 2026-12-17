import { useEffect, useState } from "react";
import { AgentSession, ModelList, get, variantsFor } from "../api";

/** A model / reasoning level chosen for one discussion; null = what the session (or the provider) uses by default.
 * `agent_system`: one of your agent systems answers instead (wiki discussions and folder chats). */
export interface ModelChoiceValue { provider?: string; model?: string; variant?: string; agent_system?: string }

interface SystemItem { id: string; name: string; description: string; agents: number }
interface WorkflowItem { id: string; name: string; workspace: string }
const workflows = () => get<{ workflows: WorkflowItem[] }>("/studio/discussion-workflows");
let sysList: Promise<SystemItem[]> | null = null;
/** The saved agent systems (read again when the menu opens, so new ones show up). */
function agentSystems(fresh = false): Promise<SystemItem[]> {
  if (!sysList || fresh) {
    sysList = get<{ systems: SystemItem[] }>("/agent-systems").then((r) => r.systems);
    sysList.catch(() => { sysList = null; });
  }
  return sysList;
}

const cache = new Map<string, Promise<ModelList>>();
export function providerModels(provider: string): Promise<ModelList> {
  let p = cache.get(provider);
  if (!p) {
    p = get<ModelList>(`/providers/${provider}/models`);
    p.catch(() => cache.delete(provider));
    cache.set(provider, p);
  }
  return p;
}

let provList: Promise<{ names: string[]; dflt: string | null }> | null = null;

/** After the app's default agent / model changed: model lists and the default agent are read again. */
export function forgetModelLists() {
  cache.clear();
  provList = null;
}
function availableProviders() {
  if (!provList) {
    provList = get<{ providers: Record<string, { available: boolean }>; default_provider: string | null }>("/bootstrap")
      .then((b) => ({ names: Object.entries(b.providers ?? {}).filter(([, c]) => c.available).map(([n]) => n), dflt: b.default_provider }));
    provList.catch(() => { provList = null; });
  }
  return provList;
}

/** Another product's own list of adapters (default off: the app's agents, models and defaults). Nothing is implied:
 * there is no default provider and no reset, the menu always shows (with `placeholder` for none and a provider the
 * list lacks marked not installed), choosing one replaces the whole value, and the model menu appears only when
 * `models` gives a list whose provider can select a model. */
export interface ModelChoiceSource {
  providers: { name: string; label?: string }[];
  models?: (provider: string) => Promise<ModelList>;
  placeholder?: string;
  /** test id and accessible label of the provider menu */
  test?: string;
  label?: string;
}

/**
 * Model and reasoning level for a question, in every agent dialog. It starts on the default — the session's model
 * (or the provider's configured default) — and shows what that is; choosing another runs the discussion in a
 * session with that model (a new one unless the session already uses it), so other discussions keep theirs.
 */
export default function ModelChoice({ value, onChange, session, provider, providers, systems, projects, source }: {
  value: ModelChoiceValue | null;
  onChange: (v: ModelChoiceValue | null) => void;
  /** the session the question would use by default (its model is the default shown) */
  session?: AgentSession | null;
  /** the default provider when there is no session yet */
  provider?: string | null;
  /** providers to choose from (more than one: a provider menu) */
  providers?: string[];
  /** the agent menu also offers the agent systems (they answer wiki discussions and folder chats) */
  systems?: boolean;
  projects?: boolean;
  source?: ModelChoiceSource;
}) {
  const [avail, setAvail] = useState<{ names: string[]; dflt: string | null } | null>(null);
  const [teams, setTeams] = useState<SystemItem[]>([]);
  const [flows, setFlows] = useState<WorkflowItem[]>([]);
  const refreshProjects = () => workflows().then((r) => setFlows(r.workflows)).catch(() => setFlows([]));
  useEffect(() => { if (projects) void refreshProjects(); }, [projects]);
  useEffect(() => { if (!providers && !source) void availableProviders().then(setAvail).catch(() => undefined); }, [providers]);
  useEffect(() => { if (systems) void agentSystems().then(setTeams).catch(() => undefined); }, [systems]);
  const provs = source ? source.providers.map((p) => p.name) : providers ?? avail?.names;
  const baseProvider = source ? null : session?.provider ?? provider ?? avail?.dflt ?? provs?.[0] ?? null;
  const prov = value?.provider ?? baseProvider;
  const fetchModels = source ? source.models : providerModels;
  const [list, setList] = useState<ModelList | null>(null);
  const [custom, setCustom] = useState(false);
  useEffect(() => {
    setList(null);
    if (!prov || !fetchModels) return;
    let alive = true;
    fetchModels(prov).then((l) => { if (alive) setList(l); }).catch(() => undefined);
    return () => { alive = false; };
  }, [prov, fetchModels]);
  if (source) {
    const known = !prov || provs?.includes(prov);
    const ids = list?.can_select_model ? list.models : [];
    const efforts = list ? variantsFor(list, value?.model ?? list.default_model) : [];
    return (
      <span className="model-choice" data-testid="model-choice">
        <select value={prov ?? ""} onChange={(e) => onChange(e.target.value ? { provider: e.target.value } : null)} data-testid={source.test ?? "model-choice-provider"} aria-label={source.label}>
          <option value="">{source.placeholder ?? "—"}</option>
          {!known && prov && <option value={prov}>{prov} (not installed)</option>}
          {source.providers.map((p) => <option key={p.name} value={p.name}>{p.label ?? p.name}</option>)}
        </select>
        {prov && ids.length > 0 && (
          <select value={value?.model ?? ""} onChange={(e) => onChange({ provider: prov, model: e.target.value || undefined, variant: value?.variant })} data-testid="model-choice-model">
            <option value="">Default{list?.default_model ? ` (${list.default_model})` : ""}</option>
            {ids.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select>
        )}
        {prov && efforts.length > 0 && (
          <select value={value?.variant ?? ""} onChange={(e) => onChange({ provider: prov, model: value?.model, variant: e.target.value || undefined })} title="Reasoning level" data-testid="model-choice-effort">
            <option value="">Effort: default</option>
            {efforts.map((v) => <option key={v} value={v}>Effort: {v}</option>)}
          </select>
        )}
      </span>
    );
  }
  if (!prov) return null;
  const team = value?.agent_system ? teams.find((t) => t.id === value.agent_system) : undefined;
  const flow = projects && flows.find((f) => f.id === value?.agent_system);
  const pickAgent = (v: string) => {
    if (v.startsWith("sys:")) { setCustom(false); onChange({ agent_system: v.slice(4) }); return; }
    if (value?.agent_system) { onChange(v === baseProvider ? null : { provider: v }); return; }
    set({ provider: v, model: undefined, variant: undefined });
  };
  // the agent in use may not be available any more (logged out, uninstalled): it is shown as such, and the menu
  // is offered even with a single available agent, so the author can switch to it
  const gone = !!provs && !value?.agent_system && !provs.includes(prov);
  const agentMenu = (provs && (provs.length > 1 || gone)) || (systems && teams.length > 0) || projects ? (
    <select value={value?.agent_system ? `sys:${value.agent_system}` : prov} onChange={(e) => pickAgent(e.target.value)}
      onFocus={() => { if (systems) void agentSystems(true).then(setTeams).catch(() => undefined); if (projects) void refreshProjects(); }} data-testid="model-choice-provider"
      title={projects ? "Choose an agent, team or Studio project workflow" : systems ? "Choose an agent or team" : undefined}>
      {gone && <option value={prov} disabled>{prov} (unavailable)</option>}
      {systems && teams.length > 0 ? <optgroup label="Agents">{(provs ?? [prov]).map((p) => <option key={p} value={p}>{p}</option>)}</optgroup>
        : (provs ?? [prov]).map((p) => <option key={p} value={p}>{p}</option>)}
      {systems && teams.length > 0 && (
        <optgroup label="Agent Studio teams">
          {teams.map((t) => <option key={t.id} value={`sys:${t.id}`}>▣ {t.name}</option>)}
        </optgroup>
      )}
      {projects && flows.length > 0 && <optgroup label="Agent Studio projects">
        {flows.map((f) => <option key={f.id} value={`sys:${f.id}`}>▣ {f.name} · {f.workspace}</option>)}
      </optgroup>}
      {value?.agent_system && !team && !flow && <option value={`sys:${value.agent_system}`}>▣ (agent system)</option>}
    </select>
  ) : null;
  if (value?.agent_system) {
    return (
      <span className="model-choice" data-testid="model-choice" title={flow ? "Each run saves your question, discussion context and matching wiki excerpts as project inputs." : "An agent system answers: its entry agent gets the question with its context"}>
        {agentMenu}
        <span className="muted small" data-testid="model-choice-system">{flow ? "Project · text only" : team ? `${team.agents} agent${team.agents === 1 ? "" : "s"} · each question is a run` : "agent system"}</span>
        <button className="link-btn small" onClick={() => onChange(null)} title="Back to the default agent" data-testid="model-choice-reset">default</button>
      </span>
    );
  }
  // what "default" means here: the session's model, else the provider's configured one
  const sameProv = !session || session.provider === prov;
  const dModel = (sameProv ? session?.model : null) ?? list?.default_model ?? null;
  const dVariant = (sameProv ? session?.variant : null) ?? list?.default_variant ?? null;
  const set = (patch: ModelChoiceValue) => {
    const next: ModelChoiceValue = { provider: prov, model: value?.model, variant: value?.variant, ...patch };
    const isDefault = (next.provider ?? baseProvider) === baseProvider && !next.model && !next.variant;
    onChange(isDefault ? null : { provider: next.provider, model: next.model || undefined, variant: next.variant || undefined });
  };
  const ids = list?.models ?? [];
  const model = value?.model ?? "";
  const known = !model || ids.some((m) => m.id === model);
  const efforts = list ? variantsFor(list, model || dModel) : [];
  // a level the new model lacks is dropped (else the turn fails with "Variant unavailable")
  const pickModel = (id: string) => set({ model: id, variant: list && value?.variant && !variantsFor(list, id || dModel).includes(value.variant) ? undefined : value?.variant });
  return (
    <span className="model-choice" data-testid="model-choice" title="Model and reasoning level for this question (default: the session's)">
      {agentMenu}
      {custom || !known ? (
        <input value={model} placeholder={dModel ?? "model id"} onChange={(e) => set({ model: e.target.value.trim() })} onBlur={() => !model && setCustom(false)}
          className="mono" data-testid="model-choice-input" />
      ) : (
        <select value={model} onChange={(e) => (e.target.value === "__custom__" ? setCustom(true) : pickModel(e.target.value))} data-testid="model-choice-model">
          <option value="">Default{dModel ? ` (${dModel.split("/").pop()})` : ""}</option>
          {ids.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          <option value="__custom__">Other…</option>
        </select>
      )}
      {efforts.length > 0 && (
        <select value={value?.variant ?? ""} onChange={(e) => set({ variant: e.target.value })} title="Reasoning level" data-testid="model-choice-effort">
          <option value="">{dVariant ? `Effort: default (${dVariant})` : "Effort: default"}</option>
          {[...efforts, ...(value?.variant && !efforts.includes(value.variant) ? [value.variant] : [])].map((v) => <option key={v} value={v}>Effort: {v}</option>)}
        </select>
      )}
      {value && <button className="link-btn small" onClick={() => { setCustom(false); onChange(null); }} title="Back to the default" data-testid="model-choice-reset">default</button>}
    </span>
  );
}
