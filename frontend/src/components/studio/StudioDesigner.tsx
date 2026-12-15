/* The Agent Studio Designer (handoff Designer.md §1): one workspace per workflow. The top bar is the design bar
   (project, root, draft generation, unsaved state, New, Open, Undo, Redo, Save draft, Validate, Freeze, Run, Debug)
   or, with a run selected, the run bar (run id, pinned revision, state, check verdict, Into, Over, Out, Continue,
   Stop, Follow live). The canvas's palette is the one searchable list of stencils and the project's reusable
   definitions (kind, revision, permitted usage); with a run selected the left column lists its invocations. The centre is the shared native canvas — mounted once and kept: a selected run is replayed on the same graph — with
   its inspector on the right, and the bottom dock (resizable) holds the diagnostics, the runs, the debugger panes of
   a selected run (StudioDebugPanes) and the editor of a definition opened from the left, so the canvas, its selection and its viewport stay where they were. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { readPersistentState, writePersistentState } from "../../persist";
import { type BoundSite, type CanvasApi, CanvasApiContext } from "../canvasApi";
import type { NRegistry, RunRow } from "../DataEditor";
import { EditorBar, NativeCanvas, nodeAt, type DraftInfo, type PaletteDef, type Pointer, type Source, useCanvasEditor } from "../NativeCanvas";
import {
  asDef, type DefView, type Draft, type Item, requestId, revisionLayout, type RunRowS, type RunView, sget, spost, storePath, studioCanvasApi, type Verdict,
} from "../agentStudioApi";
import StudioDebugPanes from "./StudioDebugPanes";
import ComponentEditor from "./StudioEditors";
import { cap, errText, type Msg, short, Status } from "./common";
import { ComposeSite } from "./StudioComposition";
import { RunsPanel, TERMINAL } from "./StudioRuns";
import { StudioLibrary } from "./StudioCatalog";
import StudioData, { useStudioValues } from "./StudioData";
import { StudioInteractionPanel } from "../StudioInteractionPanel";

export interface DesignerProps { store: string; project: string; projectName: string; item: Item; items: Item[]; onChanged: () => void; onOpen: (definition: string) => void; shown?: boolean }
type DockTab = "diagnostics" | "runs" | "messages" | "component" | "debugger" | "library";
/** What the author was looking at, per workflow, while the Designer was closed (a return, or a reload, restores it). */
type Kept = { sel: string | null; dock: DockTab; height: number; open: boolean; focus: string | null };
const memo = new Map<string, Kept>();
/** The step modes the server's debugger accepts on `/commands` (`{command: "step", mode}`); none: Into / Over / Out
    are shown disabled. */
let stepModes: Promise<string[]> | null = null;
const loadStepModes = () => (stepModes ??= sget<{ debugger?: { stepModes?: string[] } }>("/health").then((h) => h.debugger?.stepModes ?? []).catch(() => []));

export default function StudioDesigner(p: DesignerProps) {
  // the canvas editor (useCanvasEditor) reads its source from the context: it is provided above the editor
  // Open bound Skill opens the Skill revision the placed Agent pins in this workspace's dock (not the engine's view)
  const skill = useRef<CanvasApi["openSkill"]>(undefined);
  const capi = useMemo(() => ({ ...studioCanvasApi(p.store, p.project), openSkill: (r: BoundSite) => skill.current?.(r) }), [p.store, p.project]);
  return <CanvasApiContext.Provider value={capi}><Designer {...p} capi={capi} skill={skill} /></CanvasApiContext.Provider>;
}

