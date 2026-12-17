/* The launch dialog of a Studio workflow (like VS Code's Run and Debug): every entry point (the design bar's Run and
   Debug, F5 / Ctrl+F5, Runs & history, Run again on a run) opens it. It asks for the typed run inputs of the chosen
   frozen revision — a prompt as a text area, a folder with Browse…, a list of folders as rows, a structured value
   with the typed value editor, or a frozen value version — checks them before anything is stored, and launches the
   run normally or in debug mode (breakpoints and assertions). The last launch's settings are kept per workflow and
   prefill the next one; a run of the history can prefill it with its exact input versions. The workflow's machine
   assignment is shown and never changed here; "runs on" overrides it for this launch only. */
import { useEffect, useMemo, useRef, useState } from "react";
import type { T } from "../DataEditor";
import { ValueEditor } from "../DataEditor";
import { DocumentSource } from "../DocumentSource";
import FolderPicker from "../FolderPicker";
import { readPersistentState, writePersistentState } from "../../persist";
import { type DefView, requestId, type Rule, type RunView, sget, spost, storePath, studioToken } from "../agentStudioApi";
import { cap, errText, j, type Msg, runName } from "./common";
import { LaunchMachinePick, launchMachine, useAssignment } from "./StudioMachine";
import type { ValueVersion } from "./StudioData";
import { setHostLive, useLive } from "./useLive";

export type LaunchMode = "normal" | "debug";
export interface HistoryRun { id: string; revision: number; status: string; mode: string }
interface Port { name: string; type: string; required: boolean; readers: string[] }
type FieldKind = "document" | "prompt" | "folder" | "folders" | "list" | "text" | "integer" | "number" | "boolean" | "enum" | "structured" | "json";
/** What the dialog remembers per workflow (the last launch): typed values, value versions, rules and budget. The
    machine pick is for one launch only. */
interface LaunchConfig { vals: Record<string, unknown>; frozen: Record<string, string>; rules: Rule[]; budget: string }

const configKey = (store: string, definition: string) => `studio.launch.${store}|${definition}`;
const words = (name: string) => name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
const FOLDER_WORDS = new Set(["folder", "folders", "dir", "dirs", "directory", "directories", "path", "paths", "repo", "repos", "repository", "checkout", "workdir", "workspace", "root"]);
const PROMPT_WORDS = new Set(["prompt", "prompts", "question", "query", "instruction", "instructions", "task", "request", "message", "goal", "brief",
  "description", "note", "notes", "context", "evidence", "text", "body", "ask", "topic", "story", "summary", "spec", "requirements"]);
const isFolderName = (name: string) => words(name).some((w) => FOLDER_WORDS.has(w));
const isPromptName = (name: string) => words(name).some((w) => PROMPT_WORDS.has(w));

/** The run inputs of a revision: the top-level data records with an `input`, required unless `required: false`, and
    the nodes that read each. */
export function portsOf(body: Record<string, unknown> | null): Port[] {
  const data = (body?.data ?? {}) as Record<string, { input?: string; type: string; required?: boolean }>;
  const readers = new Map<string, string[]>();
  const walk = (nodes: Record<string, { in?: Record<string, string>; nodes?: Record<string, unknown> }> | undefined, pre: string) => {
    for (const [k, n] of Object.entries(nodes ?? {})) {
      for (const d of Object.values(n?.in ?? {})) readers.set(d, [...(readers.get(d) ?? []), pre + k]);
      if (n?.nodes) walk(n.nodes as typeof nodes, `${pre}${k}/`);
    }
  };
  walk(body?.nodes as Parameters<typeof walk>[0], "");
  return Object.entries(data).filter(([, d]) => typeof d.input === "string")
    .map(([id, d]) => ({ name: d.input!, type: d.type, required: d.required !== false, readers: [...new Set(readers.get(id) ?? [])] }));
}
/** Every node of a graph (also inside Loops), as `Loop/A` paths. */
export function sitesOf(body: Record<string, unknown> | null): string[] {
  const out: string[] = [];
  const walk = (nodes: Record<string, { nodes?: Record<string, unknown> }> | undefined, pre: string) => {
    for (const [k, n] of Object.entries(nodes ?? {})) { out.push(pre + k); if (n?.nodes) walk(n.nodes as Record<string, { nodes?: Record<string, unknown> }>, `${pre}${k}/`); }
  };
  walk(body?.nodes as Record<string, { nodes?: Record<string, unknown> }>, "");
  return out;
}

