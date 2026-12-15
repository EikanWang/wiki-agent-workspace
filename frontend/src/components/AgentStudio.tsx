/* Agent Studio (Run Time): one store at a time, its projects, the components of a project (workflows, Agents,
   Skills, models, types, tools, policies, roles) and the runs of its workflows. A workflow is drawn on the shared
   native canvas (NativeCanvas.tsx) through the Studio canvas source; every other component has a body editor with
   the store's diagnostics. Runs are driven by the server; this view launches them, follows their event log (SSE),
   answers their waits, steps a debug run, shows its Rounds and forks one from a recorded Round boundary.
   Design Time is shown and disabled (a later milestone). */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../api";
import { type CanvasApi, CanvasApiContext } from "./canvasApi";
import { confirmAction } from "./Confirm";
import type { NRegistry, RunRow } from "./DataEditor";
import { EditorBar, NativeCanvas, type DraftInfo, type Source, useCanvasEditor } from "./NativeCanvas";
import {
  asDef, type Boundary, type DefView, type Diag, type Draft, type Event, type ForkPreview, type Item, KINDS, type Kind, type Project,
  requestId, type RunRowS, type RunView, setStudioToken, sdel, sget, spost, sput, type StoreStatus, storePath, studioCanvasApi, studioToken,
  type Verdict,
} from "./agentStudioApi";
import "./AgentStudio.css";

export interface StudioNav { store: string | null; project: string | null; item: string | null }
type Msg = { text: string; error?: boolean } | null;
const cap = encodeURIComponent;
const errText = (e: unknown): string => {
  if (!(e instanceof ApiError)) return e instanceof Error ? e.message : String(e);
  const ds = Array.isArray(e.details?.diagnostics) ? (e.details.diagnostics as Diag[]) : [];
  return `${e.code}: ${e.message}${e.location ? ` (at ${e.location})` : ""}${ds.length ? ` — ${ds.map((d) => `${d.path}: ${d.message}`).join("; ")}` : ""}`;
};
const j = (v: unknown) => JSON.stringify(v, null, 2);
const short = (id: string) => id.slice(0, 11);
const KIND_LABEL: Record<Kind, string> = { workflow: "Workflows", agent: "Agents", skill: "Skills", model: "Models", type: "Types", tool: "Tools", policy: "Policies", role: "Roles" };
const TERMINAL = new Set(["completed", "failed", "cancelled", "partial"]);