function Designer({ store, project, projectName, item, items, onChanged, onOpen, shown = true, capi, skill }: DesignerProps & { capi: CanvasApi; skill: React.MutableRefObject<CanvasApi["openSkill"]> }) {
  const key = `${store}|${item.definition}`;
  const kept = memo.get(key) ?? readPersistentState<Kept | null>(`studio.designer.${key}`, null) ?? undefined;
  const [st, setSt] = useState<{ src: Source; view: DefView; reg: NRegistry } | null>(null);
  const [view, setView] = useState<DefView | null>(null);
  const [sel, setSel] = useState<string | null>(kept?.sel ?? null);
  const [msg, setMsg] = useState<Msg>(null);
  const [runs, setRuns] = useState<RunRowS[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const [runMode, setRunMode] = useState<"normal" | "debug">("normal");
  const [replay, setReplay] = useState(false);
  const [runView, setRunView] = useState<RunView | null>(null);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [follow, setFollow] = useState(true);
  const [dock, setDock] = useState<DockTab>(kept?.dock ?? "diagnostics");
  const [dockOpen, setDockOpen] = useState(kept?.open ?? true);
  const [height, setHeight] = useState(kept?.height ?? 300);
  const [opened, setOpenedDef] = useState<string | null>(null);
  const [pinnedRev, setPinnedRev] = useState<{ number: number; note: string } | null>(null);
  const setOpened = (d: string | null) => { setOpenedDef(d); setPinnedRev(null); };
  const [naming, setNaming] = useState<string | null>(null);
  const [modes, setModes] = useState<string[]>([]);
  const focus = useRef<string | null>(kept?.focus ?? null);
  const root = useRef<HTMLDivElement | null>(null);
  const stamp = useRef(0);
  const base = storePath(store);
  useEffect(() => { void loadStepModes().then(setModes); }, []);
  const loadRuns = useCallback(async () => {
    setRuns((await sget<{ runs: RunRowS[] }>(`${base}/projects/${cap(project)}/runs`)).runs);
  }, [base, project]);
  const load = useCallback(async (revision?: number) => {
    try {
      const [v, reg] = await Promise.all([sget<DefView>(`${base}/definitions/${cap(item.definition)}${revision ? `?revision=${revision}` : ""}`), capi.registry("studio@1")]);
      const d = v.draft;
      const draft: DraftInfo | null = d ? { definition: asDef(v, d.body), layout: d.layout, baseRevision: v.revisions.find((r) => r.revision === d.baseRevision)?.number ?? null, token: `${d.draft}:${d.generation}` } : null;
      const head = Math.max(0, ...v.revisions.map((r) => r.number));
      setSt({ view: v, reg: { ...reg, source: capi.key }, src: { stamp: ++stamp.current, id: item.definition, saved: v.body ? asDef(v, v.body, v.number) : null, layout: revisionLayout(store, v.revision, v.layout), draft, head } });
      setView(v);
      await loadRuns();
    } catch (e) { setMsg({ text: `The workflow could not be loaded — ${errText(e)}`, error: true }); }
  }, [base, capi, item.definition, loadRuns]);
  useEffect(() => { void load(); }, [load]);
  // a save keeps the working copy: only the draft's generation shown in the bar is read again
  const refreshView = useCallback(() => { sget<DefView>(`${base}/definitions/${cap(item.definition)}`).then(setView).catch(() => undefined); }, [base, item.definition]);
  const changed = useCallback(() => { refreshView(); onChanged(); }, [refreshView, onChanged]);
  const vals = useStudioValues(store, project, item.definition);
  const ed = useCanvasEditor(st?.src ?? null, { select: setSel, onMsg: setMsg, reload: (r) => void load(r), onChanged: changed, onDeleted: onChanged });
  // what the author looks at is kept for the return (the viewport is the layout's own)
  useEffect(() => {
    const m = { sel, dock, height, open: dockOpen, focus: focus.current };
    memo.set(key, m);
    writePersistentState(`studio.designer.${key}`, { ...m, dock: m.dock === "component" || m.dock === "debugger" ? "diagnostics" : m.dock });
  }, [key, sel, dock, height, dockOpen]);
  const ready = !!st && !!ed;
  // the focus comes back when the Designer is shown again (it stays mounted while another component is edited)
  useEffect(() => {
    if (!ready || !shown) return;
    const el = root.current;
    const f = focus.current ?? (sel ? `[data-testid="dat-op"][data-node="${CSS.escape(sel)}"]` : null);
    if (el && f) (el.querySelector(f) as HTMLElement | null)?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, shown]);
  useEffect(() => {
    if (!ready) return;
    const el = root.current;
    const onFocus = (e: FocusEvent) => {
      const t = e.target as HTMLElement;
      const id = t.getAttribute?.("data-testid");
      if (!id) return;
      const attrs = ["data-node", "data-data", "data-port", "data-stencil"].map((a) => (t.getAttribute(a) ? `[${a}="${CSS.escape(t.getAttribute(a)!)}"]` : "")).join("");
      focus.current = `[data-testid="${CSS.escape(id)}"]${attrs}`;
      const m = memo.get(key);
      if (m) m.focus = focus.current;
    };
    el?.addEventListener("focusin", onFocus);
    return () => el?.removeEventListener("focusin", onFocus);
  }, [ready, key]);
  // Follow live: each state the run's event log reports (status, held gate, waits) reads the run list and the canvas's
  // replay again, and the canvas points at the held node; unfollowed, the canvas keeps what it shows
  const live = useRef<{ run: string; token: string; pointer: Pointer | null } | null>(null);
  if (follow && runView && runView.run === run) {
    const g = runView.gate && runView.gate.run === runView.run ? runView.gate : null;
    live.current = { run: runView.run, token: `${runView.run}|${runView.status}|${runView.gate?.gate ?? ""}|${(runView.waits ?? []).map((w) => w.wait).join(",")}|${runView.node ?? ""}|${runView.round ?? ""}`,
      pointer: g ? { node: g.site, phase: g.phase, round: g.round, label: `held ${g.phase}` } : null };
  }
  const followed = live.current && live.current.run === run ? live.current : null;
  useEffect(() => { if (followed) void loadRuns(); }, [followed?.token, loadRuns]);
  useEffect(() => {
    if (!run || !runView || runView.run !== run) { setVerdicts([]); return; }
    sget<{ verdicts: Verdict[] }>(`${base}/runs/${cap(run)}/verdicts`).then((r) => setVerdicts(r.verdicts)).catch(() => undefined);
  }, [base, run, runView?.status, runView?.gate?.gate]);
  if (!st || !ed) return <div className="muted" data-testid="as-loading">{msg?.text ?? "Loading…"}</div>;
  const mine = new Map(st.view.revisions.map((r) => [r.revision, r.number]));
  const rows: RunRow[] = runs.filter((r) => mine.has(r.revision)).map((r) => ({ id: r.run, revision: mine.get(r.revision)!, status: r.status, fixture: null, synthetic: false, created: "", errorCode: null }));
  const viewer = Object.keys(st.reg.principals ?? {})[0] ?? "";
  const generation = view?.draft?.generation ?? null;
  const unsaved = ed.dirty || (ed.edited && !ed.draft);
  const genText = ed.draft && generation != null ? `draft generation ${generation}` : ed.draft ? "draft (not stored yet)" : "no draft";
  const running = replay && !!run;
  const rv = runView && runView.run === run ? runView : null;
  const errors = ed.diag.errors, warnings = ed.diag.warnings;
  const openDock = (t: DockTab) => { setDock(t); setDockOpen(true); };
  // the store resolves the exact Skill revision the Agent revision of the frozen site pins (nothing newer)
  skill.current = (r: BoundSite) => void (async () => {
    const owner = r.workflow === item.definition ? st?.view.revisions.find((x) => x.number === r.revision)?.revision : undefined;
    if (!owner) throw new Error(`revision ${r.revision} of this workflow is not loaded`);
    const site = r.nodePath.join("/");
    const b = await sget<{ skill: string; digest: string }>(`${base}/revisions/${cap(owner)}/skill?path=${cap(site)}`);
    const s = items.find((i) => i.revisions.some((x) => x.revision === b.skill));
    const n = s?.revisions.find((x) => x.revision === b.skill)?.number;
    if (!s || n == null) throw new Error("the bound Skill is not visible in this project");
    setOpenedDef(s.definition);
    setPinnedRev({ number: n, note: `${s.name} r${n}: the Skill the Agent at ${site} pins in revision ${r.revision} (package ${b.digest.slice(0, 12)})` });
    openDock("component");
  })().catch((e) => setMsg({ text: `Open bound Skill — ${errText(e)}`, error: true }));
  const pickRun = (r: string | null) => { setRun(r); setReplay(!!r); void loadRuns(); };
  const act = async (f: () => Promise<string | null>) => {
    setMsg(null);
    try { const t = await f(); if (t) setMsg({ text: t }); } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const create = (name: string) => act(async () => {
    const d = await spost<Draft>(`${base}/drafts`, { project, kind: "workflow", name, requestId: requestId("new") });
    setNaming(null); onChanged(); onOpen(d.definition);
    return null;
  });
  const command = (command: string, mode?: string) => act(async () => {
    if (!rv) return null;
    if (command === "stop" && !rv.gate) { await spost(`${base}/runs/${cap(rv.run)}/cancel`, { requestId: requestId("cancel") }); return "stopped"; }
    if (!rv.gate) return null;
    await spost(`${base}/runs/${cap(rv.run)}/commands`, { command, gate: rv.gate.gate, ...(mode ? { mode } : {}) });
    return mode ? `step ${mode}` : command;
  });
  const failed = verdicts.filter((v) => v.verdict !== "pass").length;
  const verdict = !verdicts.length ? "no checks" : failed ? `${failed} of ${verdicts.length} checks failed` : `${verdicts.length} checks passed`;
  const resize = (dy: number) => setHeight((h) => Math.max(120, Math.min(window.innerHeight * 0.8, h + dy)));
  const drag = (e: React.PointerEvent) => {
    e.preventDefault();
    let y = e.clientY;
    const move = (m: PointerEvent) => { resize(y - m.clientY); y = m.clientY; };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  // the palette lists the project's reusable definitions with the stencils: a frozen Agent or workflow is placed from its row
  const defs: PaletteDef[] = items.map((i) => {
    const last = i.revisions[i.revisions.length - 1];
    const here = i.definition === item.definition;
    const call = i.kind === "workflow" && !here ? st.reg.calls?.find((c) => c.id === i.definition) : undefined;
    const agent = i.kind === "agent" && last && st.reg.handlers.some((h) => h.name === `agent.${last.revision}`) ? `agent.${last.revision}` : undefined;
    const stencil = agent ?? (call ? `call:${call.id}@${call.revision}` : undefined);
    const usage = here ? "open here" : stencil ? (i.kind === "agent" ? "a node" : "a call node") : (i.kind === "agent" || i.kind === "workflow") ? (last ? "open" : "freeze to place") : USAGE[i.kind] ?? "open";
    return { key: i.definition, name: i.name, kind: i.kind, revision: last ? `r${last.number}` : "draft", usage, stencil, active: here || opened === i.definition,
      hint: i.kind === "workflow" ? "open this workflow" : "edit in the dock", open: () => { if (i.kind === "workflow") { if (!here) onOpen(i.definition); } else { setOpened(i.definition); openDock("component"); } } };
  });
  const flows = items.filter((i) => i.kind === "workflow");
  const openItem = opened ? items.find((i) => i.definition === opened) ?? null : null;
  // composition (StudioComposition.tsx): a converted child opens in the dock with its entry Agent selected
  const compose = (path: string | null) => <ComposeSite store={store} project={project} ed={ed} view={st.view} path={path} ro={!!ed.readOnly || running} catalog={items}
    onConverted={(r) => { memo.set(`${store}|${r.child.definition}`, { sel: r.firstNode, dock: "diagnostics", height: 300, open: false, focus: null }); setMsg({ text: `${r.child.name} r${r.child.number} created: ${r.site} calls it (Undo restores the Agent)` }); setOpened(r.child.definition); openDock("component"); setHeight((h) => Math.max(h, 560)); changed(); }}
    onRevision={(_r, text) => { setMsg({ text }); void load(); onChanged(); }} onExtracted={(r) => { setMsg({ text: `extracted as ${r.callNode}` }); void load(); onChanged(); }} />;
  return (
    <div ref={root} className="wf-view as-workflow as-designer" data-testid="as-workflow" data-definition={item.definition} data-saved={ed.saved?.revision ?? ""} data-draft={ed.draft ? "true" : "false"}
      data-selection={running ? "run" : "design"} data-unsaved={unsaved ? "true" : "false"}>
      {!running ? (
        <div className="agentsys-head as-topbar as-d-bar" role="toolbar" aria-label="Design" data-testid="as-design-bar">
          {/* groups that wrap whole (never one orphaned button); the status texts truncate, their full text in the title */}
          <span className="as-d-group as-d-ident" title={`${projectName} · ${item.name}`}>
            <span className="small muted" data-testid="as-d-project">{projectName}</span>
            <span className="agentsys-name" data-testid="as-title">{item.name}</span>
          </span>
          <span className="as-d-group as-d-state" title={`revision ${ed.saved ? ed.saved.revision : "none (draft)"} · ${genText} · ${unsaved ? "unsaved changes" : "saved"}`}>
            <label className="small muted">revision{" "}
              <select value={ed.saved?.revision ?? ""} disabled={!ed.saved} onChange={(e) => void load(Number(e.target.value))} data-testid="as-revision">
                {!ed.saved && <option value="">none (draft)</option>}
                {st.view.revisions.map((r) => <option key={r.revision} value={r.number}>{r.number}</option>)}
              </select>
            </label>
            <span className="small" data-testid="as-d-generation" data-generation={generation ?? ""}>{genText}</span>
            <span className={`small ${unsaved ? "error-text" : "muted"}`} data-testid="as-d-unsaved">{unsaved ? "unsaved changes" : "saved"}</span>
          </span>
          <span className="as-d-group ncv-seg" role="group" aria-label="Workflows">
            {naming == null
              ? <button className="btn small" onClick={() => setNaming("")} data-testid="as-d-new">New</button>
              : <form className="as-row" onSubmit={(e) => { e.preventDefault(); if (naming.trim()) void create(naming.trim()); }}>
                <input autoFocus value={naming} onChange={(e) => setNaming(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setNaming(null); }} placeholder="workflow name" aria-label="New workflow name" data-testid="as-d-new-name" size={12} />
                <button className="btn small" disabled={!naming.trim()} data-testid="as-d-new-go">Create</button>
              </form>}
            <select value="" onChange={(e) => e.target.value && onOpen(e.target.value)} aria-label="Open a workflow" data-testid="as-d-open">
              <option value="">Open…</option>
              {flows.filter((f) => f.definition !== item.definition).map((f) => <option key={f.definition} value={f.definition}>{f.name}</option>)}
            </select>
          </span>
          <span className="as-d-group" role="group" aria-label="Edit, freeze and run" data-testid="as-d-actions">
            <button className="btn small" disabled={!ed.canUndo || !!ed.readOnly} onClick={() => ed.undo()} data-testid="as-d-undo" aria-keyshortcuts="Control+Z">Undo</button>
            <button className="btn small" disabled={!ed.canRedo || !!ed.readOnly} onClick={() => ed.redo()} data-testid="as-d-redo" aria-keyshortcuts="Control+Y">Redo</button>
            <button className="btn small" disabled={ed.busy || !!ed.readOnly || (!ed.edited && !ed.dirty)} onClick={() => void ed.saveDraft()} data-testid="as-d-save">Save draft</button>
            <button className="btn small" onClick={() => { openDock("diagnostics"); setMsg({ text: ed.diag.state !== "ready" ? "checking…" : errors.length ? `${errors.length} diagnostics` : "valid" }); }} data-testid="as-d-validate">Validate</button>
            <button className="btn small primary" disabled={ed.busy || !!ed.readOnly || ed.diag.state !== "ready" || errors.length > 0 || (!ed.edited && !ed.draft)} onClick={() => void ed.publish()} data-testid="as-d-freeze">Freeze</button>
            <button className="btn small" disabled={!st.view.revisions.length} onClick={() => { setRunMode("normal"); openDock("runs"); }} data-testid="as-d-run" title={st.view.revisions.length ? "Launch a run on a frozen revision" : "Freeze the workflow first"}>Run</button>
            <button className="btn small" disabled={!st.view.revisions.length} onClick={() => { setRunMode("debug"); openDock("runs"); }} data-testid="as-d-debug">Debug</button>
            {run && <button className="btn small" onClick={() => setReplay(true)} data-testid="as-d-to-run">Run {short(run)}</button>}
          </span>
          <span className="as-d-status" title={msg?.text ?? ""}><Status msg={msg} /></span>
        </div>
      ) : (
        <div className="agentsys-head as-topbar" role="toolbar" aria-label="Run" data-testid="as-run-bar" data-run={run ?? ""} data-status={rv?.status ?? ""}>
          <button className="btn small" onClick={() => setReplay(false)} data-testid="as-r-design">◂ Design</button>
          <span className="agentsys-name" data-testid="as-title">{item.name}</span>
          <span className="small">run <code data-testid="as-r-id">{short(run!)}</code></span>
          <span className="small" data-testid="as-r-revision">revision {rows.find((r) => r.id === run)?.revision ?? "?"} (pinned)</span>
          <span className="small" data-testid="as-r-state">{rv ? `${rv.status}${rv.gate ? ` · held at ${rv.gate.site}` : ""}` : "…"}</span>
          <span className="small" data-testid="as-r-verdict" data-failed={failed}>{verdict}</span>
          {(["into", "over", "out"] as const).map((m) => (
            <button key={m} className="btn small" disabled={!rv?.gate || !modes.includes(m) || rv.gate.modes?.[m] === false} onClick={() => void command("step", m)} data-testid={`as-r-${m}`}
              title={!modes.includes(m) ? "This server's debugger has no step modes yet (Step on the gate holds again before the next activation)" : rv?.gate?.modes?.[m] === false ? `Step ${m} is not available here (${rv.gate.outRefused ?? "no caller"})` : `Step ${m}`}>{m === "into" ? "Into" : m === "over" ? "Over" : "Out"}</button>
          ))}
          <button className="btn small" disabled={!rv?.gate} onClick={() => void command("continue")} data-testid="as-r-continue">Continue</button>
          <button className="btn small" disabled={!rv || TERMINAL.has(rv.status)} onClick={() => void command("stop")} data-testid="as-r-stop">Stop</button>
          <label className="small as-input"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} data-testid="as-r-follow" />Follow live</label>
          <Status msg={msg} />
        </div>
      )}
      <EditorBar ed={ed} />
      <div className="as-d-body">
        {running && (
          <aside className="as-d-left" aria-label="Invocations" data-testid="as-d-left">
            <ul className="as-list small" data-testid="as-d-invocations">
              {(rv?.invocations ?? []).map((v) => (
                <li key={v.run} data-testid="as-d-invocation" data-status={v.status} style={{ paddingLeft: v.depth * 10 }}>
                  <code>{v.callPath ?? "root"}</code>{v.round ? ` R${v.round}` : ""} · {v.status}{v.node ? ` at ${v.node}` : ""}
                </li>
              ))}
              {!rv?.invocations?.length && <li className="muted">{rv ? "the root invocation only" : "…"}</li>}
            </ul>
          </aside>
        )}
        <div className="as-d-canvas" data-testid="as-d-canvas">
          <NativeCanvas ed={ed} reg={st.reg} sel={sel} onSel={setSel} viewer={viewer} fixtures={vals.fixtures} runs={rows} run={run} setRun={(r) => setRun(r)}
            replay={running} onReplay={(on) => setReplay(on)} followed={followed?.token} pointer={followed?.pointer} defs={defs}
            onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }}
            dataEditor={(key) => <StudioData key={`${key}|${ed.stamp}`} store={store} project={project} ed={ed} reg={st.reg} dkey={key} items={items} values={vals.values} reloadValues={vals.reload}
              onSelect={(n) => { setSel(n); setReplay(false); }} ro={!!ed.readOnly || running} onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }} />}
            opDetails={(path) => {
              const h = nodeAt(ed.def, path)?.handler;
              if (typeof h !== "string" || !h.startsWith("agent.")) return compose(path);
              const pin = (to: string) => { const def = structuredClone(ed.def); nodeAt(def, path)!.handler = to; ed.commit(def); };
              return <><BoundAgent key={`${path}|${h}`} store={store} items={items} handler={h} ro={!!ed.readOnly || running}
                onOpen={(d) => { setOpened(d); openDock("component"); }} onPin={pin} />{compose(path)}</>;
            }}
            overview={<div className="agentsys-form"><h4>{item.name}{ed.saved ? ` · revision ${ed.saved.revision}` : " · not frozen yet"}</h4>
              <div className="small muted">Place stencils from the palette, wire data to ports and outcomes to nodes, then Freeze: the store freezes an immutable revision with its exact pins. Run and Debug open the runs in the dock below; a selected run is shown on this same canvas.</div>{compose(null)}</div>} />
        </div>
      </div>
      <div className="as-dock" data-testid="as-dock" data-open={dockOpen ? "true" : "false"} data-tab={dock} data-height={Math.round(height)} style={dockOpen ? { height } : undefined}>
        <div className="as-dock-resize" role="separator" aria-orientation="horizontal" aria-label="Resize the dock" aria-valuenow={Math.round(height)} tabIndex={0} data-testid="as-dock-resize"
          onPointerDown={drag} onKeyDown={(e) => { if (e.key === "ArrowUp") { e.preventDefault(); resize(40); } else if (e.key === "ArrowDown") { e.preventDefault(); resize(-40); } }} />
        <div className="agentsys-tabs as-dock-tabs" role="tablist" aria-label="Dock">
          <button role="tab" aria-selected={dock === "diagnostics"} className={dock === "diagnostics" ? "active" : ""} onClick={() => openDock("diagnostics")} data-testid="as-tab-diagnostics">Diagnostics ({errors.length})</button>
          <button role="tab" aria-selected={dock === "runs"} className={dock === "runs" ? "active" : ""} onClick={() => openDock("runs")} data-testid="as-tab-runs">Runs</button>
          <button role="tab" aria-selected={dock === "messages"} className={dock === "messages" ? "active" : ""} onClick={() => openDock("messages")} data-testid="as-tab-messages" title="Send a message to a frozen revision of this workflow (Run Time)">Messages</button>
          {running && <button role="tab" aria-selected={dock === "debugger"} className={dock === "debugger" ? "active" : ""} onClick={() => openDock("debugger")} data-testid="as-tab-debugger">Debugger</button>}
          <button role="tab" aria-selected={dock === "library"} className={dock === "library" ? "active" : ""} onClick={() => openDock("library")} data-testid="as-tab-library">Library</button>
          {openItem && <button role="tab" aria-selected={dock === "component"} className={dock === "component" ? "active" : ""} onClick={() => openDock("component")} data-testid="as-tab-component">{openItem.name}</button>}
          <button className="btn small" onClick={() => setDockOpen(!dockOpen)} aria-expanded={dockOpen} data-testid="as-dock-toggle">{dockOpen ? "▾ Hide" : "▴ Show"}</button>
        </div>
        {dockOpen && <div className="as-dock-body">
          {dock === "diagnostics" && (
            <div data-testid="as-d-diagnostics" data-state={ed.diag.state} data-count={errors.length}>
              {ed.diag.state === "pending" ? <div className="small muted">checking…</div> : ed.diag.error ? <div className="small error-text">{ed.diag.error}</div>
                : !errors.length && !warnings.length ? <div className="small muted">none: the graph is valid</div> : (
                  <ul className="as-diags">{[...errors.map((d) => ({ d, e: true })), ...warnings.map((d) => ({ d, e: false }))].map(({ d, e }, i) => (
                    <li key={i} className={e ? "error-text" : "muted"} data-testid="as-d-diagnostic" data-node={d.node ?? ""} data-port={d.port ?? ""}>
                      {d.node ? <button className="link-btn" onClick={() => { setSel(d.node!); setReplay(false); }} data-testid="as-d-diagnostic-go">{d.node}{d.port ? `.${d.port}` : ""}</button> : <code>{d.path || "·"}</code>}{" "}
                      {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}
                    </li>
                  ))}</ul>
                )}
            </div>
          )}
          {/* the runs stay mounted while another tab shows: a followed run keeps its event log */}
          <div hidden={dock !== "runs"}>
            <RunsPanel store={store} project={project} view={st.view} runs={rows} run={run} setRun={(r) => { pickRun(r); vals.reload(); }} mode={runMode} onView={setRunView} follow={follow} values={vals.values} />
          </div>
          {dock === "debugger" && running && <StudioDebugPanes store={store} run={run!} stamp={`${rv?.status ?? ""}|${rv?.gate?.gate ?? ""}|${(rv?.waits ?? []).length}`} done={!!rv && TERMINAL.has(rv.status)} />}
          <div hidden={dock !== "messages"}>
            <StudioInteractionPanel store={store} project={project} scope={item.definition} revisions={[...st.view.revisions].sort((a, b) => b.number - a.number).map((r) => ({ revision: r.revision, label: `r${r.number}` }))} onOpenRun={(r, _op, _cursor, node) => { pickRun(r); if (node) setSel(node); openDock("runs"); }} />
          </div>
          {dock === "library" && <StudioLibrary store={store} project={project} onChanged={onChanged} onOpen={(d, k) => { if (k === "workflow") { if (d !== item.definition) onOpen(d); } else { setOpened(d); openDock("component"); } }} />}
          {dock === "component" && openItem && (openItem.kind === "workflow"
            ? <StudioDesigner key={`${store}|${openItem.definition}`} store={store} project={project} projectName={projectName} item={openItem} items={items} onChanged={onChanged} onOpen={onOpen} />
            : <ComponentEditor key={`${store}|${openItem.definition}|${pinnedRev?.number ?? ""}`} store={store} project={project} item={openItem} items={items} onChanged={onChanged}
              revision={pinnedRev?.number} note={pinnedRev?.note} />)}
        </div>}
      </div>
    </div>
  );
}

