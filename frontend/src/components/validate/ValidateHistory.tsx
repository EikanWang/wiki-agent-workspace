/* Validate & Improve → History: every evaluation, session, case change, apply and scheduled check of the target
   (newest first), and the schedule itself. A scheduled check never applies anything: it only evaluates or proposes,
   and is skipped when a session is under way, nothing can run, or nothing changed since the last one. */
import { useEffect, useState } from "react";
import { AgentReceipt } from "../AgentPreferences";
import { errText } from "../studio/common";
import { type HistoryEntry, MAX_ITERATIONS, type Schedule, agentSources, sourcesText, when } from "./validateApi";
import { useVi } from "./ValidateParts";

const KIND_LABEL: Record<HistoryEntry["kind"], string> = { session: "Session", applied: "Applied", case: "Case", schedule: "Schedule", stale: "Out of date" };

export function ValidateHistory({ active }: { active: boolean }) {
  const { c, target, ticks, go, test, openSession } = useVi();
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!active && entries) return;
    let on = true;
    c.history(target.id).then((l) => { if (on) { setEntries(l); setError(null); } }).catch((e) => { if (on) setError(errText(e)); });
    return () => { on = false; };
  }, [c, target.id, ticks.history, ticks.session, active]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="vi-history">
    <ScheduleForm />
    {error && <div className="small error-text" role="alert">The history could not be read — {error}</div>}
    {entries?.length === 0 && <div className="agentsys-empty small muted" data-testid={`${test}-history-empty`}>Nothing yet. Evaluations, fix attempts and applied candidates are listed here.</div>}
    <ul className="vi-history-list" data-testid={`${test}-history`}>{entries?.map((h, i) => <li key={i} className="small" data-testid={`${test}-history-entry`} data-kind={h.kind}>
      <span className="muted">{when(h.at)}</span> <span className={`vi-badge vi-h-${h.kind}`}>{KIND_LABEL[h.kind] ?? h.kind}</span> {h.summary}
      {h.version && <span className="muted"> · <code>{h.version}</code></span>}
      {h.sessionId && <button className="link-btn small" onClick={() => void openSession(h.sessionId!)} data-testid={`${test}-history-session`}>session</button>}
      {h.candidateId && <button className="link-btn small" onClick={() => go("improve", { candidate: h.candidateId })} data-testid={`${test}-history-candidate`}>candidate</button>}
      {h.caseId && <button className="link-btn small" onClick={() => go("cases", { case: h.caseId })} data-testid={`${test}-history-case`}>case</button>}
    </li>)}</ul>
  </div>;
}

function ScheduleForm() {
  const { c, target, act, busy, readOnly, test } = useVi();
  const cur = target.schedule;
  const [d, setD] = useState<Pick<Schedule, "enabled" | "everyHours" | "mode" | "maxIterations">>(() => ({
    enabled: cur?.enabled ?? true, everyHours: cur?.everyHours ?? 24, mode: cur?.mode ?? "evaluate", maxIterations: cur?.maxIterations ?? 3,
  }));
  const [open, setOpen] = useState(false);
  const save = () => {
    const body = { enabled: d.enabled, everyHours: d.everyHours, mode: d.mode, ...(d.mode === "autopilot" ? { maxIterations: d.maxIterations } : {}) };
    void act("Save schedule", (rid) => c.setSchedule(target.id, body, rid), ["target"], body).then((r) => { if (r) setOpen(false); });
  };
  return <div className="vi-schedule" data-testid={`${test}-schedule`} data-enabled={cur?.enabled ? "true" : "false"}>
    <div className="as-row small">
      <b>Scheduled checks</b>
      <span className="muted">{cur ? `${cur.enabled ? "" : "paused · "}every ${cur.everyHours} h · ${cur.mode}${cur.nextAt && cur.enabled ? ` · next ${when(cur.nextAt)}` : ""}${cur.lastAt ? ` · last ${when(cur.lastAt)}` : ""}${cur.lastSkip ? ` · last skipped: ${cur.lastSkip}` : ""}`
        : "none"}</span>
      <span className="spacer" />
      <button className="btn small" disabled={!!readOnly} aria-expanded={open} onClick={() => setOpen(!open)} data-testid={`${test}-schedule-edit`}>{cur ? "Change" : "Schedule…"}</button>
      {cur && <button className="btn small" disabled={!!readOnly || !!busy} onClick={() => void act("Remove schedule", () => c.clearSchedule(target.id), ["target"])} data-testid={`${test}-schedule-remove`}>Remove</button>}
    </div>
    {cur && !open && <ScheduleAgent />}
    {open && <form className="vi-form" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <div className="small muted">A scheduled check never applies anything: it only evaluates or proposes a candidate for you to review.</div>
      <ScheduleAgent />
      <div className="as-row small">
        <label><input type="checkbox" checked={d.enabled} onChange={(e) => setD({ ...d, enabled: e.target.checked })} data-testid={`${test}-schedule-enabled`} /> On</label>
        <label>Every <input type="number" min={1} max={720} value={d.everyHours} size={4} onChange={(e) => setD({ ...d, everyHours: Math.min(720, Math.max(1, Math.round(Number(e.target.value) || 1))) })} data-testid={`${test}-schedule-hours`} aria-label="Hours between checks" /> hours</label>
        <label>Do{" "}
          <select value={d.mode} onChange={(e) => setD({ ...d, mode: e.target.value as Schedule["mode"] })} data-testid={`${test}-schedule-mode`} aria-label="Scheduled check">
            <option value="evaluate">Evaluate the cases</option>
            <option value="discuss">Discuss: propose one change</option>
            <option value="autopilot">Autopilot: propose a verified candidate</option>
          </select></label>
        {d.mode === "autopilot" && <label>at most <input type="number" min={1} max={MAX_ITERATIONS} value={d.maxIterations} size={3} aria-label="Most rounds" data-testid={`${test}-schedule-rounds`}
          onChange={(e) => setD({ ...d, maxIterations: Math.min(MAX_ITERATIONS, Math.max(1, Math.round(Number(e.target.value) || 1))) })} /> rounds</label>}
      </div>
      <div className="as-row">
        <button className="btn small primary" disabled={!!busy} data-testid={`${test}-schedule-save`}>Save schedule</button>
        <button type="button" className="btn small" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>}
  </div>;
}

/** A scheduled check uses the target's agent settings as they are when it runs (never a one-off choice made here): the
    preferences of the schedule's own workspace, under the target's saved agent (`scheduleSettings`). */
function ScheduleAgent() {
  const { target, test } = useVi();
  const own = target.agent.scheduleSettings;
  const a = own ?? target.agent.settings;
  const src = agentSources(target.agent);
  return <div className="small muted" data-testid={`${test}-schedule-agent`} data-provider={a.provider} data-model={a.model} data-variant={a.variant}
    data-instructions={a.instructions ? "true" : "false"} data-source={own ? "schedule" : "target"} data-cli-source={src.cli} data-instructions-source={src.instructions}>
    Each check runs with the agent settings current at the time
    {a.provider ? <> (now <AgentReceipt config={a} />)</> : " (none chosen yet)"}, {sourcesText(src, own ? "the agent preferences of the schedule's workspace" : "your agent preferences")}.</div>;
}
