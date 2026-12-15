/* Agent Studio (Run Time): one store at a time, its projects, the components of a project (workflows, Agents,
   Skills, models, types, tools, policies, roles) and the runs of its workflows. A workflow opens in the Designer
   (studio/StudioDesigner.tsx: the shared native canvas with its runs and debugger in one workspace); every other
   component in its own editor (studio/StudioEditors.tsx: one form per kind, never a JSON body). Runs are driven by
   the server. Design Time is shown and disabled (a later milestone). */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { readPersistentState, usePersistentState, writePersistentState } from "../persist";
import { confirmAction } from "./Confirm";
import {
  type Draft, type Item, KINDS, type Kind, type Project, requestId, setStudioToken, sget, spost, type StoreStatus, storePath, studioToken,
} from "./agentStudioApi";
import { cap, errText, type Msg, short, Status } from "./studio/common";
import StudioDesigner from "./studio/StudioDesigner";
import ComponentEditor from "./studio/StudioEditors";
import { ProjectPanel } from "./studio/StudioComposition";
import "./AgentStudio.css";

export interface StudioNav { store: string | null; project: string | null; item: string | null }
const NONE: StudioNav = { store: null, project: null, item: null };
const str = (v: unknown) => (typeof v === "string" && v ? v : null);
/** The store, project and open component, kept across a reload (restored on return; a stale one shows the picker). */
export function useStudioNav(): [StudioNav, (n: StudioNav) => void] {
  const [nav, setNav] = useState<StudioNav>(() => {
    const n = readPersistentState<Partial<StudioNav> | null>("studio.nav", null);
    return n && typeof n === "object" ? { store: str(n.store), project: str(n.project), item: str(n.item) } : NONE;
  });
  const set = useCallback((n: StudioNav) => { setNav(n); writePersistentState("studio.nav", n.store ? n : null); }, []);
  return [nav, set];
}
const KIND_LABEL: Record<Kind, string> = { workflow: "Workflows", agent: "Agents", skill: "Skills", model: "Models", type: "Types", tool: "Tools", policy: "Policies", role: "Roles", source: "Sources" };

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
    if (!(await confirmAction({ title: `Reset the store ${store}?`, message: `Delete every project, component, revision and run of the store ${store} (its file agent-studio/${store}.sqlite3 in the state directory) and initialize it again. Other stores are not touched.`, confirmLabel: `Reset ${store}` }))) return;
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
      {st && <div className="small muted" data-testid="as-store-status" data-ready={st.ready ? "true" : "false"}>{st.ready ? `ready · schema ${st.schema} · ${short(st.store ?? "")}` : st.problem ?? "not initialized"}</div>}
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
            <li key={p.project}><button className={nav.project === p.project ? "active" : ""} onClick={() => onNav({ store, project: p.project, item: null })} data-testid="as-project" data-name={p.name} data-project={p.project}>{p.name}</button></li>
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
/** `listShown`: the sidebar shows the store and project list; when it does not, the view offers its own picker. */
export default function AgentStudioView({ nav, onNav, onChanged, listShown = true }: { nav: StudioNav; onNav: (n: StudioNav) => void; onChanged: () => void; listShown?: boolean }) {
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
    sget<{ definitions: Item[] }>(`${storePath(store)}/projects/${cap(project)}/catalog`).then((r) => { if (live) setItems(r.definitions); }).catch((e) => {
      if (!live) return;
      setMsg({ text: errText(e), error: true });
      // a remembered project that is gone (a reset store): back to the picker
      if (e instanceof ApiError && e.status === 404) onNav({ store, project: null, item: null });
    });
    return () => { live = false; };
  }, [store, project, tick]);
  const [projectName, setProjectName] = useState("");
  useEffect(() => {
    setProjectName("");
    if (!store || !project) return;
    sget<{ projects: Project[] }>(`${storePath(store)}/projects`).then((r) => setProjectName(r.projects.find((x) => x.project === project)?.name ?? project)).catch(() => undefined);
  }, [store, project]);
  const changed = useCallback(() => { reload(); onChanged(); }, [reload, onChanged]);
  const sel = items?.find((i) => i.definition === item) ?? null;
  // the last workflow opened keeps its Designer mounted (canvas, selection, runs) while another component is edited
  const [flow, setFlow] = useState<string | null>(null);
  useEffect(() => { setFlow(null); }, [store, project]);
  useEffect(() => { if (sel?.kind === "workflow") setFlow(sel.definition); }, [sel?.definition, sel?.kind]);
  const flowItem = items?.find((i) => i.definition === flow && i.kind === "workflow") ?? null;
  // the component column folds away while a workflow is open (the canvas's palette lists the same definitions)
  // (folded by default, so each component is listed once; an explicit unfold is kept)
  const [shown, setShown] = usePersistentState("studio.componentsShown", false);
  const fold = !shown && sel?.kind === "workflow";
  return (
    <div className="agentsys-view as-view" data-testid="as-view" data-store={store ?? ""} data-project={project ?? ""}>
      <div className="agentsys-head">
        <span className="agentsys-name">Agent Studio</span>
        <span role="group" aria-label="Interaction mode" className="ncv-seg" data-testid="as-mode">
          <span className="small muted" data-testid="as-mode-label">Interaction mode</span>
          <button className="btn small toggle on" aria-pressed="true" data-testid="as-mode-runtime">Run Time</button>
          <button className="btn small" disabled aria-pressed="false" data-testid="as-mode-designtime" title={health?.designTime.reason ?? "Design Time is a later milestone"}>Design Time</button>
        </span>
        {!listShown && <StudioPicker nav={nav} onNav={onNav} />}
        {store && <span className="small muted" data-testid="as-whoami">store <code>{store}</code> · acting as <b>{who?.principal ?? "?"}</b></span>}
        <label className="small muted" title="A Studio principal token of this store (empty: the store's owner, the signed-in user)">token{" "}
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} onBlur={() => setStudioToken(token)} size={10} aria-label="Studio principal token" data-testid="as-token" />
        </label>
        <Status msg={msg} />
      </div>
      {!store || !project ? <div className="agentsys-empty muted" data-testid="as-empty">Pick a store and a project {listShown ? "in the list (or create one)" : "above (the sidebar lists them and creates new ones)"}. A new project starts empty: draw its workflows from blank.</div> : (
        <div className="as-body">
          {fold
            ? <button className="sidebar-strip as-components-strip" onClick={() => setShown(true)} title="Show the components" aria-label="Show the components" data-testid="as-components-unfold"><span>›</span><span className="fold-strip-label">Components</span></button>
            : <Components store={store} project={project} items={items} sel={item} onSel={(id) => onNav({ ...nav, item: id })} onChanged={changed} onMsg={setMsg}
              onImported={(p) => { changed(); onNav({ store, project: p, item: null }); }} onFold={sel?.kind === "workflow" ? () => setShown(false) : undefined} />}
          <div className="as-main">
            {!sel && <div className="agentsys-empty muted">Select a component, or create one on the left.</div>}
            {flowItem && items && (
              <div className="as-keep" hidden={sel?.definition !== flowItem.definition} data-testid="as-designer-slot" data-shown={sel?.definition === flowItem.definition ? "true" : "false"}>
                <StudioDesigner key={`${store}|${flowItem.definition}`} store={store} project={project} projectName={projectName} item={flowItem} items={items} onChanged={changed} onOpen={(id) => onNav({ ...nav, item: id })} shown={sel?.definition === flowItem.definition} />
              </div>
            )}
            {sel && sel.kind !== "workflow" && items && <ComponentEditor key={`${store}|${sel.definition}`} store={store} project={project} item={sel} items={items} onChanged={changed} />}
          </div>
        </div>
      )}
    </div>
  );
}

