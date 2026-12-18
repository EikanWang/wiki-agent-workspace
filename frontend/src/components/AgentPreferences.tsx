import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, ModelList, api, get, getWorkspace, variantsFor } from "../api";
import { forgetModelLists, providerModels } from "./ModelChoice";
import "./AgentPreferences.css";

/** One layer of agent preferences (or a one-off choice for an action). An omitted field inherits from the layer
 * below; an empty string clears it (back to the agent's own default, no agent system, no extra instructions). */
export type AgentConfig = { provider?: string; model?: string; variant?: string; system_id?: string; instructions?: string };

export type AgentScope = "global" | "feature" | "project" | "session";
type Field = keyof AgentConfig;
type Source = AgentScope | "action";

export interface AgentFeature { id: string; label: string; systems: boolean }
export interface AgentPreferences {
  feature: string;
  project: string | null;
  features: AgentFeature[];
  layers: Record<AgentScope, AgentConfig>;
  effective: AgentConfig;
  sources: Partial<Record<Field, string>>;
  /** the existing agent session's own agent, model and level (between the project and the session layer) */
  agent_session?: AgentConfig | null;
}

const FIELDS: Field[] = ["provider", "model", "variant", "system_id", "instructions"];
const SCOPES: AgentScope[] = ["global", "feature", "project", "session"];
const FIELD_LABEL: Record<Field, string> = { provider: "Agent", model: "Model", variant: "Reasoning", system_id: "Agent system", instructions: "Instructions" };

/** Used until the server's list is read (and for features it does not name). */
export const AGENT_FEATURES: AgentFeature[] = [
  { id: "discussion", label: "Wiki discussions", systems: true },
  { id: "chat", label: "Folder chats", systems: true },
  { id: "local", label: "Local files", systems: true },
  { id: "machine", label: "Machines", systems: true },
  { id: "review", label: "Reviews", systems: true },
  { id: "development", label: "PR Development", systems: false },
  { id: "root_cause", label: "Root cause", systems: false },
  { id: "diff", label: "Diff explanations", systems: true },
  { id: "commit", label: "Commit messages", systems: true },
  { id: "preview", label: "Previews", systems: true },
  { id: "rendering", label: "Renderings", systems: true },
  { id: "learning", label: "Review learning", systems: false },
  { id: "analysis", label: "Analysis", systems: true },
  { id: "background", label: "Background jobs", systems: false },
  { id: "studio", label: "Agent Studio", systems: false },
];

// ---------------------------------------------------------------------------------------------------------------
// shared reads: one request per (workspace, feature, project, session) however many pickers show it

const prefCache = new Map<string, Promise<AgentPreferences>>();
const listeners = new Set<() => void>();
const failedReads = new Set<string>();
let generation = 0;

function prefPath(feature: string, project?: string | null, sessionId?: string | null) {
  const q = new URLSearchParams({ feature });
  if (project) q.set("project", project);
  if (sessionId) q.set("session_id", sessionId);
  return `/agent-preferences?${q}`;
}
/** The project a request is for: without one the server uses the request's workspace, so reads and saves with or
 * without it share one key. */
function projectOf(ws: string | null, project?: string | null) {
  return project || ws || null;
}
/** The request's workspace is part of the key. */
function prefKey(ws: string | null, feature: string, project?: string | null, sessionId?: string | null) {
  return `${ws ?? ""}|${prefPath(feature, projectOf(ws, project), sessionId)}`;
}

/** The preferences of `feature` (in `project`, else the workspace's project; with `sessionId`'s session layer), read
 * with workspace `ws` (default: the active one). */
export function loadAgentPreferences(feature: string, project?: string | null, sessionId?: string | null, fresh = false,
  ws: string | null = getWorkspace()): Promise<AgentPreferences> {
  const key = prefKey(ws, feature, project, sessionId);
  let p = fresh ? undefined : prefCache.get(key);
  if (!p) {
    const req = api<AgentPreferences>("GET", prefPath(feature, projectOf(ws, project), sessionId), undefined, { workspace: ws }).then(normalize);
    // a read that succeeds after a failed one: every reader of the same preferences that failed reads them again
    req.then(() => { if (failedReads.delete(key)) notify(); },
      () => { failedReads.add(key); if (prefCache.get(key) === req) prefCache.delete(key); });
    prefCache.set(key, req);
    p = req;
  }
  return p;
}

function notify() {
  generation++;
  listeners.forEach((l) => l());
}

/** After any preference (the default agent and model, a session's agent or model) changed: every picker reads its
 * preferences again. */
export function forgetAgentPreferences() {
  prefCache.clear();
  notify();
}

