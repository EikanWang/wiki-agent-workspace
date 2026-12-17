import { AgentPicker, AgentReceipt, type AgentConfig } from "./AgentPreferences";

/** Who does a Repo Insights / AI Radar task: the model endpoint, or the app's agent on the agent preferences
 * (Analysis; the schedule's work uses Background tasks, one agent) with what the task sets for itself. */

export interface TaskModel {
  mode: "api" | "agent"; provider: string | null; model: string | null; variant: string | null;
  system_id?: string | null; instructions?: string | null;
}
/** what ran: task → configuration (the endpoint's model, or the agent's) */
export type AgentConfigs = Record<string, (AgentConfig & { mode?: "api" | "agent"; feature?: string; base_url?: string }) | null>;

const FIELDS = ["provider", "model", "variant", "system_id", "instructions"] as const;

// null / missing: the agent preferences say; "": cleared on purpose (one agent rather than the preferences' team, the
// agent's default model, no instructions) — kept both ways
export const taskAgent = (m: TaskModel | undefined): AgentConfig =>
  Object.fromEntries(FIELDS.filter((k) => typeof m?.[k] === "string").map((k) => [k, m![k] as string])) as AgentConfig;
export const agentTask = (c: AgentConfig | null | undefined): TaskModel => ({
  mode: "agent", provider: c?.provider ?? null, model: c?.model ?? null, variant: c?.variant ?? null,
  system_id: c?.system_id ?? null, instructions: c?.instructions ?? null,
});
export const API_TASK: TaskModel = { mode: "api", provider: null, model: null, variant: null, system_id: null, instructions: null };
export const hasAgent = (c: AgentConfig | null | undefined) => !!c && FIELDS.some((k) => typeof c[k] === "string");

/** in words: who does a task */
export function whoDoes(m: TaskModel | undefined, endpointModel: string) {
  if (!m || m.mode === "api") return `model endpoint (${endpointModel})`;
  const own = [m.provider, m.model, m.variant].filter(Boolean).join(" · ");
  const team = m.system_id ? " · team" : m.system_id === "" ? " · one agent" : "";
  return `the app's agent (${own || "agent preferences"}${team}${m.instructions ? " · + instructions" : ""})`;
}

/** The task's own agent choice over the Analysis preferences. */
export function TaskAgentPicker({ value, onChange }: { value: TaskModel; onChange: (m: TaskModel) => void }) {
  return (
    <span className="row nowrap small" data-testid="insights-task-agent">
      <AgentPicker feature="analysis" value={taskAgent(value)} onChange={(c) => onChange(agentTask(c))} />
      {value.system_id && <span className="muted" title="Scheduled runs are background tasks: one agent, no team">(scheduled runs: one agent)</span>}
    </span>
  );
}

/** The agent of one run (empty: as the settings say). A choice here runs every task of the run on the agent. */
export function RunAgentPicker({ value, onChange }: { value: AgentConfig; onChange: (c: AgentConfig) => void }) {
  return (
    <span className="row nowrap small" title="The agent for this run only; leave it as it is to use the settings (Who does each task)"
      data-testid="insights-run-agent">
      <AgentPicker feature="analysis" value={value} onChange={onChange} />
      {hasAgent(value) && <button className="btn small" onClick={() => onChange({})} data-testid="insights-run-agent-reset">as in the settings</button>}
    </span>
  );
}

/** What each task of a run, a summary or a report ran with. */
export function TaskAgents({ configs, labels = {} }: { configs?: AgentConfigs | null; labels?: Record<string, string> }) {
  const rows = Object.entries(configs ?? {}).filter(([, c]) => c);
  if (!rows.length) return null;
  return (
    <details className="small muted insights-agents" data-testid="insights-agents">
      <summary>Made by {rows.some(([, c]) => c!.mode === "agent") ? "the app's agent" : "the model endpoint"}</summary>
      <ul>
        {rows.map(([task, c]) => (
          <li key={task} data-testid="insights-agent-row" data-task={task}>
            {labels[task] ?? task}: {c!.mode === "api"
              ? <span data-testid="insights-agent-endpoint">model endpoint ({c!.model})</span>
              : <>{c!.feature === "background" && <span title="Background tasks preferences">scheduled · </span>}<AgentReceipt config={c} /></>}
          </li>
        ))}
      </ul>
    </details>
  );
}
