import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, Bootstrap, BootstrapPlan, HostKeyHop, MachineCaps, MachineCheck, MachineEnv, MachineInfo, MachineJob, MachineRecipe, Recipe, SshKeyInfo, TerminalInfo, del, get, patch, post, put, subscribeGlobal } from "../api";
import { writeClipboard } from "../clipboard";
import { MachineBench } from "./DevBench";
import { confirmAction } from "./Confirm";
import FolderPicker from "./FolderPicker";
import { ChatIcon, PlusIcon, TerminalIcon } from "./Icons";
import { StickyMods, TerminalView } from "./TerminalPanel";

/**
 * Machines: this server and the SSH machines (and the bastions they are reached through) the app works on — those of
 * `[[development.hosts]]` in the config file (read-only here) and those added in the app. Each can be checked hop by
 * hop, probed (OS, CPU, GPUs, tools), have its host keys confirmed and this server's key installed (ssh-copy-id in a
 * terminal: the password is typed there, never seen by the app). Set up installs the app's tools into the machine's
 * work folder (a machine job with a log), then the machine's recipes (the user's own setup steps, in order; what their
 * environment snippets set becomes <work_dir>/env.sh for everything run there); Environment chooses what it gets from
 * this server (variables, proxy, CA).
 */

const STATUS_TEXT: Record<string, string> = {
  online: "online", unknown: "not checked", auth_failed: "login refused", hostkey_unknown: "host key not trusted",
  hostkey_changed: "host key changed", dns: "name does not resolve", timeout: "no answer", refused: "connection refused",
  unreachable: "unreachable", shell_failed: "remote shell failed", unknown_bastion: "bastion missing", failed: "failed", skipped: "skipped",
};

export function useMachines(enabled: boolean) {
  const [machines, setMachines] = useState<MachineInfo[]>([]);
  const [allowed, setAllowed] = useState<string[]>([]);
  const requested = useRef(0);
  const displayed = useRef(0);
  // The list outlives MachineView. Keep its edit locks here too, including across navigation.
  const [copies, setCopies] = useState(new Map<string, { refreshAfter: number; failed: boolean }>());
  const reload = useCallback(async () => {
    const id = ++requested.current;
    try {
      const r = await get<{ machines: MachineInfo[]; allowed_options: string[] }>("/machines");
      if (id < displayed.current) return;
      displayed.current = id;
      setMachines(r.machines);
      setAllowed(r.allowed_options);
      setCopies(previous => {
        if (!previous.size) return previous;
        return new Map([...previous].filter(([, copy]) => id <= copy.refreshAfter));
      });
    } catch {
      /* keep the last list and any edit locks */
    }
  }, []);
  const applyForwarding = useCallback(async (name: string, write: () => Promise<unknown>) => {
    const lock = (refreshAfter: number, failed = false) =>
      setCopies(previous => new Map(previous).set(name, { refreshAfter, failed }));
    lock(Infinity);
    let refreshed = false;
    try {
      await write();
    } finally {
      // The write may have committed even if its response was lost. Earlier list requests can be stale.
      const refreshAfter = requested.current;
      lock(refreshAfter);
      await reload();
      refreshed = displayed.current > refreshAfter;
      if (!refreshed) lock(refreshAfter, true);
    }
    if (!refreshed) throw new Error("Refresh the machine list before editing.");
  }, [reload]);
  useEffect(() => {
    if (!enabled) return;
    void reload();
    return subscribeGlobal((ev) => { if (ev.type === "machine_changed") void reload(); });
  }, [enabled, reload]);
  return { machines, allowed, reload, copies, applyForwarding };
}

function statusClass(s: string): string {
  return s === "online" ? "ok" : s === "unknown" || s === "skipped" ? "" : "bad";
}

/**
 * The machine list; on hover each machine has 💬 (its agent chat, next to its page), a terminal on it and ✎ (the name
 * shown for it: F2 too; its real name, which workspaces refer to, stays).
 */
export function MachinesPanel({ machines, active, onOpen, onAdd, onChat, onTerminal, onRenamed }: {
  machines: MachineInfo[];
  active: string | null;
  onOpen: (name: string) => void;
  onAdd: () => void;
  onChat: (name: string) => void;
  onTerminal: (t: TerminalInfo) => void;
  onRenamed: () => Promise<void> | void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const group = (kind: "machine" | "bastion") => machines.filter((m) => m.kind === kind);
  const act = async (name: string, fn: () => Promise<void>) => {
    setBusy(name);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr(`${name}: ${(e as ApiError).message}`);
    } finally {
      setBusy(null);
    }
  };
  const startRename = (m: MachineInfo) => { setErr(null); setDraft(m.label ?? m.name); setEditing(m.name); };
  const rename = (m: MachineInfo) => {
    setEditing(null);
    if (draft.trim() === (m.label ?? m.name)) return;
    void act(m.name, async () => { await put(`/machines/${m.name}/label`, { label: draft.trim() || null }); await onRenamed(); });
  };
  const stop = (fn: () => void) => (e: React.MouseEvent) => { e.stopPropagation(); fn(); };
  const item = (m: MachineInfo) => (
    <div key={m.name} className={`list-item terminals-item ${m.name === active ? "selected" : ""}`} onClick={() => { if (editing !== m.name) onOpen(m.name); }} role="button"
      tabIndex={0} onKeyDown={(e) => { if (e.key === "F2" && editing !== m.name) { e.preventDefault(); startRename(m); } }}
      title={m.ssh_command ?? "this server"} data-testid="machines-item" data-name={m.name} data-status={m.status}>
      <span className={`machine-dot ${statusClass(m.status)}`} aria-hidden="true" />
      <span className="terminals-text">
        {editing === m.name ? (
          <input className="machines-rename" value={draft} autoFocus maxLength={80} placeholder={m.name} aria-label={`Name shown for ${m.name}`}
            onClick={(e) => e.stopPropagation()} onChange={(e) => setDraft(e.target.value)} onBlur={() => rename(m)}
            onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter") rename(m); if (e.key === "Escape") setEditing(null); }} data-testid="machines-rename-input" />
        ) : (
          <span className="terminals-label">{m.label ?? m.name}{m.label && m.label !== m.name && m.source !== "server" ? <span className="muted small"> · {m.name}</span> : null}{m.source === "config" ? <span className="muted small"> · config</span> : null}</span>
        )}
        <span className="muted small mono terminals-cwd">{m.ssh ? `${m.via.length ? m.via.join(" → ") + " → " : ""}${m.ssh}` : "local"} · {STATUS_TEXT[m.status] ?? m.status}</span>
      </span>
      {m.kind === "machine" && <>
        <button className="icon-btn small" title="Discuss with the agent on this machine" aria-label={`Chat on ${m.name}`} onClick={stop(() => onChat(m.name))} data-testid="machines-chat"><ChatIcon /></button>
        <button className="icon-btn small" title="Open a terminal on this machine" aria-label={`Terminal on ${m.name}`} disabled={busy === m.name}
          onClick={stop(() => void act(m.name, async () => { onTerminal(await post<TerminalInfo>(`/machines/${m.name}/terminals`, {})); }))} data-testid="machines-terminal"><TerminalIcon /></button>
      </>}
      <button className="icon-btn small" title="Rename (F2): the name shown for it" aria-label={`Rename ${m.name}`} disabled={busy === m.name}
        onClick={stop(() => startRename(m))} data-testid="machines-rename">✎</button>
    </div>
  );
  return (
    <div className="terminals-panel" data-testid="machines-panel">
      <div className="local-head">
        <b>Machines</b>
        <span className="spacer" />
        <button className="icon-btn" onClick={onAdd} title="Add a machine or a bastion" aria-label="Add machine" data-testid="machines-add"><PlusIcon /></button>
      </div>
      <div className="terminals-list">
        {group("machine").map(item)}
        {group("bastion").length > 0 && <div className="muted small pad-x machines-group">Bastions</div>}
        {group("bastion").map(item)}
      </div>
      {err && <div className="error-text small pad-x" role="alert" data-testid="machines-error">{err}</div>}
    </div>
  );
}