function Status({ msg }: { msg: Msg }) {
  return <span className={`small ${msg?.error ? "error-text" : "muted"}`} role="status" aria-live="polite" data-testid="as-msg" data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>;
}
function Diags({ list, test = "as-diags" }: { list: Diag[]; test?: string }) {
  if (!list.length) return null;
  return <ul className="as-diags" data-testid={test}>{list.map((d, i) => <li key={i} className={(d.severity ?? "error") === "error" ? "error-text" : "muted"}><code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>;
}

// --------------------------------------------------------------------------- the sidebar: stores and projects
export function AgentStudioPanel({ nav, version, onNav, onChanged }: { nav: StudioNav; version: number; onNav: (n: StudioNav) => void; onChanged: () => void }) {
  const [stores, setStores] = useState<{ default: string; stores: StoreStatus[] } | null>(null);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [name, setName] = useState("");
  const [newStore, setNewStore] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [tick, setTick] = useState(0);
  const store = nav.store ?? stores?.default ?? null;
  const st = stores?.stores.find((s) => s.name === store);
  useEffect(() => {
    let live = true; // only the latest answer counts (an older one may describe a store still being created)
    sget<{ default: string; stores: StoreStatus[] }>("/stores").then((r) => { if (live) setStores(r); }).catch((e) => live && setMsg({ text: errText(e), error: true }));
    return () => { live = false; };
  }, [tick, version]);
  useEffect(() => {
    setProjects(null);
    if (!store || !st?.ready) return;
    let live = true;
    sget<{ projects: Project[] }>(`${storePath(store)}/projects`).then((r) => { if (live) setProjects(r.projects); }).catch((e) => live && setMsg({ text: errText(e), error: true }));
    return () => { live = false; };
  }, [store, st?.ready, tick, version]);
  const act = async (what: string, f: () => Promise<unknown>) => {
    setMsg(null);
    // the list may have been mounted again meanwhile: the app's version reaches whichever instance shows
    try { await f(); setTick((t) => t + 1); onChanged(); setMsg({ text: what }); } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const reset = async () => {
    if (!store) return;
    if (!(await confirmAction({ title: `Reset the store ${store}?`, message: `Delete every project, component, revision and run of the store ${store} (its file ${st?.path ?? ""}) and initialize it again. Other stores are not touched.`, confirmLabel: `Reset ${store}` }))) return;
    await act(`${store} was reset`, () => spost(`${storePath(store)}/reset`, { confirm: store }));
    onNav({ store, project: null, item: null });
  };
  return (
    <div className="as-panel" data-testid="as-panel">
      <div className="sidebar-section-title">Agent Studio</div>
      <label className="small">Store{" "}
        <select value={store ?? ""} onChange={(e) => onNav({ store: e.target.value, project: null, item: null })} data-testid="as-store">
          {(stores?.stores ?? []).map((s) => <option key={s.name} value={s.name}>{s.name}{s.default ? " (default)" : ""}{s.ready ? "" : " — not initialized"}</option>)}
        </select>
      </label>
      {st && <div className="small muted" data-testid="as-store-status" data-ready={st.ready ? "true" : "false"} title={st.path}>{st.ready ? `ready · schema ${st.schema} · ${short(st.store ?? "")}` : st.problem ?? "not initialized"}</div>}
      <div className="as-row">
        {st && !st.ready && <button className="btn small primary" onClick={() => void act(`${store} initialized`, () => spost(`${storePath(store!)}/init`))} data-testid="as-init">Initialize</button>}
        {st?.ready && <button className="btn small" onClick={() => void reset()} data-testid="as-reset">Reset…</button>}
      </div>
      <form className="as-row" onSubmit={(e) => { e.preventDefault(); const n = newStore.trim(); if (n) void act(`${n} initialized`, () => spost(`${storePath(n)}/init`)).then(() => { setNewStore(""); onNav({ store: n, project: null, item: null }); }); }}>
        <input value={newStore} onChange={(e) => setNewStore(e.target.value)} placeholder="new store name" aria-label="New store name" data-testid="as-new-store" />
        <button className="btn small" disabled={!newStore.trim()} data-testid="as-new-store-go">Add store</button>
      </form>
      {st?.ready && <>
        <div className="sidebar-section-title">Projects</div>
        <ul className="as-list" data-testid="as-projects">
          {(projects ?? []).map((p) => (
            <li key={p.project}><button className={nav.project === p.project ? "active" : ""} onClick={() => onNav({ store, project: p.project, item: null })} data-testid="as-project" data-name={p.name}>{p.name}</button></li>
          ))}
          {projects && projects.length === 0 && <li className="muted small">No project yet.</li>}
        </ul>
        <form className="as-row" onSubmit={(e) => { e.preventDefault(); const n = name.trim(); if (n) void act(`project ${n} created`, async () => { const r = await spost<{ project: string }>(`${storePath(store!)}/projects`, { name: n, requestId: requestId("project") }); setName(""); onNav({ store, project: r.project, item: null }); }); }}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="new project name" aria-label="New project name" data-testid="as-new-project" />
          <button className="btn small" disabled={!name.trim()} data-testid="as-new-project-go">New project</button>
        </form>
      </>}
      <Status msg={msg} />
    </div>
  );
}

// --------------------------------------------------------------------------- the main view
export default function AgentStudioView({ nav, onNav, onChanged }: { nav: StudioNav; onNav: (n: StudioNav) => void; onChanged: () => void }) {
  const [health, setHealth] = useState<{ designTime: { enabled: boolean; reason: string } } | null>(null);
  const [who, setWho] = useState<{ principal: string; title?: string } | null>(null);
  const [token, setToken] = useState(studioToken());
  const [items, setItems] = useState<Item[] | null>(null);
  const [tick, setTick] = useState(0);
  const [msg, setMsg] = useState<Msg>(null);
  const { store, project, item } = nav;
  useEffect(() => { sget<typeof health>("/health").then(setHealth).catch(() => setHealth(null)); }, []);
  useEffect(() => {
    if (!store) return;
    sget<{ principal: string; title?: string }>(`${storePath(store)}/whoami`).then(setWho).catch(() => setWho(null));
  }, [store, token]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => { setItems(null); }, [store, project]);
  useEffect(() => {
    // a reload keeps the list (and the open editor) until the new one arrives
    if (!store || !project) return;
    let live = true;
    sget<{ definitions: Item[] }>(`${storePath(store)}/projects/${cap(project)}/catalog`).then((r) => { if (live) setItems(r.definitions); }).catch((e) => live && setMsg({ text: errText(e), error: true }));
    return () => { live = false; };
  }, [store, project, tick]);
  const changed = () => { reload(); onChanged(); };
  const sel = items?.find((i) => i.definition === item) ?? null;
  return (
    <div className="agentsys-view as-view" data-testid="as-view" data-store={store ?? ""} data-project={project ?? ""}>
      <div className="agentsys-head">
        <span className="agentsys-name">Agent Studio</span>
        <span role="group" aria-label="Studio mode" className="ncv-seg" data-testid="as-mode">
          <button className="btn small toggle on" aria-pressed="true" data-testid="as-mode-runtime">Run Time</button>
          <button className="btn small" disabled aria-pressed="false" data-testid="as-mode-designtime" title={health?.designTime.reason ?? "Design Time is a later milestone"}>Design Time</button>
        </span>
        {store && <span className="small muted" data-testid="as-whoami">store <code>{store}</code> · acting as <b>{who?.principal ?? "?"}</b></span>}
        <label className="small muted" title="A Studio principal token of this store (empty: the store's owner, the signed-in user)">token{" "}
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} onBlur={() => setStudioToken(token)} size={10} aria-label="Studio principal token" data-testid="as-token" />
        </label>
        <Status msg={msg} />
      </div>
      {!store || !project ? <div className="agentsys-empty muted" data-testid="as-empty">Pick a store and a project in the list (or create one). A new project starts empty: draw its workflows from blank.</div> : (
        <div className="as-body">
          <Components store={store} project={project} items={items} sel={item} onSel={(id) => onNav({ ...nav, item: id })} onChanged={changed} onMsg={setMsg} />
          <div className="as-main">
            {!sel ? <div className="agentsys-empty muted">Select a component, or create one on the left.</div>
              : sel.kind === "workflow" ? <StudioWorkflow key={`${store}|${sel.definition}`} store={store} project={project} item={sel} onChanged={changed} />
                : <BodyEditor key={`${store}|${sel.definition}`} store={store} project={project} item={sel} onChanged={changed} />}
          </div>
        </div>
      )}
    </div>
  );
}

function Components({ store, project, items, sel, onSel, onChanged, onMsg }: { store: string; project: string; items: Item[] | null; sel: string | null; onSel: (id: string) => void; onChanged: () => void; onMsg: (m: Msg) => void }) {
  const [kind, setKind] = useState<Kind>("workflow");
  const [name, setName] = useState("");
  const create = async () => {
    try {
      const d = await spost<Draft>(`${storePath(store)}/drafts`, { project, kind, name: name.trim(), requestId: requestId("new") });
      setName(""); onChanged(); onSel(d.definition);
      onMsg({ text: `${kind} ${d.name} created as a draft` });
    } catch (e) { onMsg({ text: errText(e), error: true }); }
  };
  return (
    <div className="as-components" data-testid="as-components">
      {KINDS.map((k) => {
        const list = (items ?? []).filter((i) => i.kind === k);
        return (
          <div key={k} className="as-kind" data-kind={k}>
            <div className="small muted">{KIND_LABEL[k]}</div>
            <ul className="as-list">
              {list.map((i) => (
                <li key={i.definition}><button className={sel === i.definition ? "active" : ""} onClick={() => onSel(i.definition)} data-testid="as-item" data-kind={k} data-name={i.name}>
                  {i.name} <span className="muted small">{i.revisions.length ? `r${i.revisions[i.revisions.length - 1].number}` : "draft"}</span></button></li>
              ))}
            </ul>
          </div>
        );
      })}
      <form className="as-new" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void create(); }}>
        <select value={kind} onChange={(e) => setKind(e.target.value as Kind)} aria-label="Component kind" data-testid="as-new-kind">
          {KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "type" ? "TypeName" : "name"} aria-label="Component name" data-testid="as-new-name" />
        <button className="btn small" disabled={!name.trim()} data-testid="as-new-go">Create</button>
      </form>
    </div>
  );
}

