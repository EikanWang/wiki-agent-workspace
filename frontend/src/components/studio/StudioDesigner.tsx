/* The Agent Studio Designer (handoff Designer.md §1): one workspace per workflow. The top bar is the design bar
   (project, root, draft generation, unsaved state, New, Open, Undo, Redo, Save draft, Validate, Freeze, Run, Debug)
   or, with a run selected, the run bar (run id, pinned revision, state, check verdict, Into, Over, Out, Continue,
   Stop, Follow live). The canvas's palette is the one searchable list of stencils and the project's reusable
   definitions (kind, revision, permitted usage); with a run selected the left column lists its invocations. The centre is the shared native canvas — mounted once and kept: a selected run is replayed on the same graph — with
   the side panel on its right: tabs for its inspector, the diagnostics, the runs, the interaction, the Discussion, the
   debugger panes of a selected run (StudioDebugPanes) and the editor of a definition opened from the left, so the
   canvas, its selection and its viewport stay where they were. Edit child and Open child open a child workflow in a
   tab of the root Designer (TabSpec): each tab is a Designer kept mounted until it is closed, drawn in one frame (the
   tab strip and the caller bar at the top of the canvas column; one side panel state, see Shell). */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { readPersistentState, writePersistentState } from "../../persist";
import { type BoundSite, type CanvasApi, CanvasApiContext } from "../canvasApi";
import { createPortal } from "react-dom";
import type { NRegistry, Problem, RunRow } from "../DataEditor";
import { refOf } from "../Composition";
import { agentPins, EditorBar, NativeCanvas, nodeAt, repinAgent, repinCall, whereOf, type WDef, type DraftInfo, type PaletteDef, type Pointer, type Source, savesSettled, useCanvasEditor } from "../NativeCanvas";
import {
  asBody, asDef, type DefView, type Draft, type Item, requestId, revisionLayout, type RunRowS, type RunView, sget, spost, storePath, studioCanvasApi, type Verdict,
} from "../agentStudioApi";
import MoreMenu from "../MoreMenu";
import { Splitter, usePane } from "../Split";
import StudioDebugPanes from "./StudioDebugPanes";
import ComponentEditor from "./StudioEditors";
import { canvasNames, cap, errText, type Msg, revLabel, runName, short, Status, TechDetails, type TechRow } from "./common";
import { ComposeSite } from "./StudioComposition";
import { RunsPanel, TERMINAL } from "./StudioRuns";
import LaunchDialog, { type LaunchMode } from "./StudioLaunch";
import { MachineChip } from "./StudioMachine";
import StudioData, { useStudioValues } from "./StudioData";
import { StudioInteractionPanel } from "../StudioInteractionPanel";
import ValidatePanel from "../validate/ValidatePanel";
import AgentInspector, { type Applied } from "./StudioAgentInspector";
import StudioDiscussion, { canonicalJson, type DiscussionApplied } from "./StudioDiscussion";
import { chooseAction, confirmAction } from "../Confirm";

export interface DesignerProps { store: string; project: string; projectName: string; item: Item; items: Item[]; onChanged: () => void; onOpen: (definition: string) => void; shown?: boolean;
  /** a run to show (`at` tells two requests for the same run apart) */
  linkedRun?: { run: string; at: number };
  designRequest?: { definition: string };
  /** The root Designer's guard of what is opened from outside it (the project catalog, the component list, a run of
      a task force or a link). `onOpen` itself replaces the Designer without asking. */
  guard?: React.MutableRefObject<DesignerGuard | undefined>;
  /** Set when this Designer is a child tab of a root Designer (Edit child, Open child): the caller bar on its canvas. */
  tab?: TabProps }
export type OpenChoice = "shown" | "replace" | "cancel";
export interface DesignerGuard {
  /** Shows the tab of `definition` when one edits it ("shown"; `run`: that tab shows the run), or, after a
      confirmation when this Designer or a child tab has unsaved changes, lets the host replace it ("replace";
      "cancel" if declined, or once `live` says the request is stale). */
  open: (definition: string, o?: { run?: string; live?: () => boolean }) => Promise<OpenChoice>;
  /** Before the host closes this Designer and its tabs (another project): true when nothing unsaved is lost, or
      the user agreed to discard it. `what` says what closes it. */
  leave: (what: string) => Promise<boolean>;
}
/** A workflow above a child tab; `back` shows its tab again (every tab stays open). */
interface Crumb { definition: string; name: string; back: () => void }
/** What the caller bar of an edited child shows: the trail of callers, the call site, the revision the site pins
    (null: the call names no revision) and, when the child has a newer one, its explicit adoption at the site. */
interface Caller { trail: Crumb[]; site: string; pinned: number | null; newest: number | null; adopt: (() => void) | null; adoptHint: string; unsaved: boolean; msg: Msg;
  /** false: the call at `site` no longer calls this child (it was rebound or removed): no pin is shown or adopted */
  calls: boolean;
  /** the caller's workflow left the catalog: this tab is detached from any call (see TabSpec.detached) */
  detached: string | null }
/** The child workflow tabs of a root Designer, as in a file editor: each tab is a Designer kept mounted (its working
    copy, undo history, selection and viewport stay) until it is closed. `edit`: the child workflow itself (its draft
    or newest revision; one tab per workflow). `view`: the revision a call pins, read-only (one tab per revision).
    `parent` is the tab it was opened from ("root": the root Designer) and `site` the call there; `then`: the calls
    below it to open next (a path of the call hierarchy), once it is loaded. `detached`: the caller it was opened
    from left the catalog (its name); the tab stays under the nearest tab above it, but `site` named a call of the
    closed caller, so it is never looked up, focused or pinned in `parent` until the tab is opened again from a call. */
type TabMode = "edit" | "view";
interface TabSpec { id: string; definition: string; mode: TabMode; revision: number | null; parent: string; site: string; then: { sites: string[]; n: number } | null; detached?: string }
const ROOT = "root";
/** What each tab tells the root about itself: unsaved changes, and the caller bar of a tab opened from its call `site`
    (`sig` changes whenever any of that does, so the root draws the tabs and the caller bars again). */
interface Report { unsaved: boolean;
  /** edits of the working copy that are stored nowhere (closing or replacing the tab loses them: asked first) */
  loses: boolean; callerAt: (site: string, definition: string) => Omit<Caller, "trail" | "detached">; sig: string }
interface Hub {
  /** `quiet`: the tab opens (or moves) without being shown */
  open: (from: string, site: string, definition: string, mode: TabMode, revision: number | null, then?: string[], quiet?: boolean) => void;
  /** Show the tab `id`; `site`: the call there gets the focus (Back, a caller in the trail). */
  show: (id: string, site?: string) => void;
  report: (id: string, r: Report) => void;
  /** Open… of a workflow: its open tab (the root's own workflow, or the tab editing it), else it opens at the root. */
  openWorkflow: (definition: string) => void;
}
/** `shell`: the root's side panel state, `strip`: the root's tab strip (drawn at the top of the shown tab's canvas). */
interface TabProps { spec: TabSpec; hub: Hub; caller: Caller; sites: { site: string; definition: string }[]; back: { site: string; n: number } | null; shell: Shell; strip: React.ReactNode }
type DockTab = "inspector" | "diagnostics" | "runs" | "interact" | "discussion" | "validate" | "component" | "debugger";
/** The side panel of a root Designer as every one of its tabs shows it: which tab of the panel, shown or folded, and
    the focus mode. One shell: switching workflow tabs never moves, folds or resizes the palette or the side panel. */
interface Shell { dock: DockTab; open: boolean; max: boolean; setDock: (t: DockTab) => void; setOpen: (open: boolean) => void; setMax: (max: boolean) => void }
/** What the author was looking at, per workflow, while the Designer was closed (a return, or a reload, restores it).
    `side`: kept since the dock is the side panel (an older record's bottom-dock tab and state are not restored). */
type Kept = { sel: string | null; dock: DockTab; open: boolean; focus: string | null; side?: true };
/** `ids` with every tab opened from them, and from those, …: the tabs that close with them. */
function below(l: TabSpec[], into: Set<string>, ids: string[]) {
  ids.forEach((i) => into.add(i));
  for (let grew = true; grew;) {
    grew = false;
    for (const t of l) if (!into.has(t.id) && into.has(t.parent)) { into.add(t.id); grew = true; }
  }
  return into;
}
/** Tabs that keep their place when a node is clicked on the canvas (the selection is what they work with). */
const KEEP_TAB = new Set<DockTab>(["discussion", "validate", "interact", "debugger"]);
const memo = new Map<string, Kept>();
/** The step modes the server's debugger accepts on `/commands` (`{command: "step", mode}`); none: Into / Over / Out
    are shown disabled. */
let stepModes: Promise<string[]> | null = null;
const loadStepModes = () => (stepModes ??= sget<{ debugger?: { stepModes?: string[] } }>("/health").then((h) => h.debugger?.stepModes ?? []).catch(() => []));

/** Nothing designed yet: the graph is empty or only the starter's End that is not configured. */
const blankGraph = (def: WDef) => Object.values(def.nodes).every((n) => n.kind === "end" && n.handler == null);

// Only translate known empty fields of the starter graph. Validation and freeze still use the server result.
function explainStarter(def: WDef, problems: Problem[]) {
  const ends = Object.entries(def.nodes).filter(([, n]) => n.kind === "end");
  if (ends.length !== 1 || ends[0][1].handler != null) return problems;
  const node = ends[0][0];
  let explained = false;
  return problems.flatMap((p): Problem[] => {
    if ((p.path === `nodes.${node}.handler` && (p.code === "unknown_handler" || p.code === "missing_field")) ||
        (p.path === "returns" && p.code === "bad_returns" && def.returns?.length === 0)) {
      if (explained) return [];
      explained = true;
      return [{ ...p, node, message: "Configure End to choose what the workflow returns. Then connect its inputs.", repair: undefined }];
    }
    if (p.path === "data" && p.code === "bad_data" && !Object.keys(def.data).length)
      return [{ ...p, message: "Add an input or a node that produces data.", repair: undefined }];
    if (p.path === "entry" && p.code === "dangling_route" && def.entry === "")
      return [{ ...p, message: "Place a starting node and route its outcome to End.", repair: undefined }];
    return [p];
  });
}

const MoreTools = ({ children }: { children: React.ReactNode }) => <MoreMenu float>{children}</MoreMenu>;

export default function StudioDesigner(p: DesignerProps) {
  // the canvas editor (useCanvasEditor) reads its source from the context: it is provided above the editor
  // Open bound Skill opens the Skill revision the placed Agent pins in this workspace's dock (not the engine's view)
  // ＋ New Agent creates a project Agent (and its Skill) and refreshes this Designer's palette before it is placed
  const skill = useRef<CanvasApi["openSkill"]>(undefined);
  const agent = useRef<CanvasApi["newAgent"]>(undefined);
  const kid = useRef<CanvasApi["openChild"]>(undefined);
  const items = useRef(p.items);
  items.current = p.items;
  const capi = useMemo(() => ({ ...studioCanvasApi(p.store, p.project), names: canvasNames(() => items.current), openSkill: (r: BoundSite) => skill.current?.(r),
    newAgent: () => agent.current ? agent.current() : Promise.reject(new Error("the Designer is still loading")), openChild: (sites: string[]) => kid.current?.(sites) }), [p.store, p.project]);
  return <CanvasApiContext.Provider value={capi}><Designer {...p} capi={capi} skill={skill} agent={agent} kid={kid} /></CanvasApiContext.Provider>;
}

