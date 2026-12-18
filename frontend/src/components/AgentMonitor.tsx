import { FoldStrip, Splitter, usePane } from "./Split";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePersistentState } from "../persist";
import { uiSet } from "../uiState";
import { AgentSession, ApiError, MachineInfo, WorkspaceInfo, get, post, put } from "../api";
import ModelChoice from "./ModelChoice";
import { MixedInputs, type MixedItem } from "./studio/MixedInputs";
import { MAX_CUSTOM_BYTES, SOUNDS, customSound, customSoundName, playSound, saveCustomSound, saveSound, saveVolume, savedSound, savedVolume } from "../sounds";
import { confirmAction } from "./Confirm";
import FolderPicker from "./FolderPicker";
import { writeClipboard } from "../clipboard";
import { utc8 } from "../time";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { AnswerOutline } from "./HtmlAnswer";

export type Provider = "opencode" | "codex" | "claude";
export interface Watch { provider: Provider; id: string; label?: string; machine?: string }
interface Found { provider: Provider; id: string; machine?: string | null; title: string | null; directory: string | null; folder: string; folder_name: string; updated_at: string | null; watched: boolean; auto: boolean; excluded: boolean; label?: string | null; starred?: boolean }
interface AutoCfg { folders: string[] | null; days: number; exclude: string[] }
interface Status { state: "working" | "needs_input" | "error" | "stalled" | "idle" | "missing"; level: "alarm" | "error" | "warning" | "busy" | "ok"; reason: string; last_text: string; updated_at: string | null; messages: number }
export interface MonItem {
  provider: Provider; id: string; machine?: string | null; label: string | null; starred?: boolean; title: string | null; directory: string | null; folder: string | null; folder_name: string | null;
  model: string | null; found: boolean; status: Status; app_job: { job_id: string; status: string } | null;
  send: { state: string; started_at: string; rc: number | null; busy_warning: boolean } | null;
  dashboard?: Partial<DashMeta>;
}
export type Priority = "high" | "normal" | "low";
/** The living context of a session: your own notes, priority, tags, group and links, and what it works on (kept by the server). */
export interface DashMeta {
  notes: string; priority: Priority; tags: string[]; group: string; related: string[]; depends_on: string[]; parked: boolean;
  goal: string; goal_own: string; progress: string; current: string; next: string; changes: string[]; cursor: string; updated_at: string | null; today: string[];
}
type DashEdit = Partial<Pick<DashMeta, "notes" | "priority" | "tags" | "group" | "related" | "depends_on" | "parked" | "goal">>;
const EMPTY_DASH: DashMeta = { notes: "", priority: "normal", tags: [], group: "", related: [], depends_on: [], parked: false, goal: "", goal_own: "", progress: "", current: "", next: "", changes: [], cursor: "", updated_at: null, today: [] };
const dashOf = (i: MonItem): DashMeta => {
  const d = { ...EMPTY_DASH, ...(i.dashboard ?? {}) };
  return { ...d, tags: d.tags ?? [], related: d.related ?? [], depends_on: d.depends_on ?? [], changes: d.changes ?? [], today: d.today ?? [], priority: d.priority === "high" || d.priority === "low" ? d.priority : "normal" };
};
const PRIO_RANK: Record<Priority, number> = { high: 0, normal: 1, low: 2 };
const PRIO_LABEL: Record<Priority, string> = { high: "High", normal: "Normal", low: "Low" };
type Bucket = "needs" | "working" | "review" | "idle" | "missing" | "parked";
/** By status: what needs you first; an empty group is shown (as a hint) unless `empty` is null. */
const BUCKETS: { id: Bucket; label: string; empty: string | null }[] = [
  { id: "needs", label: "Needs you", empty: "Nothing is waiting for you." },
  { id: "working", label: "Working", empty: "No agent is working right now." },
  { id: "review", label: "Ready for review", empty: "Nothing new to review." },
  { id: "idle", label: "Idle", empty: null },
  { id: "missing", label: "Not found", empty: null },
  { id: "parked", label: "Parked", empty: "No parked session." },
];
/** Parked first (set aside by you), then what the session actually needs: you, time, a review (idle with
 * something you have not seen), nothing (idle, reviewed); a session no longer found apart. */
const bucketOf = (i: MonItem): Bucket => {
  if (dashOf(i).parked) return "parked";
  const st = i.status.state;
  if (st === "needs_input" || st === "error" || st === "stalled") return "needs";
  if (st === "working" || i.send?.state === "running") return "working";
  if (st === "missing") return "missing";
  return dashOf(i).changes.length ? "review" : "idle";
};
/** The sessions of a dependency cycle through `key` (following what each waits on, however long), else null. */
const cycleThrough = (key: string, byKey: Map<string, MonItem>): string[] | null => {
  const seen = new Set<string>();
  const walk = (k: string, path: string[]): string[] | null => {
    for (const n of byKey.get(k) ? dashOf(byKey.get(k)!).depends_on : []) {
      if (n === key) return path;
      if (seen.has(n)) continue;
      seen.add(n);
      const found = walk(n, [...path, n]);
      if (found) return found;
    }
    return null;
  };
  return walk(key, [key]);
};
/** What you typed but did not send or save yet (replies, composers, notes, open panels), kept by the monitor per
 * session: it outlives the card or the conversation that showed it (regrouped, filtered, compact, another one opened). */
type Kept = Map<string, unknown>;
function useKept<T>(kept: Kept | undefined, key: string, initial: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => (kept?.has(key) ? (kept.get(key) as T) : initial));
  const set = useCallback((n: T) => {
    setV(n);
    if (!kept) return;
    if (n === "" || n === null || n === undefined) kept.delete(key);
    else kept.set(key, n);
  }, [kept, key]);
  return [v, set];
}
interface NotesEdit { draft: string; base: string }
/** The inputs (documents, pictures) of a draft, kept like its text (an empty list is no draft). */
function useKeptItems(kept: Kept | undefined, key: string): [MixedItem[], (v: MixedItem[]) => void] {
  const [v, set] = useKept<MixedItem[] | null>(kept, key, null);
  return [v ?? NO_ITEMS, useCallback((n: MixedItem[]) => set(n.length ? n : null), [set])];
}
const NO_ITEMS: MixedItem[] = [];
const INPUTS_HINT = "add documents and pictures below, or paste / drop them here";
/** The body of a message to a session: its text and, when there are any, its inputs in order. */
const sendBody = (text: string, items: MixedItem[], ctl: Controls) => ({ text, ...ctl, ...(items.length ? { items } : {}) });
/** Not finished yet (a session that depends on it waits). */
const pending = (i: MonItem) => i.status.state !== "idle" || i.send?.state === "running";
const nameOf = (i: MonItem) => i.label ?? i.title ?? i.id;
const todayUtc = () => new Date().toISOString().slice(0, 10);
async function saveDash(i: MonItem, body: DashEdit & { seen?: string }): Promise<void> {
  await put(`/monitor/session/${i.provider}/${encodeURIComponent(i.id)}/dashboard${onMachine(i)}`, body);
}
/** "3/5", "60%" or "60 %" as a fraction (a progress bar), else null. */
const progressFraction = (p: string): number | null => {
  const f = /(\d+)\s*\/\s*(\d+)/.exec(p);
  if (f && Number(f[2]) > 0) return Math.min(1, Number(f[1]) / Number(f[2]));
  const pc = /(\d{1,3})\s*%/.exec(p);
  return pc ? Math.min(1, Number(pc[1]) / 100) : null;
};
interface Msg { role: string; text: string; tool?: string; status?: string; time: string | null }

const PROV_LABEL: Record<Provider, string> = { opencode: "OpenCode", codex: "Codex", claude: "Claude Code" };
/** A session's key: `provider:id`, `provider:id@machine` for one on a machine (as the server keys it). */
const keyOf = (x: { provider: string; id: string; machine?: string | null }) => `${x.provider}:${x.id}${x.machine ? `@${x.machine}` : ""}`;
const watchOf = (x: { provider: Provider; id: string; machine?: string | null }): Watch => ({ provider: x.provider, id: x.id, ...(x.machine ? { machine: x.machine } : {}) });
/** The `?machine=` of a session's routes. */
const onMachine = (x: { machine?: string | null }, sep = "?") => (x.machine ? `${sep}machine=${encodeURIComponent(x.machine)}` : "");

// starred sessions are listed apart from the casual ones (their own group, first), on the page and in the sidebar
const STARRED = "\u0000starred";
const STAR_EVENT = "waw-session-star";
async function setStar(x: { provider: Provider; id: string; machine?: string | null }, on: boolean): Promise<void> {
  await put(`/monitor/session/${x.provider}/${encodeURIComponent(x.id)}/star${onMachine(x)}`, { starred: on });
  window.dispatchEvent(new CustomEvent(STAR_EVENT, { detail: { key: keyOf(x), on } }));
}
function useStarEvents(apply: (key: string, on: boolean) => void) {
  useEffect(() => {
    const h = (e: Event) => { const d = (e as CustomEvent<{ key: string; on: boolean }>).detail; apply(d.key, d.on); };
    window.addEventListener(STAR_EVENT, h);
    return () => window.removeEventListener(STAR_EVENT, h);
  }, [apply]);
}
function StarButton({ on, onToggle, testId }: { on: boolean; onToggle: () => void; testId: string }) {
  return (
    <button className={`icon-btn small session-star ${on ? "on" : ""}`} aria-pressed={on} data-testid={testId}
      title={on ? "Unstar: back among the other sessions" : "Star: list it apart, first (also first in the session pickers)"}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); onToggle(); }}>{on ? "★" : "☆"}</button>
  );
}
interface RemoteError { machine: string; error: string }
const ago = (iso: string | null) => {
  if (!iso) return "";
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
};
const LEVEL_ORDER = { alarm: 0, error: 1, warning: 2, busy: 3, ok: 4 };
const STATE_LABEL: Record<string, string> = { working: "working", needs_input: "needs you", error: "error", stalled: "stalled", idle: "idle", missing: "not found" };

/** What the next messages to a session run with (control commands of its composer); unset: the session's own. */
interface Controls { model?: string; variant?: string; agent?: string }
const COMMANDS: { name: string; args: string; help: string; providers?: Provider[] }[] = [
  { name: "model", args: "[provider/model | default]", help: "the model the next messages use (no argument: choose one)" },
  { name: "effort", args: "[level | default]", help: "the reasoning level (variant) of the next messages", providers: ["opencode", "codex"] },
  { name: "agent", args: "[name | default]", help: "the OpenCode agent (build, plan, …) of the next messages", providers: ["opencode"] },
  { name: "reset", args: "", help: "back to the session's own model, effort and agent" },
  { name: "help", args: "", help: "list these commands" },
];
/** The sound played when a session starts needing you: choose one, try it, set its volume, or use a file of your own. */
function SoundChooser({ sound, onSound }: { sound: string; onSound: (id: string) => void }) {
  const [volume, setVolume] = useState(savedVolume);
  const [err, setErr] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const [customName, setCustomName] = useState(customSoundName);
  const pickFile = (f: File | undefined) => {
    if (!f) return;
    if (f.size > MAX_CUSTOM_BYTES) { setErr("The sound file must be at most 1 MiB."); return; }
    const r = new FileReader();
    r.onload = () => {
      try {
        saveCustomSound(String(r.result), f.name);
      } catch {
        setErr("The browser could not keep this file (too large).");
        return;
      }
      setErr(null);
      setCustomName(f.name);
      onSound("custom");
      playSound("custom", volume);
    };
    r.readAsDataURL(f);
  };
  return (
    <span className="mon-sound row nowrap small" title="A sound when a session starts needing you">
      <span aria-hidden>🔔</span>
      <select value={sound} aria-label="Sound when a session needs you" data-testid="mon-sound"
        onChange={(e) => {
          const id = e.target.value;
          if (id === "custom" && !customSound()) { file.current?.click(); return; }
          onSound(id);
          playSound(id, volume);
        }}>
        {SOUNDS.map((s) => <option key={s.id} value={s.id}>{s.id === "custom" && customName ? `My own: ${customName}` : s.label}</option>)}
      </select>
      {sound === "custom" && <button type="button" className="link-btn small" onClick={() => file.current?.click()} title="Choose another sound file" data-testid="mon-sound-file">change…</button>}
      <input ref={file} type="file" accept="audio/*" hidden data-testid="mon-sound-input" onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
      {sound !== "off" && <>
        <input type="range" min={0} max={1} step={0.05} value={volume} aria-label="Volume" title={`Volume ${Math.round(volume * 100)}%`} data-testid="mon-sound-volume"
          onChange={(e) => { const v = Number(e.target.value); setVolume(v); saveVolume(v); }} onPointerUp={() => playSound(sound, volume)} />
        <button type="button" className="icon-btn small" onClick={() => playSound(sound, volume)} title="Play it" aria-label="Play the sound" data-testid="mon-sound-test">▶</button>
      </>}
      {err && <span className="warn small" role="alert">{err}</span>}
    </span>
  );
}