function Components({ store, project, items, sel, onSel, onChanged, onMsg, onImported, onFold }: { store: string; project: string; items: Item[] | null; sel: string | null; onSel: (id: string) => void; onChanged: () => void; onMsg: (m: Msg) => void; onImported: (project: string) => void; onFold?: () => void }) {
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
      {onFold && <button className="btn small as-components-fold" onClick={onFold} title="Fold the components away while the workflow is open (its palette lists them)" data-testid="as-components-fold">‹ Fold</button>}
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
      <ProjectPanel store={store} project={project} onImported={onImported} />
    </div>
  );
}

/** The store and project choice inside the view, for when the sidebar's list is hidden. */
function StudioPicker({ nav, onNav }: { nav: StudioNav; onNav: (n: StudioNav) => void }) {
  const [stores, setStores] = useState<{ default: string; stores: StoreStatus[] } | null>(null);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const store = nav.store ?? stores?.default ?? null;
  const ready = !!stores?.stores.find((s) => s.name === store)?.ready;
  useEffect(() => { sget<{ default: string; stores: StoreStatus[] }>("/stores").then(setStores).catch(() => setStores(null)); }, []);
  useEffect(() => {
    setProjects(null);
    if (!store || !ready) return;
    let live = true;
    sget<{ projects: Project[] }>(`${storePath(store)}/projects`).then((r) => { if (live) setProjects(r.projects); }).catch(() => undefined);
    return () => { live = false; };
  }, [store, ready]);
  return (
    <span className="ncv-seg" role="group" aria-label="Store and project" data-testid="as-picker">
      <select value={store ?? ""} onChange={(e) => onNav({ store: e.target.value, project: null, item: null })} aria-label="Store" data-testid="as-picker-store">
        {(stores?.stores ?? []).map((s) => <option key={s.name} value={s.name}>{s.name}{s.ready ? "" : " — not initialized"}</option>)}
      </select>
      <select value={nav.project ?? ""} disabled={!projects} onChange={(e) => onNav({ store, project: e.target.value || null, item: null })} aria-label="Project" data-testid="as-picker-project">
        <option value="">{projects ? "project…" : "—"}</option>
        {(projects ?? []).map((p) => <option key={p.project} value={p.project}>{p.name}</option>)}
      </select>
    </span>
  );
}
