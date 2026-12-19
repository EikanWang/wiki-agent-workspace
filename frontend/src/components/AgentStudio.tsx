/* Agent Studio (Run Time): one workspace (a store) at a time, its projects, the components of a project (workflows, Agents,
   Skills, models, types, tools, policies, roles; listed by kind or by category, studio/StudioDefinitions.tsx) and the runs of its workflows. A workflow opens in the Designer
   (studio/StudioDesigner.tsx: the shared native canvas with its runs and debugger in one workspace); every other
   component in its own editor (studio/StudioEditors.tsx: one form per kind, never a JSON body). Runs are driven by
   the server. Design Time is shown and disabled (a later milestone). */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type MachineInfo } from "../api";
import AgentSystemView, { AgentSystemsPanel } from "./AgentSystems";
import WorkflowView, { WorkflowsList, leaveWorkflow, type WorkflowLeave } from "./Workflows";
import SkillPackageEditor, { SkillPackagesList, leaveSkillPackage } from "./SkillPackageEditor";
import LibraryView from "./Library";
import { readPersistentState, usePersistentState, writePersistentState } from "../persist";
import { type Pane, Splitter, usePane } from "./Split";
import { confirmAction } from "./Confirm";
import {
  type Draft, type Item, KINDS, type Kind, type Project, requestId, setStudioToken, sget, spost, type StoreStatus, storePath, studioToken,
  newWorkspaceProblem, WORKSPACE_NAME_RULE, workspaceLabel,
} from "./agentStudioApi";
import { cap, errText, type Msg, short, Status } from "./studio/common";
import { StudioLibrary } from "./studio/StudioCatalog";
import StudioDesigner, { type DesignerGuard } from "./studio/StudioDesigner";
import ComponentEditor from "./studio/StudioEditors";
import { ProjectPanel } from "./studio/StudioComposition";
import { DefinitionList, useCategoryWrites } from "./studio/StudioDefinitions";
import StudioProjectAgent from "./studio/StudioProjectAgent";
import { ForcePanel } from "./studio/ForcePanel";
import { confirmLeaveForces, forceDirty } from "./studio/forceApi";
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

// The picker belongs to Studio, independent of the WAW sidebar and of the active editor.
interface SharedProps { version: number; onChanged: () => void; leaveRef: WorkflowLeave }
type Section = "projects" | "teams" | "workflows" | "packages" | "components";
// An Engineering team: its project (none: the project list) in `store` (none: the configured workspace).
type ForceLink = { project: string; force?: string; store?: string };
export type StudioLink = ForceLink | { team: string; run: string } | { pkg: string } | { store: string; item: string; run: string };
// `workspace` is the persisted name of the section (studio.location), kept for saved state.
type Location = { workspace: Section; id?: string | null };

/** A resource list beside its editor: the size is remembered for the account, the fold only while Studio is open. */
function useListPane(key: string): Pane {
  const pane = usePane(key, 270, 200, 480);
  const [folded, setFolded] = useState(false);
  return { ...pane, folded, setFolded };
}

/** The header button that folds or shows the list beside the open team, workflow or package. */
function ListToggle({ shown, what, onToggle, test }: { shown: boolean; what: string; onToggle: () => void; test: string }) {
  return <button className="btn small as-list-toggle" aria-expanded={shown} title={`${shown ? "Fold" : "Show"} the ${what}`} onClick={onToggle}
    data-testid={test}>{shown ? "Hide list" : "Show list"}</button>;
}

function initialLocation(link: StudioLink | null, project: string | null): Location {
  if (link && ("store" in link || "project" in link)) return { workspace: "projects" };
  if (link) return "team" in link ? { workspace: "teams", id: link.team } : { workspace: "packages", id: link.pkg };
  const last = readPersistentState<Location | null>("studio.location", null);
  if (last && ["teams", "workflows", "packages", "components", "projects"].includes(last.workspace)) return last;
  // The old activity stored prefixed IDs, not copies of the underlying records.
  const id = localStorage.getItem("waw.agentSystem");
  const legacy = localStorage.getItem("waw.prefs")?.match(/"sidebarView"\s*:\s*"agentsys"/);
  if (!legacy && (project || !id)) return { workspace: "projects" };
  if (id === "lib:") return { workspace: "components" };
  if (id?.startsWith("wf:")) return { workspace: "workflows", id: id.slice(3) };
  if (id?.startsWith("skp:")) return { workspace: "packages", id: id.slice(4) };
  return { workspace: "teams", id };
}

