/* A project's Task Forces (Projects → Task Forces): the panel reads the project's catalog of templates and forces, its
   missions and the open mission, and gives them to the Designer (templates, pools, launch), the Board (missions and
   their tasks) and Insights. Each change has its own requestId (kept while the same body is retried, so a lost
   answer is not applied twice). Reads of one resource never overlap: polling waits for the previous read, and an
   answer older than a later change of that resource is dropped. The Designer stays mounted, so its unsaved edits
   survive tab switches, polls and re-reads (a re-read while it has edits only refreshes the roles and workflows). */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../../api";
import { usePersistentState } from "../../persist";
import { requestId, sget, spost } from "../agentStudioApi";
import { errText } from "./common";
import {
  ACTIVE, type Action, type Catalog, type Force, type ForceProps, type Mission, type Spec, type Summary, type Template,
  STALE_GENERATION, clearForceDirty, forceDirty, forcePath, missionPath, missionsPath,
} from "./forceApi";
import { ForceDesigner } from "./ForceDesigner";
import { ForceIdeas } from "./ForceIdeas";
import { ForceBoard } from "./ForceBoard";
import { ForceInsights } from "./ForceInsights";
import { ForceValidate } from "./ForceValidate";
import "./ForcePanel.css";

type Tab = "design" | "board" | "insights" | "validate";
const TABS: { id: Tab; label: string; hint: string }[] = [
  { id: "design", label: "Designer", hint: "Build a team, discuss an idea or launch a mission" },
  { id: "board", label: "Board", hint: "Missions, their tasks and what each worker did" },
  { id: "insights", label: "Insights", hint: "How missions and workers went over time" },
  { id: "validate", label: "Validate", hint: "Check a task force against real cases and let an agent fix the gaps in a candidate copy" },
];
const POLL_MS = 2000;
type Problem = { text: string; retry?: () => void; retryLabel?: string } | null;

/** One request id per kind of change while the same body is sent again (a retry after a lost answer). */
function useRequestIds() {
  const last = useRef<Record<string, { body: string; id: string }>>({});
  return useCallback((kind: string, body: unknown) => {
    const key = JSON.stringify(body);
    const entry = last.current[kind]?.body === key ? last.current[kind] : { body: key, id: requestId(`force-${kind}`) };
    last.current[kind] = entry;
    return { id: entry.id, done: () => { if (last.current[kind] === entry) delete last.current[kind]; } };
  }, []);
}

/** At most one read per key at a time: a read asked for meanwhile runs once after it (never in parallel). */
function useSerial() {
  const flights = useRef(new Map<string, { p: Promise<void>; again: boolean }>());
  return useCallback((key: string, fn: () => Promise<void>): Promise<void> => {
    const busy = flights.current.get(key);
    if (busy) { busy.again = true; return busy.p; }
    const f = { p: Promise.resolve(), again: false };
    f.p = (async () => {
      try { do { f.again = false; await fn(); } while (f.again); } finally { flights.current.delete(key); }
    })();
    flights.current.set(key, f);
    return f.p;
  }, []);
}

const summaryOf = (m: Mission): Summary => ({ id: m.id, objective: m.objective, status: m.status, created: m.created, updated: m.updated, forceName: m.snapshot.force.name });

