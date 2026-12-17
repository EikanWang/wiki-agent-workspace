/* The machine a workflow runs on (one of the Machines view's, over SSH): its assignment (machine, env script, work
   folder, command limit), the launch override, and a run's machine trace (every command and agent turn it ran there). */
import { useEffect, useState } from "react";
import { get, type MachineInfo } from "../../api";
import { type MachineCall, type RunMachine, sdel, sget, sput, storePath } from "../agentStudioApi";
import { cap, errText, type Msg, Status } from "./common";

export interface Assignment { machine: string; envScript: string; workDir: string; timeoutSeconds: number; setBy?: string }
/** The launch's machine: "" follows the assignment, "-" runs on this server, a name overrides it. */
export type LaunchMachine = string;

export function useMachines(): string[] {
  const [names, setNames] = useState<string[]>([]);
  useEffect(() => {
    void get<{ machines: MachineInfo[] }>("/machines").then((r) => setNames(r.machines.filter((m) => m.kind === "machine" && m.name !== "local").map((m) => m.name))).catch(() => undefined);
  }, []);
  return names;
}

export function MachineAssignment({ store, definition, onChange }: { store: string; definition: string; onChange: (a: Assignment | null) => void }) {
  const path = `${storePath(store)}/definitions/${cap(definition)}/machine`;
  const machines = useMachines();
  const [a, setA] = useState<Assignment | null>(null);
  const [form, setForm] = useState<Assignment>({ machine: "", envScript: "", workDir: "", timeoutSeconds: 1800 });
  const [msg, setMsg] = useState<Msg>(null);
  const show = (x: Assignment | null) => { setA(x); onChange(x); if (x) setForm({ machine: x.machine, envScript: x.envScript, workDir: x.workDir, timeoutSeconds: x.timeoutSeconds }); };
  useEffect(() => {
    sget<{ assignment: Assignment | null }>(path).then((r) => show(r.assignment)).catch((e) => setMsg({ text: errText(e), error: true }));
  }, [path]);
  const save = async () => {
    setMsg(null);
    try { show((await sput<{ assignment: Assignment }>(path, form)).assignment); setMsg({ text: `later runs run on ${form.machine}` }); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const clear = async () => {
    setMsg(null);
    try { await sdel(path); show(null); setMsg({ text: "later runs run on this server" }); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  return (
    <details className="small as-block" data-testid="as-machine" open={!!a}>
      <summary>Machine: {a ? <b data-testid="as-machine-current">{a.machine}</b> : <span className="muted">this server</span>}</summary>
      <div className="muted">A workflow on a machine runs its machine steps and live agent turns there, over SSH, after the env script. A machine that cannot be reached stops the run blocked; nothing runs on this server instead. A run keeps the machine it was launched with.</div>
      <div className="as-row">
        <label>machine{" "}
          <select value={form.machine} onChange={(e) => setForm({ ...form, machine: e.target.value })} data-testid="as-machine-pick">
            <option value="">{machines.length ? "choose…" : "no machines (add one in Machines)"}</option>
            {machines.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
        <label>env script <input value={form.envScript} onChange={(e) => setForm({ ...form, envScript: e.target.value })} placeholder="/path/env.sh (optional)" size={34} data-testid="as-machine-env" /></label>
        <label>work folder <input value={form.workDir} onChange={(e) => setForm({ ...form, workDir: e.target.value })} placeholder="default: <work dir>/studio/<run>" size={30} data-testid="as-machine-workdir" /></label>
        <label>command limit (s) <input type="number" min={60} max={86400} value={form.timeoutSeconds} onChange={(e) => setForm({ ...form, timeoutSeconds: Number(e.target.value) })} size={6} data-testid="as-machine-timeout" /></label>
        <button type="button" className="btn small primary" disabled={!form.machine} onClick={() => void save()} data-testid="as-machine-save">Assign</button>
        {a && <button type="button" className="btn small" onClick={() => void clear()} data-testid="as-machine-clear">Run here</button>}
      </div>
      <Status msg={msg} test="as-machine-msg" />
    </details>
  );
}

export function LaunchMachinePick({ value, onChange, assigned }: { value: LaunchMachine; onChange: (v: LaunchMachine) => void; assigned: Assignment | null }) {
  const machines = useMachines();
  return (
    <label className="small">runs on{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)} data-testid="as-run-machine">
        <option value="">{assigned ? `${assigned.machine} (assigned)` : "this server"}</option>
        {assigned && <option value="-">this server</option>}
        {machines.filter((m) => m !== assigned?.machine).map((m) => <option key={m} value={m}>{m}</option>)}
      </select>
    </label>
  );
}

/** The launch body's `machine` for a pick (undefined: the assignment). */
export const launchMachine = (v: LaunchMachine, assigned: Assignment | null): Record<string, unknown> => {
  if (!v) return {};
  if (v === "-") return { machine: null };
  return { machine: { name: v, ...(assigned ? { envScript: assigned.envScript, workDir: assigned.workDir, timeoutSeconds: assigned.timeoutSeconds } : {}) } };
};

export function RunMachineTrace({ store, run, version }: { store: string; run: string; version: string }) {
  const [m, setM] = useState<{ machine: RunMachine | null; calls: MachineCall[] } | null>(null);
  useEffect(() => {
    sget<{ machine: RunMachine | null; calls: MachineCall[] }>(`${storePath(store)}/runs/${cap(run)}/machine`).then(setM).catch(() => undefined);
  }, [store, run, version]);
  if (!m?.machine) return null;
  return (
    <details className="small" data-testid="as-run-machine-trace">
      <summary>On machine <b>{m.machine.name}</b> · {m.calls.length} commands{m.machine.envScript ? ` · env ${m.machine.envScript}` : ""}</summary>
      <table className="as-table"><thead><tr>{["#", "Node", "Step", "Exit", "Seconds", "Output"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead><tbody>{m.calls.map((c, i) => (
        <tr key={c.call} data-testid="as-machine-call" data-rc={c.rc ?? ""}>
          <td>{i + 1}</td><td>{c.node}</td><td>{c.label}</td><td>{c.rc ?? (c.endedAt ? "—" : "running")}{c.error ? ` (${c.error})` : ""}</td>
          <td>{c.endedAt ? (c.endedAt - c.startedAt).toFixed(1) : ""}</td>
          <td><details><summary>command</summary><pre className="as-pre">{`cd ${c.cwd}\n${c.command}`}</pre>{c.stdout && <pre className="as-pre">{c.stdout}</pre>}{c.stderr && <pre className="as-pre">{c.stderr}</pre>}</details></td>
        </tr>
      ))}</tbody></table>
    </details>
  );
}