// --------------------------------------------------------------------------- a workflow: the shared canvas and its runs
const TABS = { design: "Design", runs: "Runs" } as const;
function StudioWorkflow(p: { store: string; project: string; item: Item; onChanged: () => void }) {
  // the canvas editor (useCanvasEditor) reads its source from the context: it is provided above the editor
  const capi = useMemo(() => studioCanvasApi(p.store, p.project), [p.store, p.project]);
  return <CanvasApiContext.Provider value={capi}><StudioCanvas {...p} capi={capi} /></CanvasApiContext.Provider>;
}
function StudioCanvas({ store, project, item, onChanged, capi }: { store: string; project: string; item: Item; onChanged: () => void; capi: CanvasApi }) {
  const [st, setSt] = useState<{ src: Source; view: DefView; reg: NRegistry } | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [tab, setTab] = useState<keyof typeof TABS>("design");
  const [runs, setRuns] = useState<RunRowS[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const stamp = useRef(0);
  const base = storePath(store);
  const loadRuns = useCallback(async () => {
    setRuns((await sget<{ runs: RunRowS[] }>(`${base}/projects/${cap(project)}/runs`)).runs);
  }, [base, project]);
  const load = useCallback(async (revision?: number) => {
    try {
      const [view, reg] = await Promise.all([sget<DefView>(`${base}/definitions/${cap(item.definition)}${revision ? `?revision=${revision}` : ""}`), capi.registry("studio@1")]);
      const d = view.draft;
      const draft: DraftInfo | null = d ? { definition: asDef(view, d.body), layout: d.layout, baseRevision: view.revisions.find((r) => r.revision === d.baseRevision)?.number ?? null, token: `${d.draft}:${d.generation}` } : null;
      const head = Math.max(0, ...view.revisions.map((r) => r.number));
      setSt({ view, reg: { ...reg, source: capi.key }, src: { stamp: ++stamp.current, id: item.definition, saved: view.body ? asDef(view, view.body, view.number) : null, layout: view.layout ?? {}, draft, head } });
      await loadRuns();
    } catch (e) { setMsg({ text: `The workflow could not be loaded — ${errText(e)}`, error: true }); }
  }, [base, capi, item.definition, loadRuns]);
  useEffect(() => { void load(); }, [load]);
  const ed = useCanvasEditor(st?.src ?? null, { select: setSel, onMsg: setMsg, reload: (r) => void load(r), onChanged, onDeleted: onChanged });
  if (!st || !ed) return <div className="muted" data-testid="as-loading">{msg?.text ?? "Loading…"}</div>;
  const mine = new Map(st.view.revisions.map((r) => [r.revision, r.number]));
  const rows: RunRow[] = runs.filter((r) => mine.has(r.revision)).map((r) => ({ id: r.run, revision: mine.get(r.revision)!, status: r.status, fixture: null, synthetic: false, created: "", errorCode: null }));
  const viewer = Object.keys(st.reg.principals ?? {})[0] ?? "";
  return (
    <>
      <div className="wf-view as-workflow" data-testid="as-workflow" data-definition={item.definition} data-saved={ed.saved?.revision ?? ""} data-draft={ed.draft ? "true" : "false"}>
        <div className="agentsys-head">
          <span className="agentsys-name" data-testid="as-title">{item.name}</span>
          <label className="small muted">revision{" "}
            <select value={ed.saved?.revision ?? ""} disabled={!ed.saved} onChange={(e) => void load(Number(e.target.value))} data-testid="as-revision">
              {!ed.saved && <option value="">none (draft)</option>}
              {st.view.revisions.map((r) => <option key={r.revision} value={r.number}>{r.number}</option>)}
            </select>
          </label>
          <div className="agentsys-tabs" role="tablist" aria-label="Workflow views">
            {(Object.keys(TABS) as (keyof typeof TABS)[]).map((t) => <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => setTab(t)} data-testid={`as-tab-${t}`}>{TABS[t]}</button>)}
          </div>
          <Status msg={msg} />
        </div>
        <EditorBar ed={ed} />
        {tab === "design" && (
          <NativeCanvas ed={ed} reg={st.reg} sel={sel} onSel={setSel} viewer={viewer} fixtures={[]} runs={rows} run={run} setRun={setRun}
            onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }}
            dataEditor={() => null} opDetails={() => null}
            overview={<div className="agentsys-form"><h4>{item.name}{ed.saved ? ` · revision ${ed.saved.revision}` : " · not frozen yet"}</h4>
              <div className="small muted">Place stencils from the palette, wire data to ports and outcomes to nodes, then Publish: the store freezes an immutable revision with its exact pins. Runs start on the Runs tab.</div></div>} />
        )}
        {tab === "runs" && <RunsPanel store={store} project={project} view={st.view} runs={rows} run={run} setRun={(r) => { setRun(r); void loadRuns(); }} />}
      </div>
    </>
  );
}

