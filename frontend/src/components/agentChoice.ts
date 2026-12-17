import type { AgentConfig } from "./AgentPreferences";
import type { ModelChoiceValue } from "./ModelChoice";

/** A composer with both the model menu (ModelChoice, `model_choice`) and the agent button (AgentPicker, `agent_config`)
 * keeps a single choice of agent / model: picking one in either clears it in the other (the server refuses both, so
 * that neither is silently ignored). The agent button's extra instructions stay with either. */
const MODEL_FIELDS = ["provider", "model", "variant"] as const;

export const picksModel = (c: AgentConfig) => MODEL_FIELDS.some((f) => c[f] !== undefined);

export const withoutModel = (c: AgentConfig): AgentConfig => {
  const next = { ...c };
  for (const f of MODEL_FIELDS) delete next[f];
  return next;
};

/** The two onChange handlers of such a composer. */
export function syncedChoice(setModelChoice: (v: ModelChoiceValue | null) => void, setAgentCfg: (f: (c: AgentConfig) => AgentConfig) => void) {
  return {
    onModelChoice: (v: ModelChoiceValue | null) => {
      setModelChoice(v);
      if (v) setAgentCfg((c) => (picksModel(c) ? withoutModel(c) : c));
    },
    onAgentConfig: (c: AgentConfig) => {
      setAgentCfg(() => c);
      if (picksModel(c)) setModelChoice(null);
    },
  };
}

/** A request's agent_config: none when nothing is chosen. */
export const agentConfigOf = (c: AgentConfig) => (Object.keys(c).length ? c : undefined);