/** What a definition of each kind may be used for in a workflow (an Agent or a workflow is placed as a node). */
const USAGE: Record<string, string> = { skill: "bound by an Agent", model: "bound by an Agent", role: "bound by an Agent", policy: "bound by an Agent", tool: "granted to an Agent", type: "port and data type" };
const SITES = ["skill", "model", "role", "policy"] as const;
/** The inspector of a placed Agent: the definition apart from the site — the pinned Agent revision, the exact
    versions it resolves (Skill, Model, Role, Policy, Tools) and its named ports — with Open bound component (its
    form in the dock, where a new Skill, Model or Role is bound) and the pin of a newer revision at this site. */
function BoundAgent({ store, items, handler, ro, onOpen, onPin }: { store: string; items: Item[]; handler: string; ro: boolean; onOpen: (definition: string) => void; onPin: (handler: string) => void }) {
  const rev = handler.slice("agent.".length);
  const [body, setBody] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    sget<{ body: Record<string, unknown> }>(`${storePath(store)}/revisions/${cap(rev)}`).then((r) => { if (live) setBody(r.body); }).catch((e) => live && setErr(errText(e)));
    return () => { live = false; };
  }, [store, rev]);
  const owner = items.find((i) => i.revisions.some((r) => r.revision === rev));
  const number = owner?.revisions.find((r) => r.revision === rev)?.number;
  const newest = owner?.revisions[owner.revisions.length - 1];
  const label = (r: unknown) => {
    if (typeof r !== "string" || !r) return "—";
    const i = items.find((x) => x.revisions.some((y) => y.revision === r));
    return i ? `${i.name} · r${i.revisions.find((y) => y.revision === r)!.number}` : short(r);
  };
  const iface = (body?.interface ?? {}) as { inputs?: Record<string, string>; outputs?: Record<string, string>; outcomes?: Record<string, string[]> };
  const ports = (side: "inputs" | "outputs") => Object.entries(iface[side] ?? {}).map(([k, t]) => `${k}: ${t}`).join(", ") || "—";
  return (
    <div className="agentsys-form" data-testid="as-d-bound" data-revision={rev} data-definition={owner?.definition ?? ""}>
      <h4>Agent {owner ? `${owner.name} · r${number}` : short(rev)} <span className="muted small">the reusable definition; this node is one site of it</span></h4>
      {err ? <div className="small error-text">{err}</div> : !body ? <div className="small muted">…</div> : (
        <table className="small as-table"><tbody>
          {SITES.map((s) => <tr key={s} data-testid="as-d-bound-pin" data-site={s} data-revision={typeof body[s] === "string" ? (body[s] as string) : ""}><th>{s}</th><td>{label(body[s])}</td></tr>)}
          <tr data-testid="as-d-bound-pin" data-site="tools"><th>tools</th><td>{(Array.isArray(body.tools) ? body.tools : []).map(label).join(", ") || "none"}</td></tr>
          <tr><th>inputs</th><td data-testid="as-d-bound-inputs">{ports("inputs")}</td></tr>
          <tr><th>outputs</th><td data-testid="as-d-bound-outputs">{ports("outputs")}</td></tr>
          <tr><th>outcomes</th><td data-testid="as-d-bound-outcomes">{Object.keys(iface.outcomes ?? {}).join(", ") || "—"}</td></tr>
        </tbody></table>
      )}
      <div className="as-row">
        {owner && <button type="button" className="btn small" onClick={() => onOpen(owner.definition)} data-testid="as-d-bound-open" title="Edit this Agent's form in the dock: bind a new Skill, Model, Role or Policy and freeze the next revision">Open bound component</button>}
        {newest && newest.revision !== rev && <button type="button" className="btn small primary" disabled={ro} onClick={() => onPin(`agent.${newest.revision}`)} data-testid="as-d-bound-repin"
          title="Pin this site to the Agent's newest revision (a change of the draft: freeze to keep it)">Pin r{newest.number} here</button>}
      </div>
    </div>
  );
}