export function ForcePanel({ store, project, link, shown, revisions, onChanged, onOpenRun, onCancelRun, onOpenWorkflow }: {
  link?: { force?: string };
  store: string; project: string; shown: boolean;
  /** changes whenever the project's components or their revisions change (the roles and workflows are read again) */
  revisions: string;
  /** the project's components changed (the starter made roles and workflows) */
  onChanged: () => void;
  onOpenRun: (run: string) => void;
  onOpenWorkflow: (revision: string) => void;
  /** forget a run being looked up for onOpenRun (the user went elsewhere in the panel) */
  onCancelRun: () => void;
}) {
  const base = forcePath(store, project);
  const [tab, setTab] = usePersistentState<Tab>(`studio.forces.tab.${store}|${project}`, "design");
  useEffect(() => { if (link) setTab("design"); }, [link]);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [missions, setMissions] = useState<Summary[]>([]);
  const [missionId, setMissionId] = useState<string | null>(null);
  const [mission, setMission] = useState<Mission | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const ids = useRequestIds();
  const serial = useSerial();
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; clearForceDirty(); }; }, []);
  const selected = useRef<string | null>(null);
  selected.current = missionId;
  // a change bumps its resource: a read that started before it is older than what the change returned
  const epoch = useRef({ catalog: 0, list: 0, mission: new Map<string, number>() });
  const missionEpoch = (id: string) => epoch.current.mission.get(id) ?? 0;
  const bumpMission = (id: string) => epoch.current.mission.set(id, missionEpoch(id) + 1);
  const generation = useRef(0);
  generation.current = catalog?.generation ?? 0;

  /** Read the catalog. `full`: replace it even with unsaved edits (an explicit reload); otherwise, while the Designer
      has edits, refresh the available revisions and keep the saved catalog the edits were based on. */
  // what a queued read was asked for (a read that runs after a busy one does what every caller asked for)
  const want = useRef(new Map<string, { full: boolean; report: boolean }>());
  const ask = (key: string, full: boolean, report: boolean) => {
    const w = want.current.get(key);
    want.current.set(key, { full: full || !!w?.full, report: report || !!w?.report });
  };
  const take = (key: string) => { const w = want.current.get(key) ?? { full: false, report: false }; want.current.delete(key); return w; };
  const loadCatalog = useCallback((full = false, report = false) => { ask("catalog", full, report); return serial("catalog", async () => {
    const { full, report } = take("catalog");
    const n = epoch.current.catalog;
    try {
      const c = await sget<Catalog>(base);
      if (!alive.current || n !== epoch.current.catalog) return;
      setCatalog((prev) => (prev && !full && forceDirty("draft") ? { ...prev, roles: c.roles, workflows: c.workflows, sources: c.sources } : c));
      setLoadError(null);
    } catch (e) {
      if (!alive.current) return;
      setLoadError(errText(e));
      if (report) setProblem({ text: `The task forces could not be read again: ${errText(e)}`, retry: () => void loadCatalog(full, true) });
    }
  }); }, [base, serial]); // eslint-disable-line react-hooks/exhaustive-deps
  const loadMissions = useCallback((report = false) => { ask("list", false, report); return serial("list", async () => {
    const { report } = take("list");
    const n = epoch.current.list;
    try {
      const r = await sget<{ missions: Summary[] }>(missionsPath(store, project));
      if (alive.current && n === epoch.current.list) setMissions(r.missions);
    } catch (e) {
      if (report && alive.current) setProblem({ text: `The missions could not be read: ${errText(e)}`, retry: () => void loadMissions(true) });
    }
  }); }, [store, project, serial]); // eslint-disable-line react-hooks/exhaustive-deps
  /** Show a mission's state, unless another mission is open now or a newer state of it is shown. */
  const showMission = useCallback((m: Mission) => {
    if (!alive.current || selected.current !== m.id) return;
    setMission((prev) => (prev && prev.id === m.id && prev.updated > m.updated ? prev : m));
  }, []);
  const loadMission = useCallback((id: string, report = false) => { ask(`mission:${id}`, false, report); return serial(`mission:${id}`, async () => {
    const { report } = take(`mission:${id}`);
    const n = epoch.current.mission.get(id) ?? 0;
    try {
      const m = await sget<Mission>(missionPath(store, project, id));
      if (n === (epoch.current.mission.get(id) ?? 0)) showMission(m);
    } catch (e) {
      if (!alive.current || selected.current !== id) return;
      if (e instanceof ApiError && e.status === 404) {
        setMissionId(null); setMission(null);
        setProblem({ text: "That mission is no longer in this project." });
        void loadMissions();
      } else if (report) setProblem({ text: `The mission could not be read: ${errText(e)}`, retry: () => void loadMission(id, true) });
    }
  }); }, [store, project, serial, showMission, loadMissions]); // eslint-disable-line react-hooks/exhaustive-deps
  const refreshMissions = useCallback((report = false) => {
    void loadMissions(report);
    if (selected.current) void loadMission(selected.current, report);
  }, [loadMissions, loadMission]);

  // the first time shown: everything; each time shown again: the missions, and the catalog (see loadCatalog)
  const started = useRef(false);
  useEffect(() => {
    if (!shown) return;
    if (!started.current) { started.current = true; void loadCatalog(true); void loadMissions(true); return; }
    void loadCatalog();
    refreshMissions();
  }, [shown]); // eslint-disable-line react-hooks/exhaustive-deps
  // new or changed components (a role or workflow frozen in the Library): read the roles and workflows again
  const seenRevisions = useRef(revisions);
  useEffect(() => {
    if (seenRevisions.current === revisions || !started.current) return;
    seenRevisions.current = revisions;
    if (shown) void loadCatalog();
  }, [revisions, shown, loadCatalog]);
  // while something runs: read the list and the open mission again some time after the previous read finished
  const running = (mission && ACTIVE.has(mission.status)) || missions.some((s) => ACTIVE.has(s.status));
  useEffect(() => {
    if (!shown || !running) return;
    let stop = false, timer = 0;
    const tick = async () => {
      if (!document.hidden) {
        const id = selected.current;
        await Promise.all([loadMissions(), id ? loadMission(id) : null]);
      }
      if (!stop) timer = window.setTimeout(() => void tick(), POLL_MS);
    };
    timer = window.setTimeout(() => void tick(), POLL_MS);
    return () => { stop = true; window.clearTimeout(timer); };
  }, [shown, running, loadMissions, loadMission]);
  useEffect(() => {
    if (!shown) return;
    const again = () => { if (started.current) refreshMissions(); };
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, [shown, refreshMissions]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (forceDirty()) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const reloadAll = useCallback(() => { setProblem(null); void loadCatalog(true, true); void loadMissions(true); }, [loadCatalog, loadMissions]);
  /** Run one change: busy while it runs, its failure reported. A stale generation (the catalog changed elsewhere)
      offers to reload the task forces; another failure of a mission action offers to read the mission again. */
  const change = useCallback(async <T,>(what: string, fn: () => Promise<T>, after: (r: T) => void, again?: () => void): Promise<boolean> => {
    setBusy(true); setProblem(null); setNotice(null);
    try {
      const r = await fn();
      if (!alive.current) return false;
      after(r);
      return true;
    } catch (e) {
      if (!alive.current) return false;
      if (e instanceof ApiError && e.code === STALE_GENERATION) {
        setProblem({ text: `${what}: the task forces of this project changed elsewhere. Reload them, then make your change again (unsaved edits stay in the Designer).`,
          retry: reloadAll, retryLabel: "Reload task forces" });
      } else setProblem({ text: `${what}: ${errText(e)}`, retry: again, retryLabel: again ? "Show the current state" : undefined });
      return false;
    } finally { if (alive.current) setBusy(false); }
  }, [reloadAll]);

  /** The list as a change returned it: a list read that started before is older (dropped, even if a later one fails). */
  const listed = useCallback((m: Mission) => {
    epoch.current.list++;
    setMissions((l) => [summaryOf(m), ...l.filter((x) => x.id !== m.id)].sort((a, b) => b.created - a.created));
  }, []);
  const openTab = useCallback((t: Tab) => { onCancelRun(); setTab(t); }, [onCancelRun, setTab]);
  const openMission = useCallback((id: string) => {
    onCancelRun();
    setTab("board");
    if (selected.current !== id) {
      selected.current = id;
      setMissionId(id); setMission(null); setProblem(null);
    }
    void loadMission(id, true);
  }, [loadMission, setTab, onCancelRun]);

  const save = useCallback((templates: Template[], forces: Force[], roleResources?: Catalog["roleResources"]) => {
    const body = { generation: generation.current, templates, forces, roleResources };
    const req = ids("save", body);
    return change("Saving failed", () => spost<Catalog>(base, { ...body, requestId: req.id }), (c) => {
      req.done(); epoch.current.catalog++; setCatalog(c); setNotice("Task forces saved.");
    });
  }, [base, ids, change]);
  const starter = useCallback((liveModel?: { provider: string; model: string }) => {
    const body = { generation: generation.current, ...(liveModel ? { liveModel } : {}) };
    const req = ids("starter", body);
    return change("The starter could not be made", () => spost<Catalog>(`${base}/starter`, { ...body, requestId: req.id }), (c) => {
      req.done(); epoch.current.catalog++; setCatalog(c); onChanged(); setNotice("Starter roles, workflows and force added.");
    });
  }, [base, ids, change, onChanged]);
  const launch = useCallback((forceId: string, objective: string, tasks?: Spec[]) => {
    const body = { forceId, generation: generation.current, objective, ...(tasks?.length ? { tasks } : {}) };
    const req = ids("launch", body);
    return change("The mission could not start", () => spost<Mission>(missionsPath(store, project), { ...body, requestId: req.id }), (m) => {
      req.done();
      bumpMission(m.id);
      listed(m);
      selected.current = m.id;
      setMissionId(m.id); setMission(m); setTab("board");
      void loadMissions();
    });
  }, [store, project, ids, change, loadMissions, listed, setTab]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = useCallback((a: Action) => {
    const id = selected.current;
    if (!id) return Promise.resolve(false);
    const req = ids(`act:${id}`, a);
    return change(`“${a.action}” failed`, () => spost<Mission>(missionPath(store, project, id), { ...a, requestId: req.id }), (m) => {
      req.done(); bumpMission(id); listed(m); showMission(m); void loadMissions();
    }, () => { setProblem(null); void loadMission(id, true); void loadMissions(true); });
  }, [store, project, ids, change, showMission, listed, loadMissions, loadMission]); // eslint-disable-line react-hooks/exhaustive-deps

  const insightsActive = shown && tab === "insights";
  const [insightsSeen, setInsightsSeen] = useState(insightsActive);
  useEffect(() => { if (insightsActive) setInsightsSeen(true); }, [insightsActive]);
  const validateActive = shown && tab === "validate";
  const [validateSeen, setValidateSeen] = useState(validateActive);
  useEffect(() => { if (validateActive) setValidateSeen(true); }, [validateActive]);
  const props: ForceProps | null = catalog && {
    catalog, missions, mission: mission && mission.id === missionId ? mission : null, busy,
    save, launch, openMission, act, openRun: onOpenRun, starter,
  };
  const tabKey = (e: React.KeyboardEvent, i: number) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = TABS[(i + d + TABS.length) % TABS.length];
    openTab(next.id);
    document.getElementById(`as-force-tab-${next.id}`)?.focus();
  };
  return (
    <section className="as-forces" aria-label="Task forces" data-testid="as-forces" data-tab={tab} data-busy={busy ? "true" : "false"}>
      <div className="agentsys-head as-forces-head">
        <strong>Task Forces</strong>
        <div role="tablist" aria-label="Task force views" className="as-forces-tabs">
          {TABS.map((t, i) => <button key={t.id} id={`as-force-tab-${t.id}`} role="tab" type="button" className="btn small" aria-selected={tab === t.id}
            aria-controls={`as-force-pane-${t.id}`} tabIndex={tab === t.id ? 0 : -1} title={t.hint} onClick={() => openTab(t.id)} onKeyDown={(e) => tabKey(e, i)}
            data-testid={`as-force-tab-${t.id}`}>{t.label}{t.id === "board" && missions.some((s) => s.status === "attention") ? " •" : ""}</button>)}
        </div>
        <span className="small muted as-forces-hint">{TABS.find((t) => t.id === tab)?.hint}</span>
        {busy && <span className="small muted" role="status" data-testid="as-force-busy">Working…</span>}
      </div>
      {problem && <div className="banner warn small as-forces-problem" role="alert" data-testid="as-force-error">
        <span>{problem.text}</span>
        <span className="spacer" />
        {problem.retry && <button className="btn small" onClick={() => { const r = problem.retry; setProblem(null); r?.(); }} data-testid="as-force-retry">{problem.retryLabel ?? "Try again"}</button>}
        <button className="btn small" onClick={() => setProblem(null)} data-testid="as-force-dismiss">Dismiss</button>
      </div>}
      {notice && !problem && <div className="small muted as-forces-notice" role="status" data-testid="as-force-notice">{notice}</div>}
      {!props ? <div className="agentsys-empty as-start" data-testid="as-force-loading">
        {loadError ? <>
          <strong>The task forces of this project could not be read</strong>
          <span className="muted" role="alert" data-testid="as-force-load-error">{loadError}</span>
          <button className="btn primary" onClick={() => { setLoadError(null); void loadCatalog(true); void loadMissions(true); }} data-testid="as-force-load-retry">Try again</button>
        </> : <span>Opening task forces…</span>}
      </div> : <div className="as-forces-body">
        <div id="as-force-pane-design" role="tabpanel" aria-labelledby="as-force-tab-design" className="as-forces-pane" hidden={tab !== "design"}>
          <ForceDesigner {...props} link={link} openWorkflow={onOpenWorkflow} ideas={(selected, initial, dirty, openLaunch) => (
            <ForceIdeas base={base} catalog={props.catalog} active={shown && tab === "design" && selected} initialForceId={initial ?? undefined}
              teamDirty={dirty} openLaunch={openLaunch} openMission={openMission} refreshMissions={loadMissions} reloadCatalog={reloadAll} />
          )} />
        </div>
        <div id="as-force-pane-board" role="tabpanel" aria-labelledby="as-force-tab-board" className="as-forces-pane" hidden={tab !== "board"}><ForceBoard {...props} /></div>
        <div id="as-force-pane-insights" role="tabpanel" aria-labelledby="as-force-tab-insights" className="as-forces-pane" hidden={tab !== "insights"}>
          {/* kept once opened (its own edits survive); it reads afresh each time it becomes active */}
          {insightsSeen && <ForceInsights base={`/studio${base}`} openMission={openMission} active={insightsActive} />}</div>
        <div id="as-force-pane-validate" role="tabpanel" aria-labelledby="as-force-tab-validate" className="as-forces-pane" hidden={tab !== "validate"}>
          {validateSeen && <ForceValidate store={store} project={project} forces={props.catalog.forces} shown={validateActive} onApplied={reloadAll} />}</div>
      </div>}
    </section>
  );
}
