import { FoldStrip, Splitter, usePane } from "./Split";
import { ModelChoiceValue } from "./ModelChoice";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { confirmAction } from "./Confirm";
import { ConvComposer, ConvDetails, MergeBox, PrSidebar, PrTimeline, TlItem } from "./PrConversation";
import Octicon from "./Octicons";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { AgentSession, AnswerFormat, ApiError, WorkspaceInfo, get, post, put, subscribeGlobal } from "../api";
import { renderGithubMarkdown } from "../markdown";
import { ANALYSIS_LABEL, CopilotThread, IssueAnalysis, copilotTitle, deleteAgentComments, loadReviews, savePrefs, useReviews } from "./ReviewsPanel";
import DeferMenu, { deferLabel } from "./DeferMenu";
import { usePersistentState, useRestoredScroll } from "../persist";
import { SelectionAnchor, wholeDocument } from "../textmodel";
import { CommentStyle, CommentStyleContext, DraftBox, GhDraft, GhThread, PrFile, PrFileDiff, SubmitReview } from "./PrDiff";
import DefinitionPeek, { DefRequest } from "./DefinitionPeek";
import { refreshLearningSummary } from "./ReviewLearning";
import { SelectionPopover } from "./Reader";
import { AgentConfig, AgentPicker, AgentReceipt } from "./AgentPreferences";
import SelectionAsk from "./SelectionAsk";
import ContextFolders from "./ContextFolders";
import GhUser from "./GhUser";
import CopyLink from "./CopyLink";
import LocalRepo from "./LocalRepo";
import AgentFindings, { FindingsRequest } from "./AgentFindings";
import CommentStylesEditor, { StylesData, loadCommentStyles } from "./CommentStyles";
import RefreshButton from "./RefreshButton";
import { GhRefreshSelect, useGhAutoRefresh } from "../ghRefresh";
import { LevelMenu } from "./ReviewPriority";
import { utc8 } from "../time";
import { type MixedItem } from "./ComposerInputs";

interface Check {
  name: string | null; state: string; url: string | null;
  /** (newer copies) the workflow and event of a GitHub Actions job, the app's logo, the run's times, a status's text */
  workflow?: string | null; event?: string | null; logo?: string | null; started_at?: string | null; completed_at?: string | null; description?: string | null;
}
export interface PrData {
  pr: {
    repo: string; private: boolean; number: number; title: string; url: string; body: string; state: string; draft: boolean;
    author: string | null; created_at: string; updated_at: string; mergeable: string | null; additions: number; deletions: number;
    changed_files: number; base: string; head: string; review_decision: string | null; labels: { name: string; color: string | null }[];
    reviews: { author: string | null; state: string; submitted_at: string | null; url: string | null; avatar?: string | null }[]; requested: (string | null)[];
    ci: string | null; checks: Check[]; head_sha?: string | null;
    /** (from a copy cached by an older version these may be missing) */
    author_avatar?: string | null; author_bot?: boolean; author_association?: string | null; merge_state?: string | null; commits?: number | null;
    check_counts?: { failing: number; successful: number; skipped: number; pending: number; total: number }; avatars?: Record<string, string>;
    merge_methods?: string[]; merge_default?: string | null;
  };
  files: PrFile[];
  wiki_workspace_id: string | null;
  doc_path: string;
  /** where this answer came from: the local cache (first load only), memory or GitHub; token: the PR's id in events */
  cache?: { source: "cache" | "memory" | "github"; token: string; fetched_at: number };
}

const FOLD_LINES = 400; // longer diffs start folded


interface AgentReviewRun { job_id: string; thread_id: string; state: "running" | "done" | "failed"; added: number; replaced?: number; problem: string | null; started_at: string; lessons?: { id: string; text: string }[]; agent_config?: AgentConfig | null }
interface Review { threads: GhThread[]; conversation: TlItem[]; drafts: GhDraft[]; pending_on_github: number | null; older_hidden: number; agent_reviews?: AgentReviewRun[];
  /** GitHub's timeline (comments, reviews, commits, events; "more": the hidden middle) and the side column's details */
  timeline?: TlItem[]; details?: ConvDetails;
  /** Copilot's must-fix comments not resolved yet: the PR waits for its author */
  copilot?: { blocking: number; threads: CopilotThread[] } }

const AGENT_REVIEW_QUESTION = "Review this pull request: correctness, performance, tests, API and design. Comment on the specific lines that need attention.";


/**
 * A pull request as a tab: Overview (description, checks, reviews) and Files (diff). Questions go to the agent in
 * the repository's wiki (chosen once per repository): about the whole PR, or about lines selected in the diff.
 */