function Designer({ store, project, projectName, item, items, onChanged, onOpen, shown = true, guard, tab, capi, skill, agent, kid, linkedRun, designRequest }: DesignerProps & { capi: CanvasApi; skill: React.MutableRefObject<CanvasApi["openSkill"]>; agent: React.MutableRefObject<CanvasApi["newAgent"]>; kid: React.MutableRefObject<CanvasApi["openChild"]> }) {
  // a pinned revision opened with Open child: read-only, its own selection and viewport
  const fixed = tab?.spec.mode === "view" ? tab.spec.revision : null;
  const key = `${store}|${item.definition}${fixed != null ? `@${fixed}` : ""}`;
  const stored = memo.get(key) ?? readPersistentState<(Omit<Kept, "dock"> & { dock: DockTab | "library" | "messages" | "copilot" }) | null>(`studio.designer.${key}`, null);
  const kept = stored?.side ? stored : stored && { ...stored, dock: "inspector" as const, open: true };
  const [st, setSt] = useState<{ src: Source; view: DefView; reg: NRegistry } | null>(null);
  const [view, setView] = useState<DefView | null>(null);
  const [sel, setSel] = useState<string | null>(kept?.sel ?? null);
  const [msg, setMsg] = useState<Msg>(null);
  const [runs, setRuns] = useState<RunRowS[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const [runMode, setRunMode] = useState<LaunchMode>("normal");
  // the launch dialog (StudioLaunch.tsx) while it is open: its mode and the run of the history it starts from
  const [launching, setLaunching] = useState<{ from?: string } | null>(null);
  const [launched, setLaunched] = useState<{ run: string; status: string } | null>(null);
  const [replay, setReplay] = useState(false);
  const [runSel, setRunSel] = useState<string | null>(null);
  const [pinned, setPinned] = useState(false);
  const [debugRun, setDebugRun] = useState<string | null>(null);
  const [runView, setRunView] = useState<RunView | null>(null);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [follow, setFollow] = useState(true);
  const [ownDock, setOwnDock] = useState<DockTab>(kept?.dock === "messages" ? "interact" : kept?.dock === "library" ? "inspector" : kept?.dock === "copilot" ? "discussion" : kept?.dock ?? "inspector");
  const [tools, setTools] = useState<HTMLDivElement | null>(null);
  // the canvas's inspector is drawn in the side panel's first tab
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const [ownOpen, setOwnOpen] = useState(kept?.open ?? true);
  // focus: the side panel takes the whole designer (the canvas is kept, hidden) until it is restored
  const [ownMax, setOwnMax] = useState(false);
  // a child tab shows the root's side panel as it is (see Shell)
  const ownShell: Shell = { dock: ownDock, open: ownOpen, max: ownMax, setDock: setOwnDock, setOpen: setOwnOpen, setMax: setOwnMax };
  const shell = tab?.shell ?? ownShell;
  const { open: dockOpen, max: dockMax, setDock, setOpen: setDockOpen, setMax: setDockMax } = shell;
  const [opened, setOpenedDef] = useState<string | null>(null);
  // a panel tab this workflow has nothing for (the component another tab opened, the debugger of a run another tab
  // shows) shows its inspector, or its runs; the shared choice is kept for the tab that has it
  const dock: DockTab = shell.dock === "component" && !(opened && items.some((i) => i.definition === opened && i.kind !== "workflow")) ? "inspector"
    : shell.dock === "debugger" && !(replay && run) ? "runs" : shell.dock;
  const [pinnedRev, setPinnedRev] = useState<{ number: number; note: React.ReactNode } | null>(null);
  const setOpened = (d: string | null) => { setOpenedDef(d); setPinnedRev(null); };
  const [naming, setNaming] = useState<string | null>(null);
  // the root Designer holds the child tabs (StudioDesigner of a child, mounted beside it, hidden when not shown)
  const host = !tab;
  const onOpenNow = useRef(onOpen);
  onOpenNow.current = onOpen;
  const myTab = tab?.spec.id ?? ROOT;
  const [tabs, setTabs] = useState<TabSpec[]>([]);
  const tabsNow = useRef(tabs);
  tabsNow.current = tabs;
  const [active, setActive] = useState(ROOT);
  const activeNow = useRef(active);
  activeNow.current = active;
  const [back, setBack] = useState<{ tab: string; site: string; n: number } | null>(null);
  // the tab whose strip button takes the focus once its Designer draws the strip (a tab chosen in the strip)
  const stripFocus = useRef<string | null>(null);
  const reports = useRef(new Map<string, Report>());
  const [, setTick] = useState(0);
  const seq = useRef(0);
  const openAny = useRef<DesignerGuard["open"]>(async () => "replace");
  // a run to show in the tab `tab` (the root's linked run, or a run opened through the guard)
  const [runFor, setRunFor] = useState<{ tab: string; run: string; at: number } | null>(null);
  useEffect(() => { if (!tab && linkedRun) setRunFor({ tab: ROOT, run: linkedRun.run, at: ++seq.current }); }, [linkedRun?.at]); // eslint-disable-line react-hooks/exhaustive-deps
  const ownHub = useMemo<Hub>(() => {
    const above = (id: string): string[] => { const out: string[] = []; for (let t = tabsNow.current.find((x) => x.id === id); t; t = tabsNow.current.find((x) => x.id === t!.parent)) out.push(t.id); return out; };
    const show = (id: string, site?: string) => { setActive(id); if (site) setBack({ tab: id, site, n: ++seq.current }); };
    return {
      show,
      open: (from, site, definition, mode, revision, then = [], quiet = false) => {
        const next = then.length ? { sites: then, n: ++seq.current } : null;
        if (mode === "edit" && definition === item.definition) { if (!quiet) show(ROOT); return; }
        const same = tabsNow.current.find((t) => t.definition === definition && t.mode === mode && (mode === "edit" || t.revision === revision));
        if (same) {
          // refocused; opened from another call, it belongs to that caller now (never to a tab below it); a detached
          // tab opened from a call is attached to it again
          const moved = !above(from).includes(same.id) && (same.parent !== from || same.site !== site || !!same.detached);
          if (moved || next) setTabs((l) => l.map((t) => (t.id === same.id ? { ...t, ...(moved ? { parent: from, site, detached: undefined } : {}), ...(next ? { then: next } : {}) } : t)));
          if (!quiet) setActive(same.id);
          return;
        }
        const id = `tab${++seq.current}`;
        setTabs((l) => [...l, { id, definition, mode, revision, parent: from, site, then: next }]);
        if (!quiet) setActive(id);
      },
      report: (id, r) => {
        const was = reports.current.get(id);
        reports.current.set(id, r);
        if (was?.sig !== r.sig) setTick((n) => n + 1);
      },
      openWorkflow: (d) => void openAny.current(d).then((c) => { if (c === "replace") onOpenNow.current(d); }),
    };
  }, [item.definition]);
  const hub = tab?.hub ?? ownHub;
  // this Designer is what the author sees (a root with a child tab shown is not)
  const here = shown && active === ROOT;
  const body = useRef<HTMLDivElement | null>(null);
  // the palette and the inspector keep the account's widths (every Designer shares them); each may take only part of
  // the room beside the run's invocations, and the inspector gives way first, so the canvas keeps 360 px or more
  const [room, setRoom] = useState(0);
  const watched = useRef<ResizeObserver | null>(null);
  const canvasBox = useCallback((el: HTMLDivElement | null) => {
    watched.current?.disconnect();
    watched.current = null;
    if (!el) return;
    watched.current = new ResizeObserver(() => { if (el.clientWidth) setRoom(el.clientWidth); });
    watched.current.observe(el);
  }, []);
  const w = room || 1366;
  const palettePane = usePane("studio.designer.palette", 196, 150, Math.max(150, Math.min(420, Math.round(w * 0.3))));
  const inspectorPane = usePane("studio.designer.inspector", 320, 240, Math.max(240, Math.min(960, Math.round(w * 0.6), w - palettePane.size - 372)));
  // The dock owns visibility per workflow and keeps its tabs available when folded.
  const panes = {
    palette: palettePane,
    inspector: { ...inspectorPane, folded: !dockOpen, setFolded: (folded: boolean) => setDockOpen(!folded) },
    foldCanvas: () => setDockMax(true),
  };
  const [modes, setModes] = useState<string[]>([]);
  const focus = useRef<string | null>(kept?.focus ?? null);
  const root = useRef<HTMLDivElement | null>(null);
  const stamp = useRef(0);
  const base = storePath(store);
  useEffect(() => { void loadStepModes().then(setModes); }, []);
  const loadRuns = useCallback(async () => {
    setRuns((await sget<{ runs: RunRowS[] }>(`${base}/projects/${cap(project)}/runs`)).runs);
  }, [base, project]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const currentLoad = useRef<{ revision?: number } | null>(null);
  const load = useCallback(async (asked?: number) => {
    const revision = asked ?? fixed ?? undefined;
    const request = currentLoad.current = { revision };
    try {
      // after the saves of this workflow still on their way (a Designer of it closed a moment ago): it is read with them
      await savesSettled(capi, item.definition);
      const v = await sget<DefView>(`${base}/definitions/${cap(item.definition)}${revision ? `?revision=${revision}` : ""}`);
      const d = v.draft;
      // the palette with the exact Agent revisions this graph pins (an older one keeps its own ports)
      const reg = await capi.registry("studio@1", agentPins(((d && !revision ? d.body : v.body) ?? { nodes: {} }) as WDef));
      if (currentLoad.current !== request) return;
      const draft: DraftInfo | null = d ? { definition: asDef(v, d.body), layout: d.layout, baseRevision: v.revisions.find((r) => r.revision === d.baseRevision)?.number ?? null, token: `${d.draft}:${d.generation}` } : null;
      const head = Math.max(0, ...v.revisions.map((r) => r.number));
      // the name as read with the revision (a rename later does not load the Designer again)
      const readOnly = fixed != null ? `${v.name} r${fixed} is the revision a call pins: read-only. Choose Edit child to change ${v.name} itself.` : undefined;
      setSt({ view: v, reg: { ...reg, source: capi.key }, src: { stamp: ++stamp.current, id: item.definition, saved: v.body ? asDef(v, v.body, v.number) : null, layout: revisionLayout(store, v.revision, v.layout), draft, head, readOnly } });
      setView(v);
      setLoadError(null);
      request.revision = undefined; // Run history does not replace the editable source.
      await loadRuns();
    } catch (e) {
      if (currentLoad.current !== request) return;
      const text = `The workflow could not be loaded — ${errText(e)}`;
      setMsg({ text, error: true });
      setLoadError(text);
    } finally {
      if (currentLoad.current === request) currentLoad.current = null;
    }
  }, [base, capi, item.definition, fixed, loadRuns]);
  useEffect(() => { void load(); }, [load]);
  // a Designer that could not load tries again each time it is shown again (an edited child reopened)
  const shownBefore = useRef(shown);
  useEffect(() => {
    if (shown && !shownBefore.current && loadError && !st) { setLoadError(null); void load(); }
    shownBefore.current = shown;
  }, [shown, loadError, st, load]);
  // a child tab whose workflow left the catalog (archived, hidden) closes: what it showed is not readable any more.
  // The tabs opened from it whose own workflow is still there stay open, with their unsaved edits, under the
  // nearest tab above that stays, detached: their call site was in the closed one, and a call of the same name in
  // the new parent is another call (it is not focused or pinned for them)
  // (the names of the workflows seen in the catalog: a detached tab names the caller that left it)
  const knownNames = useRef(new Map<string, string>());
  items.forEach((i) => knownNames.current.set(i.definition, i.name));
  useEffect(() => {
    const known = new Set(items.map((i) => i.definition));
    const l = tabsNow.current;
    const gone = new Set(l.filter((t) => !known.has(t.definition)).map((t) => t.id));
    if (!gone.size) return;
    const kept = (id: string) => { let t = l.find((x) => x.id === id); while (t && gone.has(t.id)) t = l.find((x) => x.id === t!.parent); return t?.id ?? ROOT; };
    const lost = l.filter((t) => gone.has(t.id));
    const dropped = lost.some((t) => reports.current.get(t.id)?.loses);
    const nameOf = (id: string) => { const d = l.find((x) => x.id === id)?.definition ?? ""; return knownNames.current.get(d) ?? d; };
    setTabs(l.filter((t) => !gone.has(t.id)).map((t) => (gone.has(t.parent) ? { ...t, parent: kept(t.parent), then: null, detached: nameOf(t.parent) } : t)));
    gone.forEach((g) => reports.current.delete(g));
    const was = lost.find((t) => t.id === activeNow.current);
    if (was) {
      let up = was;
      while (gone.has(up.parent)) up = l.find((t) => t.id === up.parent)!;
      ownHub.show(up.parent, up.detached ? undefined : up.site);
    }
    if (was || dropped) setMsg({ text: `${lost.length > 1 ? `${lost.length} child workflows are` : `The child workflow at ${lost[0].site} is`} no longer in this project's catalog: ${lost.length > 1 ? "their tabs" : "its tab"} closed${dropped ? " with unsaved changes that could not be kept" : ""}`, error: true });
  }, [items, ownHub]);
  // a child made by a conversion opens in its tab once the catalog read again lists it; it is shown only when this
  // Designer is still what the author looks at (they may have gone to another tab meanwhile: the tab opens beside)
  const [converted, setConverted] = useState<{ site: string; definition: string; name: string } | null>(null);
  const looking = useRef(false);
  looking.current = tab ? shown : here;
  useEffect(() => {
    if (!converted || !items.some((i) => i.definition === converted.definition)) return;
    setConverted(null);
    const quiet = !looking.current;
    hub.open(myTab, converted.site, converted.definition, "edit", null, [], quiet);
    if (quiet) setMsg({ text: `${converted.name} is open in its tab: ${converted.site} calls it (Undo restores the Agent)` });
  }, [converted, items, hub, myTab]);
  // Library can freeze or archive a definition while this canvas is kept. Refresh the
  // available stencils without loading a new source (which would reset unsaved edits).
  const paletteVersion = useMemo(() => JSON.stringify(items.map((i) => [i.definition, i.archived, i.revisions[i.revisions.length - 1]?.revision])), [items]);
  const loadedPalette = useRef(paletteVersion);
  useEffect(() => {
    if (!shown || !st || loadedPalette.current === paletteVersion) return;
    let live = true;
    capi.registry("studio@1", edNow.current ? agentPins(edNow.current.def) : []).then((reg) => {
      if (!live) return;
      loadedPalette.current = paletteVersion;
      setSt((current) => current && { ...current, reg: { ...reg, source: capi.key } });
    }).catch((e) => { if (live) setMsg({ text: `Refresh palette — ${errText(e)}`, error: true }); });
    return () => { live = false; };
  }, [capi, paletteVersion, shown, st]);
  // a save keeps the working copy: only the draft's generation shown in the bar is read again
  const refreshView = useCallback(() => { sget<DefView>(`${base}/definitions/${cap(item.definition)}`).then(setView).catch(() => undefined); }, [base, item.definition]);
  const changed = useCallback(() => { refreshView(); onChanged(); }, [refreshView, onChanged]);
  const vals = useStudioValues(store, project, item.definition);
  // an edit on the canvas that selects a node (a placed stencil, an undo) shows its inspector, as a click does
  const toInspector = useRef(() => {});
  const ed = useCanvasEditor(st?.src ?? null, { select: (k) => { setSel(k); if (k) toInspector.current(); }, onMsg: setMsg, reload: (r) => void load(r), onChanged: changed, onDeleted: onChanged });
  const edNow = useRef(ed);
  edNow.current = ed;
  // leaving this Designer (Back, a caller in the trail, Open…) first stores its last layout change, which waits
  // ~250 ms otherwise: a reload right after it keeps the moved nodes
  const leave = (go: () => void) => void (async () => {
    try { await edNow.current?.settle(); } catch { /* a failed layout save reports itself */ }
    go();
  })();
  const open = (d: string) => leave(() => (host ? void openAny.current(d).then((c) => { if (c === "replace") onOpen(d); }) : onOpen(d)));
  // the root, for Open… in any tab and for the host's own opens (`guard`: the project catalog, a run): a workflow
  // open in a tab (the root's own, or a child tab editing it) is shown, with the run asked for; another one replaces
  // the root Designer, so this workflow and every child tab close (after a confirmation when one of them has unsaved
  // changes)
  openAny.current = async (d: string, o: { run?: string; live?: () => boolean } = {}): Promise<OpenChoice> => {
    if (o.live && !o.live()) return "cancel";
    const t = d === item.definition ? ROOT : tabsNow.current.find((x) => x.definition === d && x.mode === "edit")?.id;
    if (t) {
      ownHub.show(t);
      if (o.run) setRunFor({ tab: t, run: o.run, at: ++seq.current });
      return "shown";
    }
    const to = items.find((i) => i.definition === d)?.name ?? "the workflow";
    const ok = await discard([ROOT, ...tabsNow.current.map((x) => x.id)], { title: `Open ${to}?`, confirmLabel: `Discard and open ${to}`,
      message: (names, n) => `Opening ${to}${o.run ? " at the run" : ""} closes ${item.name}${tabsNow.current.length ? " and its child tabs" : ""}. ${names} ${n > 1 ? "have" : "has"} unsaved changes: they are discarded (the stored drafts and revisions stay).` });
    return ok && (!o.live || o.live()) ? "replace" : "cancel";
  };
  if (host && guard) guard.current = {
    open: (d, o) => new Promise((res) => leave(() => void openAny.current(d, o).then(res))),
    leave: (what) => new Promise((res) => leave(() => void discard([ROOT, ...tabsNow.current.map((x) => x.id)], { title: "Discard unsaved workflow changes?", confirmLabel: "Discard changes",
      message: (names, n) => `${names} ${n > 1 ? "have" : "has"} unsaved changes. ${what} closes ${item.name}${tabsNow.current.length ? " and its child tabs" : ""} and discards them (the stored drafts and revisions stay).` }).then(res))),
  };
  // a confirmation when some of the tabs `ids` (ROOT: this Designer) have unsaved changes (none: nothing to ask)
  const discard = async (ids: string[], o: { title: string; confirmLabel: string; message: (names: string, n: number) => string }) => {
    const dirty = [...(ids.includes(ROOT) && reports.current.get(ROOT)?.loses ? [item.name] : []),
      ...tabsNow.current.filter((t) => ids.includes(t.id) && reports.current.get(t.id)?.loses).map((t) => tabLabel(items.find((i) => i.definition === t.definition)?.name ?? t.definition, t))];
    if (!dirty.length) return true;
    return confirmAction({ title: o.title, message: o.message(dirty.join(", "), dirty.length), confirmLabel: o.confirmLabel });
  };
  const closeTab = (id: string) => void (async () => {
    const l = tabsNow.current, t = l.find((x) => x.id === id);
    if (!t) return;
    const gone = below(l, new Set<string>(), [id]);
    const name = items.find((i) => i.definition === t.definition)?.name ?? t.definition;
    const ok = await discard([...gone], { title: `Close ${name}?`, confirmLabel: "Discard and close",
      message: (names, n) => `${names} ${n > 1 ? "have" : "has"} unsaved changes. Closing ${gone.size > 1 ? `${name} and the tabs opened from it` : name} discards them (the stored draft and revisions stay).` });
    if (!ok) return;
    if (gone.has(activeNow.current)) ownHub.show(t.parent, t.detached ? undefined : t.site);
    setTabs((x) => x.filter((y) => !gone.has(y.id)));
    gone.forEach((g) => reports.current.delete(g));
  })();
  const selNow = useRef(sel);
  selNow.current = sel;
  // (with the Agent revisions the graph pins now: after Apply the old pin stays resolvable, so Undo restores a
  // node that still shows its ports, validates and runs; `also`: revisions about to be pinned, e.g. an earlier one)
  const palette = async (also: string[] = []) => {
    const reg = { ...(await capi.registry("studio@1", [...(edNow.current ? agentPins(edNow.current.def) : []), ...also])), source: capi.key };
    setSt((current) => current && { ...current, reg });
    return reg;
  };
  // a pin the palette lacks (an Undo past a refresh, a pin moved by hand): read the palette again with it, once per set
  const pinsNow = ed ? agentPins(ed.def).join(",") : "";
  const asked = useRef("");
  useEffect(() => {
    if (!st || !pinsNow) return;
    const have = new Set(st.reg.handlers.map((h) => h.name));
    const want = pinsNow.split(",");
    if (want.every((h) => have.has(h)) || asked.current === pinsNow) return;
    asked.current = pinsNow;
    // (no cleanup: a later render must not drop the answer, and `asked` keeps it to one request per set)
    capi.registry("studio@1", want).then((reg) => setSt((current) => current && { ...current, reg: { ...reg, source: capi.key } }))
      .catch((e) => { asked.current = ""; setMsg({ text: `Refresh palette — ${errText(e)}`, error: true }); });
  }, [capi, pinsNow, st]);
  agent.current = async () => {
    const a = await spost<Applied>(`${base}/projects/${cap(project)}/agents`, { requestId: requestId("agent-new") });
    const registry = await palette();
    onChanged();
    return { handler: a.handler, name: a.name, registry };
  };
  // Move nodes of the Agent revision `from` to the handler `to` (all of them, or the node `only`), reconciling their
  // ports, data, routes and auto-named ids: one undoable change of the draft. Throws when the palette lacks `to`.
  const repin = (reg: NRegistry, from: string, to: string, o: { names?: { from: string; to: string }; only?: string } = {}) => {
    const e = edNow.current;
    if (!e || e.readOnly) return null;
    const r = repinAgent(e.def, e.layout, reg, `agent.${from}`, to, { ...o, sel: selNow.current });
    if ("error" in r) throw new Error(r.error);
    // (nothing moved, e.g. an Apply that returned the revision pinned already: no undo step)
    if (!r.nodes.length || (r.layout === e.layout && JSON.stringify(r.def) === JSON.stringify(e.def))) return r;
    e.commit(r.def, r.layout);
    if (r.sel && r.sel !== selNow.current) setSel(r.sel);
    return r;
  };
  // Apply in the Agent inspector: every node of this workflow that pins the edited revision pins the one Apply returns.
  // Content identical to an existing revision is that revision (`created: false`): an earlier one is pinned and the
  // Agent's latest stays; the edited one itself keeps its pin (a rename still renames the nodes named after the Agent).
  const applied = async (a: Applied, from: string, names?: { from: string; to: string }) => {
    const reg = await palette([a.handler]);
    onChanged();
    const r = repin(reg, from, a.handler, { names });
    const n = a.handler === `agent.${from}` ? 0 : r?.nodes.length ?? 0;
    const ren = Object.entries(r?.renamed ?? {}).map(([x, y]) => `${x} → ${y}`), renamed = ren.length ? ` (renamed ${ren.join(", ")})` : "";
    setMsg({ text: `${a.name} r${a.number} ${a.created === false ? "already has this content" : "frozen"}${n ? `: ${n === 1 ? "this node pins" : `${n} nodes pin`} it now${renamed} (Undo restores the old pin)` : renamed}${r?.notes.length ? ` — to check: ${r.notes.join("; ")}` : ""}`, error: false });
    return r?.notes ?? [];
  };
  // what the author looks at is kept for the return (the viewport is the layout's own)
  useEffect(() => {
    const m: Kept = { sel, dock, open: dockOpen, focus: focus.current, side: true };
    memo.set(key, m);
    writePersistentState(`studio.designer.${key}`, { ...m, dock: m.dock === "component" || m.dock === "debugger" ? "inspector" : m.dock });
  }, [key, sel, dock, dockOpen]);
  const ready = !!st && !!ed;
  // what the discussion is about: the marked nodes (Shift+ or Ctrl+click) and then the selected node or data
  const picked = !ed ? [] : [...new Set([...ed.marks, ...(sel ? [sel] : [])])].filter((k) => k.startsWith("data:") || !!nodeAt(ed.def, k));
  // Apply in the discussion: the palette is read with the Agent revisions the new graph pins, then the graph is one
  // undoable change of the working copy (nodes without a position are laid out by the canvas)
  // Validate & Improve: the panel is mounted the first time it is shown, then kept (its unsent text and view)
  const validateShown = here && dockOpen && dock === "validate";
  const [validateSeen, setValidateSeen] = useState(validateShown);
  useEffect(() => { if (validateShown) setValidateSeen(true); }, [validateShown]);
  const copyMark = () => { const e = edNow.current; return e ? JSON.stringify([e.def, e.layout]) : null; };
  // before an apply: unsaved canvas edits are stored as the draft first, so the server's draft check covers them
  const validateBeforeApply = async (): Promise<unknown> => {
    const e = edNow.current;
    if (!e || e.readOnly) return null;
    if (e.dirty) {
      const choice = await chooseAction({ title: "Unsaved canvas changes",
        message: `${item.name} has canvas changes that are not saved yet. Save them as the draft first; applying the candidate then asks before it replaces that draft.`,
        actions: [{ key: "save", label: "Save draft and continue" }] });
      if (choice !== "save" || !(await edNow.current!.saveDraft())) return false;
    }
    await edNow.current!.settle();
    return copyMark();
  };
  // after it: the new revision is read into the canvas, unless the working copy was edited while the apply ran
  // (those edits are kept, on the version they were made on)
  const validateApplied = async (a: { label: string }, mark: unknown) => {
    onChanged();
    try { await edNow.current?.settle(); } catch { /* a failed save reports itself */ }
    const e = edNow.current;
    if (!e || mark === null || (copyMark() === mark && !e.dirty)) {
      setMsg({ text: `Validate & Improve applied a candidate as ${a.label}` });
      void load();
      return;
    }
    refreshView();
    setMsg({ text: `Validate & Improve applied a candidate as ${a.label}. The canvas keeps the edits you made meanwhile, on the earlier version: discard them to see the applied design.`, error: true });
  };
  const discussionApplied = async (a: DiscussionApplied, base: Record<string, unknown>) => {
    const e = edNow.current;
    if (!e || e.readOnly) throw new Error(e?.readOnly ?? "the Designer is still loading");
    const unchanged = () => !!edNow.current && canonicalJson(asBody(edNow.current.def)) === canonicalJson(base);
    const next = { ...(a.body as unknown as WDef), id: e.def.id, ...("title" in e.def ? { title: (e.def as WDef & { title?: string }).title } : {}),
      ...(e.def.revision != null ? { revision: e.def.revision } : {}) } as WDef;
    const reg = { ...(await capi.registry("studio@1", [...new Set([...agentPins(e.def), ...agentPins(next)])])), source: capi.key };
    setSt((current) => current && { ...current, reg });
    onChanged();
    // an edit made while the Agents were frozen and the palette read is never overwritten: the proposal stays
    // applied, and "Put into working copy" places it once the working copy is its base again (Undo)
    if (!unchanged()) throw new Error("the working copy changed while the design was applied: its Agents are frozen, the graph was not put in (undo your edit and choose Put into working copy, or ask again)");
    edNow.current!.commit(next);
    const made = a.agents.filter((x) => x.change === "new").length, chg = a.agents.length - made;
    setMsg({ text: a.replayed ? "Design put into the working copy (its Agents were frozen when it was applied; Undo restores the graph)" : `Design applied to the working copy${made ? `: ${made} new Agent${made > 1 ? "s" : ""}` : ""}${chg ? `${made ? "," : ":"} ${chg} Agent${chg > 1 ? "s" : ""} changed` : ""}, frozen now (Undo restores the graph, not the Agents; save or freeze the workflow when it is right)` });
  };
  // the focus comes back when the Designer is shown again (it stays mounted while another component is edited)
  useEffect(() => {
    if (!ready || !here) return;
    // a tab chosen in the tab strip keeps the focus there (the arrow keys go on to the next tab)
    if (document.activeElement?.closest(".as-tabs")) return;
    const el = root.current;
    const f = focus.current ?? (sel ? `[data-testid="dat-op"][data-node="${CSS.escape(sel)}"]` : null);
    if (el && f) (el.querySelector(f) as HTMLElement | null)?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, here]);
  useEffect(() => {
    if (!ready) return;
    const el = root.current;
    const onFocus = (e: FocusEvent) => {
      const t = e.target as HTMLElement;
      const id = t.getAttribute?.("data-testid");
      // a child Designer inside this one (Edit child, the dock) keeps its own focus
      // (the tab strip is not the Designer's own: a tab button is not focused again on return)
      if (!id || t.closest?.(".as-designer") !== el || t.closest?.(".as-tabs")) return;
      const attrs = ["data-node", "data-data", "data-port", "data-stencil"].map((a) => (t.getAttribute(a) ? `[${a}="${CSS.escape(t.getAttribute(a)!)}"]` : "")).join("");
      focus.current = `[data-testid="${CSS.escape(id)}"]${attrs}`;
      const m = memo.get(key);
      if (m) m.focus = focus.current;
    };
    el?.addEventListener("focusin", onFocus);
    return () => el?.removeEventListener("focusin", onFocus);
  }, [ready, key]);
  // back from a child tab: the call it was opened from has the focus again (the selection and the viewport were kept)
  const ret = host ? (back?.tab === ROOT ? back : null) : tab.back;
  const returned = useRef(0);
  useEffect(() => {
    if (!ret || !ready || !here || returned.current === ret.n) return;
    returned.current = ret.n;
    (body.current?.querySelector(`[data-testid="dat-op"][data-node="${CSS.escape(ret.site)}"]`) as HTMLElement | null)?.focus({ preventScroll: true });
  }, [ret, ready, here]);
  // what this Designer tells the root (each render; the root draws again only when it changed)
  const report = useRef<Report | null>(null);
  useEffect(() => { hub.report(myTab, report.current ?? { unsaved: false, loses: false, callerAt: (site) => ({ site, pinned: null, newest: null, adopt: null, adoptHint: "", unsaved: false, msg: null, calls: true }), sig: "" }); });
  // the calls below an opened hierarchy path open once this tab is loaded, unless the author showed another tab
  // meanwhile (Back, the tab strip): that path is dropped then, it never takes them away from where they went
  const then = tab?.spec.then;
  const went = useRef(0);
  useEffect(() => {
    if (!then || went.current === then.n) return;
    if (!shown) { went.current = then.n; return; }
    if (!ready) return;
    went.current = then.n;
    kid.current?.(then.sites);
  }, [then, ready, shown, kid]);
  // Follow live: each state the run's event log reports (status, held gate, waits) reads the run list and the canvas's
  // replay again, and the canvas points at the held node; unfollowed, the canvas keeps what it shows
  const live = useRef<{ run: string; token: string; pointer: Pointer | null } | null>(null);
  if (follow && runView && runView.run === run) {
    const g = runView.gate && runView.gate.run === runView.run ? runView.gate : null;
    live.current = { run: runView.run, token: `${runView.run}|${runView.status}|${runView.gate?.gate ?? ""}|${(runView.waits ?? []).map((w) => w.wait).join(",")}|${runView.node ?? ""}|${runView.round ?? ""}`,
      pointer: g ? { node: g.site, phase: g.phase, round: g.round, label: `held ${g.phase}` } : null };
  }
  const followed = live.current && live.current.run === run ? live.current : null;
  const gate = runView?.run === run && runView?.gate?.run === run ? runView.gate : null;
  // Apply a live stop once, never on a poll, or while inspecting a historical cut.
  const lastStop = useRef<string | null>(null);
  useEffect(() => {
    if (!replay || !follow || pinned || !gate || lastStop.current === gate.gate) return;
    lastStop.current = gate.gate;
    setRunSel(gate.site);
  }, [replay, follow, pinned, gate]);
  useEffect(() => { if (dock === "debugger" && replay) setDebugRun(run); }, [dock, replay, run]);
  useEffect(() => { if (followed) void loadRuns(); }, [followed?.token, loadRuns]);
  useEffect(() => {
    if (!run || !runView || runView.run !== run) { setVerdicts([]); return; }
    sget<{ verdicts: Verdict[] }>(`${base}/runs/${cap(run)}/verdicts`).then((r) => setVerdicts(r.verdicts)).catch(() => undefined);
  }, [base, run, runView?.status, runView?.gate?.gate]);
  // Validate while the check is pending: its "checking…" message follows that check to its result (unless a later
  // message replaced it meanwhile)
  const validating = useRef<Msg>(null);
  const diagState = ed?.diag.state;
  useEffect(() => {
    const m = validating.current, e = edNow.current;
    if (!m || !e || diagState === "pending") return;
    validating.current = null;
    const n = explainStarter(e.def, e.diag.errors).length;
    const res: Msg = e.diag.state === "error" ? { text: `Not checked — ${e.diag.error ?? "the check failed"}`, error: true } : { text: n ? `${n} diagnostics` : "valid" };
    setMsg((cur) => (cur === m ? res : cur));
  }, [diagState, ed?.diag.errors]);
  const openDock = (t: DockTab) => { setDock(t); setDockOpen(true); };
  const [machineFocus, setMachineFocus] = useState(0);
  const pickRun = (r: string | null) => {
    if (r !== run) { lastStop.current = null; setRunSel(null); setPinned(false); setDebugRun(null); setRunView(null); }
    setRun(r); setReplay(!!r); void loadRuns();
  };
  const lastDesignRequest = useRef(designRequest);
  useEffect(() => {
    if (lastDesignRequest.current === designRequest) return;
    lastDesignRequest.current = designRequest;
    if (fixed != null || designRequest?.definition !== item.definition) return;
    if (currentLoad.current?.revision || edNow.current?.readOnly) void load();
    setReplay(false); setDockMax(false); openDock("inspector");
  }, [designRequest]); // eslint-disable-line react-hooks/exhaustive-deps
  // a run asked for here (a linked run, a task force's run) shows this tab at that run; the other tabs stay open
  const myRun = tab ? linkedRun : runFor?.tab === ROOT ? runFor : undefined;
  useEffect(() => {
    if (myRun) { hub.show(myTab); pickRun(myRun.run); setFollow(true); openDock("runs"); }
  }, [myRun?.at]); // eslint-disable-line react-hooks/exhaustive-deps
  const openLaunch = (mode: LaunchMode, from?: string) => {
    if (!st?.view.revisions.length) { setMsg({ text: "Freeze the workflow first: a run starts on a frozen revision.", error: true }); return; }
    setRunMode(mode); setLaunching({ from });
  };
  // F5 opens the dialog in debug mode, Ctrl+F5 for a normal run (as in VS Code): in the Designer that has the focus
  // (the innermost one; with nothing focused, the top-level one shown), not while it shows a run. With the focus in
  // another part of the page, F5 is left to the browser.
  const f5 = useRef<(e: KeyboardEvent) => void>(() => undefined);
  f5.current = (e) => {
    const r = root.current;
    if (e.key !== "F5" || e.altKey || e.shiftKey || e.defaultPrevented || !r || !here || launching || (replay && run)) return;
    if (!r.getClientRects().length || document.querySelector("dialog[open], [role=dialog][aria-modal=true]")) return;
    const focus = e.target instanceof Element && e.target !== document.body && e.target !== document.documentElement ? e.target : null;
    const t = focus ? focus.closest(".as-designer") : null;
    if (focus && !t) return;
    if (t ? t !== r : !!r.parentElement?.closest(".as-designer")) return;
    e.preventDefault();
    openLaunch(e.ctrlKey || e.metaKey ? "normal" : "debug");
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => f5.current(e);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  report.current = null;
  // the root's tab strip, drawn only by the Designer shown (the root, or the child tab chosen): at the top of its
  // canvas, between the palette and the side panel, with that tab's caller bar under it
  const strip = host ? (tabs.length > 0 ? <TabStrip root={{ name: item.name, unsaved: !!ed && (ed.dirty || (ed.edited && !ed.draft)) }} tabs={tabs} active={active} items={items} reports={reports.current}
    focus={stripFocus} show={(id) => { if (id !== activeNow.current) ownHub.show(id); }} close={closeTab} /> : null) : tab.strip;
  const front = tab ? shown : here;
  const callerBar = tab && <CallerBar caller={tab.caller} name={item.name} leave={leave} />;
  // still loading, or not loaded: the same frame (the palette, the canvas column with the tabs, the side panel at their
  // widths), so the tab can be left or closed and nothing around it moves
  if (!st || !ed) return (
    <div className="wf-view as-workflow as-designer" data-testid="as-workflow" data-definition={item.definition} data-state={loadError ? "failed" : "loading"}>
      <div className="agentsys-head as-topbar as-d-bar" role="toolbar" aria-label="Design">
        <span className="as-d-group as-d-ident"><span className="agentsys-name" data-testid="as-title">{item.name}</span></span>
      </div>
      <div className="as-d-body">
        <div className="as-d-main">
          <div className="as-d-canvas">
            <div className="agentsys-design ncv">
              <div className="ncv-palette with-defs" aria-hidden="true" style={{ inlineSize: panes.palette.size }} />
              <Splitter dir="x" side="before" pane={panes.palette} label="palette" keyboard />
              <div className="agentsys-canvas">
                {front && strip}
                {callerBar}
                <div className={`small as-d-wait${loadError ? " error-text" : " muted"}`} role={loadError ? "alert" : "status"} data-testid="as-loading">
                  {loadError ?? msg?.text ?? "Loading…"}
                  {loadError && <> <button className="btn small" onClick={() => { setLoadError(null); setMsg(null); void load(); }} data-testid="as-load-retry">Retry</button></>}
                </div>
              </div>
              {dockOpen && <Splitter dir="x" side="after" pane={panes.inspector} label="side panel" keyboard />}
            </div>
          </div>
          <aside className="as-dock as-side" data-testid="as-dock" data-open={dockOpen ? "true" : "false"} aria-label="Side panel" style={dockOpen ? { inlineSize: panes.inspector.size } : undefined}>
            <div className="agentsys-tabs as-dock-tabs" role="tablist" aria-label="Side panel" aria-orientation={dockOpen ? "horizontal" : "vertical"}>
              <button role="tab" aria-selected={dockOpen} disabled>Inspector</button>
              <span className="as-dock-tools">
                <button className="btn small" onClick={() => { if (dockOpen) setDockMax(false); setDockOpen(!dockOpen); }} aria-expanded={dockOpen} aria-label={dockOpen ? "Hide the side panel" : "Show the side panel"} data-testid="as-dock-toggle">{dockOpen ? "▸" : "◂"}</button>
              </span>
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
  const mine = new Map(st.view.revisions.map((r) => [r.revision, r.number]));
  const rows: RunRow[] = runs.filter((r) => mine.has(r.revision)).map((r) => ({ id: r.run, revision: mine.get(r.revision)!, status: r.status, fixture: null, synthetic: false, created: "", errorCode: null }));
  const viewer = Object.keys(st.reg.principals ?? {})[0] ?? "";
  const generation = view?.draft?.generation ?? null;
  const unsaved = ed.dirty || (ed.edited && !ed.draft);
  const genText = ed.draft && generation != null ? `draft generation ${generation}` : ed.draft ? "draft (not stored yet)" : "no draft";
  const running = replay && !!run;
  const rv = runView && runView.run === run ? runView : null;
  const errors = explainStarter(ed.def, ed.diag.errors), warnings = ed.diag.warnings;
  const toggleDock = () => { if (dockOpen) setDockMax(false); setDockOpen(!dockOpen); };
  // a node or data node clicked on the canvas shows its inspector (unless the open tab works with the selection)
  toInspector.current = () => { if (!(dockOpen && KEEP_TAB.has(dock))) { setDock("inspector"); setDockOpen(true); } };
  const pickOnCanvas = (set: (k: string | null) => void) => (k: string | null, how?: { quiet?: boolean }) => { set(k); if (k && !how?.quiet) toInspector.current(); };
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
    setPinnedRev({ number: n, note: <>{`${s.name} r${n}: the Skill the Agent at ${site} pins in revision ${r.revision}`}<TechDetails rows={[["Skill revision", b.skill], ["Package digest", b.digest]]} /></> });
    openDock("component");
  })().catch((e) => setMsg({ text: `Open bound Skill — ${errText(e)}`, error: true }));
  // another revision replaces the working copy and its undo history: asked first when that loses unsaved edits
  const switchRevision = (n: number) => leave(() => void (async () => {
    if (edNow.current?.dirty && !(await confirmAction({ title: `Open revision ${n}?`, confirmLabel: `Discard and open r${n}`,
      message: `${item.name} has unsaved changes. Opening revision ${n} discards them and their undo history (the stored draft and revisions stay).` }))) return;
    await load(n);
  })());
  const backToDesign = () => { setReplay(false); if (dock === "debugger") setDock("runs"); };
  const act = async (f: () => Promise<string | null>) => {
    setMsg(null);
    try { const t = await f(); if (t) setMsg({ text: t }); } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const create = (name: string) => act(async () => {
    const d = await spost<Draft>(`${base}/drafts`, { project, kind: "workflow", name, requestId: requestId("new") });
    setNaming(null); onChanged(); open(d.definition);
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
  // the palette lists the project's reusable definitions with the stencils: a frozen Agent or workflow is placed from its row
  const defs: PaletteDef[] = items.map((i) => {
    const last = i.revisions[i.revisions.length - 1];
    const here = i.definition === item.definition;
    const call = i.kind === "workflow" && !here ? st.reg.calls?.find((c) => c.id === i.definition) : undefined;
    const agent = i.kind === "agent" && last && st.reg.handlers.some((h) => h.name === `agent.${last.revision}`) ? `agent.${last.revision}` : undefined;
    const stencil = agent ?? (call ? `call:${call.id}@${call.revision}` : undefined);
    const usage = here ? "open here" : stencil ? (i.kind === "agent" ? "a node" : "a call node") : (i.kind === "agent" || i.kind === "workflow") ? (last ? "open" : "freeze to place") : USAGE[i.kind] ?? "open";
    return { key: i.definition, name: i.name, kind: i.kind, revision: last ? `r${last.number}` : "draft", usage, stencil, active: here || opened === i.definition, category: i.category ?? null,
      hint: i.kind === "workflow" ? "open this workflow" : "edit in the side panel", open: () => { if (i.kind === "workflow") { if (!here) open(i.definition); } else { setOpened(i.definition); openDock("component"); } } };
  });
  const flows = items.filter((i) => i.kind === "workflow");
  // Edit child: the child's head and draft open in its own Designer, which takes this one's place; this one stays
  // mounted, hidden, with its unsaved edits, selection and viewport. The call keeps the revision it pins until the
  // author pins a newer one here (one undoable change of this draft).
  const callOf = (site: string) => {
    const ref = refOf(nodeAt(ed.def, site));
    const it = ref ? items.find((i) => i.definition === ref.id && i.kind === "workflow") : undefined;
    return { ref, item: it, newest: it?.revisions[it.revisions.length - 1]?.number ?? null };
  };
  const editChild = (site: string) => {
    const c = callOf(site);
    if (!c.item) { setMsg({ text: `Edit child — ${c.ref ? `the workflow called by ${site} is not in this project` : `${site} names no child workflow`}`, error: true }); return; }
    hub.open(myTab, site, c.item.definition, "edit", null);
  };
  // Open child: the revision the call pins, read-only, in a tab of its own (a hierarchy path opens a tab per level)
  kid.current = ([site, ...rest]: string[]) => {
    if (!site) return;
    const c = callOf(site);
    if (running) { setMsg({ text: "Open child — go back to design to open the revision a call pins", error: true }); return; }
    if (!c.ref || !c.item) { setMsg({ text: `Open child — ${c.ref ? `the workflow called by ${site} is not in this project` : `${site} names no child workflow`}`, error: true }); return; }
    hub.open(myTab, site, c.item.definition, "view", c.ref.revision, rest);
  };
  // `child`: the workflow the call must still name (the caller bar of that child's tab), else nothing is pinned
  const adoptCall = (site: string, child?: string) => void (async () => {
    const c = callOf(site), was = c.ref;
    if (child && was?.id !== child) throw new Error(`${site} no longer calls that workflow: nothing was pinned`);
    if (!was || !c.item || c.newest == null) return;
    const reg = await palette();
    const call = reg.calls?.find((x) => x.id === was.id && x.revision === c.newest);
    if (!call) throw new Error(`${c.item.name} r${c.newest} has no callable interface (exactly one End)`);
    const e = edNow.current;
    if (!e || e.readOnly) throw new Error(e?.readOnly ?? "the Designer is still loading");
    // the call may have changed while the palette was read (Undo, another edit, a reload): nothing is pinned then
    const now = refOf(nodeAt(e.def, site));
    if (!now || now.id !== was.id || now.revision !== was.revision) throw new Error(`${site} changed meanwhile: nothing was pinned (select it and try again)`);
    const r = repinCall(e.def, site, call);
    if ("error" in r) throw new Error(r.error);
    e.commit(r.def);
    setMsg({ text: `${site} pins ${c.item.name} r${c.newest} now (Undo restores r${was.revision}; freeze to keep it)${r.notes.length ? ` — to check: ${r.notes.join("; ")}` : ""}` });
  })().catch((x) => setMsg({ text: `Pin the newer child — ${errText(x)}`, error: true }));
  const newerOf = (c: ReturnType<typeof callOf>) => !!c.ref && c.newest != null && c.newest > c.ref.revision;
  // the caller bar of a tab of the child `definition` opened from the call `site` here; a call since rebound to
  // another workflow (or removed) is not that child's caller any more: nothing is pinned there for it
  const callerAt = (site: string, definition: string): Omit<Caller, "trail" | "detached"> => {
    const c = callOf(site);
    if (c.ref?.id !== definition) return { site, pinned: null, newest: null, adopt: null, adoptHint: "", unsaved, msg, calls: false };
    return {
      site, pinned: c.ref.revision, newest: c.newest, calls: true,
      adopt: newerOf(c) && !ed.readOnly ? () => adoptCall(site, definition) : null,
      adoptHint: ed.readOnly ?? `Pin r${c.newest} at ${site} in ${item.name}'s draft (Undo restores r${c.ref.revision}; freeze ${item.name} to keep it)`, unsaved, msg,
    };
  };
  // (a detached tab is no child of a call of its parent)
  const childOf = (id: string) => tabs.filter((x) => x.parent === id && !x.detached).map((x) => ({ site: x.site, definition: x.definition }));
  const sites = host ? childOf(ROOT) : tab.sites;
  // the caller bar of the tab `t`: its caller's call (as that tab reports it) and the trail of tabs above it
  const callerOf = (t: TabSpec): Caller => {
    const f = t.detached ? undefined : reports.current.get(t.parent)?.callerAt(t.site, t.definition);
    const up: TabSpec[] = [];
    for (let p = tabs.find((x) => x.id === t.parent); p; p = tabs.find((x) => x.id === p!.parent)) up.unshift(p);
    const line = [{ id: ROOT, name: item.name }, ...up.map((p) => ({ id: p.id, name: tabLabel(items.find((i) => i.definition === p.definition)?.name ?? p.definition, p) }))];
    return {
      site: t.site, pinned: f?.pinned ?? null, newest: f?.newest ?? null, adoptHint: f?.adoptHint ?? "", unsaved: f?.unsaved ?? false, msg: f?.msg ?? null, calls: !t.detached && (f?.calls ?? true),
      adopt: f?.adopt ? () => reports.current.get(t.parent)?.callerAt(t.site, t.definition).adopt?.() : null, detached: t.detached ?? null,
      // each one shows its tab with the focus on the call that leads down here (none for a detached tab: its call
      // was in the caller that closed)
      trail: line.map((c, i) => { const below = i < up.length ? up[i] : t; return { definition: i ? up[i - 1].definition : item.definition, name: c.name, back: () => ownHub.show(c.id, below.detached ? undefined : below.site) }; }),
    };
  };
  const shownTab = host ? tabs.find((t) => t.id === active) ?? null : null;
  // (a workflow never saved has nothing to lose until it is edited, though it counts as unsaved)
  report.current = { unsaved, loses: ed.dirty, callerAt, sig: JSON.stringify([unsaved, ed.dirty, sites.map((x) => { const c = callerAt(x.site, x.definition); return { ...c, adopt: !!c.adopt }; })]) };
  const callPanel = (path: string) => {
    const c = callOf(path), newer = newerOf(c);
    if (running || !c.ref) return null;
    return (
      <div className="agentsys-form" data-testid="as-d-call" data-node={path} data-workflow={c.ref.id} data-pinned={c.ref.revision} data-newest={c.newest ?? ""}>
        <h4>Child workflow {c.item ? `${c.item.name} · r${c.ref.revision}` : `r${c.ref.revision} (not in this project)`} <span className="muted small">this node calls it, pinned to that revision</span></h4>
        <div className="small" data-testid="as-d-call-pin" data-newer={newer ? "true" : "false"}>
          {!c.item ? "This workflow is not in the project's catalog." : newer ? `r${c.newest} is newer: this call keeps r${c.ref.revision} until you pin r${c.newest} here.` : "This is the child's newest revision."}
        </div>
        <div className="as-row">
          <button type="button" className="btn small primary" disabled={!c.item} onClick={() => editChild(path)} data-testid="as-d-call-edit"
            title="Edit the child workflow itself (its draft, graph and layout) in a tab of its own; this workflow stays open in its tab as you left it">Edit child</button>
          {newer && <button type="button" className="btn small" disabled={!!ed.readOnly} onClick={() => adoptCall(path)} data-testid="as-d-call-adopt"
            title={ed.readOnly ?? `Pin r${c.newest} at ${path} (a change of this draft: Undo restores r${c.ref.revision}, freeze to keep it)`}>Pin r{c.newest} here</button>}
        </div>
        <TechDetails rows={[["Child workflow id", `${c.ref.id}@${c.ref.revision}`]]} test="as-d-call-tech" />
      </div>
    );
  };
  // (a workflow is never edited in the side panel: it opens in a tab, or in place of this Designer)
  const openItem = opened ? items.find((i) => i.definition === opened && i.kind !== "workflow") ?? null : null;
  // composition (StudioComposition.tsx): a converted child opens in a child tab (Edit child of the new call) with its
  // entry Agent selected; this workflow stays in its tab with the call selected
  const compose = (path: string | null) => <ComposeSite store={store} project={project} ed={ed} view={st.view} path={path} ro={!!ed.readOnly || running} catalog={items}
    onConverted={(r) => {
      memo.set(`${store}|${r.child.definition}`, { sel: r.firstNode, dock: "inspector", open: true, focus: null, side: true });
      setMsg({ text: `${r.child.name} r${r.child.number} created: ${r.site} calls it (Undo restores the Agent)` });
      setConverted({ site: r.site, definition: r.child.definition, name: r.child.name });
      changed();
    }}
    onRevision={(_r, text) => { setMsg({ text }); void load(); onChanged(); }} onExtracted={(r) => { setMsg({ text: `extracted as ${r.callNode}` }); void load(); onChanged(); }} />;
  // The side panel shares the inspector's saved size, folds to its tabs, or fills the designer.
  const side = (
    <aside className="as-dock as-side" data-testid="as-dock" data-open={dockOpen ? "true" : "false"} data-focus={dockMax && dockOpen ? "true" : "false"} data-tab={dock}
      aria-label="Side panel" style={dockOpen && !dockMax ? { inlineSize: panes.inspector.size } : undefined}>
      <div className="agentsys-tabs as-dock-tabs" role="tablist" aria-label="Side panel" aria-orientation={dockOpen ? "horizontal" : "vertical"}>
        <button role="tab" aria-selected={dockOpen && dock === "inspector"} className={dockOpen && dock === "inspector" ? "active" : ""} onClick={() => openDock("inspector")} data-testid="as-tab-inspector">Inspector</button>
        <button role="tab" aria-selected={dockOpen && dock === "diagnostics"} className={dockOpen && dock === "diagnostics" ? "active" : ""} onClick={() => openDock("diagnostics")} data-testid="as-tab-diagnostics"><span data-testid="ncv-diagnostics" data-state={ed.diag.state} data-count={errors.length}>Diagnostics ({ed.diag.state === "pending" ? "…" : ed.diag.error ? "!" : errors.length})</span></button>
        <button role="tab" aria-selected={dockOpen && dock === "runs"} className={dockOpen && dock === "runs" ? "active" : ""} onClick={() => openDock("runs")} data-testid="as-tab-runs">Runs &amp; history</button>
        <button role="tab" aria-selected={dockOpen && dock === "interact"} className={dockOpen && dock === "interact" ? "active" : ""} onClick={() => openDock("interact")} data-testid="as-tab-interact">Interact</button>
        <button role="tab" aria-selected={dockOpen && dock === "discussion"} className={dockOpen && dock === "discussion" ? "active" : ""} onClick={() => openDock("discussion")} data-testid="as-tab-discussion">Discussion</button>
        <button role="tab" aria-selected={dockOpen && dock === "validate"} className={dockOpen && dock === "validate" ? "active" : ""} onClick={() => openDock("validate")} data-testid="as-tab-validate"
          title="Check the workflow against real cases and let an agent fix the gaps in a candidate copy">Validate</button>
        {running && <button role="tab" aria-selected={dockOpen && dock === "debugger"} className={dockOpen && dock === "debugger" ? "active" : ""} onClick={() => openDock("debugger")} data-testid="as-tab-debugger">Debugger</button>}
        {openItem && <button role="tab" aria-selected={dockOpen && dock === "component"} className={dockOpen && dock === "component" ? "active" : ""} onClick={() => openDock("component")} data-testid="as-tab-component">{openItem.name}</button>}
        <span className="as-dock-tools">
          {dockOpen && <button className="btn small" aria-pressed={dockMax} onClick={() => setDockMax(!dockMax)} data-testid="as-dock-focus"
            title={dockMax ? "Restore the canvas beside the panel" : "Focus: the panel takes the whole designer (the canvas is kept as it was)"}>{dockMax ? "⤡ Restore" : "⤢ Focus"}</button>}
          <button className="btn small" onClick={toggleDock} aria-expanded={dockOpen} aria-label={dockOpen ? "Hide the side panel" : "Show the side panel"} data-testid="as-dock-toggle"
            title={dockOpen ? "Hide the side panel: the canvas takes its room, its tabs stay on the edge" : "Show the side panel"}>{dockOpen ? "▸" : "◂"}</button>
        </span>
      </div>
      <div ref={setSlot} className="as-dock-body as-side-inspector" data-testid="as-side-inspector" hidden={!dockOpen || dock !== "inspector"} />
      {/* Keep the conversation, target and answer fields alive even when the dock is collapsed. */}
      <div className="as-dock-body" hidden={!dockOpen || dock !== "interact"}>
        <StudioInteractionPanel store={store} project={project} workflow={item.name} scope={item.definition} revisions={[...st.view.revisions].sort((a, b) => b.number - a.number).map((r) => ({ revision: r.revision, label: `r${r.number}` }))} onOpenRun={(r, _op, _cursor, node) => { pickRun(r); if (node) setRunSel(node); openDock("runs"); }} />
      </div>
      {/* kept mounted: an answer being written, the composer's text and the conversation survive a tab switch */}
      <div className="as-dock-body" hidden={!dockOpen || dock !== "discussion"}>
        <StudioDiscussion store={store} definition={item.definition} name={item.name} selection={running ? [] : picked} shown={here && dockOpen && dock === "discussion"} onApply={discussionApplied}
          current={() => { const e = edNow.current!; return { body: asBody(e.def), empty: blankGraph(e.def), readOnly: e.readOnly }; }} />
      </div>
      <div className="as-dock-body" hidden={!dockOpen || dock !== "validate"}>
        {validateSeen && <ValidatePanel key={item.definition} target={{ kind: "studio-workflow", store, project, definition: item.definition, name: item.name }} shown={validateShown} test="as-validate"
          beforeApply={validateBeforeApply} onApplied={(a, mark) => void validateApplied(a, mark)} />}
      </div>
      {debugRun && debugRun === run && <div className="as-dock-body" hidden={!dockOpen || !running || dock !== "debugger"}>
        <StudioDebugPanes key={run} store={store} run={run} onPinned={setPinned} stamp={`${rv?.status ?? ""}|${rv?.gate?.gate ?? ""}|${(rv?.waits ?? []).length}`} done={!!rv && TERMINAL.has(rv.status)} />
      </div>}
      <div className="as-dock-body" hidden={!dockOpen || dock === "inspector" || dock === "interact" || dock === "discussion" || dock === "validate" || dock === "debugger"}>
        {dock === "diagnostics" && (
          <div role="region" aria-label="Diagnostics" data-testid="as-d-diagnostics" data-state={ed.diag.state} data-count={errors.length}>
            {ed.diag.state === "pending" ? <div className="small muted">checking…</div> : ed.diag.error ? <div className="small error-text">{ed.diag.error}</div>
              : !errors.length && !warnings.length ? <div className="small muted">none: the graph is valid</div> : (
                <ul className="as-diags">{[...errors, ...warnings].map((d, i) => {
                  const w = whereOf(d);
                  const target = w.data ? `data:${w.data}` : w.node && nodeAt(ed.def, w.node) ? w.node : null;
                  return <li key={i} className={i < errors.length ? "error-text" : "muted"} data-testid="as-d-diagnostic" data-code={d.code} data-node={w.node ?? ""} data-port={w.port ?? ""}>
                    {target ? <button className="link-btn" onClick={() => { setSel(target); setReplay(false); openDock("inspector"); }} data-testid="as-d-diagnostic-go">{w.data ?? w.node}{w.port ? `.${w.port}` : ""}</button> : <code>{d.path || "·"}</code>}{" "}
                    {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}
                  </li>;
                })}</ul>
              )}
          </div>
        )}
        {/* the runs stay mounted while another tab shows: a followed run keeps its event log */}
        <div hidden={dock !== "runs"}>
          <RunsPanel store={store} replay={running} view={st.view} runs={rows} run={run} ready={!!rv}
            setRun={(r) => { pickRun(r); vals.reload(); }} mode={runMode} onLaunch={openLaunch} launched={launched} onView={setRunView} follow={follow} machineFocus={machineFocus} />
        </div>
        {openItem && <div hidden={dock !== "component"}>
          <ComponentEditor key={`${store}|${openItem.definition}|${pinnedRev?.number ?? ""}`} store={store} project={project} item={openItem} items={items} onChanged={onChanged}
            revision={pinnedRev?.number} note={pinnedRev?.note} /></div>}
      </div>
    </aside>
  );
  return (
    <div ref={root} className={`wf-view as-workflow as-designer${dockMax && dockOpen ? " dock-focus" : ""}${shownTab ? " child-open" : ""}`} data-testid="as-workflow" data-definition={item.definition} data-saved={ed.saved?.revision ?? ""} data-draft={ed.draft ? "true" : "false"}
      data-selection={running ? "run" : "design"} data-unsaved={unsaved ? "true" : "false"} data-child={shownTab?.definition ?? ""} data-mode={fixed != null ? "view" : "edit"}>
      {!running ? (
        <div className="agentsys-head as-topbar as-d-bar" role="toolbar" aria-label="Design" data-testid="as-design-bar">
          {/* groups that wrap whole (never one orphaned button); the status texts truncate, their full text in the title */}
          <span className="as-d-group as-d-ident" title={`${projectName} · ${item.name}`}>
            <span className="agentsys-name" data-testid="as-title">{item.name}</span>
          </span>
          <span className="as-d-group as-d-state" title={`revision ${ed.saved ? ed.saved.revision : "none (draft)"} · ${genText} · ${unsaved ? "unsaved changes" : "saved"}`}>
            <label className="small muted">Revision{" "}
              <select value={ed.saved?.revision ?? ""} disabled={!ed.saved || fixed != null} title={fixed != null ? "The revision the call pins (Edit child opens the workflow itself)" : undefined} onChange={(e) => switchRevision(Number(e.target.value))} data-testid="as-revision">
                {!ed.saved && <option value="">Draft</option>}
                {st.view.revisions.map((r) => <option key={r.revision} value={r.number}>{r.number}</option>)}
              </select>
            </label>
            <span className="small as-generation" data-testid="as-d-generation" data-generation={generation ?? ""}>{genText}</span>
            <span className={`small ${unsaved ? "error-text" : "muted"}`} data-testid="as-d-unsaved">{unsaved ? "unsaved changes" : "saved"}</span>
          </span>
          <span className="as-d-group ncv-seg" role="group" aria-label="Workflows">
            {naming == null
              ? <button className="btn small" onClick={() => setNaming("")} data-testid="as-d-new">New</button>
              : <form className="as-row" onSubmit={(e) => { e.preventDefault(); if (naming.trim()) void create(naming.trim()); }}>
                <input autoFocus value={naming} onChange={(e) => setNaming(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setNaming(null); }} placeholder="workflow name" aria-label="New workflow name" data-testid="as-d-new-name" size={12} />
                <button className="btn small" disabled={!naming.trim()} data-testid="as-d-new-go">Create</button>
              </form>}
            <select value="" onChange={(e) => e.target.value && open(e.target.value)} aria-label="Open a workflow" data-testid="as-d-open">
              <option value="">Open…</option>
              {flows.filter((f) => f.definition !== item.definition).map((f) => <option key={f.definition} value={f.definition}>{f.name}</option>)}
            </select>
          </span>
          <span className="as-d-group as-actions" role="group" aria-label="Edit, freeze and run" data-testid="as-d-actions">
            <button className="btn small" disabled={!ed.canUndo || !!ed.readOnly} onClick={() => ed.undo()} data-testid="as-d-undo" aria-keyshortcuts="Control+Z">Undo</button>
            <button className="btn small" disabled={!ed.canRedo || !!ed.readOnly} onClick={() => ed.redo()} data-testid="as-d-redo" aria-keyshortcuts="Control+Y">Redo</button>
            <button className="btn small" disabled={ed.busy || !!ed.readOnly || (!ed.edited && !ed.dirty)} onClick={() => void ed.saveDraft()} data-testid="as-d-save">Save draft</button>
            <button className="btn small" onClick={() => {
              openDock("diagnostics");
              const m: Msg = ed.diag.state === "pending" ? { text: "checking…" } : ed.diag.state === "error" ? { text: `Not checked — ${ed.diag.error ?? "the check failed"}`, error: true } : { text: errors.length ? `${errors.length} diagnostics` : "valid" };
              validating.current = ed.diag.state === "pending" ? m : null;
              setMsg(m);
            }} data-testid="as-d-validate">Validate</button>
            <button className="btn small" disabled={ed.busy || !!ed.readOnly || ed.diag.state !== "ready" || ed.diag.errors.length > 0 || (!ed.edited && !ed.draft)} onClick={() => void ed.publish()} data-testid="as-d-freeze">Freeze</button>
            <button className="btn small primary" disabled={!st.view.revisions.length} onClick={() => openLaunch("normal")} data-testid="as-d-run"
              aria-haspopup="dialog" aria-keyshortcuts="Control+F5" title={st.view.revisions.length ? "Run… — choose the inputs and launch a run on a frozen revision (Ctrl+F5)" : "Freeze the workflow first"}>Run</button>
            <button className="btn small" disabled={!st.view.revisions.length} onClick={() => openLaunch("debug")} data-testid="as-d-debug"
              aria-haspopup="dialog" aria-keyshortcuts="F5" title={st.view.revisions.length ? "Debug… — choose the inputs, breakpoints and assertions (F5)" : "Freeze the workflow first"}>Debug</button>
            <MachineChip store={store} definition={item.definition} onOpen={() => { openDock("runs"); setMachineFocus((n) => n + 1); }} />
            {run && <button className="btn small" onClick={() => setReplay(true)} data-testid="as-d-to-run" data-run={run}>Back to {runName(rows, run)}</button>}
          </span>
          <span className="as-d-group">
            {/* on a workflow with nothing designed yet it is the suggested start */}
            <button className={`btn small${blankGraph(ed.def) && !ed.readOnly ? " primary" : ""}`} aria-pressed={dockOpen && dock === "discussion"} onClick={() => openDock("discussion")} data-testid="as-d-discuss"
              data-suggested={blankGraph(ed.def) && !ed.readOnly ? "true" : "false"}
              title="Describe what this workflow should do in your own words: discuss it with an agent, then let it generate or change the design">✦ Discuss</button>
            {ed.marks.length > 0 && <>
              <button className="btn small" onClick={() => openDock("discussion")} data-testid="as-d-discuss-sel" data-count={picked.length}
                title={`Discuss these with an agent (their design, how they fit together) or ask it to refine them: ${picked.map((k) => k.replace(/^data:/, "")).join(", ")}`}>💬 Discuss {picked.length} selected</button>
              <button className="btn small" onClick={() => ed.clearMarks()} data-testid="as-d-unmark" aria-label="Unmark all nodes" title="Unmark all nodes">✕</button>
            </>}
          </span>
          <div ref={setTools} className="as-tools" />
          <span className="as-d-status" title={msg?.text ?? ""}><Status msg={msg} /></span>
        </div>
      ) : (
        <div className="agentsys-head as-topbar" role="toolbar" aria-label="Run" data-testid="as-run-bar" data-run={run ?? ""} data-status={rv?.status ?? ""}>
          <button className="btn small" onClick={backToDesign} data-testid="as-r-design">← Back to design</button>
          <span className="agentsys-name" data-testid="as-title">{item.name}</span>
          <span className="small"><b>{runName(rows, run)}</b></span>
          <details className="small as-tech as-tech-inline"><summary>Technical details</summary><dl className="as-tech-rows"><div className="as-tech-row"><dt>Run id</dt><dd><code data-testid="as-r-id">{short(run!)}</code> <code>{run}</code></dd></div></dl></details>
          <span className="small" data-testid="as-r-revision">revision {rows.find((r) => r.id === run)?.revision ?? "?"} (pinned)</span>
          <span className="small" role="status" data-testid="as-r-state">{rv?.gate ? `held at ${rv.gate.site}` : rv?.status ?? "…"}</span>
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
      <div ref={body} className="as-d-body">
        {running && (
          <aside className="as-d-left" aria-label="Invocations" data-testid="as-d-left">
            {gate && <div className="as-stop small" data-testid="as-stop">
              <strong>Paused {gate.phase} {gate.site}</strong>
              <span>Rule {gate.rule}{gate.round ? ` · Round ${gate.round}` : ""}</span>
              {pinned ? <span>History pinned. Choose Live in Debugger to resume following.</span> :
                <button className="btn small" onClick={() => { setFollow(true); setRunSel(gate.site); }}>Inspect inputs</button>}
            </div>}
            <strong className="small">Invocations</strong>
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
        <div ref={canvasBox} className="as-d-main" data-testid="as-d-main">
          <div className="as-d-canvas" data-testid="as-d-canvas">
            <NativeCanvas tools={(content) => tools && createPortal(<MoreTools>{content}</MoreTools>, tools)} ed={{ ...ed, diag: { ...ed.diag, errors } }} reg={st.reg} sel={running ? runSel : sel} onSel={pickOnCanvas(running ? setRunSel : setSel)} selectionPerContext viewer={viewer} fixtures={vals.fixtures} runs={rows} run={run} setRun={pickRun}
              shown={here && !(dockMax && dockOpen)} replay={running} onReplay={(on) => on ? setReplay(true) : backToDesign()} followed={followed?.token} pointer={followed?.pointer} defs={defs} panes={panes} side={(inspector) => slot && createPortal(inspector, slot)}
              head={<>{front && strip}{callerBar}<EditorBar ed={ed} /></>}
              onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }}
              dataEditor={(key) => <StudioData key={`${key}|${ed.stamp}`} store={store} project={project} ed={ed} reg={st.reg} dkey={key} items={items} values={vals.values} reloadValues={vals.reload}
                onSelect={(n) => { setSel(n); setReplay(false); }} ro={!!ed.readOnly || running} onCommitted={async (rev, text) => { setMsg({ text }); await load(rev); onChanged(); }} />}
              opDetails={(path) => {
                const h = nodeAt(ed.def, path)?.handler;
                if (nodeAt(ed.def, path)?.kind === "workflowAgent") return <>{callPanel(path)}{compose(path)}</>;
                if (typeof h !== "string" || !h.startsWith("agent.")) return compose(path);
                const pin = (to: string) => { try { const r = repin(st.reg, h.slice("agent.".length), to, { only: path }); if (r?.notes.length) setMsg({ text: `Pinned ${revLabel(items, to.slice("agent.".length))} here — to check: ${r.notes.join("; ")}` }); } catch (e) { setMsg({ text: errText(e), error: true }); } };
                return <><AgentInspector key={`agent|${h}`} store={store} items={items} rev={h.slice("agent.".length)} ro={!!ed.readOnly || running} onApplied={applied} onLeave={(name) => setMsg({ text: `The unapplied edits of ${name} are kept: select its node again to Apply or Reset them.` })} />
                  <BoundAgent key={`${path}|${h}`} store={store} items={items} handler={h} ro={!!ed.readOnly || running}
                  onOpen={(d) => { setOpened(d); openDock("component"); }} onPin={pin} />{compose(path)}</>;
              }}
              overview={<div className="agentsys-form">{compose(null)}</div>} />
          </div>
          {side}
        </div>
      </div>
      {launching && <LaunchDialog store={store} project={project} workflow={item.name} view={st.view} values={vals.values} types={st.reg.types}
        history={rows.map((r) => ({ id: r.id, revision: r.revision, status: r.status, mode: runs.find((x) => x.run === r.id)?.mode ?? "" }))}
        mode={runMode} setMode={setRunMode} from={launching.from} selected={sel && !sel.startsWith("data:") ? sel : null}
        onClose={() => setLaunching(null)}
        onLaunched={(r, status) => { setLaunching(null); setLaunched({ run: r, status }); pickRun(r); vals.reload(); openDock("runs"); }}
        onAssign={() => { setLaunching(null); openDock("runs"); setMachineFocus((n) => n + 1); }} />}
      {host && tabs.map((t) => {
        const it = items.find((i) => i.definition === t.definition);
        const on = active === t.id;
        return it && (
          <div key={t.id} className="as-child-slot" hidden={!on} role="tabpanel" aria-label={tabLabel(it.name, t)} data-testid="as-child-slot" data-tab={t.id} data-definition={t.definition} data-mode={t.mode} data-revision={t.revision ?? ""}>
            <StudioDesigner store={store} project={project} projectName={projectName} item={it} items={items} onChanged={onChanged} onOpen={ownHub.openWorkflow} shown={shown && on} designRequest={designRequest}
              linkedRun={runFor?.tab === t.id ? runFor : undefined} tab={{ spec: t, hub: ownHub, caller: callerOf(t), sites: childOf(t.id), back: back?.tab === t.id ? back : null, shell, strip }} />
          </div>
        );
      })}
    </div>
  );
}

const tabLabel = (name: string, t: Pick<TabSpec, "mode" | "revision">) => (t.mode === "view" ? `${name} r${t.revision}` : name);
/** The tabs of a root Designer with child tabs open: the root's workflow first, then each child tab in the order it
    was opened. A tab shows its Designer as it was left; × closes it with the tabs opened from it (asking first
    when one has unsaved changes). A pinned revision is marked read-only; ● marks unsaved changes. */
function TabStrip({ root, tabs, active, items, reports, focus, show, close }: { root: { name: string; unsaved: boolean }; tabs: TabSpec[]; active: string; items: Item[]; reports: Map<string, Report>;
  focus: React.MutableRefObject<string | null>; show: (id: string) => void; close: (id: string) => void }) {
  const nameOf = (t: TabSpec) => items.find((i) => i.definition === t.definition)?.name ?? t.definition;
  const all = [{ id: ROOT, name: root.name, mode: "edit" as TabMode, definition: "", revision: null as number | null, unsaved: root.unsaved, from: "" },
    ...tabs.map((t) => {
      const parent = t.parent === ROOT ? root.name : (() => { const p = tabs.find((x) => x.id === t.parent); return p ? tabLabel(nameOf(p), p) : ""; })();
      return { id: t.id, name: tabLabel(nameOf(t), t), mode: t.mode, definition: t.definition, revision: t.revision, unsaved: !!reports.get(t.id)?.unsaved, from: t.detached ? `${t.site} in ${t.detached} (no longer in the catalog)` : `${t.site} in ${parent}` };
    })];
  // the active tab is scrolled into view when the strip overflows (a tab opened, refocused or reached by the keys)
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = strip.current?.querySelector(`:scope > [data-tab="${CSS.escape(active)}"]`) as HTMLElement | null;
    el?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [active, tabs.length]);
  // each tab draws the strip in its own canvas: a tab chosen here gets the focus in the strip the chosen tab draws
  useLayoutEffect(() => {
    if (focus.current !== active) return;
    focus.current = null;
    (strip.current?.querySelector(`:scope > [data-tab="${CSS.escape(active)}"] > [role="tab"]`) as HTMLElement | null)?.focus({ preventScroll: true });
  }, [active, focus]);
  const go = (id: string) => {
    if (id === active) return;
    focus.current = id;
    show(id);
  };
  const keys = (e: React.KeyboardEvent, i: number) => {
    const to = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? all.length - 1 : null;
    if (to == null) return;
    e.preventDefault();
    go(all[(to + all.length) % all.length].id);
  };
  return (
    <div ref={strip} className="as-tabs" role="tablist" aria-label="Open workflows" data-testid="as-tabs">
      {all.map((t, i) => (
        <span key={t.id} className={`as-tab${t.id === active ? " active" : ""}`} data-testid="as-wtab" data-tab={t.id} data-definition={t.definition} data-mode={t.mode} data-revision={t.revision ?? ""}
          data-active={t.id === active ? "true" : "false"} data-unsaved={t.unsaved ? "true" : "false"} onAuxClick={(e) => { if (e.button === 1 && t.id !== ROOT) { e.preventDefault(); close(t.id); } }}>
          <button role="tab" aria-selected={t.id === active} tabIndex={t.id === active ? 0 : -1} onClick={() => go(t.id)} onKeyDown={(e) => keys(e, i)} data-testid="as-wtab-go"
            title={t.id === ROOT ? `${t.name}: the workflow this Designer opened` : t.mode === "view" ? `${t.name}: the revision ${t.from} pins, read-only` : `${t.name}: the child workflow itself, opened from ${t.from}`}>
            {t.mode === "view" && <span aria-hidden="true">🔒 </span>}{t.name}{t.unsaved && <span className="as-tab-dirty" aria-label="unsaved changes" data-testid="as-wtab-unsaved"> ●</span>}
          </button>
          {t.id !== ROOT && <button className="as-tab-close" onClick={() => close(t.id)} aria-label={`Close ${t.name}`} title={`Close ${t.name}`} data-testid="as-wtab-close">×</button>}
        </span>
      ))}
    </div>
  );
}

/** The bar on top of an edited child: Back, the trail of callers, the call's pin and the adoption of a newer child
    revision. Shown while the child loads, and when it could not be loaded, too. */
function CallerBar({ caller, name, leave }: { caller: Caller; name: string; leave: (go: () => void) => void }) {
  const back = caller.trail[caller.trail.length - 1];
  const newer = caller.calls && caller.pinned != null && caller.newest != null && caller.newest > caller.pinned;
  if (!back) return null;
  return (
    <div className="agentsys-head as-topbar as-child-bar" role="navigation" aria-label="Child workflow" data-testid="as-child-bar" data-site={caller.detached ? "" : caller.site} data-pinned={caller.pinned ?? ""} data-newest={caller.newest ?? ""} data-detached={caller.detached ? "true" : "false"}>
      <button className="btn small" onClick={() => leave(back.back)} data-testid="as-child-back" title={`Return to ${back.name}: its edits, selection and viewport are as you left them`}>← Back to {back.name}</button>
      <nav className="small" aria-label="Callers" data-testid="as-child-trail">
        {caller.trail.map((c, i) => <span key={i}><button className="link-btn" onClick={() => leave(c.back)} data-testid="as-child-crumb" data-level={i}>{c.name}</button><span className="muted"> › </span></span>)}
        {caller.detached ? <><i>{caller.detached}</i><span className="muted"> › </span></> : <><code>{caller.site}</code><span className="muted"> › </span></>}<b aria-current="page">{name}</b>
      </nav>
      <span className="small" data-testid="as-child-pin" data-newer={newer ? "true" : "false"} data-calls={caller.calls ? "true" : "false"}
        title="A freeze here makes the child's next revision; the call keeps the revision it pins until a newer one is pinned at the call">
        {caller.detached ? `opened from ${caller.site} in ${caller.detached}, which is no longer in the catalog: no call pins it here (open it from a call to attach it)` : !caller.calls ? `${caller.site} no longer calls ${name}` : caller.pinned == null ? "no revision pinned" : `${caller.site} pins r${caller.pinned}`}{newer ? ` · r${caller.newest} is newer` : caller.pinned != null && caller.pinned === caller.newest ? " (the newest)" : ""}
      </span>
      {newer && <button className="btn small primary" disabled={!caller.adopt} onClick={() => caller.adopt?.()} title={caller.adoptHint} data-testid="as-child-adopt">Pin r{caller.newest} at {caller.site}</button>}
      {caller.unsaved && <span className="small muted" data-testid="as-child-caller-unsaved">{back.name}: unsaved changes, kept</span>}
      <span className="as-d-status" title={caller.msg?.text ?? ""}><Status msg={caller.msg} /></span>
    </div>
  );
}

/** What a definition of each kind may be used for in a workflow (an Agent or a workflow is placed as a node). */
const USAGE: Record<string, string> = { skill: "bound by an Agent", model: "bound by an Agent", role: "bound by an Agent", policy: "bound by an Agent", tool: "granted to an Agent", type: "port and data type", agentsmd: "given to an Agent" };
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
    return i ? `${i.name} · r${i.revisions.find((y) => y.revision === r)!.number}` : "a revision not in this project";
  };
  const iface = (body?.interface ?? {}) as { inputs?: Record<string, string>; outputs?: Record<string, string>; outcomes?: Record<string, string[]> };
  const ports = (side: "inputs" | "outputs") => Object.entries(iface[side] ?? {}).map(([k, t]) => `${k}: ${t}`).join(", ") || "—";
  return (
    <div className="agentsys-form" data-testid="as-d-bound" data-revision={rev} data-definition={owner?.definition ?? ""}>
      <h4>Agent {owner ? `${owner.name} · r${number}` : "(a revision not in this project)"} <span className="muted small">the reusable definition; this node is one site of it</span></h4>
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
      <TechDetails test="as-d-bound-tech" rows={[["Handler", handler], ["Agent revision", rev],
        ...(body ? [...SITES.map((x): TechRow => [x, body[x]]), ["tools", Array.isArray(body.tools) && body.tools.length ? body.tools.join(", ") : ""] as TechRow] : [])]} />
    </div>
  );
}
