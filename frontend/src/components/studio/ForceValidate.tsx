/* Task Forces → Validate: the saved task force to check (a force never saved has nothing to run yet), then the
   shared Validate & Improve panel about it (its view and unsent text are kept per force). */
import { usePersistentState } from "../../persist";
import ValidatePanel from "../validate/ValidatePanel";
import type { Force } from "./forceApi";

export function ForceValidate({ store, project, forces, shown, onApplied }: { store: string; project: string; forces: Force[]; shown: boolean; onApplied: () => void }) {
  const saved = forces.filter((f) => f.version > 0);
  const [chosen, setChosen] = usePersistentState<string | null>(`validate.force.${store}|${project}`, null);
  const force = saved.find((f) => f.id === chosen) ?? saved[0] ?? null;
  if (!force) return <div className="agentsys-empty as-start" data-testid="as-force-validate-empty">
    <strong>No task force to validate yet</strong>
    <span className="muted">Save a task force in the Designer, then check it here against real cases.</span>
  </div>;
  return <div className="vi-host" data-testid="as-force-validate" data-force={force.id}>
    <label className="small vi-host-pick">Task force{" "}
      <select value={force.id} onChange={(e) => setChosen(e.target.value)} data-testid="as-force-validate-pick" aria-label="Task force to validate">
        {saved.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
      </select>
    </label>
    <ValidatePanel key={force.id} target={{ kind: "task-force", store, project, force: force.id, name: force.name }} shown={shown} test="as-force-vi" onApplied={onApplied} />
  </div>;
}