/** Changes whenever the preferences are forgotten (saved or changed anywhere): read them again then. */
export function useGeneration() {
  const [g, setG] = useState(generation);
  useEffect(() => {
    const l = () => setG(generation);
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, []);
  return g;
}

function normalize(p: AgentPreferences): AgentPreferences {
  const raw: Partial<Record<AgentScope, AgentConfig | null>> = p.layers ?? {};
  const layers = {} as Record<AgentScope, AgentConfig>;
  for (const s of SCOPES) layers[s] = clean(raw[s] ?? {});
  return { ...p, features: p.features?.length ? p.features : AGENT_FEATURES, layers, effective: p.effective ?? {}, sources: p.sources ?? {},
    agent_session: p.agent_session ? clean(p.agent_session) : null };
}

/** Drop null / undefined (null from the server means "not set"). */
function clean(c: AgentConfig | Record<string, unknown>): AgentConfig {
  const out: AgentConfig = {};
  for (const f of FIELDS) {
    const v = (c as Record<string, unknown>)[f];
    if (typeof v === "string") out[f] = v;
  }
  return out;
}

/** Replace one layer; the answer (the preferences as they are now) is kept for the next read of the same ones. */
export async function saveAgentPreferences(scope: AgentScope, config: AgentConfig, feature: string, project?: string | null,
  sessionId?: string | null, ws: string | null = getWorkspace()) {
  const raw = await api<AgentPreferences>("PUT", "/agent-preferences",
    { feature, project: projectOf(ws, project) || undefined, session_id: sessionId || undefined, scope, config: clean(config) }, { workspace: ws });
  const p = normalize(raw);
  if (scope === "global") forgetModelLists(); // the default agent and model changed
  prefCache.clear();
  prefCache.set(prefKey(ws, feature, project, sessionId), Promise.resolve(p));
  notify();
  return p;
}

let provList: Promise<{ name: string; available: boolean }[]> | null = null;
function providerList() {
  if (!provList) {
    provList = get<{ providers: Record<string, { available: boolean }> }>("/bootstrap")
      .then((b) => Object.entries(b.providers ?? {}).map(([name, c]) => ({ name, available: !!c.available })));
    provList.catch(() => { provList = null; });
  }
  return provList;
}

/** An agent system, or (`studio`) an Agent Studio workflow that answers discussions and chats. */
interface SystemItem { id: string; name: string; agents?: number; description?: string; studio?: boolean; workspace?: string }
let sysList: Promise<SystemItem[]> | null = null;
function systemList(fresh = false) {
  if (!sysList || fresh) {
    sysList = get<{ systems: SystemItem[] }>("/agent-systems").then((r) => r.systems ?? []);
    sysList.catch(() => { sysList = null; });
  }
  return sysList;
}
let wfList: Promise<SystemItem[]> | null = null;
function workflowList(fresh = false) {
  if (!wfList || fresh) {
    const req = get<{ workflows: { id: string; name: string; workspace: string }[] }>("/studio/discussion-workflows")
      .then((r) => (r.workflows ?? []).map((w) => ({ id: w.id, name: w.name, workspace: w.workspace, studio: true })))
      .catch(() => { wfList = null; return [] as SystemItem[]; });
    wfList = req;
  }
  return wfList;
}

/** `load()` once per `deps`; null while the value for the current deps is being read (never an earlier one).
 * `tick`: read again, keeping the current value meanwhile. */
function useAsync<T>(load: (() => Promise<T>) | null, deps: unknown[], tick = 0): T | null {
  return useAsyncState(load, deps, tick).value;
}
/** `useAsync` with its failure (for the current deps) kept apart from "still reading". */
function useAsyncState<T>(load: (() => Promise<T>) | null, deps: unknown[], tick = 0): { value: T | null; error: string | null } {
  const key = JSON.stringify(deps);
  const [v, setV] = useState<{ key: string; v?: T; error?: string } | null>(null);
  useEffect(() => {
    if (!load) { setV(null); return; }
    let live = true;
    load().then((r) => { if (live) setV({ key, v: r }); })
      .catch((e) => { if (live) setV({ key, error: (e as Error)?.message || "could not be read" }); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tick]);
  const mine = v && v.key === key ? v : null;
  return { value: mine && "v" in mine ? (mine.v as T) : null, error: mine?.error ?? null };
}

// ---------------------------------------------------------------------------------------------------------------
// resolution: what applies, and where it comes from

type TeamField = "provider" | "model" | "variant";
type TeamVals = Partial<Record<TeamField, string>>;
/** What applies (the server's rules): `value` per field with its `source` (a layer, "configured", "agent_session",
 * "action"), and with an agent system in `value.system_id`, `team`: the agent, model and level explicitly applied to
 * every agent of the system (with `teamSource`; "" = a model / level cleared for them: their agent's default);
 * without them each agent keeps its own. */
export interface Resolved {
  value: Partial<Record<Field, string>>;
  source: Partial<Record<Field, string>>;
  team: TeamVals;
  teamSource: TeamVals;
}
const TEAM_FIELDS: TeamField[] = ["provider", "model", "variant"];
const empty = (): Resolved => ({ value: {}, source: {}, team: {}, teamSource: {} });

/** The server's effective configuration, as it is (session precedence, stale settings and feature rules applied).
 * `singleOnly`: without its agent system (the task always runs one agent). */
export function fromServer(p: AgentPreferences | null, singleOnly = false): Resolved {
  const out = empty();
  if (!p) return out;
  const eff = p.effective as Record<string, unknown>;
  const src = p.sources as Record<string, string | undefined>;
  for (const f of FIELDS) {
    if (singleOnly && f === "system_id") continue;
    const v = eff[f];
    if (typeof v === "string" && v) { out.value[f] = v; if (src[f]) out.source[f] = src[f]; }
  }
  if (out.value.system_id && !isStudio(out.value.system_id)) {
    for (const f of TEAM_FIELDS) {
      const v = eff[`team_${f}`];
      if (typeof v === "string" && (v || f !== "provider")) { out.team[f] = v; if (src[`team_${f}`]) out.teamSource[f] = src[`team_${f}`]; }
    }
  }
  return out;
}

interface MergeRules {
  /** the feature can be answered by an agent system */
  systems: boolean;
  /** Studio workflows (studio:…) answer this feature */
  studio: boolean;
  /** the configuration's provider (what a cleared provider falls back to) */
  configured?: string;
  /** available providers / saved agent systems / Studio workflows, when known: other ones are skipped like on the
   * server */
  providers?: string[];
  teams?: string[];
  workflows?: string[];
}
export interface KnownChoices { providers?: string[]; teams?: string[]; workflows?: string[] }

/** A layer's agent / model / level over `vals` (server `_apply_model`): another or a cleared agent drops the weaker
 * model and level, another model the weaker level unless the same layer sets one. `clears` (the team's overrides): a
 * cleared model / level is kept as "". */
function applyModel(vals: TeamVals, srcs: TeamVals, name: string, cfg: AgentConfig, opts: { whole?: boolean; fallback?: string; clears?: boolean } = {}) {
  const put = (k: TeamField, v: string | undefined, by = name, clear = false) => {
    if (v || (clear && opts.clears)) { vals[k] = v || ""; srcs[k] = by; } else { delete vals[k]; delete srcs[k]; }
  };
  if (cfg.provider !== undefined) {
    const p = cfg.provider || undefined;
    if (p !== vals.provider || opts.whole) { put("model", undefined); put("variant", undefined); }
    if (p) put("provider", p);
    else if (opts.fallback) put("provider", opts.fallback, "configured");
    else put("provider", undefined);
  }
  if (cfg.model !== undefined) {
    const m = cfg.model || undefined;
    if (m !== (vals.model || undefined) && cfg.variant === undefined) put("variant", undefined, name, true);
    put("model", m, name, true);
  }
  if (cfg.variant !== undefined) put("variant", cfg.variant || undefined, name, true);
}

/** A layer as the server uses it: an unavailable agent is skipped with its model and level; a cleared agent cannot
 * keep a model or level. */
function usableLayer(cfg: AgentConfig, rules: MergeRules): AgentConfig {
  if (cfg.provider && rules.providers && !rules.providers.includes(cfg.provider)) {
    const out = { ...cfg };
    delete out.provider; delete out.model; delete out.variant;
    return out;
  }
  if (cfg.provider === "") {
    const out = { ...cfg };
    if (out.model) delete out.model;
    if (out.variant) delete out.variant;
    return out;
  }
  return cfg;
}

/** A Studio workflow (it runs the agents pinned in its design; no agent, model or level is applied to them). */
export function isStudio(sid?: string | null) {
  return !!sid && sid.startsWith("studio:");
}

function systemOk(sid: string, rules: MergeRules) {
  if (!rules.systems) return false;
  if (sid.startsWith("studio:")) return rules.studio && (!rules.workflows || rules.workflows.includes(sid));
  return !rules.teams || rules.teams.includes(sid);
}

/** A layer's explicit agent / model / level for every agent of the team (never the app's default agent nor an
 * existing session's own). A model or level without an agent of the layer's own is only applied when the layer's
 * agent (`bound`) is the team's overridden one: a model id is for one agent CLI. */
function teamStep(r: Resolved, name: string, cfg: AgentConfig, bound: string | undefined) {
  if (name === "global" || name === "agent_session") return;
  let part: AgentConfig = {};
  for (const f of TEAM_FIELDS) if (cfg[f] !== undefined) part[f] = cfg[f];
  if (!part.provider && (!r.team.provider || r.team.provider !== bound)) part = part.provider !== undefined ? { provider: part.provider } : {};
  applyModel(r.team, r.teamSource, name, part, { clears: true });
}
/** A cleared model / level means something only with the team's agent CLI. */
function teamDone(r: Resolved) {
  if (r.team.provider) return;
  for (const f of ["model", "variant"] as const) if (r.team[f] === "") { delete r.team[f]; delete r.teamSource[f]; }
}

/** The layers from the weakest up, with the server's rules (`_merge`). */
function mergeSteps(steps: [string, AgentConfig][], rules: MergeRules): Resolved {
  const r = empty();
  const vals = r.value as TeamVals;
  const srcs = r.source as TeamVals;
  if (rules.configured) { r.value.provider = rules.configured; r.source.provider = "configured"; }
  const usable: [string, AgentConfig, string | undefined][] = [];
  let teamAt: number | null = null;
  steps.forEach(([name, layer], i) => {
    const cfg = usableLayer(layer, rules);
    applyModel(vals, srcs, name, cfg, { whole: name === "agent_session", fallback: rules.configured });
    usable.push([name, cfg, r.value.provider]);
    if (cfg.system_id !== undefined) {
      const sid = cfg.system_id;
      if (!sid || systemOk(sid, rules)) {
        teamAt = sid ? i : null;
        if (sid) { r.value.system_id = sid; r.source.system_id = name; } else { delete r.value.system_id; delete r.source.system_id; }
      }
    }
    if (cfg.instructions !== undefined) {
      if (cfg.instructions) { r.value.instructions = cfg.instructions; r.source.instructions = name; }
      else { delete r.value.instructions; delete r.source.instructions; }
    }
  });
  if (teamAt !== null && !isStudio(r.value.system_id)) {
    // (a Studio workflow runs the agents pinned in its design: nothing is applied to them)
    for (const [name, cfg, bound] of usable.slice(teamAt)) teamStep(r, name, cfg, bound);
    teamDone(r);
  }
  return r;
}

function rulesOf(p: AgentPreferences | null, feature: string, known: KnownChoices = {}, singleOnly = false): MergeRules {
  const info = (p?.features ?? AGENT_FEATURES).find((f) => f.id === feature);
  const configured = p?.sources.provider === "configured" ? p.effective.provider : undefined;
  return { systems: !singleOnly && (info?.systems ?? false), studio: STUDIO_FEATURES.includes(feature), configured, ...known };
}
const STUDIO_FEATURES = ["discussion", "chat"];

/** A draft layer over the saved ones (only the layers below `upTo`, when given), with the server's rules. */
export function resolveDraft(p: AgentPreferences, feature: string, opts: KnownChoices & { upTo?: AgentScope; replace?: { scope: AgentScope; config: AgentConfig }; singleOnly?: boolean }): Resolved {
  const steps: [string, AgentConfig][] = [];
  for (const s of SCOPES) {
    if (s === "session") {
      // an existing agent session's own agent and model win over the layers below the session layer (also for the
      // session layer's own "inherit" labels)
      const own = agentSessionOf(p);
      if (own) steps.push(["agent_session", own]);
    }
    if (opts.upTo === s) break;
    steps.push([s, opts.replace?.scope === s ? opts.replace.config : p.layers[s]]);
  }
  return mergeSteps(steps, rulesOf(p, feature, opts, opts.singleOnly));
}

/** The existing agent session's own agent / model / level: from the server when it reports it, else what the
 * effective configuration says came from it. */
function agentSessionOf(p: AgentPreferences): AgentConfig | null {
  const own = p.agent_session;
  if (own && own.provider) return { provider: own.provider, model: own.model ?? "", variant: own.variant ?? "" };
  if (p.sources.provider !== "agent_session") return null;
  const out: AgentConfig = {};
  for (const f of TEAM_FIELDS) out[f] = p.sources[f] === "agent_session" ? p.effective[f] ?? "" : "";
  return out;
}

/** `action` over the server's effective configuration: the strongest step, merged like the server does. */
export function resolveAction(p: AgentPreferences | null, feature: string, action: AgentConfig, singleOnly = false, over?: ActionBase): Resolved {
  const r = over ? copyResolved(over.below) : fromServer(p, singleOnly);
  if (isEmpty(action)) return r;
  const rules = rulesOf(p, feature, {}, singleOnly);
  if (over) rules.configured = over.configured || undefined;
  const cfg = usableLayer(action, rules);
  applyModel(r.value as TeamVals, r.source as TeamVals, "action", cfg, { fallback: rules.configured });
  const bound = r.value.provider;
  if (cfg.system_id !== undefined) {
    const sid = cfg.system_id;
    if (!sid || systemOk(sid, rules)) {
      r.team = {};
      r.teamSource = {};
      if (sid) { r.value.system_id = sid; r.source.system_id = "action"; } else { delete r.value.system_id; delete r.source.system_id; }
    }
  }
  if (cfg.instructions !== undefined) {
    if (cfg.instructions) { r.value.instructions = cfg.instructions; r.source.instructions = "action"; }
    else { delete r.value.instructions; delete r.source.instructions; }
  }
  if (r.value.system_id && !isStudio(r.value.system_id)) { teamStep(r, "action", cfg, bound); teamDone(r); }
  if (isStudio(r.value.system_id)) { r.team = {}; r.teamSource = {}; }
  return r;
}

/** What an action is chosen over when the work has settings of its own (instead of the preferences alone): `below`,
 * its effective configuration, and `configured`, what a cleared agent falls back to there. */
export interface ActionBase { below: Resolved; configured?: string }
function copyResolved(r: Resolved): Resolved {
  return { value: { ...r.value }, source: { ...r.source }, team: { ...r.team }, teamSource: { ...r.teamSource } };
}
/** A single agent's effective configuration, each field from `source` (one for all, or per field: a field given a
 * source of its own keeps it even when empty, an explicitly cleared one). */
export function resolvedOf(cfg: AgentConfig, source: string | Partial<Record<Field, string>>): Resolved {
  const out = empty();
  for (const f of FIELDS) {
    if (f === "system_id") continue;
    const v = cfg[f];
    const src = typeof source === "string" ? source : source[f];
    if (typeof v === "string" && v) { out.value[f] = v; if (src) out.source[f] = src; }
    else if (typeof source !== "string" && src) out.source[f] = src;
  }
  return out;
}

/** `action` written over a saved layer: an agent that changes drops the layer's model and level, a model that changes
 * its level (unless the action names one). */
export function overlayLayer(layer: AgentConfig, action: AgentConfig): AgentConfig {
  const out: AgentConfig = { ...layer };
  if (action.provider !== undefined && action.provider !== layer.provider) { delete out.model; delete out.variant; }
  if (action.model !== undefined && action.model !== (out.model ?? undefined) && action.variant === undefined) delete out.variant;
  if (action.system_id && action.system_id !== layer.system_id && TEAM_FIELDS.every((f) => action[f] === undefined)) {
    // choosing a team: the layer's agent was for a single agent, not an override for every agent of the team
    delete out.provider; delete out.model; delete out.variant;
  }
  for (const f of FIELDS) if (action[f] !== undefined) out[f] = action[f];
  if (!out.provider) {
    // a model id is provider-specific: never kept without the provider it was chosen for
    if (out.model) delete out.model;
    if (out.variant) delete out.variant;
  }
  return out;
}

function sourceLabel(src: string | undefined, feature?: string, features: AgentFeature[] = AGENT_FEATURES) {
  switch (src) {
    case undefined: case "": return "default";
    case "global": return "all features";
    case "feature": return features.find((f) => f.id === feature)?.label ?? "this feature";
    case "project": return "this project";
    case "session": return "this session";
    case "action": return "this action";
    case "target": return "this target";
    case "preferences": return "your preferences";
    case "agents": return "the system's agents";
    case "workflow": return "the workflow";
    case "agent_session": return "the session's own";
    case "config": case "configured": case "configuration": return "configuration";
    default: return src;
  }
}

function shortModel(m: string) {
  return m.includes("/") ? m.split("/").pop() ?? m : m;
}

function isEmpty(c?: AgentConfig | null) {
  return !c || FIELDS.every((f) => c[f] === undefined);
}

/** The name of an agent system or Studio workflow, read once for every caller. */
function useSystemName(sid: string | undefined, known?: string | null) {
  const studio = isStudio(sid);
  // (a name the caller already has, e.g. the one a job ran with, needs no request)
  const list = useAsync(sid && !known ? () => (studio ? workflowList() : systemList()) : null, [sid ?? "", studio, !!known]);
  const item = list?.find((s) => s.id === sid);
  return { item, studio, name: known || item?.name || systemIdLabel(sid) };
}
/** A stable label for a team that is not (or no longer) listed: its id (a Studio workflow: its definition). */
function systemIdLabel(sid?: string) {
  if (!sid) return "";
  return isStudio(sid) ? sid.split(":").slice(2).join(":") || sid : sid;
}

// ---------------------------------------------------------------------------------------------------------------
// the receipt: a compact, read-only line of what ran (or will run)

/** One agent of a team run, when the dispatcher reports them. */
export interface AgentReceiptMember { id?: string; name?: string; role?: string; provider?: string | null; model?: string | null; variant?: string | null; path?: string; read_only?: boolean }
/** What a job keeps of the team that did it (dispatch `team_receipt`): the run's snapshot, never changed by later
 * edits of the team (its name, the overrides applied, every agent as it ran). */
export interface AgentTeamRun {
  system_id?: string | null;
  system_name?: string | null;
  overrides?: { provider?: string | null; model?: string | null; variant?: string | null } | null;
  read_only?: boolean;
  team_agents?: AgentReceiptMember[] | null;
  checked?: boolean;
}
/** What a job ran with (its `agent_config`): an AgentConfig and, for a team, the overrides applied to every agent of
 * it (`team_provider` / `team_model` / `team_variant`, or `team`) and optionally each agent as it ran. */
export type AgentReceiptConfig = AgentConfig & {
  team_provider?: string | null;
  team_model?: string | null;
  team_variant?: string | null;
  team?: { provider?: string | null; model?: string | null; variant?: string | null } | null;
  agents?: AgentReceiptMember[] | null;
  team_agents?: AgentReceiptMember[] | null;
  dispatch?: string | null;
  /** the team's name when the job ran (wins over today's list: it may be renamed or deleted) */
  system_name?: string | null;
  /** the team run's snapshot (wins over everything above: it is what ran) */
  team_run?: AgentTeamRun | null;
};

/** The team overrides of a receipt (dispatch `team_overrides`): undefined = each agent's own, null = cleared. */
function teamOverrides(c: AgentReceiptConfig): Partial<Record<TeamField, string | null>> {
  const raw: Record<string, unknown> = { ...(c.team && typeof c.team === "object" ? c.team : {}) };
  for (const f of TEAM_FIELDS) if (`team_${f}` in c) raw[f] = (c as Record<string, unknown>)[`team_${f}`];
  const out: Partial<Record<TeamField, string | null>> = {};
  if (typeof raw.provider === "string" && raw.provider.trim()) out.provider = raw.provider.trim();
  for (const f of ["model", "variant"] as const) {
    if (!(f in raw)) continue;
    const v = raw[f];
    if (v === null || v === "") out[f] = null;
    else if (typeof v === "string") out[f] = v;
  }
  return out;
}

/** What an agent action used: agent, model, reasoning level, extra instructions; for an agent system, the team and
 * only what was applied to its agents (each agent otherwise keeps its own), with each agent as it ran when reported.
 * No request unless an agent system is named (its name is read once for every receipt). */
export function AgentReceipt({ config }: { config?: AgentReceiptConfig | null }) {
  const run = config?.team_run && typeof config.team_run === "object" ? config.team_run : null;
  const sid = run?.system_id || config?.system_id || undefined;
  // a run's snapshot names the team as it ran: today's list (renamed, deleted) is never read for it
  const known = run ? run.system_name || systemIdLabel(sid) : config?.system_name;
  const { item: team, studio, name } = useSystemName(sid, known);
  if (!config) return null;
  const c = config;
  if (sid) {
    // a Studio workflow runs the agents pinned in its design: no override reaches them
    const ov: Partial<Record<TeamField, string | null>> = studio ? {} : run ? teamOverrides({ team: run.overrides ?? {} }) : teamOverrides(c);
    const members = ((run ? run.team_agents : c.team_agents ?? c.agents) ?? []).filter((m) => m && typeof m === "object");
    const any = TEAM_FIELDS.some((f) => f in ov);
    return (
      <span className="agp-receipt" data-testid="agent-receipt" data-team="on" data-studio={studio ? "1" : undefined} data-snapshot={run ? "1" : undefined}>
        <span className="agp-chip system" title={(!run && team?.description) || `${studio ? "Agent Studio workflow" : "Agent system"} ${sid}${run ? " (as it ran)" : ""}`} data-testid="agent-receipt-system">
          {studio ? "◇" : "▣"} {name}</span>
        {studio && !members.length && <span className="agp-chip muted" title="The workflow's agents ran with the agent, model and level pinned in its design" data-testid="agent-receipt-pinned">pinned agents</span>}
        {ov.provider && <span className="agp-chip" title="Agent applied to every agent of the system" data-testid="agent-receipt-team-provider">all: {ov.provider}</span>}
        {"model" in ov && <span className="agp-chip mono" title={ov.model ? `Model applied to every agent: ${ov.model}` : "Every agent: its agent's default model"} data-testid="agent-receipt-team-model">
          {ov.model ? shortModel(ov.model) : "default model"}</span>}
        {"variant" in ov && <span className="agp-chip" title="Reasoning level applied to every agent" data-testid="agent-receipt-team-variant">{ov.variant ?? "default level"}</span>}
        {!any && !members.length && !studio && <span className="agp-chip muted" title="Each agent of the system used its own agent, model and reasoning level" data-testid="agent-receipt-team-own">each agent's own</span>}
        {members.length > 0 && (
          <span className="agp-chip" data-testid="agent-receipt-members" title={members.map((m) => `${m.path ? `${m.path} › ` : ""}${m.name ?? m.role ?? m.id ?? "agent"}: ${[m.provider, m.model, m.variant].filter(Boolean).join(" · ") || "default"}${m.read_only ? " (read only)" : ""}`).join("\n")}>
            {members.length} agent{members.length === 1 ? "" : "s"}: {members.length <= 3 && members.every((m) => m.name)
              ? members.map((m) => `${m.name} (${[m.provider, m.model && shortModel(m.model)].filter(Boolean).join(" ") || "default"})`).join(", ")
              : Array.from(new Set(members.map((m) => [m.provider, m.model && shortModel(m.model)].filter(Boolean).join(" ") || "default"))).join(", ")}
          </span>
        )}
        {run?.read_only && <span className="agp-chip muted" title="The team's agents could not change files" data-testid="agent-receipt-read-only">read only</span>}
        {c.instructions && <span className="agp-chip note" title={c.instructions} data-testid="agent-receipt-instructions">+ instructions</span>}
      </span>
    );
  }
  if (FIELDS.every((f) => !c[f])) return null;
  return (
    <span className="agp-receipt" data-testid="agent-receipt" data-team="off">
      {c.provider && <span className="agp-chip" data-testid="agent-receipt-provider">{c.provider}</span>}
      {c.model && <span className="agp-chip mono" title={c.model} data-testid="agent-receipt-model">{shortModel(c.model)}</span>}
      {c.variant && <span className="agp-chip" title="Reasoning level" data-testid="agent-receipt-variant">{c.variant}</span>}
      {c.instructions && <span className="agp-chip note" title={c.instructions} data-testid="agent-receipt-instructions">+ instructions</span>}
    </span>
  );
}

function Summary({ r, feature, features, testid = "agp-effective", showSources = true }: {
  r: Resolved; feature?: string; features?: AgentFeature[]; testid?: string; showSources?: boolean;
}) {
  const sysOn = !!r.value.system_id;
  const { name: systemName, studio } = useSystemName(r.value.system_id);
  const teamRow = (f: Field) => sysOn && f !== "system_id" && f !== "instructions";
  const row = (f: Field, text: string, muted: boolean, src: string | undefined) => (
    <div className="agp-sum-row" key={f} data-testid={`${testid}-${f}`} data-source={src ?? ""} data-value={teamRow(f) ? r.team[f as TeamField] ?? "" : r.value[f] ?? ""}>
      <span className="agp-sum-label">{teamRow(f) ? `${FIELD_LABEL[f]} (team)` : FIELD_LABEL[f]}</span>
      <span className={`agp-sum-value ${muted ? "muted" : ""} ${f === "model" ? "mono" : ""}`} title={f === "instructions" ? r.value.instructions : text}>{text}</span>
      {showSources && <span className={`agp-src src-${src ?? "default"}`}>{sourceLabel(src, feature, features)}</span>}
    </div>
  );
  const plain = (f: Field, dflt: string) => row(f, r.value[f] ? (f === "model" ? shortModel(r.value[f]!) : r.value[f]!) : dflt, !r.value[f], r.source[f]);
  // a team: each agent keeps its own agent, model and level unless one was applied to the whole team
  const tp = r.team.provider;
  const team = (f: TeamField) => {
    if (studio) return row(f, "pinned in the workflow", true, "workflow");
    const v = r.team[f];
    if (v) return row(f, f === "model" ? shortModel(v) : v, false, r.teamSource[f]);
    if (v === "") return row(f, f === "model" ? `${tp}'s default model` : "the model's default", false, r.teamSource[f]);
    // an agent applied to every agent: those that used another one start from its defaults
    if (f !== "provider" && tp) return row(f, `each agent's own if it uses ${tp}, else ${f === "model" ? `${tp}'s default` : "the model's default"}`, true, "agents");
    return row(f, "each agent's own", true, "agents");
  };
  const ins = r.value.instructions;
  return (
    <div className="agp-summary" data-testid={testid} data-system={sysOn ? "on" : "off"}>
      {sysOn && row("system_id", systemName, false, r.source.system_id)}
      {sysOn ? team("provider") : plain("provider", "configured default")}
      {sysOn ? team("model") : plain("model", "the agent's default")}
      {sysOn ? team("variant") : plain("variant", "the model's default")}
      {row("instructions", ins ? ins.split("\n")[0].slice(0, 80) + (ins.length > 80 || ins.includes("\n") ? "…" : "") : "none", !ins, r.source.instructions)}
      {sysOn && studio && (
        <div className="muted small" data-testid={`${testid}-members`}>A Studio workflow runs the agents pinned in its design: no agent, model or level is applied to them.</div>
      )}
      {sysOn && !studio && (
        <div className="muted small" data-testid={`${testid}-members`}>
          {tp ? `Every agent of the system runs ${tp}; ` : "Every agent of the system runs the agent, model and level of its design; "}
          {tp ? "what is not set above is each agent's own (Agents → its design)." : "set an agent here only to apply one to all of them."}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// the layer editor: every field inherits, is cleared, or is set

const INHERIT = "__inherit";
const CUSTOM = "__custom";

function LayerEditor({ config, onChange, inherited, systems, studio, singleOnly, disabled, scope, testid }: {
  config: AgentConfig;
  onChange: (c: AgentConfig) => void;
  /** what the layers below give (for "inherit" labels) */
  inherited: Resolved;
  /** the feature can be answered by an agent system */
  systems: boolean;
  /** … and by an Agent Studio workflow */
  studio: boolean;
  /** the task always runs one agent: no agent system to choose */
  singleOnly?: boolean;
  disabled?: boolean;
  scope: Source;
  testid: string;
}) {
  const global = scope === "global";
  const showSystems = !singleOnly && (systems || global);
  const showStudio = showSystems && (studio || global);
  const provs = useAsync(() => providerList(), ["providers"]);
  const [sysFresh, setSysFresh] = useState(0);
  const teams = useAsync(showSystems ? () => systemList(sysFresh > 0) : null, [showSystems], sysFresh);
  const flows = useAsync(showStudio ? () => workflowList(sysFresh > 0) : null, [showStudio], sysFresh);
  const sysOn = !singleOnly && (config.system_id !== undefined ? !!config.system_id : !!inherited.value.system_id);
  // under a team the agent / model / level fields are overrides for every agent of the team; the global layer's are
  // the app's default agent (single-agent work), never applied to a team's agents
  const teamMode = sysOn && !global;
  const below: Partial<Record<Field, string>> = teamMode ? { ...inherited.team, system_id: inherited.value.system_id, instructions: inherited.value.instructions } : inherited.value;
  const prov = config.provider || (config.provider === undefined ? below.provider : undefined) || null;
  const [listTry, setListTry] = useState(0);
  const models = useAsyncState<ModelList>(prov ? () => providerModels(prov) : null, [prov], listTry);
  const list = models.value;
  // a list that cannot be read is not "loading": a model id can still be typed, or the list read again
  const listErr = prov && !list ? models.error : null;
  const listLoading = !!prov && !list && !listErr;
  // a Studio workflow runs the agents pinned in its design: nothing here is applied to them
  const sysId = config.system_id !== undefined ? config.system_id : inherited.value.system_id;
  const pinned = teamMode && isStudio(sysId);
  // the same agent as below keeps the model and level chosen below it (the server does the same)
  const inheritsModel = config.provider === undefined || (!!config.provider && config.provider === below.provider);
  const model = config.model !== undefined ? config.model || null : inheritsModel ? below.model || null : null;
  const efforts = list ? variantsFor(list, model) : [];
  const [custom, setCustom] = useState(false);
  // a model or level is only saved with the agent it is for: the inherited agent is recorded with it (not under a
  // team without an agent override: its agents may use different agents)
  const bindTo = config.provider || below.provider || null;
  const modelLocked = !bindTo;

  const set = (f: Field, v: string | undefined) => {
    const next: AgentConfig = { ...config };
    if (v === undefined) delete next[f];
    else next[f] = v;
    if (f === "provider" && v !== config.provider) {
      // another agent: a model chosen here was for the previous one
      delete next.model;
      delete next.variant;
      setCustom(false);
    }
    if ((f === "model" || f === "variant") && v && !next.provider && bindTo) next.provider = bindTo;
    if (f === "system_id" && v && !global && (!sysOn || isStudio(v))) {
      // a team keeps each agent's own agent and model: an agent chosen here for a single agent is not applied to all
      delete next.provider;
      delete next.model;
      delete next.variant;
      setCustom(false);
    }
    onChange(next);
  };
  const pickModel = (v: string | undefined) => {
    const next: AgentConfig = { ...config };
    if (v === undefined) delete next.model;
    else next.model = v;
    if (v && !next.provider && bindTo) next.provider = bindTo;
    // a level chosen for another model is dropped (the server does the same; a level the new model lacks would fail)
    if (next.variant !== undefined && v !== config.model && (!list || !variantsFor(list, v || below.model).includes(next.variant))) delete next.variant;
    onChange(next);
  };
  const sel = (f: Field) => (config[f] === undefined ? INHERIT : config[f]);
  const options = [...(teams ?? []), ...(flows ?? [])];
  const inheritLabel = (f: Field, dflt: string) => {
    const v = f === "model" || f === "variant" ? (inheritsModel ? below[f] : undefined) : below[f];
    return `Inherit${v ? `: ${f === "model" ? shortModel(v) : f === "system_id" ? options.find((t) => t.id === v)?.name ?? (v.startsWith("studio:") ? "Studio workflow" : "agent system") : v}` : ` (${dflt})`}`;
  };
  const reset = (f: Field) => config[f] !== undefined && (
    <button type="button" className="link-btn small agp-reset" disabled={disabled} onClick={() => (f === "model" ? (setCustom(false), pickModel(undefined)) : set(f, undefined))}
      title="Use what the layers below give" data-testid={`${testid}-${f}-inherit`}>inherit</button>
  );
  const stateOf = (f: Field) => (config[f] === undefined ? "inherit" : config[f] === "" ? "cleared" : "set");
  const ids = list?.models ?? [];
  const own = "Each agent's own";

  return (
    <div className="agp-editor" data-testid={testid} data-team={teamMode ? "on" : "off"}>
      {showSystems && (
        <div className="agp-field" data-state={stateOf("system_id")}>
          <label className="agp-label" htmlFor={`${testid}-system`}>Agent system</label>
          <select id={`${testid}-system`} value={sel("system_id")} disabled={disabled} data-testid={`${testid}-system_id`}
            onFocus={() => setSysFresh((n) => n + 1)}
            onChange={(e) => set("system_id", e.target.value === INHERIT ? undefined : e.target.value)}>
            <option value={INHERIT}>{inheritLabel("system_id", "a single agent")}</option>
            {!global && <option value="">A single agent (no agent system)</option>}
            {(teams ?? []).map((t) => <option key={t.id} value={t.id}>▣ {t.name} · {t.agents ?? 0} agent{t.agents === 1 ? "" : "s"}</option>)}
            {(flows ?? []).length > 0 && (
              <optgroup label={global ? "Agent Studio workflows (discussions and chats)" : "Agent Studio workflows"}>
                {(flows ?? []).map((t) => <option key={t.id} value={t.id}>◇ {t.name}{t.workspace ? ` · ${t.workspace}` : ""}</option>)}
              </optgroup>
            )}
            {config.system_id && !options.some((t) => t.id === config.system_id) && (
              <option value={config.system_id}>{config.system_id.startsWith("studio:") ? "◇ (saved Studio workflow)" : "▣ (saved agent system)"}</option>
            )}
          </select>
          {reset("system_id")}
        </div>
      )}
      {sysOn && showSystems && (
        <div className="agp-hint small" data-testid={`${testid}-system-note`}>
          {global && isStudio(sysId) ? <>Used by discussions and chats. A Studio workflow runs the agents pinned in its design: no agent,
            model or reasoning level can be applied to them, here or on a feature. The agent below stays the default for single-agent work.</>
            : global ? <>Used by the features an agent system can answer. Its agents keep their own agent, model and reasoning level. The agent
            below stays the default for single-agent work; to apply one to every agent of the system, set it on a feature.</>
            : pinned ? <>A Studio workflow runs the agents pinned in its design: no agent, model or reasoning level can be applied to them here.</>
            : <>The system's agents keep their own agent, model and reasoning level. Set them below only to apply one to every agent of the system.</>}
        </div>
      )}
      {!pinned && (<>
      <div className="agp-field" data-state={stateOf("provider")}>
        <label className="agp-label" htmlFor={`${testid}-provider`}>{global && sysOn ? "Single agent" : "Agent"}</label>
        <select id={`${testid}-provider`} value={sel("provider")} disabled={disabled || !provs} data-testid={`${testid}-provider`}
          onChange={(e) => set("provider", e.target.value === INHERIT ? undefined : e.target.value)}>
          <option value={INHERIT}>{inheritLabel("provider", teamMode ? own.toLowerCase() : "configured default")}</option>
          {!global && <option value="">{teamMode ? own : "The configured default"}</option>}
          {(provs ?? []).map((p) => <option key={p.name} value={p.name} disabled={!p.available}>{p.name}{p.available ? "" : " (not available)"}</option>)}
          {config.provider && provs && !provs.some((p) => p.name === config.provider) && <option value={config.provider}>{config.provider} (not installed)</option>}
        </select>
        {reset("provider")}
      </div>
      <div className="agp-field" data-state={stateOf("model")} data-loading={listLoading ? "1" : undefined}>
        <label className="agp-label" htmlFor={`${testid}-model`}>Model</label>
        {custom ? (
          <input id={`${testid}-model`} className="mono" value={config.model ?? ""} disabled={disabled} placeholder={below.model ?? list?.default_model ?? "model id"}
            onChange={(e) => pickModel(e.target.value.trim())} data-testid={`${testid}-model-input`} />
        ) : (
          <select id={`${testid}-model`} value={sel("model")} data-testid={`${testid}-model`}
            disabled={disabled || listLoading || (modelLocked && !config.model) || (!!list && !list.can_select_model && !config.model)}
            onChange={(e) => {
              if (e.target.value === CUSTOM) { setCustom(true); pickModel(""); return; }
              pickModel(e.target.value === INHERIT ? undefined : e.target.value);
            }}>
            <option value={INHERIT}>{listLoading ? "Loading models…" : inheritLabel("model", teamMode ? own.toLowerCase() : list?.default_model ? shortModel(list.default_model) : "the agent's default")}</option>
            {!global && <option value="">{teamMode && !prov ? own : `The agent's default${list?.default_model ? ` (${shortModel(list.default_model)})` : ""}`}</option>}
            {config.model && !ids.some((m) => m.id === config.model) && <option value={config.model}>{config.model}</option>}
            {ids.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
            {(!list || list.can_select_model) && <option value={CUSTOM}>Other… (type an id)</option>}
          </select>
        )}
        {reset("model")}
      </div>
      {listErr && (
        <div className="agp-hint warn small" data-testid={`${testid}-model-error`}>
          The models of {prov} could not be read ({listErr}).{" "}
          <button type="button" className="link-btn small" disabled={disabled} onClick={() => setListTry((n) => n + 1)} data-testid={`${testid}-model-retry`}>retry</button>
          {!custom && <>{" · "}<button type="button" className="link-btn small" disabled={disabled} onClick={() => { setCustom(true); pickModel(config.model ?? ""); }}
            data-testid={`${testid}-model-manual`}>type an id</button></>}
        </div>
      )}
      {modelLocked && teamMode && (
        <div className="agp-hint small" data-testid={`${testid}-model-locked`}>Choose an agent first to apply one model to every agent of the system.</div>
      )}
      {(efforts.length > 0 || config.variant !== undefined) && (
        <div className="agp-field" data-state={stateOf("variant")}>
          <label className="agp-label" htmlFor={`${testid}-variant`}>Reasoning</label>
          <select id={`${testid}-variant`} value={sel("variant")} disabled={disabled || listLoading || (modelLocked && !config.variant)} data-testid={`${testid}-variant`}
            onChange={(e) => set("variant", e.target.value === INHERIT ? undefined : e.target.value)}>
            <option value={INHERIT}>{inheritLabel("variant", teamMode && !prov ? own.toLowerCase() : list?.default_variant ?? "the model's default")}</option>
            {!global && <option value="">{teamMode && !prov ? own : `The model's default${list?.default_variant ? ` (${list.default_variant})` : ""}`}</option>}
            {efforts.map((v) => <option key={v} value={v}>{v}</option>)}
            {config.variant && !efforts.includes(config.variant) && <option value={config.variant}>{config.variant} (not offered by this model)</option>}
          </select>
          {reset("variant")}
        </div>
      )}
      {below.variant && config.variant === undefined && inheritsModel && config.model === undefined && list && efforts.length > 0 && !efforts.includes(below.variant) && (
        <div className="agp-hint warn small" data-testid={`${testid}-variant-warning`}>The inherited level {below.variant} is not offered by this model: choose one.</div>
      )}
      </>)}
      <div className="agp-field column" data-state={stateOf("instructions")}>
        <div className="agp-field-head">
          <label className="agp-label" htmlFor={`${testid}-instructions`}>Instructions</label>
          <span className="muted small">{config.instructions === undefined
            ? below.instructions ? "inherited (type to replace)" : "none inherited"
            : config.instructions === "" ? "cleared: no extra instructions" : "set here"}</span>
          <span className="spacer" />
          {!global && config.instructions === undefined && below.instructions && (
            <button type="button" className="link-btn small" disabled={disabled} onClick={() => set("instructions", "")} data-testid={`${testid}-instructions-clear`}>clear</button>
          )}
          {reset("instructions")}
        </div>
        <textarea id={`${testid}-instructions`} rows={3} value={config.instructions ?? ""} disabled={disabled} data-testid={`${testid}-instructions`}
          placeholder={below.instructions && config.instructions === undefined ? below.instructions : "Extra instructions added to every prompt (optional)"}
          onChange={(e) => set("instructions", e.target.value)} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// the picker: a compact button with the effective choice, the editor in a popover

function useKnownChoices(on: boolean): KnownChoices {
  const provs = useAsync(on ? () => providerList() : null, [on]);
  const teams = useAsync(on ? () => systemList() : null, [on]);
  const flows = useAsync(on ? () => workflowList() : null, [on]);
  return { providers: provs?.filter((x) => x.available).map((x) => x.name), teams: teams?.map((t) => t.id), workflows: flows?.map((t) => t.id) };
}

/** The agent for one action: shows what will run and where it comes from; changes apply to this action only
 * (`onChange`), or can be saved as the default of the session, the feature or the project; the session's own layer
 * can be edited and reset. Preferences are read only once the picker is on screen (hidden copies in repeated lists
 * cost nothing). `singleOnly`: the action always runs one agent (no agent system, not even an inherited one). */
export function AgentPicker({ feature, project, sessionId, value, onChange, disabled, singleOnly = false, base }: {
  feature: string;
  project?: string;
  sessionId?: string | null;
  value?: AgentConfig;
  onChange: (v: AgentConfig) => void;
  disabled?: boolean;
  singleOnly?: boolean;
  /** the work has settings of its own over the preferences (a single agent): what the action is chosen over —
   *  `config`, its effective agent, `source` (where it comes from: one for all fields or per field), `configured`
   *  (what a cleared agent runs with), `label` ("Uses …" when nothing is changed), and `overrides`: the fields its
   *  own settings set, which win over any preference layer — a choice of them saved as a default is kept for the
   *  next action (saving it changes the preference, not what this work runs with), named with `owner`. Without it:
   *  the preferences. */
  base?: { config: AgentConfig; source?: string | Partial<Record<Field, string>>; configured?: string; label?: string;
    overrides?: Field[]; owner?: string };
}) {
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(false);
  const [loaded, setLoaded] = useState<{ key: string; p: AgentPreferences } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<AgentScope | null>(null);
  const [note, setNote] = useState<string | null>(null);
  // the choice the note "kept for the next action" is about: once it is reset or used (another value), the note goes
  const [keptFor, setKeptFor] = useState<AgentConfig | undefined | null>(null);
  const [sessDraft, setSessDraft] = useState<AgentConfig | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number; maxHeight: number } | null>(null);
  const gen = useGeneration();
  const proj = project ?? undefined;
  const ws = getWorkspace();
  const key = prefKey(ws, feature, proj, sessionId);
  // (never what was read for another workspace, feature or session)
  const prefs = loaded?.key === key ? loaded.p : null;
  const keyRef = useRef(key);
  keyRef.current = key;

  useEffect(() => {
    if (seen || !btn.current) return;
    if (typeof IntersectionObserver === "undefined") { setSeen(true); return; }
    const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) setSeen(true); });
    io.observe(btn.current);
    return () => io.disconnect();
  }, [seen]);
  useEffect(() => {
    if (!seen && !open) return;
    let live = true;
    loadAgentPreferences(feature, proj, sessionId, false, ws).then((p) => { if (live) { setLoaded({ key, p }); setErr(null); } })
      .catch((e) => { if (live) setErr((e as ApiError).message); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seen, open, key, gen]);
  useEffect(() => { setSessDraft(null); }, [key]);

  useLayoutEffect(() => {
    if (!open || !btn.current) return;
    const place = () => {
      const b = btn.current;
      if (!b) return;
      const r = b.getBoundingClientRect();
      const m = 8;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const w = Math.min(380, vw - 2 * m);
      const content = pop.current?.scrollHeight ?? 420;
      const below = vh - r.bottom - 4 - m;
      const above = r.top - 4 - m;
      const down = below >= Math.min(content, 560) || below >= above;
      const maxHeight = Math.max(120, Math.min(560, down ? below : above, vh - 2 * m));
      const h = Math.min(content, maxHeight);
      const top = Math.max(m, down ? Math.min(r.bottom + 4, vh - m - h) : r.top - 4 - h);
      const left = Math.max(m, Math.min(r.left, vw - w - m));
      setPos((o) => (o && o.top === top && o.left === left && o.maxHeight === maxHeight ? o : { top, left, maxHeight }));
    };
    place();
    const close = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!pop.current?.contains(t) && !btn.current?.contains(t)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); btn.current?.focus(); } };
    // the content (a loaded list, a hint) and the page (scrolling, resizing) move it
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => place());
    if (pop.current) ro?.observe(pop.current);
    if (pop.current?.firstElementChild) Array.from(pop.current.children).forEach((c) => ro?.observe(c));
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      ro?.disconnect();
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc, true);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, prefs, sessDraft !== null]);

  const action = value ?? {};
  const overridden = !isEmpty(action);
  const featureInfo = (prefs?.features ?? AGENT_FEATURES).find((f) => f.id === feature);
  const baseBelow = base ? resolvedOf(base.config, base.source ?? "target") : null;
  const r = resolveAction(prefs, feature, action, singleOnly, baseBelow ? { below: baseBelow, configured: base?.configured } : undefined);
  const below = baseBelow ?? fromServer(prefs, singleOnly);
  const known = useKnownChoices(open && sessDraft !== null);
  const { name: teamName, studio: pinned } = useSystemName(r.value.system_id);
  const scopes: AgentScope[] = [...(sessionId ? ["session" as const] : []), "feature", ...((prefs?.project || proj) ? ["project" as const] : [])];

  const writeLayer = async (scope: AgentScope, config: AgentConfig, done: string) => {
    if (!prefs || busy !== null) return false;
    if ((getWorkspace() ?? "") !== (ws ?? "")) { setLoaded(null); setErr("The workspace changed: check the choice again."); return false; }
    const k = key;
    // the answer belongs to the workspace, feature and session it was saved for: the picker may show others by then
    const still = () => keyRef.current === k && (getWorkspace() ?? "") === (ws ?? "");
    setBusy(scope);
    setErr(null);
    setNote(null);
    setKeptFor(null);
    try {
      const p = await saveAgentPreferences(scope, config, feature, proj ?? (prefs.project || undefined), sessionId, ws);
      if (!still()) return false;
      setLoaded({ key: k, p });
      setNote(done);
      return true;
    } catch (e) {
      if (still()) setErr((e as ApiError).message);
      return false;
    } finally {
      setBusy(null);
    }
  };
  const wins = (base?.overrides ?? []).filter((f) => (r.value[f] || "") !== (base?.config[f] || ""));
  const saveAs = async (scope: AgentScope) => {
    if (!prefs) return;
    const name = scope === "feature" ? featureInfo?.label ?? feature : `this ${scope}`;
    // a field the work's own settings set still wins over the saved default: a choice that differs from them there
    // stays for the next action (one that matches them changes nothing this work runs with: it is done)
    const done = wins.length
      ? `Saved as the default for ${name}. ${base?.owner ?? "This work"}'s own ${wins.map((f) => FIELD_LABEL[f].toLowerCase()).join(", ")} still ${wins.length === 1 ? "wins" : "win"} over it, so your choice is kept for the next action.`
      : `Saved as the default for ${name}.`;
    const sent = value;
    if (!(await writeLayer(scope, overlayLayer(prefs.layers[scope], action), done))) return;
    if (wins.length) setKeptFor(sent); else onChange({});
  };
  const sessLayer = prefs?.layers.session ?? {};
  useEffect(() => {
    if (keptFor !== null && (value !== keptFor || !wins.length)) { setKeptFor(null); setNote(null); }
  }, [value, keptFor, wins.length]);

  const label = r.value.system_id ? [`${pinned ? "◇" : "▣"} ${teamName}`, r.team.provider, r.team.model && shortModel(r.team.model), r.team.variant].filter(Boolean).join(" · ") : [r.value.provider ?? (prefs ? "default agent" : "agent"), r.value.model && shortModel(r.value.model), r.value.variant].filter(Boolean).join(" · ");
  return (
    <span className="agp-picker" data-testid="agent-picker" data-feature={feature} data-single={singleOnly ? "1" : undefined}>
      <button ref={btn} type="button" className={`agp-picker-btn ${overridden ? "overridden" : ""} ${open ? "open" : ""}`} disabled={disabled}
        onClick={() => { setSeen(true); setOpen((o) => !o); }} aria-expanded={open} aria-haspopup="dialog" data-testid="agent-picker-button"
        title={overridden ? "Agent for this action (changed here)" : `Agent for this action (from ${base?.label ?? "your preferences"})`}>
        <span className="agp-picker-label">{label}</span>
        {!r.value.system_id && r.value.instructions && <span className="agp-dot" title="With extra instructions">✎</span>}
        {overridden && <span className="agp-dot changed" title="Changed for this action">•</span>}
        <span aria-hidden="true" className="agp-caret">▾</span>
      </button>
      {open && (
        <div ref={pop} className="agp-popover" role="dialog" aria-label="Agent for this action" data-testid="agent-picker-popover"
          style={pos ? { top: pos.top, left: pos.left, maxHeight: pos.maxHeight } : { visibility: "hidden" }}>
          <div className="agp-pop-head">
            <b>Agent for this action</b>
            <span className="muted small">{featureInfo?.label ?? feature}</span>
            <span className="spacer" />
            {overridden && <button type="button" className="link-btn small" disabled={busy !== null} onClick={() => onChange({})} data-testid="agent-picker-reset" title={`Use ${base?.label ?? "your preferences"}`}>use {base ? "settings" : "preferences"}</button>}
          </div>
          {err && <div className="error-text small" role="alert" data-testid="agent-picker-error">{err}</div>}
          {!prefs && !err && <div className="muted small" data-testid="agent-picker-loading">Loading…</div>}
          <Summary r={r} feature={feature} features={prefs?.features} testid="agent-picker-effective" />
          <LayerEditor config={action} onChange={(c) => { setNote(null); onChange(c); }} inherited={below} systems={featureInfo?.systems ?? false}
            studio={STUDIO_FEATURES.includes(feature)} singleOnly={singleOnly} disabled={disabled || !prefs || busy !== null} scope="action" testid="agent-picker-edit" />
          <div className="agp-pop-foot">
            <span className="muted small">{overridden ? "Only this action. Keep it as the default for:" : `Uses ${base?.label ?? "your preferences"}.`}</span>
            {overridden && scopes.map((s) => (
              <button key={s} type="button" className="btn small" disabled={!prefs || busy !== null || (s === "session" && sessDraft !== null)} onClick={() => void saveAs(s)} data-testid={`agent-picker-save-${s}`}
                title={s === "session" && sessDraft !== null ? "Save or cancel the session's own settings below first" : `Save these choices in the ${s} layer: later actions use them too`}>
                {busy === s ? "Saving…" : s === "feature" ? featureInfo?.label ?? "this feature" : `this ${s}`}
              </button>
            ))}
          </div>
          {sessionId && prefs && (
            <div className="agp-session" data-testid="agent-picker-session">
              <div className="agp-layer small">
                <span className="agp-layer-name">This session</span>
                {isEmpty(sessLayer) ? <span className="muted" data-testid="agent-picker-session-empty">inherits everything</span> : <LayerChips layer={sessLayer} />}
                <span className="spacer" />
                {sessDraft === null && (
                  <button type="button" className="link-btn small" disabled={busy !== null} onClick={() => { setNote(null); setSessDraft(sessLayer); }}
                    data-testid="agent-picker-session-edit">edit</button>
                )}
                {!isEmpty(sessLayer) && (
                  <button type="button" className="link-btn small" disabled={busy !== null} data-testid="agent-picker-session-reset"
                    onClick={() => void writeLayer("session", {}, "This session inherits everything again.").then((ok) => { if (ok) setSessDraft(null); })}>reset</button>
                )}
              </div>
              {sessDraft !== null && (
                <>
                  <LayerEditor config={sessDraft} onChange={setSessDraft} inherited={resolveDraft(prefs, feature, { upTo: "session", ...known, singleOnly })}
                    systems={featureInfo?.systems ?? false} studio={STUDIO_FEATURES.includes(feature)} singleOnly={singleOnly} disabled={busy !== null}
                    scope="session" testid="agent-picker-session-layer" />
                  <div className="row small">
                    <span className="spacer" />
                    <button type="button" className="btn small" disabled={busy !== null} onClick={() => setSessDraft(null)} data-testid="agent-picker-session-cancel">Cancel</button>
                    <button type="button" className="btn small primary" disabled={busy !== null} data-testid="agent-picker-session-save"
                      onClick={() => void writeLayer("session", sessDraft, "Saved for this session.").then((ok) => { if (ok) setSessDraft(null); })}>
                      {busy === "session" ? "Saving…" : "Save for this session"}</button>
                  </div>
                </>
              )}
            </div>
          )}
          {note && <div className="small agp-note" data-testid="agent-picker-note">{note}</div>}
          {prefs && <Layers prefs={prefs} feature={feature} />}
        </div>
      )}
    </span>
  );
}

function LayerChips({ layer }: { layer: AgentConfig }) {
  return (
    <>
      {FIELDS.filter((f) => layer[f] !== undefined).map((f) => (
        <span key={f} className="agp-chip" title={layer[f]}>{FIELD_LABEL[f].toLowerCase()}: {layer[f] === "" ? "cleared" : f === "instructions" ? "set" : layer[f]}</span>
      ))}
    </>
  );
}

/** Every saved layer of the preferences as it is (where a value comes from). */
function Layers({ prefs, feature }: { prefs: AgentPreferences; feature: string }) {
  const shown = SCOPES.filter((s) => s !== "session" || !isEmpty(prefs.layers.session));
  return (
    <details className="agp-layers" data-testid="agent-layers">
      <summary className="small">Inspect sources</summary>
      {shown.map((s) => (
        <div key={s} className="agp-layer small" data-testid={`agent-layer-${s}`}>
          <span className="agp-layer-name">{sourceLabel(s, feature, prefs.features)}</span>
          {isEmpty(prefs.layers[s]) ? <span className="muted">inherits everything</span> : <LayerChips layer={prefs.layers[s]} />}
        </div>
      ))}
    </details>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// the account dialog: every feature, every layer

/** Account settings: the agent each feature uses, for everything, per feature and per project (and per session when
 * opened for one), with what applies and where each value comes from. */
export default function AgentPreferencesDialog({ onClose, feature: initialFeature = "discussion", project: initialProject, sessionId }: {
  onClose: () => void;
  feature?: string;
  project?: string | null;
  sessionId?: string | null;
}) {
  const [feature, setFeature] = useState(initialFeature);
  const ws = getWorkspace();
  const project = initialProject ?? ws;
  const [scope, setScope] = useState<AgentScope>("feature");
  const key = prefKey(ws, feature, project, sessionId);
  const [loaded, setLoaded] = useState<{ key: string; p: AgentPreferences } | null>(null);
  // the draft belongs to one workspace, feature and layer: another one starts from what is saved there
  const [draft, setDraftState] = useState<{ key: string; config: AgentConfig; dirty: boolean } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [, setTick] = useState(0);

  const prefs = loaded?.key === key ? loaded.p : null;
  const draftKey = `${key}#${scope}`;
  const draftKeyRef = useRef(draftKey);
  draftKeyRef.current = draftKey;
  const mine = draft?.key === draftKey ? draft : null;
  const config = mine?.config ?? prefs?.layers[scope] ?? {};
  const dirty = !!prefs && !!mine?.dirty;

  useEffect(() => {
    let live = true;
    setErr(null);
    loadAgentPreferences(feature, project, sessionId, true, ws).then((p) => { if (live) setLoaded({ key, p }); })
      .catch((e) => { if (live) setErr((e as ApiError).message); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    // another workspace while the dialog is open: show (and save) that one's preferences, never the earlier ones
    const check = () => { if ((getWorkspace() ?? "") !== (ws ?? "")) setTick((n) => n + 1); };
    window.addEventListener("focus", check);
    document.addEventListener("pointerdown", check, true);
    return () => { window.removeEventListener("focus", check); document.removeEventListener("pointerdown", check, true); };
  }, [ws]);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape" && !(e.target as HTMLElement)?.closest?.(".agp-popover")) onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const features = prefs?.features ?? AGENT_FEATURES;
  const info = features.find((f) => f.id === feature);
  const proj = prefs ? prefs.project || null : project;
  const scopes: AgentScope[] = ["global", "feature", ...(proj ? ["project" as const] : []), ...(sessionId ? ["session" as const] : [])];
  const known = useKnownChoices(true);
  const inherited = prefs ? resolveDraft(prefs, feature, { upTo: scope, ...known }) : fromServer(null);
  // unchanged: what the server resolved; a draft: the same rules over the saved layers
  const effective = !prefs || !dirty ? fromServer(prefs) : resolveDraft(prefs, feature, { replace: { scope, config }, ...known });

  const write = async (next: AgentConfig, what: string) => {
    if (!prefs || busy) return;
    if ((getWorkspace() ?? "") !== (ws ?? "")) { setTick((n) => n + 1); return; } // (reloads for the active one)
    const k = key, dk = draftKey, s = scope;
    const still = () => draftKeyRef.current === dk && (getWorkspace() ?? "") === (ws ?? "");
    setBusy(true);
    setErr(null);
    setSaved(null);
    try {
      const p = await saveAgentPreferences(s, next, feature, proj, sessionId, ws);
      setLoaded((o) => (still() || o?.key === k ? { key: k, p } : o));
      if (!still()) return; // (another layer is shown by now: its draft stays)
      setDraftState({ key: dk, config: p.layers[s], dirty: false });
      setSaved(what);
    } catch (e) {
      if (still()) setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const scopeName = (s: AgentScope) => s === "global" ? "All features" : s === "feature" ? info?.label ?? feature : s === "project" ? "This project" : "This session";
  const scopeAbout = scope === "global" ? "The default for every feature (the same as Default agent and model). Features, projects and sessions can override each field."
    : scope === "feature" ? `Only for ${info?.label ?? feature}, in every project.`
    : scope === "project" ? `Only for ${info?.label ?? feature} in project ${proj}.` : "Only for this session.";
  const layerCount = (s: AgentScope) => prefs ? FIELDS.filter((f) => prefs.layers[s][f] !== undefined).length : 0;
  const scopeShown = scopes.includes(scope) ? scope : "feature";
  useEffect(() => { if (scopeShown !== scope) setScope(scopeShown); }, [scopeShown, scope]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal wide agp-dialog" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Agent preferences" data-testid="agent-preferences-dialog"
        aria-busy={busy || !prefs}>
        <div className="modal-head"><span>Agent preferences</span><button className="icon-btn" onClick={onClose} aria-label="Close" data-testid="agent-preferences-close">×</button></div>
        <div className="muted small">Choose the agent, model, reasoning level and extra instructions each feature uses. Every field inherits from the
          layer below (all features → feature → project → session) until you set it; an action can still choose another for itself.</div>
        <div className="agp-body">
          <nav className="agp-features" aria-label="Features" data-testid="agent-preferences-features">
            {features.map((f) => {
              const n = prefs && f.id === feature ? layerCount("feature") + layerCount("project") : 0;
              return (
                <button key={f.id} type="button" className={`agp-feature ${f.id === feature ? "selected" : ""}`} aria-current={f.id === feature} disabled={busy}
                  onClick={() => { if (f.id !== feature) { setFeature(f.id); setSaved(null); } }} data-testid={`agent-pref-feature-${f.id}`}>
                  <span>{f.label}</span>
                  {f.systems && <span className="agp-sys-mark" title="Can be answered by an agent system">▣</span>}
                  {n > 0 && <span className="agp-count" title="Fields set for this feature">{n}</span>}
                </button>
              );
            })}
          </nav>
          <section className="agp-main">
            <div className="agp-scopes" role="tablist" aria-label="Layer" data-testid="agent-preferences-scopes">
              {scopes.map((s) => (
                <button key={s} type="button" role="tab" aria-selected={s === scope} className={`agp-scope ${s === scope ? "active" : ""}`} disabled={busy}
                  onClick={() => { setScope(s); setSaved(null); }} data-testid={`agent-pref-scope-${s}`}>
                  {scopeName(s)}{layerCount(s) > 0 && <span className="agp-count">{layerCount(s)}</span>}
                </button>
              ))}
            </div>
            <div className="muted small agp-about">{scopeAbout}</div>
            {err && <div className="error-text small" role="alert" data-testid="agent-preferences-error">{err}</div>}
            {!prefs && !err && <div className="muted small" data-testid="agent-preferences-loading">Loading…</div>}
            {prefs && (
              <>
                <LayerEditor key={draftKey} config={config} onChange={(c) => { setDraftState({ key: draftKey, config: c, dirty: true }); setSaved(null); }} inherited={inherited}
                  systems={info?.systems ?? false} studio={STUDIO_FEATURES.includes(feature)} disabled={busy} scope={scope} testid="agent-pref-edit" />
                <div className="agp-effective-box">
                  <div className="agp-box-head small"><b>Effective for {info?.label ?? feature}</b>{dirty && <span className="chip warn">not saved</span>}</div>
                  <Summary r={effective} feature={feature} features={features} testid="agent-pref-effective" />
                  <Layers prefs={prefs} feature={feature} />
                </div>
              </>
            )}
          </section>
        </div>
        {saved && <div className="small agp-note" data-testid="agent-preferences-saved">{saved}</div>}
        <div className="row">
          <button className="btn" disabled={busy || !prefs || (isEmpty(prefs.layers[scope]) && isEmpty(config))} onClick={() => void write({}, `${scopeName(scope)}: everything inherits again.`)}
            title="Forget every field of this layer: it inherits everything" data-testid="agent-pref-reset-layer">Reset {scopeName(scope).toLowerCase()}</button>
          <span className="spacer" />
          {dirty && <button className="btn" disabled={busy} onClick={() => setDraftState(null)} data-testid="agent-pref-discard">Discard changes</button>}
          <button className="btn" onClick={onClose}>Close</button>
          <button className="btn primary" disabled={busy || !dirty} onClick={() => void write(config, `Saved for ${scopeName(scope).toLowerCase()}.`)} data-testid="agent-pref-save">
            {busy ? "Saving…" : "Save"}</button>
        </div>
      </div>
    </div>
  );
}