// --------------------------------------------------------------------------- runs: launch, follow, answer, debug, fork
interface InputPort { name: string; type: string }
const inputsOf = (body: Record<string, unknown> | null): InputPort[] =>
  Object.values((body?.data ?? {}) as Record<string, { input?: string; type: string }>).filter((d) => typeof d.input === "string").map((d) => ({ name: d.input!, type: d.type }));
const parse = (t: string): unknown => { try { return JSON.parse(t); } catch { return t; } };

function RunsPanel({ store, project, view, runs, run, setRun }: { store: string; project: string; view: DefView; runs: RunRow[]; run: string | null; setRun: (r: string | null) => void }) {
  const base = storePath(store);
  const [number, setNumber] = useState<number | null>(view.revisions.length ? view.revisions[view.revisions.length - 1].number : null);
  const [rev, setRev] = useState<{ revision: string; body: Record<string, unknown> } | null>(null);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [mode, setMode] = useState<"normal" | "debug">("normal");
  const [rules, setRules] = useState("[]");
  const [budget, setBudget] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const pick = view.revisions.find((r) => r.number === number);
  useEffect(() => {
    if (!pick) { setRev(null); return; }
    sget<{ revision: string; body: Record<string, unknown> }>(`${base}/revisions/${cap(pick.revision)}`).then(setRev).catch((e) => setMsg({ text: errText(e), error: true }));
  }, [base, pick?.revision]);
  const ports = inputsOf(rev?.body ?? null);
  const launch = async () => {
    if (!rev) return;
    setBusy(true); setMsg(null);
    try {
      const inputs: Record<string, string> = {};
      for (const p of ports) {
        const r = await spost<{ inputVersion: string }>(`${base}/inputs`, { project, port: p.name, type: p.type, value: parse(vals[p.name] ?? ""), requestId: requestId("input") });
        inputs[p.name] = r.inputVersion;
      }
      let plan: string | undefined;
      if (mode === "debug") {
        const rs = JSON.parse(rules || "[]");
        if (Array.isArray(rs) && rs.length) plan = (await spost<{ plan: string }>(`${base}/plans`, { project, rules: rs })).plan;
      }
      const body: Record<string, unknown> = { project, revision: rev.revision, inputs, mode, requestId: requestId("run"), ...(plan ? { plan } : {}), ...(budget.trim() ? { budget: Number(budget) } : {}) };
      const r = await spost<{ run: string; status: string }>(`${base}/runs`, body);
      setRun(r.run);
      setMsg({ text: `run ${short(r.run)} launched (${r.status})` });
    } catch (e) { setMsg({ text: `The run was not launched — ${errText(e)}`, error: true }); }
    finally { setBusy(false); }
  };
  return (
    <div className="as-runs" data-testid="as-runs">
      <fieldset className="wf-fieldset" data-testid="as-launch">
        <legend>Launch</legend>
        {!view.revisions.length ? <div className="small muted">Publish the workflow first: a run starts on a frozen revision.</div> : <>
          <label className="small">revision{" "}
            <select value={number ?? ""} onChange={(e) => setNumber(Number(e.target.value))} data-testid="as-run-revision">
              {view.revisions.map((r) => <option key={r.revision} value={r.number}>{r.number}</option>)}
            </select>
          </label>
          {ports.map((p) => (
            <label key={p.name} className="small as-input">{p.name} <span className="muted">{p.type}</span>
              <input value={vals[p.name] ?? ""} onChange={(e) => setVals((v) => ({ ...v, [p.name]: e.target.value }))} placeholder="a JSON value" data-testid="as-run-input" data-port={p.name} />
            </label>
          ))}
          <label className="small">mode{" "}
            <select value={mode} onChange={(e) => setMode(e.target.value as "normal" | "debug")} data-testid="as-run-mode"><option value="normal">normal</option><option value="debug">debug</option></select>
          </label>
          <label className="small">budget <input value={budget} onChange={(e) => setBudget(e.target.value)} size={6} placeholder="default" data-testid="as-run-budget" /></label>
          {mode === "debug" && <label className="small as-block">debug rules (JSON: [{"{"}"id", "kind": "break" | "assert", "site", "round"?, "call"?, "expr"?{"}"}])
            <textarea value={rules} onChange={(e) => setRules(e.target.value)} rows={3} spellCheck={false} data-testid="as-run-rules" /></label>}
          <button className="btn primary small" disabled={busy || !rev} onClick={() => void launch()} data-testid="as-launch-go">Launch</button>
        </>}
        <Status msg={msg} />
      </fieldset>
      <label className="small">run{" "}
        <select value={run ?? ""} onChange={(e) => setRun(e.target.value || null)} data-testid="as-run-pick">
          <option value="">—</option>
          {runs.map((r) => <option key={r.id} value={r.id}>{short(r.id)} · revision {r.revision} · {r.status}</option>)}
        </select>
      </label>
      {run && <RunDetail key={run} store={store} run={run} onFork={(r) => setRun(r)} />}
    </div>
  );
}