function resolve(t: T | string | undefined, types: Record<string, T>): T | null {
  let r: T | undefined = typeof t === "string" ? { ref: t } : t;
  for (let i = 0; i < 10 && r?.ref; i++) r = Object.prototype.hasOwnProperty.call(types, r.ref) ? types[r.ref] : undefined;
  return r ?? null;
}
function kindOf(p: Port, types: Record<string, T>): FieldKind {
  const r = resolve(p.type, types);
  if (!r) return "json";
  if (r.kind === "document") return "document";
  if (r.kind === "enum") return "enum";
  if (r.kind === "scalar") {
    if (r.base === "boolean") return "boolean";
    if (r.base === "finiteNumber") return "number";
    if (r.base === "integer" || r.base === "positiveInteger") return "integer";
    return isFolderName(p.name) ? "folder" : isPromptName(p.name) ? "prompt" : "text";
  }
  if (r.kind === "list") {
    const item = resolve(r.item, types);
    if (item?.kind === "scalar" && item.base === "string") return isFolderName(p.name) ? "folders" : "list";
  }
  return "structured";
}
const listOf = (v: unknown): string[] => (Array.isArray(v) ? v.map((x) => (typeof x === "string" ? x : JSON.stringify(x))) : []);
/** The text a field shows for a stored value of its kind. */
function shownValue(kind: FieldKind, v: unknown): unknown {
  if (v === undefined || v === null) return undefined;
  if (kind === "document") return typeof v === "object" && v && "text" in v ? String((v as { text: unknown }).text ?? "") : String(v);
  if (kind === "folders" || kind === "list") return listOf(v);
  if (kind === "integer" || kind === "number") return typeof v === "number" ? String(v) : typeof v === "string" ? v : undefined;
  if (kind === "json") return typeof v === "string" ? v : JSON.stringify(v, null, 2);
  return v;
}
/** Nothing given: an empty text (where a text stands for a value) or a list without an item. */
const absent = (kind: FieldKind, v: unknown) => v === undefined
  || ((kind === "text" || kind === "prompt" || kind === "folder" || kind === "document" || kind === "json" || kind === "integer" || kind === "number" || kind === "enum") && v === "")
  || ((kind === "folders" || kind === "list") && !listOf(v).some((x) => x.trim()));
/** The controls a field's focus goes to (the first of them). */
const FOCUS = "[data-focus], [data-focus-wrap] textarea, [data-focus-wrap] input, [data-focus-wrap] select, [data-focus-wrap] button";

/** The problem of a typed value (null: it can be launched), and a hint that does not block the launch. */
function check(p: Port, kind: FieldKind, v: unknown, r: T | null, bad: boolean): { error: string | null; hint: string | null } {
  if (absent(kind, v)) {
    if (!p.required) return { error: null, hint: null };
    return { error: kind === "folder" ? "Choose or type a folder." : kind === "folders" ? "Add at least one folder." : kind === "list" ? "Add at least one item."
      : kind === "boolean" ? "Choose true or false." : kind === "enum" ? "Choose a value." : "Enter a value.", hint: null };
  }
  if (kind === "integer") {
    const s = String(v).trim();
    if (!/^-?\d+$/.test(s) || !Number.isSafeInteger(Number(s))) return { error: "Enter a whole number.", hint: null };
    if (r?.base === "positiveInteger" && Number(s) <= 0) return { error: "Enter a whole number above 0.", hint: null };
  }
  if (kind === "number" && !Number.isFinite(Number(String(v).trim()))) return { error: "Enter a number.", hint: null };
  if (kind === "enum" && !(r?.values ?? []).includes(String(v))) return { error: `Choose one of ${(r?.values ?? []).join(", ")}.`, hint: null };
  if (kind === "structured" && bad) return { error: "Complete or correct the highlighted fields.", hint: null };
  if (kind === "folder" && typeof v === "string" && !/^(\/|~)/.test(v.trim())) return { error: null, hint: "Not an absolute path: it is read relative to where the run works." };
  if (kind === "folders" && listOf(v).some((x) => x.trim() && !/^(\/|~)/.test(x.trim()))) return { error: null, hint: "Some folders are not absolute paths: they are read relative to where the run works." };
  return { error: null, hint: null };
}
/** The value a field's text stands for, as the input version stores it. */
function valueFor(kind: FieldKind, v: unknown, r: T | null): unknown {
  switch (kind) {
    case "document": return { mediaType: r?.mediaType, text: String(v ?? "") };
    case "integer": case "number": return Number(String(v).trim());
    case "folders": case "list": return listOf(v).map((x) => x.trim()).filter(Boolean);
    case "folder": return String(v).trim();
    case "json": { try { return JSON.parse(String(v)); } catch { return v; } }
    default: return v;
  }
}