export default function AgentStudioView({ nav, onNav, machines, link, hidden = false }: {
  link: StudioLink | null;
  /** kept mounted but not shown (App keeps Studio while the Task Forces Designer has unsaved edits) */
  hidden?: boolean;
  machines: MachineInfo[]; nav: StudioNav; onNav: (n: StudioNav) => void;
}) {
  const [initial] = useState(() => initialLocation(link, nav.project));
  const [section, setSection] = useState(initial.workspace);
  const [version, setVersion] = useState(0);
  const onChanged = useCallback(() => setVersion(v => v + 1), []);
  const leaveRef: WorkflowLeave = useRef(null);
  const inProject = section === "projects";
  const [team, setTeam] = useState(initial.workspace === "teams" ? initial.id ?? null : null);
  const teamRun = useRef<{ team: string; run: string } | null>(null);
  const [discussion, setDiscussion] = useState<{ run: string; at: number } | null>(null);
  useEffect(() => {
    if (link && "team" in link) {
      setSection("teams");
      setTeam(link.team);
      setDiscussion({ run: link.run, at: Date.now() });
    }
  }, [link]);
  useEffect(() => {
    if (section === "teams" || section === "projects" || section === "components") {
      writePersistentState("studio.location", { workspace: section, id: section === "teams" ? team : null });
    }
  }, [section, team]);
  const openTeam = (id: string | null) => { setDiscussion(null); setTeam(id); if (!id) setTeamTab("design"); };
  // The team list: its size and fold are remembered for the design view; showing runs folds it (a separate pane, so
  // the design view keeps its own choice), and the user can open it again there.
  const designList = usePane("studio.teams.list", 250, 190, 460);
  const runsList = usePane("studio.teams.runs-list", 250, 190, 460, true);
  const runsRef = useRef(runsList);
  runsRef.current = runsList;
  const [teamTab, setTeamTab] = useState<"design" | "runs">("design");
  const onTeamTab = useCallback((tab: "design" | "runs") => {
    setTeamTab(tab);
    if (tab === "runs" && !runsRef.current.folded) runsRef.current.setFolded(true);
  }, []);
  const teamList = teamTab === "runs" ? runsList : designList;
  const listShown = !team || !teamList.folded;
  const flowList = useListPane("studio.workflows.list");
  const pkgList = useListPane("studio.packages.list");
  const resourceList = section === "packages" ? pkgList : flowList;
  const [renamed, setRenamed] = useState<{ id: string; name: string; at: number } | null>(null);
  const teams = section === "teams";
  const [naming, setNaming] = useState(false);
  const [planning, showPlanner] = useState(false);
  const [library, setLibrary] = usePersistentState("studio.library", false);
  const [forces, setForces] = usePersistentState("studio.forces", false);
  const [forceLink, setForceLink] = useState<ForceLink>();
  const navigation = useRef(0);
  const plannerNavigation = navigation.current;
  const setPlanning = (open: boolean) => {
    if (planning && !open) navigation.current++;
    showPlanner(open);
  };
  useEffect(() => () => { navigation.current++; }, []);
  const [stores, setStores] = useState<{ default: string; stores: StoreStatus[] } | null>(null);
  // the projects of one store: never shown for another (a switch, or a fallback from a removed store)
  const [projectsOf, setProjectsOf] = useState<{ store: string; list: Project[] } | null>(null);
  const [projectsError, setProjectsError] = useState<{ store: string; text: string } | null>(null);
  const [name, setName] = useState("");
  const [settings, setSettings] = useState(false);
  const settingsButton = useRef<HTMLButtonElement>(null);
  const [workflow, setWorkflow] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const attempt = useRef<{ store: string; name: string; id: string } | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [tick, setTick] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { project, item } = nav;
  // A remembered store that is no longer listed (its file was removed) falls back to the default.
  const store = nav.store && (!stores || stores.stores.some((s) => s.name === nav.store)) ? nav.store : stores?.default ?? nav.store ?? null;
  // Reset invalidates the whole store, even if Settings was dismissed while the request was in flight.
  const activeStore = useRef(store);
  const activeProject = useRef(project);
  activeProject.current = project;
  useEffect(() => { activeStore.current = store; return () => { activeStore.current = null; }; }, [store]);
  const st = stores?.stores.find((s) => s.name === store);
  const label = store ? workspaceLabel(store) : "";
  useEffect(() => {
    let live = true; // only the latest answer counts (an older one may describe a store still being created)
    sget<{ default: string; stores: StoreStatus[] }>("/stores").then((r) => { if (live) { setStores(r); setLoadError(null); } })
      .catch((e) => { if (live) setLoadError(errText(e)); });
    return () => { live = false; };
  }, [tick]);
  /** Put a store's status from an init answer into the list now, before the list is read again. */
  const known = useCallback((s: StoreStatus) => setStores((prev) => prev && {
    ...prev, stores: [...prev.stores.filter((x) => x.name !== s.name), s].sort((a, b) => a.name.localeCompare(b.name)),
  }), []);
  // A workspace that has no file yet is set up on first use of Projects: one request at a time per tab, and the
  // server's init is idempotent and serialized, so another tab doing the same at once is harmless. An existing store
  // that is not ready (an older schema, a damaged file) is never changed without the user: Settings shows why.
  const [setup, setSetup] = useState<{ store: string; error?: string } | null>(null);
  const settingUp = useRef<string | null>(null);
  const prepare = useCallback(async (target: string) => {
    if (settingUp.current) return;
    settingUp.current = target;
    setSetup({ store: target });
    try {
      const s = await spost<StoreStatus>(`${storePath(target)}/init`);
      known(s);
      setSetup(null);
      setTick((t) => t + 1);
    } catch (e) {
      setSetup({ store: target, error: errText(e) });
    } finally { settingUp.current = null; }
  }, [known]);
  const fresh = !!st && !st.exists && !st.ready;
  useEffect(() => {
    if (inProject && fresh && st && setup?.store !== st.name) void prepare(st.name);
  }, [inProject, fresh, st?.name, setup?.store, prepare]);
  // set up meanwhile (from Settings or another tab): the old failure no longer applies
  const setupFailed = setup?.store === store && !st?.ready ? setup.error : undefined;
  useEffect(() => {
    if (!store || !st?.ready) return;
    let live = true;
    sget<{ projects: Project[] }>(`${storePath(store)}/projects`).then((r) => {
      if (live) { setProjectsOf({ store, list: r.projects }); setProjectsError(null); }
    }).catch((e) => { if (live) setProjectsError({ store, text: errText(e) }); });
    return () => { live = false; };
  }, [store, st?.ready, tick]);
  const refresh = () => setTick((t) => t + 1);
  const navigate = (next: StudioNav) => {
    setForceLink(undefined);
    navigation.current++;
    setMsg(null);
    setNaming(false);
    setPlanning(false);
    setSettings(false);
    setLibrary(false);
    setLinkedRun(null);
    if (next.item || next.project !== project || next.store !== store) setForces(false);
    if (next.project !== project) setWorkflow(null);
    if (next.store !== store) setProjectsOf(null);
    onNav(next);
  };
  const [linkedRun, setLinkedRun] = useState<{ item: string; run: string; at: number } | null>(null);
  /** Show `run` in the Designer of `item` (each request is shown, also the same run again). */
  const showRun = (next: StudioNav & { item: string }, run: string) => { navigate(next); setLinkedRun({ item: next.item, run, at: Date.now() }); };
  // the open project's Designer: a run of one of its workflows goes through its guard (its tabs and unsaved edits)
  const shownProject: ProjectGuard = useRef(null);
  useEffect(() => {
    if (!link || !("item" in link)) return;
    const start = ++navigation.current;
    const live = () => navigation.current === start;
    setSection("projects");
    sget<{ project: string }>(`${storePath(link.store)}/runs/${cap(link.run)}`).then(async ({ project: target }) => {
      if (!live()) return;
      if (target !== activeProject.current || link.store !== activeStore.current) {
        if (!(await confirmLeave("Opening the linked run", live))) return;
      } else if (shownProject.current && (await shownProject.current.run(link.item, link.run, live))) return;
      if (!live()) return;
      showRun({ store: link.store, project: target, item: link.item }, link.run);
    }).catch(e => { if (live()) setMsg({ text: errText(e), error: true }); });
    return () => { navigation.current++; };
  }, [link]);
  /** Before the open project closes (another project or workspace, a new one): unsaved task force edits and the
      Designer's unsaved tabs are only lost when the user says so. false also once `live` says a newer navigation
      came meanwhile. */
  const confirmLeave = async (what = "Opening another project", live: () => boolean = () => true) => {
    if (!(await confirmLeaveForces(what)) || !live()) return false;
    const g = shownProject.current;
    return !g || ((await g.leave(what)) && live());
  };
  /** Another project or workspace chosen by the user. */
  const leave = async (next: StudioNav) => {
    const start = navigation.current;
    if ((next.project !== project || next.store !== store) && !(await confirmLeave(undefined, () => navigation.current === start))) return;
    if (navigation.current === start) navigate(next);
  };
  const openProject = (id: string | null) => void leave({ store, project: id, item: null });
  // An Engineering team is in the workspace it names, else in the configured default store; a workspace removed
  // meanwhile leaves the default one's project list. Guard the mounted project before replacing it.
  useEffect(() => {
    if (!link || !("project" in link) || !stores?.default) return;
    const start = ++navigation.current;
    const live = () => navigation.current === start;
    setSection("projects");
    void (async () => {
      let gone: string | null = null;
      if (link.store && !stores.stores.some((s) => s.name === link.store)) {
        // the list may predate the workspace (created meanwhile in another tab)
        const fresh = await sget<{ default: string; stores: StoreStatus[] }>("/stores").catch(() => null);
        if (!live()) return;
        if (fresh) setStores(fresh);
        if (!fresh?.stores.some((s) => s.name === link.store)) gone = link.store;
      }
      const target = (!gone && link.store) || stores.default;
      const next = gone ? null : link.project || null;
      if ((next !== project || target !== store) && !(await confirmLeave(undefined, live))) return;
      if (!live()) return;
      navigate({ store: target, project: next, item: null });
      setForces(!!next);
      if (gone) setMsg({ text: `Workspace ${workspaceLabel(gone)} no longer exists`, error: true });
      else setForceLink(link);
    })();
    return () => { navigation.current++; };
  }, [link, stores?.default]);
  const newProject = async () => {
    const n = name.trim();
    if (creating || !store || !st?.ready || !n) return;
    const start = navigation.current;
    if (!(await confirmLeave("Creating a project", () => navigation.current === start))) return;
    setCreating(true);
    // A lost response can be retried against the same store receipt.
    const prev = attempt.current;
    const id = prev?.store === store && prev.name === n ? prev.id : requestId("project");
    attempt.current = { store, name: n, id };
    setMsg(null);
    try {
      const r = await spost<{ project: string; root: string }>(`${storePath(store)}/projects`, { name: n, withRoot: true, requestId: id });
      attempt.current = null;
      setName("");
      refresh();
      if (navigation.current === start) navigate({ store, project: r.project, item: r.root });
    } catch (e) {
      if (navigation.current === start) setMsg({ text: errText(e), error: true });
    } finally { setCreating(false); }
  };
  const closeSettings = () => { setSettings(false); settingsButton.current?.focus(); };
  /** After a Settings change that opens another workspace (asked first in Settings while edits are unsaved). */
  const storeChanged = (next: string, message: string, status?: StoreStatus) => {
    if (status) known(status);
    setProjectsOf(null);
    setWorkflow(null);
    navigate({ store: next, project: null, item: null });
    setMsg({ text: message });
    refresh();
  };
  const projects = projectsOf?.store === store ? projectsOf.list : null;
  const listFailed = projectsError?.store === store ? projectsError.text : undefined;
  // a failed read with something already shown (an older list) is reported beside it, and gone once a read succeeds
  const loadNote: Msg = loadError && st ? { text: loadError, error: true } : listFailed && projects ? { text: listFailed, error: true } : null;
  const selected = projects?.find((p) => p.project === project);
  const projectName = selected?.name;
  const removed = (target: string, p?: Project) => {
    if (!p) {
      setStores((prev) => prev && { ...prev, stores: prev.stores.filter((s) => s.name !== target) });
      if (activeStore.current === target && stores) {
        // An explicit principal token belongs to the removed workspace.
        setStudioToken("");
        storeChanged(stores.default, `Workspace ${workspaceLabel(target)} deleted`);
      } else refresh();
      return;
    }
    refresh();
    if (activeStore.current !== target) return;
    setProjectsOf((prev) => prev?.store === target ? { store: target, list: prev.list.filter((x) => x.project !== p.project) } : prev);
    if (activeProject.current !== p.project) return;
    setWorkflow(null);
    setLibrary(false);
    onNav({ store: target, project: null, item: null });
    setMsg({ text: `Project ${p.name} removed` });
  };
  const switchSection = async (next: Section) => {
    if (section === "packages" && !(await leaveSkillPackage())) return;
    navigation.current++;
    setSettings(false);
    setNaming(false);
    setPlanning(false);
    setDiscussion(null);
    setSection(next);
  };
  return (
    <div className="agentsys-view as-view" data-testid="as-view" data-store={store ?? ""} data-project={project ?? ""}>
      <div className="as-panel" data-testid="as-panel">
        <div className="agentsys-head as-nav" data-testid="as-nav" data-section={section}>
          <strong className="as-brand">Agent Studio</strong>
          <select aria-label="Studio section" data-testid="as-section" value={section}
            onChange={(e) => void switchSection(e.target.value as Section)}>
            <option value="projects">Projects</option>
            <optgroup label="Shared resources">
              <option value="teams">Teams</option>
              <option value="workflows">Workflows</option>
              <option value="packages">Skill packages</option>
              <option value="components">Component library</option>
            </optgroup>
          </select>
          {teams ? <>
            {team && <ListToggle shown={!teamList.folded} what="team list" onToggle={() => teamList.setFolded(!teamList.folded)} test="as-team-list" />}
            <span className="small muted as-nav-hint" title="Design teams, run tasks and review history.">{team && teamTab === "runs"
              ? "Run tasks, approve turns and review history." : "Design teams, run tasks and review history."}</span>
          </> : !inProject ? <>
            {section !== "components" && <ListToggle shown={!resourceList.folded} what={section === "packages" ? "package list" : "workflow list"}
              onToggle={() => resourceList.setFolded(!resourceList.folded)} test="as-resource-list" />}
            <span className="small muted as-nav-hint">Shared across projects</span>
          </> : <>
          <div className="as-row" data-testid="as-picker">
            {(stores?.stores.length ?? 0) > 1 && <label className="small">Workspace{" "}
              <select value={store ?? ""} onChange={(e) => void leave({ store: e.target.value, project: null, item: null })} data-testid="as-store">
                {(stores?.stores ?? []).map((s) => <option key={s.name} value={s.name}>{workspaceLabel(s.name)}{s.default && s.name !== "default" ? " (default)" : ""}</option>)}
              </select>
            </label>}
            <label className="small" data-testid="as-projects">Project{" "}
              <select aria-label="Open project" value={project ?? ""} disabled={!projects?.length} onChange={(e) => openProject(e.target.value || null)} data-testid="as-picker-project">
                <option value="">{projects?.length === 0 ? "No project yet." : "Open project…"}</option>
                {projects?.map((p) => <option key={p.project} value={p.project} data-testid="as-project" data-name={p.name} data-project={p.project}>{p.name}</option>)}
              </select>
            </label>
            <button className="btn small" disabled={!st?.ready || creating} aria-expanded={naming} onClick={() => { setSettings(false); setPlanning(false); setNaming(!naming); }} data-testid="as-project-new">New project</button>
            <button className="btn small as-two-line" disabled={!st?.ready} aria-expanded={planning} onClick={() => { setSettings(false); setNaming(false); setPlanning(!planning); }}
              data-testid="as-project-agent" title="Describe a project in your own words: an agent asks what is unclear, then plans its workflows for you to review and create"
              aria-label="New Project / Agent"><span>New Project</span><span>Agent</span></button>
          </div>
          {projectName && <nav className="ncv-seg" aria-label="Project views">
            <button className="btn small" aria-pressed={!forces && !library && !!workflow} disabled={!workflow} data-testid="as-tab-designer"
              onClick={() => navigate({ store, project, item: workflow })}>Designer</button>
            <button className="btn small" aria-pressed={!forces && (library || !workflow)} data-testid="as-tab-library" title="Library of this project only"
              onClick={() => { navigation.current++; setPlanning(false); setSettings(false); setNaming(false); setForces(false); setLibrary(true); }}>Library</button>
            <button className="btn small" aria-pressed={forces} data-testid="as-tab-forces" title="Teams of agents that plan and work on a mission together"
              onClick={() => { navigation.current++; setPlanning(false); setSettings(false); setNaming(false); setForces(true); }}>Task Forces</button>
          </nav>}
          <button ref={settingsButton} className="btn small" disabled={!stores} aria-expanded={settings} aria-controls="studio-settings"
            onClick={() => { setNaming(false); setPlanning(false); setSettings(!settings); }} data-testid="as-settings">Settings</button>
          </>}
        </div>
        {naming && <form className="as-row as-project-form" onSubmit={(e) => { e.preventDefault(); void newProject(); }} onKeyDown={(e) => { if (e.key === "Escape") setNaming(false); }}>
          <label>Project name <input autoFocus disabled={creating} value={name} onChange={(e) => setName(e.target.value)} aria-label="New project name" data-testid="as-new-project" /></label>
          <button className="btn small primary" disabled={creating || !name.trim()} data-testid="as-new-project-go">Create</button>
          <button type="button" className="btn small" onClick={() => setNaming(false)}>Close</button>
        </form>}
        {planning && inProject && store && st?.ready && <StudioProjectAgent key={store} store={store} onClose={() => setPlanning(false)}
          onCreated={async (c) => {
            if (activeStore.current !== store) return;
            refresh();
            if (navigation.current !== plannerNavigation) return;
            if (!(await confirmLeave("Opening the new project", () => navigation.current === plannerNavigation))) {
              if (navigation.current === plannerNavigation) setMsg({ text: `Project ${c.name} created: open it from the conversation or the project picker` });
              return;
            }
            if (navigation.current !== plannerNavigation) return;
            navigate({ store, project: c.project, item: c.first });
            setMsg({ text: `Project ${c.name} created with ${c.workflows.length} workflow${c.workflows.length === 1 ? "" : "s"}` });
          }}
          onOpen={(id) => { refresh(); openProject(id); }} />}
        {settings && <StudioSettings key={store} dirtyForces={forceDirty} confirmLeave={confirmLeave} st={st} names={stores?.stores.filter((s) => s.exists).map((s) => s.name) ?? []} onKnown={known} onListChanged={refresh} creating={creating} onClose={closeSettings} onChange={storeChanged}
          selected={selected} empty={projects?.length === 0 && !listFailed} onRemoved={removed}
          onReset={(target, status) => {
            known(status);
            if (activeStore.current === target) storeChanged(target, `${workspaceLabel(target)} was reset`);
          }} />}
        {inProject && <Status msg={msg ?? loadNote} />}
      </div>
      {teams && <section className="as-teams" aria-label="Teams" data-testid="as-teams" data-list={listShown ? "shown" : "folded"} data-tab={team ? teamTab : ""}>
        {listShown && <div className="as-list-pane" style={{ inlineSize: teamList.size }} data-testid="as-team-pane">
          <AgentSystemsPanel active={team} version={version} onOpen={openTeam}
            onRenamed={(id, name) => setRenamed({ id, name, at: Date.now() })} />
        </div>}
        {team && <Splitter dir="x" side="before" pane={teamList} label="team list" testId="as-team-splitter" keyboard />}
        {team ? <AgentSystemView studioRun={teamRun} openRun={discussion} id={team} machines={machines} onOpenSystem={openTeam} renamed={renamed}
          onTab={onTeamTab} onChanged={onChanged} onDeleted={() => { openTeam(null); onChanged(); }} />
          : <div className="agentsys-empty as-start"><strong>Teams</strong>Select a team to design, deploy or review runs, or create one from a template.</div>}
      </section>}
      <SharedResources section={section} flowList={flowList} pkgList={pkgList} select={setSection}
        initial={initial} version={version} onChanged={onChanged} leaveRef={leaveRef} />
      <div className="as-keep" hidden={!inProject}>
      {store && project && projectName
        ? <StudioProject key={`${store}|${project}`} shown={inProject && !hidden} navigation={navigation} store={store} project={project} projectName={projectName} item={item} library={library} forces={forces} onWorkflow={setWorkflow} onLibrary={setLibrary}
            linkedRun={linkedRun && linkedRun.item === item ? linkedRun : undefined} guarded={shownProject} forceLink={forceLink}
            onSelect={(id) => navigate({ store, project, item: id })} onMissing={() => navigate({ store, project: null, item: null })}
            onOpenRun={(id, run) => showRun({ store, project, item: id }, run)}
            onImported={(id) => { refresh(); openProject(id); }} onMsg={setMsg} />
        : <div className="agentsys-empty as-start" data-testid="as-empty">
            {loadError && !st ? <>
              <strong>Agent Studio could not open your workspaces</strong>
              <span className="muted" role="alert" data-testid="as-load-error">{loadError}</span>
              <button className="btn primary" data-testid="as-load-retry" onClick={refresh}>Try again</button>
            </> : !st ? <span data-testid="as-loading">Opening your workspace…</span> : setupFailed ? <>
              <strong>{label} could not be set up</strong>
              <span className="muted" role="alert" data-testid="as-setup-error">{setupFailed}</span>
              <div className="as-row">
                <button className="btn primary" data-testid="as-setup-retry" onClick={() => void prepare(st.name)}>Try again</button>
                <button className="btn" data-testid="as-setup" onClick={() => setSettings(true)}>Open settings</button>
              </div>
            </> : !st.ready && (fresh || setup?.store === st.name) ? <span data-testid="as-preparing">Setting up {label}…</span> : !st.ready ? <>
              <strong>{label} needs an update</strong>
              <span className="muted">This workspace was made by an older version or cannot be opened. Settings shows why and can update it.</span>
              <button className="btn primary" data-testid="as-setup" onClick={() => setSettings(true)}>Open settings</button>
            </> : !projects && listFailed ? <>
              <strong>The projects of {label} could not be read</strong>
              <span className="muted" role="alert" data-testid="as-projects-error">{listFailed}</span>
              <button className="btn primary" data-testid="as-projects-retry" onClick={refresh}>Try again</button>
            </> : !projects ? <span data-testid="as-opening">Opening {label}…</span> : <>
              <strong>{projects.length ? "Open a project" : "Start your first project"}</strong>
              <span className="muted">{projects.length ? "Choose a project above, or start a new one with a blank workflow." : "A project holds your workflows and their components. It starts with a blank workflow."}</span>
              <span className="small muted">Open or create a project to see Task Forces. Each project has its own worker templates, teams and missions.</span>
              <div className="as-row">
                <button className="btn primary" disabled={creating} data-testid="as-start-project" onClick={() => { setSettings(false); setPlanning(false); setNaming(true); }}>New project</button>
                <button className="btn as-two-line" data-testid="as-start-project-agent" aria-label="New Project / Agent" title="Describe a project in your own words and let an agent plan its workflows"
                  onClick={() => { setSettings(false); setNaming(false); setPlanning(true); }}><span>New Project</span><span>Agent</span></button>
              </div>
            </>}
            <span className="muted small">Teams, Workflows, Skill packages and the Component library are shared by every workspace.</span>
            <button className="btn" onClick={() => void switchSection("teams")}>Open Teams</button>
          </div>}
      </div>
    </div>
  );
}