function useRunEvents(store: string, run: string, onStatus: () => void): { events: Event[]; live: boolean } {
  const [events, setEvents] = useState<Event[]>([]);
  const [live, setLive] = useState(true);
  const cb = useRef(onStatus);
  cb.current = onStatus;
  useEffect(() => {
    let cursor = 0, stop = false;
    const path = `${storePath(store)}/runs/${cap(run)}`;
    if (!studioToken()) {
      // the run's durable event log as server-sent events (it resumes from Last-Event-ID by itself)
      const es = new EventSource(`/api/v1/studio${path}/stream`);
      es.addEventListener("transition", (m) => { const e = JSON.parse((m as MessageEvent).data) as Event; setEvents((x) => (x.some((y) => y.cursor === e.cursor) ? x : [...x, e])); });
      es.addEventListener("status", () => cb.current());
      es.addEventListener("end", () => { cb.current(); setLive(false); es.close(); });
      return () => es.close();
    }
    // a principal token is a header, which EventSource cannot send: page the same log instead
    const poll = async () => {
      while (!stop) {
        try {
          const r = await sget<{ events: Event[]; cursor: number; status: string }>(`${path}/events?after=${cursor}`);
          if (r.events.length) { cursor = r.cursor; setEvents((x) => [...x, ...r.events]); cb.current(); }
          if (TERMINAL.has(r.status) && !r.events.length) { setLive(false); cb.current(); return; }
        } catch { /* retried */ }
        await new Promise((res) => window.setTimeout(res, 800));
      }
    };
    void poll();
    return () => { stop = true; };
  }, [store, run]);
  return { events, live };
}

