import UploadHost from "./components/UploadHost";
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AgentSession,
  AnswerFormat,
  ApiError,
  Bootstrap,
  del,
  OpenDocument,
  RecentItem,
  ReviewMark,
  SessionList,
  TerminalInfo,
  Thread,
  WorkspaceInfo,
  get,
  getIn,
  getWorkspace,
  setWorkspace,
  newIdempotencyKey,
  ownNamedWorkspaceSwitch,
  post,
  put,
  setCsrf,
  subscribeGlobal,
} from "./api";
import Login from "./components/Login";
import FileTree, { notifyTreeChanged } from "./components/FileTree";
import DocTabs, { DocTab, PR_TABS, loadTabs, sameTab, tabsKey, withTab } from "./components/DocTabs";
import PrView from "./components/PrView";
import { isChatPath } from "./components/ChatView";
import type { AgentConfig } from "./components/AgentPreferences";
import ChatsPage, { ChatTarget } from "./components/ChatsPage";
import { ConfirmHost, confirmAction } from "./components/Confirm";
import { RefCandidate, RefContext, RefPicker } from "./components/Refs";
import { splitLocal } from "./localPath";
import WorkspaceMenu from "./components/WorkspaceMenu";
import AccountMenu from "./components/AccountMenu";
import ReviewsPanel, { loadReviews, reviewBadge, useReviews } from "./components/ReviewsPanel";
import { CodeIcon, DashboardIcon, FilesIcon, InsightsIcon, PullRequestIcon, RadarIcon, EngineeringIcon, ServerIcon, SessionsIcon, StudioIcon, TerminalIcon, TodoIcon, WikiIcon } from "./components/Icons";
import ConversationsPage, { Conversation, ConversationsPanel, useConvFilters, useConversations } from "./components/Conversations";
import RadarView, { RadarNav, RadarPanel, useRadarFresh } from "./components/Radar";
import TodoView, { TODO_NAV, TodoNav, TodoPanel } from "./components/Todos";
import { Todo, overdue, useOpenTodo, useOverdueCount, useTodos } from "./todos";
import MachineView, { MachineDialog, MachinesPanel, useMachines } from "./components/Machines";
import { createTeamSession, TeamSession } from "./components/AgentSystems";
import AgentStudioView, { useStudioNav, type StudioLink } from "./components/AgentStudio";
import EngineeringView from "./components/Engineering";
import { forceDirty } from "./components/studio/forceApi";
import InsightsView, { InsightsJump, InsightsPanel, focusNewThing } from "./components/Insights";
import TerminalsPanel from "./components/TerminalsPanel";
import { useGhAutoRefresh } from "./ghRefresh";
import AgentMonitor, { AgentsPanel, Watch } from "./components/AgentMonitor";
import LocalPanel from "./components/LocalPanel";
import LocalChat, { LocalAsk, LocalChatTarget } from "./components/LocalChat";
import type { LocalQuote } from "./components/LocalEditor";
import { FoldStrip, Splitter, usePane } from "./components/Split";
import { usePersistentState, writePersistentState } from "./persist";
import { ActivityButtons, orderOf } from "./components/ActivityOrder";
const LocalEditor = lazy(() => import("./components/LocalEditor"));
import DevPanel from "./components/DevPanel";
import { ModelChoiceValue } from "./components/ModelChoice";
import DevView from "./components/DevView";
import { DevSetupPreset } from "./components/DevSetupDialog";
import Reader from "./components/Reader";
import ImageLightbox from "./components/ImageLightbox";
import MermaidBlocks from "./components/MermaidBlocks";
import { useInsightsUnread } from "./insightsUnread";
import DiscussionPanel, { LiveJob, SessionChip, useJobStream } from "./components/DiscussionPanel";
import SessionPicker from "./components/SessionPicker";
import TerminalPanel from "./components/TerminalPanel";
import PreviewDialog from "./components/PreviewDialog";
import RecentList from "./components/RecentList";
import DiffReview from "./components/DiffReview";
import AddFolderDialog from "./components/AddFolderDialog";
import { SelectionAnchor, wholeDocument } from "./textmodel";
import { FONT_STACKS, FontSettings, Prefs, Resizer, loadPrefs, savePrefs } from "./components/Layout";
import { flushUiState, loadUiState } from "./uiState";
import { tabGet, tabSet } from "./tabState";
import { type MixedItem, inputsBody } from "./components/ComposerInputs";

/** Whether `path` is the discussion document of PR (or issue) `repo`#`number`, as the server names it. */
function isDiscussionOf(path: string, repo: string, number: number): boolean {
  const dir = `.waw-github/${repo.toLowerCase()}/`;
  const p = path.toLowerCase();
  return p === `${dir}${number}.md` || p === `${dir}issue-${number}.md`;
}
const ACTIVITY_BAR_PX = 45;
// the least widths of the side list, the discussion panel and (in the PR workspace) the PR between them
const MIN_SIDEBAR_PX = 160;
const MIN_PANEL_PX = 260;
const MIN_PR_WIDTH = 420;
/** the strip a folded side list (or the hidden sidebar) leaves, to click it open again */
const FOLD_STRIP_PX = 22;
const SIDEBAR_VIEW_NAMES: Record<Prefs["sidebarView"], string> = {
  files: "Wiki", sessions: "Agent sessions", local: "Local files", reviews: "Reviews", development: "PR Development", agents: "Agents", terminal: "Terminal", insights: "Repo Insights", radar: "AI Radar", todos: "To-do list", machines: "Machines", agentstudio: "Agent Studio", engineering: "Engineering",
};

type View = "document" | "terminal" | "diff" | "chats" | "development" | "local" | "agents" | "insights" | "radar" | "todos" | "machines" | "agentstudio" | "engineering" | "sessions";

