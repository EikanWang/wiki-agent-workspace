/* The machine a workflow runs on (one of the Machines view's, over SSH): its assignment (machine, env script, work
   folder, command limit), the launch override, and a run's machine trace (every command and agent turn it ran there). */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, type MachineInfo } from "../../api";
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

/** Announced when a workflow's assignment changes (the Designer's machine chip follows it). */
export const MACHINE_CHANGED = "studio-machine-changed";
const machinePath = (store: string, definition: string) => `${storePath(store)}/definitions/${cap(definition)}/machine`;

/** A workflow's assignment as it was read: `assignment` is undefined until it is known (while loading, and after a
    failed read, whose reason is `error`); `retry` reads it again. A server without machine assignments (no such
    route: an older one) runs every workflow on itself: null, `unsupported`. */
export interface AssignmentState { assignment: Assignment | null | undefined; error: string | null; unsupported: boolean; retry: () => void }
type Read = Omit<AssignmentState, "retry">;
export function useAssignmentState(store: string, definition: string): AssignmentState {
  const [st, setSt] = useState<Read>({ assignment: undefined, error: null, unsupported: false });
  const load = useRef<() => void>(() => undefined);
  useEffect(() => {
    const path = machinePath(store, definition);
    let live = true, n = 0;
    load.current = () => {
      const k = ++n;
      // a reload after a change keeps what is shown until the answer; a retry after a failure reads it afresh
      setSt((x) => (x.error !== null ? { assignment: undefined, error: null, unsupported: false } : x));
      sget<{ assignment: Assignment | null }>(path).then((r) => { if (live && k === n) setSt({ assignment: r.assignment, error: null, unsupported: false }); })
        .catch((e) => {
          if (!live || k !== n) return;
          const none = e instanceof ApiError && (e.status === 404 || e.status === 405);
          setSt(none ? { assignment: null, error: null, unsupported: true } : { assignment: undefined, error: errText(e), unsupported: false });
        });
    };
    load.current();
    const on = (e: Event) => { if ((e as CustomEvent<string>).detail === path) load.current(); };
    window.addEventListener(MACHINE_CHANGED, on);
    return () => { live = false; window.removeEventListener(MACHINE_CHANGED, on); };
  }, [store, definition]);
  const retry = useCallback(() => load.current(), []);
  return { ...st, retry };
}
/** A workflow's assignment as the Designer shows it: undefined while loading, null for this server, "unavailable" when
    the store cannot say (an older server or store): the Designer then simply shows no machine. */
export function useAssignment(store: string, definition: string): Assignment | null | undefined | "unavailable" {
  const { assignment, error, unsupported } = useAssignmentState(store, definition);
  return error !== null || unsupported ? "unavailable" : assignment;
}

/** The Designer's run bar entry: the machine later runs of the workflow run on; it opens the assignment. */
export function MachineChip({ store, definition, onOpen }: { store: string; definition: string; onOpen: () => void }) {
  const a = useAssignment(store, definition);
  if (a === undefined || a === "unavailable") return null;
  return (
    <button className="btn small" onClick={onOpen} data-testid="as-d-machine" title={a ? `Runs run on ${a.machine} — change it in Runs & history → Machine` : "Runs run on this server — assign a machine in Runs & history → Machine"}>
      {a ? `Machine: ${a.machine}` : "Machine…"}
    </button>
  );
}

export function MachineAssignment({ store, definition, onChange, focus = 0 }: { store: string; definition: string; onChange: (a: Assignment | null) => void; focus?: number }) {
  const path = machinePath(store, definition);
  const machines = useMachines();
  const [a, setA] = useState<Assignment | null>(null);
  const [form, setForm] = useState<Assignment>({ machine: "", envScript: "", workDir: "", timeoutSeconds: 1800 });
  const [msg, setMsg] = useState<Msg>(null);
  const [unavailable, setUnavailable] = useState("");
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDetailsElement>(null);
  const show = (x: Assignment | null) => { setA(x); onChange(x); setOpen((o) => o || !!x); if (x) setForm({ machine: x.machine, envScript: x.envScript, workDir: x.workDir, timeoutSeconds: x.timeoutSeconds }); };
  const changed = () => window.dispatchEvent(new CustomEvent(MACHINE_CHANGED, { detail: path }));
  useEffect(() => {
    setUnavailable("");
    // a store or server without machine assignments keeps the Launch usable: the workflow runs on this server
    sget<{ assignment: Assignment | null }>(path).then((r) => show(r.assignment)).catch((e) => { onChange(null); setUnavailable(errText(e)); });
  }, [path]);
  useEffect(() => {
    if (!focus) return;
    setOpen(true);
    requestAnimationFrame(() => { box.current?.scrollIntoView({ block: "nearest" }); box.current?.querySelector<HTMLElement>("summary")?.focus(); });
  }, [focus]);
  const save = async () => {
    setMsg(null);
    try { show((await sput<{ assignment: Assignment }>(path, form)).assignment); changed(); setMsg({ text: `later runs run on ${form.machine}` }); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const clear = async () => {
    setMsg(null);
    try { await sdel(path); show(null); changed(); setMsg({ text: "later runs run on this server" }); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  if (unavailable) return <div className="small muted" data-testid="as-machine-unavailable">Machine assignment is not available here ({unavailable}); runs run on this server.</div>;
  return (
    <details ref={box} className="small as-block" data-testid="as-machine" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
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
        <label>work folder <input value={form.workDir} onChange={(e) => setForm({ ...form, workDir: e.target.value })} placeholder="default: <work dir>/studio (+ /<run>)" size={30} data-testid="as-machine-workdir" /></label>
        <label>command limit (s) <input type="number" min={60} max={86400} value={form.timeoutSeconds} onChange={(e) => setForm({ ...form, timeoutSeconds: Number(e.target.value) })} size={6} data-testid="as-machine-timeout" /></label>
        <button type="button" className="btn small primary" disabled={!form.machine} onClick={() => void save()} data-testid="as-machine-save">Assign</button>
        {a && <button type="button" className="btn small" onClick={() => void clear()} data-testid="as-machine-clear">Run here</button>}
      </div>
      <Status msg={msg} test="as-machine-msg" />
    </details>
  );
}

/** The launch's machine pick. With the assignment `unknown` (it could not be read) nothing is followed: the first
    choice is to pick a target, and this server is offered as one. */
export function LaunchMachinePick({ value, onChange, assigned, unknown = false }: { value: LaunchMachine; onChange: (v: LaunchMachine) => void; assigned: Assignment | null; unknown?: boolean }) {
  const machines = useMachines();
  return (
    <label className="small">runs on{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)} data-testid="as-run-machine" aria-invalid={unknown && !value ? true : undefined}>
        <option value="">{unknown ? "choose where it runs…" : assigned ? `${assigned.machine} (assigned)` : "this server"}</option>
        {(assigned || unknown) && <option value="-">this server</option>}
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