/** The shared host uses raw workflow/package IDs, never project definitions or store credentials.
 * Keep the workflow working copy through round trips; package drafts have their own leave guard. */
function SharedResources({ section, flowList, pkgList, select, version, onChanged, initial, leaveRef }: SharedProps & {
  initial: Location;
  section: Section; flowList: Pane; pkgList: Pane; select: (next: Section) => void;
}) {
  const [flow, setFlow] = useState(initial.workspace === "workflows" ? initial.id ?? null : null);
  const [pkg, setPkg] = useState(initial.workspace === "packages" ? initial.id ?? null : null);
  const [generation, setGeneration] = useState(0);
  const workflows = section === "workflows", packages = section === "packages";
  useEffect(() => {
    if (workflows || packages) writePersistentState("studio.location", { workspace: section, id: workflows ? flow : pkg });
  }, [section, workflows, packages, flow, pkg]);
  const openFlow = (id: string) => {
    const open = () => { setFlow(id); select("workflows"); };
    if (flow && flow !== id) leaveWorkflow(leaveRef, open); else open();
  };
  useEffect(() => {
    const open = (e: Event) => {
      const id = (e as CustomEvent<{ id: string }>).detail?.id;
      if (id?.startsWith("skp:")) { setPkg(id.slice(4)); select("packages"); }
    };
    window.addEventListener("waw:open-skill-package", open);
    return () => window.removeEventListener("waw:open-skill-package", open);
  }, [select]);
  const closePackage = () => { setPkg(null); pkgList.setFolded(false); };
  const libraryChanged = () => {
    // Adoption can advance a workflow head. Reopen clean editors against the new head;
    // dirty copies keep their own revision and the server's conflict checks.
    if (!leaveRef.current?.dirty()) setGeneration((n) => n + 1);
    onChanged();
  };
  return <>
    {section === "components" && <section className="as-keep" aria-label="Shared component library" data-testid="as-shared-library">
      <LibraryView onOpenWorkflow={openFlow} onOpenCaller={(c) => openFlow(c.workflow)} onChanged={libraryChanged} />
    </section>}
    {packages && <section className="as-resources" aria-label="Shared Skill packages" data-testid="as-packages">
      {(!pkg || !pkgList.folded) && <div className="as-list-pane" style={{ inlineSize: pkgList.size }} data-testid="as-package-pane">
        <SkillPackagesList active={pkg ? `skp:${pkg}` : null} version={version} onOpen={setPkg}
          onDeleted={(id) => { if (id === pkg) closePackage(); onChanged(); }} />
      </div>}
      {pkg && <Splitter dir="x" side="before" pane={pkgList} label="package list" testId="as-package-splitter" keyboard />}
      {pkg ? <SkillPackageEditor key={pkg} target={pkg} onOpen={setPkg} onChanged={onChanged} onClosed={closePackage}
        onReturn={(to) => { if (to.startsWith("wf:")) openFlow(to.slice(3)); }} />
        : <div className="agentsys-empty as-start"><strong>Skill packages</strong>Open a draft, create a package or import one from the list.</div>}
    </section>}
    <section className="as-resources" hidden={!workflows} aria-label="Shared workflows" data-testid="as-workflows">
      {/* The list also receives the composition editor's open-workflow events, even when folded. */}
      {workflows && <div className="as-workflow-list as-list-pane" style={{ inlineSize: flowList.size }} hidden={!!flow && flowList.folded} data-testid="as-workflow-pane">
        <WorkflowsList active={flow ? `wf:${flow}` : null} version={version} onOpen={openFlow} />
      </div>}
      {workflows && flow && <Splitter dir="x" side="before" pane={flowList} label="workflow list" testId="as-workflow-splitter" keyboard />}
      {flow ? <div className="wfx-keep" data-testid="wf-keep" data-shown={workflows}>
        <WorkflowView key={`${flow}:${generation}`} id={flow} shown={workflows} leaveRef={leaveRef} onChanged={onChanged}
          onDeleted={() => { setFlow(null); flowList.setFolded(false); onChanged(); }} /></div>
        : <div className="agentsys-empty as-start"><strong>Workflows</strong>Open a workflow or use the list to add, import or create one.</div>}
    </section>
  </>;
}