const commandsFor = (p: Provider) => COMMANDS.filter((c) => !c.providers || c.providers.includes(p));

// ---------------------------------------------------------------- sidebar

/** Sidebar of Agents: folders (the wiki folders, local folders you add, folders on a machine — `machine:/path`),
 * sessions found in them, and sessions added by id. Checked sessions are monitored on the main page. */
export function AgentsPanel({ workspaces, watched, onWatched, onAutoChanged }: { workspaces: WorkspaceInfo[]; watched: Watch[]; onWatched: (w: Watch[]) => void; onAutoChanged: () => void }) {
  const [extra, setExtra] = useState<{ path: string; name: string; exists: boolean; machine?: string | null }[]>([]);
  const [machines, setMachines] = useState<string[]>([]);
  const [remotePick, setRemotePick] = useState<string | null>(null); // the machine being browsed for a folder
  const [remoteErrs, setRemoteErrs] = useState<RemoteError[]>([]);
  // checked folders: their recent sessions are monitored automatically (server-side, so every browser agrees)
  const [auto, setAuto] = useState<AutoCfg | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showList, setShowList] = useState(() => localStorage.getItem("waw.mon.list") === "1");
  useEffect(() => { uiSet("waw.mon.list", showList ? "1" : "0"); }, [showList]);
  useEffect(() => {
    void get<AutoCfg>("/monitor/auto").then(setAuto).catch((e: ApiError) =>
      setErr(`Folder selection is unavailable (${e.message}). The server may be older than this page: restart it.`));
  }, []);
  const saveAuto = async (next: AutoCfg) => {
    setAuto(next);
    try {
      setAuto(await put<AutoCfg>("/monitor/auto", next));
      onAutoChanged();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const sel = auto?.folders ?? null;
  const setSel = (folders: string[]) => {
    if (!auto) return setErr("Folder selection is not loaded yet (or the server does not support it: restart the server).");
    void saveAuto({ ...auto, folders });
  };
  const [found, setFound] = useState<Found[] | null>(null);
  const [providers, setProviders] = useState<Record<string, boolean>>({});
  const [pick, setPick] = useState(false);
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<{ provider: Provider; id: string; label: string; machine: string }>({ provider: "opencode", id: "", label: "", machine: "" });
  const [more, setMore] = useState<Record<string, boolean>>({});
  const folders = useMemo(() => [
    ...workspaces.filter((w) => w.available).map((w) => ({ path: w.root, name: w.name, wiki: true, machine: null as string | null })),
    ...extra.filter((f) => !workspaces.some((w) => w.root === f.path)).map((f) => ({ path: f.path, name: f.name, wiki: false, machine: f.machine ?? null })),
  ], [workspaces, extra]);
  const chosen = sel ?? folders.map((f) => f.path);
  useEffect(() => { void get<{ folders: typeof extra }>("/monitor/folders").then((r) => setExtra(r.folders)).catch(() => undefined); }, []);
  useEffect(() => {
    void get<{ machines: MachineInfo[] }>("/machines").then((r) => setMachines(r.machines.filter((m) => m.kind === "machine" && m.name !== "local").map((m) => m.name))).catch(() => undefined);
  }, []);
  const discover = useCallback(async () => {
    if (!chosen.length) { setFound([]); return; }
    setBusy(true);
    try {
      const r = await get<{ sessions: Found[]; providers: Record<string, boolean>; remote_errors?: RemoteError[] }>(`/monitor/discover?folders=${encodeURIComponent(chosen.join("\n"))}`);
      setFound(r.sessions);
      setProviders(r.providers);
      setRemoteErrs(r.remote_errors ?? []);
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  }, [chosen.join("\n")]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (auto) void discover(); }, [discover, auto, showList]);
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === "visible") void discover(); }, 30000);
    return () => clearInterval(t);
  }, [discover]);
  const isWatched = (x: { provider: string; id: string; machine?: string | null }) => watched.some((w) => keyOf(w) === keyOf(x));
  const monitored = (x: Found) => isWatched(x) || x.auto;
  const toggle = (x: Found) => {
    if (isWatched(x)) return onWatched(watched.filter((w) => keyOf(w) !== keyOf(x)));
    if (x.auto && auto) { setFound((f) => f && f.map((y) => (keyOf(y) === keyOf(x) ? { ...y, auto: false, excluded: true } : y))); return void saveAuto({ ...auto, exclude: [...auto.exclude, keyOf(x)] }); }
    if (x.excluded && auto) setFound((f) => f && f.map((y) => (keyOf(y) === keyOf(x) ? { ...y, excluded: false } : y)));
    if (x.excluded && auto) void saveAuto({ ...auto, exclude: auto.exclude.filter((k) => k !== keyOf(x)) });
    onWatched([...watched, watchOf(x)]);
  };
  /** Monitor (or stop monitoring) every session of a folder at once. */
  const setAllOf = (list: Found[], on: boolean) => {
    const keys = new Set(list.map(keyOf));
    if (on) {
      const add = list.filter((x) => !monitored(x)).map(watchOf);
      if (auto) void saveAuto({ ...auto, exclude: auto.exclude.filter((k) => !keys.has(k)) });
      setFound((f) => f && f.map((y) => (keys.has(keyOf(y)) ? { ...y, excluded: false } : y)));
      onWatched([...watched, ...add.filter((a) => !list.find((x) => keyOf(x) === keyOf(a))?.excluded)]);
    } else {
      const autoKeys = list.filter((x) => x.auto).map(keyOf);
      if (auto && autoKeys.length) void saveAuto({ ...auto, exclude: [...new Set([...auto.exclude, ...autoKeys])] });
      setFound((f) => f && f.map((y) => (keys.has(keyOf(y)) && y.auto ? { ...y, auto: false, excluded: true } : y)));
      onWatched(watched.filter((w) => !keys.has(keyOf(w))));
    }
  };
  const addFolder = async (p: string) => {
    try {
      const r = await put<{ folders: typeof extra }>("/monitor/folders", { folders: [...extra.map((f) => f.path), p] });
      setExtra(r.folders);
      setSel([...chosen, p]);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const removeFolder = async (p: string) => {
    const r = await put<{ folders: typeof extra }>("/monitor/folders", { folders: extra.map((f) => f.path).filter((x) => x !== p) });
    setExtra(r.folders);
    setSel(chosen.filter((x) => x !== p));
  };
  const addManual = async () => {
    const id = manual.id.trim();
    if (!id) return;
    setErr(null);
    try {
      const w: Watch = { ...watchOf({ provider: manual.provider, id, machine: manual.machine || null }), ...(manual.label.trim() ? { label: manual.label.trim() } : {}) };
      const r = await post<{ found: boolean; title: string | null }>("/monitor/watched", w);
      onWatched([w, ...watched.filter((x) => keyOf(x) !== keyOf(w))]);
      if (!r.found) setErr(`Added, but no ${PROV_LABEL[manual.provider]} session ${id} was found on ${manual.machine || "this machine"} (yet).`);
      setManual({ ...manual, id: "", label: "" });
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const q = filter.trim().toLowerCase();
  const byFolder = useMemo(() => {
    const m = new Map<string, Found[]>();
    const starred = (found ?? []).filter((s) => s.starred);
    if (starred.length) m.set(STARRED, []);
    for (const s of found ?? []) {
      if (q && !`${s.label ?? ""} ${s.title ?? ""} ${s.id} ${s.provider} ${s.directory ?? ""}`.toLowerCase().includes(q)) continue;
      const k = s.starred ? STARRED : s.folder;
      m.set(k, [...(m.get(k) ?? []), s]);
    }
    if (m.get(STARRED)?.length === 0) m.delete(STARRED);
    return m;
  }, [found, q]);
  const applyStar = useCallback((key: string, on: boolean) => setFound((f) => f && f.map((y) => (keyOf(y) === key ? { ...y, starred: on } : y))), []);
  useStarEvents(applyStar);
  return (
    <div className="agents-panel" data-testid="agents-panel">
      <div className="local-head"><b>Agents</b><span className="spacer" />
        <button className="icon-btn small" title="Find sessions again" onClick={() => void discover()} disabled={busy}>↻</button></div>
      <div className="agents-section">
        <div className="label">Folders <span className="spacer" /><button className="link-btn small" onClick={() => setPick(true)} data-testid="mon-add-folder">+ add folder</button>
          {machines.length > 0 && <select className="mon-add-remote small" value="" aria-label="Add a folder on a machine" onChange={(e) => { if (e.target.value) setRemotePick(e.target.value); }}
            title="Add a folder on a machine (Machines view): its sessions are read there over SSH" data-testid="mon-add-remote">
            <option value="">+ on a machine…</option>
            {machines.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>}</div>
        <div className="muted small">Sessions of the checked folders are monitored when active in the last{" "}
          <select value={auto?.days ?? 7} aria-label="Days of activity" onChange={(e) => auto && void saveAuto({ ...auto, days: Number(e.target.value) })} data-testid="mon-days">
            {[1, 3, 7, 14, 30, 90].map((d) => <option key={d} value={d}>{d} day{d > 1 ? "s" : ""}</option>)}
            <option value={0}>— (none: pick them below)</option>
          </select>
        </div>
        {err && !showList && <div className="error-text small" data-testid="mon-err">{err}</div>}
        {remoteErrs.map((e) => <div key={e.machine} className="error-text small" data-testid="mon-remote-err" title={e.error}>{e.machine}: {e.error}</div>)}
        {folders.map((f) => (
          <label key={f.path} className="agents-check small" title={f.path}>
            <input type="checkbox" checked={chosen.includes(f.path)} onChange={(e) => setSel(e.target.checked ? [...chosen, f.path] : chosen.filter((x) => x !== f.path))} data-testid="mon-folder" data-path={f.path} />
            <span className="agents-session-name">{f.name}</span>
            <span className={f.machine ? "chip mon-machine" : "muted"}>{f.wiki ? "wiki" : f.machine ? `@${f.machine}` : "local"}</span>
            {!f.wiki && <button className="icon-btn small" title="Remove this folder from the list" onClick={(e) => { e.preventDefault(); void removeFolder(f.path); }}>✕</button>}
          </label>
        ))}
      </div>
      <div className="agents-section">
        <div className="label">Add a session by its id</div>
        <div className="row nowrap mon-manual">
          <select value={manual.provider} aria-label="Agent of the session to add" onChange={(e) => setManual({ ...manual, provider: e.target.value as Provider })} data-testid="mon-manual-provider">
            {(["opencode", "codex", "claude"] as Provider[]).map((p) => <option key={p} value={p}>{PROV_LABEL[p]}{providers[p] === false ? " (not installed)" : ""}</option>)}
          </select>
          <input value={manual.id} aria-label="Session id to add" onChange={(e) => setManual({ ...manual, id: e.target.value })} placeholder={manual.provider === "opencode" ? "ses_…" : "session UUID"} className="mono"
            onKeyDown={(e) => { if (e.key === "Enter") void addManual(); }} data-testid="mon-manual-id" />
        </div>
        {machines.length > 0 && <div className="row nowrap mon-manual">
          <select value={manual.machine} aria-label="Machine of the session to add" onChange={(e) => setManual({ ...manual, machine: e.target.value })} title="Where the session is" data-testid="mon-manual-machine">
            <option value="">on this server</option>
            {machines.map((m) => <option key={m} value={m}>on {m}</option>)}
          </select>
        </div>}
        <div className="row nowrap mon-manual">
          <input value={manual.label} aria-label="Name to show (optional)" onChange={(e) => setManual({ ...manual, label: e.target.value })} placeholder="name to show (optional)" data-testid="mon-manual-label"
            onKeyDown={(e) => { if (e.key === "Enter") void addManual(); }} />
          <button className="btn small" disabled={!manual.id.trim()} onClick={() => void addManual()} data-testid="mon-manual-add">Add</button>
        </div>
      </div>
      <div className={`agents-section agents-sessions ${showList ? "" : "folded"}`}>
        <button className="link-btn small agents-list-toggle" onClick={() => setShowList(!showList)} data-testid="mon-list-toggle" aria-expanded={showList}>
          {showList ? "▾" : "▸"} All sessions in these folders{found ? ` (${found.length})` : ""} — add older ones, remove some
        </button>
        {showList && <>
        <input className="mon-filter" value={filter} aria-label="Filter the sessions found" onChange={(e) => setFilter(e.target.value)} placeholder="filter by title, id, folder" />
        {err && <div className="error-text small">{err}</div>}
        {busy && !found && <div className="muted small">Looking for sessions…</div>}
        {found && byFolder.size === 0 && <div className="muted small">No OpenCode, Codex or Claude Code sessions in these folders.</div>}
        {[...byFolder.entries()].map(([folder, list]) => (
          <div key={folder} className={`agents-group ${folder === STARRED ? "agents-starred" : ""}`} data-testid={folder === STARRED ? "mon-found-starred" : undefined}>
            <label className="agents-check small agents-group-head" title={folder === STARRED ? "Your starred sessions" : `${folder}\nSelect all: monitor every session of this folder`}>
              <input type="checkbox" checked={list.every(monitored)} ref={(el) => { if (el) el.indeterminate = !list.every(monitored) && list.some(monitored); }}
                onChange={(e) => setAllOf(list, e.target.checked)} data-testid="mon-found-folder" />
              <b>{folder === STARRED ? "★ Starred" : list[0].folder_name}</b> <span className="muted">({list.length})</span>
            </label>
            {(more[folder] ? list : list.slice(0, 30)).map((s) => (
              <label key={keyOf(s)} className="agents-check small agents-session" title={`${s.directory ?? ""}\n${s.id}`}>
                <input type="checkbox" checked={monitored(s)} onChange={() => toggle(s)} data-testid="mon-found" data-key={keyOf(s)} data-auto={s.auto ? "1" : "0"} />
                <span className={`mon-prov ${s.provider}`}>{s.provider === "opencode" ? "OC" : s.provider === "codex" ? "CX" : "CL"}</span>
                <StarButton on={!!s.starred} testId="mon-found-star" onToggle={() => void setStar(s, !s.starred).catch((e: ApiError) => setErr(e.message))} />
                <span className="agents-session-name">{s.label || s.title || s.id}</span>
                <span className="muted">{folder === STARRED ? `${s.folder_name} · ` : ""}{ago(s.updated_at)}</span>
              </label>
            ))}
            {list.length > 30 && !more[folder] && <button className="link-btn small" onClick={() => setMore({ ...more, [folder]: true })}>{list.length - 30} more…</button>}
          </div>
        ))}
        </>}
      </div>
      {pick && <FolderPicker title="Add a folder" hint="Its OpenCode, Codex and Claude Code sessions can be monitored." confirmLabel="Add this folder"
        onClose={() => setPick(false)} onChoose={(p) => { setPick(false); void addFolder(p); }} />}
      {remotePick && <FolderPicker title={`Add a folder on ${remotePick}`} machine={remotePick} confirmLabel="Add this folder"
        hint="Its OpenCode, Codex and Claude Code sessions (made on that machine) are read there over SSH."
        onClose={() => setRemotePick(null)} onChoose={(p) => { const m = remotePick; setRemotePick(null); void addFolder(`${m}:${p}`); }} />}
    </div>
  );
}

// ---------------------------------------------------------------- main page

/**
 * The monitored sessions at a glance — those that need you first (they are flagged and counted in the tab title and
 * on the Agents icon). Click one to put it on stage: 80 % of the page for its conversation, where you can continue
 * it; the other sessions stay in a narrow column.
 */
export default function AgentMonitor({ watched, onWatched, visible, onAlarms, autoVersion = 0, workspaces = [], onReviewChanges }: {
  watched: Watch[]; onWatched: (w: Watch[]) => void; visible: boolean; onAlarms: (n: number) => void; autoVersion?: number;
  /** the open folders: a session working in one of them can have its uncommitted changes reviewed there */
  workspaces?: WorkspaceInfo[]; onReviewChanges?: (workspaceId: string) => void;
}) {
  const [items, setItems] = useState<MonItem[] | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [groupBy, setGroupBy] = usePersistentState<"project" | "status">("mon.groupBy", "project");
  const [todayOpen, setTodayOpen] = usePersistentState("mon.todayOpen", false);
  const [query, setQuery] = useState("");
  const [tagSel, setTagSel] = useState<string[]>([]);
  const [prio, setPrio] = useState<"all" | Priority>("all");
  const [newOnly, setNewOnly] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const kept = useRef<Kept>(new Map()).current;
  const [checked, setChecked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [remoteErrs, setRemoteErrs] = useState<RemoteError[]>([]);
  const [stage, setStage] = useState<string | null>(() => localStorage.getItem("waw.mon.stage"));
  const listPane = usePane("mon.list", 220, 140, 900);
  const [stageFolded, setStageFolded] = usePersistentState("mon.stageFolded", false); // the session view folded: the list takes the width
  const [notify, setNotify] = useState(() => localStorage.getItem("waw.mon.notify") === "1");
  const alarmed = useRef<Set<string> | null>(null); // null until the first check: what already needs you then makes no sound
  const [sound, setSound] = useState(savedSound);
  const soundRef = useRef(sound);
  soundRef.current = sound;
  useEffect(() => { if (stage) localStorage.setItem("waw.mon.stage", stage); else localStorage.removeItem("waw.mon.stage"); }, [stage]);
  useEffect(() => { localStorage.setItem("waw.mon.notify", notify ? "1" : "0"); }, [notify]);
  const wkey = watched.map(keyOf).join(",");
  // checks overlap (polls, Refresh all, after an edit): only the latest one started is shown; a local edit also
  // drops the checks still on their way (they may predate it)
  const seq = useRef(0);
  const inflight = useRef(0); // "Checking…" while any check is on its way (also one whose answer is dropped)
  const refresh = useCallback(async (force = false) => {
    const mine = ++seq.current;
    inflight.current++;
    setBusy(true);
    try {
      const r = await get<{ items: MonItem[]; alarms: number; checked_at: string; remote_errors?: RemoteError[] }>(`/monitor/status${force ? "?refresh=1" : ""}`);
      if (mine !== seq.current) return;
      setItems(r.items);
      setRemoteErrs(r.remote_errors ?? []);
      setChecked(r.checked_at);
      onAlarms(r.alarms);
      setErr(null);
      // a notification when a session starts needing you
      const now = new Set(r.items.filter((i) => i.status.level === "alarm").map(keyOf));
      const before = alarmed.current ?? new Set<string>();
      if (notify && "Notification" in window && Notification.permission === "granted") {
        for (const i of r.items) if (now.has(keyOf(i)) && !before.has(keyOf(i))) new Notification(`${i.label ?? i.title ?? i.id} needs you`, { body: i.status.reason });
      }
      // …and a sound (once per check, however many started needing you)
      if (alarmed.current && [...now].some((k) => !before.has(k))) playSound(soundRef.current);
      alarmed.current = now;
    } catch (e) {
      if (mine === seq.current) setErr((e as ApiError).message);
    } finally {
      inflight.current--;
      if (!inflight.current) setBusy(false);
    }
  }, [wkey, onAlarms, notify, autoVersion]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === "visible") void refresh(); }, visible ? 8000 : 30000);
    return () => clearInterval(t);
  }, [visible, refresh]);
  // selection (for Delete selected), grouped by folder
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const pick = (list: MonItem[], on: boolean) => setPicked((p) => { const n = new Set(p); for (const i of list) on ? n.add(keyOf(i)) : n.delete(keyOf(i)); return n; });
  const renameItem = async (i: MonItem) => {
    const own = i.provider === "opencode";
    const name = window.prompt(own ? "Rename this OpenCode session (its own title, shown in OpenCode too):"
      : `Name to show for this ${PROV_LABEL[i.provider]} session (empty: its own title):`, i.label ?? i.title ?? "");
    if (name === null) return;
    try {
      const r = await put<{ native: boolean }>(`/monitor/session/${i.provider}/${encodeURIComponent(i.id)}/label${onMachine(i)}`, { label: name });
      if (own && name.trim() && !r.native) setErr("OpenCode could not rename it (v1, or its server is not running): the new name is shown only here.");
      window.dispatchEvent(new Event("waw-session-renamed"));
      await refresh();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const removeItems = async (list: MonItem[]) => {
    if (!list.length) return;
    const names = list.slice(0, 8).map((i) => `• ${i.label ?? i.title ?? i.id} (${PROV_LABEL[i.provider]})`).join("\n");
    const ok = await confirmAction({
      title: list.length === 1 ? "Delete this session?" : `Delete ${list.length} sessions?`,
      message: `${names}${list.length > 8 ? `\n… and ${list.length - 8} more` : ""}\n\nThey are deleted permanently from OpenCode / Codex / Claude Code (their conversation history is gone) — not only from this monitor.`,
      confirmLabel: list.length === 1 ? "Delete session" : `Delete ${list.length} sessions`,
    });
    if (!ok) return;
    try {
      const r = await post<{ deleted: string[]; failed: { id: string; error: string }[] }>("/monitor/delete", { sessions: list.map(watchOf) });
      const gone = new Set(r.deleted);
      onWatched(watched.filter((w) => !gone.has(keyOf(w))));
      setPicked((p) => new Set([...p].filter((k) => !gone.has(k))));
      if (stage && gone.has(stage)) setStage(null);
      if (r.failed.length) setErr(`Not deleted: ${r.failed.map((f) => `${f.id} (${f.error})`).join("; ")}`);
      await refresh();
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const sorted = (items ?? []).slice().sort((a, b) => (a.status.level === "alarm" ? 0 : 1) - (b.status.level === "alarm" ? 0 : 1)
    || PRIO_RANK[dashOf(a).priority] - PRIO_RANK[dashOf(b).priority]
    || LEVEL_ORDER[a.status.level] - LEVEL_ORDER[b.status.level] || (b.status.updated_at ?? "").localeCompare(a.status.updated_at ?? ""));
  const byKey = useMemo(() => new Map((items ?? []).map((i) => [keyOf(i), i])), [items]);
  const byKeyRef = useRef(byKey);
  byKeyRef.current = byKey;
  const allTags = useMemo(() => [...new Set((items ?? []).flatMap((i) => dashOf(i).tags))].sort((a, b) => a.localeCompare(b)), [items]);
  // a tag no session has any more is no longer filtered by (it could not be unchosen)
  useEffect(() => { if (items) setTagSel((s) => (s.some((t) => !allTags.includes(t)) ? s.filter((t) => allTags.includes(t)) : s)); }, [allTags, items]);
  const allGroups = useMemo(() => [...new Set((items ?? []).map((i) => dashOf(i).group).filter(Boolean))].sort((a, b) => a.localeCompare(b)), [items]);
  const q = query.trim().toLowerCase();
  const filtering = !!(q || tagSel.length || prio !== "all" || newOnly);
  const shown = sorted.filter((i) => {
    const d = dashOf(i);
    if (prio !== "all" && d.priority !== prio) return false;
    if (newOnly && !d.changes.length) return false;
    if (tagSel.length && !tagSel.some((t) => d.tags.includes(t))) return false;
    return !q || `${nameOf(i)} ${i.title ?? ""} ${i.id} ${i.provider} ${i.folder_name ?? ""} ${i.directory ?? ""} ${d.notes} ${d.tags.join(" ")} ${d.group} ${d.goal} ${d.current} ${d.next}`.toLowerCase().includes(q);
  });
  interface Group { id: string; label: string; list: MonItem[]; starred?: boolean; bucket?: Bucket; empty?: string | null }
  const groups: Group[] = (() => {
    if (groupBy === "status") return BUCKETS.map((b) => ({ id: b.id, label: b.label, bucket: b.id, empty: b.empty, list: shown.filter((i) => bucketOf(i) === b.id) }));
    const m = new Map<string, MonItem[]>();
    if (shown.some((i) => i.starred)) m.set(STARRED, []);
    for (const i of shown) { const f = i.starred ? STARRED : dashOf(i).group || i.folder_name || i.directory || "other"; m.set(f, [...(m.get(f) ?? []), i]); }
    return [...m.entries()].map(([id, list]) => ({ id, label: id === STARRED ? "★ Starred" : id, list, starred: id === STARRED }));
  })();
  const applyStar = useCallback((key: string, on: boolean) => setItems((xs) => xs && xs.map((y) => (keyOf(y) === key ? { ...y, starred: on } : y))), []);
  useStarEvents(applyStar);
  const pickedItems = shown.filter((i) => picked.has(keyOf(i))); // only what is shown: hidden ones are never deleted unseen
  const staged = sorted.find((i) => keyOf(i) === stage) ?? null;
  const count = (l: string) => (items ?? []).filter((i) => i.status.level === l).length;
  const inBucket = (b: Bucket) => (items ?? []).filter((i) => bucketOf(i) === b).length;
  const unseen = sorted.filter((i) => dashOf(i).changes.length > 0);
  const unwatch = async (i: MonItem) => {
    if ((i as MonItem & { auto?: boolean }).auto) {
      const cfg = await get<AutoCfg>("/monitor/auto");
      await put("/monitor/auto", { ...cfg, exclude: [...cfg.exclude, keyOf(i)] });
    } else onWatched(watched.filter((w) => keyOf(w) !== keyOf(i)));
    if (stage === keyOf(i)) setStage(null);
    void refresh();
  };
  const patchLocal = (keys: Set<string>, patch: (y: MonItem) => Partial<DashMeta>) => {
    seq.current++;
    setItems((xs) => xs && xs.map((y) => (keys.has(keyOf(y)) ? { ...y, dashboard: { ...y.dashboard, ...patch(y) } } : y)));
  };
  /** Save what you keep about a session (shown at once); throws when it could not be saved (the caller keeps the draft). */
  const editDash = async (i: MonItem, patch: DashEdit) => {
    const k = keyOf(i);
    const before = { ...(byKeyRef.current.get(k)?.dashboard ?? {}) };
    patchLocal(new Set([k]), () => patch);
    try {
      await saveDash(i, patch);
    } catch (e) {
      // back to what was shown before, unless a later check already brought newer data
      patchLocal(new Set([k]), (y) => {
        const now = (y.dashboard ?? {}) as Record<string, unknown>;
        const mine = patch as Record<string, unknown>;
        const old = before as Record<string, unknown>;
        return Object.fromEntries(Object.keys(mine).map((f) => [f, now[f] === mine[f] ? old[f] : now[f]])) as Partial<DashMeta>;
      });
      setErr(`Not saved: ${(e as ApiError).message}`);
      throw e;
    } finally {
      void refresh();
    }
  };
  /** Acknowledge what is new since the last visit (the server keeps the cursor seen); what failed is shown new again. */
  const markSeen = async (list: MonItem[]) => {
    const todo = list.filter((i) => dashOf(i).changes.length && dashOf(i).cursor);
    if (!todo.length) return;
    const was = new Map(todo.map((i) => [keyOf(i), dashOf(i).changes]));
    patchLocal(new Set(was.keys()), () => ({ changes: [] }));
    const res = await Promise.allSettled(todo.map((i) => saveDash(i, { seen: dashOf(i).cursor })));
    const failed = todo.filter((_, n) => res[n].status === "rejected");
    if (failed.length) {
      patchLocal(new Set(failed.map(keyOf)), (y) => ({ changes: dashOf(y).changes.length ? dashOf(y).changes : was.get(keyOf(y)) ?? [] }));
      const why = (res.find((r) => r.status === "rejected") as PromiseRejectedResult).reason as ApiError;
      setErr(`Could not mark ${failed.length === 1 ? nameOf(failed[0]) : `${failed.length} sessions`} seen: ${why?.message ?? why}`);
      void refresh(); // what the server has (the next check would show it too)
    }
  };
  /** Seen up to `cursor` (acknowledged by its open conversation): clear what is new, unless it moved on since. */
  const seenLocal = (key: string, cursor: string) =>
    patchLocal(new Set([key]), (y) => (dashOf(y).cursor === cursor ? { changes: [] } : {}));
  const navigate = (key: string) => {
    setStage(key);
    requestAnimationFrame(() => document.querySelector(`[data-testid="mon-card-wrap"][data-key="${CSS.escape(key)}"]`)?.scrollIntoView({ block: "nearest" }));
  };
  const terminal = async (i: MonItem) => {
    try {
      await post(`/monitor/session/${i.provider}/${encodeURIComponent(i.id)}/terminal${onMachine(i)}`);
      setInfo(`A terminal tab with ${nameOf(i)}${i.machine ? ` (on ${i.machine})` : ""} is open in the Terminal view.`);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const wsFor = (i: MonItem): WorkspaceInfo | null => {
    const dir = i.directory;
    if (i.machine || !dir || !onReviewChanges) return null;
    return workspaces.filter((w) => w.available && (dir === w.root || dir.startsWith(`${w.root.replace(/\/$/, "")}/`))).sort((a, b) => b.root.length - a.root.length)[0] ?? null;
  };
  const ctx: TileCtx = {
    byKey, dependents: (i) => sorted.filter((x) => dashOf(x).depends_on.includes(keyOf(i))), navigate, tagSel,
    toggleTag: (t) => setTagSel((s) => (s.includes(t) ? s.filter((x) => x !== t) : [...s, t])),
    onEdit: (i) => setEditing(keyOf(i)), onSeen: (i) => void markSeen([i]), onTerminal: (i) => void terminal(i),
    onPark: (i) => void editDash(i, { parked: !dashOf(i).parked }).catch(() => undefined), wsFor, onReview: (w) => onReviewChanges?.(w.id),
    onSent: () => void refresh(), onError: setErr, showGroup: groupBy === "status", kept, seenLocal,
  };
  // the session being edited stays edited if a check no longer lists it (removed elsewhere): you are told
  const editingLast = useRef<MonItem | null>(null);
  const editingNow = editing ? byKey.get(editing) ?? null : null;
  if (editingNow) editingLast.current = editingNow;
  else if (!editing) editingLast.current = null;
  const editingItem = editingNow ?? (editing && editingLast.current && keyOf(editingLast.current) === editing ? editingLast.current : null);
  return (
    <div className={`agent-monitor ${staged ? "staged" : ""}`} data-testid="agent-monitor">
      <div className="dash-bar">
        <h2>Agents</h2>
        {count("alarm") > 0 && <span className="chip dash-alarm" data-testid="mon-alarms">{count("alarm")} need you</span>}
        <span className="chip dash-error">{count("error")} errors</span>
        <span className="chip" data-testid="mon-count-working">{inBucket("working")} working</span>
        <span className="chip mon-review-chip" data-testid="mon-count-review" title="Idle with something new you have not seen">{inBucket("review")} to review</span>
        <span className="chip dash-ok" data-testid="mon-count-idle" title="Idle, nothing new since your last visit">{inBucket("idle")} idle</span>
        {inBucket("missing") > 0 && <span className="chip dash-error" data-testid="mon-count-missing">{inBucket("missing")} not found</span>}
        {inBucket("parked") > 0 && <span className="chip mon-parked" data-testid="mon-count-parked">{inBucket("parked")} parked</span>}
        {unseen.length > 0 && <>
          <span className="chip mon-new-chip" data-testid="mon-unseen-count" title="Sessions with something new since your last visit">{unseen.length} new since your last visit</span>
          <button className="link-btn small" onClick={() => void markSeen(unseen)} data-testid="mon-seen-all">mark all seen</button>
        </>}
        <span className="spacer" />
        {checked && <span className="muted small" data-testid="mon-checked">checked {ago(checked)}</span>}
        <label className="small" title="A browser notification when a session starts needing you">
          <input type="checkbox" checked={notify} onChange={(e) => { setNotify(e.target.checked); if (e.target.checked && "Notification" in window && Notification.permission === "default") void Notification.requestPermission(); }} /> notify me
        </label>
        <SoundChooser sound={sound} onSound={(id) => { setSound(id); saveSound(id); }} />
        {pickedItems.length > 0 && <>
          <span className="small">{pickedItems.length} selected</span>
          <button className="btn small danger" onClick={() => void removeItems(pickedItems)} data-testid="mon-delete-selected">Delete selected</button>
          <button className="link-btn small" onClick={() => setPicked(new Set())}>clear</button>
        </>}
        <button className="btn small primary" disabled={busy} onClick={() => void refresh(true)} data-testid="mon-refresh" title="Check every session again now (also done every few seconds)">{busy ? "Checking…" : "Refresh all"}</button>
      </div>
      {err && <div className="banner warn small" role="alert">{err}</div>}
      {info && <div className="banner small mon-info" role="status" data-testid="mon-info">{info} <button className="link-btn small" onClick={() => setInfo(null)}>dismiss</button></div>}
      {remoteErrs.map((e) => <div key={e.machine} className="banner warn small" data-testid="mon-remote-banner">Sessions on {e.machine} could not be read: {e.error}</div>)}
      {items && items.length === 0 && <div className="muted dev-hint" data-testid="mon-empty">No session to monitor: check folders in the sidebar (their recent sessions are monitored), widen the time window, or add a session by its id.</div>}
      {items && items.length > 0 && !staged && <TodayOverview items={sorted} open={todayOpen} onToggle={() => setTodayOpen(!todayOpen)} onOpen={navigate} />}
      {items && items.length > 0 && (
        <div className="mon-filters" role="search" aria-label="Group and filter the sessions" data-testid="mon-filters">
          <span className="mode-switch" role="group" aria-label="Group the sessions">
            <button className={groupBy === "status" ? "active" : ""} aria-pressed={groupBy === "status"} onClick={() => setGroupBy("status")} data-testid="mon-groupby-status"
              title="Needs you, Working, Ready for review, Parked">By status</button>
            <button className={groupBy === "project" ? "active" : ""} aria-pressed={groupBy === "project"} onClick={() => setGroupBy("project")} data-testid="mon-groupby-project"
              title="By the task group you gave them, else by folder (starred first)">By project</button>
          </span>
          <input type="search" className="mon-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search names, notes, tags, goals"
            aria-label="Search the sessions" data-testid="mon-search" />
          <select value={prio} onChange={(e) => setPrio(e.target.value as "all" | Priority)} aria-label="Show the sessions of a priority" data-testid="mon-filter-priority">
            <option value="all">All priorities</option>
            {(["high", "normal", "low"] as Priority[]).map((p) => <option key={p} value={p}>{PRIO_LABEL[p]} priority</option>)}
          </select>
          <label className="small nowrap"><input type="checkbox" checked={newOnly} onChange={(e) => setNewOnly(e.target.checked)} data-testid="mon-filter-new" /> new only</label>
          {allTags.length > 0 && <span className="mon-tags" role="group" aria-label="Filter by tag">
            {allTags.map((t) => <button key={t} className={`mon-tag ${tagSel.includes(t) ? "on" : ""}`} aria-pressed={tagSel.includes(t)} onClick={() => ctx.toggleTag(t)} data-testid="mon-filter-tag" data-tag={t}>#{t}</button>)}
          </span>}
          {filtering && <>
            <span className="muted small" data-testid="mon-filter-count" aria-live="polite">{shown.length} of {sorted.length} shown</span>
            <button className="link-btn small" onClick={() => { setQuery(""); setTagSel([]); setPrio("all"); setNewOnly(false); }} data-testid="mon-filter-clear">clear filters</button>
          </>}
        </div>
      )}
      <div className={`mon-body ${staged && stageFolded && !listPane.folded ? "list-only" : ""}`}>
        {(!staged || !listPane.folded) && <div className={staged ? "mon-list" : "mon-groups"} style={staged ? { width: listPane.size } : undefined}>
          {filtering && shown.length === 0 && <div className="muted small" data-testid="mon-filter-empty">No session matches these filters.</div>}
          {groups.filter((g) => g.list.length > 0 || (!staged && !filtering && g.bucket && g.empty)).map((g) => {
            const list = g.list;
            const all = list.length > 0 && list.every((i) => picked.has(keyOf(i)));
            return (
              <div role="group" key={g.id} className={`mon-group ${g.starred ? "mon-starred" : ""} ${g.bucket ? `mon-bucket ${g.bucket}` : ""}`} data-testid="mon-group" aria-label={g.label}
                data-starred={g.starred ? "1" : undefined} data-bucket={g.bucket} data-group={g.bucket ? undefined : g.id === STARRED ? "starred" : g.id}>
                <label className="mon-group-head small">
                  <input type="checkbox" checked={all} disabled={!list.length} ref={(el) => { if (el) el.indeterminate = !all && list.some((i) => picked.has(keyOf(i))); }}
                    onChange={() => pick(list, !all)} title="Select all sessions of this group" data-testid="mon-select-folder" />
                  <b>{g.label}</b> <span className="muted">({list.length})</span>
                </label>
                {list.length === 0 && <div className="muted small mon-group-empty">{g.empty}</div>}
                <div className={staged ? "mon-group-list" : "dash-grid"}>
                  {list.map((i) => {
                    const d = dashOf(i);
                    return (
                      <div key={keyOf(i)} className="mon-card-wrap" data-testid="mon-card-wrap" data-key={keyOf(i)} data-priority={d.priority} data-bucket={bucketOf(i)}
                        data-parked={d.parked ? "1" : "0"} data-unseen={d.changes.length ? "1" : "0"}>
                        <input type="checkbox" className="mon-pick" checked={picked.has(keyOf(i))} onChange={() => pick([i], !picked.has(keyOf(i)))} aria-label={`Select ${nameOf(i)}`} data-testid="mon-pick" />
                        <MonTile item={i} compact={!!staged} active={keyOf(i) === stage} onOpen={() => setStage(keyOf(i) === stage ? null : keyOf(i))} ctx={ctx}
                          actions={<span className="mon-card-actions">
                            <StarButton on={!!i.starred} testId="mon-star" onToggle={() => void setStar(i, !i.starred).catch((e: ApiError) => setErr(e.message))} />
                            <button className="icon-btn small" title={d.parked ? "Unpark: back among the active sessions" : "Park: set it aside (its own group)"} aria-pressed={d.parked}
                              aria-label={d.parked ? "Unpark" : "Park"} onClick={() => ctx.onPark(i)} data-testid="mon-park">{d.parked ? "▶" : "⏸"}</button>
                            <button className="icon-btn small" title="Rename (OpenCode: its own title; others: the name shown here)" aria-label="Rename" onClick={() => void renameItem(i)} data-testid="mon-rename">✎</button>
                            <button className="icon-btn small" title="Delete this session" aria-label="Delete" onClick={() => void removeItems([i])} data-testid="mon-delete">🗑</button>
                          </span>} />
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>}
        {staged && stageFolded && !listPane.folded && <FoldStrip label="Session" side="right" onShow={() => setStageFolded(false)} testId="mon-stage-unfold" />}
        {staged && !(stageFolded && !listPane.folded) && <Splitter dir="x" side="before" pane={listPane} label="session list" testId="mon-list-splitter"
          other={{ label: "session view", onFold: () => setStageFolded(true) }} />}
        {staged && !(stageFolded && !listPane.folded) && <SessionStage key={keyOf(staged)} item={staged} onClose={() => setStage(null)} onUnwatch={() => void unwatch(staged)} onChanged={() => void refresh()}
          onRename={() => void renameItem(staged)} onDelete={() => void removeItems([staged])} visible={visible} ctx={ctx}
          onStar={() => void setStar(staged, !staged.starred).catch((e: ApiError) => setErr(e.message))} onSaveNotes={(notes) => editDash(staged, { notes })} />}
      </div>
      {editingItem && <DashEditor item={editingItem} gone={!editingNow} items={sorted} groups={allGroups} onClose={() => setEditing(null)}
        onSave={async (patch) => { await editDash(editingItem, patch); setEditing(null); }} />}
    </div>
  );
}

interface TileCtx {
  byKey: Map<string, MonItem>; dependents: (i: MonItem) => MonItem[]; navigate: (key: string) => void;
  tagSel: string[]; toggleTag: (t: string) => void; onEdit: (i: MonItem) => void; onSeen: (i: MonItem) => void; onTerminal: (i: MonItem) => void;
  onPark: (i: MonItem) => void; wsFor: (i: MonItem) => WorkspaceInfo | null; onReview: (w: WorkspaceInfo) => void;
  onSent: () => void; onError: (m: string) => void; showGroup: boolean; kept: Kept;
  seenLocal: (key: string, cursor: string) => void;
}

function MonCard({ item: i, compact, active, onOpen }: { item: MonItem; compact: boolean; active: boolean; onOpen: () => void }) {
  const name = nameOf(i);
  return (
    <button className={`mon-card ${i.status.level} ${compact ? "compact" : ""} ${active ? "active" : ""}`} onClick={onOpen} aria-pressed={active} aria-current={active ? "true" : undefined}
      data-testid="mon-card" data-key={keyOf(i)} data-state={i.status.state} data-level={i.status.level} title={`${PROV_LABEL[i.provider]} · ${i.id}${i.machine ? ` on ${i.machine}` : ""}\n${i.directory ?? ""}`}>
      <div className="dash-card-head">
        <span className={`dash-dot ${i.status.level}`} aria-hidden />
        <b className="dash-name">{name}</b>
        <span className={`chip mon-state ${i.status.state}`} data-testid="mon-state">{STATE_LABEL[i.status.state] ?? i.status.state}</span>
      </div>
      <div className="muted small mon-meta"><span className={`mon-prov ${i.provider}`}>{PROV_LABEL[i.provider]}</span>{i.machine && <span className="chip mon-machine" data-testid="mon-machine">@{i.machine}</span>} {i.folder_name ?? i.directory ?? ""} · {ago(i.status.updated_at)}</div>
      {!compact && <div className={`small mon-reason ${i.status.level}`}>{i.status.reason}</div>}
      {!compact && i.status.last_text && <div className="muted small mon-last">{i.status.last_text.slice(-240)}</div>}
    </button>
  );
}

/** A link to another monitored session (a dependency, a session waiting on this one, a related one), with its status. */
function LinkChip({ k, item, kind, onNavigate }: { k: string; item: MonItem | undefined; kind: "dep" | "blocks" | "related"; onNavigate: (key: string) => void }) {
  if (!item) return <span className="mon-link missing small" data-testid={`mon-${kind}`} data-key={k} title={`${k}: not monitored here`}>{k.split(":")[1]?.slice(0, 14) ?? k} · not monitored</span>;
  const state = STATE_LABEL[item.status.state] ?? item.status.state;
  return (
    <button className={`mon-link small ${item.status.level}`} data-testid={`mon-${kind}`} data-key={k} data-state={item.status.state}
      onClick={(e) => { e.stopPropagation(); onNavigate(k); }} title={`Open ${nameOf(item)} (${state})`} aria-label={`${nameOf(item)}, ${state}: open it`}>
      <span className={`dash-dot ${item.status.level}`} aria-hidden /><span className="mon-link-name">{nameOf(item)}</span><span className="muted">{state}</span>
    </button>
  );
}

/** Waits on / blocks / related: the links of a session, each with its status, a click away. */
function MonLinks({ item, ctx }: { item: MonItem; ctx: TileCtx }) {
  const d = dashOf(item);
  const blocks = ctx.dependents(item);
  const waiting = d.depends_on.filter((k) => { const x = ctx.byKey.get(k); return x && pending(x); });
  if (!d.depends_on.length && !blocks.length && !d.related.length) return null;
  const cycle = d.depends_on.length ? cycleThrough(keyOf(item), ctx.byKey) : null;
  return (
    <div className="mon-links small" data-testid="mon-links">
      {cycle && <div className="mon-link-row"><span className="chip mon-blocked" data-testid="mon-cycle" role="note"
        title={[...cycle, keyOf(item)].map((k) => (ctx.byKey.get(k) ? nameOf(ctx.byKey.get(k)!) : k)).join(" waits on ")}>⟳ dependency cycle: {cycle.length} sessions wait on each other</span></div>}
      {d.depends_on.length > 0 && <div className="mon-link-row"><span className={`mon-link-label ${waiting.length ? "blocked" : ""}`} data-testid="mon-waits"
        data-blocked={waiting.length ? "1" : "0"}>{waiting.length ? `Waits on ${waiting.length}` : "Depends on (done)"}</span>
        {d.depends_on.map((k) => <LinkChip key={k} k={k} item={ctx.byKey.get(k)} kind="dep" onNavigate={ctx.navigate} />)}</div>}
      {blocks.length > 0 && <div className="mon-link-row"><span className="mon-link-label">Blocks</span>
        {blocks.map((x) => <LinkChip key={keyOf(x)} k={keyOf(x)} item={x} kind="blocks" onNavigate={ctx.navigate} />)}</div>}
      {d.related.length > 0 && <div className="mon-link-row"><span className="mon-link-label">Related</span>
        {d.related.map((k) => <LinkChip key={k} k={k} item={ctx.byKey.get(k)} kind="related" onNavigate={ctx.navigate} />)}</div>}
    </div>
  );
}

/** Goal, progress, what it does now and next: the session's living context. */
function MonContext({ d }: { d: DashMeta }) {
  if (!d.goal && !d.progress && !d.current && !d.next) return null;
  const frac = d.progress ? progressFraction(d.progress) : null;
  return (
    <dl className="mon-context small" data-testid="mon-context">
      {d.goal && <><dt>Goal</dt><dd data-testid="mon-goal" data-own={d.goal_own ? "1" : "0"} title={d.goal}>{d.goal}</dd></>}
      {d.progress && <><dt>Progress</dt><dd data-testid="mon-progress">
        {frac !== null && <span className="mon-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(frac * 100)} aria-label="Progress"><span style={{ width: `${frac * 100}%` }} /></span>}
        {d.progress}</dd></>}
      {d.current && <><dt>Now</dt><dd data-testid="mon-current">{d.current}</dd></>}
      {d.next && <><dt>Next</dt><dd data-testid="mon-next">{d.next}</dd></>}
    </dl>
  );
}

function CatchUp({ changes, onSeen, testId, title = "New since your last visit", seenLabel = "Mark seen" }: { changes: string[]; onSeen?: () => void; testId: string; title?: string; seenLabel?: string }) {
  const [all, setAll] = useState(false);
  const list = all ? changes : changes.slice(0, 3);
  return (
    <div className="mon-catchup small" data-testid={testId}>
      <div className="mon-catchup-head"><b>{title}</b> <span className="chip mon-new-chip">{changes.length}</span><span className="spacer" />
        {onSeen && <button className="link-btn small" onClick={(e) => { e.stopPropagation(); onSeen(); }} data-testid={`${testId}-seen`}>{seenLabel}</button>}</div>
      <ul>{list.map((c, n) => <li key={n}>{c}</li>)}</ul>
      {changes.length > 3 && <button className="link-btn small" onClick={() => setAll(!all)} aria-expanded={all}>{all ? "fewer" : `${changes.length - 3} more…`}</button>}
    </div>
  );
}

/** A reply typed right on the card, sent to the session like from its conversation. */
function QuickReply({ item, ctx, onClose, onOpen }: { item: MonItem; ctx: TileCtx; onClose: () => void; onOpen: () => void }) {
  const [text, setText] = useKept(ctx.kept, `reply:${keyOf(item)}`, "");
  const [items, setItems] = useKeptItems(ctx.kept, `replyItems:${keyOf(item)}`);
  const [reading, setReading] = useState(false);
  const readingRef = useRef(false);
  readingRef.current = reading;
  const [lost, setLost] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { ref.current?.focus(); }, []);
  // a control command (/model …) is for the conversation's composer: it sets what the next messages run with there
  const cmd = /^\/(\w+)/.exec(text.trim());
  const isCommand = !!cmd && commandsFor(item.provider).some((c) => c.name === cmd[1].toLowerCase() || (cmd[1].toLowerCase() === "variant" && c.name === "effort"));
  const toConversation = async () => {
    if (reading) return; // (files being read or an input being written would be left behind)
    const key = `text:${keyOf(item)}`, itemsKey = `items:${keyOf(item)}`;
    const draft = ctx.kept.get(key);
    const draftItems = (ctx.kept.get(itemsKey) as MixedItem[] | undefined) ?? [];
    if (((draft && draft !== text) || draftItems.length) && !await confirmAction({ title: "Replace conversation draft?",
      message: `This conversation already has an unsent message${draftItems.length ? ` (with ${draftItems.length} input${draftItems.length === 1 ? "" : "s"})` : ""}. Replace it with the command from Quick Reply${items.length ? " and its inputs" : ""}?`,
      confirmLabel: "Replace draft" })) return;
    if (readingRef.current) return; // (an input was started meanwhile)
    ctx.kept.set(key, text);
    if (items.length) ctx.kept.set(itemsKey, items); else ctx.kept.delete(itemsKey);
    setText("");
    setItems([]);
    onClose();
    onOpen();
  };
  const send = async () => {
    const t = text.trim();
    if ((!t && !items.length) || sending || reading || isCommand) return;
    setSending(true);
    try {
      let ctl: Controls = {};
      try { ctl = JSON.parse(localStorage.getItem(`waw.mon.ctl.${keyOf(item)}`) ?? "{}"); } catch { /* the session's own */ }
      await post(`/monitor/session/${item.provider}/${encodeURIComponent(item.id)}/send${onMachine(item)}`, sendBody(t, items, ctl));
      setText("");
      setItems([]);
      ctx.onSent();
      onClose();
    } catch (e) {
      ctx.onError((e as ApiError).message); // the reply stays typed
    } finally {
      setSending(false);
    }
  };
  const busy = item.send?.state === "running";
  return (
    <div className="mon-quick-reply" data-testid="mon-reply-box">
      <textarea ref={ref} rows={2} value={text} onChange={(e) => setText(e.target.value)} aria-label={`Reply to ${nameOf(item)}`} placeholder={`Reply to ${PROV_LABEL[item.provider]} — paste or drop documents and pictures (${COMPOSER_HINT})`}
        onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); onClose(); } else composerKeyDown(e, () => void send(), setText); }} disabled={!item.found} data-testid="mon-reply-input" />
      <MixedInputs key={keyOf(item)} items={items} onChange={(n) => { setItems(n); setLost(null); }} disabled={!item.found || sending} onBusy={setReading} pasteTarget={ref}
        onCancelled={(names) => setLost(`Not added (closed while being read or written): ${names.join(", ")}`)} />
      {lost && <div className="warn small" role="status" data-testid="mon-reply-inputs-lost">{lost}</div>}
      {isCommand && <div className="warn small" role="status" data-testid="mon-reply-command">/{cmd![1]} is a command of the conversation's composer (not sent to the agent).{" "}
        <button className="link-btn small" onClick={toConversation} disabled={reading} data-testid="mon-reply-to-conversation"
          title={reading ? "Wait until the inputs are read, or add or cancel the input being written" : undefined}>Use it in the conversation</button>
        {reading && <span className="muted" data-testid="mon-reply-to-conversation-wait"> (finish the inputs first)</span>}</div>}
      <div className="row">
        {busy && <span className="muted small">It is still answering your last message.</span>}
        <span className="spacer" />
        <button className="link-btn small" onClick={onClose} title="Close (what you typed is kept)">close</button>
        <button className="btn small primary" disabled={(!text.trim() && !items.length) || sending || reading || busy || !item.found || isCommand} onClick={() => void send()} data-testid="mon-reply-send">{sending ? "Sending…" : "Send"}</button>
      </div>
    </div>
  );
}

/** What changed: what is new since the last visit, and (in an open folder) a review of its uncommitted changes. */
function ChangesPanel({ item, ctx }: { item: MonItem; ctx: TileCtx }) {
  const d = dashOf(item);
  const ws = ctx.wsFor(item);
  return (
    <div className="mon-changes small" data-testid="mon-changes-panel">
      {d.changes.length ? <ul>{d.changes.map((c, n) => <li key={n}>{c}</li>)}</ul> : <div className="muted">Nothing new since your last visit.</div>}
      <div className="row">
        {ws ? <button className="btn small" onClick={() => ctx.onReview(ws)} data-testid="mon-review-diff" title={`Review the uncommitted changes of ${ws.root}`}>Review changes in {ws.name}</button>
          : <span className="muted">Its folder is not open here: use the terminal to inspect its files.</span>}
      </div>
    </div>
  );
}

/** A monitored session: its status (a click opens its conversation), living context, catch-up, links and direct actions. */
function MonTile({ item: i, compact, active, onOpen, ctx, actions }: { item: MonItem; compact: boolean; active: boolean; onOpen: () => void; ctx: TileCtx; actions: React.ReactNode }) {
  const d = dashOf(i);
  const [panel, setPanel] = useKept<"reply" | "changes" | null>(ctx.kept, `panel:${keyOf(i)}`, null);
  const draft = ["reply", "replyItems", "text", "items", "notes"].some((k) => !!ctx.kept.get(`${k}:${keyOf(i)}`));
  const waiting = d.depends_on.filter((k) => { const x = ctx.byKey.get(k); return x && pending(x); }).length;
  const toggle = (p: "reply" | "changes") => setPanel(panel === p ? null : p);
  const badges = (
    <div className="mon-badges small">
      {d.priority !== "normal" && <span className={`chip mon-prio ${d.priority}`} data-testid="mon-prio" data-priority={d.priority}>{d.priority === "high" ? "▲ High" : "▽ Low"}</span>}
      {d.parked && <span className="chip mon-parked" data-testid="mon-parked">Parked</span>}
      {d.changes.length > 0 && <span className="chip mon-new-chip" data-testid="mon-new" title="New since your last visit">{d.changes.length} new</span>}
      {waiting > 0 && <span className="chip mon-blocked" data-testid="mon-blocked" title="It waits on sessions that are not done">⛓ waits on {waiting}</span>}
      {ctx.showGroup && d.group && <span className="chip mon-group-chip" data-testid="mon-group-chip">{d.group}</span>}
      {draft && <span className="chip mon-draft-chip" data-testid="mon-draft" title="You typed something here that is not sent or saved yet">✎ unsent draft</span>}
      {!compact && d.tags.map((t) => <button key={t} className={`mon-tag ${ctx.tagSel.includes(t) ? "on" : ""}`} aria-pressed={ctx.tagSel.includes(t)}
        onClick={() => ctx.toggleTag(t)} title={`Show only #${t}`} data-testid="mon-tag" data-tag={t}>#{t}</button>)}
    </div>
  );
  const hasBadges = draft || d.priority !== "normal" || d.parked || d.changes.length > 0 || waiting > 0 || (ctx.showGroup && !!d.group) || (!compact && d.tags.length > 0);
  return (
    <div className={`mon-tile dash-card ${i.status.level} ${compact ? "compact" : ""} ${active ? "active" : ""} ${d.priority !== "normal" ? `prio-${d.priority}` : ""} ${d.parked ? "parked" : ""}`} data-testid="mon-tile">
      <MonCard item={i} compact={compact} active={active} onOpen={onOpen} />
      {hasBadges && badges}
      {!compact && <>
        {d.changes.length > 0 && <CatchUp changes={d.changes} onSeen={() => ctx.onSeen(i)} testId="mon-catchup" />}
        <MonContext d={d} />
        <MonLinks item={i} ctx={ctx} />
        {d.notes && <div className="mon-notes small" data-testid="mon-notes" title={d.notes}><span aria-hidden>📝 </span><span className="sr-only">Your notes: </span>{d.notes}</div>}
      </>}
      <div className="mon-quick" role="group" aria-label={`Actions on ${nameOf(i)}`}>
        {!compact && <>
          <button className="btn small" onClick={() => toggle("reply")} aria-expanded={panel === "reply"} disabled={!i.found} data-testid="mon-reply">Reply</button>
          <button className="btn small" onClick={onOpen} data-testid="mon-conversation">{active ? "Close" : "Conversation"}</button>
          <button className="btn small" onClick={() => ctx.onTerminal(i)} title="Open the provider's own UI on this session in a terminal tab" data-testid="mon-card-terminal">Terminal</button>
          <button className="btn small" onClick={() => toggle("changes")} aria-expanded={panel === "changes"} data-testid="mon-changes">Changes{d.changes.length ? ` (${d.changes.length})` : ""}</button>
          <button className="btn small" onClick={() => ctx.onEdit(i)} title="Priority, group, tags, notes, dependencies, related sessions" data-testid="mon-edit">Context…</button>
        </>}
        <span className="spacer" />
        {actions}
      </div>
      {!compact && panel === "reply" && <QuickReply item={i} ctx={ctx} onClose={() => setPanel(null)} onOpen={() => { if (!active) onOpen(); }} />}
      {!compact && panel === "changes" && <ChangesPanel item={i} ctx={ctx} />}
    </div>
  );
}

/** What every monitored agent did today (UTC), at a glance. */
function TodayOverview({ items, open, onToggle, onOpen }: { items: MonItem[]; open: boolean; onToggle: () => void; onOpen: (key: string) => void }) {
  const day = todayUtc();
  const dayOf = (iso: string | null) => { if (!iso) return ""; const t = new Date(iso); return Number.isNaN(t.getTime()) ? "" : t.toISOString().slice(0, 10); };
  const active = items.filter((i) => dashOf(i).today.length > 0 || dayOf(i.status.updated_at) === day);
  const updates = active.reduce((n, i) => n + dashOf(i).today.length, 0);
  const per = (b: Bucket) => active.filter((i) => bucketOf(i) === b).length;
  return (
    <section className="mon-today" data-testid="mon-today" aria-label="Today across all agents">
      <button className="mon-today-head" onClick={onToggle} aria-expanded={open} aria-controls="mon-today-body" data-testid="mon-today-toggle">
        <span aria-hidden>{open ? "▾" : "▸"}</span> <b>Today</b>
        <span className="muted small" data-testid="mon-today-summary">{day} UTC · {active.length} of {items.length} active · {updates} update{updates === 1 ? "" : "s"}</span>
        <span className="mon-today-counts small">
          {BUCKETS.filter((b) => per(b.id) > 0).map((b) => <span key={b.id} className={`chip mon-bucket-chip ${b.id}`}>{per(b.id)} {b.label.toLowerCase()}</span>)}
        </span>
      </button>
      {open && (
        <div id="mon-today-body" className="mon-today-body">
          {active.length === 0 && <div className="muted small">No agent was active today (UTC) yet.</div>}
          {active.map((i) => {
            const t = dashOf(i).today;
            return (
              <div key={keyOf(i)} className="mon-today-row" data-testid="mon-today-row" data-key={keyOf(i)}>
                <div className="row nowrap">
                  <button className="link-btn mon-today-name" onClick={() => onOpen(keyOf(i))} data-testid="mon-today-open" title="Open its conversation">
                    <span className={`dash-dot ${i.status.level}`} aria-hidden /> {nameOf(i)}
                  </button>
                  <span className={`chip mon-state ${i.status.state}`}>{STATE_LABEL[i.status.state] ?? i.status.state}</span>
                  <span className="muted small">{PROV_LABEL[i.provider]} · {ago(i.status.updated_at)}</span>
                </div>
                {t.length ? <ul className="small">{t.map((x, n) => <li key={n}>{x}</li>)}</ul> : <div className="muted small">Active today{i.status.reason ? `: ${i.status.reason}` : "."}</div>}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

/** Edit what you keep about a session: priority, task group, tags, notes, parked, what it waits on and what is related. */
function DashEditor({ item, gone = false, items, groups, onClose, onSave }: { item: MonItem; gone?: boolean; items: MonItem[]; groups: string[]; onClose: () => void; onSave: (p: DashEdit) => Promise<void> }) {
  // what was shown when it was opened: only the fields you change are saved, onto what the session has by then
  // (an automatic goal is not saved as yours; lists edited elsewhere meanwhile keep those changes)
  const [d] = useState(() => dashOf(item));
  const cur = dashOf(item);
  const [priority, setPriority] = useState<Priority>(d.priority);
  const [group, setGroup] = useState(d.group);
  const [tags, setTags] = useState(d.tags.join(", "));
  const [notes, setNotes] = useState(d.notes);
  const [goal, setGoal] = useState(d.goal_own); // yours only: the automatic one is the placeholder
  const [parked, setParked] = useState(d.parked);
  const [deps, setDeps] = useState<string[]>(d.depends_on);
  const [rel, setRel] = useState<string[]>(d.related);
  const [q, setQ] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const first = useRef<HTMLTextAreaElement>(null);
  const opener = useRef<Element | null>(document.activeElement);
  const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, n) => x === b[n]);
  const asking = useRef(false); // a confirmation is open: its Escape is not for this dialog
  const dirty = priority !== d.priority || group !== d.group || tags !== d.tags.join(", ") || notes !== d.notes || goal !== d.goal_own || parked !== d.parked
    || !same(deps, d.depends_on) || !same(rel, d.related);
  /** Escape, a click outside, ×: what you typed is not dropped without asking */
  const tryClose = async () => {
    if (asking.current) return;
    if (dirty) {
      asking.current = true;
      const ok = await confirmAction({ title: "Discard your changes?", message: "What you changed in this session's context is not saved yet.", confirmLabel: "Discard" });
      asking.current = false;
      if (!ok) return;
    }
    onClose();
  };
  const close = useRef(tryClose);
  close.current = tryClose;
  useEffect(() => {
    first.current?.focus();
    const h = (e: KeyboardEvent) => { if (e.key === "Escape" && !asking.current) { e.preventDefault(); e.stopPropagation(); void close.current(); } };
    window.addEventListener("keydown", h, true); // first: Escape is for this dialog only (not focus mode behind it)
    const back = opener.current;
    return () => { window.removeEventListener("keydown", h, true); if (back instanceof HTMLElement && back.isConnected) back.focus(); };
  }, []);
  const me = keyOf(item);
  // the sessions that wait on this one, directly or through others: waiting on one of them would make a cycle
  const upstream = useMemo(() => {
    const out = new Set<string>();
    const todo = [me];
    while (todo.length) {
      const k = todo.pop()!;
      for (const x of items) {
        const xk = keyOf(x);
        if (xk !== me && !out.has(xk) && dashOf(x).depends_on.includes(k)) { out.add(xk); todo.push(xk); }
      }
    }
    return out;
  }, [items, me]);
  const parseTags = (s: string) => [...new Set(s.split(/[,\n]/).map((t) => t.trim().replace(/^#/, "")).filter(Boolean))];
  const stale = [...new Set([...d.depends_on, ...d.related])].filter((k) => !items.some((x) => keyOf(x) === k));
  const others = items.filter((x) => keyOf(x) !== me && (!q.trim() || `${nameOf(x)} ${x.folder_name ?? ""} ${x.id}`.toLowerCase().includes(q.trim().toLowerCase())));
  const flip = (list: string[], k: string, on: boolean) => (on ? [...new Set([...list, k])] : list.filter((x) => x !== k));
  /** your additions and removals (against the opening snapshot) applied to the current list; null: nothing to save */
  const merge = (draft: string[], base: string[], now: string[]): string[] | null => {
    const added = draft.filter((x) => !base.includes(x));
    const removed = base.filter((x) => !draft.includes(x));
    if (!added.length && !removed.length) return null;
    const out = [...now.filter((x) => !removed.includes(x)), ...added.filter((x) => !now.includes(x))];
    return same(out, now) ? null : out;
  };
  const submit = async (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (saving) return;
    const p: DashEdit = {};
    const clash: string[] = [];
    const scalar = <K extends "priority" | "group" | "notes" | "parked">(k: K, v: DashMeta[K], label: string | null) => {
      if (v === d[k]) return; // not changed by you
      if (label && cur[k] !== d[k] && cur[k] !== v) clash.push(label);
      (p as Record<string, unknown>)[k] = v;
    };
    scalar("priority", priority, "priority");
    scalar("group", group.trim(), "task group");
    scalar("notes", notes, "notes");
    scalar("parked", parked, "parked");
    // your own goal (empty: worked out from the session; that one moving on by itself is not a clash)
    const g = goal.trim() ? goal : "";
    if (g !== d.goal_own) {
      if (cur.goal_own !== d.goal_own && cur.goal_own !== g) clash.push("goal");
      p.goal = g;
    }
    const t = merge(parseTags(tags), d.tags, cur.tags);
    if (t) p.tags = t;
    const dp = merge(deps, d.depends_on, cur.depends_on);
    if (dp) p.depends_on = dp;
    const rl = merge(rel, d.related, cur.related);
    if (rl) p.related = rl;
    if (!Object.keys(p).length) return onClose();
    if (clash.length) {
      asking.current = true;
      const ok = await confirmAction({ title: "Changed meanwhile", danger: false, confirmLabel: "Save mine",
        message: `The ${clash.join(", ")} of this session changed since you opened this (another tab or window). Save yours over ${clash.length === 1 ? "it" : "them"}?` });
      asking.current = false;
      if (!ok) return;
    }
    setSaving(true);
    setSaveErr(null);
    try {
      await onSave(p);
    } catch (err) {
      setSaveErr((err as ApiError).message ?? String(err)); // kept open: nothing typed is lost
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="modal-backdrop" onClick={() => void tryClose()}>
      <form className="modal mon-editor" role="dialog" aria-modal="true" aria-labelledby="mon-editor-title" onClick={(e) => e.stopPropagation()} onSubmit={(e) => void submit(e)} data-testid="mon-editor">
        <div className="modal-head"><span id="mon-editor-title">Context of {nameOf(item)}</span>
          <button type="button" className="icon-btn" onClick={() => void tryClose()} aria-label="Close" data-testid="mon-edit-close">×</button></div>
        {gone && <div className="banner warn small" role="alert" data-testid="mon-edit-gone">This session is no longer monitored (removed elsewhere?). What you changed is still here; saving may fail.</div>}
        <fieldset className="mon-edit-prio">
          <legend className="small">Priority</legend>
          {(["high", "normal", "low"] as Priority[]).map((p) => (
            <label key={p} className={`mon-radio small ${priority === p ? "on" : ""}`}>
              <input type="radio" name="mon-priority" value={p} checked={priority === p} onChange={() => setPriority(p)} data-testid={`mon-edit-priority-${p}`} /> {PRIO_LABEL[p]}
            </label>
          ))}
          <label className="small mon-edit-parked"><input type="checkbox" checked={parked} onChange={(e) => setParked(e.target.checked)} data-testid="mon-edit-parked" /> Parked (set aside for now)</label>
        </fieldset>
        <label className="mon-field small">Notes (only for you)
          <textarea ref={first} rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="What to remember about this session…" data-testid="mon-edit-notes"
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void submit(e); }} />
        </label>
        <label className="mon-field small">Goal (empty: worked out from the session)
          <textarea rows={2} maxLength={1000} value={goal} onChange={(e) => setGoal(e.target.value)} data-testid="mon-edit-goal"
            placeholder={cur.goal && !cur.goal_own ? cur.goal : "What this session is for"} />
        </label>
        <div className="mon-edit-two">
          <label className="mon-field small">Task group
            <input value={group} onChange={(e) => setGroup(e.target.value)} list="mon-groups-list" placeholder="e.g. Release 2.0 (empty: its folder)" data-testid="mon-edit-group" />
            <datalist id="mon-groups-list">{groups.map((g) => <option key={g} value={g} />)}</datalist>
          </label>
          <label className="mon-field small">Tags (comma separated)
            <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="backend, urgent" data-testid="mon-edit-tags" />
          </label>
        </div>
        <fieldset className="mon-edit-links">
          <legend className="small">Links to other sessions</legend>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="find a session" aria-label="Find a session to link" className="mon-edit-find" data-testid="mon-edit-find" />
          <div className="mon-edit-link-list" role="list">
            {others.length === 0 && stale.length === 0 && <div className="muted small">No other monitored session.</div>}
            {others.map((x) => {
              const k = keyOf(x);
              const cycle = upstream.has(k);
              return (
                <div key={k} className="mon-edit-link small" role="listitem">
                  <span className={`dash-dot ${x.status.level}`} aria-hidden />
                  <span className="mon-link-name" title={`${x.folder_name ?? x.directory ?? ""} · ${x.id}`}>{nameOf(x)}</span>
                  <span className="muted">{STATE_LABEL[x.status.state] ?? x.status.state}</span>
                  <span className="spacer" />
                  <label title={cycle ? "It already waits on this session (directly or through others): that would be a cycle" : "This session waits on it"}>
                    <input type="checkbox" checked={deps.includes(k)} disabled={cycle && !deps.includes(k)} onChange={(e) => setDeps(flip(deps, k, e.target.checked))} data-testid="mon-edit-dep" data-key={k} /> waits on
                  </label>
                  <label><input type="checkbox" checked={rel.includes(k)} onChange={(e) => setRel(flip(rel, k, e.target.checked))} data-testid="mon-edit-related" data-key={k} /> related</label>
                </div>
              );
            })}
            {stale.map((k) => (
              <div key={k} className="mon-edit-link small muted" role="listitem">
                <span className="mon-link-name mono">{k}</span> <span>not monitored</span><span className="spacer" />
                {deps.includes(k) && <button type="button" className="link-btn small" onClick={() => setDeps(deps.filter((x) => x !== k))}>remove dependency</button>}
                {rel.includes(k) && <button type="button" className="link-btn small" onClick={() => setRel(rel.filter((x) => x !== k))}>remove link</button>}
              </div>
            ))}
          </div>
        </fieldset>
        {saveErr && <div className="banner warn small" role="alert" data-testid="mon-edit-error">Not saved: {saveErr}. Your changes are still here: try again.</div>}
        <div className="row">
          <span className="muted small">Progress, now, next and what is new are worked out from the session.</span>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} data-testid="mon-edit-cancel">Cancel</button>
          <button type="submit" className="btn primary" disabled={saving} data-testid="mon-edit-save">{saving ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </div>
  );
}

/** One session on stage: its conversation, live while it runs, and a composer to continue it. */
function SessionStage({ item, onClose, onUnwatch, onChanged, onRename, onDelete, visible = true, ctx, onStar, onSaveNotes }: {
  item: MonItem; onClose: () => void; onUnwatch: () => void; onChanged: () => void; onRename: () => void; onDelete: () => void;
  visible?: boolean; ctx?: TileCtx; onStar?: () => void; onSaveNotes?: (notes: string) => Promise<void>;
}) {
  const dash = dashOf(item);
  // what was new when it was opened stays shown (and what comes while it is open is added), though it is acknowledged
  const [catchup, setCatchup] = useState<string[]>(dash.changes);
  const [catchupShown, setCatchupShown] = useState(true);
  const [ctxOpen, setCtxOpen] = usePersistentState("mon.stageContext", true);
  const acked = useRef("");
  const [ackErr, setAckErr] = useState<string | null>(null);
  const [ackTry, setAckTry] = useState(0);
  const changesKey = dash.changes.join("\n");
  useEffect(() => {
    if (!visible || document.visibilityState !== "visible" || !dash.changes.length || !dash.cursor || acked.current === dash.cursor) return;
    const cursor = dash.cursor;
    acked.current = cursor;
    setCatchup((c) => [...c, ...dash.changes.filter((x) => !c.includes(x))]);
    setCatchupShown(true);
    // seen: cleared here (no new check for it), unless something newer came meanwhile
    saveDash(item, { seen: cursor }).then(() => { setAckErr(null); if (ctx) ctx.seenLocal(keyOf(item), cursor); else onChanged(); }).catch((e: ApiError) => {
      if (acked.current === cursor) acked.current = ""; // not acknowledged: again on the next try
      setAckErr(e.message);
    });
  }, [visible, dash.cursor, changesKey, ackTry]); // eslint-disable-line react-hooks/exhaustive-deps
  // notes being edited outlive this view (another session opened, a dependency followed): kept by the monitor
  const notesKey = `notes:${keyOf(item)}`;
  const keptNotes = ctx?.kept.get(notesKey) as NotesEdit | undefined;
  const [notesDraft, setNotesDraft] = useState(keptNotes?.draft ?? dash.notes);
  const [notesEditing, setNotesEditing] = useState(!!keptNotes);
  const [notesSaving, setNotesSaving] = useState(false);
  const [notesErr, setNotesErr] = useState<string | null>(null);
  const notesBase = useRef(keptNotes?.base ?? dash.notes); // the notes when you started editing them
  useEffect(() => { if (!notesEditing) { setNotesDraft(dash.notes); notesBase.current = dash.notes; } }, [dash.notes, notesEditing]);
  useEffect(() => {
    if (!ctx) return;
    if (notesEditing && notesDraft !== notesBase.current) ctx.kept.set(notesKey, { draft: notesDraft, base: notesBase.current } satisfies NotesEdit);
    else ctx.kept.delete(notesKey);
  }, [notesEditing, notesDraft]); // eslint-disable-line react-hooks/exhaustive-deps
  const saveNotes = async () => {
    if (!onSaveNotes || notesSaving || notesDraft === dash.notes) return;
    if (dash.notes !== notesBase.current) {
      const ok = await confirmAction({ title: "Notes changed meanwhile", danger: false, confirmLabel: "Save mine",
        message: `Since you started editing, the notes became:\n\n${dash.notes.slice(0, 600) || "(empty)"}\n\nSave yours over them?` });
      if (!ok) return;
    }
    setNotesSaving(true);
    setNotesErr(null);
    try {
      await onSaveNotes(notesDraft);
      notesBase.current = notesDraft;
      setNotesEditing(false);
    } catch (e) {
      setNotesErr((e as ApiError).message ?? String(e)); // still editing: the draft stays
    } finally {
      setNotesSaving(false);
    }
  };
  const ws = ctx?.wsFor(item) ?? null;
  const [detail, setDetail] = useState<{ messages: Msg[]; total_messages: number; send_output: string | null } & MonItem | null>(null);
  const [text, setText] = useKept(ctx?.kept, `text:${keyOf(item)}`, ""); // the composer's draft outlives this view
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [tools, setTools] = useState(() => localStorage.getItem("waw.mon.tools") !== "0");
  const [limit, setLimit] = useState(200);
  const bottom = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const base = `/monitor/session/${item.provider}/${encodeURIComponent(item.id)}`;
  const mq = onMachine(item);
  const ctlKey = `waw.mon.ctl.${keyOf(item)}`;
  const [ctl, setCtlState] = useState<Controls>(() => { try { return JSON.parse(localStorage.getItem(ctlKey) ?? "{}"); } catch { return {}; } });
  const setCtl = (c: Controls) => {
    const clean = Object.fromEntries(Object.entries(c).filter(([, v]) => v)) as Controls;
    setCtlState(clean);
    if (Object.keys(clean).length) localStorage.setItem(ctlKey, JSON.stringify(clean));
    else localStorage.removeItem(ctlKey);
  };
  const [picker, setPicker] = useState<"model" | "agent" | null>(null);
  const [items, setItems] = useKeptItems(ctx?.kept, `items:${keyOf(item)}`); // its inputs, kept with the draft
  const [reading, setReading] = useState(false);
  const [sending, setSending] = useState(false);
  const [agentText, setAgentText] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const cmds = commandsFor(item.provider);
  /** a control command (`/model …`): true when `t` was one (it is not sent to the agent) */
  const command = (t: string): boolean => {
    const m = /^\/(\w+)(?:\s+([\s\S]*))?$/.exec(t.trim());
    const c = m && cmds.find((x) => x.name === m[1].toLowerCase() || (m[1].toLowerCase() === "variant" && x.name === "effort"));
    if (!m || !c) return false;
    const arg = (m[2] ?? "").trim();
    const reset = /^(default|reset|none)$/i.test(arg);
    if (arg && !reset && !/^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$/.test(arg)) {
      setErr(`/${c.name}: "${arg.slice(0, 60)}" is not a valid name`);
      return true;
    }
    setErr(null);
    if (c.name === "help") setNote(cmds.map((x) => `/${x.name} ${x.args} — ${x.help}`).join("\n"));
    else if (c.name === "reset") { setCtl({}); setPicker(null); setNote("The next messages use the session's own model, effort and agent."); }
    else if (c.name === "model") {
      if (!arg) setPicker("model");
      else { setCtl({ ...ctl, model: reset ? undefined : arg, ...(reset ? { variant: undefined } : {}) }); setPicker(null); }
    } else if (c.name === "effort") {
      if (!arg) setPicker("model");
      else { setCtl({ ...ctl, variant: reset ? undefined : arg }); setPicker(null); }
    } else if (c.name === "agent") {
      if (!arg) { setAgentText(ctl.agent ?? ""); setPicker("agent"); }
      else { setCtl({ ...ctl, agent: reset ? undefined : arg }); setPicker(null); }
    }
    return true;
  };
  const suggest = /^\/\w*$/.test(text) ? cmds.filter((c) => c.name.startsWith(text.slice(1).toLowerCase())) : [];
  const load = useCallback(async () => {
    try {
      setDetail(await get(`${base}?limit=${limit}${onMachine(item, "&")}`));
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [base, limit, item.machine]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);
  const live = detail?.send?.state === "running" || detail?.status.state === "working";
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === "visible") void load(); }, live ? 2500 : 6000);
    return () => clearInterval(t);
  }, [load, live]);
  useEffect(() => { localStorage.setItem("waw.mon.tools", tools ? "1" : "0"); }, [tools]);
  useEffect(() => { if (stick.current) bottom.current?.scrollIntoView({ block: "end" }); }, [detail?.total_messages, detail?.send_output?.length]);
  const send = async () => {
    const t = text.trim();
    if ((!t && !items.length) || reading || sending) return;
    setNote(null);
    if (t && command(t)) { // (the inputs stay for the next message)
      setText("");
      return;
    }
    setErr(null);
    setSending(true);
    try {
      const r = await post<{ busy_warning: boolean }>(`${base}/send${mq}`, sendBody(t, items, ctl));
      setText("");
      setItems([]);
      if (r.busy_warning) setNote("The session looked busy (maybe open in a terminal): your message was sent anyway.");
      stick.current = true;
      await load();
      onChanged();
    } catch (e) {
      setErr((e as ApiError).message); // the message and its inputs stay
    } finally {
      setSending(false);
    }
  };
  const terminal = async () => {
    try {
      await post(`${base}/terminal${mq}`);
      setNote(`A terminal tab with this session${item.machine ? ` (on ${item.machine})` : ""} is open in the Terminal view.`);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const d = detail ?? { ...item, messages: [], total_messages: 0, send_output: null };
  const msgs = tools ? d.messages : d.messages.filter((m) => m.role !== "tool");
  return (
    <section className="mon-stage" data-testid="mon-stage">
      <header className="mon-stage-head">
        <span className={`dash-dot ${d.status.level}`} />
        <b className="dash-name">{d.label ?? d.title ?? d.id}</b>
        <span className={`chip mon-state ${d.status.state}`}>{STATE_LABEL[d.status.state] ?? d.status.state}</span>
        {onStar && <StarButton on={!!item.starred} testId="mon-stage-star" onToggle={onStar} />}
        <span className="spacer" />
        <label className="small"><input type="checkbox" checked={tools} onChange={(e) => setTools(e.target.checked)} /> tool calls</label>
        {ctx && <button className="btn small" onClick={() => ctx.onEdit(item)} data-testid="mon-stage-edit" title="Priority, group, tags, notes, dependencies, related sessions">Context…</button>}
        {ws && ctx && <button className="btn small" onClick={() => ctx.onReview(ws)} data-testid="mon-stage-review" title={`Review the uncommitted changes of ${ws.root}`}>Review changes</button>}
        <button className="btn small" onClick={() => void terminal()} title="Open the provider's own interactive UI on this session in a terminal tab (answer permission prompts there)" data-testid="mon-terminal">Open in terminal</button>
        <button className="btn small" onClick={() => void load()}>↻</button>
        <button className="btn small" onClick={onRename} data-testid="mon-stage-rename">Rename</button>
        <button className="btn small" onClick={onUnwatch} title="Stop monitoring this session (nothing is deleted)">Unwatch</button>
        <button className="btn small danger" onClick={onDelete} title="Delete the session from its provider" data-testid="mon-stage-delete">Delete</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close" data-testid="mon-stage-close">×</button>
      </header>
      <div className="muted small mon-stage-meta">
        <span className={`mon-prov ${d.provider}`}>{PROV_LABEL[d.provider]}</span>{d.machine && <> <span className="chip mon-machine">on {d.machine}</span></>}{" "}
        <button className="link-btn small mono" onClick={() => void writeClipboard(d.id)} title="Copy the session id">{d.id}</button>
        {d.directory && <> · <span className="mono">{d.directory}</span></>}{d.model && <> · {d.model}</>} · {d.total_messages} messages
      </div>
      <div className={`banner small mon-reason-banner ${d.status.level}`} data-testid="mon-stage-reason">{d.status.reason}</div>
      {ackErr && <div className="banner warn small" role="alert" data-testid="mon-stage-seen-error">Could not mark it seen: {ackErr}{" "}
        <button className="link-btn small" onClick={() => setAckTry((n) => n + 1)} data-testid="mon-stage-seen-retry">try again</button></div>}
      {catchupShown && catchup.length > 0 && <CatchUp changes={catchup} testId="mon-stage-catchup" title="Since your last visit" seenLabel="Got it"
        onSeen={() => setCatchupShown(false)} />}
      {ctx && (
        <section className={`mon-stage-context ${ctxOpen ? "" : "folded"}`} data-testid="mon-stage-context" aria-label="Context">
          <button className="link-btn small mon-stage-context-toggle" onClick={() => setCtxOpen(!ctxOpen)} aria-expanded={ctxOpen} data-testid="mon-stage-context-toggle">
            {ctxOpen ? "▾" : "▸"} Context
            {!ctxOpen && <span className="muted"> {[dash.priority !== "normal" ? PRIO_LABEL[dash.priority] : "", dash.parked ? "parked" : "", dash.group, ...dash.tags.map((t) => `#${t}`)].filter(Boolean).join(" · ")}</span>}
          </button>
          {ctxOpen && <div className="mon-stage-context-body">
            <div className="mon-badges small">
              <span className={`chip mon-prio ${dash.priority}`} data-testid="mon-stage-prio" data-priority={dash.priority}>{PRIO_LABEL[dash.priority]} priority</span>
              {dash.parked && <span className="chip mon-parked">Parked</span>}
              {dash.group && <span className="chip mon-group-chip">{dash.group}</span>}
              {dash.tags.map((t) => <span key={t} className="mon-tag">#{t}</span>)}
            </div>
            <MonContext d={dash} />
            <MonLinks item={item} ctx={ctx} />
            {onSaveNotes && <div className="mon-stage-notes">
              <textarea rows={notesEditing || notesDraft ? 2 : 1} value={notesDraft} aria-label="Your notes about this session" placeholder="📝 Your notes (only for you)…"
                onFocus={() => setNotesEditing(true)} onChange={(e) => setNotesDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void saveNotes(); } }}
                data-testid="mon-stage-notes" />
              {notesEditing && <div className="row">
                {notesErr && <span className="warn small" role="alert" data-testid="mon-stage-notes-error">Not saved: {notesErr}</span>}
                <span className="spacer" />
                <button className="link-btn small" onClick={() => { setNotesDraft(dash.notes); setNotesErr(null); setNotesEditing(false); }}>cancel</button>
                <button className="btn small" disabled={notesDraft === dash.notes || notesSaving} onClick={() => void saveNotes()} data-testid="mon-stage-notes-save">{notesSaving ? "Saving…" : "Save notes"}</button>
              </div>}
            </div>}
          </div>}
        </section>
      )}
      {err && <div className="banner warn small" role="alert">{err}</div>}
      <div className="mon-transcript" data-testid="mon-transcript" onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60; }}>
        {d.total_messages > d.messages.length && <button className="link-btn small" onClick={() => setLimit(400)}>show earlier messages</button>}
        {msgs.map((m, idx) => (
          m.role === "tool" ? (
            <div key={idx} className="mon-tool mono small"><span className={`chip status ${m.status === "error" ? "failed" : ""}`}>{m.tool}</span> {m.text}{m.status && m.status !== "completed" && m.status !== "called" ? ` · ${m.status}` : ""}</div>
          ) : (
            <div key={idx} className={`msg ${m.role === "user" ? "user" : "agent"}`} data-testid="mon-msg" data-role={m.role}>
              <div className="msg-head"><span className="who">{m.role === "user" ? "You" : "Agent"}</span><span className="muted small msg-time" data-testid="msg-time">{m.time ? utc8(m.time) : ""}</span></div>
              {m.role === "user" ? <div className="msg-body">{m.text}</div> : <AnswerOutline text={m.text} className="msg-body" />}
            </div>
          )
        ))}
        {d.send?.state === "running" && (
          <div className="msg agent running"><div className="msg-head"><span className="who">Agent</span><span className="chip status running">answering…</span></div>
            {d.send_output && <pre className="mon-send-out">{d.send_output.slice(-3000)}</pre>}</div>
        )}
        {d.send?.state === "failed" && <div className="banner warn small">Your last message failed (exit {d.send.rc}). {d.send_output?.slice(-500)}</div>}
        <div ref={bottom} />
      </div>
      <div className="mon-composer">
        {note && <div className="muted small mon-note" data-testid="mon-note">{note}</div>}
        {(Object.keys(ctl).length > 0 || picker) && (
          <div className="mon-controls small" data-testid="mon-controls">
            <span className="muted">Next messages:</span>
            {ctl.model && <span className="chip mono" data-testid="mon-ctl-model">model {ctl.model} <button className="icon-btn small" onClick={() => setCtl({ ...ctl, model: undefined })} aria-label="Back to the session's model">×</button></span>}
            {ctl.variant && <span className="chip" data-testid="mon-ctl-effort">effort {ctl.variant} <button className="icon-btn small" onClick={() => setCtl({ ...ctl, variant: undefined })} aria-label="Back to the session's effort">×</button></span>}
            {ctl.agent && <span className="chip" data-testid="mon-ctl-agent">agent {ctl.agent} <button className="icon-btn small" onClick={() => setCtl({ ...ctl, agent: undefined })} aria-label="Back to the session's agent">×</button></span>}
            {picker === "model" && (
              <span className="mon-picker" data-testid="mon-model-picker">
                <ModelChoice provider={d.provider} providers={[d.provider]} value={ctl.model || ctl.variant ? { provider: d.provider, model: ctl.model, variant: ctl.variant } : null}
                  session={{ provider: d.provider, model: d.model, variant: null } as unknown as AgentSession}
                  onChange={(v) => setCtl({ ...ctl, model: v?.model, variant: v?.variant })} />
                <button className="btn small" onClick={() => setPicker(null)} data-testid="mon-picker-done">Done</button>
              </span>
            )}
            {picker === "agent" && (
              <span className="mon-picker" data-testid="mon-agent-picker">
                <input value={agentText} aria-label="Agent name" onChange={(e) => setAgentText(e.target.value)} placeholder="agent name (build, plan, …)" className="mono" data-testid="mon-agent-input"
                  onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); command(`/agent ${agentText.trim() || "default"}`); } }} />
                <button className="btn small" onClick={() => command(`/agent ${agentText.trim() || "default"}`)} data-testid="mon-agent-set">Set</button>
              </span>
            )}
            {!picker && <button className="link-btn small" onClick={() => setCtl({})} data-testid="mon-ctl-reset">reset</button>}
          </div>
        )}
        {suggest.length > 0 && (
          <div className="mon-cmd-suggest" role="listbox" data-testid="mon-cmd-suggest">
            {suggest.map((c) => (
              <button key={c.name} role="option" className="mon-cmd" data-testid="mon-cmd"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => { setText(""); setNote(null); command(`/${c.name}`); input.current?.focus(); }}>
                <span className="mono">/{c.name}</span> <span className="muted">{c.args}</span> <span className="muted small">— {c.help}</span>
              </button>
            ))}
          </div>
        )}
        <textarea ref={input} rows={3} value={text} onChange={(e) => setText(e.target.value)} aria-label={`Message to ${nameOf(d)}`}
          placeholder={`Message ${PROV_LABEL[d.provider]} in this session — ${INPUTS_HINT}; / for commands such as /model (${COMPOSER_HINT})`}
          onKeyDown={(e) => composerKeyDown(e, () => void send(), setText)} disabled={!d.found} data-testid="mon-input" />
        <MixedInputs key={keyOf(item)} items={items} onChange={setItems} disabled={!d.found || sending} onBusy={setReading} pasteTarget={input}
          onCancelled={(names) => setNote(`Not added (the conversation closed while they were being read or written): ${names.join(", ")}`)} />
        <div className="row">
          <span className="muted small">Runs in {d.directory ?? "~"} with the provider's permission rules; for interactive prompts use <b>Open in terminal</b>.</span>
          <span className="spacer" />
          <button className="btn small primary" disabled={(!text.trim() && !items.length) || reading || sending || d.send?.state === "running" || !d.found} onClick={() => void send()} data-testid="mon-send"
            title={reading ? "Wait until the inputs are read, or the input being written is added" : undefined}>{sending ? "Sending…" : "Send"}</button>
        </div>
      </div>
    </section>
  );
}