export interface LaunchDialogProps {
  store: string; project: string; workflow: string; view: DefView; history: HistoryRun[]; values: ValueVersion[];
  /** The registry's types (the project's own with the release's); the store's core types are read as well. */
  types: Record<string, T>;
  mode: LaunchMode; setMode: (m: LaunchMode) => void;
  /** A run whose revision and input versions prefill the dialog (Run again). */
  from?: string | null;
  /** The node selected on the canvas: the suggested site of a new breakpoint. */
  selected?: string | null;
  onClose: () => void; onLaunched: (run: string, status: string) => void; onAssign: () => void;
}

export default function LaunchDialog({ store, project, workflow, view, history, values, types: regTypes, mode, setMode, from, selected, onClose, onLaunched, onAssign }: LaunchDialogProps) {
  const base = storePath(store);
  const key = configKey(store, view.definition);
  const saved = useMemo(() => readPersistentState<LaunchConfig | null>(key, null), [key]);
  const newest = view.revisions.length ? view.revisions[view.revisions.length - 1].number : null;
  const [number, setNumber] = useState<number | null>(newest);
  const [rev, setRev] = useState<{ revision: string; body: Record<string, unknown> } | null>(null);
  const [core, setCore] = useState<Record<string, T>>({});
  const types = useMemo(() => ({ ...core, ...regTypes }), [core, regTypes]);
  const [source, setSource] = useState<string>(from ?? (saved ? "last" : "blank"));
  const [vals, setVals] = useState<Record<string, unknown>>(from ? {} : saved?.vals ?? {});
  const [frozen, setFrozen] = useState<Record<string, string>>(from ? {} : saved?.frozen ?? {});
  const [rules, setRules] = useState<Rule[]>(saved?.rules ?? []);
  const [rule, setRule] = useState<{ kind: "break" | "assert"; site: string; expr: string; round: string }>({ kind: "break", site: "", expr: "", round: "" });
  const [budget, setBudget] = useState(saved?.budget ?? "");
  const [onMachine, setOnMachine] = useState("");
  const [bad, setBad] = useState<Record<string, Set<string>>>({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const [browse, setBrowse] = useState<{ port: string; index?: number; start?: string } | null>(null);
  const assignment = useAssignment(store, view.definition);
  const assigned = assignment && assignment !== "unavailable" ? assignment : null;
  const host = useLive(base);
  const [savingLive, setSavingLive] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const focused = useRef(false);
  const unmounting = useRef(false);
  const browsing = useRef(false);
  browsing.current = !!browse;
  // the Escape that closes the folder picker must not cancel the dialog as well
  const pickerClosed = useRef(0);
  const close = useRef(onClose);
  close.current = onClose;
  const busyNow = useRef(busy);
  busyNow.current = busy;

  useEffect(() => {
    const d = dialog.current;
    unmounting.current = false;
    opener.current = document.activeElement;
    if (d && !d.open) { try { d.showModal(); } catch { d.setAttribute("open", ""); } }
    const cancel = (e: Event) => { e.preventDefault(); if (!browsing.current && !busyNow.current && performance.now() - pickerClosed.current > 150) close.current(); };
    // the browser may close a modal dialog by itself (a repeated Escape): the dialog then closes here as well
    const closed = () => { if (!unmounting.current) close.current(); };
    d?.addEventListener("cancel", cancel);
    d?.addEventListener("close", closed);
    return () => {
      unmounting.current = true;
      d?.removeEventListener("cancel", cancel);
      d?.removeEventListener("close", closed);
      if (d?.open) d.close();
      const o = opener.current as HTMLElement | null;
      if (o?.isConnected) o.focus({ preventScroll: true });
    };
  }, []);
  useEffect(() => { sget<{ types: Record<string, T> }>(`${base}/types`).then((r) => setCore(r.types)).catch(() => undefined); }, [base]);
  const pick = view.revisions.find((r) => r.number === number);
  useEffect(() => {
    setRev(null);
    if (!pick) return;
    let live = true;
    sget<{ revision: string; body: Record<string, unknown> }>(`${base}/revisions/${cap(pick.revision)}`)
      .then((r) => { if (live) setRev(r); }).catch((e) => { if (live) setMsg({ text: errText(e), error: true }); });
    return () => { live = false; };
  }, [base, pick?.revision]);
  // a run of the history prefills its revision and its exact input versions
  const prefillFrom = (run: string) => {
    setMsg(null);
    sget<RunView>(`${base}/runs/${cap(run)}`).then((v) => {
      const n = view.revisions.find((r) => r.revision === v.revision)?.number;
      if (n != null) setNumber(n);
      const f: Record<string, string> = {};
      for (const [port, vid] of Object.entries(v.inputs ?? {})) if (typeof vid === "string") f[port] = vid;
      setFrozen(f);
      setVals({});
      setTried(false);
    }).catch((e) => setMsg({ text: `The run's inputs could not be read — ${errText(e)}`, error: true }));
  };
  useEffect(() => { if (from) prefillFrom(from); }, [from]);
  const chooseSource = (s: string) => {
    setSource(s);
    setTried(false);
    if (s === "blank") { setVals({}); setFrozen({}); setNumber(newest); }
    else if (s === "last") { setVals(saved?.vals ?? {}); setFrozen(saved?.frozen ?? {}); setNumber(newest); }
    else prefillFrom(s);
  };

  const ports = portsOf(rev?.body ?? null);
  const sites = sitesOf(rev?.body ?? null);
  const fields = ports.map((p) => {
    const kind = kindOf(p, types), r = resolve(p.type, types);
    const versions = values.filter((x) => x.port === p.name);
    const fv = frozen[p.name];
    const version = fv ? versions.find((x) => x.inputVersion === fv) ?? values.find((x) => x.inputVersion === fv) : undefined;
    const usesVersion = !!fv;
    const v = vals[p.name];
    const c = usesVersion
      ? { error: version ? (version.type !== p.type ? `v${version.number} is a ${version.type}, this input takes ${p.type}.` : null) : "This value version is not in the project any more.", hint: null }
      : check(p, kind, v, r, !!bad[p.name]?.size);
    return { p, kind, r, versions, version, usesVersion, v, ...c };
  });
  const invalid = fields.filter((f) => f.error);
  // the first input to fill in has the focus once the inputs are known (otherwise the launch button)
  useEffect(() => {
    if (focused.current || !rev) return;
    focused.current = true;
    requestAnimationFrame(() => {
      const d = dialog.current;
      const first = invalid[0] ? d?.querySelector<HTMLElement>(`[data-field="${CSS.escape(invalid[0].p.name)}"] :is(${FOCUS})`) : null;
      (first ?? d?.querySelector<HTMLElement>('[data-testid="as-launch-go"]'))?.focus();
    });
  }, [rev]);
  useEffect(() => {
    if (rule.site || !selected || !sites.includes(selected)) return;
    setRule((x) => ({ ...x, site: selected }));
  }, [rev, selected]);
  const setVal = (port: string, v: unknown) => setVals((x) => ({ ...x, [port]: v }));
  const pickVersion = (port: string, vid: string) => {
    // a new value starts from the version shown, so it can be edited instead of typed again
    if (!vid) {
      const was = values.find((x) => x.inputVersion === frozen[port]);
      const f = fields.find((x) => x.p.name === port);
      if (was && f && absent(f.kind, vals[port])) setVal(port, shownValue(f.kind, was.value));
    }
    setFrozen((x) => { const n = { ...x }; if (vid) n[port] = vid; else delete n[port]; return n; });
  };
  const addRule = () => {
    if (!rule.site) return;
    const r: Rule = { id: `${rule.kind === "break" ? "b" : "a"}${rules.length + 1}`, kind: rule.kind, site: rule.site, ...(rule.round.trim() ? { round: Number(rule.round) } : {}), ...(rule.kind === "assert" ? { expr: rule.expr } : {}) };
    setRules([...rules, r]);
  };
  const changeLive = async (live: boolean) => {
    setSavingLive(true);
    try { await setHostLive(live); setMsg(null); } catch (e) { setMsg({ text: errText(e), error: true }); } finally { setSavingLive(false); }
  };
  const budgetBad = budget.trim() !== "" && !(Number.isInteger(Number(budget)) && Number(budget) >= 1);
  const ready = !!rev && rev.revision === pick?.revision;
  const launch = async () => {
    if (busy || !ready || !rev) return;
    setTried(true);
    if (invalid.length || budgetBad) {
      const at = invalid[0]?.p.name;
      setMsg({ text: invalid.length ? `${invalid.length === 1 ? "One input needs" : `${invalid.length} inputs need`} your attention.` : "The budget is a whole number of 1 or more.", error: true });
      requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>(at ? `[data-field="${CSS.escape(at)}"] :is(${FOCUS})` : '[data-testid="as-run-budget"]')?.focus());
      return;
    }
    setBusy(true); setMsg(null);
    try {
      const inputs: Record<string, string> = {};
      for (const f of fields) {
        if (f.usesVersion && f.version) { inputs[f.p.name] = f.version.inputVersion; continue; }
        if (absent(f.kind, f.v)) continue;  // an optional input left out
        const r = await spost<{ inputVersion: string }>(`${base}/inputs`, { project, port: f.p.name, type: f.p.type, value: valueFor(f.kind, f.v, f.r), requestId: requestId("input") });
        inputs[f.p.name] = r.inputVersion;
      }
      let plan: string | undefined;
      if (mode === "debug" && rules.length) plan = (await spost<{ plan: string }>(`${base}/plans`, { project, rules })).plan;
      const body: Record<string, unknown> = { project, revision: rev.revision, inputs, mode, requestId: requestId("run"), ...(plan ? { plan } : {}), ...(budget.trim() ? { budget: Number(budget) } : {}), ...launchMachine(onMachine, assigned) };
      const r = await spost<{ run: string; status: string }>(`${base}/runs`, body);
      const keep = Object.fromEntries(ports.filter((p) => vals[p.name] !== undefined).map((p) => [p.name, vals[p.name]]));
      writePersistentState(key, { vals: { ...(saved?.vals ?? {}), ...keep }, frozen: Object.fromEntries(Object.entries(frozen).filter(([k]) => ports.some((p) => p.name === k))), rules, budget } satisfies LaunchConfig);
      onLaunched(r.run, r.status);
    } catch (e) {
      setMsg({ text: `The run was not launched — ${errText(e)}`, error: true });
      setBusy(false);
    }
  };
  const keys = (e: React.KeyboardEvent) => {
    const t = e.target as HTMLElement;
    if (e.key === "F5" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) { e.preventDefault(); e.stopPropagation(); void launch(); return; }
    if (e.key === "Enter" && t.tagName === "INPUT" && t.hasAttribute("data-enter")) { e.preventDefault(); void launch(); }
  };
  const target = onMachine === "-" ? "local" : onMachine || assigned?.machine || "local";
  const verb = mode === "debug" ? "Start debugging" : "Run";
  const title = `${mode === "debug" ? "Debug" : "Run"} ${workflow}`;
  const required = ports.filter((p) => p.required).length;

  return (
    <dialog ref={dialog} className="as-launch-dialog" aria-labelledby="as-launch-title" aria-describedby="as-launch-desc" onKeyDown={keys}
      data-testid="as-launch-dialog" data-mode={mode} data-ready={ready ? "true" : "false"}>
      <div className="as-launch" data-testid="as-launch">
        <header className="as-launch-head">
          <h2 id="as-launch-title" data-testid="as-launch-title">{title}</h2>
          <button type="button" className="icon-btn" aria-label="Cancel" onClick={onClose} disabled={busy} data-testid="as-launch-close">×</button>
        </header>
        <p id="as-launch-desc" className="small muted">
          {ports.length ? `Give the ${ports.length === 1 ? "input" : `${ports.length} inputs`} this run starts with${required < ports.length ? ` (${required} required)` : ""}.` : rev ? "This revision takes no inputs." : "Reading the revision…"}
          {" "}Ctrl+Enter launches, Escape cancels.
        </p>
        <div className="as-launch-body">
          <div className="as-launch-grid">
            <label className="as-launch-opt">Mode
              <select value={mode} onChange={(e) => setMode(e.target.value as LaunchMode)} data-testid="as-run-mode">
                <option value="normal">Run (normal)</option>
                <option value="debug">Debug (breakpoints and assertions)</option>
              </select>
            </label>
            <label className="as-launch-opt">Revision
              <select value={number ?? ""} onChange={(e) => setNumber(Number(e.target.value))} data-testid="as-run-revision">
                {[...view.revisions].reverse().map((r) => <option key={r.revision} value={r.number}>{r.number}{r.number === newest ? " (newest)" : ""}</option>)}
              </select>
            </label>
            <label className="as-launch-opt">Start from
              <select value={source} onChange={(e) => chooseSource(e.target.value)} data-testid="as-launch-from">
                {saved && <option value="last">Last used settings</option>}
                <option value="blank">Empty form</option>
                {history.length > 0 && <optgroup label="Run history (its exact inputs)">
                  {history.map((h) => <option key={h.id} value={h.id}>{runName(history, h.id)} · r{h.revision} · {h.mode} · {h.status}</option>)}
                </optgroup>}
              </select>
            </label>
          </div>
          <fieldset className="as-launch-section" data-testid="as-launch-inputs">
            <legend>Inputs</legend>
            {!rev ? <div className="small muted" role="status">Reading revision {number}…</div> : !ports.length ? <div className="small muted">No inputs.</div> : fields.map((f) => {
              const id = `as-launch-${f.p.name}`, err = tried ? f.error : null;
              const described = [err && `${id}-error`, f.hint && `${id}-hint`, `${id}-about`].filter(Boolean).join(" ");
              const common = { id, "aria-invalid": err ? true : undefined, "aria-required": f.p.required || undefined, "aria-describedby": described, "data-focus": "" } as const;
              return (
                <div key={f.p.name} className={`as-launch-field${err ? " invalid" : ""}`} data-testid="as-launch-field" data-field={f.p.name} data-kind={f.kind} data-invalid={f.error ? "true" : "false"}>
                  <div className="as-launch-label">
                    <label htmlFor={f.usesVersion || f.kind === "structured" || f.kind === "folders" || f.kind === "list" ? undefined : id}><b>{f.p.name}</b>{f.p.required ? <span aria-hidden="true" className="error-text"> *</span> : <span className="muted"> (optional)</span>}</label>
                    <span id={`${id}-about`} className="small muted">{f.p.type}{f.p.readers.length ? ` · read by ${f.p.readers.join(", ")}` : ""}</span>
                    {f.versions.length > 0 && <select className="as-launch-version" value={frozen[f.p.name] ?? ""} onChange={(e) => pickVersion(f.p.name, e.target.value)} data-testid="as-run-version" data-port={f.p.name} aria-label={`${f.p.name}: a frozen value version`}>
                      <option value="">a new value…</option>
                      {frozen[f.p.name] && !f.versions.some((x) => x.inputVersion === frozen[f.p.name]) && <option value={frozen[f.p.name]}>{f.version ? `v${f.version.number} (${f.version.type})` : "a version not in this project"}</option>}
                      {[...f.versions].reverse().map((x) => <option key={x.inputVersion} value={x.inputVersion} title={x.origin ?? undefined}>v{x.number}</option>)}
                    </select>}
                  </div>
                  {f.usesVersion ? (
                    <pre className="as-pre as-launch-frozen" data-testid="as-launch-frozen" tabIndex={0} data-focus="" aria-label={`${f.p.name}: the value of ${f.version ? `v${f.version.number}` : "the version"}`}>{f.version ? (typeof f.version.value === "string" ? f.version.value : j(f.version.value)) : "—"}</pre>
                  ) : f.kind === "document" ? (
                    <span data-focus-wrap=""><DocumentSource media={f.r?.mediaType ?? ""} text={String(f.v ?? "")} label={`${f.p.name}: ${f.p.type} source`} onChange={(v) => setVal(f.p.name, v)} test="as-run-input" port={f.p.name} /></span>
                  ) : f.kind === "prompt" ? (
                    <textarea {...common} className="as-launch-prompt" rows={4} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name}
                      placeholder={`Type the ${f.p.name}…`} spellCheck />
                  ) : f.kind === "folder" ? (
                    <span className="as-launch-path">
                      <input {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} data-enter="" placeholder="/absolute/path/to/folder" spellCheck={false} />
                      <button type="button" className="btn small" onClick={() => setBrowse({ port: f.p.name, start: String(f.v ?? "").trim() || undefined })} data-testid="as-launch-browse" data-port={f.p.name} aria-label={`Browse for ${f.p.name}`}>Browse…</button>
                    </span>
                  ) : f.kind === "folders" || f.kind === "list" ? (
                    <ListField name={f.p.name} folders={f.kind === "folders"} items={listOf(f.v)} onChange={(xs) => setVal(f.p.name, xs)} describedBy={described} invalid={!!err}
                      onBrowse={(index, start) => setBrowse({ port: f.p.name, index, start })} />
                  ) : f.kind === "boolean" ? (
                    <select {...common} value={f.v === true ? "true" : f.v === false ? "false" : ""} onChange={(e) => setVal(f.p.name, e.target.value === "" ? undefined : e.target.value === "true")} data-testid="as-run-input" data-port={f.p.name}>
                      <option value="">choose…</option><option value="true">true</option><option value="false">false</option>
                    </select>
                  ) : f.kind === "enum" ? (
                    <select {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name}>
                      <option value="">choose…</option>{(f.r?.values ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
                    </select>
                  ) : f.kind === "integer" || f.kind === "number" ? (
                    <input {...common} type="number" step={f.kind === "integer" ? 1 : "any"} min={f.r?.base === "positiveInteger" ? 1 : undefined} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)}
                      data-testid="as-run-input" data-port={f.p.name} data-enter="" className="as-launch-number" />
                  ) : f.kind === "structured" ? (
                    <div className="as-launch-structured" data-focus-wrap="">
                      <ValueEditor t={{ ref: f.p.type }} value={f.v} onChange={(v) => setVal(f.p.name, v)} path={`launch.${f.p.name}`} pp="" name={f.p.name} required={f.p.required}
                        ctx={{ types, hidden: new Map(), viewer: "", onError: (path, b) => setBad((x) => {
                          const s = new Set(x[f.p.name] ?? []);
                          if (b === s.has(path)) return x;
                          if (b) s.add(path); else s.delete(path);
                          return { ...x, [f.p.name]: s };
                        }) }} />
                    </div>
                  ) : f.kind === "json" ? (
                    <textarea {...common} className="as-json" rows={3} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} placeholder="a JSON value, or text" spellCheck={false} />
                  ) : (
                    <input {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} data-enter="" className="as-launch-text" />
                  )}
                  {err && <span id={`${id}-error`} className="small error-text" data-testid="as-launch-error">{err}</span>}
                  {f.hint && !f.usesVersion && <span id={`${id}-hint`} className="small muted" data-testid="as-launch-hint">{f.hint}</span>}
                </div>
              );
            })}
          </fieldset>
          <fieldset className="as-launch-section" data-testid="as-launch-where">
            <legend>Where it runs</legend>
            <div className="small" data-testid="as-launch-assignment">
              {assignment === undefined ? "Reading the machine assignment…" : assignment === "unavailable" ? "Machine assignment is not available here: runs run on this server."
                : assigned ? <>Assigned to <b>{assigned.machine}</b>{assigned.envScript ? <> · env <code>{assigned.envScript}</code></> : null}{assigned.workDir ? <> · folder <code>{assigned.workDir}</code></> : null}</> : "No machine assigned: runs run on this server."}
              {assignment !== undefined && assignment !== "unavailable" && <>{" "}<button type="button" className="link-btn" onClick={onAssign} data-testid="as-launch-assign">{assigned ? "Change the assignment…" : "Assign a machine…"}</button></>}
            </div>
            <div className="as-row">
              <LaunchMachinePick value={onMachine} onChange={setOnMachine} assigned={assigned} />
              <span className="small muted">{onMachine ? "For this launch only; the assignment stays." : "Follows the assignment."}</span>
            </div>
            {host && <div className="as-row small">
              <label><input type="checkbox" checked={host.live} disabled={busy || savingLive || !!studioToken()} onChange={(e) => void changeLive(e.target.checked)} data-testid="as-launch-live" /> Call live models</label>
              <span className="muted">Host-wide until restart · uses provider credits{studioToken() ? " · owner only" : ""}</span>
            </div>}
            <label className="small">Budget (activations){" "}
              <input type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} size={6} placeholder="default" data-testid="as-run-budget" data-enter=""
                aria-invalid={tried && budgetBad ? true : undefined} />
            </label>
          </fieldset>
          {mode === "debug" && (
            <fieldset className="as-launch-section as-block" data-testid="as-run-rules">
              <legend>Breakpoints and assertions</legend>
              <div className="as-row small">
                <select value={rule.kind} onChange={(e) => setRule({ ...rule, kind: e.target.value as "break" | "assert" })} data-testid="as-run-rule-kind" aria-label="Rule kind"><option value="break">breakpoint</option><option value="assert">assertion</option></select>
                at <select value={rule.site} onChange={(e) => setRule({ ...rule, site: e.target.value })} data-testid="as-run-rule-site" aria-label="Rule site"><option value="">node…</option>{sites.map((s) => <option key={s} value={s}>{s}</option>)}</select>
                Round <input type="number" min={1} value={rule.round} onChange={(e) => setRule({ ...rule, round: e.target.value })} size={3} placeholder="any" data-testid="as-run-rule-round" aria-label="Round" />
                {rule.kind === "assert" && <input value={rule.expr} onChange={(e) => setRule({ ...rule, expr: e.target.value })} placeholder="left >= 0" data-testid="as-run-rule-expr" aria-label="Assertion" />}
                <button type="button" className="btn small" disabled={!rule.site || (rule.kind === "assert" && !rule.expr.trim())} onClick={addRule} data-testid="as-run-rule-add">Add rule</button>
              </div>
              {!rules.length && <div className="small muted">No rules: the run is recorded for the debugger and does not stop.</div>}
              <ul className="as-list small" aria-label="Rules">
                {rules.map((r, i) => <li key={r.id} data-testid="as-run-rule" data-site={r.site} data-kind={r.kind}>{r.kind === "break" ? "breakpoint" : "assertion"} at <code>{r.site}</code>{r.round ? ` Round ${r.round}` : ""}{r.expr ? `: ${r.expr}` : ""}{!sites.includes(r.site) && rev ? <span className="error-text"> (not in this revision)</span> : null}{" "}
                  <button type="button" className="link-btn" onClick={() => setRules(rules.filter((_, n) => n !== i))} aria-label={`Remove the ${r.kind === "break" ? "breakpoint" : "assertion"} at ${r.site}`}>remove</button></li>)}
              </ul>
            </fieldset>
          )}
        </div>
        <footer className="as-launch-foot">
          <span className={`small as-launch-msg ${msg?.error ? "error-text" : "muted"}`} role={msg?.error ? "alert" : "status"} data-testid="as-msg" data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={busy} data-testid="as-launch-cancel">Cancel</button>
          <button type="button" className="btn primary" disabled={busy || savingLive || !ready} onClick={() => void launch()} data-testid="as-launch-go"
            aria-keyshortcuts={mode === "debug" ? "F5" : "Control+F5"}>{busy ? "Launching…" : verb}</button>
        </footer>
      </div>
      {browse && <FolderPicker title={`Choose ${browse.port}`} hint={`The folder for the input ${browse.port}, on ${target === "local" ? "this server" : target} (where the run goes).`} start={browse.start} machine={target === "local" ? undefined : target}
        onClose={() => { pickerClosed.current = performance.now(); setBrowse(null); }} onChoose={(path) => {
          const b = browse;
          setBrowse(null);
          if (b.index === undefined) setVal(b.port, path);
          else setVal(b.port, (() => { const xs = [...listOf(vals[b.port])]; xs[b.index!] = path; return xs; })());
          requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>(`[data-field="${CSS.escape(b.port)}"] [data-testid="${b.index === undefined ? "as-run-input" : "as-run-item"}"]${b.index === undefined ? "" : `[data-index="${b.index}"]`}`)?.focus());
        }} />}
    </dialog>
  );
}