function StudioSettings({ st, names, creating, onClose, onChange, onReset, onKnown, onListChanged, selected, empty, onRemoved, dirtyForces, confirmLeave }: {
  selected?: Project; empty: boolean; onRemoved: (store: string, project?: Project) => void;
  /** asks before what closes the open project discards unsaved task force or Designer edits */
  confirmLeave: (what: string) => Promise<boolean>;
  /** whether the open project's Task Forces Designer has unsaved edits (a change that closes the project asks first) */
  dirtyForces: () => boolean;
  st?: StoreStatus; names: string[]; creating: boolean; onClose: () => void; onChange: (store: string, message: string, status?: StoreStatus) => void;
  onReset: (store: string, status: StoreStatus) => void; onKnown: (status: StoreStatus) => void; onListChanged: () => void;
}) {
  const [name, setName] = useState("");
  const [token, setToken] = useState(studioToken);
  const [principal, setPrincipal] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const store = st?.name;
  const label = store ? workspaceLabel(store) : "";
  useEffect(() => {
    if (!store || !st?.ready) return;
    let live = true;
    sget<{ principal: string }>(`${storePath(store)}/whoami`).then((r) => { if (live) setPrincipal(r.principal); })
      .catch((e) => { if (live) setMsg({ text: errText(e), error: true }); });
    return () => { live = false; };
  }, [store, st?.ready]);
  const save = async (target: string, reset = false) => {
    if (!target || busy || creating) return;
    const what = workspaceLabel(target);
    // a store named "personal" is not the Personal workspace: say so where it is reset
    const apart = target === "personal" ? " Your Personal workspace is not touched." : "";
    const lost = dirtyForces() && target === store ? " Unsaved task force changes are discarded." : "";
    if (reset && !(await confirmAction({ title: `Reset the workspace ${what}?`, message: `Delete every project, component, revision and run in the workspace ${what} and start it again empty. Other workspaces are not touched.${apart}${lost}`, confirmLabel: `Reset ${what}` }))) return;
    if (!reset && !(await confirmLeave(`Opening the workspace ${what}`))) return;
    setBusy(true);
    setMsg(null);
    try {
      if (reset) {
        onReset(target, await spost<StoreStatus>(`${storePath(target)}/reset`, { confirm: target }));
      } else {
        const s = await spost<StoreStatus>(`${storePath(target)}/init`);
        onKnown(s);
        if (mounted.current) onChange(target, `${what} is ready`, s);
      }
    } catch (e) { setMsg({ text: errText(e), error: true }); }
    finally { setBusy(false); }
  };
  const remove = async (project?: Project) => {
    if (!st?.ready || busy || creating) return;
    const what = project ? `project “${project.name}”` : `workspace “${label}”`;
    const lost = dirtyForces() ? " Unsaved task force changes are discarded." : "";
    if (!(await confirmAction({ title: project ? `Remove ${what}?` : `Delete ${what}?`, confirmLabel: project ? "Remove project" : "Delete workspace",
      message: project ? `Everyone will lose access to this project, its components and runs in ${label}. Unsaved edits will be lost. Its records stay in the workspace until reset or removal. This cannot be undone.${lost}`
        : `Permanently delete this workspace${empty ? "" : " with all its projects, components, revisions and runs"}, and the records of removed projects. Unsaved edits will be lost. Other workspaces and your folders are not touched. This cannot be undone.${lost}`,
      typeToConfirm: project ? undefined : st.name }))) return;
    if (!mounted.current) return;
    setBusy(true);
    setMsg(null);
    try {
      const base = storePath(st.name);
      if (project) await spost(`${base}/projects/${cap(project.project)}/remove`, { confirm: project.project });
      else await spost(`${base}/remove`, { confirm: st.name, store: st.store, withProjects: true });
      onRemoved(st.name, project);
    } catch (e) {
      onListChanged();
      setMsg({ text: e instanceof ApiError ? e.message : errText(e), error: true });
    } finally { setBusy(false); }
  };
  /** A new workspace only: a name already taken (listed, or made since the list was read, even by another tab at the
      same moment) is refused by the server and never opened or upgraded under the name of a new one. */
  const create = async () => {
    const target = name.trim();
    if (!target || busy || creating) return;
    const problem = newWorkspaceProblem(target, names);
    if (problem) { setMsg({ text: problem, error: true }); return; }
    if (!(await confirmLeave(`Creating the workspace ${workspaceLabel(target)}`))) return;
    setBusy(true);
    setMsg(null);
    try {
      const s = await spost<StoreStatus>(`${storePath(target)}/init`, { create: true });
      // Settings closed meanwhile: the picker still lists it, but the user stays where they are
      onKnown(s);
      if (!mounted.current) return;
      setName("");
      onChange(target, `Workspace ${workspaceLabel(target)} created`, s);
    } catch (e) {
      if (e instanceof ApiError && e.code === "store_exists") onListChanged(); // the picker offers it, no switch
      if (mounted.current) setMsg({ text: !(e instanceof ApiError) ? errText(e) : e.code === "bad_store_name" ? WORKSPACE_NAME_RULE
        : e.code === "store_exists" ? newWorkspaceProblem(target, [target]) ?? errText(e) : errText(e), error: true });
    } finally { setBusy(false); }
  };
  return (
    <section className="as-settings" id="studio-settings" role="region" aria-label="Studio settings" data-testid="as-settings-panel"
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className="as-row"><strong>Studio settings</strong><button className="btn small" autoFocus onClick={onClose} data-testid="as-settings-close">Close</button></div>
      {st && <>
        <strong>Workspace · {label}</strong>
        <div className="small muted" data-testid="as-workspace-state" data-ready={st.ready ? "true" : "false"}>
          {st.ready ? "Ready" : st.exists ? "Needs an update before it can open" : "Not set up yet"}</div>
        {!st.ready && <button className="btn primary" disabled={busy || creating} onClick={() => void save(st.name)} data-testid="as-init">{st.exists ? `Update ${label}` : `Set up ${label}`}</button>}
        {st.ready && selected?.capabilities.includes("admin") && <div className="as-row">
          <span className="small">Project · {selected.name}</span>
          <button className="btn small danger" disabled={busy || creating} onClick={() => void remove(selected)} data-testid="as-remove-project">Remove project…</button>
        </div>}
        {st.ready && !st.default && principal === "local-owner" && <div className="as-row">
          <span className="small muted">{empty ? "Delete this workspace" : "Delete this workspace and all its projects"}</span>
          <button className="btn small danger" disabled={busy || creating} onClick={() => void remove()} data-testid="as-remove-store">Delete workspace…</button>
        </div>}
      </>}
      <form className="as-block" onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <label className="small">New workspace <input value={name} onChange={(e) => setName(e.target.value)} placeholder="name, e.g. team-notes" aria-label="New workspace name" data-testid="as-new-store" /></label>
        <span className="small muted">Lowercase letters, digits, - and _ (at most 48). Each workspace has its own projects, runs and people.</span>
        <button className="btn small" disabled={busy || creating || !name.trim()} data-testid="as-new-store-go">Create workspace</button>
      </form>
      {st?.ready && <>
        <strong data-testid="as-whoami">Acting as {principal || "—"}</strong>
        <form className="as-block" onSubmit={(e) => {
          e.preventDefault();
          if (token === studioToken()) return;
          void confirmLeave("Changing the principal").then((ok) => {
            if (!ok || !mounted.current) return;
            setStudioToken(token);
            onChange(st.name, "Studio principal changed");
          });
        }}>
          <label className="small">Principal token <input type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" aria-label="Studio principal token" data-testid="as-token" /></label>
          <span className="small muted">Leave blank to act as the workspace owner. Applying a change closes the current project.</span>
          <button className="btn small" disabled={busy || token === studioToken()} data-testid="as-token-apply">Apply token</button>
        </form>
        <div className="as-row"><span className="small muted">Delete all projects in {label}</span><button className="btn small danger" disabled={busy || creating} onClick={() => void save(st.name, true)} data-testid="as-reset">Reset workspace…</button></div>
      </>}
      {st && <details className="small as-advanced" data-testid="as-advanced">
        <summary>Advanced</summary>
        <div className="muted" data-testid="as-store-status" data-ready={st.ready ? "true" : "false"}>
          Store <code>{st.name}</code> · database <code>agent-studio/{st.name}.sqlite3</code> in the state directory
          {st.ready ? ` · ready · schema ${st.schema} · ${short(st.store ?? "")}` : ` · ${st.problem ?? "not initialized"}`}
        </div>
      </details>}
      <Status msg={msg} test="as-settings-msg" />
    </section>
  );
}