const kb = (n: number | null | undefined) => (n == null ? "—" : n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(1)} TiB` : n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} GiB` : `${Math.round(n / 1024)} MiB`);

function CapsView({ caps }: { caps: MachineCaps }) {
  const cpu = caps.cpu;
  return (
    <div className="machine-caps" data-testid="machine-caps">
      {caps.error && <div className="warn small">The probe was cut short: {caps.error}</div>}
      <table className="machine-table">
        <tbody>
          <tr><th>System</th><td>{caps.os.pretty ?? caps.os.kernel} · {caps.os.release} · {caps.os.arch} · {caps.os.hostname}</td></tr>
          <tr><th>CPU</th><td>{cpu.model ?? "—"} · {cpu.threads ?? "?"} threads{cpu.sockets ? ` · ${cpu.sockets} socket(s) × ${cpu.cores_per_socket} cores` : ""}{cpu.numa_nodes ? ` · ${cpu.numa_nodes} NUMA node(s)` : ""}</td></tr>
          <tr><th>Memory</th><td>{kb(caps.memory_kb)}</td></tr>
          <tr><th>Disk</th><td>{kb(caps.disk.free_kb)} free of {kb(caps.disk.total_kb)} <span className="muted mono">({caps.disk.path ?? caps.work_dir})</span></td></tr>
          <tr><th>sudo</th><td>{caps.sudo === "passwordless" ? "password-less" : caps.sudo === "password" ? "asks for a password" : "not available"}{caps.package_manager ? ` · ${caps.package_manager}` : ""}</td></tr>
          {caps.missing_required.length > 0 && <tr><th>Missing</th><td className="error-text">{caps.missing_required.join(", ")} (needed by the app)</td></tr>}
        </tbody>
      </table>
      <h4>GPUs</h4>
      {caps.gpus.length === 0 ? <div className="muted small">None found.</div> : (
        <table className="machine-table" data-testid="machine-gpus">
          <thead><tr><th>#</th><th>Vendor</th><th>Name</th><th>PCI</th><th>Driver</th><th>Memory</th><th>From</th></tr></thead>
          <tbody>{caps.gpus.map((g) => <tr key={g.pci + g.source}><td>{g.index ?? ""}</td><td>{g.vendor}</td><td>{g.name}</td><td className="mono">{g.pci}</td><td>{g.driver ?? ""}</td><td>{g.memory ?? ""}</td><td className="muted">{g.source}</td></tr>)}</tbody>
        </table>
      )}
      <h4>Tools</h4>
      <table className="machine-table" data-testid="machine-tools">
        <tbody>
          {Object.entries(caps.tools).map(([n, t]) => (
            <tr key={n} className={t.ok ? "" : "missing"}><th>{n}</th><td>{t.ok ? <>{t.version ?? "found"} <span className="muted mono">{t.path}</span></> : <span className={t.required ? "error-text" : "muted"}>missing — {t.for}</span>}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const NO_ENV: MachineEnv = { forward_env: false, env_vars: [], forward_proxy: false, ca_bundle: null };

type CopyPreview = { choices: Record<string, string>; notes: string[]; revision: string };
type EnvProps = Pick<ReturnType<typeof useMachines>, "copies" | "applyForwarding"> & {
  machine: MachineInfo; machines: MachineInfo[]; onChanged: () => Promise<void> | void;
  providers: Bootstrap["providers"]; defaultProvider: Bootstrap["default_provider"] };

function AgentCopy({ machine, machines, providers, defaultProvider, copies, applyForwarding }: EnvProps) {
  const agents = Object.keys(providers);
  const [provider, setProvider] = useState(defaultProvider ?? agents.find(p => providers[p].available) ?? agents[0] ?? "");
  const tool = machine.capabilities?.tools?.[provider];
  const [source, setSource] = useState("local");
  const [preview, setPreview] = useState<CopyPreview | null>(null);
  const [running, setBusy] = useState(false);
  const busy = running || copies.has(machine.name);
  const [message, setMessage] = useState("");
  const [configStatus, setConfigStatus] = useState("");
  const [error, setError] = useState("");
  const sources = machines.filter(m => m.kind === "machine" && m.name !== machine.name);
  const eligible = sources.some(m => m.name === source);
  const generation = useRef(0);
  useLayoutEffect(() => {
    if (eligible) return;
    ++generation.current;
    setSource("local");
    setPreview(null);
    setMessage("");
    setError("");
  }, [eligible]);
  const showStatus = provider === "opencode" && source === "local" && configStatus;
  const choices = Object.entries(preview?.choices ?? {}).filter(([action]) => !(showStatus && action === "config"));
  const url = `/machines/${machine.name}/agent-copy`;
  const from = source === "local" ? "this server" : source;
  const run = async (action?: string) => {
    if (!eligible) return;
    const current = generation.current;
    setBusy(true);
    setError("");
    try {
      if (action && preview) {
        if (!await confirmAction({ title: `Copy ${provider} environment from ${from} to ${machine.name}?`, message: preview.choices[action] +
          (action === "config" ? ". Existing files are protected." : ". Commands on this machine may receive sensitive values from this server."), confirmLabel: "Apply to " + machine.name })) return;
        if (current !== generation.current) return;
        const write = () => post(url, { provider, source, action, revision: preview.revision });
        if (action === "config") {
          // File creation does not change the forwarding plan or registry revision.
          await write();
          setConfigStatus(`Created opencode.json on ${machine.name}.`);
          return;
        }
        setPreview(null);
        await applyForwarding(machine.name, write);
        if (current !== generation.current) return;
        setMessage(`Applied to ${machine.name}: ${preview.choices[action]}`);
      }
      const result = await post<CopyPreview>(url, { provider, source });
      if (current === generation.current) setPreview(result);
    } catch (e) {
      if (current !== generation.current) return;
      if (action === "config" && (e as ApiError).code === "CONFIG_EXISTS") {
        setConfigStatus(`opencode.json already exists on ${machine.name}. Nothing was overwritten.`);
      } else {
        // Keep a previous preview if refreshing it failed. Apply still verifies its revision.
        if (action) setPreview(null);
        setError((e as ApiError).message);
      }
    } finally {
      setBusy(false);
    }
  };
  return <details className="small">
    <summary>Copy agent environment</summary>
    <div className="machine-form">
      <label>Agent
        <select disabled={busy || !agents.length} value={provider} onChange={e => { setProvider(e.target.value); setPreview(null); setMessage(""); setError(""); }}>
          {agents.map(p => <option key={p} value={p}>{p}{providers[p].available ? "" : " (unavailable on this server)"}</option>)}
        </select>
      </label>
      {!providers[provider] ? <div>No enabled agent selected.</div> : <div className="muted">
        {tool ? (tool.ok ? `${provider} found on target at last probe.` : `${provider} missing on target at last probe.`) : "Target CLI availability unknown."} This action does not install or sign in to an agent.
      </div>}
      <label>Copy to {machine.name} from
        <select disabled={busy} value={source} onChange={e => { setSource(e.target.value); setPreview(null); setMessage(""); setError(""); }}>
          {sources.map(m =>
            <option key={m.name} value={m.name}>{m.name === "local" ? "This server" : m.name}</option>)}
        </select>
      </label>
      <div className="muted">{source === "local" ? "Server forwarding options." : "Saved machine forwarding rules only."} {provider === "opencode" ? (source === "local" ? "Also supports sanitized OpenCode defaults (models, provider lists, regions and variable references)." : "Choose This server for sanitized OpenCode defaults.") : "Provider config copying is unsupported."} No remote environment, logins or keys are copied. Forwarding is shared by agents on the target. Server-side chat SSH helpers are excluded.</div>
      <div><button className="btn small" disabled={busy || !eligible || !providers[provider]} onClick={() => void run()}>Preview changes</button></div>
      {message && <div role="status">{message}</div>}
      {showStatus && <div role="status">{configStatus}</div>}
      {error && <div role="alert" className="error-text">{error}</div>}
      {preview && <>
        {preview.notes.map(note => <div key={note}>{note}</div>)}
        {!choices.length && <div>No changes available.</div>}
        {choices.map(([action, label]) => <div key={action}>
          {label} <button className="btn small" disabled={busy} onClick={() => void run(action)}>Copy {action}…</button>
        </div>)}
      </>}
    </div>
  </details>;
}

function EnvSection(props: EnvProps) {
  const { machine, onChanged } = props;
  const copy = props.copies.get(machine.name);
  const env = machine.env ?? NO_ENV;
  const [edit, setEdit] = useState(false);
  const [fwd, setFwd] = useState(env.forward_env);
  const [vars, setVars] = useState(env.env_vars.join(" "));
  const [proxy, setProxy] = useState(env.forward_proxy);
  const [ca, setCa] = useState(env.ca_bundle ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reset = () => { setFwd(env.forward_env); setVars(env.env_vars.join(" ")); setProxy(env.forward_proxy); setCa(env.ca_bundle ?? ""); setErr(null); };
  useEffect(() => { reset(); setEdit(false); }, [machine.name]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await patch(`/machines/${machine.name}`, { env: { forward_env: fwd, env_vars: vars.split(/[\s,]+/).filter(Boolean), forward_proxy: proxy, ca_bundle: ca.trim() || null } });
      setEdit(false);
      await onChanged();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const summary = [env.forward_env && "the agent env script's variables", env.env_vars.length > 0 && env.env_vars.join(", "),
    env.forward_proxy && "this server's proxy", env.ca_bundle && `CA bundle ${env.ca_bundle}`].filter(Boolean) as string[];
  return (
    <div className="machine-section" data-testid="machine-env">
      <h4>Environment
        <span className="muted small">what commands, terminals, the editor and agents there get from this server</span>
        <span className="spacer" />
        {machine.editable && !edit && <button className="link-btn small" disabled={!!copy || busy} onClick={() => { reset(); setEdit(true); }} data-testid="machine-env-edit">Edit</button>}
      </h4>
      {!edit && (
        <div className="small" data-testid="machine-env-summary">
          {summary.length ? summary.join(" · ") : <span className="muted">Nothing: the machine uses only its own environment.</span>}
          {machine.source === "config" && <div className="muted small">Set in the config file (forward_env, env_vars, forward_proxy, ca_bundle).</div>}
          {copy?.failed ? <div role="alert">Refresh failed. Check the latest settings before editing. <button className="btn small" onClick={() => void onChanged()}>Refresh machines</button></div>
            : <AgentCopy {...props} />}
        </div>
      )}
      {edit && (
        <div className="machine-form small">
          <label><input type="checkbox" checked={fwd} onChange={(e) => setFwd(e.target.checked)} data-testid="machine-env-forward" /> Variables of the agent env script (tokens such as AWS_BEARER_TOKEN_BEDROCK)</label>
          <label>Also these variables of this server
            <input className="mono" value={vars} onChange={(e) => setVars(e.target.value)} placeholder="NAME OTHER_NAME" data-testid="machine-env-vars" />
          </label>
          <label><input type="checkbox" checked={proxy} onChange={(e) => setProxy(e.target.checked)} data-testid="machine-env-proxy" /> This server's proxy (http_proxy, https_proxy, no_proxy)</label>
          <label>Extra CA bundle (a PEM file on this server, added to the machine's own)
            <input className="mono" value={ca} onChange={(e) => setCa(e.target.value)} placeholder="/etc/ssl/certs/corp-ca.pem" data-testid="machine-env-ca" />
          </label>
          <div className="muted small">Values travel in a 0600 file that is read and deleted; they show as **** in logs.</div>
          {err && <div className="error-text" role="alert">{err}</div>}
          <div className="row">
            <button className="btn small primary" disabled={busy} onClick={() => void save()} data-testid="machine-env-save">{busy ? "Saving…" : "Save"}</button>
            <button className="btn small" onClick={() => setEdit(false)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}

const RECIPE_TEXT: Record<string, string> = { not_run: "not run", ok: "ok", failed: "failed", outdated: "changed since" };

function RecipesSection({ machine, running, refresh, onJob }: { machine: string; running: boolean; refresh: unknown; onJob: (j: MachineJob) => void }) {
  const [mine, setMine] = useState<MachineRecipe[] | null>(null);
  const [lib, setLib] = useState<Recipe[]>([]);
  const [adding, setAdding] = useState("");
  const [library, setLibrary] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [m, l] = await Promise.all([get<{ recipes: MachineRecipe[] }>(`/machines/${machine}/recipes`), get<{ recipes: Recipe[] }>("/recipes")]);
      setMine(m.recipes);
      setLib(l.recipes);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [machine]);
  useEffect(() => { void load(); }, [load, refresh]);
  useEffect(() => subscribeGlobal((ev) => { if (ev.type === "recipes_changed" && (!ev.machine || ev.machine === machine)) void load(); }), [machine, load]);
  const assign = async (ids: string[]) => {
    setErr(null);
    try {
      const r = await put<{ recipes: MachineRecipe[]; warning: string | null }>(`/machines/${machine}/recipes`, { recipes: ids });
      setMine(r.recipes);
      setWarn(r.warning);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const ids = (mine ?? []).map((x) => x.id);
  const move = (i: number, d: number) => { const n = [...ids]; [n[i], n[i + d]] = [n[i + d], n[i]]; void assign(n); };
  const runOne = async (id: string) => {
    setErr(null);
    try { onJob(await post<MachineJob>(`/machines/${machine}/setup`, { bootstrap: null, recipes: [id], force: true })); } catch (e) { setErr((e as ApiError).message); }
  };
  const free = lib.filter((r) => !ids.includes(r.id));
  return (
    <div className="machine-recipes" data-testid="machine-recipes">
      <h5>Recipes <span className="muted small">your own setup steps, in order, after the app's tools; what their environment snippets set is loaded by every command there</span>
        <span className="spacer" /><button className="link-btn small" onClick={() => setLibrary(true)} data-testid="recipes-library-btn">Recipe library…</button></h5>
      {!mine ? <div className="muted small">Loading…</div> : mine.length === 0 ? <div className="muted small">No recipes assigned.</div> : (
        <table className="machine-table">
          <tbody>
            {mine.map((x, i) => (
              <tr key={x.id} data-testid="machine-recipe" data-name={x.name} data-status={x.status}>
                <th>{i + 1}. {x.name}</th>
                <td><span className={`chip status ${x.status === "ok" ? "passed" : x.status === "failed" ? "failed" : ""}`} title={x.error ?? undefined} data-testid="machine-recipe-status">{RECIPE_TEXT[x.status] ?? x.status}</span>
                  {x.env_vars.length > 0 && <span className="muted small mono"> sets {x.env_vars.join(", ")}</span>}
                  {x.status === "failed" && x.error && <span className="small error-text"> {x.error}</span>}</td>
                <td className="nowrap">
                  <button className="link-btn small" disabled={running || i === 0} onClick={() => move(i, -1)} title="Earlier" aria-label="Move up">↑</button>
                  <button className="link-btn small" disabled={running || i === mine.length - 1} onClick={() => move(i, 1)} title="Later" aria-label="Move down">↓</button>
                  <button className="link-btn small" disabled={running} onClick={() => void runOne(x.id)} data-testid="machine-recipe-run">Run</button>
                  <button className="link-btn small" disabled={running} onClick={() => void assign(ids.filter((y) => y !== x.id))} data-testid="machine-recipe-remove">Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {mine?.some((x) => x.status === "failed") && <div className="muted small">Fix the recipe in the library (or on the machine in a terminal) and run it again; the agent can help from a development workspace on this machine.</div>}
      <div className="row small">
        <select value={adding} onChange={(e) => setAdding(e.target.value)} disabled={running || !free.length} data-testid="machine-recipe-add-select">
          <option value="">{free.length ? "Add a recipe…" : lib.length ? "All recipes are assigned" : "The library is empty"}</option>
          {free.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
        <button className="btn small" disabled={!adding || running} onClick={() => { void assign([...ids, adding]); setAdding(""); }} data-testid="machine-recipe-add">Add</button>
      </div>
      {warn && <div className="warn small">{warn}</div>}
      {err && <div className="error-text small" role="alert">{err}</div>}
      {library && <RecipeLibrary onClose={() => { setLibrary(false); void load(); }} />}
    </div>
  );
}

const NEW_RECIPE = { name: "", run: "", check: "", env_out: "" };

export function RecipeLibrary({ onClose }: { onClose: () => void }) {
  const [list, setList] = useState<Recipe[]>([]);
  const [sel, setSel] = useState<string | null>(null);  // an id, "new", or null
  const [form, setForm] = useState(NEW_RECIPE);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [pick, setPick] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setList((await get<{ recipes: Recipe[] }>("/recipes")).recipes); } catch (e) { setErr((e as ApiError).message); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const open = (r: Recipe | null) => {
    setErr(null);
    setNote(null);
    setSel(r ? r.id : "new");
    setForm(r ? { name: r.name, run: r.run, check: r.check ?? "", env_out: r.env_out ?? "" } : NEW_RECIPE);
  };
  const cur = list.find((r) => r.id === sel);
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const body = { name: form.name.trim(), run: form.run, check: form.check.trim() ? form.check : null, env_out: form.env_out.trim() ? form.env_out : null };
      const r = sel === "new" ? await post<Recipe>("/recipes", body) : await put<Recipe>(`/recipes/${sel}`, body);
      await load();
      setSel(r.id);
      setNote("Saved.");
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!cur || !(await confirmAction({ title: `Delete the recipe ${cur.name}?`, message: "Machines that ran it keep what it did.", confirmLabel: "Delete", danger: true }))) return;
    try { await del(`/recipes/${cur.id}`); setSel(null); await load(); } catch (e) { setErr((e as ApiError).message); }
  };
  const importFolder = async (folder: string) => {
    setPick(false);
    setErr(null);
    try {
      const r = await post<{ added: string[]; updated: string[]; unchanged: string[]; errors: { file: string; error: string }[]; recipes: Recipe[] }>("/recipes/import", { folder });
      setList(r.recipes);
      setNote(`Imported from ${folder}: ${r.added.length} new, ${r.updated.length} updated, ${r.unchanged.length} unchanged` +
        (r.errors.length ? `; skipped ${r.errors.map((x) => `${x.file.split("/").pop()} (${x.error})`).join(", ")}` : ""));
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const field = (k: keyof typeof NEW_RECIPE, label: string, hint: string, rows: number) => (
    <label className="dev-field"><span className="label">{label} <span className="muted small">{hint}</span></span>
      <textarea className="mono" rows={rows} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} data-testid={`recipe-${k}`} spellCheck={false} /></label>
  );
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal recipe-library" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Recipe library" data-testid="recipe-library">
        <div className="modal-head"><span>Recipe library</span><button className="icon-btn" onClick={onClose} aria-label="Close">×</button></div>
        <div className="muted small">Setup steps for machines, e.g. a conda environment or the oneAPI variables. Keep them as *.sh files (in a wiki folder, under Git) and import them; header comments <span className="mono"># name:</span>, <span className="mono"># check:</span> and <span className="mono"># env:</span> fill in the fields.</div>
        <div className="row small">
          <button className="btn small" onClick={() => open(null)} data-testid="recipe-new">New recipe</button>
          <button className="btn small" onClick={() => setPick(true)} data-testid="recipe-import">Import a folder…</button>
        </div>
        <div className="recipe-lib-body">
          <div className="recipe-lib-list">
            {list.length === 0 && <div className="muted small pad">No recipes yet.</div>}
            {list.map((r) => (
              <button key={r.id} className={`list-item ${r.id === sel ? "selected" : ""}`} onClick={() => open(r)} data-testid="recipe-item" data-name={r.name}>
                <span>{r.name}</span>{r.machines.length > 0 && <span className="muted small"> · {r.machines.join(", ")}</span>}
              </button>
            ))}
          </div>
          {sel && (
            <div className="recipe-lib-form">
              <label className="dev-field"><span className="label">Name</span>
                <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="recipe-name" /></label>
              {field("run", "Script", "runs in $HOME with $WAW_WORK_DIR set; a #! line chooses the interpreter (else sh)", 10)}
              {field("check", "Check (optional)", "exit 0 means already done: the script is skipped", 2)}
              {field("env_out", "Environment (optional)", "sourced there (bash); what it sets is loaded by every later command, e.g. conda activate torch", 3)}
              {cur?.source_path && <div className="muted small">From <span className="mono">{cur.source_path}</span> (importing again overwrites edits made here).</div>}
              <div className="row">
                <button className="btn small primary" disabled={busy || !form.name.trim() || !form.run.trim()} onClick={() => void save()} data-testid="recipe-save">{busy ? "Saving…" : "Save"}</button>
                {cur && <button className="btn small danger" onClick={() => void remove()} data-testid="recipe-delete">Delete</button>}
              </div>
            </div>
          )}
        </div>
        {note && <div className="small" data-testid="recipe-note">{note}</div>}
        {err && <div className="error-text small" role="alert" data-testid="recipe-error">{err}</div>}
        {pick && <FolderPicker title="Import recipes" hint="Its *.sh files become recipes (matched by file, then by name)." confirmLabel="Import this folder"
          onClose={() => setPick(false)} onChoose={(p) => void importFolder(p)} />}
      </div>
    </div>
  );
}

const JOB_TEXT: Record<string, string> = { running: "running", passed: "done", failed: "failed", cancelled: "cancelled", interrupted: "interrupted" };

function SetupPanel({ machine, onChanged }: { machine: MachineInfo; onChanged: () => Promise<void> | void }) {
  const [plan, setPlan] = useState<BootstrapPlan | null>(null);
  const [tools, setTools] = useState<string[]>([]);
  const [sysPkgs, setSysPkgs] = useState(true);
  const [agentSettings, setAgentSettings] = useState(true);
  const [update, setUpdate] = useState(false);
  const [withTools, setWithTools] = useState(true);
  const [jobs, setJobs] = useState<MachineJob[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<MachineJob | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const offset = useRef(0);
  const logRef = useRef<HTMLPreElement>(null);
  const load = useCallback(async () => {
    try {
      const [p, j] = await Promise.all([get<BootstrapPlan>(`/machines/${machine.name}/bootstrap`), get<{ jobs: MachineJob[] }>(`/machines/${machine.name}/jobs`)]);
      setPlan(p);
      setJobs(j.jobs);
      return p;
    } catch (e) {
      setErr((e as ApiError).message);
      return null;
    }
  }, [machine.name]);
  useEffect(() => {
    setJobId(null); setJob(null); setText(""); offset.current = 0;
    void load().then((p) => {
      if (!p) return;
      setTools(p.tools.filter((t) => t.default).map((t) => t.name));
      if (p.running) setJobId(p.running);
    });
  }, [load]);
  useEffect(() => {
    if (!jobId) return;
    let stop = false;
    offset.current = 0;
    setText("");
    const tick = async () => {
      while (!stop) {
        try {
          const r = await get<{ text: string; offset: number; size: number; job: MachineJob }>(`/machine-jobs/${jobId}/log?offset=${offset.current}`);
          if (stop) return;
          offset.current = r.offset;
          if (r.text) setText((t) => t + r.text);
          setJob(r.job);
          if (r.job.status !== "running" && r.offset >= r.size) { void load(); void onChanged(); return; }
        } catch (e) {
          setErr((e as ApiError).message);
          return;
        }
        await new Promise((res) => setTimeout(res, 700));
      }
    };
    void tick();
    return () => { stop = true; };
  }, [jobId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => subscribeGlobal((ev) => {
    if (ev.type === "machine_job" && ev.machine === machine.name) { void load(); if (ev.status === "running" && !jobId) setJobId(ev.job_id); }
  }), [machine.name, load, jobId]);
  useEffect(() => { const el = logRef.current; if (el) el.scrollTop = el.scrollHeight; }, [text]);
  const start = async () => {
    setErr(null);
    try {
      const j = await post<MachineJob>(`/machines/${machine.name}/setup`, { bootstrap: withTools ? { tools, system_packages: sysPkgs, agent_settings: agentSettings, update } : null });
      setJob(j);
      setJobId(j.id);
      void load();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const cancel = async () => {
    if (!jobId) return;
    try { setJob(await post<MachineJob>(`/machine-jobs/${jobId}/cancel`)); } catch (e) { setErr((e as ApiError).message); }
  };
  const running = job?.status === "running";
  const onJob = (j: MachineJob) => { setJob(j); setJobId(j.id); void load(); };
  const off = running || !withTools;
  const sp = plan?.system_packages;
  return (
    <div className="machine-section" data-testid="machine-setup">
      <h4>Set up <span className="muted small">the app's tools, then your recipes</span></h4>
      {!plan ? <div className="muted small">Loading…</div> : (
        <>
          <label className="small"><input type="checkbox" checked={withTools} disabled={running} onChange={(e) => setWithTools(e.target.checked)} data-testid="setup-bootstrap" /> The app's tools, into <span className="mono">{machine.work_dir}/bin</span> (no root needed; first on PATH there)</label>
          {!plan.probed && <div className="muted small">Not probed yet: setup probes it first.</div>}
          <table className="machine-table">
            <tbody>
              {plan.tools.map((t) => (
                <tr key={t.name} data-testid="setup-tool" data-tool={t.name}>
                  <th><label><input type="checkbox" checked={tools.includes(t.name)} disabled={off}
                    onChange={(e) => setTools((cur) => e.target.checked ? [...cur, t.name] : cur.filter((x) => x !== t.name))} data-testid={`setup-tool-${t.name}`} /> {t.name}</label></th>
                  <td className="muted">{t.for}</td>
                  <td className="small">{t.installed ? <>{t.version ?? "installed"} <span className="mono muted">{t.path}</span>{t.managed && <span className="chip">setup</span>}</> : <span className="muted">not installed</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <label className="small"><input type="checkbox" checked={update} disabled={off} onChange={(e) => setUpdate(e.target.checked)} data-testid="setup-update" /> Install the latest release again over setup's own copies</label>
          <label className="small"><input type="checkbox" checked={sysPkgs} disabled={off} onChange={(e) => setSysPkgs(e.target.checked)} data-testid="setup-system" /> System packages
            {sp && sp.missing.length > 0 ? <> (missing: {sp.missing.join(", ")}{sp.can_install ? `, with ${sp.package_manager}` : ""})</> : <span className="muted"> (nothing missing as of the last probe)</span>}
          </label>
          {sp && sp.missing.length > 0 && !sp.can_install && sp.command && (
            <div className="warn small" data-testid="setup-sudo-hint">sudo needs a password there; ask an administrator to run <span className="mono">{sp.command.replace(/sudo -n /g, "sudo ")}</span>
              <button className="link-btn small" onClick={() => void writeClipboard((sp.command ?? "").replace(/sudo -n /g, "sudo "))}>copy</button></div>
          )}
          <label className="small"><input type="checkbox" checked={agentSettings} disabled={off} onChange={(e) => setAgentSettings(e.target.checked)} data-testid="setup-agent-settings" /> OpenCode settings
            {plan.agent_settings.source ? <> from <span className="mono">{plan.agent_settings.source}</span>, without keys and tokens. Keeps any existing opencode.json.</> : <span className="muted"> (this server has none)</span>}
          </label>
          <RecipesSection machine={machine.name} running={running} refresh={job?.status} onJob={onJob} />
          <div className="row">
            {running
              ? <button className="btn small danger" onClick={() => void cancel()} data-testid="setup-cancel">Cancel</button>
              : <button className="btn small primary" disabled={withTools && !tools.length && !sysPkgs && !agentSettings} onClick={() => void start()} data-testid="setup-start">{withTools ? "Set up machine" : "Run the recipes"}</button>}
            {job && <span className={`chip status ${job.status}`} data-testid="setup-status" data-status={job.status}>{JOB_TEXT[job.status] ?? job.status}</span>}
            {job?.error && job.status !== "running" && <span className="small error-text">{job.error}</span>}
          </div>
        </>
      )}
      {err && <div className="error-text" role="alert">{err}</div>}
      {jobId && <pre className="mono small machine-log" ref={logRef} data-testid="setup-log">{text}</pre>}
      {jobs.length > 0 && (
        <details className="small">
          <summary>History</summary>
          <ul className="machine-jobs">
            {jobs.map((j) => (
              <li key={j.id}><button className="link-btn small" onClick={() => setJobId(j.id)}>{j.title}</button> · {JOB_TEXT[j.status] ?? j.status}
                <span className="muted"> · {j.started_at ? new Date(j.started_at).toLocaleString() : ""}</span></li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function HostKeys({ name, onDone }: { name: string; onDone: () => void }) {
  const [hops, setHops] = useState<HostKeyHop[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const load = useCallback(async () => {
    setErr(null);
    try {
      setHops((await get<{ hops: HostKeyHop[] }>(`/machines/${name}/hostkeys`)).hops);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [name]);
  useEffect(() => { void load(); }, [load]);
  const trust = async (h: HostKeyHop) => {
    const changed = h.keys.some((k) => k.state === "changed");
    if (changed && !(await confirmAction({ title: `Trust the new host key of ${h.name}?`, message: "Its key changed since it was trusted. That happens when a machine is reinstalled — or when someone intercepts the connection. Only continue if you know why it changed.", confirmLabel: "Trust the new key", danger: true }))) return;
    setBusy(h.name);
    setErr(null);
    try {
      await post(`/machines/${name}/hostkeys`, { hop: h.name, fingerprints: h.keys.filter((k) => k.state !== "trusted").map((k) => k.fingerprint) });
      await load();
      onDone();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="machine-section" data-testid="machine-hostkeys">
      <h4>Host keys <button className="btn small" onClick={() => void load()}>Scan again</button></h4>
      <div className="muted small">Compare each fingerprint with the one your administrator gives you (on the machine: <span className="mono">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</span>) before trusting it.</div>
      {!hops && !err && <div className="muted small">Scanning…</div>}
      {hops?.map((h) => (
        <div key={h.name} className="machine-hop">
          <div><b>{h.name}</b> <span className="muted small">{h.known_name ?? ""} {h.scanned ?? ""}</span> <span className={`chip ${h.status === "trusted" ? "" : "warn"}`}>{h.status}</span></div>
          {h.error && <div className="error-text small">{h.error}</div>}
          {h.keys.map((k) => <div key={k.fingerprint} className={`mono small hostkey ${k.state}`}>{k.type} {k.fingerprint} — {k.state}{k.files.length ? ` (${k.files.join(", ")})` : ""}</div>)}
          {h.status !== "trusted" && h.keys.length > 0 && (h.can_trust
            ? <button className={`btn small ${h.status === "changed" ? "danger" : "primary"}`} disabled={busy === h.name} onClick={() => void trust(h)} data-testid="hostkey-trust">{busy === h.name ? "Trusting…" : "Trust"}</button>
            : <div className="muted small">From the config file: log in once with <span className="mono">ssh</span> in a terminal to accept it.</div>)}
        </div>
      ))}
      {err && <div className="error-text small" role="alert">{err}</div>}
    </div>
  );
}

function InstallKey({ machine, onDone }: { machine: MachineInfo; onDone: () => void }) {
  const [keys, setKeys] = useState<SshKeyInfo[] | null>(null);
  const [key, setKey] = useState("");
  const [hop, setHop] = useState(machine.name);
  const [term, setTerm] = useState<TerminalInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const modsRef = useRef<StickyMods>({ ctrl: false, alt: false });
  const load = useCallback(async () => {
    try {
      const r = await get<{ keys: SshKeyInfo[] }>("/ssh-keys");
      setKeys(r.keys);
      setKey((k) => k || r.keys[0]?.public_key_file || "");
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const create = async () => {
    setErr(null);
    try {
      await post("/ssh-keys");
      await load();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const start = async () => {
    setErr(null);
    try {
      const r = await post<{ terminal: TerminalInfo }>(`/machines/${machine.name}/install-key`, { hop, public_key_file: key });
      setTerm(r.terminal);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const finish = async () => {
    if (term) await del(`/terminals/${term.id}`).catch(() => undefined);
    setTerm(null);
    onDone();
  };
  return (
    <div className="machine-section" data-testid="machine-install-key">
      <h4>Install this server's key</h4>
      <div className="muted small">Runs <span className="mono">ssh-copy-id</span> in a terminal below. Type the password there when asked: the app never sees it.</div>
      {keys && keys.length === 0 && <div className="row"><span className="small">This server has no SSH key yet.</span><button className="btn small" onClick={() => void create()} data-testid="ssh-key-create">Create key (ed25519)</button></div>}
      {keys && keys.length > 0 && !term && (
        <div className="row">
          <label className="small">Key <select value={key} onChange={(e) => setKey(e.target.value)}>{keys.map((k) => <option key={k.public_key_file} value={k.public_key_file}>{k.public_key_file.split("/").pop()} — {k.fingerprint.slice(0, 20)}…</option>)}</select></label>
          {machine.via.length > 0 && <label className="small">on <select value={hop} onChange={(e) => setHop(e.target.value)}>{[...machine.via, machine.name].map((h) => <option key={h} value={h}>{h}</option>)}</select></label>}
          <button className="btn small primary" onClick={() => void start()} data-testid="install-key-start">Open terminal</button>
        </div>
      )}
      {term && (
        <>
          <div className="machine-terminal">
            <TerminalView terminal={term} active fontSize={13} modsRef={modsRef} onState={() => undefined} onExited={() => void finish()} onDismiss={() => void finish()}
              onModsUsed={() => { modsRef.current = { ctrl: false, alt: false }; }} onCopy={(text) => void writeClipboard(text)} />
          </div>
          <div className="row"><span className="spacer" /><button className="btn small" onClick={() => void finish()}>Close and check again</button></div>
        </>
      )}
      {err && <div className="error-text small" role="alert">{err}</div>}
    </div>
  );
}

export default function MachineView({ machine, machines, allowed, onOpenTerminal, onDeleted, onChanged, providers, defaultProvider, copies, applyForwarding }: EnvProps & {
  allowed: string[];
  onOpenTerminal: (t: TerminalInfo) => void;
  onDeleted: () => void;
}) {
  const [check, setCheck] = useState<MachineCheck | null>(machine.check ?? null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [panel, setPanel] = useState<"hostkeys" | "install" | "setup" | null>(null);
  const [edit, setEdit] = useState(false);
  const isLocal = machine.source === "server";
  const isBastion = machine.kind === "bastion";
  useEffect(() => { setCheck(machine.check ?? null); setPanel(null); setErr(null); }, [machine.name]); // eslint-disable-line react-hooks/exhaustive-deps
  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  const doCheck = () => run("check", async () => {
    const r = await post<MachineCheck>(`/machines/${machine.name}/check`);
    setCheck(r);
    if (r.status === "hostkey_unknown" || r.status === "hostkey_changed") setPanel("hostkeys");
    await onChanged();
  });
  const doProbe = () => run("probe", async () => { await post(`/machines/${machine.name}/probe`); await onChanged(); });
  const openTerm = () => run("terminal", async () => { onOpenTerminal(await post<TerminalInfo>(`/machines/${machine.name}/terminals`, {})); });
  const remove = async () => {
    if (!(await confirmAction({ title: `Remove ${machine.name}?`, message: "Only its entry in the app goes; nothing on the machine changes.", confirmLabel: "Remove", danger: true }))) return;
    await run("delete", async () => { await del(`/machines/${machine.name}`); onDeleted(); });
  };
  const used = [...machine.used_by.workspaces.map((w) => `workspace ${w}`), ...machine.used_by.machines.map((m) => `machine ${m}`)];
  return (
    <div className="machine-view" data-testid="machine-view">
      <div className="machine-head">
        <h2>{machine.label ?? machine.name}</h2>
        <span className="chip">{isLocal ? "this server" : machine.kind}</span>
        {machine.source === "config" && <span className="chip" title="Defined in [[development.hosts]] of the config file: edit it there">config file</span>}
        <span className={`chip machine-status ${statusClass(machine.status)}`} data-testid="machine-status">{STATUS_TEXT[machine.status] ?? machine.status}</span>
        <span className="spacer" />
        {!isLocal && <button className="btn small" disabled={!!busy} onClick={() => void doCheck()} data-testid="machine-check">{busy === "check" ? "Checking…" : "Check"}</button>}
        {!isBastion && <button className="btn small" disabled={!!busy} onClick={() => void doProbe()} data-testid="machine-probe">{busy === "probe" ? "Probing…" : "Probe"}</button>}
        {!isLocal && <button className="btn small" onClick={() => setPanel(panel === "hostkeys" ? null : "hostkeys")} data-testid="machine-hostkeys-btn">Host keys</button>}
        {!isLocal && <button className="btn small" onClick={() => setPanel(panel === "install" ? null : "install")} data-testid="machine-install-key-btn">Install key</button>}
        {!isLocal && !isBastion && <button className="btn small" onClick={() => setPanel(panel === "setup" ? null : "setup")} data-testid="machine-setup-btn">Set up</button>}
        {!isBastion && <button className="btn small" disabled={!!busy} onClick={() => void openTerm()} data-testid="machine-terminal">Terminal</button>}
        {machine.editable && <button className="btn small" onClick={() => setEdit(true)} data-testid="machine-edit">Edit</button>}
        {machine.editable && <button className="btn small danger" disabled={!!busy || used.length > 0} title={used.length ? `In use by ${used.join(", ")}` : "Remove this machine"} onClick={() => void remove()} data-testid="machine-delete">Remove</button>}
      </div>
      {machine.shadowed && <div className="warn small">The config file has a host with the same name; that one is used.</div>}
      {machine.ssh_command && (
        <div className="machine-cmd mono small" title="The same login from a shell on this server">
          {machine.ssh_command} <button className="link-btn small" onClick={() => void writeClipboard(machine.ssh_command ?? "")}>copy</button>
        </div>
      )}
      {!isLocal && (
        <div className="muted small">
          Work folder <span className="mono">{machine.work_dir}</span>
          {machine.via.length > 0 && <> · reached through {machine.via.join(" → ")}</>}
          {used.length > 0 && <> · used by {used.join(", ")}</>}
        </div>
      )}
      {err && <div className="error-text" role="alert" data-testid="machine-error">{err}</div>}
      {check && !isLocal && (
        <div className="machine-section" data-testid="machine-check-result">
          <h4>Connection <span className="muted small">{check.summary}</span></h4>
          <table className="machine-table">
            <tbody>
              {check.hops.map((h) => (
                <tr key={h.name} data-testid="machine-hop" data-status={h.status}>
                  <th>{h.name}</th><td className="muted">{h.kind}</td>
                  <td><span className={`machine-dot ${statusClass(h.status)}`} /> {STATUS_TEXT[h.status] ?? h.status}{h.ok ? ` (${h.ms} ms)` : ""}</td>
                  <td className="small">{h.message}{h.error ? <div className="mono muted small">{h.error}</div> : null}
                    {h.status === "auth_failed" && <button className="link-btn small" onClick={() => setPanel("install")}>Install key…</button>}
                    {(h.status === "hostkey_unknown" || h.status === "hostkey_changed") && <button className="link-btn small" onClick={() => setPanel("hostkeys")}>Host keys…</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {panel === "hostkeys" && <HostKeys name={machine.name} onDone={() => void doCheck()} />}
      {panel === "install" && <InstallKey machine={machine} onDone={() => { setPanel(null); void doCheck(); }} />}
      {panel === "setup" && <SetupPanel machine={machine} onChanged={onChanged} />}
      {!isLocal && !isBastion && <EnvSection key={`${machine.name}:${machine.ssh}:${machine.work_dir}`} machine={machine} machines={machines} providers={providers} defaultProvider={defaultProvider} onChanged={onChanged} copies={copies} applyForwarding={applyForwarding} />}
      {machine.capabilities ? <CapsView caps={machine.capabilities} /> : !isBastion && <div className="muted small">Not probed yet: <b>Probe</b> shows its OS, CPU, GPUs and tools.</div>}
      {!isBastion && <MachineBench machine={machine.name} />}
      {edit && <MachineDialog existing={machine} machines={machines} allowed={allowed} onClose={() => setEdit(false)} onSaved={async () => { setEdit(false); await onChanged(); }} />}
    </div>
  );
}

export function MachineDialog({ existing, machines, allowed, onClose, onSaved }: {
  existing?: MachineInfo;
  machines: MachineInfo[];
  allowed: string[];
  onClose: () => void;
  onSaved: (m: MachineInfo) => void | Promise<void>;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [kind, setKind] = useState<"machine" | "bastion">(existing?.kind ?? "machine");
  const [ssh, setSsh] = useState(existing?.ssh ?? "");
  const [port, setPort] = useState(existing?.port ? String(existing.port) : "");
  const [user, setUser] = useState(existing?.user ?? "");
  const [identity, setIdentity] = useState(existing?.identity_file ?? "");
  const [via, setVia] = useState<string[]>(existing?.via ?? []);
  const [opts, setOpts] = useState(Object.entries(existing?.options ?? {}).map(([k, v]) => `${k}=${v}`).join("\n"));
  const [workDir, setWorkDir] = useState(existing?.work_dir ?? "");
  const [keys, setKeys] = useState<SshKeyInfo[]>([]);
  const [resolved, setResolved] = useState<{ hostname: string; port: number; user: string | null; proxyjump: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const bastions = machines.filter((m) => m.kind === "bastion" && m.name !== existing?.name);
  useEffect(() => { void get<{ keys: SshKeyInfo[] }>("/ssh-keys").then((r) => setKeys(r.keys)).catch(() => undefined); }, []);
  const body = () => {
    const options: Record<string, string> = {};
    for (const line of opts.split("\n")) {
      const t = line.trim();
      if (!t) continue;
      const i = t.search(/[=\s]/);
      if (i < 1) throw new Error(`ssh option "${t}": write Name=value`);
      options[t.slice(0, i)] = t.slice(i + 1).trim();
    }
    return { ...(existing ? {} : { name: name.trim() }), kind, ssh: ssh.trim(), port: port.trim() ? Number(port) : null, user: user.trim(), identity_file: identity.trim(),
      via: kind === "bastion" ? [] : via, options, ...(workDir.trim() ? { work_dir: workDir.trim() } : {}) };
  };
  const resolve = async () => {
    setErr(null);
    try {
      setResolved(await post("/machines/resolve", { ...body(), name: name.trim() || "draft" }));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const save = async () => {
    setErr(null);
    setBusy(true);
    try {
      const m = existing ? await patch<MachineInfo>(`/machines/${existing.name}`, body()) : await post<MachineInfo>("/machines", body());
      await onSaved(m);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal dev-setup" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={existing ? `Edit ${existing.name}` : "Add machine"} data-testid="machine-dialog">
        <div className="modal-head"><span>{existing ? `Edit ${existing.name}` : "Add machine"}</span><button className="icon-btn" onClick={onClose} aria-label="Close">×</button></div>
        <div className="dev-pair">
          <label className="dev-field grow"><span className="label">Name</span>
            <input value={name} disabled={!!existing} onChange={(e) => setName(e.target.value)} placeholder="gpu-box" data-testid="machine-name" /></label>
          <label className="dev-field"><span className="label">Kind</span>
            <select value={kind} onChange={(e) => setKind(e.target.value as "machine" | "bastion")} data-testid="machine-kind">
              <option value="machine">Machine (work runs there)</option>
              <option value="bastion">Bastion (jump host)</option>
            </select></label>
        </div>
        <label className="dev-field"><span className="label">SSH destination</span>
          <input value={ssh} onChange={(e) => setSsh(e.target.value)} placeholder="host, user@host or an alias of ~/.ssh/config" className="mono" data-testid="machine-ssh" /></label>
        <div className="dev-pair">
          <label className="dev-field"><span className="label">Port</span><input value={port} onChange={(e) => setPort(e.target.value)} placeholder="22" inputMode="numeric" /></label>
          <label className="dev-field grow"><span className="label">User</span><input value={user} onChange={(e) => setUser(e.target.value)} placeholder="from the destination / ssh config" /></label>
        </div>
        <label className="dev-field"><span className="label">Key</span>
          <select value={identity} onChange={(e) => setIdentity(e.target.value)} data-testid="machine-identity">
            <option value="">ssh's default keys</option>
            {keys.filter((k) => k.identity_file).map((k) => <option key={k.identity_file!} value={k.identity_file!}>{k.identity_file} ({k.type})</option>)}
            {identity && !keys.some((k) => k.identity_file === identity) && <option value={identity}>{identity}</option>}
          </select></label>
        {kind === "machine" && (
          <div className="dev-field">
            <span className="label">Reached through (bastions, first hop first)</span>
            <span className="row">
              {via.map((v, i) => <span key={v} className="chip">{i + 1}. {v} <button className="chip-btn" onClick={() => setVia(via.filter((x) => x !== v))} aria-label={`Remove ${v}`}>×</button></span>)}
              <select value="" onChange={(e) => { if (e.target.value) setVia([...via, e.target.value]); }} data-testid="machine-via">
                <option value="">{bastions.length ? "+ add a bastion" : "no bastions yet (add one with kind: bastion)"}</option>
                {bastions.filter((b) => !via.includes(b.name)).map((b) => <option key={b.name} value={b.name}>{b.name} ({b.ssh})</option>)}
              </select>
            </span>
          </div>
        )}
        {kind === "machine" && (
          <label className="dev-field"><span className="label">Work folder on the machine</span>
            <input value={workDir} onChange={(e) => setWorkDir(e.target.value)} placeholder="~/.cache/wiki-agent-workspace" className="mono" data-testid="machine-workdir" /></label>
        )}
        <label className="dev-field"><span className="label">Extra ssh options (one Name=value per line)</span>
          <textarea value={opts} onChange={(e) => setOpts(e.target.value)} rows={2} className="mono" placeholder="ServerAliveInterval=15" title={`Allowed: ${allowed.join(", ")}`} /></label>
        {resolved && <div className="small" data-testid="machine-resolved">ssh connects to <span className="mono">{resolved.user ? `${resolved.user}@` : ""}{resolved.hostname}:{resolved.port}</span>{resolved.proxyjump ? <> through <span className="mono">{resolved.proxyjump}</span> (ProxyJump of your ssh config)</> : null}</div>}
        {err && <div className="error-text" role="alert" data-testid="machine-dialog-error">{err}</div>}
        <div className="row">
          <button className="btn small" disabled={!ssh.trim()} onClick={() => void resolve()}>Resolve</button>
          <span className="spacer" />
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !ssh.trim() || (!existing && !name.trim())} onClick={() => void save()} data-testid="machine-save">{busy ? "Saving…" : existing ? "Save" : "Add"}</button>
        </div>
      </div>
    </div>
  );
}