/** A list of texts (folders, with Browse…): one row each, added, removed and reordered by buttons. */
function ListField({ name, folders, items, onChange, onBrowse, describedBy, invalid }: {
  name: string; folders: boolean; items: string[]; onChange: (xs: string[]) => void; onBrowse: (index: number, start?: string) => void; describedBy: string; invalid: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const what = folders ? "folder" : "item";
  const focusRow = (i: number) => requestAnimationFrame(() => box.current?.querySelector<HTMLElement>(`[data-testid="as-run-item"][data-index="${i}"]`)?.focus());
  const add = () => { onChange([...items, ""]); focusRow(items.length); };
  return (
    <div ref={box} className="as-launch-list" role="group" aria-label={name} aria-describedby={describedBy} data-testid="as-run-list" data-port={name}>
      {!items.length && <span className="small muted">{folders ? "No folders yet." : "No items yet."}</span>}
      {items.map((x, i) => (
        <div key={i} className="as-launch-path" data-testid="as-run-row">
          <input value={x} onChange={(e) => onChange(items.map((y, n) => (n === i ? e.target.value : y)))} aria-label={`${name}: ${what} ${i + 1}`} aria-invalid={invalid || undefined}
            data-testid="as-run-item" data-index={i} data-focus={i === 0 ? "" : undefined} placeholder={folders ? "/absolute/path/to/folder" : ""} spellCheck={false}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) { e.preventDefault(); add(); } }} />
          {folders && <button type="button" className="btn small" onClick={() => onBrowse(i, x.trim() || undefined)} aria-label={`Browse for ${what} ${i + 1}`} data-testid="as-launch-browse" data-port={name} data-index={i}>Browse…</button>}
          <button type="button" className="btn small" disabled={i === 0} onClick={() => { const xs = [...items]; [xs[i - 1], xs[i]] = [xs[i], xs[i - 1]]; onChange(xs); }} aria-label={`Move ${what} ${i + 1} up`}>↑</button>
          <button type="button" className="btn small" onClick={() => { onChange(items.filter((_, n) => n !== i)); focusRow(Math.max(0, i - 1)); }} aria-label={`Remove ${what} ${i + 1}`} data-testid="as-run-item-remove">✕</button>
        </div>
      ))}
      <span className="as-row">
        <button type="button" className="btn small" onClick={add} data-testid="as-run-item-add" data-focus={items.length ? undefined : ""}>+ Add {what}</button>
        {folders && <button type="button" className="btn small" onClick={() => { onChange([...items, ""]); onBrowse(items.length); }} data-testid="as-run-item-browse">Browse and add…</button>}
      </span>
    </div>
  );
}