/** What Studio asks the open project's Designer before it shows a run there or opens another project. */
type ProjectGuard = React.MutableRefObject<{
  /** true: handled (shown in the tab that edits the run's workflow, or declined); false: Studio opens `definition` */
  run: (definition: string, run: string, live: () => boolean) => Promise<boolean>;
  leave: (what: string) => Promise<boolean>;
} | null>;

function StudioProject({ shown, store, project, projectName, item, library, forces, forceLink, onWorkflow, onLibrary, onSelect, onMissing, onImported, onMsg, onOpenRun, linkedRun, navigation, guarded }: {
  forceLink?: ForceLink;
  linkedRun?: { run: string; at: number }; forces: boolean; guarded: ProjectGuard;
  /** Studio's navigation count: a run lookup answered after another navigation is dropped */
  navigation: React.MutableRefObject<number>;
  /** open a run of a workflow of this project in its Designer */
  onOpenRun: (definition: string, run: string) => void;
  shown: boolean;
  store: string; project: string; projectName: string; item: string | null; library: boolean; onSelect: (id: string) => void;
  onWorkflow: (id: string | null) => void; onLibrary: (show: boolean) => void; onMissing: () => void; onImported: (id: string) => void; onMsg: (msg: Msg) => void;
}) {
  const [items, setItems] = useState<Item[] | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useCategoryWrites(store, project, reload);

  useEffect(() => {
    // a reload keeps the list (and the open editor) until the new one arrives
    let live = true;
    sget<{ definitions: Item[] }>(`${storePath(store)}/projects/${cap(project)}/catalog`).then((r) => { if (live) setItems(r.definitions); }).catch((e) => {
      if (!live) return;
      onMsg({ text: errText(e), error: true });
      // a remembered project that is gone (a reset store): back to the picker
      if (e instanceof ApiError && e.status === 404) onMissing();
    });
    return () => { live = false; };
  }, [store, project, tick]);
  const flows = items?.filter((i) => i.kind === "workflow" && !i.archived);
  const starter = flows?.find((i) => i.name === projectName) ?? flows?.[0];
  const sel = item ? items?.find((i) => i.definition === item) : starter;
  // Keep the last editor on each side mounted. Only selecting another definition replaces its editor.
  const [flow, setFlow] = useState<string | null>(null);
  const [component, setComponent] = useState<string | null>(null);
  const [catalog, setCatalog] = usePersistentState("studio.catalog", false);
  const flowItem = sel?.kind === "workflow" ? sel : items?.find((i) => i.definition === flow) ?? starter;
  const [designRequest, setDesignRequest] = useState<{ definition: string }>();
  const editing = sel && sel.kind !== "workflow" ? sel : items?.find((i) => i.definition === component);
  const inLibrary = library || !flowItem || !!(sel && sel.kind !== "workflow");
  const inDesigner = !forces && !inLibrary;
  const [forcesSeen, setForcesSeen] = useState(forces);
  useEffect(() => { if (forces) setForcesSeen(true); }, [forces]);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  /** A task force attempt's run: the workflow whose revision it runs opens in the Designer at that run, unless the
      user went elsewhere (Studio navigation, another panel tab or mission) before the run was found. */
  const runAsk = useRef(0);
  const cancelRun = useCallback(() => { runAsk.current++; }, []);
  const openTemplateWorkflow = async (revision: string) => {
    const n = ++navigation.current, ask = ++runAsk.current;
    const owner = items?.find((i) => i.kind === "workflow" && i.revisions.some((r) => r.revision === revision));
    if (!owner) {
      reload();
      onMsg({ text: "Refreshing project workflows. Try again or check the workflow in the project Library.", error: true });
      return;
    }
    const current = () => navigation.current === n && runAsk.current === ask;
    const choice = flowItem && guard.current ? await guard.current.open(owner.definition, { live: current }) : "replace";
    if (choice === "cancel" || !current()) return;
    setDesignRequest({ definition: owner.definition });
    select(choice === "shown" && flowItem ? flowItem.definition : owner.definition);
  };
  // hidden (another Studio section, or Studio left and kept mounted for unsaved edits): a late lookup never navigates
  useEffect(() => { if (!shown) cancelRun(); }, [shown, cancelRun]);
  const openRun = useCallback((run: string) => {
    const n = ++navigation.current, ask = ++runAsk.current;
    const current = () => n === navigation.current && ask === runAsk.current;
    sget<{ revision: string }>(`${storePath(store)}/runs/${cap(run)}`).then(async ({ revision }) => {
      if (!current()) return;
      const owner = itemsRef.current?.find((i) => i.kind === "workflow" && i.revisions.some((r) => r.revision === revision));
      if (!owner) { onMsg({ text: "The workflow of that run is not in this project's components (it may be archived or hidden from you).", error: true }); return; }
      if (!(await runIn.current(owner.definition, run, current)) && current()) onOpenRun(owner.definition, run);
    }).catch((e) => { if (current()) onMsg({ text: errText(e), error: true }); });
  }, [store, navigation, onOpenRun, onMsg]);
  // Refresh the choices for task force pins when a revision is added or archived.
  const revisionsKey = (items ?? []).filter((i) => i.kind === "role" || i.kind === "workflow" || i.kind === "source")
    .map((i) => `${i.definition}:${i.archived ? "a" : ""}${i.revisions.length}`).join(",");
  useEffect(() => {
    if (!sel) return;
    if (sel.kind === "workflow") setFlow(sel.definition);
    else { setComponent(sel.definition); onLibrary(true); }
  }, [sel?.definition, sel?.kind, onLibrary]);
  useEffect(() => { onWorkflow(flowItem?.definition ?? null); }, [flowItem?.definition, onWorkflow]);
  const select = (id: string, kind = "workflow") => {
    setCatalog(false);
    onSelect(id);
    if (kind !== "workflow") onLibrary(true);
  };
  // a workflow opened from the library goes through the Designer's guard, as its own Open… does: a workflow open in
  // one of its tabs is shown there, another one replaces it after a confirmation when unsaved changes would be lost
  const guard = useRef<DesignerGuard | undefined>(undefined);
  const open = (id: string, kind = "workflow") => {
    const g = guard.current;
    if (kind !== "workflow" || !g || !flowItem) { select(id, kind); return; }
    void g.open(id).then((c) => { if (c !== "cancel") select(c === "shown" ? flowItem.definition : id); });
  };
  // a run of `definition`: shown in the Designer's tab that edits it (the Designer comes to the front); false: no
  // such tab, and the user agreed to lose what replacing the Designer discards (the caller opens the workflow)
  const runIn = useRef<(definition: string, run: string, live: () => boolean) => Promise<boolean>>(async () => false);
  runIn.current = async (definition, run, live) => {
    const g = guard.current, root = flowItem;
    if (!g || !root) return false;
    const c = await g.open(definition, { run, live });
    if (c === "shown" && live()) select(root.definition);
    return c !== "replace";
  };
  useEffect(() => {
    guarded.current = { run: (d, r, live) => runIn.current(d, r, live), leave: (what) => guard.current?.leave(what) ?? Promise.resolve(true) };
    return () => { guarded.current = null; };
  }, [guarded]);
  const lastFocus = useRef<HTMLElement | null>(null);
  const comps = usePane("studio.project.components", 220, 170, 420);
  useEffect(() => {
    if (inLibrary && !forces && !catalog && lastFocus.current?.isConnected) lastFocus.current.focus({ preventScroll: true });
  }, [inLibrary, forces, catalog]);
  if (!items) return <div className="agentsys-empty muted">Opening project…</div>;
  return <>
    {flowItem && <div className="as-keep" hidden={!inDesigner} data-testid="as-designer-slot" data-shown={shown && inDesigner}>
      <StudioDesigner key={flowItem.definition} store={store} project={project} projectName={projectName} item={flowItem} items={items} onChanged={reload} onOpen={select} guard={guard} shown={shown && inDesigner} linkedRun={linkedRun} designRequest={designRequest} />
    </div>}
    {(forces || forcesSeen) && <div className="as-keep" hidden={!forces} data-testid="as-forces-slot" data-shown={shown && forces}>
      <ForcePanel store={store} project={project} link={forceLink} shown={shown && forces} revisions={revisionsKey} onChanged={reload} onOpenRun={openRun} onCancelRun={cancelRun} onOpenWorkflow={openTemplateWorkflow} />
    </div>}
    <section hidden={forces || !inLibrary} aria-label="Project library" className="as-keep" data-testid="as-library-space">
      <div className="agentsys-head as-library-head" role="group" aria-label="Library views">
        <strong>Project Library</strong>
        <button className="btn small" aria-pressed={!catalog} onClick={() => setCatalog(false)} data-testid="as-library-components">Components</button>
        <button className="btn small" aria-pressed={catalog} onClick={() => setCatalog(true)} data-testid="as-library-catalog">Catalog</button>
        <span className="small muted">{catalog ? "Search revisions, inspect callers and manage archives" : "Create and edit reusable definitions"}</span>
      </div>
      <div className="as-body" hidden={catalog}>
        {!comps.folded && <Components paneSize={comps.size} store={store} project={project} items={items} sel={editing?.definition ?? null} onSel={open} onChanged={reload} onMsg={onMsg} onImported={onImported} />}
        <Splitter dir="x" side="before" pane={comps} label="component list" testId="as-components-splitter" keyboard />
        <div className="as-main" onFocusCapture={(e) => { lastFocus.current = e.target; }}>
          {editing ? <ComponentEditor key={editing.definition} store={store} project={project} item={editing} items={items} onChanged={reload} />
            : <div className="agentsys-empty as-start"><strong>{flowItem ? "Choose a component" : "Create your first definition"}</strong>
              <span>Select or create a component on the left. Workflows open in Designer.</span></div>}
        </div>
      </div>
      {catalog && <StudioLibrary store={store} project={project} onChanged={reload} onOpen={open} />}
    </section>
  </>;
}