export default function PrView({ repo, number, workspaces, docReady, onReady, onSend, sessions, defaultSessionId, defaultProvider, githubLogin = null, onOpenPr, onDiscussionsChanged, onOpenChat, onDevelop }: {
  repo: string;
  /** PR Development: check this pull request out in a development workspace (editor + agent) */
  onDevelop?: (repo: string, number: number, wikiWorkspaceId: string | null) => void;
  /** open another pull request (a link in a description or comment) as a tab of this app */
  onOpenPr?: (repo: string, number: number) => void;
  /** the discussions changed on the server (an agent review's answer was rewritten): reload them */
  onDiscussionsChanged?: () => void;
  /** open a chat of a wiki folder (e.g. a change summary) */
  onOpenChat?: (workspaceId: string, path: string) => void;
  /** the GitHub account reviews are published as (the server's gh login) */
  githubLogin?: string | null;
  number: number;
  workspaces: WorkspaceInfo[];
  /** the PR's discussion document is open (questions can be sent) */
  docReady: boolean;
  /** data loaded and a wiki is chosen: open the PR's discussion document in that folder */
  onReady: (workspaceId: string, docPath: string, title: string) => void;
  onSend: (anchor: SelectionAnchor, question: string, sessionChoice: string | null, modelChoice?: ModelChoiceValue | null, items?: MixedItem[], answerFormat?: AnswerFormat, agentConfig?: AgentConfig) => Promise<void>;
  sessions: AgentSession[];
  defaultSessionId: string | null;
  defaultProvider: string | null;
}) {
  const [data, setData] = useState<PrData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = usePersistentState<"overview" | "files">(`pr.tab.${repo}#${number}`, "overview");
  const [reviewSheet, setReviewSheet] = useState<{ question: string; agent: AgentConfig; busy?: boolean; error?: string } | null>(null);
  const [sheet, setSheet] = useState<(SelectionAnchor & { pr_review?: boolean; about?: string }) | null>(null);
  const [pick, setPick] = useState("");
  const [layout, setLayout] = useState<"unified" | "split">(() => (localStorage.getItem("waw.prDiffLayout") as "unified" | "split") || "unified");
  useEffect(() => localStorage.setItem("waw.prDiffLayout", layout), [layout]);
  const [review, setReview] = useState<Review>({ threads: [], conversation: [], drafts: [], pending_on_github: null, older_hidden: 0 });
  const [convText, setConvText] = usePersistentState(`pr.conv.${repo}#${number}`, ""); // unsent text survives a reload
  const [convBusy, setConvBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [refs, setRefs] = useState(false);
  const sidePane = usePane("pr.side", 260, 180, 700);
  const [mainFoldedRaw, setMainFolded] = usePersistentState("pr.mainFolded", false); // the conversation folded: the side column takes the width
  const mainFolded = mainFoldedRaw && !sidePane.folded;
  const [owner, name] = repo.split("/");
  const apiBase = `/github/pr/${owner}/${name}/${number}`;
  const [defReq, setDefReq] = useState<DefRequest | null>(null);
  const [findingsReq, setFindingsReq] = useState<FindingsRequest | null>(null); // the Agent findings window (on a finding)
  const [commentStyle, setCommentStyle] = usePersistentState<CommentStyle>("pr.commentStyle.v2", "default"); // how agent comments read and are published
  const [styleDefs, setStyleDefs] = useState<StylesData | null>(null); // the comment styles you defined
  const [editStyles, setEditStyles] = useState(false);
  useEffect(() => { loadCommentStyles().then(setStyleDefs, () => setStyleDefs(null)); }, []);
  const styledIds = new Set(review.drafts.flatMap((d) => Object.keys(d.styles ?? {}))); // styles some comment has text in
  const agentDrafts = review.drafts.some((d) => d.origin === "agent");
  // a style you removed: the default again
  const activeStyle = commentStyle === "default" || !styleDefs || styleDefs.styles.some((d) => d.id === commentStyle) ? commentStyle : "default";
  const styleCtx = useMemo(() => ({ style: activeStyle, styles: styleDefs?.styles ?? [] }), [activeStyle, styleDefs]);
  const closeDef = useCallback(() => setDefReq(null), []);
  const [loadedComments, setLoadedComments] = useState(false);
  const loadComments = async (cached = false) => {
    try {
      setReview(await get<Review>(`${apiBase}/comments${cached ? "?cached=true" : ""}`));
      setLoadedComments(true);
    } catch (e) {
      setError((e as ApiError).message);
    }
  };

  const [notPr, setNotPr] = useState(false);
  // the local cache (PR Review ⚙ → Cache): only the first load may come from it; GitHub is checked right after, and a
  // change reloads the tab the normal way (unless you are typing: then a note offers it)
  const [cacheToken, setCacheToken] = useState<string | null>(null);
  const [fresh, setFresh] = useState<"cache" | "current" | "updated" | null>(null);
  const [pending, setPending] = useState<Set<string>>(new Set());
  const [peopleTick, setPeopleTick] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const overviewGrid = useRef<HTMLDivElement>(null);
  const loadStart = useRef(Date.now());
  const load = async (refresh = false, first = false) => {
    try {
      const d = await get<PrData>(`/github/pr/${owner}/${name}/${number}${refresh ? "?refresh=true" : first ? "?cached=true" : ""}`);
      setData(d);
      setError(null);
      if (d.cache) {
        setCacheToken(d.cache.token);
        if (first) setFresh(d.cache.source === "cache" ? "cache" : null);
        else if (!refresh) setFresh((f) => (f === "cache" ? "cache" : f));
      }
      if (!first) setPending((x) => { const n = new Set(x); n.delete("pr"); n.delete("comments"); return n; });
      void loadComments(first);
      if (d.wiki_workspace_id) onReady(d.wiki_workspace_id, d.doc_path, `#${d.pr.number} ${d.pr.title}`);
    } catch (e) {
      setError((e as ApiError).message);
      if ((e as ApiError).code === "PR_NOT_FOUND") setNotPr(true); // maybe an issue (#123 links): show it as one
    }
  };
  useEffect(() => {
    setData(null);
    listenCacheEvents();
    loadStart.current = Date.now();
    void load(false, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, number]);
  // the kept comment counts before its box is drawn (a check may report while the tab is still loading)
  const convTextRef = useRef(convText);
  convTextRef.current = convText;
  const typing = () => convTextRef.current.trim() !== "" || [...(root.current?.querySelectorAll("textarea") ?? [])].some((t) => (t as HTMLTextAreaElement).value.trim() !== "");
  const loadRef = useRef(load);
  loadRef.current = load;
  const commentsRef = useRef(loadComments);
  commentsRef.current = loadComments;
  useEffect(() => {
    if (!cacheToken) return;
    const handle = (ev: CacheEvent) => {
      const part = String(ev.part);
      if (part === "pr") setFresh((f) => (f === "cache" || f === "current" || f === "updated" ? (ev.changed ? "updated" : f === "cache" ? "current" : f) : f));
      if (!ev.changed) return;
      if (part === "people") return setPeopleTick((n) => n + 1);
      if (typing()) return setPending((x) => new Set(x).add(part)); // not while you write: a note offers the reload
      if (part === "pr") void loadRef.current();
      else if (part === "comments") void commentsRef.current();
    };
    // the check on GitHub may finish before this tab listens: the events that came since it started loading first
    for (const ev of cacheEvents.filter((e) => e.token === cacheToken && e.at >= loadStart.current)) handle(ev);
    return onCacheEvent((ev) => { if (ev.token === cacheToken) handle(ev); });
  }, [cacheToken]);
  const autoRefresh = useCallback(() => void load(true), [repo, number]); // eslint-disable-line react-hooks/exhaustive-deps
  useGhAutoRefresh("pr", autoRefresh, !notPr);

  const available = workspaces.filter((w) => w.available);
  // folders (with a trailing /) and files of the PR, for "ask about a folder / file"
  const prFolders = useMemo(() => {
    const paths = (data?.files ?? []).map((f) => f.path).filter(Boolean);
    const dirs = new Set<string>();
    for (const p of paths) { const parts = p.split("/"); for (let i = 1; i < parts.length; i++) dirs.add(parts.slice(0, i).join("/") + "/"); }
    return [...[...dirs].sort(), ...paths.sort()];
  }, [data?.files]);
  useEffect(() => setPick((p) => p || available[0]?.id || ""), [available.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const chooseWiki = async () => {
    if (!pick || !data) return;
    try {
      await put("/github/repo-wiki", { repo: data.pr.repo, workspace_id: pick });
      setData({ ...data, wiki_workspace_id: pick });
      onReady(pick, data.doc_path, `#${data.pr.number} ${data.pr.title}`);
    } catch (e) {
      setError((e as ApiError).message);
    }
  };

  const overviewScroll = useRestoredScroll(`pr.overview.${repo}#${number}`, !!data && tab === "overview" && loadedComments);
  const filesScroll = useRestoredScroll(`pr.files.${repo}#${number}`, !!data && tab === "files" && loadedComments);
  const reviewing = (review.agent_reviews ?? []).some((r) => r.state === "running");
  useEffect(() => {
    if (!reviewing) return;
    const t = window.setInterval(() => void loadComments(), 4000); // its comments appear in the diff when it finishes
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewing, apiBase]);
  const lastRun = (review.agent_reviews ?? []).slice(-1)[0];
  const seenDone = useRef<Set<string> | null>(null);
  useEffect(() => {
    const done = (review.agent_reviews ?? []).filter((r) => r.state !== "running").map((r) => r.job_id);
    if (seenDone.current === null) {
      if (review.agent_reviews) seenDone.current = new Set(done);
      return;
    }
    if (done.some((j) => !seenDone.current!.has(j))) onDiscussionsChanged?.(); // its JSON became a note in the answer
    done.forEach((j) => seenDone.current!.add(j));
  }, [review.agent_reviews, onDiscussionsChanged]);
  const accepted = review.drafts.filter((d) => (d.decision ?? "accepted") === "accepted").length;
  const undecided = review.drafts.filter((d) => d.decision === "proposed").length;
  // the Reviews list marks PRs whose agent suggestions wait for you: keep it current as you decide (cached queue)
  const agentCount = review.drafts.filter((d) => d.origin === "agent").length;
  const deleteAgent = async () => {
    try {
      if (await deleteAgentComments([{ repo, number }], "this PR") !== null) await loadComments();
    } catch (e) {
      setError((e as ApiError).message);
    }
  };
  const deleteAgentBtn = (where: string) => agentCount > 0 && (
    <button className="link-btn small" onClick={() => void deleteAgent()} title="Delete the agent's comments on this PR (in this app; nothing on GitHub changes), e.g. before a new Agent review"
      data-testid={`pr-delete-agent-comments-${where}`}>Delete agent comments</button>
  );
  const agentMark = `${undecided}:${lastRun?.state ?? ""}`;
  const prevMark = useRef<string | null>(null);
  useEffect(() => {
    if (prevMark.current !== null && prevMark.current !== agentMark) void loadReviews(false);
    prevMark.current = agentMark;
  }, [agentMark]);
  const body = useMemo(() => (data ? renderGithubMarkdown(data.pr.body || "_No description._", repo) : ""), [data, repo]);

  const threadsFor = (path: string) => review.threads.filter((t) => t.path === path);
  const setViewed = async (path: string, viewed: boolean) => {
    const mark = (v: PrFile["viewed"]) => setData((d) => (d ? { ...d, files: d.files.map((f) => (f.path === path ? { ...f, viewed: v } : f)) } : d));
    const before = data?.files.find((f) => f.path === path)?.viewed ?? "UNVIEWED";
    mark(viewed ? "VIEWED" : "UNVIEWED"); // at once; undone if GitHub refuses
    try {
      await put(`${apiBase}/viewed`, { path, viewed });
    } catch (e) {
      mark(before);
      setError((e as ApiError).message);
    }
  };
  const jumpTo = (path: string) => {
    setTab("files");
    window.setTimeout(() => document.querySelector(`[data-testid="pr-file"][data-file="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "start" }), 50);
  };
  const postConversation = async () => {
    if (!convText.trim()) return;
    setConvBusy(true);
    try {
      await post(`${apiBase}/conversation`, { body: convText });
      setConvText("");
      void loadReviews(false); // the Reviews list moves this PR at once
      await loadComments();
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setConvBusy(false);
    }
  };
  const draftsFor = (path: string) => review.drafts.filter((d) => d.path === path && d.subject !== "pr");
  const generalDrafts = review.drafts.filter((d) => d.subject === "pr"); // the agent's comments not on a line (findings without one)
  const showFinding = (finding: string, from: HTMLElement) => setFindingsReq({ finding, from, at: Date.now() });
  /** ask the agent about something said on the PR (a comment, a review, a line comment with its code) */
  const askAbout = (quote: string, label: string, question: string, items?: MixedItem[], format?: AnswerFormat) =>
    onSend({ quote, prefix: "", suffix: "", start: 0, end: 0, heading: null, target: { kind: "text", page: null, unit: "page", label } }, question, null, null, items, format);

  if (error && !data && notPr) return <IssueView repo={repo} number={number} workspaces={workspaces} docReady={docReady} onReady={onReady} />;
  if (error && !data) return <div className="pr-view"><div className="banner warn" data-testid="pr-error">{error} <button className="btn small" onClick={() => void load(true)}>Retry</button> <a className="btn small" href={`https://github.com/${repo}/issues/${number}`} target="_blank" rel="noreferrer">Open on GitHub</a></div></div>;
  if (!data) return <div className="pr-view"><div className="muted pad">Loading {repo}#{number} from GitHub…</div></div>;
  const p = data.pr;
  const wikiName = workspaces.find((w) => w.id === data.wiki_workspace_id)?.name;
  const stateName = p.draft && p.state === "OPEN" ? "Draft" : p.state === "OPEN" ? "Open" : p.state === "MERGED" ? "Merged" : "Closed";
  const stateIcon = p.state === "MERGED" ? "git-merge" : p.state === "CLOSED" ? "git-pull-request-closed" : p.draft ? "git-pull-request-draft" : "git-pull-request";

  return (
    <CommentStyleContext.Provider value={styleCtx}>
    <div className="pr-view" data-testid="pr-view" ref={root} onClick={(e) => {
      // links to pull requests (#123, owner/repo#123, github.com/…/pull/123) open here; Ctrl/⌘/Shift-click: on GitHub
      const a = (e.target as HTMLElement).closest?.("a[data-pr]");
      if (!a || !onOpenPr || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
      const m = (a.getAttribute("data-pr") || "").match(/^([\w.-]+\/[\w.-]+)\/(\d+)$/);
      if (!m) return;
      e.preventDefault();
      onOpenPr(m[1], Number(m[2]));
    }}>
      <div className="pr-head">
        <div className="pr-title-row">
          <span className={`pr-state ${p.draft && p.state === "OPEN" ? "draft" : p.state.toLowerCase()}`} data-testid="pr-state"><Octicon name={stateIcon} size={16} /> {stateName}</span>
          {p.state === "OPEN" && (
            <span className={`pr-status ${p.draft ? "draft" : "ready"}`} data-testid="pr-ready-status" title={p.draft ? "A draft: the author has not asked for reviews yet" : "Ready for review"}>
              {p.draft ? "Draft — not ready for review" : "Ready for review"}
            </span>
          )}
          <h2 className="pr-title" data-testid="pr-title">{p.title} <span className="muted">#{p.number}</span></h2>
        </div>
        <div className="pr-meta muted small" data-testid="pr-meta">
          <GhUser login={p.author} /> {p.state === "MERGED" ? "merged" : "wants to merge"} {p.commits != null ? `${p.commits} commit${p.commits === 1 ? "" : "s"}` : "commits"} into{" "}
          <code className="ghc-branch">{p.base}</code> from <code className="ghc-branch">{p.head}</code>
          <span className="pr-meta-rest"> · <b>{p.repo}</b>{p.private ? " (private)" : ""} · {p.changed_files} files <span className="add">+{p.additions}</span> <span className="del">−{p.deletions}</span></span>
        </div>
        {(review.copilot?.blocking ?? 0) > 0 && (
          <div className="pr-copilot small" title={copilotTitle(review.copilot!.threads, review.copilot!.blocking)} data-testid="pr-copilot">
            🤖 Waiting for the author: {review.copilot!.blocking} Copilot must-fix comment{review.copilot!.blocking > 1 ? "s" : ""} unresolved
            {review.copilot!.threads.map((t, i) => t.url ? <span key={i}>{" · "}<a href={t.url} target="_blank" rel="noreferrer" data-testid="pr-copilot-link">{t.path ? `${t.path.split("/").pop()}${t.line ? `:${t.line}` : ""}` : `#${i + 1}`}</a></span> : null)}
          </div>
        )}
        <div className="pr-actions">
          <span className="mode-switch" role="tablist" aria-label="Pull request view">
            <button role="tab" aria-selected={tab === "overview"} className={tab === "overview" ? "active" : ""} onClick={() => setTab("overview")} data-testid="pr-tab-overview">Overview</button>
            <button role="tab" aria-selected={tab === "files"} className={tab === "files" ? "active" : ""} onClick={() => setTab("files")} data-testid="pr-tab-files">Files ({data.files.length})</button>
          </span>
          {tab === "files" && (
            <span className="mode-switch" role="tablist" aria-label="Diff layout">
              <button role="tab" aria-selected={layout === "unified"} className={layout === "unified" ? "active" : ""} onClick={() => setLayout("unified")} data-testid="pr-layout-unified">Unified</button>
              <button role="tab" aria-selected={layout === "split"} className={layout === "split" ? "active" : ""} onClick={() => setLayout("split")} data-testid="pr-layout-split">Side by side</button>
            </span>
          )}
          <SubmitReview apiBase={apiBase} drafts={accepted} undecided={undecided} fromGithub={review.pending_on_github ?? 0} owner={githubLogin}
            onDone={async (url, learned) => {
              const what = [learned.agent ? `${learned.agent} of its suggestion(s)` : "", learned.missed ? `${learned.missed} point(s) it missed` : ""].filter(Boolean).join(" and ");
              setNotice(`${url ? "Review published on GitHub." : "Review published."}${what ? ` The agent learns from ${what} (⚙ in Reviews → Agent learning).` : ""}`);
              void refreshLearningSummary(true); // the lessons are proposed in the background: the ⚙ badge follows
              await loadComments(); await load(true);
            }}
            onError={(m) => setError(m)} />
          <span className="spacer" />
          {onDevelop && p.state === "OPEN" && (
            <button className="btn small" onClick={() => onDevelop(p.repo, p.number, data.wiki_workspace_id)} title="Check this pull request out in a development workspace: edit, build, test and fix it with the agent, then push to its branch" data-testid="pr-develop">
              Open in Development
            </button>
          )}
          <LocalRepo repo={p.repo} apiBase={apiBase} wikiId={data.wiki_workspace_id} onOpenChat={onOpenChat} />
          {data.wiki_workspace_id && (
            <span className="muted small" title="The agent works in this wiki for this repository's pull requests">
              Agent wiki:{" "}
              <select value={data.wiki_workspace_id} onChange={(e) => { setPick(e.target.value); void put("/github/repo-wiki", { repo: p.repo, workspace_id: e.target.value }).then(() => { setData({ ...data, wiki_workspace_id: e.target.value }); onReady(e.target.value, data.doc_path, `#${p.number} ${p.title}`); }); }} data-testid="pr-wiki-select">
                {available.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
              </select>{" "}
              <button className="link-btn small" onClick={() => setRefs(true)} title={`Extra folders the agent reads for ${p.repo} pull requests (e.g. a checkout of the repository)`} data-testid="pr-context-folders">+ folders</button>
            </span>
          )}
          <button className="btn small primary" disabled={!docReady} onClick={() => setSheet(wholeDocument())} title={docReady ? "Ask the agent about this pull request" : "Choose the agent's wiki first"} data-testid="pr-ask">Ask about this PR</button>
          {prFolders.length > 0 && (
            <select value="" disabled={!docReady} onChange={(e) => { if (e.target.value) setSheet({ ...wholeDocument(), about: e.target.value }); }}
              title="Ask the agent about a folder or a file of this PR" data-testid="pr-ask-about">
              <option value="">Ask about a folder / file…</option>
              {prFolders.map((f) => <option key={f} value={f}>{f.endsWith("/") ? `📁 ${f}` : f}</option>)}
            </select>
          )}
          <button className="btn small" disabled={!docReady || reviewing} onClick={() => setReviewSheet({ question: AGENT_REVIEW_QUESTION, agent: {} })}
            title={docReady ? "The agent reviews the PR; its line comments appear in Files as suggestions you apply or discard (nothing is posted until you finish the review)" : "Choose the agent's wiki first"} data-testid="pr-agent-review">
            {reviewing ? "Agent reviewing…" : "Agent review"}
          </button>
          <AgentFindings apiBase={apiBase} repo={p.repo} number={p.number} canAsk={docReady} onAsk={askAbout} request={findingsReq} onRequest={setFindingsReq}
            reloadKey={`${lastRun?.job_id ?? ""}:${lastRun?.state ?? ""}:${p.head_sha ?? ""}`} />
          {styleDefs && (
            <span className="small pr-comment-style" title="How the agent's comments read and are published (a comment's own style wins; your edits are published as written)">
              <label>Comment style{" "}
                <select value={activeStyle} onChange={(e) => setCommentStyle(e.target.value)} data-testid="pr-comment-style">
                  <option value="default" title={styleDefs.default.instruction}>Default</option>
                  {styleDefs.styles.map((d) => <option key={d.id} value={d.id} disabled={!styledIds.has(d.id)}
                    title={styledIds.has(d.id) ? d.instruction : `No comment has this style yet: the next Agent review writes it. (${d.instruction})`}>{d.label}</option>)}
                </select>
              </label>
              {styledIds.size === 0 && agentDrafts && (
                <span className="muted" data-testid="pr-comment-style-none"
                  title="The agent writes the other styles during a review; comments from before comment styles have only the Default text">
                  {" "}(older comments: Default only)
                </span>
              )}
              <button className="icon-btn" onClick={() => setEditStyles(true)} aria-label="Edit comment styles" title="Edit the comment styles the agent writes (what each one means)" data-testid="pr-comment-style-edit">✎</button>
            </span>
          )}
          {editStyles && styleDefs && <CommentStylesEditor data={styleDefs} onSaved={setStyleDefs} onClose={() => setEditStyles(false)} />}
          <PrStar repo={p.repo} number={p.number} />
          <PrDefer repo={p.repo} number={p.number} />
          <PrStateMenu apiBase={apiBase} state={p.state} draft={p.draft} number={p.number} onDone={() => load(true)} onError={setError} />
          <CopyLink url={p.url} title={p.title} label={`${p.repo}#${p.number}`} testId="pr-copy-link" />
          <a className="btn small" href={p.url} target="_blank" rel="noreferrer">Open on GitHub</a>
          {fresh && (
            <span className={`muted small pr-fresh ${fresh}`} data-testid="pr-fresh" data-state={fresh}
              title={fresh === "cache" ? "Opened from the local cache; checking GitHub for changes…" : fresh === "updated" ? "Updated from GitHub just now" : "The same as on GitHub"}>
              {fresh === "cache" ? "cached · checking…" : fresh === "updated" ? "updated" : "up to date"}
            </span>
          )}
          <RefreshButton className="btn small" onRefresh={() => load(true)} title="Reload from GitHub" testId="pr-refresh" />
          <GhRefreshSelect kind="pr" testId="pr-auto-refresh" title="How often an open pull request (here and in PR Development) refreshes from GitHub on its own; ↻ refreshes now" />
        </div>
      </div>
      {pending.size > 0 && (
        <div className="banner small" data-testid="pr-updated-note">
          This pull request changed on GitHub.{" "}
          <button className="btn small" onClick={() => { const parts = new Set(pending); setPending(new Set()); if (parts.has("pr")) void load(); else void loadComments(); }} data-testid="pr-updated-reload">Reload</button>
          <span className="muted"> (your unsent text stays)</span>
        </div>
      )}
      <AgentView repo={p.repo} number={p.number} />
      {!data.wiki_workspace_id && (
        <div className="banner" data-testid="pr-choose-wiki">
          Which wiki should the agent use for <b>{p.repo}</b> pull requests? It reads that folder for background (asked once per repository).
          <select value={pick} onChange={(e) => setPick(e.target.value)} data-testid="pr-wiki-choice">
            {available.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
          <button className="btn small primary" onClick={() => void chooseWiki()} disabled={!pick} data-testid="pr-wiki-use">Use this wiki</button>
        </div>
      )}
      {error && <div className="banner warn" data-testid="pr-banner-error">{error} <button className="icon-btn" onClick={() => setError(null)} aria-label="Dismiss">×</button></div>}
      {lastRun && lastRun.state !== "running" && undecided > 0 && (
        <div className="banner" data-testid="pr-agent-review-done">
          The agent suggested {lastRun.added} comment(s){lastRun.replaced ? `, replacing ${lastRun.replaced} earlier undecided one(s)` : ""}{undecided !== lastRun.added ? ` (${undecided} undecided)` : ""}: open <button className="link-btn" onClick={() => setTab("files")}>Files</button>{generalDrafts.length > 0 && <> (general comments: <button className="link-btn" onClick={() => setTab("overview")}>Overview</button>)</>} and choose <b>Apply</b> or <b>Discard</b> for each; only applied ones are published with your review. <b>Details</b> on a comment shows its finding and evidence. {deleteAgentBtn("banner")}
          {lastRun.problem && <div className="muted small">Note: {lastRun.problem}</div>}
          <AgentReceipt config={lastRun.agent_config} />
        </div>
      )}
      {lastRun && lastRun.state === "failed" && <div className="banner warn" data-testid="pr-agent-review-failed">Agent review: {lastRun.problem}</div>}
      {lastRun && lastRun.state === "done" && lastRun.added === 0 && lastRun.problem && <div className="banner warn small" data-testid="pr-agent-review-empty">Agent review added no comments: {lastRun.problem}</div>}
      {lastRun && (lastRun.lessons?.length ?? 0) > 0 && (reviewing || undecided > 0) && (
        <details className="banner small pr-agent-lessons" data-testid="pr-agent-review-lessons">
          <summary>This review used {lastRun.lessons!.length} lesson(s) from your earlier reviews</summary>
          <ul>{lastRun.lessons!.map((l) => <li key={l.id}>{l.text}</li>)}</ul>
        </details>
      )}
      {reviewing && <div className="banner small" data-testid="pr-agent-reviewing">The agent is reviewing this PR (follow it in the discussion panel); its comments appear in Files when it is done. <AgentReceipt config={lastRun?.agent_config} /></div>}
      {notice && <div className="banner" data-testid="pr-notice">{notice} <a href={`${p.url}/files`} target="_blank" rel="noreferrer">See it on GitHub</a> <button className="icon-btn" onClick={() => setNotice(null)} aria-label="Dismiss">×</button></div>}
      {tab === "overview" ? (
        <div className="pr-body" data-testid="pr-overview" ref={overviewScroll}>
          <div ref={overviewGrid} className={`pr-overview-grid ${sidePane.folded ? "side-folded" : ""} ${mainFolded ? "main-folded" : ""}`} style={{ ["--pr-side" as string]: `${sidePane.size}px` }}>
            <div className="pr-main-col">
              <PrTimeline pr={p} repo={repo} apiBase={apiBase} timeline={review.timeline ?? review.conversation} threads={review.threads} me={githubLogin}
                canAsk={docReady} onAsk={askAbout} onChanged={loadComments} onError={setError} jumpTo={jumpTo} bodyHtml={body} />
              <div className="ghc-after">
                {generalDrafts.length > 0 && (
                  <section className="pr-general-drafts ghc-pending" data-testid="pr-general-drafts">
                    <h3><span className="ghc-label pending">Pending</span> General comments from the agent review</h3>
                    <div className="muted small">Findings without a diff line to comment on. Applied ones are published in your review's summary.</div>
                    {generalDrafts.map((d) => <DraftBox key={d.id} draft={d} apiBase={apiBase} onChanged={loadComments} onError={(m) => setError(m)} canAsk={docReady} onAsk={askAbout} onFinding={showFinding} />)}
                  </section>
                )}
                <MergeBox pr={p} apiBase={apiBase} canAsk={docReady} onAsk={askAbout} onChanged={() => void load(true)} onError={setError} />
                <ConvComposer repo={repo} apiBase={apiBase} me={githubLogin} meAvatar={review.details?.participants.people.find((u) => u.login === githubLogin)?.avatar} text={convText} setText={setConvText} busy={convBusy} onSend={() => void postConversation()} />
              </div>
            </div>
            {mainFolded ? <FoldStrip label="Conversation" onShow={() => setMainFolded(false)} testId="pr-main-unfold" />
              : <Splitter dir="x" side="after" pane={sidePane} label="side column" className="pr-side-splitter" testId="pr-side-splitter"
                other={{ label: "conversation", onFold: () => setMainFolded(true) }} />}
            {docReady && (
              <SelectionAsk container={overviewGrid} within=".pr-overview-grid" contextOf={overviewContext} testId="pr-sel-ask"
                hint="A new discussion about this part of the PR, in the panel on the right"
                onAsk={(part, question, items, format) => askAbout(part.context ? `${part.context}:\n${part.quote}` : part.quote,
                  `selected in the overview${part.context ? ` (${part.context})` : ""}`, question, items, format)} />
            )}
            {!sidePane.folded && <aside className="pr-side">
              <PrSidebar pr={p} details={review.details} apiBase={apiBase} onChanged={() => void load(true)} onError={setError}>
                <Contributors apiBase={apiBase} tick={peopleTick} />
              </PrSidebar>
            </aside>}
          </div>
        </div>
      ) : (
        <div className="pr-body pr-files" data-testid="pr-files" ref={filesScroll}>
          <div className="muted small pad">
            Click a line to comment or ask the agent (drag or shift-click for several lines). Comments stay pending here until you
            <b> Finish review</b>; replies, resolving and Viewed go to GitHub at once.
            {accepted > 0 && <> · <b>{accepted} pending</b></>}
            {undecided > 0 && <> · <b data-testid="pr-undecided">{undecided} agent suggestion(s) to decide</b></>}
            {agentCount > 0 && <> · {deleteAgentBtn("files")}</>}
            {generalDrafts.length > 0 && <> · <button className="link-btn" onClick={() => setTab("overview")} data-testid="pr-general-link">{generalDrafts.length} general comment(s) in the Overview</button></>}
          </div>
          <div className="pr-files-bar">
            <span className="small" data-testid="pr-viewed-count"><b>{data.files.filter((f) => f.viewed === "VIEWED").length}</b> / {data.files.length} files viewed</span>
            <span className="small muted">{review.threads.filter((t) => !t.resolved).length} unresolved thread(s)</span>
            <select className="pr-jump" value="" onChange={(e) => { const el = document.querySelector(`[data-testid="pr-file"][data-file="${CSS.escape(e.target.value)}"]`); el?.scrollIntoView({ block: "start" }); }} aria-label="Jump to file" data-testid="pr-jump">
              <option value="">Jump to file…</option>
              {data.files.map((f) => <option key={f.path} value={f.path}>{f.viewed === "VIEWED" ? "✓ " : ""}{f.path}{threadsFor(f.path).length ? ` (${threadsFor(f.path).reduce((n, t) => n + t.comments.length, 0)})` : ""}</option>)}
            </select>
          </div>
          {data.files.map((f) => (
            <PrFileDiff key={f.path} file={f} layout={layout} threads={threadsFor(f.path)} drafts={draftsFor(f.path)} apiBase={apiBase} canAsk={docReady}
              collapsedDefault={f.unified.split("\n").length > FOLD_LINES && !threadsFor(f.path).length && !draftsFor(f.path).length}
              onChanged={loadComments} onError={(m) => setError(m)} onViewed={(v) => setViewed(f.path, v)}
              onAsk={askAbout}
              onDefinition={(symbol, path) => setDefReq({ symbol, path, at: Date.now() })} onFinding={showFinding} />
          ))}
          <DefinitionPeek key={apiBase} apiBase={apiBase} request={defReq} onClose={closeDef} />
        </div>
      )}
      {reviewSheet && (
        <div className="sheet-backdrop" onClick={() => setReviewSheet(null)}>
          <div className="sheet popover" onClick={(e) => e.stopPropagation()} data-testid="pr-agent-review-sheet">
            <b>Agent review</b>
            <textarea rows={4} value={reviewSheet.question} onChange={(e) => setReviewSheet({ ...reviewSheet, question: e.target.value })} data-testid="pr-agent-review-question" />
            <AgentPicker feature="review" project={data.wiki_workspace_id ?? undefined} value={reviewSheet.agent} onChange={(agent) => setReviewSheet({ ...reviewSheet, agent })} disabled={reviewSheet.busy} />
            {reviewSheet.error && <div className="banner warn small">{reviewSheet.error}</div>}
            <div className="row">
              <button className="btn small primary" disabled={reviewSheet.busy || !reviewSheet.question.trim()} data-testid="pr-agent-review-start"
                onClick={async () => {
                  setReviewSheet({ ...reviewSheet, busy: true, error: undefined });
                  try {
                    await post(`/github/pr/${p.repo}/${p.number}/agent-review`, { question: reviewSheet.question, workspace_id: data.wiki_workspace_id, agent_config: reviewSheet.agent });
                    setReviewSheet(null);
                    await loadComments();
                  } catch (e) {
                    setReviewSheet({ ...reviewSheet, busy: false, error: e instanceof ApiError ? e.message : String(e) });
                  }
                }}>Start review</button>
              <button className="btn small" onClick={() => setReviewSheet(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
      {sheet && (
        <div className="sheet-backdrop" onClick={() => setSheet(null)}>
          <div onClick={(e) => e.stopPropagation()}>
            <SelectionPopover anchor={sheet} style={{}} sessions={sessions} initialQuestion={sheet.pr_review ? AGENT_REVIEW_QUESTION : sheet.about ? `About ${sheet.about.endsWith("/") ? "the folder" : "the file"} \`${sheet.about}\` of this PR (its changes and the code around them): ` : undefined} defaultSessionId={defaultSessionId} defaultProvider={defaultProvider} className="sheet"
              agentProject={data.wiki_workspace_id ?? undefined}
              onSend={async (q, sid, mc, items, fmt, agent) => { await onSend(sheet, q, sid, mc, items, fmt, agent); setSheet(null); if (sheet.pr_review) await loadComments(); }} onMark={() => setSheet(null)} onReanchor={null} onClose={() => setSheet(null)} />
          </div>
        </div>
      )}
      {refs && <ContextFolders scope={`repo:${p.repo}`} title={`For ${p.repo} pull requests (besides the wiki).`} onClose={() => setRefs(false)} />}
      {wikiName && <div className="muted small pr-foot">The agent answers from the <b>{wikiName}</b> wiki. Discussions about this PR are in the panel on the right.</div>}
    </div>
    </CommentStyleContext.Provider>
  );
}

interface Contributor {
  login: string | null; name: string | null; url: string | null; avatar: string | null; roles: string[]; commits: number;
  public_email?: string | null; commit_emails: string[]; commit_names: string[]; company: string | null; location: string | null;
  bio: string | null; website: string | null; twitter: string | null; joined: string | null; followers: number | null;
  orgs: { login: string; name: string | null }[]; affiliation: string[]; hireable?: boolean | null; error?: string;
}
interface People { contributors: Contributor[]; commits_total: number; commits_listed: number; details?: boolean }

/** Who made the PR (author, commit authors, co-authors); per person, optional details from the public GitHub profile. */
function Contributors({ apiBase, tick = 0 }: { apiBase: string; tick?: number }) {
  const firstLoad = useRef(true);
  const [data, setData] = useState<People | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [details, setDetails] = useState(() => localStorage.getItem("waw.prPeopleDetails") === "1");
  const [busy, setBusy] = useState(false);
  useEffect(() => localStorage.setItem("waw.prPeopleDetails", details ? "1" : "0"), [details]);
  useEffect(() => {
    let live = true;
    setBusy(true);
    const cached = firstLoad.current && !details && tick === 0; // the first time, from the local cache (checked right after)
    firstLoad.current = false;
    get<People>(`${apiBase}/contributors${details ? "?details=true" : cached ? "?cached=true" : ""}`)
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e) => { if (live) setErr((e as ApiError).message); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [apiBase, details, tick]);
  const key = (c: Contributor) => c.login ?? `~${c.name}`;
  const toggle = (k: string) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  return (
    <section data-testid="pr-contributors">
      <h4>Contributors {data ? <span className="muted small">· {data.contributors.length}</span> : null}</h4>
      <label className="small muted" title="Also load each person's public email, website, … (one GitHub request per person)">
        <input type="checkbox" checked={details} onChange={(e) => setDetails(e.target.checked)} data-testid="pr-contributors-details" /> details (email, orgs, company…)
      </label>
      {err && <div className="small del">{err}</div>}
      {!data && busy && <div className="muted small">Loading…</div>}
      <ul className="pr-people">
        {data?.contributors.map((c) => {
          const k = key(c);
          const show = details || open.has(k);
          return (
            <li key={k} className="pr-person" data-testid="pr-contributor" data-login={c.login ?? ""}>
              <div className="pr-person-head">
                {c.avatar ? <img className="pr-avatar" src={`${c.avatar}${c.avatar.includes("?") ? "&" : "?"}s=40`} alt="" loading="lazy" /> : <span className="pr-avatar none" />}
                <span className="pr-person-name">{c.login ? <GhUser login={c.login} /> : <b>{c.name ?? "?"}</b>}{c.login && c.name ? <span className="muted"> {c.name}</span> : null}</span>
                <button className="link-btn small" onClick={() => toggle(k)} aria-expanded={show} title="Show / hide details" data-testid="pr-contributor-toggle">{show ? "▾" : "▸"}</button>
              </div>
              <div className="small muted">
                {c.roles.join(", ")}{c.commits ? ` · ${c.commits} commit${c.commits > 1 ? "s" : ""}` : ""}
                {c.affiliation.map((a) => <span key={a} className="chip pr-aff" title="Guessed from company, emails and organizations">{a}</span>)}
              </div>
              {show && (
                <dl className="pr-person-details small" data-testid="pr-contributor-details">
                  {c.public_email && <><dt>Email</dt><dd><a href={`mailto:${c.public_email}`}>{c.public_email}</a></dd></>}
                  {c.commit_emails.filter((e) => e !== c.public_email).length > 0 && <><dt>Commit email</dt><dd>{c.commit_emails.filter((e) => e !== c.public_email).map((e) => <div key={e}><a href={`mailto:${e}`}>{e}</a></div>)}</dd></>}
                  {c.company && <><dt>Company</dt><dd>{c.company}</dd></>}
                  {c.orgs.length > 0 && <><dt>Orgs</dt><dd>{c.orgs.map((o) => <a key={o.login} className="pr-org" href={`https://github.com/${o.login}`} target="_blank" rel="noreferrer" title={o.name ?? o.login}>{o.login}</a>)}</dd></>}
                  {c.location && <><dt>Location</dt><dd>{c.location}</dd></>}
                  {c.website && <><dt>Website</dt><dd><a href={/^https?:/.test(c.website) ? c.website : `https://${c.website}`} target="_blank" rel="noreferrer">{c.website}</a></dd></>}
                  {c.twitter && <><dt>X / Twitter</dt><dd>@{c.twitter}</dd></>}
                  {c.bio && <><dt>Bio</dt><dd>{c.bio}</dd></>}
                  {c.joined && <><dt>Joined</dt><dd>{new Date(c.joined).toLocaleDateString()}{c.followers != null ? ` · ${c.followers} followers` : ""}</dd></>}
                  {c.commit_names.filter((n) => n !== c.name).length > 0 && <><dt>Git name</dt><dd>{c.commit_names.filter((n) => n !== c.name).join(", ")}</dd></>}
                  {c.url && <><dt>Profile</dt><dd><a href={c.url} target="_blank" rel="noreferrer">{c.url.replace("https://", "")}</a></dd></>}
                  {!c.login && <><dt>Note</dt><dd>Commit email not linked to a GitHub account</dd></>}
                  {!details && c.login && <dd className="muted">Public email: tick “details”.</dd>}
                </dl>
              )}
            </li>
          );
        })}
      </ul>
      {data && data.commits_total > data.commits_listed && <div className="muted small">From the first {data.commits_listed} of {data.commits_total} commits.</div>}
    </section>
  );
}

/** Events of the local PR cache (a background check on GitHub finished): kept a minute, so a tab that starts
 * listening after its check finished still gets it. */
interface CacheEvent { token: string; part: string; changed: boolean; at: number }
const cacheEvents: CacheEvent[] = [];
const cacheListeners = new Set<(ev: CacheEvent) => void>();
let cacheSub: (() => void) | null = null;
function listenCacheEvents() {
  if (cacheSub) return;
  cacheSub = subscribeGlobal((ev) => {
    if (ev.type !== "github_cache") return;
    const e: CacheEvent = { token: String(ev.token), part: String(ev.part), changed: !!ev.changed, at: Date.now() };
    cacheEvents.push(e);
    while (cacheEvents.length && Date.now() - cacheEvents[0].at > 60_000) cacheEvents.shift();
    cacheListeners.forEach((f) => f(e));
  });
}
function onCacheEvent(f: (ev: CacheEvent) => void): () => void {
  cacheListeners.add(f);
  return () => { cacheListeners.delete(f); };
}

/** The PR's priority level — the same menu as in Reviews: set it by hand, back to rules / agent, ask the agent again. */
function PrStar({ repo, number }: { repo: string; number: number }) {
  const { queue } = useReviews();
  const key = `${repo}#${number}`.toLowerCase();
  const prefs = queue?.prefs;
  if (!queue || !prefs?.priority_levels) return null;
  const it = [...queue.items, ...(queue.watched ?? [])].find((x) => `${x.repo}#${x.number}`.toLowerCase() === key);
  const manual = prefs.priority_manual?.[key];
  return (
    <span className="pr-level" data-testid="pr-star">
      <LevelMenu pr={key} level={it?.level ?? manual ?? prefs.priority_default} source={it?.level_source ?? (manual ? "manual" : "default")}
        reasons={it?.level_reasons ?? (it ? [] : ["not in your review list"])} levels={prefs.priority_levels} agentOn={!!prefs.priority_agent?.enabled && !!it}
        onSet={(lv) => savePrefs({ set_level: { pr: key, level: lv } })} />
    </span>
  );
}

/** Defer the review from the PR's page: a "⏰ Defer review" button; when deferred, a line saying until when, with
 * "Back now". (A PR that is not in your review list cannot be deferred.) */
function PrDefer({ repo, number }: { repo: string; number: number }) {
  const { queue } = useReviews();
  if (!queue?.prefs) return null;
  const key = `${repo}#${number}`.toLowerCase();
  const d = (queue.deferred ?? []).find((x) => `${x.repo}#${x.number}`.toLowerCase() === key)?.deferred;
  if (d) {
    return (
      <span className="git-badge pr-deferred-banner" title={d.note || undefined} data-testid="pr-deferred">
        ⏰ Deferred {deferLabel(d)}{d.note ? ` · ${d.note}` : ""}
        <button className="link-btn small" onClick={() => void savePrefs({ undefer: key })} data-testid="pr-undefer">Back now</button>
      </span>
    );
  }
  const inList = [...queue.items, ...(queue.watched ?? [])].some((x) => `${x.repo}#${x.number}`.toLowerCase() === key);
  return inList ? <DeferMenu pr={key} label onDefer={(x) => savePrefs({ defer: x })} /> : null;
}

/** What the agent read to decide the PR's level: its reason and the summary of each changed file. */
function AgentView({ repo, number }: { repo: string; number: number }) {
  const { queue } = useReviews();
  const [res, setRes] = useState<{ level: string | null; reason: string; matched: string; at: string; mode: string; error?: string;
    agent_config?: AgentConfig | null; summary_agent_config?: AgentConfig | null;
    files?: { path: string; summary: string | null; note?: string; additions: number; deletions: number }[] } | null>(null);
  const on = !!queue?.prefs?.priority_agent?.enabled;
  const stamp = queue?.fetched_at;
  useEffect(() => {
    if (!on) return;
    void get<{ result: typeof res }>(`/github/priority/pr/${repo}/${number}`).then((r) => setRes(r.result)).catch(() => undefined);
  }, [repo, number, on, stamp]);
  if (!on || !res) return null;
  return (
    <details className="pr-agent-view" data-testid="pr-agent-view">
      <summary className="small">🤖 Agent's view of the changes — {res.error ? `failed: ${res.error}` : `${res.level ?? "no level"}: ${res.reason}`}{res.at ? ` · ${utc8(res.at)}` : ""}</summary>
      {res.matched && <div className="small muted">Matches your description “{res.matched}”.</div>}
      {res.mode === "diff" && <div className="small muted">A small change: the agent read the whole diff.</div>}
      {res.agent_config && <div className="small muted" data-testid="pr-agent-view-decision">Decided by <AgentReceipt config={res.agent_config} /></div>}
      {res.summary_agent_config && <div className="small muted" data-testid="pr-agent-view-summary">Files summarized by <AgentReceipt config={res.summary_agent_config} /></div>}
      <ul className="pr-agent-files">
        {(res.files ?? []).map((f) => (
          <li key={f.path} className="small" data-testid="pr-agent-file"><code>{f.path}</code> <span className="add">+{f.additions}</span> <span className="del">−{f.deletions}</span>
            {f.summary ? <div>{f.summary}</div> : <span className="muted"> — {f.note ?? "not summarized"}</span>}</li>
        ))}
      </ul>
    </details>
  );
}

/** Close / reopen the PR, mark it ready for review or turn it back into a draft — on GitHub at once. */
function PrStateMenu({ apiBase, state, draft, number, onDone, onError }: {
  apiBase: string; state: string; draft: boolean; number: number; onDone: () => Promise<void> | void; onError: (m: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const act = async (action: "close" | "reopen" | "ready" | "draft") => {
    if (action === "close" && !(await confirmAction({ title: `Close pull request #${number}?`, message: "It is closed on GitHub without merging (it can be reopened).", confirmLabel: "Close pull request" }))) return;
    setBusy(true);
    try {
      await post(`${apiBase}/state`, { action });
      await onDone();
      void loadReviews(true);
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  if (state === "MERGED") return null;
  if (state === "CLOSED") return <button className="btn small" disabled={busy} onClick={() => void act("reopen")} data-testid="pr-reopen">Reopen</button>;
  return (
    <>
      {draft
        ? <button className="btn small" disabled={busy} onClick={() => void act("ready")} title="Mark this draft as ready for review" data-testid="pr-mark-ready">Ready for review</button>
        : <button className="btn small" disabled={busy} onClick={() => void act("draft")} title="Convert back to a draft" data-testid="pr-to-draft">Convert to draft</button>}
      <button className="btn small danger" disabled={busy} onClick={() => void act("close")} data-testid="pr-close">Close PR</button>
    </>
  );
}

interface IssueData {
  repo: string; number: number; title: string; url: string; body: string; state: string; state_reason: string | null; author: string | null;
  labels: { name: string; color: string | null }[]; assignees: string[]; comments: { id: number; author: string | null; body: string; created_at: string; url: string | null }[];
  older_hidden: number; cache?: { source: string; token: string; fetched_at: number };
  /** its discussion document (the agent's analyses) in the repository's wiki, and the latest analysis */
  doc_path: string; wiki_workspace_id: string | null; analysis?: IssueAnalysis | null;
}

/** An issue (a #123 link that is not a pull request, or one of Reviews → Issues): read it, comment, close or reopen
 * it on GitHub; the agent's root-cause analysis is a discussion of its copy in the repository's wiki (read-only). */
function IssueView({ repo, number, workspaces, docReady, onReady }: {
  repo: string; number: number; workspaces: WorkspaceInfo[]; docReady: boolean;
  onReady: (workspaceId: string, docPath: string, title: string) => void;
}) {
  const [owner, name] = repo.split("/");
  const base = `/github/issue/${owner}/${name}/${number}`;
  const [d, setD] = useState<IssueData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const available = workspaces.filter((w) => w.available);
  const [pick, setPick] = useState("");
  const shown = useRef("");
  const [agent, setAgent] = useState<AgentConfig>({});
  const load = async (first = false) => {
    try {
      const r = await get<IssueData>(first ? `${base}?cached=true` : base);
      setD(r);
      setErr(null);
      const wiki = r.wiki_workspace_id;
      if (wiki && shown.current !== `${wiki}:${r.doc_path}`) { shown.current = `${wiki}:${r.doc_path}`; onReady(wiki, r.doc_path, `#${r.number} ${r.title}`); }
      if (first && r.cache?.source === "cache") {
        // shown from the local cache: GitHub is checked right now; reload when the check says it changed
        setChecking(true);
        const tok = r.cache.token;
        listenCacheEvents();
        const done = (ev: CacheEvent) => {
          if (ev.token !== tok || ev.part !== "issue") return false;
          setChecking(false);
          if (ev.changed) void load();
          return true;
        };
        if (cacheEvents.some((ev) => done(ev) && Date.now() - ev.at < 60_000)) return;
        const off = onCacheEvent((ev) => { if (done(ev)) off(); });
        setTimeout(() => { off(); setChecking(false); }, 60_000);
      }
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  useEffect(() => { void load(true); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  const analysing = d?.analysis && ["queued", "preparing", "running"].includes(d.analysis.state);
  useEffect(() => { // follow the analysis until it ends (then the discussion panel has the answer)
    if (!analysing) return;
    const t = setInterval(() => void get<IssueData>(`${base}?cached=true`).then((r) => setD((x) => (x ? { ...x, analysis: r.analysis } : r))).catch(() => undefined), 4000);
    return () => clearInterval(t);
  }, [analysing, base]);
  // the wiki the analysis runs in (its preferences are the run's): the repository's, else the one chosen here
  const targetWiki = d?.wiki_workspace_id || pick || available[0]?.id || undefined;
  const analyze = async () => {
    const wiki = targetWiki;
    if (!d || !wiki) return;
    setBusy(true);
    try {
      if (!d.wiki_workspace_id) await put("/github/repo-wiki", { repo: d.repo, workspace_id: wiki });
      await post(`${base}/analyze`, { workspace_id: wiki, agent_config: agent });
      setAgent({}); // a one-off choice: the next analysis starts from the defaults again
      await load();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const chooseWiki = async (wiki: string) => {
    if (!d || !wiki) return;
    try {
      await put("/github/repo-wiki", { repo: d.repo, workspace_id: wiki });
      setD({ ...d, wiki_workspace_id: wiki });
      shown.current = `${wiki}:${d.doc_path}`;
      onReady(wiki, d.doc_path, `#${d.number} ${d.title}`);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await load();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const close = async (reason: "completed" | "not_planned") => {
    if (!(await confirmAction({ title: `Close issue #${number} as ${reason === "completed" ? "completed" : "not planned"}?`, message: "It is closed on GitHub (it can be reopened).", confirmLabel: "Close issue" }))) return;
    await run(() => post(`${base}/state`, { action: "close", reason }));
  };
  const md = (s: string) => renderGithubMarkdown(s, repo);
  if (!d) return <div className="pr-view"><div className={err ? "banner warn" : "muted pad"} data-testid="pr-error">{err ?? `Loading ${repo}#${number} from GitHub…`} <a className="btn small" href={`https://github.com/${repo}/issues/${number}`} target="_blank" rel="noreferrer">Open on GitHub</a></div></div>;
  return (
    <div className="pr-view" data-testid="issue-view">
      <div className="pr-head">
        <div className="pr-title-row">
          <span className={`pr-status ${d.state === "OPEN" ? "ready" : "closed"}`} data-testid="issue-state">{d.state === "OPEN" ? "Open issue" : `Closed${d.state_reason === "NOT_PLANNED" ? " (not planned)" : ""}`}</span>
          <h2 className="pr-title">{d.title} <span className="muted">#{d.number}</span></h2>
        </div>
        <div className="pr-meta muted small"><b>{d.repo}</b> · opened by <GhUser login={d.author} bold={false} />{d.assignees.length ? <> · assigned to {d.assignees.map((a) => <span key={a}><GhUser login={a} bold={false} /> </span>)}</> : null}</div>
        <div className="pr-actions">
          {d.state === "OPEN" ? (
            <>
              <button className="btn small danger" disabled={busy} onClick={() => void close("completed")} data-testid="issue-close">Close as completed</button>
              <button className="btn small" disabled={busy} onClick={() => void close("not_planned")} data-testid="issue-close-not-planned">Close as not planned</button>
            </>
          ) : (
            <button className="btn small" disabled={busy} onClick={() => void run(() => post(`${base}/state`, { action: "reopen" }))} data-testid="issue-reopen">Reopen</button>
          )}
          <span className="spacer" />
          {d.wiki_workspace_id ? null : available.length > 0 && (
            <select value={pick || available[0]?.id} onChange={(e) => { setPick(e.target.value); void chooseWiki(e.target.value); }} title="The wiki that keeps this repository's discussions (the agent's analyses)" data-testid="issue-wiki-select">
              {available.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select>
          )}
          {d.analysis && <span className={`git-badge ${d.analysis.state === "failed" ? "warn" : d.analysis.state === "done" ? "clean" : ""}`} title={d.analysis.error ?? (d.analysis.auto ? "Started by itself (Reviews → Issues)" : undefined)} data-testid="issue-analysis-state">{ANALYSIS_LABEL[d.analysis.state] ?? d.analysis.state}</span>}
          {d.analysis?.agent_config && <AgentReceipt config={d.analysis.agent_config} />}
          <button className="btn small primary" disabled={busy || !!analysing || (!d.wiki_workspace_id && available.length === 0)} onClick={() => void analyze()}
            title={`The agent looks into the issue and the code in a discussion of this issue (nothing is posted to GitHub)${docReady ? "" : "; its wiki is chosen first"}`} data-testid="issue-analyze">
            {d.analysis ? "Analyze again" : "Analyze root cause"}
          </button>
          <details className="small" data-testid="issue-analyze-agent">
            <summary>Agent</summary>
            <AgentPicker feature="root_cause" project={targetWiki} value={agent} onChange={setAgent} disabled={busy || !!analysing} />
          </details>
          {checking && <span className="muted small" data-testid="issue-checking">from the local copy · checking GitHub…</span>}
          <CopyLink url={d.url} title={d.title} label={`${d.repo}#${d.number}`} testId="issue-copy-link" />
          <a className="btn small" href={d.url} target="_blank" rel="noreferrer">Open on GitHub</a>
        </div>
      </div>
      {err && <div className="banner warn">{err}</div>}
      <div className="pr-body">
        <div className="pr-main-col" style={{ padding: "8px 16px" }}>
          <article className="markdown-body pr-description" dangerouslySetInnerHTML={{ __html: md(d.body || "_No description._") }} data-testid="issue-body" />
          <section className="pr-conversation">
            <h3>Comments</h3>
            {d.older_hidden > 0 && <div className="muted small">{d.older_hidden} older comment(s) are only on GitHub.</div>}
            {d.comments.map((c) => (
              <div key={c.id} className="pr-conv-item comment" data-testid="issue-comment">
                <div className="small"><GhUser login={c.author} /> <span className="muted">· {new Date(c.created_at).toLocaleString()}</span></div>
                <div className="markdown-body gh-comment-body" dangerouslySetInnerHTML={{ __html: md(c.body) }} />
              </div>
            ))}
            <div className="pr-conv-new">
              <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Comment on the issue (posted on GitHub; ${COMPOSER_HINT})`}
                onKeyDown={(e) => composerKeyDown(e, () => void run(async () => { await post(`${base}/comments`, { body: text }); setText(""); }), setText)} data-testid="issue-comment-text" />
              <div className="row"><button className="btn small primary" disabled={busy || !text.trim()} onClick={() => void run(async () => { await post(`${base}/comments`, { body: text }); setText(""); })} data-testid="issue-comment-send">Comment</button></div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}

const squash = (el: Element | null | undefined) => (el?.textContent ?? "").replace(/\s+/g, " ").trim().slice(0, 160);

/** Where a selection on the Overview is, in words (the agent gets it with the selected text). */
function overviewContext(el: Element): string | undefined {
  const thread = el.closest(".ghc-thread");
  if (thread) return `a line-comment thread on ${squash(thread.querySelector(".ghc-path")) || "a file"}`;
  if (el.closest('[data-testid="pr-description"]')) return "the pull request's description";
  const review = el.closest(".ghc-review");
  if (review) return squash(review.querySelector(".ghc-review-head")) || "a review";
  const comment = el.closest(".ghc-comment");
  if (comment) return squash(comment.querySelector(".ghc-head-text")) || "a comment";
  const event = el.closest(".ghc-event");
  if (event) return `the timeline: ${squash(event.querySelector(".ghc-event-text"))}`;
  if (el.closest(".ghc-merge")) return "the merge box (reviews, checks, conflicts)";
  if (el.closest(".pr-general-drafts")) return "the agent review's general comments (pending)";
  const side = el.closest(".pr-side section");
  if (side) return `the side column: ${squash(side.querySelector("h4, h3")) || "details"}`;
  return undefined;
}
