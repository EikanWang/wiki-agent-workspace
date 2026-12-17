/* The agent CLI, model, reasoning level and instructions that answer a New Project / Agent conversation or a Task Force
   idea discussion: the action's own choice (AgentPicker, feature "studio") over the Studio agent preferences, fixed
   when the conversation is created. Only the CLIs this host enables for Studio can answer. */
import { useEffect, useState } from "react";
import { getWorkspace } from "../../api";
import { type AgentConfig, type AgentPreferences, loadAgentPreferences, resolveAction, useGeneration } from "../AgentPreferences";

export interface StudioAgent { provider: string; model: string; variant: string; instructions: string; ok: boolean; problem: string | null }

/** What a new conversation would be answered with (`ok`: by a CLI of `providers`), read from the preferences. */
export function useStudioAgent(action: AgentConfig, providers: string[] | undefined): StudioAgent {
  const [loaded, setLoaded] = useState<{ key: string; p: AgentPreferences | null } | null>(null);
  // the same preferences as the AgentPicker beside it: read again whenever they change anywhere (the generation)
  const gen = useGeneration();
  const ws = getWorkspace();
  const key = `${ws ?? ""}|${gen}`;
  useEffect(() => {
    let live = true;
    loadAgentPreferences("studio", null, null, false, ws).then((p) => { if (live) setLoaded({ key, p }); })
      .catch(() => { if (live) setLoaded({ key, p: null }); });
    return () => { live = false; };
  }, [key, ws]);
  // (never what was read before the preferences changed: Start waits for the read the picker shows)
  const current = loaded?.key === key ? loaded : null;
  const prefs = current?.p ?? null;
  const failed = !!current && !current.p;
  const v = prefs ? resolveAction(prefs, "studio", action).value : failed ? action : {};
  const provider = v.provider ?? "";
  const ok = !!provider && !!providers?.includes(provider);
  const problem = !prefs && !failed ? null
    : !provider ? "Choose the agent CLI that answers."
      : !ok ? `${provider} cannot answer in Studio on this host: choose another agent.` : null;
  return { provider, model: v.model ?? "", variant: v.variant ?? "", instructions: v.instructions ?? "", ok, problem };
}

/** "provider · model · Reasoning: level", as the conversation and its list name who answers. */
export const answeringWith = (t: { provider: string; model: string; variant?: string }) =>
  [t.provider, t.model, t.variant && `Reasoning: ${t.variant}`].filter(Boolean).join(" · ");