function Components({ paneSize, store, project, items, sel, onSel, onChanged, onMsg, onImported }: { paneSize: number; store: string; project: string; items: Item[] | null; sel: string | null; onSel: (id: string, kind: Kind) => void; onChanged: () => void; onMsg: (m: Msg) => void; onImported: (project: string) => void }) {
  const [kind, setKind] = useState<Kind>("workflow");
  const [name, setName] = useState("");
  const create = async () => {
    try {
      const d = await spost<Draft>(`${storePath(store)}/drafts`, { project, kind, name: name.trim(), requestId: requestId("new") });
      setName(""); onChanged(); onSel(d.definition, kind);
      // The Designer already shows the new draft. A second banner changes the pan limits on return.
      if (kind !== "workflow") onMsg({ text: `${kind} ${d.name} created as a draft` });
    } catch (e) { onMsg({ text: errText(e), error: true }); }
  };
  return (
    <div className="as-components" style={{ inlineSize: paneSize }} data-testid="as-components">
      <strong className="small">New component</strong>
      <form className="as-new" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void create(); }}>
        <select value={kind} onChange={(e) => setKind(e.target.value as Kind)} aria-label="Component kind" data-testid="as-new-kind">
          {KINDS.map((k) => <option key={k} value={k}>{k === "agentsmd" ? "AGENTS.md" : k}</option>)}
        </select>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "type" ? "TypeName" : "name"} aria-label="Component name" data-testid="as-new-name" />
        <button className="btn small" disabled={!name.trim()} data-testid="as-new-go">Create</button>
      </form>
      <DefinitionList store={store} project={project} items={items ?? []} sel={sel} onSel={onSel} onMsg={onMsg} />
      <ProjectPanel store={store} project={project} onImported={onImported} />
    </div>
  );
}