export default function App() {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [view, setView] = useState<View>("document");
  const [doc, setDoc] = useState<OpenDocument | null>(null);
  // open documents as tabs (folder + path), remembered in this browser; `lastTab` = the tab read most recently
  // the named workspace (VS Code window) this page shows; tabs are remembered per named workspace
  const namedRef = useRef<string>(localStorage.getItem("waw.namedWorkspace") ?? "");
  const [docTabs, setDocTabs] = useState<DocTab[]>(() => loadTabs(namedRef.current));
  const [showNewWorkspace, setShowNewWorkspace] = useState(false);
  const [editNext, setEditNext] = useState<string | null>(null);
  // GitHub review hub: only for the server owner's GitHub sign-in
  const [hub, setHub] = useState<{ available: boolean; owner: string | null } | null>(null);
  const reviews = useReviews();
  // the pull request shown in the center (a tab like a document; its discussions live in a hidden PR document)
  const [prTab, setPrTab] = useState<{ repo: string; number: number } | null>(null);
  const prTabRef = useRef(prTab);
  prTabRef.current = prTab; // path of a just-created file to open in the editor
  const lastTab = useRef<(DocTab & { document_id: string }) | null>(null);
  const [docError, setDocError] = useState<string | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [marks, setMarks] = useState<ReviewMark[]>([]);
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [activeThread, setActiveThread] = useState<string | null>(null);
  const [terminals, setTerminals] = useState<TerminalInfo[]>([]);
  const [activeTerminal, setActiveTerminal] = useState<string | null>(() => tabGet("waw.activeTerminal"));
  const [treeKey, setTreeKey] = useState(0);
  const [diffTick, setDiffTick] = useState(0);
  const diffThrottle = useRef<number | undefined>(undefined);
  const [changed, setChanged] = useState<{ sha256?: string; missing?: boolean } | null>(null);
  const [liveJobId, setLiveJobId] = useState<string | null>(null);
  const [showSessions, setShowSessions] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [reanchorArmed, setReanchorArmed] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [mobilePane, setMobilePane] = useState<"tree" | "doc" | "chat">("doc");
  const [prefs, setPrefs] = useState<Prefs>(() => loadPrefs());
  const [showFonts, setShowFonts] = useState(false);
  // phones (≤900px): follows the window (a resize, a rotation) without a reload
  const [isNarrow, setIsNarrow] = useState(() => typeof window !== "undefined" && window.matchMedia("(max-width: 900px)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 900px)");
    const on = () => setIsNarrow(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  // the window's width: the PR workspace fits its panels into it (below)
  const [winWidth, setWinWidth] = useState(() => (typeof window !== "undefined" ? window.innerWidth : 1366));
  useEffect(() => {
    let raf = 0;
    const on = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => setWinWidth(window.innerWidth)); };
    window.addEventListener("resize", on);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", on); };
  }, []);
  // with a PR tab in front, the panel and the session bar belong to the PR's discussion document (once it is open)
  const isPrDoc = !!doc && doc.path.startsWith(".waw-github/");
  // ...that is the document of this very PR (or issue): `.waw-github/<owner>/<repo>/<n>.md` (`issue-<n>.md`), never
  // the one of a same-numbered PR of another repository still loaded
  const prTabDoc = !!prTab && isPrDoc && isDiscussionOf(doc!.path, prTab.repo, prTab.number);
  const panelDoc = prTab ? (prTabDoc ? doc : null) : doc;
  // next to a PR the panel has its own setting: unset, it shows only once the PR has discussions (no empty column)
  const prPanel = !!prTab && view === "document" && !!panelDoc;
  // focus mode (a PR in front only): the queue and the discussion panel fold. It overrides the layout without
  // changing it: the saved settings stay as they were (an unset discussion setting stays unset), so ending focus
  // shows exactly them again. While it is on, the explicit buttons still show or fold a panel, for this focus only.
  const focusAvailable = !!prTab && view === "document" && !isNarrow;
  const focusMode = focusAvailable && !!prefs.prFocus;
  // what the explicit buttons showed or folded during this focus (never saved): the list, the sidebar, its view, the
  // discussion panel, the folded center
  const [focusPeek, setFocusPeek] = useState<{ queue?: boolean; sidebar?: boolean; view?: Prefs["sidebarView"]; panel?: boolean; center?: boolean }>({});
  const live = useRef({ isNarrow, focusMode, prPanel });
  live.current = { isNarrow, focusMode, prPanel };
  const updatePrefs = useCallback((patch: Partial<Prefs>) => {
    const { isNarrow: narrow, focusMode: focused, prPanel: nextToPr } = live.current;
    // phones always show the whole list (the bottom tabs switch panes): an activity click must not fold it for the desktop
    if (narrow && patch.listOpen !== undefined) { patch = { ...patch }; delete patch.listOpen; }
    if (focused && !narrow) {
      // going to another list (a Wiki, To-do… click) opens it for good: it stays open once the PR is left. Anything
      // else in focus mode is part of the focus, not of the saved layout
      const navigates = patch.sidebarView !== undefined && patch.sidebarView !== "reviews";
      const peek: typeof focusPeek = {};
      patch = { ...patch };
      if (patch.listOpen !== undefined) { peek.queue = patch.listOpen; if (!navigates || !patch.listOpen) delete patch.listOpen; }
      if (patch.sidebarView !== undefined) { peek.view = patch.sidebarView; if (!navigates) delete patch.sidebarView; }
      if (patch.sidebarOpen !== undefined) { peek.sidebar = patch.sidebarOpen; if (!navigates) delete patch.sidebarOpen; }
      if (nextToPr && patch.prPanelOpen !== undefined) { peek.panel = patch.prPanelOpen; delete patch.prPanelOpen; }
      if (patch.centerFolded !== undefined) { peek.center = patch.centerFolded; delete patch.centerFolded; }
      if (Object.keys(peek).length) setFocusPeek((f) => ({ ...f, ...peek }));
    }
    if (!Object.keys(patch).length) return;
    setPrefs((p) => {
      savePrefs(p, patch);
      return { ...p, ...patch };
    });
  }, []);
  const panelOpen = isNarrow || (prPanel ? (focusMode ? !!focusPeek.panel : prefs.prPanelOpen ?? threads.length > 0) : prefs.panelOpen); // phones always use the full panel via the bottom navigation
  const setPanelOpen = (open: boolean, extra: Partial<Prefs> = {}) => updatePrefs({ ...(prPanel ? { prPanelOpen: open } : { panelOpen: open }), ...extra });
  const toggleFocus = () => {
    if (!focusAvailable) return;
    setFocusPeek({});
    updatePrefs({ prFocus: !focusMode });
  };
  const toggleFocusRef = useRef(toggleFocus);
  toggleFocusRef.current = toggleFocus;
  const focusModeRef = useRef(focusMode);
  focusModeRef.current = focusMode;
  const sidebarOpen = focusMode && focusPeek.sidebar !== undefined ? focusPeek.sidebar : prefs.sidebarOpen;
  const setSidebarOpen = (fn: (v: boolean) => boolean) => updatePrefs({ sidebarOpen: fn(sidebarOpen) });
  // phones: the bottom navigation shows or hides the whole list
  const listOpen = isNarrow || (focusMode ? !!focusPeek.queue : prefs.listOpen !== false);
  // the PR workspace on a laptop: the queue and the discussion panel give way (the panel first, down to their least
  // widths) so the PR keeps a readable width and its controls stay on screen. Only what is shown shrinks: the saved
  // widths stay, and come back in a wider window
  const prWorkspace = !!prTab && view === "document" && !isNarrow;
  const fitted = useMemo(() => {
    let side = prefs.sidebarWidth, panel = prefs.panelWidth;
    if (!prWorkspace) return { side, panel };
    // (a folded PR leaves the whole width to the discussion: nothing to fit)
    const prFolded = !!(focusMode ? focusPeek.center : prefs.centerFolded) && panelOpen && !!panelDoc;
    const shownSide = sidebarOpen && listOpen ? side : 0;
    const shownPanel = panelOpen && !!panelDoc && !prFolded ? panel : 0;
    let over = (sidebarOpen ? ACTIVITY_BAR_PX + (listOpen ? side : FOLD_STRIP_PX) : FOLD_STRIP_PX)
      + (panelDoc ? (panelOpen ? panel : 36) : 0) + MIN_PR_WIDTH - winWidth;
    if (prFolded) over = 0;
    if (over > 0 && shownPanel) { const cut = Math.min(over, panel - MIN_PANEL_PX); panel -= cut; over -= cut; }
    if (over > 0 && shownSide) side -= Math.min(over, side - MIN_SIDEBAR_PX);
    return { side, panel };
  }, [prWorkspace, prefs.sidebarWidth, prefs.panelWidth, prefs.centerFolded, focusMode, focusPeek.center, sidebarOpen, listOpen, panelOpen, panelDoc, winWidth]);
  const fittedRef = useRef(fitted);
  fittedRef.current = fitted;
  // a drag starts from the width shown (a narrowed panel does not first have to "catch up" with its saved width)
  const resizeSidebar = useCallback((dx: number) => setPrefs((p) => ({ ...p, sidebarWidth: Math.min(600, Math.max(MIN_SIDEBAR_PX, Math.min(p.sidebarWidth, fittedRef.current.side) + dx)) })), []);
  const resizePanel = useCallback((dx: number) => setPrefs((p) => ({ ...p, panelWidth: Math.min(900, Math.max(MIN_PANEL_PX, Math.min(p.panelWidth, fittedRef.current.panel) - dx)) })), []);
  const persistPrefs = useCallback(() => setPrefs((p) => { savePrefs(p, { sidebarWidth: p.sidebarWidth, panelWidth: p.panelWidth }); return p; }), []);
  const [watcherReady, setWatcherReady] = useState(true);
  const [pendingFragment, setPendingFragment] = useState<string | null>(null);
  const [showRecent, setShowRecent] = useState(false);
  const [recentKey, setRecentKey] = useState(0);
  const restoreThreadRef = useRef<string | null>(null);
  const [diffTarget, setDiffTarget] = useState<{ path: string; isDir: boolean } | null>(null);
  const [chatTarget, setChatTarget] = useState<ChatTarget | null>(null);
  // PR Development: the development workspace shown in the center (its editor stays loaded while you look elsewhere)
  const [devId, setDevId] = useState<string | null>(() => tabGet("waw.devActive"));
  const [devPreset, setDevPreset] = useState<DevSetupPreset | null>(null);
  const [discussDev, setDiscussDev] = useState<string | null>(null);
  // Local files: any folder / file of the server, browsed and edited like a file manager
  const [localOpen, setLocalOpen] = useState<{ path: string; at: number } | null>(null);
  const [localReveal, setLocalReveal] = useState<{ path: string; at: number } | null>(null);
  const [localRenamed, setLocalRenamed] = useState<{ from: string; to: string | null; at: number } | null>(null);
  const [localActive, setLocalActive] = useState<string | null>(null);
  const [localUsed, setLocalUsed] = useState(false);
  const [localChat, setLocalChat] = usePersistentState<LocalChatTarget | null>("local.chatTarget", null);
  const localChatPane = usePane("local.chat", 520, 320, 1200);
  const machineChatPane = usePane("machine.chat", 520, 320, 1200); // the agent driving the machine, next to its page
  const [machineMainFoldedRaw, setMachineMainFolded] = usePersistentState("machine.mainFolded", false);
  // the file editor folded: the chat takes the width (only while a chat is open)
  const [localEditorFoldedRaw, setLocalEditorFolded] = usePersistentState("local.editorFolded", false);
  const chatLocal = (path: string, kind: "folder" | "file") => {
    setLocalUsed(true);
    setView("local");
    setLocalChat({ path, kind });
    if (localChatPane.folded) localChatPane.setFolded(false);
  };
  // a selected part of a file: asked in the open chat when it is about that file or a folder holding it, else the file's
  const [localAsk, setLocalAsk] = useState<LocalAsk | null>(null);
  const askLocal = (path: string, q: LocalQuote) => {
    if (!(localChat && (localChat.path === path || path.startsWith(localChat.path.replace(/\/+$/, "") + "/")))) chatLocal(path, "file");
    else if (localChatPane.folded) localChatPane.setFolded(false);
    setLocalAsk({ ...q, path, at: Date.now() });
  };
  // Agents dashboard: the monitored sessions
  const [watched, setWatchedState] = useState<Watch[]>([]);
  const [alarms, setAlarms] = useState(0);
  const insightsUnread = useInsightsUnread(!!authed);
  const radarFresh = useRadarFresh(!!authed);
  const [autoVersion, setAutoVersion] = useState(0);
  useEffect(() => {
    if (!authed) return;
    void get<{ sessions: Watch[] }>("/monitor/watched").then((r) => setWatchedState(r.sessions)).catch(() => undefined);
  }, [authed]);
  const setWatched = useCallback((w: Watch[]) => {
    setWatchedState(w);
    void put("/monitor/watched", { sessions: w }).catch(() => undefined);
  }, []);
  useEffect(() => {
    const base = document.title.replace(/^\(\d+\) /, "");
    document.title = alarms > 0 ? `(${alarms}) ${base}` : base;
  }, [alarms]);
  const openDev = useCallback((id: string | null) => {
    setDevId(id);
    if (id) tabSet("waw.devActive", id);
    else tabSet("waw.devActive", null);
    setView(id ? "development" : "document");
  }, []);
  // a task handed to a PR Development workspace from elsewhere (an Agent learning enforcement draft): the workspace
  // opens and its agent panel takes the task into the composer once it is there; nothing is sent until you do
  const [devHandoff, setDevHandoff] = useState<{ id: string; text: string; at: number } | null>(null);
  useEffect(() => {
    const h = (e: Event) => {
      const d = (e as CustomEvent<{ id: string; task?: string }>).detail;
      if (!d?.id) return;
      if (d.task) setDevHandoff({ id: d.id, text: d.task, at: Date.now() });
      updatePrefs({ sidebarView: "development", listOpen: true });
      openDev(d.id);
    };
    window.addEventListener("waw:open-dev", h);
    return () => window.removeEventListener("waw:open-dev", h);
  }, [openDev, updatePrefs]);
  /** the Chats page: talk with a project (folder) directly; a chat document opens there, never as a tab */
  const openChats = useCallback((t: ChatTarget) => {
    setChatTarget(t);
    setView("chats");
    setMobilePane("doc");
  }, []);
  // multi-root window: the folder (workspace) everything is currently scoped to
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWs, setActiveWs] = useState<string | null>(() => {
    const id = tabGet("waw.activeWorkspace");
    setWorkspace(id);
    return id;
  });
  const [showAddFolder, setShowAddFolder] = useState(false);
  // unsaved edits guard + suppress the "changed on disk" banner for our own saves
  const editorDirty = useRef(false);
  const ownSaves = useRef<Set<string>>(new Set());
  const confirmLeaveEditor = () => !editorDirty.current || window.confirm("You have unsaved changes in the editor. Discard them?");
  const openDiff = useCallback((path: string, isDir: boolean) => {
    setDiffTarget({ path, isDir });
    setView("diff");
  }, []);
  useEffect(() => {
    // the Diff tab follows the document being read; an explicitly chosen folder is kept
    if (doc && diffTarget && !diffTarget.isDir && diffTarget.path !== doc.path) setDiffTarget({ path: doc.path, isDir: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc?.path]);
  const pendingSelection = useRef<SelectionAnchor | null>(null);

  const notify = useCallback((m: string) => {
    setToast(m);
    window.setTimeout(() => setToast(null), 5000);
  }, []);

  // ---------------------------------------------------------------- bootstrap
  const loadBootstrap = useCallback(async () => {
    try {
      let b: Bootstrap;
      try {
        b = await get<Bootstrap>("/bootstrap");
      } catch (e) {
        const code = (e as ApiError).code;
        if (code !== "WORKSPACE_NOT_FOUND" && code !== "WORKSPACE_NOT_OPEN") throw e;
        // the remembered folder was removed from the window: fall back to the primary folder
        tabSet("waw.activeWorkspace", null);
        setWorkspace(null);
        b = await get<Bootstrap>("/bootstrap");
      }
      if (b.csrf_token) setCsrf(b.csrf_token);
      const named = b.named_workspaces?.current ?? "";
      if (named && named !== namedRef.current) {
        // first start, or switched from another browser: show that workspace's tabs
        const isDefault = !!b.named_workspaces?.workspaces.find((w) => w.id === named)?.is_default;
        namedRef.current = named;
        localStorage.setItem("waw.namedWorkspace", named);
        setDocTabs(loadTabs(named, isDefault));
      }
      setWorkspaces(b.workspaces ?? []);
      setWorkspace(b.workspace.id);
      setActiveWs(b.workspace.id);
      setBoot(b);
      setTerminals(b.terminals);
      setWatcherReady(!b.watcher || b.watcher.ready || !!b.watcher.error);
      setAuthed(true);
    } catch (e) {
      if ((e as ApiError).status === 401) setAuthed(false);
      else notify((e as ApiError).message);
    }
  }, [notify]);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    const r = p.get("github_setup");
    if (!r) return;
    notify({
      ok: "Continue with GitHub is ready: the login page now offers it (only your GitHub account is allowed).",
      state: "GitHub setup expired or did not start here; open the account menu and try again.",
      failed: "GitHub did not hand over the new app's keys; try the setup again.",
      unreachable: "The server could not reach GitHub to finish the setup (network or proxy); try again.",
    }[r] ?? `GitHub setup: ${r}`);
    p.delete("github_setup");
    window.history.replaceState(null, "", window.location.pathname + (p.toString() ? `?${p}` : "") + window.location.hash);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const r = await get<SessionList>("/agent-sessions");
      setSessions(r.sessions);
    } catch {
      /* non-fatal */
    }
  }, []);

  const refreshWorkspaces = useCallback(async () => {
    try {
      const r = await get<{ workspaces: WorkspaceInfo[] }>("/workspaces");
      setWorkspaces(r.workspaces);
    } catch {
      /* non-fatal */
    }
  }, []);

  const refreshTerminals = useCallback(async () => {
    const r = await get<{ terminals: TerminalInfo[] }>("/terminals");
    setTerminals(r.terminals);
  }, []);

  useEffect(() => {
    if (authed) void refreshSessions();
  }, [authed, refreshSessions]);
  useEffect(() => { // starred or renamed in Agents: the session pickers follow
    const h = () => void refreshSessions();
    window.addEventListener("waw-session-star", h);
    window.addEventListener("waw-session-renamed", h);
    return () => { window.removeEventListener("waw-session-star", h); window.removeEventListener("waw-session-renamed", h); };
  }, [refreshSessions]);

  useEffect(() => {
    if (activeTerminal) tabSet("waw.activeTerminal", activeTerminal);
  }, [activeTerminal]);
  useEffect(() => {
    if (terminals.length && (!activeTerminal || !terminals.some((t) => t.id === activeTerminal))) setActiveTerminal(terminals[0].id);
  }, [terminals, activeTerminal]);

  // ---------------------------------------------------------------- documents
  const refreshThreads = useCallback(
    async (docId: string) => {
      try {
        const [t, m] = await Promise.all([
          get<{ threads: Thread[] }>(`/documents/${docId}/threads`),
          get<{ marks: ReviewMark[] }>(`/documents/${docId}/review-marks`),
        ]);
        setThreads(t.threads);
        setMarks(m.marks);
      } catch (e) {
        if ((e as ApiError).code === "DOCUMENT_MISSING") setChanged({ missing: true });
      }
    },
    [],
  );

  const openSeq = useRef(0); // the latest openDocument call: only its document is shown
  // folder roots by workspace id: a workbook in a folder opens in Local files (the reader has no spreadsheet view)
  const wsRoots = useRef<Record<string, string>>({});
  wsRoots.current = Object.fromEntries([...(boot ? [[boot.workspace.id, boot.workspace.root]] : []), ...workspaces.map((w) => [w.id, w.root])]);
  const openDocument = useCallback(
    async (path: string, keepThread = false, quiet = false): Promise<boolean> => {
      const seq = ++openSeq.current;
      if (isChatPath(path)) {
        openChats({ ws: getWorkspace() ?? "", path });
        return true;
      }
      const root = wsRoots.current[getWorkspace() ?? ""];
      if (/\.xls[xm]$/i.test(path) && root) {
        setLocalUsed(true);
        setView("local");
        setLocalOpen({ path: `${root.replace(/\/+$/, "")}/${path.replace(/^\/+/, "")}`, at: Date.now() });
        return true;
      }
      if (!keepThread && !confirmLeaveEditor()) return false;
      if (!keepThread) editorDirty.current = false;
      setDocError(null);
      const ws = getWorkspace() ?? "";
      try {
        const opened = await getIn<OpenDocument>(ws, `/documents/open?path=${encodeURIComponent(path)}`);
        // something else was opened (or another folder chosen) while this one loaded: it is not shown in its place
        if (seq !== openSeq.current || (getWorkspace() ?? "") !== ws) return false;
        const d: OpenDocument = { ...opened, workspace_id: ws };
        const tab = { ws, path: d.path };
        const isPr = d.path.startsWith(".waw-github/");
        const prev = lastTab.current;
        // relinked (same document, new path): the tab follows; otherwise a new tab opens after the current one
        const renamed = prev && prev.document_id === d.document_id && !sameTab(prev, tab) ? prev : null;
        if (!isPr) {
          setDocTabs((tabs) => withTab(tabs, tab, prev, renamed));
          lastTab.current = { ...tab, document_id: d.document_id };
          setPrTab(null);
        }
        setDoc(d);
        setChanged(null);
        if (!keepThread) {
          // restore the discussion that was open the last time this document was read
          const wanted = restoreThreadRef.current ?? d.reading_state?.active_thread_id ?? null;
          restoreThreadRef.current = null;
          setActiveThread(wanted);
        }
        tabSet(`waw.lastPath.${ws}`, path);
        // shown with the document, not after its discussions load: a view chosen meanwhile (Diff, Chats…) stays
        setView("document");
        setMobilePane("doc");
        await refreshThreads(d.document_id);
        return true;
      } catch (e) {
        const ae = e as ApiError;
        if (!quiet && seq === openSeq.current) setDocError(`${ae.code}: ${ae.message}`);
        return false;
      }
    },
    [refreshThreads],
  );

  /**
   * Reopen what you were reading in folder `ws`: its last document, else one of its open tabs. Never a path
   * remembered without a folder (old builds stored one; opening it in another folder gave FILE_NOT_FOUND).
   * Remembered documents that no longer exist are dropped quietly instead of showing an error.
   */
  const restoreLast = useCallback(
    async (ws: string) => {
      localStorage.removeItem("waw.lastPath");
      const candidates = [tabGet(`waw.lastPath.${ws}`), ...loadTabs(namedRef.current).filter((t) => t.ws === ws).map((t) => t.path)];
      const tried = new Set<string>();
      for (const p of candidates) {
        if (!p || tried.has(p)) continue;
        tried.add(p);
        if (getWorkspace() !== ws) return; // the user switched folders meanwhile
        const seq = openSeq.current;
        if (await openDocument(p, false, true)) return;
        if (getWorkspace() !== ws || openSeq.current !== seq + 1) return; // something else was opened meanwhile
        // gone (deleted, renamed, or never in this folder): forget it
        if (tabGet(`waw.lastPath.${ws}`) === p) tabSet(`waw.lastPath.${ws}`, null);
        setDocTabs((tabs) => tabs.filter((t) => !(t.ws === ws && t.path === p)));
      }
    },
    [openDocument],
  );

  // What the window showed (PR tab, Terminal / Diff view) survives a reload or closing the browser; documents,
  // their reading position and discussion are restored from the server, tabs from localStorage.
  const uiKey = () => `waw.ui.${namedRef.current}`;
  const savedUi = useRef<{ view?: View; diff?: { path: string; isDir: boolean; ws: string | null } | null; pr?: { repo: string; number: number } | null; chat?: ChatTarget | null } | null>(null);
  if (savedUi.current === null) {
    try {
      savedUi.current = JSON.parse(tabGet(uiKey()) || "{}");
    } catch {
      savedUi.current = {};
    }
  }
  const [uiRestored, setUiRestored] = useState(false);
  useEffect(() => {
    if (!uiRestored) return; // do not overwrite the saved state before it was applied
    tabSet(uiKey(), JSON.stringify({ view, diff: diffTarget ? { ...diffTarget, ws: getWorkspace() } : null, pr: prTab, chat: chatTarget }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, diffTarget, prTab, chatTarget, uiRestored]);

  useEffect(() => {
    if (!(authed && activeWs && boot)) return;
    void (async () => {
      if (!doc) await restoreLast(activeWs);
      const ui = savedUi.current ?? {};
      if (prefs.sidebarView === "agents") setView("agents"); // the Agents activity always shows the agents' status
      else if (prefs.sidebarView === "insights") setView("insights");
      else if (prefs.sidebarView === "radar") setView("radar");
      else if (prefs.sidebarView === "todos") setView("todos");
      else if (prefs.sidebarView === "machines") setView("machines");
      else if (prefs.sidebarView === "agentstudio") setView("agentstudio");
      else if (prefs.sidebarView === "engineering") setView("engineering");
      else if (prefs.sidebarView === "terminal") setView("terminal"); // the Terminal activity: the terminals
      else if (ui.view === "terminal") setView("terminal");
      else if (ui.view === "chats") openChats(ui.chat ?? { ws: getWorkspace() ?? "", path: null });
      else if (ui.view === "development" && tabGet("waw.devActive")) setView("development");
      else if (ui.view === "local") { setLocalUsed(true); setView("local"); }
      else if (ui.view === "agents") setView("agents");
      else if (ui.view === "sessions") setView("sessions");
      else if (ui.view === "diff" && ui.diff && (!ui.diff.ws || ui.diff.ws === getWorkspace())) openDiff(ui.diff.path, ui.diff.isDir);
      setUiRestored(true);
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authed, activeWs && boot ? "ready" : "wait"]);

  /** Scope the whole window to another root folder (file tree selection, Recent, diff, locks…). */
  const switchWorkspace = useCallback(
    (id: string, openLast = true) => {
      if (id === getWorkspace()) return;
      if (!confirmLeaveEditor()) return;
      editorDirty.current = false;
      setWorkspace(id);
      setActiveWs(id);
      tabSet("waw.activeWorkspace", id);
      setDoc(null);
      setThreads([]);
      setMarks([]);
      setActiveThread(null);
      setDiffTarget(null);
      setView((v) => (v === "terminal" ? v : "document"));
      void refreshSessions();
      if (openLast) void restoreLast(id);
    },
    [restoreLast, refreshSessions],
  );

  // links in agent answers: open the place they point at (any open folder, else Local files); several files: choose
  const [refPick, setRefPick] = useState<{ target: string; candidates: RefCandidate[] } | null>(null);
  const docPathRef = useRef<string | null>(null);
  docPathRef.current = doc?.path ?? null;
  // Back / forward over link jumps (agent answers, links between documents), like a browser: where you were
  // (the page shown, the document and how far it was scrolled) is remembered before each jump.
  type NavEntry = { view: View; ws: string | null; path: string | null; top: number };
  const navBack = useRef<NavEntry[]>([]);
  const navFwd = useRef<NavEntry[]>([]);
  const [, setNavTick] = useState(0);
  const viewRef = useRef(view);
  viewRef.current = view;
  const navHere = (): NavEntry => ({
    view: viewRef.current, ws: getWorkspace(), path: docPathRef.current,
    top: document.querySelector<HTMLElement>(".center .reader-body")?.scrollTop ?? 0,
  });
  const pushNav = useCallback(() => {
    const h = navHere();
    const last = navBack.current[navBack.current.length - 1];
    if (!(last && last.view === h.view && last.ws === h.ws && last.path === h.path && last.top === h.top)) navBack.current = [...navBack.current, h].slice(-100);
    navFwd.current = [];
    setNavTick((n) => n + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const navStep = useCallback(async (dir: -1 | 1) => {
    const from = dir < 0 ? navBack : navFwd;
    const to = dir < 0 ? navFwd : navBack;
    const e = from.current[from.current.length - 1];
    if (!e) return;
    const here = navHere();
    if (e.ws && e.ws !== getWorkspace()) {
      switchWorkspace(e.ws, false);
      if (getWorkspace() !== e.ws) return; // stayed (unsaved edits)
    }
    if (e.view === "document" && e.path) {
      if (docPathRef.current !== e.path && !(await openDocument(e.path))) return;
      setView("document");
      setMobilePane("doc");
      setPendingFragment(`waw-top=${Math.round(e.top)}`);
    } else {
      if (e.view === "local") setLocalUsed(true);
      setView(e.view);
    }
    from.current = from.current.slice(0, -1);
    to.current = [...to.current, here];
    setNavTick((n) => n + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openDocument, switchWorkspace]);
  // one step at a time: a step moves its entry only once its document is open, so a quick second Back or Alt+←
  // waits for that instead of finding the list as it was before the first
  const navChain = useRef<Promise<void>>(Promise.resolve());
  const navGo = useCallback((dir: -1 | 1) => {
    navChain.current = navChain.current.then(() => navStep(dir)).catch(() => undefined);
    return navChain.current;
  }, [navStep]);
  // Ctrl/⌘+Shift+F: search the text in the folders' files
  const [searchFocus, setSearchFocus] = useState(0);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || !e.shiftKey || e.altKey || e.key.toLowerCase() !== "f") return;
      const t = e.target as HTMLElement | null;
      if (t?.closest(".xterm, .monaco-editor")) return;
      e.preventDefault();
      updatePrefs({ sidebarView: "files", listOpen: true });
      setView((v) => (v === "development" || v === "local" || v === "agents" || v === "insights" || v === "radar" || v === "todos" || v === "machines" || v === "agentstudio" || v === "engineering" ? "document" : v));
      setSearchFocus((k) => k + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable || t.closest(".xterm, .cm-editor"))) return;
      e.preventDefault();
      void navGo(e.key === "ArrowLeft" ? -1 : 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navGo]);

  // a direct link to a file on the server — http://host:port/<absolute path> — opens it in Local files
  useEffect(() => {
    if (!authed) return;
    const p = decodeURIComponent(window.location.pathname);
    if (p === "/" || p === "/index.html" || p.startsWith("/api/") || p.startsWith("/assets/")) return;
    window.history.replaceState(null, "", "/" + window.location.search + window.location.hash);
    setLocalUsed(true);
    setView("local");
    setLocalOpen({ path: p.replace(/\/+$/, "") || "/", at: Date.now() });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authed]);

  const goToRef = useCallback(async (c: RefCandidate) => {
    setRefPick(null);
    pushNav();
    if (c.kind === "local") {
      setLocalUsed(true);
      setView("local");
      setLocalOpen({ path: c.abs, at: Date.now() });
      return;
    }
    const switching = !!c.workspace_id && c.workspace_id !== getWorkspace();
    if (switching) {
      switchWorkspace(c.workspace_id!, false);
      if (getWorkspace() !== c.workspace_id) return; // stayed (unsaved edits)
    }
    if (!switching && docPathRef.current === c.path) { // already open (e.g. a link from the Agents monitor): show it, no reload
      setView("document");
      setMobilePane("doc");
    } else if (!(await openDocument(c.path!))) return;
    // after the document is there: set before, the one shown until then would look for the place and give up
    setPendingFragment(c.fragment || null);
  }, [openDocument, switchWorkspace, pushNav]);
  /** A folder or file on a machine (`machine:/path`, from a chat on that machine): in Local files, over ssh — a folder
   * is shown in the sidebar's tree (opened there if no open folder holds it), a file opens in the editor. */
  const openOnMachine = useCallback(async (machine: string, path: string) => {
    const at = `${machine}:${path.replace(/\/+$/, "") || "/"}`;
    pushNav();
    setLocalUsed(true);
    setView("local");
    updatePrefs({ sidebarView: "local", listOpen: true });
    const folder = await get(`/local/list?path=${encodeURIComponent(at)}&hidden=false`).then(() => true, () => false);
    if (folder) setLocalReveal({ path: at, at: Date.now() });
    else setLocalOpen({ path: at, at: Date.now() });
  }, [pushNav, updatePrefs]);
  const openRef = useCallback((href: string) => {
    void (async () => {
      try {
        const remote = splitLocal(href.split("#")[0]);
        if (remote.machine) {
          // a page of an open wiki folder still opens there; anything else is the machine's
          const r = await post<{ results: { target: string; candidates: RefCandidate[] }[] }>("/refs/resolve", { targets: [href.slice(remote.machine.length + 1)], from_path: null });
          const docs = (r.results[0]?.candidates ?? []).filter((c) => c.kind === "doc");
          if (docs.length === 1) await goToRef(docs[0]);
          else if (docs.length > 1) setRefPick({ target: href, candidates: docs });
          else await openOnMachine(remote.machine, remote.path);
          return;
        }
        const from = docPathRef.current;
        const r = await post<{ results: { target: string; candidates: RefCandidate[] }[] }>("/refs/resolve", { targets: [href], from_path: from && !isChatPath(from) ? from : null });
        const cands = r.results[0]?.candidates ?? [];
        if (!cands.length) notify(`Not found in the open folders or on the server: ${href.split("#")[0]}`);
        else if (cands.length === 1) await goToRef(cands[0]);
        else setRefPick({ target: href, candidates: cands });
      } catch (e) {
        notify((e as ApiError).message);
      }
    })();
  }, [goToRef, notify, openOnMachine]);

  useEffect(() => {
    localStorage.setItem(tabsKey(namedRef.current), JSON.stringify(docTabs));
  }, [docTabs]);
  // tabs of folders that are no longer in the window go away (their data is kept server-side)
  useEffect(() => {
    if (!workspaces.length) return;
    setDocTabs((tabs) => {
      const keep = tabs.filter((t) => t.ws === PR_TABS || workspaces.some((w) => w.id === t.ws));
      return keep.length === tabs.length ? tabs : keep;
    });
  }, [workspaces]);

  const openPr = useCallback((repo: string, number: number, title?: string) => {
    if (!confirmLeaveEditor()) return;
    const tab = { ws: PR_TABS, path: `${repo}#${number}`, title };
    setDocTabs((tabs) => {
      const i = tabs.findIndex((t) => sameTab(t, tab));
      if (i >= 0) return title && tabs[i].title !== title ? tabs.map((t, j) => (j === i ? { ...t, title } : t)) : tabs;
      const after = lastTab.current ? tabs.findIndex((t) => sameTab(t, lastTab.current)) : -1;
      const out = [...tabs];
      out.splice(after >= 0 ? after + 1 : out.length, 0, tab);
      return out;
    });
    lastTab.current = { ...tab, document_id: "" };
    setPrTab({ repo, number });
    setView("document");
    setMobilePane("doc");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const activateDocTab = useCallback(
    (t: DocTab) => {
      if (t.ws === PR_TABS) {
        const m = t.path.match(/^(.+)#(\d+)$/);
        if (m) openPr(m[1], Number(m[2]), t.title);
        return;
      }
      if (t.ws !== getWorkspace()) switchWorkspace(t.ws, false);
      void openDocument(t.path);
    },
    [switchWorkspace, openDocument, openPr],
  );

  /** Close `closing` (one tab, or several from the tab menu); when the active one goes, show `keep` or its neighbour. */
  const closeDocTabs = useCallback(
    (closing: DocTab[], keep: DocTab | null = null) => {
      const activeTab = prTab ? { ws: PR_TABS, path: `${prTab.repo}#${prTab.number}` } : doc ? { ws: activeWs ?? "", path: doc.path } : null;
      const isActive = closing.some((t) => sameTab(t, activeTab));
      if (isActive && !confirmLeaveEditor()) return;
      const skip = (x: DocTab) => closing.some((t) => sameTab(x, t)) || isChatPath(x.path);
      const rest = docTabs.filter((x) => !closing.some((t) => sameTab(x, t)));
      setDocTabs(rest);
      // don't reopen a closed document at the next start
      for (const t of closing) {
        if (tabGet(`waw.lastPath.${t.ws}`) !== t.path) continue;
        const other = rest.find((x) => x.ws === t.ws);
        if (other) tabSet(`waw.lastPath.${t.ws}`, other.path);
        else tabSet(`waw.lastPath.${t.ws}`, null);
      }
      if (!isActive) return;
      editorDirty.current = false;
      lastTab.current = null;
      setPrTab(null);
      const idx = docTabs.findIndex((x) => sameTab(x, activeTab));
      const next = (keep && rest.find((x) => sameTab(x, keep))) ?? docTabs.slice(idx + 1).find((x) => !skip(x)) ?? docTabs.slice(0, Math.max(idx, 0)).reverse().find((x) => !skip(x));
      if (next) activateDocTab(next);
      else {
        setDoc(null);
        setThreads([]);
        setMarks([]);
        setActiveThread(null);
        setChanged(null);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc, activeWs, docTabs, activateDocTab, prTab],
  );
  const closeDocTab = useCallback((t: DocTab) => closeDocTabs([t]), [closeDocTabs]);

  useEffect(() => {
    const pr = savedUi.current?.pr;
    if (!uiRestored || !pr || !hub?.available) return;
    savedUi.current = { ...savedUi.current, pr: null };
    if (docTabs.some((t) => t.ws === PR_TABS && t.path === `${pr.repo}#${pr.number}`)) {
      const view0 = savedUi.current?.view;
      openPr(pr.repo, pr.number);
      if (view0 === "terminal") setView("terminal");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [uiRestored, hub?.available]);
  useEffect(() => {
    if (!authed || !boot) return;
    void get<{ available: boolean; owner: string | null }>("/github/hub")
      .then((h) => {
        setHub(h);
        if (!h.available) return;
        void loadReviews(); // then at the interval chosen in Reviews (useGhAutoRefresh below)
      })
      .catch(() => setHub(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authed, !!boot]);
  const refreshReviews = useCallback(() => void loadReviews(true), []);
  useGhAutoRefresh("reviews", refreshReviews, !!hub?.available); // the Reviews list and its badge, at the chosen interval
  const baseView = (focusMode && focusPeek.view) || prefs.sidebarView;
  const sidebarView = (baseView === "reviews" && !hub?.available) ? "files" : baseView ?? "files";
  // the Terminal activity: its terminals page (the header's Terminal tab goes to the wiki's terminal)
  const terminalMode = sidebarView === "terminal" && view === "terminal";
  const [insightsRepo, setInsightsRepo] = useState<string | null>(() => tabGet("waw.insights.repo") || "pytorch/pytorch");
  useEffect(() => { if (insightsRepo) tabSet("waw.insights.repo", insightsRepo); }, [insightsRepo]);
  const [radarNav, setRadarNav] = useState<RadarNav>(() => { try { return JSON.parse(tabGet("waw.radar.nav") || "") as RadarNav; } catch { return { tab: "digest" }; } });
  useEffect(() => { tabSet("waw.radar.nav", JSON.stringify(radarNav)); }, [radarNav]);
  const [todoNav, setTodoNav] = useState<TodoNav>(() => { try { return { ...TODO_NAV, ...JSON.parse(tabGet("waw.todos.nav") || "") } as TodoNav; } catch { return TODO_NAV; } });
  useEffect(() => { tabSet("waw.todos.nav", JSON.stringify(todoNav)); }, [todoNav]);
  // every to-do only while the To-do list shows; elsewhere only how many are overdue (the activity bar's badge)
  const todosShown = view === "todos" || sidebarView === "todos";
  const todoList = useTodos(!!authed && todosShown);
  const overdueCount = useOverdueCount(!!authed && !todosShown);
  const todosLate = todosShown && todoList.todos ? todoList.todos.filter(overdue).length : overdueCount;
  // a to-do's "Open it": the summary / report to open once Repo Insights shows (used when its page mounts)
  const [insightsJump, setInsightsJump] = useState<InsightsJump | null>(null);
  useEffect(() => { if (insightsJump) setInsightsJump(null); }, [insightsJump]);
  const machinesState = useMachines(!!authed);
  const [studioNav, setStudioNav] = useStudioNav();
  const [teamSession] = useState(createTeamSession);
  const studioRail = sidebarView === "agentstudio";
  // views that fill the area beside the activity bar: no side list
  const fullRail = studioRail || sidebarView === "engineering";
  // Engineering's "Open in Studio": the team's project with its Task Forces, in the team's workspace
  const openStudioProject = useCallback((project: string, force?: string, store?: string) => {
    setStudioLink({ project, force, store });
    updatePrefs({ sidebarView: "agentstudio" });
    setView("agentstudio");
    setMobilePane("doc");
  }, [updatePrefs]);
  // Discussion links target one exact run, even if newer runs exist for the same team.
  const [studioLink, setStudioLink] = useState<StudioLink | null>(null);
  // Studio stays mounted (hidden) after leaving it while the Task Forces Designer has unsaved edits, until they are gone
  const keepStudio = useRef(false);
  keepStudio.current = view === "agentstudio" || (keepStudio.current && forceDirty());
  useEffect(() => {
    if (view !== "agentstudio") setStudioLink(null);
    const show = (link: StudioLink) => {
      setStudioLink(link);
      updatePrefs({ sidebarView: "agentstudio" });
      setView("agentstudio");
      setMobilePane("doc");
    };
    const run = (e: Event) => {
      const d = (e as CustomEvent<{ system_id: string; run_id: string }>).detail;
      if (!d?.system_id || !d.run_id) return;
      if (d.system_id.startsWith("studio:")) {
        const [, store, item] = d.system_id.split(":");
        show({ store, item, run: d.run_id });
      } else show({ team: d.system_id, run: d.run_id });
    };
    const skill = (e: Event) => {
      const id = (e as CustomEvent<{ id: string }>).detail?.id;
      if (id?.startsWith("skp:")) show({ pkg: id.slice(4) });
    };
    window.addEventListener("waw:open-agent-run", run);
    if (view !== "agentstudio") window.addEventListener("waw:open-skill-package", skill);
    return () => {
      window.removeEventListener("waw:open-agent-run", run);
      window.removeEventListener("waw:open-skill-package", skill);
    };
  }, [updatePrefs, view]);
  const [machineName, setMachineName] = useState<string>(() => tabGet("waw.machine") || "local");
  useEffect(() => { tabSet("waw.machine", machineName); }, [machineName]);
  const [addMachine, setAddMachine] = useState(false);
  const currentMachine = machinesState.machines.find((m) => m.name === machineName) ?? machinesState.machines[0];
  // Document / Terminal / Chats / Diff belong to the wiki: opening one (Recent, a link) while in Agents goes back to it
  const fromRadar = useRef(false); // a paper / post opened from AI Radar: its list stays in the sidebar
  useEffect(() => {
    const keep = fromRadar.current && sidebarView === "radar" && view === "document";
    fromRadar.current = false;
    if (keep) return;
    if (uiRestored && (sidebarView === "agents" || sidebarView === "insights" || sidebarView === "radar" || sidebarView === "todos" || sidebarView === "machines" || sidebarView === "agentstudio" || sidebarView === "engineering") && (view === "document" || view === "terminal" || view === "chats" || view === "diff")) updatePrefs({ sidebarView: "files" });
    if (uiRestored && sidebarView === "terminal" && (view === "document" || view === "chats" || view === "diff")) updatePrefs({ sidebarView: "files" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  // Recent agent sessions: every conversation of the window; opening one shows it where it lives (the list stays in the sidebar)
  const [convFilters] = useConvFilters();
  const conversations = useConversations(!!authed && (sidebarView === "sessions" || view === "sessions"), convFilters.reviews, convFilters.hidden);
  const convShown = (conversations.items ?? []).filter((c) => convFilters.sides || !c.side);
  const [convOpen, setConvOpen] = useState<string | null>(null);
  const [convJump, setConvJump] = useState(0); // remounts the chat panes so that they show the chosen chat
  const [devFocus, setDevFocus] = useState<{ id: string; at: number } | null>(null);
  const openConversation = useCallback((c: Conversation) => {
    const x = c.context as Record<string, string | number | boolean | null>;
    setConvOpen(c.thread_id);
    if (c.area === "local" || c.area === "machine" || c.area === "insights" || c.area === "todos" || (c.area === "radar" && !c.context.item)) setConvJump((n) => n + 1);
    if (c.side) {
      writePersistentState(`chat.focusSide.${c.document_id}`, c.thread_id);
      setTimeout(() => window.dispatchEvent(new Event("waw-focus-side")), 0);
    }
    const chatOf = (key: string) => writePersistentState(key, c.path);
    switch (c.area) {
      case "pr":
        restoreThreadRef.current = c.thread_id;
        openPr(String(x.repo), Number(x.number));
        return;
      case "dev":
        openDev(String(x.dev_id));
        setDevFocus({ id: c.thread_id, at: Date.now() });
        return;
      case "chat":
        openChats({ ws: c.workspace_id, path: c.path });
        return;
      case "local":
        chatOf(`local.chat.${x.target}`);
        chatLocal(String(x.target), x.kind === "file" ? "file" : "folder");
        return;
      case "machine":
        chatOf(`machine.chat.${x.machine}`);
        setMachineName(String(x.machine));
        if (machineChatPane.folded) machineChatPane.setFolded(false);
        setView("machines");
        return;
      case "insights":
        if (x.chat) {
          chatOf(`trend.chat.${x.repo}`);
          tabSet("waw.insights.tab", "chat");
        }
        setInsightsRepo(String(x.repo));
        setView("insights");
        return;
      case "todos":
        setTodoNav((n) => ({ ...n, id: String(x.todo), reveal: true }));
        setView("todos");
        return;
      case "radar":
        if (!x.item) {
          if (x.chat) chatOf("trend.chat.AI Radar");
          setRadarNav(x.chat ? { tab: "chat" } : radarNav);
          setView("radar");
          return;
        }
    }
    if (c.workspace_id !== getWorkspace()) switchWorkspace(c.workspace_id, false);
    restoreThreadRef.current = c.thread_id;
    if (!panelOpen) updatePrefs({ panelOpen: true });
    void openDocument(c.path).then((ok) => { if (ok) setMobilePane("chat"); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openPr, openDev, openChats, openDocument, switchWorkspace, machineChatPane, radarNav, panelOpen]);

  // the To-do list: a to-do's ✓ To-do badge opens it there; its "Open it" goes back to the new thing where it was seen
  const showTodo = useCallback((id: string) => {
    setTodoNav((n) => ({ ...n, id, reveal: true }));
    updatePrefs({ sidebarView: "todos", listOpen: true });
    setView("todos");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useOpenTodo(showTodo);
  const openTodoSource = useCallback((t: Todo) => {
    const key = t.source_key ?? "";
    const id = key.slice(2);
    if (t.name_key && t.repo) focusNewThing(t.repo, t.name_key);
    if (t.source === "insights" && t.repo) {
      if (key.startsWith("r:")) setInsightsJump({ repo: t.repo, open: { kind: "report", id } });
      else if (t.source_path) setInsightsJump({ repo: t.repo, open: { kind: "file", path: t.source_path } });
      setInsightsRepo(t.repo);
      updatePrefs({ sidebarView: "insights", listOpen: true });
      setView("insights");
    } else if (t.source === "radar") {
      setRadarNav(key.startsWith("r:") ? { tab: "reports", report: id } : { tab: "digest", day: id, weekly: key.startsWith("w:") });
      updatePrefs({ sidebarView: "radar", listOpen: true });
      setView("radar");
    } else return;
    setConvJump((n) => n + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // focus mode (a PR in front only): Alt+Shift+F toggles it; Escape ends it when nothing else (a box, a menu, a dialog) takes the key
  useEffect(() => {
    if (!focusAvailable) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && e.shiftKey && !e.ctrlKey && !e.metaKey && e.code === "KeyF") { e.preventDefault(); toggleFocusRef.current(); return; }
      if (e.key !== "Escape" || e.defaultPrevented || !focusModeRef.current) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.closest("[role=dialog], [role=menu], .modal, dialog"))) return;
      toggleFocusRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focusAvailable]);

  // ---------------------------------------------------------------- global events
  useEffect(() => {
    if (!authed) return;
    return subscribeGlobal((ev) => {
      if (ev.type === "tree_changed") {
        // the tree reloads only the folders that changed; the diff view (whole-folder diff) at most every 2 s
        notifyTreeChanged({ ws: ev.workspace_id ?? null, dirs: Array.isArray(ev.dirs) ? ev.dirs : null });
        if (diffThrottle.current === undefined) {
          diffThrottle.current = window.setTimeout(() => {
            diffThrottle.current = undefined;
            setDiffTick((t) => t + 1);
          }, 2000);
        }
      }
      if (ev.type === "watcher_ready") setWatcherReady(true);
      if (ev.type === "named_workspace_changed" && ev.id && ev.id !== namedRef.current && !ownNamedWorkspaceSwitch()) {
        // another tab or browser switched the server's window to another workspace: follow it
        notify("Another tab or browser switched to a different workspace; reloading…");
        localStorage.setItem("waw.namedWorkspace", ev.id);
        window.setTimeout(() => window.location.reload(), 1200);
      }
      if (ev.type === "workspaces_changed") {
        void refreshWorkspaces();
        setTreeKey((k) => k + 1);
      }
      const sameRoot = !ev.workspace_id || ev.workspace_id === getWorkspace();
      if (ev.type === "file_changed" && sameRoot && doc && (ev.document_id === doc.document_id || ev.path === doc.path)) {
        if (ev.missing) setChanged({ missing: true });
        else if (ev.sha256 && ownSaves.current.has(ev.sha256)) {
          /* our own save from the editor: not an external change */
        } else if (ev.sha256 && ev.sha256 !== doc.sha256) setChanged({ sha256: ev.sha256 });
        else if (!ev.sha256) setChanged({});
        void refreshThreads(doc.document_id);
      }
      if (ev.type === "terminal_state") void refreshTerminals();
      if (ev.type === "lock_violation") notify(ev.message ?? `${ev.path} is locked but was modified during an agent turn.`);
      if (ev.type === "job_event" && ev.status === "completed" && doc) {
        setTreeKey((k) => k + 1);
      }
    });
  }, [authed, doc, refreshThreads, refreshTerminals, refreshWorkspaces]);

  // ---------------------------------------------------------------- jobs
  const onJobFinished = useCallback(
    (job: LiveJob) => {
      if (doc) void refreshThreads(doc.document_id);
      void refreshSessions();
      if (job.status === "failed" && job.error) notify(`Agent failed: ${job.error.code}`);
    },
    [doc, refreshThreads, refreshSessions, notify],
  );
  const liveJob = useJobStream(liveJobId, onJobFinished);

  // resume streaming for a running message when a thread is opened (e.g. after reload)
  useEffect(() => {
    const t = threads.find((x) => x.id === activeThread);
    const running = t?.messages.find((m) => m.role === "agent" && ["queued", "running", "waiting_provider_permission"].includes(m.status) && m.job_id);
    if (running && running.job_id && running.job_id !== liveJobId) setLiveJobId(running.job_id);
  }, [threads, activeThread, liveJobId]);

  const createThread = useCallback(
    async (anchor: SelectionAnchor, question: string, sessionChoice: string | null, modelChoice?: ModelChoiceValue | null, items?: MixedItem[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => {
      if (!doc) return;
      const r = await post<{ thread_id: string; job_id: string }>(
        `/documents/${doc.document_id}/threads`,
        { ...anchor, version_sha256: doc.sha256, question, session_id: sessionChoice ?? undefined, model_choice: modelChoice ?? undefined, ...inputsBody(items), answer_format: answerFormat,
          agent_config: agentConfig && Object.keys(agentConfig).length ? agentConfig : undefined },
        { idempotencyKey: newIdempotencyKey() },
      );
      pendingSelection.current = null;
      await refreshThreads(doc.document_id);
      const d = await get<OpenDocument>(`/documents/open?path=${encodeURIComponent(doc.path)}`);
      setDoc((cur) => (cur ? { ...cur, default_session_id: d.default_session_id } : cur));
      // a fast agent may have edited the file already: this open recorded that version, so the watcher will not announce it
      if (d.sha256 !== doc.sha256 && !ownSaves.current.has(d.sha256)) setChanged({ sha256: d.sha256 });
      void refreshSessions();
      setActiveThread(r.thread_id);
      setLiveJobId(r.job_id);
      setMobilePane("chat");
    },
    [doc, refreshThreads, refreshSessions],
  );

  const reply = useCallback(
    async (threadId: string, text: string, sessionChoice: string | null, items?: MixedItem[], agentConfig?: AgentConfig) => {
      const r = await post<{ job_id: string }>(`/threads/${threadId}/messages`, { text, session_id: sessionChoice ?? undefined, ...inputsBody(items),
        agent_config: agentConfig && Object.keys(agentConfig).length ? agentConfig : undefined }, { idempotencyKey: newIdempotencyKey() });
      if (doc) await refreshThreads(doc.document_id);
      void refreshSessions();
      setLiveJobId(r.job_id);
    },
    [doc, refreshThreads, refreshSessions],
  );

  const retry = useCallback(
    async (threadId: string, messageId: string, sessionChoice: string | null) => {
      try {
        const r = await post<{ job_id: string }>(`/threads/${threadId}/retry`, { message_id: messageId, session_id: sessionChoice ?? undefined });
        if (doc) await refreshThreads(doc.document_id);
        setLiveJobId(r.job_id);
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [doc, refreshThreads, notify],
  );

  const cancel = useCallback(
    async (jobId: string) => {
      try {
        await post(`/jobs/${jobId}/cancel`);
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [notify],
  );

  const permission = useCallback(
    async (jobId: string, requestId: string, decision: string) => {
      try {
        await post(`/jobs/${jobId}/permission-decisions`, { request_id: requestId, decision });
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [notify],
  );

  const markReviewed = useCallback(
    async (anchor: SelectionAnchor) => {
      if (!doc) return;
      try {
        await post(`/documents/${doc.document_id}/review-marks`, { version_sha256: doc.sha256, anchor });
        await refreshThreads(doc.document_id);
        notify("Marked as reviewed.");
      } catch (e) {
        const ae = e as ApiError;
        notify(ae.code === "DOCUMENT_VERSION_CONFLICT" ? "The document changed; refresh before marking." : ae.message);
      }
    },
    [doc, refreshThreads, notify],
  );

  const reanchor = useCallback(
    async (anchor: SelectionAnchor) => {
      if (!doc || !activeThread) return;
      try {
        await put(`/threads/${activeThread}/anchor`, { ...anchor, version_sha256: doc.sha256 });
        setReanchorArmed(false);
        await refreshThreads(doc.document_id);
        notify("Discussion reanchored.");
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [doc, activeThread, refreshThreads, notify],
  );

  const refreshDoc = useCallback(() => {
    if (doc) void openDocument(doc.path, true);
  }, [doc, openDocument]);

  const toggleLock = useCallback(
    async (path: string, locked: boolean, ws: string | null = getWorkspace()) => {
      try {
        if (locked) {
          const reason = window.prompt(`Lock ${path || "the whole folder"}? The app and app-driven agent turns will not modify it (your terminal is unrestricted). Optional reason:`, "");
          if (reason === null) return;
          await post("/locks", { path, reason: reason || null }, { workspace: ws });
          notify(`Locked ${path || "folder"}.`);
        } else {
          await del(`/locks?path=${encodeURIComponent(path)}`, { workspace: ws });
          notify(`Unlocked ${path || "folder"}.`);
        }
        setTreeKey((k) => k + 1);
        if (ws === getWorkspace() && doc && (doc.path === path || (path === "" || doc.path.startsWith(path + "/")))) void openDocument(doc.path, true);
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [doc, notify, openDocument],
  );

  const logout = async () => {
    try {
      await flushUiState(); // the layout's last changes belong to this account
      await post("/auth/logout");
    } finally {
      setCsrf(null);
      setAuthed(false);
      setBoot(null);
      setDoc(null);
    }
  };

  const activeThreadObj = useMemo(() => threads.find((t) => t.id === activeThread) ?? null, [threads, activeThread]);

  // Remember which discussion is open so "Recent" can restore it later (server-side, per document).
  const lastSavedThread = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!doc) return;
    if (lastSavedThread.current === activeThread) return;
    lastSavedThread.current = activeThread;
    void put(`/documents/${doc.document_id}/reading-state`, { active_thread_id: activeThread }).catch(() => undefined);
  }, [doc, activeThread]);
  useEffect(() => {
    lastSavedThread.current = undefined;
  }, [doc?.document_id]);

  const openRecent = useCallback(
    (item: RecentItem) => {
      setShowRecent(false);
      const pr = item.path.match(/^\.waw-github\/([^/]+)\/([^/]+)\/(\d+)\.md$/);
      if (pr) {
        restoreThreadRef.current = item.last_thread_id;
        openPr(`${pr[1]}/${pr[2]}`, Number(pr[3]));
        return;
      }
      if (item.workspace_id && item.workspace_id !== getWorkspace()) switchWorkspace(item.workspace_id, false);
      restoreThreadRef.current = item.last_thread_id;
      void openDocument(item.path);
      if (item.last_thread_id) setMobilePane("chat");
    },
    [openDocument, switchWorkspace, openPr],
  );
  const activeWsInfo = useMemo(() => workspaces.find((w) => w.id === activeWs) ?? null, [workspaces, activeWs]);
  const removeFolder = useCallback(
    async (w: WorkspaceInfo) => {
      const ok = await confirmAction({
        title: `Close the folder "${w.name}"?`,
        message: `${w.root}\n\nIt leaves this window and will not show again (also after a restart). Nothing is deleted on disk; its discussions, sessions and history are kept and come back if you add the folder again with +.`,
        confirmLabel: "Close folder",
      });
      if (!ok) return;
      try {
        await del(`/workspaces/${w.id}`);
        if (w.id === getWorkspace()) {
          const primary = workspaces.find((x) => x.primary) ?? workspaces.find((x) => x.id !== w.id);
          if (primary) switchWorkspace(primary.id);
        }
        await refreshWorkspaces();
        notify(`Closed ${w.name}.`);
      } catch (e) {
        notify((e as ApiError).message);
      }
    },
    [workspaces, switchWorkspace, refreshWorkspaces, notify],
  );
  // the middle column folded: the discussion panel takes its width (only when there is a panel to show)
  const localEditorFolded = localEditorFoldedRaw && !!localChat && !localChatPane.folded;
  const centerFolded = !!(focusMode ? focusPeek.center : prefs.centerFolded) && view === "document" && !!panelDoc && panelOpen && !isNarrow;
  const defaultSession = useMemo(() => sessions.find((s) => s.id === doc?.default_session_id), [sessions, doc?.default_session_id]);

  if (authed === null) return <div className="loading-screen">Loading…</div>;
  if (!authed) return <Login onDone={() => void loadUiState()} />; // the account's layout, then App afresh
  if (!boot) return <div className="loading-screen">Loading…</div>;

  const providerWarn = boot.default_provider_warning;

  return (
    <RefContext.Provider value={openRef}>
    <div
      className={`app ${sidebarOpen ? "" : "sidebar-collapsed"} ${panelOpen ? "" : "panel-collapsed"} pane-${mobilePane}`}
      style={{
        ["--reader-font" as string]: FONT_STACKS[prefs.readerFont],
        ["--reader-size" as string]: `${prefs.readerSize}px`,
        ["--reader-width" as string]: prefs.readerWidth ? `${prefs.readerWidth}px` : "none",
        ["--link-hl-color" as string]: prefs.linkHighlightColor,
        ["--link-hl-ms" as string]: String(prefs.linkHighlightMs),
        // the activity bar (Files · PR Review · PR Development) comes on top of the tree's own width
        ["--sidebar-width" as string]: sidebarOpen ? `${(fullRail ? 0 : listOpen ? fitted.side : FOLD_STRIP_PX) + ACTIVITY_BAR_PX}px` : `${FOLD_STRIP_PX}px`,
        ["--panel-width" as string]: panelOpen ? `${fitted.panel}px` : "36px",
      }}
    >
      <header className="topbar">
        <button
          className={`btn small toggle files-toggle ${sidebarOpen ? "on" : ""}`}
          onClick={() => setSidebarOpen((s) => !s)}
          title={sidebarOpen ? "Hide the sidebar (Wiki, Local files, Reviews, PR Development)" : "Show the sidebar (Wiki, Local files, Reviews, PR Development)"}
          aria-pressed={sidebarOpen}
          data-testid="toggle-sidebar"
          data-state={sidebarOpen ? "open" : "closed"}
        >
          <span className="toggle-glyph" aria-hidden="true">{sidebarOpen ? "◧" : "◨"}</span> Sidebar
        </button>
        <span className="brand-mark">W</span>
        <span className="brand-title">Wiki Reader</span>
        <span role="status" aria-live="polite" hidden={!todosLate}>
          {todosLate > 0 && <button className="btn small todo-alarm" data-testid="todo-alarm" title="Show all overdue to-dos" onClick={() => {
            setTodoNav({ ...TODO_NAV, overdue: true, sort: "due", reveal: true });
            updatePrefs({ sidebarView: "todos", listOpen: true });
            setView("todos");
            setMobilePane("doc");
          }}>⚠ {todosLate} overdue</button>}
        </span>
        <span className="nav-arrows">
          <button className="icon-btn small" disabled={!navBack.current.length} onClick={() => void navGo(-1)} title="Back to where you were before following a link (Alt+←)" aria-label="Back" data-testid="nav-back">←</button>
          <button className="icon-btn small" disabled={!navFwd.current.length} onClick={() => void navGo(1)} title="Forward (Alt+→)" aria-label="Forward" data-testid="nav-forward">→</button>
        </span>
        <WorkspaceMenu initial={boot.named_workspaces} onNew={() => setShowNewWorkspace(true)} beforeSwitch={confirmLeaveEditor} onNotify={notify} />
        {workspaces.filter((w) => w.available).length > 1 ? (
          <select className="ws-switch hide-mobile" value={activeWs ?? ""} onChange={(e) => switchWorkspace(e.target.value)} title="Folder (wiki) the window is working in" data-testid="workspace-switch">
            {workspaces.filter((w) => w.available).map((w) => (
              <option key={w.id} value={w.id}>{w.name}{w.git?.branch ? ` · ${w.git.branch}` : ""}</option>
            ))}
          </select>
        ) : (
          <span className="muted small hide-mobile" title={activeWsInfo?.root ?? boot.workspace.root}>{activeWsInfo?.name ?? boot.workspace.name}{(activeWsInfo?.git ?? boot.workspace.git)?.branch ? ` · ${(activeWsInfo?.git ?? boot.workspace.git)!.branch}` : ""}</span>
        )}
        <span className="spacer" />
        {panelDoc && view !== "agents" && view !== "insights" && view !== "radar" && view !== "todos" && !terminalMode && (
          <div className="session-area" data-testid="session-area">
            <span className="muted small hide-mobile">Document session</span>
            <button className="btn small session-btn" onClick={() => setShowSessions(true)} data-testid="session-button" title="Choose or link the session new discussions use">
              {defaultSession ? <SessionChip session={defaultSession} /> : <>No session bound · choose…</>}
            </button>
            <button className="btn small" onClick={() => setShowSessions(true)} data-testid="new-session-button">+ New session</button>
            {!isPrDoc && <button className="btn small" onClick={() => setShowPreview(true)} title="Ask the agent for a change in an isolated copy and review the diff before applying" disabled={!!panelDoc.lock}>Preview change</button>}
            {!isPrDoc && <button className={`btn small toggle ${panelDoc.lock ? "on" : ""}`} onClick={() => void toggleLock(panelDoc.lock && panelDoc.lock.path !== panelDoc.path ? panelDoc.lock.path : panelDoc.path, !panelDoc.lock)} title={panelDoc.lock ? `Locked${panelDoc.lock.path !== panelDoc.path ? ` by folder ${panelDoc.lock.path || "(workspace)"}` : ""} — click to unlock` : "Lock this document (read-only for the app and app-driven agents)"} data-testid="doc-lock-toggle" aria-pressed={!!panelDoc.lock}>
              {panelDoc.lock ? "🔒 Locked" : "🔓 Lock"}
            </button>}
          </div>
        )}
        <nav className="view-tabs">
          <button className={view === "document" ? "active" : ""} onClick={() => setView("document")} data-testid="view-document">Document</button>
          <button className={view === "terminal" && !terminalMode ? "active" : ""} onClick={() => { if (terminalMode) updatePrefs({ sidebarView: "files" }); setView("terminal"); }} data-testid="view-terminal">Terminal</button>
          <button className={view === "chats" ? "active" : ""} onClick={() => openChats(chatTarget ?? { ws: getWorkspace() ?? "", path: null })} title="Chat with a project (a folder of this window) directly" data-testid="view-chats">Chats</button>
          <button
            className={view === "diff" ? "active" : ""}
            onClick={() => (doc ? openDiff(doc.path, false) : openDiff("", true))}
            data-testid="view-diff"
            title={doc ? `Review uncommitted changes of ${doc.path} (use ± in the file tree for a folder)` : "Review uncommitted changes of the workspace"}
          >
            Diff
          </button>
        </nav>
        <button className="btn small" onClick={() => { setRecentKey((k) => k + 1); setShowRecent(true); }} title="Documents and discussions you worked on, newest first" data-testid="recent-button">Recent</button>
        <span className="font-settings-anchor">
          <button className="btn small" onClick={() => setShowFonts((v) => !v)} title="Font style and size" data-testid="font-button">Aa</button>
          {showFonts && <FontSettings prefs={prefs} onChange={updatePrefs} onClose={() => setShowFonts(false)} />}
        </span>
        <AccountMenu identity={boot.identity} onSignOut={() => void logout()} onNotify={notify} />
      </header>

      {providerWarn && <div className="banner warn">{providerWarn}</div>}
      {boot.settings.watcher_error && <div className="banner warn">{boot.settings.watcher_error}</div>}
      {!watcherReady && <div className="banner">The file watcher is still indexing this workspace; until it finishes, use the ↻ button in the file tree to see new files and changes.</div>}

      <TeamSession.Provider value={teamSession}>
      <main className={`layout view-${view === "diff" || view === "chats" || view === "development" || view === "local" || view === "agents" || view === "insights" || view === "radar" || view === "todos" || view === "machines" || view === "agentstudio" || view === "engineering" || view === "sessions" ? "terminal" : view} ${view === "diff" ? "view-diff" : ""} ${view === "chats" ? "view-chats" : ""} ${view === "document" && !panelDoc ? "no-panel" : ""} ${centerFolded ? "center-folded" : ""}`} data-testid="layout">
        <aside className={`sidebar with-activity ${listOpen ? "" : "list-folded"}`} data-list={listOpen ? "open" : "folded"}>
          {!sidebarOpen && (
            <button className="sidebar-strip" onClick={() => setSidebarOpen(() => true)} title="Show the sidebar" aria-label="Show the sidebar" data-testid="sidebar-unhide">
              <span>›</span><span className="fold-strip-label">Sidebar</span>
            </button>
          )}
          <nav className="activity-bar" aria-label="Sidebar views">
            <ActivityButtons order={orderOf(prefs.activityOrder)} onOrder={(o) => updatePrefs({ activityOrder: o })} buttons={{
              files: <button className={sidebarView === "files" ? "active" : ""} onClick={() => { if (sidebarView === "files") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "files", listOpen: true }); if (view === "development" || view === "local" || view === "agents" || view === "insights" || view === "radar" || view === "todos" || view === "machines" || view === "agentstudio" || view === "engineering" || view === "sessions" || sidebarView === "terminal") setView("document"); }} title="Wiki: read, discuss and edit the wiki folders with the agent" aria-label="Wiki" aria-pressed={sidebarView === "files"} data-testid="activity-files">
                <WikiIcon size={20} />
              </button>,
              sessions: <button className={sidebarView === "sessions" ? "active" : ""} onClick={() => { if (sidebarView === "sessions" && view === "sessions") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "sessions", listOpen: true }); setView("sessions"); }}
                title="Agent sessions: every recent discussion and chat (side questions included) of all parts — switch to one in a click" aria-label="Agent sessions" aria-pressed={sidebarView === "sessions"} data-testid="activity-sessions">
                <SessionsIcon size={20} />
                {convShown.some((c) => c.state === "needs_you") ? <span className="activity-badge alarm" title="A session waits for you">!</span>
                  : convShown.some((c) => c.state === "running") ? <span className="activity-badge quiet" title="Sessions the agent is working in">{convShown.filter((c) => c.state === "running").length}</span> : null}
              </button>,
              local: <button className={sidebarView === "local" ? "active" : ""} onClick={() => { if (sidebarView === "local") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "local", listOpen: true }); setLocalUsed(true); setView("local"); }} title="Local files: browse and edit any folder or file on the server, like a file manager" aria-label="Local files" aria-pressed={sidebarView === "local"} data-testid="activity-local">
                <FilesIcon size={20} />
              </button>,
              reviews: hub?.available ? (
                <button className={sidebarView === "reviews" ? "active" : ""} onClick={() => { if (sidebarView === "reviews") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "reviews", listOpen: true }); if (view === "development" || view === "local" || view === "agents" || view === "insights" || view === "radar" || view === "todos" || view === "machines" || view === "agentstudio" || view === "engineering" || view === "sessions" || sidebarView === "terminal") setView("document"); }} title="Pull requests waiting for your review" aria-label="Reviews" aria-pressed={sidebarView === "reviews"} data-testid="activity-reviews">
                  <PullRequestIcon size={20} />
                  {reviewBadge(reviews.queue) > 0 && <span className="activity-badge" data-testid="activity-reviews-badge">{reviewBadge(reviews.queue)}</span>}
                </button>
              ) : null,
              development: <button className={sidebarView === "development" ? "active" : ""} onClick={() => { if (sidebarView === "development") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "development", listOpen: true }); if (devId) setView("development"); }} title="PR Development: develop new or existing pull requests with an editor and the agent" aria-label="PR Development" aria-pressed={sidebarView === "development"} data-testid="activity-development">
                <CodeIcon size={20} />
              </button>,
              agents: <button className={sidebarView === "agents" ? "active" : ""} onClick={() => { if (sidebarView === "agents") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "agents", listOpen: true }); setView("agents"); }} title="Agents: monitor the status and health of agent sessions" aria-label="Agents" aria-pressed={sidebarView === "agents"} data-testid="activity-agents">
                <DashboardIcon size={20} />
                {alarms > 0 && <span className="activity-badge alarm" data-testid="activity-agents-badge" title={`${alarms} session(s) need you`}>{alarms}</span>}
              </button>,
              terminal: <button className={sidebarView === "terminal" ? "active" : ""} onClick={() => { if (sidebarView === "terminal") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "terminal", listOpen: true }); setView("terminal"); }}
                title="Terminal: shells on the server (tmux; they keep running when the page closes)" aria-label="Terminal" aria-pressed={sidebarView === "terminal"} data-testid="activity-terminal">
                <TerminalIcon size={20} />
                {terminals.some((t) => t.state === "live") && <span className="activity-badge quiet" title={`${terminals.filter((t) => t.state === "live").length} live terminal(s)`}>{terminals.filter((t) => t.state === "live").length}</span>}
              </button>,
              insights: <button className={sidebarView === "insights" ? "active" : ""} onClick={() => { if (sidebarView === "insights") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "insights", listOpen: true }); setView("insights"); }}
                title="Repo Insights: summaries of what happens in repositories — issues, PRs, commits, RFCs, XPU highlights — over any period" aria-label="Repo Insights" aria-pressed={sidebarView === "insights"} data-testid="activity-insights">
                <InsightsIcon size={20} />
                {insightsUnread.total > 0 && <span className="activity-badge unread" data-testid="activity-insights-badge"
                  title={`${insightsUnread.total} new thing(s) not read yet (${insightsUnread.mode === "daily" ? "daily summaries" : insightsUnread.mode === "reports" ? "reports" : "daily summaries + reports"})`}>
                  {insightsUnread.total > 99 ? "99+" : insightsUnread.total}</span>}
              </button>,
              radar: <button className={sidebarView === "radar" ? "active" : ""} onClick={() => { if (sidebarView === "radar") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "radar", listOpen: true }); setView("radar"); }}
                title="AI Radar: what is new in AI / deep learning — papers, models, releases, lab blogs — in daily and weekly digests, with the trends" aria-label="AI Radar" aria-pressed={sidebarView === "radar"} data-testid="activity-radar">
                <RadarIcon size={20} />
                {radarFresh && <span className="activity-badge unread" title="A new digest" data-testid="activity-radar-badge">•</span>}
              </button>,
              todos: <button className={sidebarView === "todos" ? "active" : ""} onClick={() => { if (sidebarView === "todos") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "todos", listOpen: true }); setView("todos"); }}
                title="To-do list: the new things of Repo Insights and AI Radar (and your own) to follow up — status, notes, due dates, GitHub assignees and issues" aria-label="To-do list" aria-pressed={sidebarView === "todos"} data-testid="activity-todos">
                <TodoIcon size={20} />
                {todosLate > 0 && <span className="activity-badge todos-late" title={`${todosLate} to-do(s) overdue`} data-testid="activity-todos-badge">{todosLate > 99 ? "99+" : todosLate}</span>}
              </button>,
              machines: <button className={sidebarView === "machines" ? "active" : ""} onClick={() => { if (sidebarView === "machines") { updatePrefs({ listOpen: !listOpen }); if (listOpen) return; } updatePrefs({ sidebarView: "machines", listOpen: true }); setView("machines"); }}
                title="Machines: this server and SSH machines to work on — connection checks, host keys, keys, what they have" aria-label="Machines" aria-pressed={sidebarView === "machines"} data-testid="activity-machines">
                <ServerIcon size={20} />
                {machinesState.machines.some((m) => m.status !== "online" && m.status !== "unknown") && <span className="activity-badge alarm" title="A machine is not reachable">!</span>}
              </button>,
              agentstudio: <button className={studioRail ? "active" : ""} onClick={() => {
                updatePrefs({ sidebarView: "agentstudio" });
                setView("agentstudio");
                setMobilePane("doc");
              }}
                title="Agent Studio: teams, runs, workflows, Skill packages, component library and projects" aria-label="Agent Studio" aria-pressed={sidebarView === "agentstudio"} data-testid="activity-agentstudio">
                <StudioIcon size={20} />
              </button>,
              engineering: <button className={sidebarView === "engineering" ? "active" : ""} onClick={() => {
                updatePrefs({ sidebarView: "engineering" });
                setView("engineering");
                setMobilePane("doc");
              }}
                title="Engineering: repositories, backlog, teams, missions and pull requests — from issue to reviewed change" aria-label="Engineering" aria-pressed={sidebarView === "engineering"} data-testid="activity-engineering">
                <EngineeringIcon size={20} />
              </button>,
            }} />
            <span className="activity-spacer" />
            {!fullRail && <button onClick={() => updatePrefs({ listOpen: !listOpen })} title={listOpen ? "Fold the list (folders, projects, pull requests…) — click the current icon to unfold it again" : "Show the list"}
              aria-label={listOpen ? "Fold the list" : "Show the list"} aria-pressed={!listOpen} data-testid="sidebar-list-fold">{listOpen ? "«" : "»"}</button>}
          </nav>
          {sidebarOpen && !listOpen && !fullRail && (
            <button className="sidebar-strip" onClick={() => updatePrefs({ listOpen: true })} title="Show the list" aria-label="Show the list" data-testid="sidebar-list-unfold">
              <span>›</span><span className="fold-strip-label">{SIDEBAR_VIEW_NAMES[sidebarView]}</span>
            </button>
          )}
          <div className="sidebar-content" style={{ display: sidebarView === "files" ? undefined : "none" }}>
            <FileTree
              workspaces={workspaces.length ? workspaces : [{ id: boot.workspace.id, name: boot.workspace.name, root: boot.workspace.root, primary: true, configured: true, available: true, git: boot.workspace.git, watcher: null }]}
              activeWorkspace={activeWs}
              selectedPath={doc?.path ?? null}
              onOpen={(ws, p) => {
                if (ws !== getWorkspace()) switchWorkspace(ws, false);
                void openDocument(p);
              }}
              onOpenDiff={(ws, p, isDir) => {
                if (ws !== getWorkspace()) switchWorkspace(ws, false);
                openDiff(p, isDir);
              }}
              onToggleLock={(ws, p, l) => void toggleLock(p, l, ws)}
              onAddFolder={() => setShowAddFolder(true)}
              onRemoveFolder={(w) => void removeFolder(w)}
              onOpenChats={(ws, about) => openChats({ ws, path: null, about: about ?? null })}
              onCreated={(ws, p, kind, openable) => {
                if (kind !== "file") return notify(`Created folder ${p}.`);
                if (!openable) return notify(`Created ${p}.`);
                if (ws !== getWorkspace()) switchWorkspace(ws, false);
                setEditNext(p);
                void openDocument(p);
              }}
              refreshKey={treeKey}
              searchFocus={searchFocus}
              onOpenMatch={(ws, p, frag) => {
                pushNav();
                if (ws !== getWorkspace()) {
                  switchWorkspace(ws, false);
                  if (getWorkspace() !== ws) return; // stayed (unsaved edits)
                }
                setView("document");
                setMobilePane("doc");
                if (docPathRef.current === p && doc?.workspace_id === ws) return setPendingFragment(frag);
                void openDocument(p).then((ok) => { if (ok) setPendingFragment(frag); });
              }}
            />
          </div>
          {sidebarView === "reviews" && (
            <div className="sidebar-content">
              <ReviewsPanel onOpen={(pr) => openPr(pr.repo, pr.number, `#${pr.number} ${pr.title}`)} onOpenPr={openPr} activePr={view === "document" ? prTab : null} />
            </div>
          )}
          {sidebarView === "local" && (
            <div className="sidebar-content">
              <LocalPanel activePath={view === "local" ? localActive : null} reveal={localReveal} onOpen={(p) => { setLocalUsed(true); setView("local"); setLocalOpen({ path: p, at: Date.now() }); }}
                onClosedFile={(from, to) => setLocalRenamed({ from, to, at: Date.now() })} onChat={chatLocal} />
            </div>
          )}
          {sidebarView === "sessions" && (
            <div className="sidebar-content">
              <ConversationsPanel items={conversations.items} error={conversations.error} active={view === "sessions" ? null : convOpen} onOpen={openConversation}
                onShowAll={() => setView("sessions")} onChanged={() => void conversations.reload()} />
            </div>
          )}
          {sidebarView === "agents" && (
            <div className="sidebar-content">
              <AgentsPanel workspaces={workspaces} watched={watched} onWatched={setWatched} onAutoChanged={() => setAutoVersion((n) => n + 1)} />
            </div>
          )}
          {sidebarView === "insights" && (
            <div className="sidebar-content">
              <InsightsPanel active={insightsRepo} onOpen={(r) => { setInsightsRepo(r); setView("insights"); }} unread={insightsUnread} />
            </div>
          )}
          {sidebarView === "radar" && (
            <div className="sidebar-content">
              <RadarPanel nav={view === "radar" ? radarNav : null} onNav={(n) => { setRadarNav(n); setView("radar"); }} owner={!!hub?.available} />
            </div>
          )}
          {sidebarView === "todos" && (
            <div className="sidebar-content">
              <TodoPanel todos={todoList.todos} nav={todoNav} onNav={(n) => { setTodoNav(n); setView("todos"); }} />
            </div>
          )}
          {sidebarView === "machines" && (
            <div className="sidebar-content">
              <MachinesPanel machines={machinesState.machines} active={view === "machines" ? currentMachine?.name ?? null : null}
                onOpen={(n) => { setMachineName(n); setView("machines"); }} onAdd={() => setAddMachine(true)}
                onChat={(n) => { setMachineName(n); setView("machines"); machineChatPane.setFolded(false); }}
                onTerminal={(t) => { void refreshTerminals(); setActiveTerminal(t.id); updatePrefs({ sidebarView: "terminal", listOpen: true }); setView("terminal"); }}
                onRenamed={machinesState.reload} />
            </div>
          )}
          {sidebarView === "terminal" && (
            <div className="sidebar-content">
              <TerminalsPanel terminals={terminals} activeId={activeTerminal} onActive={(id) => { setActiveTerminal(id); setView("terminal"); }} onChanged={refreshTerminals}
                available={!!boot.terminal_info?.tmux_available} machines={machinesState.machines.filter((m) => m.kind === "machine" && m.source !== "server").map((m) => m.name)} />
            </div>
          )}
          {sidebarView === "development" && (
            <div className="sidebar-content">
              <DevPanel activeId={view === "development" ? devId : null} workspaces={workspaces} onOpen={(id, discuss) => { openDev(id || null); setDiscussDev(discuss ? id : null); }}
                onOpenPr={hub?.available ? openPr : undefined}
                preset={devPreset} onPresetUsed={() => setDevPreset(null)} onFold={() => updatePrefs({ listOpen: false })} />
            </div>
          )}
          {sidebarOpen && listOpen && !fullRail && <Resizer side="right" onResize={resizeSidebar} onEnd={persistPrefs} onFold={() => updatePrefs({ listOpen: false })} label="side list" testId="sidebar-fold"
            other={view === "document" && panelDoc && panelOpen && !centerFolded ? { label: "document", onFold: () => updatePrefs({ centerFolded: true }), testId: "sidebar-fold-other" }
              : view === "local" && localChat && !localChatPane.folded && !localEditorFolded ? { label: "file editor", onFold: () => setLocalEditorFolded(true), testId: "sidebar-fold-other" } : undefined} />}
        </aside>

        <section className="center" style={{ display: view === "document" ? undefined : "none" }}>
          {centerFolded && (
            <button className="center-fold-strip" onClick={() => updatePrefs({ centerFolded: false })} title="Show the document / PR again" data-testid="center-unfold">
              <span>›</span><span className="center-fold-label">{prTab ? `#${prTab.number}` : doc ? doc.path.split("/").pop() : "Document"}</span>
            </button>
          )}
          <div className="doc-tabs-row">
          <DocTabs
            tabs={(workspaces.length ? docTabs.filter((t) => !isChatPath(t.path)).filter((t) => t.ws === PR_TABS || workspaces.some((w) => w.id === t.ws && w.available)) : docTabs).filter((t) => t.ws !== PR_TABS || !!hub?.available)}
            active={prTab ? { ws: PR_TABS, path: `${prTab.repo}#${prTab.number}` } : doc ? { ws: activeWs ?? "", path: doc.path } : null}
            workspaces={workspaces}
            onActivate={activateDocTab}
            onClose={closeDocTab}
            onCloseMany={closeDocTabs}
            onReorder={(moved, target) =>
              setDocTabs((tabs) => {
                const from = tabs.findIndex((x) => sameTab(x, moved));
                const to = tabs.findIndex((x) => sameTab(x, target));
                if (from < 0 || to < 0) return tabs;
                const out = [...tabs];
                out.splice(from, 1);
                out.splice(to, 0, moved);
                return out;
              })
            }
          />
          {prTab && hub?.available && (() => {
            const queueShown = sidebarOpen && listOpen && sidebarView === "reviews";
            return (
              <div className="workspace-controls" role="toolbar" aria-label="Review workspace layout" data-testid="workspace-controls">
                <button className={`btn small toggle ${queueShown ? "on" : ""}`} aria-pressed={queueShown} data-testid="ws-toggle-queue"
                  onClick={() => updatePrefs(queueShown ? { listOpen: false } : { listOpen: true, ...(sidebarOpen ? {} : { sidebarOpen: true }), ...(sidebarView === "reviews" ? {} : { sidebarView: "reviews" }) })}
                  title={queueShown ? "Fold the review queue" : "Show the review queue"}>
                  <span aria-hidden="true">☰</span><span className="ws-label"> Queue</span>
                </button>
                <button className={`btn small toggle ${panelDoc && panelOpen ? "on" : ""}`} aria-pressed={!!panelDoc && panelOpen} disabled={!panelDoc} data-testid="ws-toggle-discussion"
                  aria-label={`Agent discussion${panelDoc ? ` (${threads.length})` : ""}`}
                  onClick={() => setPanelOpen(!panelOpen, panelOpen ? { centerFolded: false } : {})}
                  title={!panelDoc ? "The agent discussion of this PR starts once you choose the agent's wiki (Agent wiki above)" : panelOpen ? `Fold the agent discussion of #${prTab.number}` : `Show the agent discussion of #${prTab.number}`}>
                  <span aria-hidden="true">💬</span><span className="ws-label"> Discussion</span>{panelDoc && <span className="ws-count" aria-hidden="true">{threads.length}</span>}
                </button>
                <button className={`btn small toggle ${focusMode ? "on" : ""}`} aria-pressed={focusMode} onClick={toggleFocus} data-testid="ws-focus"
                  aria-keyshortcuts="Alt+Shift+F"
                  title={focusMode ? "End focus mode: the queue and the discussion come back as they were (Esc, Alt+Shift+F)" : "Focus mode: fold the queue and the discussion, the PR takes the width (Alt+Shift+F)"}>
                  <span aria-hidden="true">{focusMode ? "⤡" : "⤢"}</span><span className="ws-label">{focusMode ? " Exit focus" : " Focus"}</span>
                </button>
              </div>
            );
          })()}
          </div>
          {docError && !prTab && <div className="banner warn">{docError}</div>}
          {prTab && hub?.available ? (
            <PrView
              key={`${prTab.repo}#${prTab.number}`}
              repo={prTab.repo}
              number={prTab.number}
              workspaces={workspaces}
              docReady={prTabDoc}
              onReady={(wsId, docPath, title) => {
                setDocTabs((tabs) => tabs.map((t) => (t.ws === PR_TABS && t.path === `${prTab.repo}#${prTab.number}` ? { ...t, title } : t)));
                if (wsId !== getWorkspace()) switchWorkspace(wsId, false);
                void openDocument(docPath, false, true); // the PR's discussions (panel); quiet: errors stay in the PR view
              }}
              onSend={createThread}
              sessions={sessions}
              defaultSessionId={doc?.default_session_id ?? null}
              defaultProvider={boot.default_provider}
              githubLogin={hub?.owner ?? null}
              onOpenPr={(r, n) => openPr(r, n)}
              onDiscussionsChanged={() => { if (doc) void refreshThreads(doc.document_id); }}
              onOpenChat={(ws, p) => openChats({ ws, path: p })}
              onDevelop={(r, n, wiki) => { updatePrefs({ sidebarView: "development" }); setDevPreset({ mode: "pr", github_repo: r, pr_number: n, wiki_workspace_id: wiki }); }}
            />
          ) : doc ? (
            <Reader
              doc={doc}
              threads={threads}
              marks={marks}
              activeThreadId={activeThread}
              changedNotice={changed}
              onRefresh={refreshDoc}
              onRelink={async () => {
                const p = window.prompt("Relink this document (and its discussions) to another file in the workspace. Relative path:", doc.path);
                if (!p) return;
                try {
                  const r = await post<{ path: string }>(`/documents/${doc.document_id}/relink`, { path: p });
                  await openDocument(r.path, true);
                  notify(`Relinked to ${r.path}.`);
                } catch (e) {
                  notify((e as ApiError).message);
                }
              }}
              onOpenThread={(id) => {
                setActiveThread(id);
                setMobilePane("chat");
              }}
              onSend={createThread}
              onMarkReviewed={(a) => void markReviewed(a)}
              onReanchor={reanchorArmed ? (a) => void reanchor(a) : null}
              onOpenInternalLink={(p, frag) => {
                pushNav();
                setPendingFragment(frag);
                if (p === doc.path) return; // same document: Reader scrolls via initialFragment
                void openDocument(p).catch(() => setPendingFragment(null));
              }}
              initialFragment={pendingFragment}
              onFragmentConsumed={() => setPendingFragment(null)}
              pendingSelectionRef={pendingSelection}
              tocOpen={prefs.tocOpen}
              onToggleToc={() => updatePrefs({ tocOpen: !prefs.tocOpen })}
              readerMode={prefs.readerMode}
              onReaderModeChange={(m) => updatePrefs({ readerMode: m })}
              startEditing={editNext !== null && editNext === doc.path}
              onEditingStarted={() => setEditNext(null)}
              officeView={prefs.officeView ?? "layout"}
              onOfficeViewChange={(v) => updatePrefs({ officeView: v })}
              onEdited={(sha) => {
                ownSaves.current.add(sha);
                notify("Saved.");
                void openDocument(doc.path, true);
              }}
              onDirtyChange={(d) => {
                editorDirty.current = d;
              }}
              sessions={sessions}
              defaultSessionId={doc.default_session_id}
              defaultProvider={boot.default_provider}
            />
          ) : (
            <div className="empty">
              <h2>Open a Markdown file</h2>
              <p className="muted">Pick a document from the file tree. Files appear as soon as they exist in the working tree — no commit or push required.</p>
              <h3>Recent work</h3>
              <RecentList onOpen={openRecent} refreshKey={recentKey} onNotify={notify} />
            </div>
          )}
        </section>

        <section className="center chats-center" style={{ display: view === "chats" ? undefined : "none" }}>
          {view === "chats" && (
            <ChatsPage
              workspaces={workspaces}
              target={chatTarget}
              onTarget={(t) => setChatTarget(t)}
              sessions={sessions}
              onNotify={notify}
              onReviewChanges={(ws) => {
                if (ws !== getWorkspace()) switchWorkspace(ws, false);
                openDiff("", true);
              }}
            />
          )}
        </section>
        <section className="center" style={{ display: view === "diff" ? undefined : "none" }}>
          {view === "diff" && diffTarget && (
            <DiffReview
              path={diffTarget.path}
              isDir={diffTarget.isDir}
              sessions={sessions}
              defaultProvider={boot.default_provider}
              refreshKey={treeKey + diffTick}
              onOpenDocument={(p) => void openDocument(p)}
              onOpenThread={(p, tid) => {
                restoreThreadRef.current = tid;
                void openDocument(p);
              }}
              onClose={() => setView("document")}
              onNotify={notify}
            />
          )}
        </section>

        {view === "insights" && authed && (
          <section className="center insights-center">
            <InsightsView key={convJump} repo={insightsRepo} sessions={sessions} jump={insightsJump}
              onOpenPrReview={hub?.available ? (r, n, t) => { updatePrefs({ sidebarView: "reviews", listOpen: true }); setView("document"); openPr(r, n, t ? `#${n} ${t}` : undefined); } : undefined} />
          </section>
        )}
        {view === "radar" && authed && (
          <section className="center insights-center">
            <RadarView key={convJump} nav={radarNav} onNav={setRadarNav} sessions={sessions} owner={!!hub?.available} onRead={async (r) => {
              fromRadar.current = true;
              if (r.pr) { openPr(r.pr.repo, r.pr.number); return; }
              if (await openDocument(r.path)) setDocTabs((tabs) => tabs.map((t) => (t.path === r.path ? { ...t, title: r.title } : t)));
            }} />
          </section>
        )}
        {view === "todos" && authed && (
          <section className="center insights-center">
            <TodoView key={convJump} todos={todoList.todos} err={todoList.err} onRetry={() => void todoList.reload()} nav={todoNav} onNav={setTodoNav} sessions={sessions} owner={!!hub?.available} onSource={openTodoSource} />
          </section>
        )}
        {keepStudio.current && authed && (
          <section className="center agentsys-center" data-testid="view-agentstudio" hidden={view !== "agentstudio"}>
            <AgentStudioView nav={studioNav} onNav={setStudioNav} machines={machinesState.machines} link={studioLink} hidden={view !== "agentstudio"} />
          </section>
        )}
        {view === "engineering" && authed && (
          <section className="center engineering-center" data-testid="view-engineering">
            <EngineeringView shown={view === "engineering"} onOpenStudio={openStudioProject} />
          </section>
        )}
        {view === "machines" && authed && (
          <section className="center machines-center">
            {currentMachine ? (() => {
              const hasChat = currentMachine.kind !== "bastion";
              const mainFolded = machineMainFoldedRaw && hasChat && !machineChatPane.folded;
              return (
              <div className={`machine-split ${mainFolded ? "main-folded" : ""}`}>
                {mainFolded && <FoldStrip label="Machine" onShow={() => setMachineMainFolded(false)} testId="machine-main-unfold" />}
                {!mainFolded && <div className="machine-main">
                  <MachineView machine={currentMachine} machines={machinesState.machines} allowed={machinesState.allowed} onChanged={machinesState.reload}
                    copies={machinesState.copies} applyForwarding={machinesState.applyForwarding}
                    providers={boot.providers} defaultProvider={boot.default_provider}
                    onDeleted={() => { setMachineName("local"); void machinesState.reload(); }}
                    onOpenTerminal={(t) => { void refreshTerminals(); setActiveTerminal(t.id); updatePrefs({ sidebarView: "terminal", listOpen: true }); setView("terminal"); }} />
                </div>}
                {hasChat && (
                  <>
                    {!mainFolded && <Splitter dir="x" side="after" pane={machineChatPane} label="agent" testId="machine-chat-splitter"
                      other={{ label: "machine page", onFold: () => setMachineMainFolded(true) }} />}
                    {!machineChatPane.folded && (
                      <div className="local-chat-pane machine-chat-pane" style={mainFolded ? undefined : { width: machineChatPane.size }}>
                        <LocalChat key={`${currentMachine.name}#${convJump}`} target={{ path: currentMachine.name, kind: "folder" }} sessions={sessions} workspaces={workspaces}
                          drive={{ name: currentMachine.name, label: currentMachine.label ?? currentMachine.name, local: currentMachine.source === "server" }}
                          onSessionsChanged={refreshSessions} onClose={() => machineChatPane.setFolded(true)} />
                      </div>
                    )}
                  </>
                )}
              </div>
              );
            })() : <div className="muted pad">Loading…</div>}
          </section>
        )}
        {addMachine && (
          <MachineDialog machines={machinesState.machines} allowed={machinesState.allowed} onClose={() => setAddMachine(false)}
            onSaved={async (m) => { setAddMachine(false); await machinesState.reload(); setMachineName(m.name); updatePrefs({ sidebarView: "machines", listOpen: true }); setView("machines"); }} />
        )}
        {view === "sessions" && authed && (
          <section className="center sessions-center">
            <ConversationsPage items={conversations.items} error={conversations.error} onOpen={openConversation} onChanged={() => void conversations.reload()} />
          </section>
        )}
        <section className="center agents-center" style={{ display: view === "agents" ? undefined : "none" }}>
          {authed && <AgentMonitor watched={watched} onWatched={setWatched} visible={view === "agents"} onAlarms={setAlarms} autoVersion={autoVersion}
            workspaces={workspaces} onReviewChanges={(ws) => {
              const back = navBack.current;
              const fwd = navFwd.current;
              pushNav(); // Back returns to the Agents dashboard
              if (ws !== getWorkspace()) {
                switchWorkspace(ws, false);
                if (getWorkspace() !== ws) { navBack.current = back; navFwd.current = fwd; setNavTick((n) => n + 1); return; } // stayed (unsaved edits)
              }
              openDiff("", true);
            }} />}
        </section>

        <section className="center local-center" style={{ display: view === "local" ? undefined : "none" }}>
          {localUsed && (
            <div className={`local-split ${localEditorFolded ? "editor-folded" : ""}`}>
              {localEditorFolded && <FoldStrip label="Files" onShow={() => setLocalEditorFolded(false)} testId="local-editor-unfold" />}
              <Suspense fallback={<div className="muted dev-hint">Loading the editor…</div>}>
                <LocalEditor openRequest={localOpen} renamed={localRenamed} onActive={setLocalActive} onChat={(p) => chatLocal(p, "file")} onAsk={askLocal} />
              </Suspense>
              {localChat && (
                <>
                  {!localEditorFolded && <Splitter dir="x" side="after" pane={localChatPane} label="chat" testId="local-chat-splitter"
                    other={{ label: "file editor", onFold: () => setLocalEditorFolded(true) }} />}
                  {!localChatPane.folded && (
                    <div className="local-chat-pane" style={{ width: localChatPane.size }}>
                      <LocalChat key={`${localChat.path}#${convJump}`} target={localChat} sessions={sessions} workspaces={workspaces} onSessionsChanged={refreshSessions} onClose={() => setLocalChat(null)}
                        ask={localAsk} onAskTaken={() => setLocalAsk(null)} />
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </section>

        <section className="center dev-center" style={{ display: view === "development" ? undefined : "none" }}>
          {devId && (
            <DevView key={devId} devId={devId} workspaces={workspaces} sessions={sessions} onSessionsChanged={() => void refreshSessions()}
              discussPr={discussDev === devId} onDiscussionOpened={() => setDiscussDev(null)} focus={devFocus}
              handoff={devHandoff?.id === devId ? devHandoff : null} onHandoffTaken={() => setDevHandoff(null)}
              projectsFolded={!sidebarOpen || !listOpen} onShowProjects={() => { updatePrefs({ sidebarOpen: true, listOpen: true, sidebarView: "development" }); }}
              onArchived={() => openDev(null)}
              onOpenPrReview={hub?.available ? (r, n) => { updatePrefs({ sidebarView: "reviews" }); openPr(r, n); } : undefined} />
          )}
          {!devId && view === "development" && <div className="empty"><h2>PR Development</h2><p className="muted">Create or pick a development workspace in the sidebar.</p></div>}
        </section>

        <section className="center terminal-center" style={{ display: view === "terminal" ? undefined : "none" }}>
          <TerminalPanel terminals={terminals} info={boot.terminal_info} activeId={activeTerminal} onActive={setActiveTerminal} onChanged={refreshTerminals} visible={view === "terminal"} workspaceRoot={terminalMode ? "~" : activeWsInfo?.root ?? boot.workspace.root} fontSize={prefs.terminalSize} />
        </section>

        {/* a phone's Discussion tab for a PR whose discussion is not open (no agent wiki chosen yet, or still loading) */}
        {isNarrow && view === "document" && prTab && !panelDoc && (
          <aside className="discussion discussion-none" data-testid="discussion-none">
            <p className="muted">No agent discussion for this PR yet. It opens here once the PR has an agent wiki: choose it in the
              PR (asked once per repository).</p>
            <button className="btn small" data-testid="discussion-none-go" onClick={() => {
              setMobilePane("doc");
              window.setTimeout(() => {
                const chooser = document.querySelector<HTMLElement>('[data-testid="pr-choose-wiki"]');
                chooser?.scrollIntoView({ block: "center" });
                chooser?.querySelector<HTMLElement>("select, button")?.focus();
              }, 0);
            }}>Go to PR #{prTab.number}</button>
          </aside>
        )}
        {view === "document" && panelDoc && !panelOpen && (
          <aside className="discussion collapsed">
            <button className="collapsed-tab" onClick={() => setPanelOpen(true)} title="Show discussions" aria-label={`Show the discussions panel${threads.length ? ` (${threads.length})` : ""}`} aria-expanded={false} data-testid="panel-expand">
              ‹ Discussions{threads.length ? ` (${threads.length})` : ""}
            </button>
          </aside>
        )}
        {view === "document" && panelDoc && panelOpen && (
          <DiscussionPanel
            onCollapse={() => setPanelOpen(false, { centerFolded: false })}
            centerFolded={centerFolded}
            onFoldCenter={() => updatePrefs({ centerFolded: !centerFolded })}
            context={prTab ? `#${prTab.number} ${prTab.repo}` : undefined}
            resizer={centerFolded ? undefined : <Resizer side="left" onResize={resizePanel} onEnd={persistPrefs} onFold={() => setPanelOpen(false, { centerFolded: false })} label="discussions panel" testId="panel-fold"
              other={{ label: "document", onFold: () => updatePrefs({ centerFolded: true }), testId: "panel-fold-other" }} />}
            mode={prefs.panelMode}
            onModeChange={(m) => updatePrefs({ panelMode: m })}
            onSessionChanged={() => void refreshSessions()}
            onAskDocument={(q, items, answerFormat, agentConfig) => createThread(wholeDocument(), q, null, null, items, answerFormat, agentConfig)}
            docFormat={panelDoc.format}
            thread={activeThreadObj}
            threads={threads}
            sessions={sessions}
            defaultSessionId={panelDoc.default_session_id}
            liveJob={liveJob}
            onReply={reply}
            onRetry={retry}
            onCancel={cancel}
            onPermission={permission}
            onSelectThread={(id) => {
              setActiveThread(id);
              setReanchorArmed(false);
              if (id === null) setMobilePane("doc");
            }}
            docId={panelDoc.document_id}
            onRequestReanchor={() => {
              setReanchorArmed((a) => !a);
              setMobilePane("doc");
            }}
            reanchorArmed={reanchorArmed}
          />
        )}
      </main>
      </TeamSession.Provider>

      <nav className="mobile-nav">
        <button className={mobilePane === "tree" ? "active" : ""} aria-pressed={mobilePane === "tree"} onClick={() => { setView("document"); setMobilePane("tree"); }} data-testid="mobile-nav-list">{sidebarView === "reviews" ? "Reviews" : "Wiki"}</button>
        <button className={mobilePane === "doc" && view === "document" ? "active" : ""} aria-pressed={mobilePane === "doc" && view === "document"} onClick={() => { setView("document"); setMobilePane("doc"); }} data-testid="mobile-nav-doc">{prTab ? `PR #${prTab.number}` : "Document"}</button>
        <button className={mobilePane === "chat" ? "active" : ""} aria-pressed={mobilePane === "chat"} onClick={() => { setView("document"); setMobilePane("chat"); }} data-testid="mobile-nav-chat">Discussion{prTab && panelDoc && threads.length ? ` (${threads.length})` : ""}</button>
        <button className={view === "terminal" ? "active" : ""} onClick={() => setView("terminal")}>Terminal</button>
        <button className={view === "chats" ? "active" : ""} onClick={() => openChats(chatTarget ?? { ws: getWorkspace() ?? "", path: null })}>Chats</button>
      </nav>

      <ConfirmHost />
      <UploadHost />
      <ImageLightbox />
      <MermaidBlocks />
      {showAddFolder && (
        <AddFolderDialog
          start={(activeWsInfo?.root ?? boot.workspace.root).split("/").slice(0, -1).join("/") || "/"}
          onClose={() => setShowAddFolder(false)}
          onAdded={async (w) => {
            setShowAddFolder(false);
            await refreshWorkspaces();
            switchWorkspace(w.id);
            notify(`Added ${w.name} (${w.root}).`);
          }}
        />
      )}
      {showNewWorkspace && (
        <AddFolderDialog
          mode="new-workspace"
          start={(activeWsInfo?.root ?? boot.workspace.root).split("/").slice(0, -1).join("/") || "/"}
          onClose={() => setShowNewWorkspace(false)}
          onAdded={() => undefined}
          onWorkspaceCreated={() => window.location.reload()}
        />
      )}
      {showRecent && (
        <div className="modal-backdrop" onClick={() => setShowRecent(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()} data-testid="recent-dialog">
            <div className="modal-head">
              <span>Recent work</span>
              <button className="icon-btn" onClick={() => setShowRecent(false)}>×</button>
            </div>
            <div className="muted small">Newest activity first. Opening an entry restores the document, your reading position and the discussion you had open.</div>
            <RecentList onOpen={openRecent} refreshKey={recentKey} onNotify={notify} />
          </div>
        </div>
      )}
      {showSessions && doc && (
        <SessionPicker
          docId={doc.document_id}
          defaultSessionId={doc.default_session_id}
          sessions={sessions}
          defaultProvider={boot.default_provider}
          onChanged={async () => {
            await refreshSessions();
            const d = await get<OpenDocument>(`/documents/open?path=${encodeURIComponent(doc.path)}`);
            setDoc((cur) => (cur ? { ...cur, default_session_id: d.default_session_id } : cur));
          }}
          onClose={() => setShowSessions(false)}
        />
      )}
      {showPreview && doc && (
        <PreviewDialog
          docId={doc.document_id}
          docPath={doc.path}
          baseSha={doc.sha256}
          sessions={sessions}
          defaultSessionId={doc.default_session_id}
          providers={boot.providers}
          onApplied={() => {
            notify("Preview applied. Reloading the document.");
            refreshDoc();
          }}
          onClose={() => setShowPreview(false)}
        />
      )}
      {refPick && <RefPicker target={refPick.target} candidates={refPick.candidates} onPick={(c) => void goToRef(c)} onClose={() => setRefPick(null)} />}
      {toast && <div className="toast" role="status" data-testid="toast">{toast}</div>}
    </div>
    </RefContext.Provider>
  );
}