function RunDetail({ store, run, onFork }: { store: string; run: string; onFork: (run: string) => void }) {
  const path = `${storePath(store)}/runs/${cap(run)}`;
  const [v, setV] = useState<RunView | null>(null);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [usage, setUsage] = useState<Record<string, unknown> | null>(null);
  const [bounds, setBounds] = useState<Boundary[]>([]);
  const [msg, setMsg] = useState<Msg>(null);
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [fork, setFork] = useState<{ boundary: Boundary; overrides: string; preview?: ForkPreview } | null>(null);
  const refresh = useCallback(() => {
    sget<RunView>(path).then(setV).catch((e) => setMsg({ text: errText(e), error: true }));
    sget<{ verdicts: Verdict[] }>(`${path}/verdicts`).then((r) => setVerdicts(r.verdicts)).catch(() => undefined);
    sget<Record<string, unknown>>(`${path}/usage`).then(setUsage).catch(() => undefined);
    sget<{ boundaries: Boundary[] }>(`${path}/boundaries`).then((r) => setBounds(r.boundaries)).catch(() => undefined);
  }, [path]);
  useEffect(() => { refresh(); }, [refresh]);
  const { events, live } = useRunEvents(store, run, refresh);
  const act = async (what: string, f: () => Promise<unknown>) => {
    setMsg(null);
    try { await f(); setMsg({ text: what }); refresh(); } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  if (!v) return <div className="muted small">{msg?.text ?? "Loading the run…"}</div>;
  return (
    <div className="as-run" data-testid="as-run" data-run={run} data-status={v.status} data-live={live ? "true" : "false"}>
      <div className="as-row">
        <b>run {short(run)}</b> <span data-testid="as-run-status">{v.status}</span>{v.exitReason ? <span className="muted"> ({v.exitReason})</span> : null}
        <span className="muted small">mode {v.mode} · origin {v.origin} · budget {v.budget.used}/{v.budget.limit}{v.round ? ` · ${v.loop} Round ${v.round}` : ""}</span>
        {!TERMINAL.has(v.status) && <button className="btn small" onClick={() => void act("cancelled", () => spost(`${path}/cancel`, { requestId: requestId("cancel") }))} data-testid="as-run-cancel">Cancel</button>}
        <Status msg={msg} />
      </div>
      {v.outputs && <pre className="as-pre" data-testid="as-run-outputs">{j(v.outputs)}</pre>}
      {v.gate && (
        <fieldset className="wf-fieldset" data-testid="as-gate" data-site={v.gate.site}>
          <legend>Held at {v.gate.site} ({v.gate.phase}{v.gate.round ? `, Round ${v.gate.round}` : ""}) by rule {v.gate.rule}</legend>
          {(["step", "continue", "stop"] as const).map((c) => <button key={c} className="btn small" onClick={() => void act(c, () => spost(`${path}/commands`, { command: c, gate: v.gate!.gate }))} data-testid={`as-gate-${c}`}>{c}</button>)}
        </fieldset>
      )}
      {(v.waits ?? []).map((w) => (
        <fieldset key={w.wait} className="wf-fieldset" data-testid="as-wait" data-node={w.node}>
          <legend>{w.label ?? w.node} waits for {w.grant === "approve" ? "an approval" : "an answer"}{w.round ? ` (Round ${w.round})` : ""}</legend>
          {w.prompt != null && <div className="small">{typeof w.prompt === "string" ? w.prompt : j(w.prompt)}</div>}
          {w.reply === "Boolean" ? <>
            <button className="btn small primary" onClick={() => void act("approved", () => spost(`${path}/replies`, { wait: w.wait, value: true, requestId: requestId("reply") }))} data-testid="as-wait-approve">Approve</button>
            <button className="btn small" onClick={() => void act("refused", () => spost(`${path}/replies`, { wait: w.wait, value: false, requestId: requestId("reply") }))} data-testid="as-wait-refuse">Refuse</button>
          </> : <form className="as-row" onSubmit={(e) => { e.preventDefault(); void act("answered", () => spost(`${path}/replies`, { wait: w.wait, value: replies[w.wait] ?? "", requestId: requestId("reply") })); }}>
            <input value={replies[w.wait] ?? ""} onChange={(e) => setReplies((r) => ({ ...r, [w.wait]: e.target.value }))} aria-label={`Answer for ${w.node}`} data-testid="as-wait-answer" />
            <button className="btn small primary" data-testid="as-wait-send">Send</button>
          </form>}
        </fieldset>
      ))}
      {verdicts.length > 0 && <table className="as-table" data-testid="as-verdicts"><tbody>{verdicts.map((x, i) => <tr key={i} data-verdict={x.verdict}><td>{x.rule}</td><td>{x.site}</td><td>{x.verdict}</td><td><code>{JSON.stringify(x.operands)}</code></td></tr>)}</tbody></table>}
      {bounds.length > 0 && (
        <fieldset className="wf-fieldset" data-testid="as-rounds">
          <legend>Rounds (restart boundaries)</legend>
          {bounds.map((b) => <button key={b.boundary} className="btn small" onClick={() => setFork({ boundary: b, overrides: "{}" })} data-testid="as-round" data-round={b.round}>{b.loop} R{b.round}</button>)}
          {fork && <div className="as-block" data-testid="as-fork">
            <label className="small">Fork from {fork.boundary.loop} Round {fork.boundary.round}: slot overrides (JSON)
              <textarea rows={2} value={fork.overrides} onChange={(e) => setFork({ ...fork, overrides: e.target.value, preview: undefined })} spellCheck={false} data-testid="as-fork-overrides" /></label>
            <button className="btn small" onClick={() => void act("fork previewed", async () => setFork({ ...fork, preview: await spost<ForkPreview>(`${path}/fork/preview`, { loop: fork.boundary.loop, round: fork.boundary.round, overrides: JSON.parse(fork.overrides || "{}") }) }))} data-testid="as-fork-preview">Preview</button>
            {fork.preview && <>
              <pre className="as-pre" data-testid="as-fork-preview-out">{j({ slots: fork.preview.slots, overrides: fork.preview.overrides, reused: fork.preview.reused, budget: fork.preview.budget })}</pre>
              <button className="btn small primary" onClick={() => void act("fork launched", async () => { const r = await spost<{ run: string }>(`${path}/fork`, { token: fork.preview!.token, requestId: requestId("fork") }); setFork(null); onFork(r.run); })} data-testid="as-fork-go">Launch fork</button>
            </>}
          </div>}
        </fieldset>
      )}
      {usage && <details className="small" data-testid="as-usage"><summary>usage</summary><pre className="as-pre">{j(usage)}</pre></details>}
      <details className="small" open data-testid="as-events"><summary>events ({events.length}){live ? " · live" : ""}</summary>
        <table className="as-table"><tbody>{events.map((e) => (
          <tr key={e.cursor} data-testid="as-event" data-kind={e.kind}><td>{e.cursor}</td><td>{e.callPath ?? ""}</td><td>{e.kind}</td><td>{e.loop ? `${e.loop} R${e.round}` : ""}</td><td>{e.node ?? ""}</td><td>{e.outcome ?? ""}</td><td className="muted">{e.note ?? ""}</td></tr>
        ))}</tbody></table>
      </details>
    </div>
  );
}

// --------------------------------------------------------------------------- every other component: its body
function BodyEditor({ store, project, item, onChanged }: { store: string; project: string; item: Item; onChanged: () => void }) {
  const base = storePath(store);
  const [view, setView] = useState<DefView | null>(null);
  const [text, setText] = useState("");
  const [diags, setDiags] = useState<Diag[]>([]);
  const [msg, setMsg] = useState<Msg>(null);
  const [deps, setDeps] = useState<unknown>(null);
  const [file, setFile] = useState<{ path: string; text: string | null; binary: boolean } | null>(null);
  const load = useCallback(async () => {
    try {
      const v = await sget<DefView>(`${base}/definitions/${cap(item.definition)}`);
      setView(v);
      setText(j(v.draft?.body ?? v.body ?? {}));
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  }, [base, item.definition]);
  useEffect(() => { void load(); }, [load]);
  if (!view) return <div className="muted">{msg?.text ?? "Loading…"}</div>;
  const draft = view.draft;
  const parsed = (): Record<string, unknown> => JSON.parse(text);
  const act = async (f: () => Promise<string>) => {
    setMsg(null);
    try { setMsg({ text: await f() }); } catch (e) { setMsg({ text: errText(e), error: true }); if (e instanceof ApiError && Array.isArray(e.details?.diagnostics)) setDiags(e.details.diagnostics as Diag[]); }
  };
  const save = async (): Promise<Draft> => {
    const body = parsed();
    const d = draft ? await sput<Draft>(`${base}/drafts/${cap(draft.draft)}`, { generation: draft.generation, body })
      : await spost<Draft>(`${base}/drafts`, { project, definition: item.definition, body, baseRevision: view.revision ?? undefined, requestId: requestId("draft") });
    setView({ ...view, draft: d });
    return d;
  };
  const check = () => act(async () => {
    const r = await spost<{ valid: boolean; diagnostics: Diag[] }>(`${base}/projects/${cap(project)}/check`, { kind: item.kind, body: parsed(), definition: item.definition });
    setDiags(r.diagnostics);
    return r.valid ? "valid" : `${r.diagnostics.length} diagnostics`;
  });
  const saveDraft = () => act(async () => { const d = await save(); setText(j(d.body)); onChanged(); return `draft saved (generation ${d.generation})`; });
  const freeze = () => act(async () => {
    const d = await save();
    const r = await spost<{ revision: string; number: number; created: boolean; diagnostics: Diag[] }>(`${base}/drafts/${cap(d.draft)}/freeze`, { generation: d.generation, requestId: requestId("freeze") });
    await sdel(`${base}/drafts/${cap(d.draft)}`);
    setDiags(r.diagnostics); await load(); onChanged();
    return r.created ? `revision ${r.number} frozen` : `identical to revision ${r.number}`;
  });
  const discard = () => act(async () => { if (draft) await sdel(`${base}/drafts/${cap(draft.draft)}`); await load(); onChanged(); return "draft discarded"; });
  const archive = () => act(async () => { await spost(`${base}/definitions/${cap(item.definition)}/archive`, { archived: !view.archived }); await load(); onChanged(); return view.archived ? "restored" : "archived"; });
  const dependents = () => act(async () => { if (!view.revision) return "no revision"; setDeps(await sget(`${base}/revisions/${cap(view.revision)}/dependents`)); return "dependents loaded"; });
  const entries = item.kind === "skill" ? Object.keys(((draft?.body ?? view.body ?? {}) as { entries?: Record<string, unknown> }).entries ?? {}) : [];
  const openFile = (p: string) => act(async () => {
    const f = draft ? await sget<{ path: string; text: string | null; binary: boolean }>(`${base}/drafts/${cap(draft.draft)}/files?path=${cap(p)}`)
      : await sget<{ path: string; text: string | null; binary: boolean }>(`${base}/revisions/${cap(view.revision!)}/files?path=${cap(p)}`);
    setFile(f); return p;
  });
  const writeFile = () => act(async () => {
    if (!file || file.text == null) return "binary files are kept as they are";
    const ops = [{ op: entries.includes(file.path) ? "replace" : "create", path: file.path, content: file.text }];
    const d = draft ? await sput<Draft>(`${base}/drafts/${cap(draft.draft)}`, { generation: draft.generation, body: { ops } })
      : await spost<Draft>(`${base}/drafts`, { project, definition: item.definition, body: { ...(view.body ?? {}), ops }, baseRevision: view.revision ?? undefined, requestId: requestId("draft") });
    setView({ ...view, draft: d }); setText(j(d.body)); onChanged();
    return `${file.path} written to the draft`;
  });
  return (
    <div className="as-editor" data-testid="as-editor" data-kind={item.kind} data-draft={draft ? "true" : "false"}>
      <div className="agentsys-head">
        <span className="agentsys-name" data-testid="as-title">{item.name}</span>
        <span className="small muted">{item.kind} · {view.number ? `revision ${view.number}` : "never frozen"}{draft ? " · draft open" : ""}{view.archived ? " · archived" : ""}</span>
        <Status msg={msg} />
      </div>
      <div className="as-row">
        <button className="btn small" onClick={() => void check()} data-testid="as-validate">Validate</button>
        <button className="btn small" onClick={() => void saveDraft()} data-testid="as-save-draft">Save draft</button>
        <button className="btn small primary" onClick={() => void freeze()} data-testid="as-freeze">Freeze revision</button>
        {draft && <button className="btn small" onClick={() => void discard()} data-testid="as-discard">Discard draft</button>}
        <button className="btn small" disabled={!view.revision} onClick={() => void dependents()} data-testid="as-dependents">Dependents</button>
        <button className="btn small" onClick={() => void archive()} data-testid="as-archive">{view.archived ? "Restore" : "Archive"}</button>
      </div>
      <Diags list={diags} />
      {item.kind === "skill" && (
        <fieldset className="wf-fieldset" data-testid="as-skill-files">
          <legend>Package files</legend>
          {entries.map((p) => <button key={p} className="btn small" onClick={() => void openFile(p)} data-testid="as-skill-file" data-path={p}>{p}</button>)}
          <button className="btn small" onClick={() => setFile({ path: "new.md", text: "", binary: false })} data-testid="as-skill-new">New file</button>
          {file && <div className="as-block">
            <input value={file.path} onChange={(e) => setFile({ ...file, path: e.target.value })} aria-label="File path" data-testid="as-skill-path" />
            {file.binary ? <div className="small muted">A binary file: it is kept byte for byte.</div>
              : <textarea rows={10} value={file.text ?? ""} onChange={(e) => setFile({ ...file, text: e.target.value })} spellCheck={false} data-testid="as-skill-text" />}
            <button className="btn small" disabled={file.binary} onClick={() => void writeFile()} data-testid="as-skill-write">Write to draft</button>
          </div>}
        </fieldset>
      )}
      <label className="small as-block">Body (JSON){item.kind === "skill" ? " — the package tree; edit files above" : ""}
        <textarea className="as-json" rows={18} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} data-testid="as-body" />
      </label>
      {deps != null && <pre className="as-pre" data-testid="as-dependents-out">{j(deps)}</pre>}
      <div className="small muted">Revisions: {view.revisions.map((r) => `r${r.number} ${r.digest.slice(0, 12)}`).join(" · ") || "none"}</div>
    </div>
  );
}

