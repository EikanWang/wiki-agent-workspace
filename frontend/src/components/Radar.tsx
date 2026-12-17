import type React from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentSession, ApiError, del, get, post, put } from "../api";
import TrendChat from "./TrendChat";
import { DiscussBody, Started, useInsightsDiscussion } from "./InsightsDiscussions";
import { Columns, useColumns } from "./Columns";
import { MONTHS, NewCount, NewThings, weeksOf } from "./Insights";
import SelectionAsk from "./SelectionAsk";
import type { AgentConfig } from "./AgentPreferences";
import { type AgentConfigs, RunAgentPicker, TaskAgentPicker, TaskAgents, type TaskModel, hasAgent } from "./InsightsAgents";
import { confirmAction } from "./Confirm";
import { utc8 } from "../time";
import { PeoplePage, usePeople } from "./RadarPeople";

export type RadarTab = "reports" | "digest" | "items" | "trends" | "starred" | "chat" | "people" | "settings";
/** what AI Radar shows: a page, and (Daily new / Items) the day or the week open, (Reports) the report open, (People) the person open */
export interface RadarNav { tab: RadarTab; day?: string | null; weekly?: boolean; topic?: string | null; report?: string | null; person?: string | null }

interface Topic { name: string; new: boolean; items: string[] }
interface DigestMeta { day: string; kind: "daily" | "weekly"; made_at: number | null; items: number | null; topics: Topic[]; new?: number | null; new_names?: string[] }
interface Digest extends DigestMeta {
  text: string; top?: string[]; days?: string[]; llm?: { mode: string; model?: string | null }; agent_configs?: AgentConfigs;
  known?: { label: string; days: number; unmarked: string[] }; check_line?: string;
}
type ReportKind = "week" | "month" | "quarter" | "year" | "custom";
interface ReportMeta {
  id: string; job_id: string; kind: ReportKind; since: string; until: string; label: string; focus: string; status: string; step?: string; error?: string;
  created_at: string; scheduled: boolean; new?: number; new_names?: string[]; facts?: string[]; baseline?: { label: string; days: number };
  agent_configs?: AgentConfigs;
}
interface Report extends ReportMeta { text: string }
const AGENT_TASKS: Record<string, string> = { "AI Radar daily digest": "Digest", "AI Radar report": "Report", "AI Radar terms": "What a day is about", "AI Radar check": "New-things check" };
type ReadNew = Record<string, string[]>;
type Schedule = { enabled: boolean; time: string; reports: Record<"week" | "month" | "quarter" | "year", boolean> };
interface SourceState { at?: string; ok_at?: string; error?: string | null; new?: number; total?: number }
interface Job { id: string; status: string; step: string; log: string[]; error: string | null; started_at: number; finished_at: number | null; result?: unknown }
interface Overview {
  today: string; days: { day: string; items: number; unread: number }[]; daily: DigestMeta[]; weekly: DigestMeta[]; reports: ReportMeta[]; read: ReadNew;
  sources: Record<string, SourceState>; starred: number; jobs: Job[]; schedule: Schedule & { held: string | null };
}
export interface RadarItem {
  id: string; source: string; kind: string; title: string; url: string; summary?: string; authors?: string[]; published?: string | null;
  score?: number | null; tags?: string[]; extra?: Record<string, unknown>; day?: string; star?: boolean; read?: boolean; hidden?: boolean;
}
interface Source {
  id: string; name: string; type: string; kind: string; enabled: boolean; builtin?: boolean; url?: string; pattern?: string;
  categories?: string[]; repos?: string[]; topics?: string[]; min_stars?: number; min_points?: number; limit?: number;
}
type LlmCfg = TaskModel;
interface Settings {
  data_dir: string; interests: string; sources: Source[]; schedule: Schedule;
  timezone_offset: number; llm: LlmCfg; endpoint: { base_url: string; model: string; has_key: boolean };
}

const KINDS: [string, string][] = [["paper", "Papers"], ["model", "Models"], ["dataset", "Datasets"], ["space", "Spaces"], ["release", "Releases"],
  ["repo", "New repos"], ["blog", "Labs & blogs"], ["community", "Community"]];
const KIND_LABEL = Object.fromEntries(KINDS);
const SCORE: Record<string, string> = { paper: "▲", model: "♥", dataset: "♥", space: "♥", repo: "★", community: "▲" };
const TABS: [RadarTab, string][] = [["reports", "Reports"], ["digest", "Daily new"], ["trends", "Trends"], ["items", "Items"], ["starred", "Starred"], ["chat", "Chat"], ["people", "People"], ["settings", "Settings"]];
/** the pages a login sees: People only for the server's owner signed in with GitHub (private) */
const tabsFor = (owner: boolean) => TABS.filter(([t]) => owner || t !== "people");
const REPORT_KINDS: [ReportKind, string][] = [["week", "Week"], ["month", "Month"], ["quarter", "Quarter"], ["year", "Year"], ["custom", "Dates"]];
/** how many of the new things marked in a digest ("d:<day>") or a report ("r:<id>") are not read yet */
const unreadOf = (read: ReadNew, key: string, names?: string[]) => (names ?? []).filter((n) => !(read[key] ?? []).includes(n)).length;
async function saveRead(key: string, names: string[], on: boolean): Promise<string[]> {
  const r = await put<{ read: string[] }>("/radar/read-new", { key, names, read: on });
  radarChanged();
  return r.read;
}
const SEEN_KEY = "waw.radar.seenDigest";

/** what the reader opens: AI Radar's copy of a paper / post (a read-only document), or a pull request */
export type RadarRead = { path: string; title: string; format: string; url: string; pr?: undefined } | { pr: { repo: string; number: number }; path?: undefined };
type OnRead = (r: RadarRead) => void | Promise<unknown>;

/** gets the reader's copy (a paper's PDF can take a few seconds), then opens it */
async function readIn(onRead: OnRead, what: { id?: string; url?: string }) {
  const r = await post<RadarRead>("/radar/read", what);
  radarChanged();
  await onRead(r);
}
const plainClick = (e: React.MouseEvent) => e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey;

/** tells every AI Radar part (the panel, the page, the activity badge) to load again */
export const radarChanged = () => window.dispatchEvent(new Event("waw-radar-changed"));

function useOverview() {
  const [ov, setOv] = useState<Overview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setOv(await get<Overview>("/radar/overview"));
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, []);
  useEffect(() => {
    void load();
    const on = () => void load();
    window.addEventListener("waw-radar-changed", on);
    return () => window.removeEventListener("waw-radar-changed", on);
  }, [load]);
  const running = (ov?.jobs ?? []).some((j) => j.status === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void load(), 2000);
    return () => clearInterval(t);
  }, [running, load]);
  // a run just ended: the other parts load again too
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !running) radarChanged();
    was.current = running;
  }, [running]);
  return { ov, err, load, running };
}

/** The activity bar's dot: a daily digest newer than the last one opened. */
export function useRadarFresh(on: boolean) {
  const [latest, setLatest] = useState<string | null>(null);
  const [seen, setSeen] = useState<string | null>(() => localStorage.getItem(SEEN_KEY));
  useEffect(() => {
    if (!on) return;
    const load = () => get<Overview>("/radar/overview").then((o) => setLatest(o.daily[0]?.day ?? null)).catch(() => undefined);
    void load();
    const t = setInterval(load, 5 * 60_000);
    const sync = () => { setSeen(localStorage.getItem(SEEN_KEY)); void load(); };
    window.addEventListener("waw-radar-changed", sync);
    return () => { clearInterval(t); window.removeEventListener("waw-radar-changed", sync); };
  }, [on]);
  return !!latest && (!seen || latest > seen);
}

async function runRadar(body: { fetch: boolean; daily?: string | null; sources?: string[] }) {
  await post("/radar/run", body);
  radarChanged();
}

/** Sidebar: the pages, the latest days, and what runs. */
export function RadarPanel({ nav, onNav, owner = false }: { nav: RadarNav | null; onNav: (n: RadarNav) => void; owner?: boolean }) {
  const { ov, err, running } = useOverview();
  const people = usePeople(owner).ov;
  const [busy, setBusy] = useState(false);
  const [runErr, setRunErr] = useState<string | null>(null);
  const job = ov?.jobs.filter((j) => j.status === "running").slice(-1)[0] ?? null;
  const lastFetch = Object.values(ov?.sources ?? {}).map((s) => s.at ?? "").sort().slice(-1)[0];
  const digested = new Set((ov?.daily ?? []).map((d) => d.day));
  const go = async () => {
    setBusy(true); setRunErr(null);
    try { await runRadar({ fetch: true, daily: ov?.today }); } catch (e) { setRunErr((e as ApiError).message); } finally { setBusy(false); }
  };
  return (
    <div className="insights-panel radar-panel" data-testid="radar-panel">
      <div className="local-head"><b>AI Radar</b></div>
      <div className="radar-nav">
        {tabsFor(owner).map(([t, label]) => (
          <button key={t} className={`list-item ${nav?.tab === t ? "selected" : ""}`} onClick={() => onNav({ tab: t })} data-testid={`radar-nav-${t}`}>
            <span>{label}</span>
            {t === "starred" && ov && ov.starred > 0 && <span className="muted small">{ov.starred}</span>}
            {t === "items" && ov?.days[0] && <span className="muted small">{ov.days[0].unread} unread</span>}
            {t === "people" && people && <span className="muted small" title="Private: only you see it" data-testid="radar-people-unread">🔒 {people.unread ? `${people.unread} unread` : people.people.length}</span>}
            {t === "reports" && ov && <NewCount n={ov.reports.reduce((n, r) => n + (r.new ?? 0), 0)} unread={ov.reports.reduce((n, r) => n + unreadOf(ov.read, `r:${r.id}`, r.new_names), 0)} testId="radar-reports-unread" />}
            {t === "digest" && ov && <NewCount n={ov.daily.reduce((n, d) => n + (d.new ?? 0), 0)} unread={ov.daily.reduce((n, d) => n + unreadOf(ov.read, `d:${d.day}`, d.new_names), 0)} testId="radar-daily-unread" />}
          </button>
        ))}
      </div>
      <div className="radar-run">
        <button className="btn small primary" disabled={busy || running} onClick={() => void go()} title="Fetch every enabled source now, then write today's digest" data-testid="radar-run">
          {running ? "Working…" : "Fetch & digest"}</button>
        {job && <div className="muted small" data-testid="radar-run-step">⏳ {job.step}</div>}
        {!job && lastFetch && <div className="muted small">Last fetch {utc8(lastFetch, false)}</div>}
        {ov && <div className="muted small">{ov.schedule.enabled ? `⏰ daily at ${ov.schedule.time}${ov.schedule.held ? ` — ${ov.schedule.held}` : ""}` : "Schedule off (Settings)"}</div>}
        {(runErr || err) && <div className="error-text small">{runErr ?? err}</div>}
      </div>
      <div className="small strong pad-x">Days</div>
      <div className="insights-repos" data-testid="radar-days">
        {ov && ov.days.length === 0 && <div className="muted small pad">Nothing fetched yet.</div>}
        {ov?.days.map((d) => (
          <button key={d.day} className={`list-item ${nav?.day === d.day && (nav.tab === "digest" || nav.tab === "items") && !nav.weekly ? "selected" : ""}`}
            onClick={() => onNav({ tab: digested.has(d.day) ? "digest" : "items", day: d.day })} data-testid="radar-day" data-day={d.day}>
            <span className="insights-repo-name">{d.day}{d.day === ov.today ? " · today" : ""}</span>
            <span className="muted small">{d.items} items · {d.unread} unread{digested.has(d.day) ? " · 📰 digest" : ""}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** The page: what the sidebar chose. */
export default function RadarView({ nav: asked, onNav, sessions = [], onRead, owner = false }: { nav: RadarNav; onNav: (n: RadarNav) => void; sessions?: AgentSession[]; onRead: OnRead;
  owner?: boolean }) {
  const { ov, err, running } = useOverview();
  const nav: RadarNav = asked.tab === "people" && !owner ? { tab: "digest" } : asked;
  const job = ov?.jobs.filter((j) => j.status === "running").slice(-1)[0] ?? ov?.jobs.slice(-1)[0] ?? null;
  if (!ov) return <div className="muted pad">{err ?? "Loading…"}</div>;
  const recentFail = job && job.status === "failed" && job.finished_at && Date.now() / 1000 - job.finished_at < 3600 ? job : null;
  return (
    <div className="insights-view radar-view" data-testid="radar-view" data-tab={nav.tab}>
      <div className="insights-head">
        <h2>📡 AI Radar</h2>
        <span className="muted small">{ov.days.length ? `items ${ov.days[ov.days.length - 1].day} … ${ov.days[0].day}` : "nothing fetched yet"} · {ov.daily.length} daily digests · {ov.reports.length} reports</span>
        <span className="spacer" />
        {running && job && <span className="small" data-testid="radar-job">⏳ {job.step}</span>}
      </div>
      {running && job && <details className="small muted radar-log"><summary>Progress</summary><pre>{job.log.slice(-12).join("\n")}</pre></details>}
      {recentFail && <div className="banner warn small" role="alert">The last run failed: {recentFail.error}</div>}
      <div className="insights-body">
        {nav.tab === "reports" && <ReportsPage ov={ov} nav={nav} onNav={onNav} sessions={sessions} onRead={onRead} />}
        {nav.tab === "digest" && <DigestPage ov={ov} nav={nav} onNav={onNav} sessions={sessions} running={running} onRead={onRead} />}
        {nav.tab === "items" && <ItemsPage ov={ov} nav={nav} onNav={onNav} sessions={sessions} onRead={onRead} />}
        {nav.tab === "trends" && <TrendsPage onNav={onNav} />}
        {nav.tab === "starred" && <StarredPage sessions={sessions} onRead={onRead} />}
        {nav.tab === "chat" && <TrendChat repo="AI Radar" base="/radar/chats" sessions={sessions}
          tabs={<div className="muted small pad-x">Conversations with the agent about everything AI Radar fetched and digested.</div>}
          intro={(ask) => (<>
            <h2>Chat about what is new in AI</h2>
            <div className="muted small">The agent reads AI Radar's data folder — every day's items (papers, models, releases, posts…), the daily digests of what is new and the reports — and can open the papers and posts themselves.</div>
            <div className="row trend-chat-period">
              <button className="link-btn small" onClick={() => ask("What were the main trends in AI over the last 30 days, with the key papers and releases?")}>Trends, 30 days</button>
              <button className="link-btn small" onClick={() => ask("Which new open models came out this week, and how do they compare?")}>New open models</button>
              <button className="link-btn small" onClick={() => ask("What is new in efficient inference (kernels, quantization, serving) lately?")}>Efficient inference</button>
              <button className="link-btn small" onClick={() => ask("Pick the 5 papers of the last week most worth a deep read, and explain why.")}>Papers to read</button>
            </div>
          </>)} />}
        {nav.tab === "people" && owner && <PeoplePage person={nav.person ?? null} onPerson={(person) => onNav({ tab: "people", person })} sessions={sessions} />}
        {nav.tab === "settings" && <RadarSettings ov={ov} />}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------- digests

function DigestPage({ ov, nav, onNav, sessions, running, onRead }: { ov: Overview; nav: RadarNav; onNav: (n: RadarNav) => void; sessions: AgentSession[]; running: boolean; onRead: OnRead }) {
  const weekly = !!nav.weekly;
  const list = weekly ? ov.weekly : ov.daily;
  const day = nav.day && (weekly || list.some((d) => d.day === nav.day)) ? nav.day : list[0]?.day ?? null;
  const exists = !!day && list.some((d) => d.day === day);
  const cols = useColumns();
  const discKey = exists ? `digest:${weekly ? "weekly" : "daily"}:${day}` : null;
  const disc = useInsightsDiscussion("@radar", discKey, sessions, (body) => post<Started>("/radar/discuss", body),
    { label: "digest", onFold: () => cols.setMainFolded(true) }, "/radar/discussion");
  useEffect(() => {
    if (exists && !weekly && day && day > (localStorage.getItem(SEEN_KEY) ?? "")) {
      localStorage.setItem(SEEN_KEY, day);
      radarChanged();
    }
  }, [exists, weekly, day]);
  return (
    <Columns cols={cols} mainLabel="digest" panel={disc.panel} panelShown={disc.shown} list={<>
      {ov.weekly.length > 0 && (
        <span className="mode-switch insights-tabs" role="tablist">
          <button role="tab" aria-selected={!weekly} className={!weekly ? "active" : ""} onClick={() => onNav({ tab: "digest" })} data-testid="radar-digest-daily">Daily ({ov.daily.length})</button>
          <button role="tab" aria-selected={weekly} className={weekly ? "active" : ""} onClick={() => onNav({ tab: "digest", weekly: true })}
            title="The weekly digests written before the reports (Reports: a week, a month … now)" data-testid="radar-digest-weekly">Earlier weekly ({ov.weekly.length})</button>
        </span>
      )}
      <div className="insights-items" data-testid="radar-digest-list">
        {list.length === 0 && <div className="muted small pad">No {weekly ? "weekly" : "daily"} digest yet.</div>}
        {list.map((d) => (
          <button key={d.day} className={`list-item ${d.day === day ? "selected" : ""}`} onClick={() => onNav({ tab: "digest", day: d.day, weekly })} data-testid="radar-digest-item" data-day={d.day}>
            <span className="insights-item-main"><b>{weekly ? `Week of ${d.day}` : d.day}{!weekly && d.day === ov.today ? " · today" : ""}</b>
              <span className="muted small">{d.items ?? 0} items{d.new != null ? ` · ${d.new} new` : ""}</span></span>
            {!weekly && <NewCount n={d.new ?? undefined} unread={unreadOf(ov.read, `d:${d.day}`, d.new_names)} />}
          </button>
        ))}
      </div>
    </>} main={
      <div className="insights-main">
        {exists && day
          ? <DigestViewer key={`${weekly}:${day}`} kind={weekly ? "weekly" : "daily"} day={day} read={ov.read[`${weekly ? "w" : "d"}:${day}`] ?? []} running={running} onDiscuss={disc.ask} agent={disc.picker} onRead={onRead}
              onTopic={(t) => onNav({ tab: "items", day, topic: t })} onItems={() => onNav({ tab: "items", day })} />
          : <NoDigest ov={ov} weekly={weekly} running={running} />}
      </div>} />
  );
}

function NoDigest({ ov, weekly, running }: { ov: Overview; weekly: boolean; running: boolean }) {
  const [err, setErr] = useState<string | null>(null);
  const run = (b: Parameters<typeof runRadar>[0]) => runRadar(b).catch((e) => setErr((e as ApiError).message));
  const fetched = ov.days.some((d) => d.day === ov.today);
  return (
    <div className="insights-report" data-testid="radar-no-digest">
      {weekly ? (<>
        <div>No weekly digest here. A week, a month, a quarter or a year is summed up in Reports now.</div>
      </>) : (<>
        <div>No digest for today yet.</div>
        <div className="muted small">AI Radar fetches papers (arXiv, Hugging Face Daily Papers), trending models and datasets, GitHub releases and new repositories, lab blogs and Hacker News, then the model writes a short digest of only what is new for your interests (Settings), checked against every earlier day.</div>
        <div className="row">
          <button className="btn small primary" disabled={running} onClick={() => void run({ fetch: true, daily: ov.today })} data-testid="radar-first-run">Fetch & write today's digest</button>
          {fetched && <button className="btn small" disabled={running} onClick={() => void run({ fetch: false, daily: ov.today })} data-testid="radar-write-today">Write it from what was fetched</button>}
        </div>
      </>)}
      {err && <div className="error-text small">{err}</div>}
    </div>
  );
}

function DigestViewer({ kind, day, read, running, onDiscuss, onTopic, onItems, onRead, agent }: { kind: "daily" | "weekly"; day: string; read: string[]; running: boolean; onDiscuss: (b: DiscussBody) => Promise<void>;
  onTopic: (name: string) => void; onItems: () => void; onRead: OnRead;
  /** the agent of the next discussion (useInsightsDiscussion's picker) */
  agent?: React.ReactNode }) {
  const [d, setD] = useState<Digest | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { opening, openLink } = useOpenLink(onRead, setErr);
  const textRef = useRef<HTMLDivElement>(null);
  const load = useCallback(() => get<Digest>(`/radar/digests/${kind}/${day}`).then(setD).catch((e) => setErr((e as ApiError).message)), [kind, day]);
  useEffect(() => {
    void load();
    const on = () => void load();
    window.addEventListener("waw-radar-changed", on);
    return () => window.removeEventListener("waw-radar-changed", on);
  }, [load]);
  if (!d) return <div className="muted pad">{err ?? "Loading…"}</div>;
  const rewrite = async () => {
    if (!(await confirmAction({ title: "Write this digest again?", message: "The model writes it again from the same items (the current one is replaced).", confirmLabel: "Rewrite" }))) return;
    try { await runRadar({ fetch: false, daily: day }); } catch (e) { setErr((e as ApiError).message); }
  };
  return (
    <div className="insights-report" data-testid="radar-digest" data-day={day} data-kind={kind}>
      <div className="row nowrap">
        <b>{kind === "daily" ? `New on ${day}` : `Weekly digest · week of ${day}`}</b>
        <span className="muted small">{d.items ?? 0} items{d.made_at ? ` · written ${utc8(d.made_at * 1000, false)}` : ""}{d.llm?.mode === "agent" ? " · by the agent" : ""}</span>
        <span className="spacer" />
        <button className="btn small" disabled={busy} onClick={async () => { setBusy(true); setErr(null); try { await onDiscuss({}); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); } }}
          title="Ask the agent what to look at first: a new discussion in the panel on the right (or select a part: Discuss this)" data-testid="radar-digest-ask">Ask about all of it</button>
        {agent}
        {kind === "daily" && <button className="btn small" onClick={onItems} title="Every item of the day" data-testid="radar-digest-items">All items</button>}
        {kind === "daily" && <button className="btn small" disabled={running} onClick={() => void rewrite()} title="Write the digest again" data-testid="radar-digest-rewrite">Rewrite</button>}
      </div>
      {d.known && (
        <div className="row small">
          <span className="chip new-vs" title={`What counts as new: the names already known lose their 🆕, the model checks the rest against the earlier digests' term registry${d.known.unmarked.length ? `\nNot new (known): ${d.known.unmarked.join("; ")}` : ""}`}
            data-testid="radar-digest-baseline">🆕 new vs {d.known.label} ({d.known.days} day{d.known.days === 1 ? "" : "s"})</span>
          {d.check_line && <span className="muted">{d.check_line}</span>}
        </div>
      )}
      <TaskAgents configs={d.agent_configs} labels={AGENT_TASKS} />
      {d.topics.length > 0 && (
        <div className="radar-topics" data-testid="radar-digest-topics">
          {d.topics.map((t) => (
            <button key={t.name} className={`chip radar-topic ${t.new ? "new" : ""}`} onClick={() => onTopic(t.name)} title={`${t.new ? "A new topic (no earlier digest had it). " : ""}Show its ${t.items.length} item(s)`}
              data-testid="radar-topic" data-new={t.new ? "1" : "0"}>{t.new ? "🆕 " : ""}{t.name} <span className="muted">{t.items.length}</span></button>
          ))}
        </div>
      )}
      {opening && <div className="muted small" data-testid="radar-opening">Opening {opening} in the reader…</div>}
      <div ref={textRef} className="insights-report-text radar-digest-text" onClickCapture={openLink}
        title="Links open in the reader, where you discuss any part with the agent (Ctrl/⌘-click: the original page)">
        <NewThings repo="AI Radar" readKey={`${kind === "daily" ? "d" : "w"}:${day}`} text={d.text.replace(/^# .*\n/, "")} read={read} onRead={() => undefined}
          save={(names, on) => saveRead(`${kind === "daily" ? "d" : "w"}:${day}`, names, on)} label={kind === "daily" ? `Daily digest ${day}` : `Weekly digest · week of ${day}`} /></div>
      <SelectionAsk container={textRef} within=".radar-digest-text" label="Discuss this" sendLabel="Start discussion" pictures={false} optional testId="radar-sel"
        hint="A new discussion in the panel on the right, with the digest as its material" extra={agent}
        onAsk={async (part, question, _images, format) => { await onDiscuss({ quote: part.quote, question, answer_format: format }); }} />
      {err && <div className="error-text small">{err}</div>}
    </div>
  );
}

/** A link of a digest or a report (a paper, a post, a model, a pull request) opens in the reader; Ctrl/⌘-click: the original. */
function useOpenLink(onRead: OnRead, setErr: (e: string | null) => void) {
  const [opening, setOpening] = useState<string | null>(null);
  const openLink = (e: React.MouseEvent) => {
    const a = (e.target as HTMLElement).closest("a");
    const href = a?.getAttribute("href") ?? "";
    if (!a || !/^https?:\/\//.test(href) || !plainClick(e)) return;
    e.preventDefault();
    e.stopPropagation();
    setOpening(href);
    setErr(null);
    readIn(onRead, { url: href }).catch((x) => setErr(`${(x as ApiError).message} — Ctrl/⌘-click the link for the original`)).finally(() => setOpening(null));
  };
  return { opening, openLink };
}

// ---------------------------------------------------------------------- reports

function ReportsPage({ ov, nav, onNav, sessions, onRead }: { ov: Overview; nav: RadarNav; onNav: (n: RadarNav) => void; sessions: AgentSession[]; onRead: OnRead }) {
  const open = nav.report && ov.reports.some((r) => r.id === nav.report) ? nav.report : null;
  const cols = useColumns();
  const disc = useInsightsDiscussion("@radar", open && ov.reports.find((r) => r.id === open)?.status === "done" ? `report:${open}` : null, sessions,
    (body) => post<Started>("/radar/discuss", body), { label: "report", onFold: () => cols.setMainFolded(true) }, "/radar/discussion");
  return (
    <Columns cols={cols} mainLabel="report" panel={disc.panel} panelShown={disc.shown} list={<>
      <RadarNewReport today={ov.today} onCreated={(id) => onNav({ tab: "reports", report: id })} />
      <div className="insights-items" data-testid="radar-report-list">
        {ov.reports.length === 0 && <div className="muted small pad">No report yet. A report sums up a period's technical trends and creative ideas from its daily digests; turn on the weekly / monthly … reports in Settings, or write one above.</div>}
        {REPORT_KINDS.map(([k, label]) => {
          const rows = ov.reports.filter((r) => r.kind === k);
          if (!rows.length) return null;
          return (
            <div key={k}>
              <div className="small strong pad-x">{label}</div>
              {rows.map((r) => (
                <button key={r.id} className={`list-item ${r.id === open ? "selected" : ""}`} onClick={() => onNav({ tab: "reports", report: r.id })} data-testid="radar-report-item" data-id={r.id}>
                  <span className="insights-item-main"><b>{r.label}</b>
                    <span className="muted small">{r.status === "done" ? `${r.new ?? 0} new` : r.status === "running" ? `⏳ ${r.step ?? "writing"}` : r.status}{r.scheduled ? " · scheduled" : ""}{r.focus ? ` · ${r.focus.slice(0, 40)}` : ""}</span></span>
                  <NewCount n={r.new} unread={unreadOf(ov.read, `r:${r.id}`, r.new_names)} />
                </button>
              ))}
            </div>
          );
        })}
      </div>
    </>} main={
      <div className="insights-main">
        {open
          ? <RadarReportViewer key={open} id={open} read={ov.read[`r:${open}`] ?? []} onDiscuss={disc.ask} agent={disc.picker} onRead={onRead} onDeleted={() => onNav({ tab: "reports" })} />
          : <div className="insights-report muted" data-testid="radar-no-report">Open a report, or write one for a week, a month, a quarter, a year or any dates: the technical trends (new, rising, fading, and why), the creative ideas, what was genuinely new and what is worth reading in full.</div>}
      </div>} />
  );
}

function RadarNewReport({ today, onCreated }: { today: string; onCreated: (id: string) => void }) {
  const [period, setPeriod] = useState<ReportKind>("week");
  const thisYear = Number(today.slice(0, 4));
  const thisMonth = Number(today.slice(5, 7)) - 1;
  const [year, setYear] = useState(thisYear);
  const weekList = useMemo(() => weeksOf(year), [year]);
  const [week, setWeek] = useState("");
  const lastMonth = year === thisYear ? thisMonth : 11;
  const [month, setMonth] = useState(thisMonth);
  const lastQ = year === thisYear ? Math.floor(thisMonth / 3) + 1 : 4;
  const [quarter, setQuarter] = useState(Math.floor(thisMonth / 3) + 1);
  const years = Array.from({ length: 4 }, (_, i) => thisYear - i);
  const [since, setSince] = useState(addDays(today, -30));
  const [until, setUntil] = useState(today);
  const [focus, setFocus] = useState("");
  const [agentCfg, setAgentCfg] = useState<AgentConfig>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const create = async () => {
    setBusy(true);
    setErr(null);
    try {
      const value = period === "week" ? (week || weekList[0]?.[0]) : period === "month" ? `${year}-${String(Math.min(month, lastMonth) + 1).padStart(2, "0")}`
        : period === "quarter" ? `${year}-Q${Math.min(quarter, lastQ)}` : String(year);
      const agent = hasAgent(agentCfg) ? { agent_config: agentCfg } : {};
      const r = await post<ReportMeta>("/radar/reports", period === "custom" ? { period, since, until, focus, ...agent } : { period, value, focus, ...agent });
      setAgentCfg({});
      radarChanged();
      onCreated(r.id);
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="insights-new" data-testid="radar-new-report">
      <span className="mode-switch" role="tablist">
        {REPORT_KINDS.map(([p, label]) => <button key={p} role="tab" aria-selected={period === p} className={period === p ? "active" : ""} onClick={() => setPeriod(p)} data-testid={`radar-period-${p}`}>{label}</button>)}
      </span>
      {period === "custom" && (
        <span className="row nowrap small">from <input type="date" value={since} max={today} onChange={(e) => setSince(e.target.value)} data-testid="radar-since" /> to <input type="date" value={until} max={today} onChange={(e) => setUntil(e.target.value)} data-testid="radar-until" /></span>
      )}
      {period !== "custom" && (
        <select value={year} onChange={(e) => { setYear(Number(e.target.value)); setWeek(""); }} title="Year" data-testid="radar-year">
          {years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      )}
      {period === "week" && (
        <select value={week || weekList[0]?.[0] || ""} onChange={(e) => setWeek(e.target.value)} data-testid="radar-week">
          {weekList.map(([m, l]) => <option key={m} value={m}>{l}</option>)}
        </select>
      )}
      {period === "month" && (
        <select value={Math.min(month, lastMonth)} onChange={(e) => setMonth(Number(e.target.value))} data-testid="radar-month">
          {MONTHS.slice(0, lastMonth + 1).map((m, i) => <option key={m} value={i}>{m}</option>)}
        </select>
      )}
      {period === "quarter" && (
        <select value={Math.min(quarter, lastQ)} onChange={(e) => setQuarter(Number(e.target.value))} data-testid="radar-quarter">
          {[1, 2, 3, 4].slice(0, lastQ).map((q) => <option key={q} value={q}>Q{q} ({MONTHS[3 * q - 3].slice(0, 3)} – {MONTHS[3 * q - 1].slice(0, 3)})</option>)}
        </select>
      )}
      <input className="insights-focus" value={focus} onChange={(e) => setFocus(e.target.value)} placeholder="focus (optional), e.g. inference efficiency, agents" data-testid="radar-focus" />
      <RunAgentPicker value={agentCfg} onChange={setAgentCfg} />
      <button className="btn small primary" disabled={busy} onClick={() => void create()} data-testid="radar-create-report">{busy ? "Starting…" : "Write report"}</button>
      {err && <span className="error-text small" role="alert">{err}</span>}
    </div>
  );
}

function RadarReportViewer({ id, read, onDiscuss, onRead, onDeleted, agent }: { id: string; read: string[]; onDiscuss: (b: DiscussBody) => Promise<void>; onRead: OnRead; onDeleted: () => void;
  agent?: React.ReactNode }) {
  const [r, setR] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { opening, openLink } = useOpenLink(onRead, setErr);
  const textRef = useRef<HTMLDivElement>(null);
  const load = useCallback(() => get<Report>(`/radar/reports/${id}`).then(setR).catch((e) => setErr((e as ApiError).message)), [id]);
  useEffect(() => {
    void load();
    const on = () => void load();
    window.addEventListener("waw-radar-changed", on);
    return () => window.removeEventListener("waw-radar-changed", on);
  }, [load]);
  useEffect(() => {
    if (r?.status !== "running") return;
    const t = setInterval(() => void load(), 2000);
    return () => clearInterval(t);
  }, [r?.status, load]);
  if (!r) return <div className="muted pad">{err ?? "Loading…"}</div>;
  const remove = async () => {
    if (!(await confirmAction({ title: `Delete the report of ${r.label}?`, message: "Its discussions stay.", confirmLabel: "Delete" }))) return;
    try { await del(`/radar/reports/${id}`); radarChanged(); onDeleted(); } catch (e) { setErr((e as ApiError).message); }
  };
  const text = r.text.replace(/^# .*\n/, "");
  return (
    <div className="insights-report" data-testid="radar-report" data-id={id} data-status={r.status}>
      <div className="row nowrap">
        <b>{r.text.match(/^# (.*)/)?.[1] ?? `AI Radar — ${r.label}`}</b>
        <span className="muted small">{r.since} – {r.until}{r.scheduled ? " · scheduled" : ""}</span>
        <span className="spacer" />
        {r.status === "done" && <button className="btn small" disabled={busy} onClick={async () => { setBusy(true); setErr(null); try { await onDiscuss({}); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); } }}
          title="Ask the agent about the report: a new discussion in the panel on the right (or select a part: Discuss this)" data-testid="radar-report-ask">Ask about it</button>}
        {r.status === "done" && agent}
        {r.status !== "running" && <button className="btn small" onClick={() => void remove()} data-testid="radar-report-delete">Delete</button>}
      </div>
      {r.focus && <div className="small"><span className="muted">Focus:</span> {r.focus}</div>}
      {r.baseline && r.status === "done" && <div className="row small"><span className="chip new-vs" data-testid="radar-report-baseline">🆕 new vs {r.baseline.label} ({r.baseline.days} day{r.baseline.days === 1 ? "" : "s"} with a digest)</span></div>}
      {r.status === "running" && <div className="muted" data-testid="radar-report-running">⏳ {r.step ?? "writing the report"}…</div>}
      {(r.status === "failed" || r.status === "interrupted") && <div className="error-text">The report {r.status === "failed" ? `failed: ${r.error ?? ""}` : "was interrupted (the server restarted): write it again"}</div>}
      {opening && <div className="muted small" data-testid="radar-opening">Opening {opening} in the reader…</div>}
      {r.status === "done" && (
        <div ref={textRef} className="insights-report-text radar-digest-text radar-report-text" onClickCapture={openLink} title="Links open in the reader (Ctrl/⌘-click: the original page)">
          <NewThings repo="AI Radar" readKey={`r:${id}`} text={text} read={read} onRead={() => undefined} save={(names, on) => saveRead(`r:${id}`, names, on)} label={`Report ${r.label}`} />
        </div>
      )}
      {r.status === "done" && <SelectionAsk container={textRef} within=".radar-report-text" label="Discuss this" sendLabel="Start discussion" pictures={false} optional testId="radar-report-sel"
        hint="A new discussion in the panel on the right, with the report as its material" extra={agent}
        onAsk={async (part, question, _images, format) => { await onDiscuss({ quote: part.quote, question, answer_format: format }); }} />}
      <TaskAgents configs={r.agent_configs} labels={AGENT_TASKS} />
      {r.facts && r.facts.length > 0 && <details className="small muted"><summary>How it was made</summary><ul>{r.facts.map((f) => <li key={f}>{f}</li>)}</ul></details>}
      {err && <div className="error-text small">{err}</div>}
    </div>
  );
}

// ---------------------------------------------------------------------- items

async function mark(ids: string[], change: { star?: boolean; read?: boolean; hidden?: boolean }) {
  if (ids.length) await put("/radar/marks", { ids, ...change });
}

function ItemsPage({ ov, nav, onNav, sessions, onRead }: { ov: Overview; nav: RadarNav; onNav: (n: RadarNav) => void; sessions: AgentSession[]; onRead: OnRead }) {
  const day = nav.day ?? ov.days[0]?.day ?? ov.today;
  const [its, setIts] = useState<RadarItem[] | null>(null);
  const [digest, setDigest] = useState<Digest | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [kind, setKind] = useState<string | null>(null);
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [unread, setUnread] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [sort, setSort] = useState<"picks" | "score" | "newest">("picks");
  const [limit, setLimit] = useState(150);
  const [names, setNames] = useState<Record<string, string>>({});
  const [discItem, setDiscItem] = useState<string | null>(null);
  const [pendingAsk, setPendingAsk] = useState<string | null>(null);
  const cols = useColumns();
  const discKey = discItem ? `item:${discItem}` : null;
  const disc = useInsightsDiscussion("@radar", discKey, sessions, (body) => post<Started>("/radar/discuss", body),
    { label: "items", onFold: () => cols.setMainFolded(true) }, "/radar/discussion");
  useEffect(() => {
    if (pendingAsk && discKey === `item:${pendingAsk}`) {
      setPendingAsk(null);
      disc.ask({}).catch((e) => setErr((e as ApiError).message));
    }
  }, [pendingAsk, discKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const load = useCallback(async () => {
    try {
      setIts((await get<{ items: RadarItem[] }>(`/radar/items?day=${day}`)).items);
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, [day]);
  useEffect(() => {
    setIts(null);
    setLimit(150);
    void load();
    get<Digest>(`/radar/digests/daily/${day}`).then(setDigest).catch(() => setDigest(null));
  }, [day, load]);
  useEffect(() => { get<Settings>("/radar/settings").then((s) => setNames(Object.fromEntries(s.sources.map((x) => [x.id, x.name])))).catch(() => undefined); }, []);
  const topic = nav.topic ? digest?.topics.find((t) => t.name === nav.topic) ?? null : null;
  const rank = useMemo(() => {
    const r = new Map<string, number>();
    (digest?.top ?? []).forEach((id, k) => r.set(id, k));
    (digest?.topics ?? []).forEach((t) => t.items.forEach((id) => { if (!r.has(id)) r.set(id, 1000); }));
    return r;
  }, [digest]);
  const shown = useMemo(() => {
    if (!its) return [];
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const inTopic = topic ? new Set(topic.items) : null;
    const out = its.filter((x) => (hidden || !x.hidden) && (!unread || !x.read) && (!kind || x.kind === kind) && (!source || x.source === source)
      && (!inTopic || inTopic.has(x.id)) && words.every((w) => `${x.title} ${x.summary ?? ""} ${(x.tags ?? []).join(" ")}`.toLowerCase().includes(w)));
    const by = {
      picks: (a: RadarItem, b: RadarItem) => (rank.get(a.id) ?? 1e6) - (rank.get(b.id) ?? 1e6) || (b.score ?? -1) - (a.score ?? -1),
      score: (a: RadarItem, b: RadarItem) => (b.score ?? -1) - (a.score ?? -1),
      newest: (a: RadarItem, b: RadarItem) => (b.published ?? "").localeCompare(a.published ?? ""),
    }[sort];
    return [...out].sort((a, b) => by(a, b) || Number(a.id.startsWith("arxiv:")) - Number(b.id.startsWith("arxiv:")));
  }, [its, q, kind, source, unread, hidden, topic, sort, rank]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    (its ?? []).forEach((x) => { if (hidden || !x.hidden) c[x.kind] = (c[x.kind] ?? 0) + 1; });
    return c;
  }, [its, hidden]);
  const sources = useMemo(() => [...new Set((its ?? []).map((x) => x.source))], [its]);
  const change = async (ids: string[], ch: { star?: boolean; read?: boolean; hidden?: boolean }) => {
    setIts((cur) => cur && cur.map((x) => (ids.includes(x.id) ? { ...x, ...ch } : x)));
    try { await mark(ids, ch); radarChanged(); } catch (e) { setErr((e as ApiError).message); void load(); }
  };
  const days = ov.days.map((d) => d.day);
  const k = days.indexOf(day);
  return (
    <Columns cols={cols} mainLabel="items" panel={disc.panel} panelShown={disc.shown} list={<>
      <div className="row nowrap radar-day-nav">
        <button className="icon-btn small" disabled={k < 0 || k >= days.length - 1} onClick={() => onNav({ tab: "items", day: days[k + 1] })} title="The day before" data-testid="radar-day-prev">‹</button>
        <b>{day}</b>
        <button className="icon-btn small" disabled={k <= 0} onClick={() => onNav({ tab: "items", day: days[k - 1] })} title="The next day" data-testid="radar-day-next">›</button>
        <span className="spacer" />
        {digest && <button className="link-btn small" onClick={() => onNav({ tab: "digest", day })} data-testid="radar-items-digest">📰 Digest</button>}
      </div>
      <div className="insights-items radar-filters" data-testid="radar-filters">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="filter: words in the title / summary" data-testid="radar-filter-text" />
        <button className={`list-item ${kind === null ? "selected" : ""}`} onClick={() => setKind(null)} data-testid="radar-kind" data-kind="">
          <span>All kinds</span><span className="spacer" /><span className="muted small">{Object.values(counts).reduce((a, b) => a + b, 0)}</span></button>
        {KINDS.filter(([kk]) => counts[kk]).map(([kk, label]) => (
          <button key={kk} className={`list-item ${kind === kk ? "selected" : ""}`} onClick={() => setKind(kk)} data-testid="radar-kind" data-kind={kk}>
            <span>{label}</span><span className="spacer" /><span className="muted small">{counts[kk]}</span></button>
        ))}
        <select value={source} onChange={(e) => setSource(e.target.value)} data-testid="radar-filter-source">
          <option value="">Every source</option>
          {sources.map((s) => <option key={s} value={s}>{names[s] ?? s}</option>)}
        </select>
        {digest && digest.topics.length > 0 && (
          <select value={nav.topic ?? ""} onChange={(e) => onNav({ tab: "items", day, topic: e.target.value || null })} data-testid="radar-filter-topic">
            <option value="">Every topic</option>
            {digest.topics.map((t) => <option key={t.name} value={t.name}>{t.new ? "🆕 " : ""}{t.name} ({t.items.length})</option>)}
          </select>
        )}
        <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} data-testid="radar-sort">
          <option value="picks">The digest's picks first</option>
          <option value="score">Most upvoted / starred</option>
          <option value="newest">Newest</option>
        </select>
        <label className="small"><input type="checkbox" checked={unread} onChange={(e) => setUnread(e.target.checked)} data-testid="radar-filter-unread" /> Unread only</label>
        <label className="small"><input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} /> Show "not interested"</label>
      </div>
    </>} main={
      <div className="insights-main">
        <div className="insights-report">
          <div className="row nowrap">
            <b>{shown.length} item{shown.length === 1 ? "" : "s"}</b>
            {topic && <span className="chip">{topic.new ? "🆕 " : ""}{topic.name} <button className="link-btn small" onClick={() => onNav({ tab: "items", day })} aria-label="Every topic">×</button></span>}
            <span className="spacer" />
            <button className="btn small" disabled={!shown.some((x) => !x.read)} onClick={() => void change(shown.filter((x) => !x.read).map((x) => x.id), { read: true })}
              title="Mark every item shown read" data-testid="radar-mark-shown-read">Mark shown read</button>
          </div>
          {err && <div className="error-text small">{err}</div>}
          {!its && <div className="muted">Loading…</div>}
          {its && its.length === 0 && <div className="muted">Nothing was fetched on {day}.</div>}
          <div className="radar-list" data-testid="radar-items">
            {shown.slice(0, limit).map((x) => (
              <ItemRow key={x.id} it={x} sourceName={names[x.source] ?? x.source} selected={discItem === x.id} pick={rank.has(x.id) && (rank.get(x.id) ?? 1e6) < 1000}
                onChange={(ch) => void change([x.id], ch)} onSelect={() => setDiscItem(x.id)}
                onExplain={() => { setDiscItem(x.id); setPendingAsk(x.id); }} onRead={onRead} agent={discItem === x.id ? disc.picker : undefined} />
            ))}
          </div>
          {shown.length > limit && <button className="btn small" onClick={() => setLimit((n) => n + 300)} data-testid="radar-more">Show more ({shown.length - limit})</button>}
        </div>
      </div>} />
  );
}

function ItemRow({ it, sourceName, selected, pick, onChange, onSelect, onExplain, onRead, agent }: { it: RadarItem; sourceName: string; selected: boolean; pick?: boolean;
  onChange: (ch: { star?: boolean; read?: boolean; hidden?: boolean }) => void; onSelect: () => void; onExplain: () => void; onRead: OnRead;
  /** (the selected item) the agent of its next discussion, for 💬 Explain */
  agent?: React.ReactNode }) {
  const [more, setMore] = useState(false);
  const [opening, setOpening] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const read = () => {
    setOpening(true);
    setErr(null);
    readIn(onRead, { id: it.id }).catch((x) => setErr(`${(x as ApiError).message} — Ctrl/⌘-click the title for the original`)).finally(() => setOpening(false));
  };
  const discussion = typeof it.extra?.discussion === "string" ? it.extra.discussion : null;
  const pdf = it.id.startsWith("arxiv:") || it.id.startsWith("hf-paper:") ? `https://arxiv.org/pdf/${it.id.split(":", 2)[1]}` : null;
  return (
    <div className={`radar-item ${it.read ? "read" : ""} ${it.hidden ? "hidden-item" : ""} ${selected ? "selected" : ""}`} data-testid="radar-item" data-id={it.id} onClick={(e) => {
      if (!(e.target as HTMLElement).closest("a, button")) onSelect();
    }}>
      <button className={`icon-btn small radar-star ${it.star ? "on" : ""}`} onClick={() => onChange({ star: !it.star })} title={it.star ? "Unstar" : "Star: keep it in the reading list"}
        aria-pressed={!!it.star} data-testid="radar-star">{it.star ? "★" : "☆"}</button>
      <div className="radar-item-main">
        <div className="radar-item-title">
          {pick && <span className="chip radar-pick" title="One of the digest's top stories">Top</span>}
          <a href={it.url} target="_blank" rel="noreferrer" title="Open it in the reader (Ctrl/⌘-click: the original page)" onClick={(e) => {
            if (plainClick(e)) { e.preventDefault(); read(); } else if (!it.read) onChange({ read: true });
          }} data-testid="radar-item-link">{it.title}</a>
        </div>
        <div className="muted small radar-item-meta">
          <span className="chip">{KIND_LABEL[it.kind] ?? it.kind}</span> {sourceName}
          {it.score != null && <> · {SCORE[it.kind] ?? "score"} {it.score}</>}
          {it.published && <> · {it.published.slice(0, 10)}</>}
          {it.authors && it.authors.length > 0 && <> · {it.authors.slice(0, 3).join(", ")}{it.authors.length > 3 ? " et al." : ""}</>}
          {(it.tags ?? []).slice(0, 4).map((t) => <span key={t} className="radar-tag">{t}</span>)}
          {discussion && <> · <a href={discussion} target="_blank" rel="noreferrer">discussion</a></>}
          {pdf && <> · <a href={pdf} target="_blank" rel="noreferrer">PDF</a></>}
        </div>
        {it.summary && <div className={`small radar-item-summary ${more ? "open" : ""}`} onClick={() => setMore((m) => !m)} title={more ? "Fold" : "Show all of it"}>{it.summary}</div>}
        {opening && <div className="muted small" data-testid="radar-opening">Opening it in the reader…</div>}
        {err && <div className="error-text small" data-testid="radar-read-error">{err}</div>}
      </div>
      <div className="radar-item-actions">
        <button className="btn small" disabled={opening} onClick={read} data-testid="radar-open"
          title={it.url.includes("/pull/") ? "Open the pull request in the app's PR view, where you discuss it with the agent" : "Read it in the app's reader (a paper as its PDF, a post as text): select any part to discuss it with the agent"}>📖 Read</button>
        <button className="btn small" onClick={onExplain} title="Ask the agent to explain it (it reads the paper / the post): a discussion in the panel on the right" data-testid="radar-explain">💬 Explain</button>
        {agent}
        <button className="icon-btn small" onClick={() => onChange({ read: !it.read })} title={it.read ? "Mark unread" : "Mark read"} aria-pressed={!!it.read} data-testid="radar-read">{it.read ? "●" : "○"}</button>
        <button className="icon-btn small" onClick={() => onChange({ hidden: !it.hidden })} title={it.hidden ? "Interested after all" : "Not interested: hidden, and the next digests rank such things lower"}
          aria-pressed={!!it.hidden} data-testid="radar-hide">{it.hidden ? "↺" : "🚫"}</button>
      </div>
    </div>
  );
}

function StarredPage({ sessions, onRead }: { sessions: AgentSession[]; onRead: OnRead }) {
  const [rows, setRows] = useState<RadarItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [discItem, setDiscItem] = useState<string | null>(null);
  const [pendingAsk, setPendingAsk] = useState<string | null>(null);
  const discKey = discItem ? `item:${discItem}` : null;
  const disc = useInsightsDiscussion("@radar", discKey, sessions, (body) => post<Started>("/radar/discuss", body), undefined, "/radar/discussion");
  useEffect(() => {
    if (pendingAsk && discKey === `item:${pendingAsk}`) {
      setPendingAsk(null);
      disc.ask({}).catch((e) => setErr((e as ApiError).message));
    }
  }, [pendingAsk, discKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const load = useCallback(() => get<{ items: RadarItem[] }>("/radar/starred").then((r) => setRows(r.items)).catch((e) => setErr((e as ApiError).message)), []);
  useEffect(() => { void load(); }, [load]);
  const change = async (id: string, ch: { star?: boolean; read?: boolean; hidden?: boolean }) => {
    setRows((cur) => cur && cur.map((x) => (x.id === id ? { ...x, ...ch } : x)));
    try { await mark([id], ch); radarChanged(); } catch (e) { setErr((e as ApiError).message); }
  };
  return (
    <>
      <div className="insights-main">
        <div className="insights-report" data-testid="radar-starred">
          <div className="row nowrap"><b>Reading list</b><span className="muted small">the items you starred, newest star first (unstarred ones leave the list when it loads again)</span></div>
          {err && <div className="error-text small">{err}</div>}
          {rows && rows.length === 0 && <div className="muted">Nothing starred yet: star (☆) the items worth coming back to.</div>}
          <div className="radar-list">
            {rows?.map((x) => <ItemRow key={x.id} it={{ ...x, star: x.star ?? true }} sourceName={x.source} selected={discItem === x.id}
              onChange={(ch) => void change(x.id, ch)} onSelect={() => setDiscItem(x.id)} onExplain={() => { setDiscItem(x.id); setPendingAsk(x.id); }} onRead={onRead}
              agent={discItem === x.id ? disc.picker : undefined} />)}
          </div>
        </div>
      </div>
      {disc.panel}
    </>
  );
}

// ---------------------------------------------------------------------- trends

interface TrendRow { name: string; first: string; last_day: string; counts: number[]; items: number; total: number; last: number; prev: number; status: "new" | "rising" | "steady" | "fading" }
const STATUS: Record<TrendRow["status"], string> = { new: "🆕 New", rising: "📈 Rising", steady: "Steady", fading: "📉 Fading" };

function TrendsPage({ onNav }: { onNav: (n: RadarNav) => void }) {
  const [weeks, setWeeks] = useState(8);
  const [data, setData] = useState<{ until: string; weeks: string[]; topics: TrendRow[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [status, setStatus] = useState<string>("");
  const [q, setQ] = useState("");
  useEffect(() => { get<typeof data>(`/radar/trends?weeks=${weeks}`).then(setData).catch((e) => setErr((e as ApiError).message)); }, [weeks]);
  if (!data) return <div className="muted pad">{err ?? "Loading…"}</div>;
  const rows = data.topics.filter((t) => (!status || t.status === status) && t.name.toLowerCase().includes(q.trim().toLowerCase()));
  const max = Math.max(1, ...data.topics.flatMap((t) => t.counts));
  const n = (s: string) => data.topics.filter((t) => t.status === s).length;
  return (
    <div className="insights-main" data-testid="radar-trends">
      <div className="insights-report">
        <div className="row">
          <b>Topics</b><span className="muted small">from the daily digests: on how many days of each week a topic came up (until {data.until})</span>
          <span className="spacer" />
          <span className="mode-switch">
            {["", "new", "rising", "fading", "steady"].map((s) => (
              <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)} data-testid="radar-trend-status" data-status={s}>
                {s ? `${STATUS[s as TrendRow["status"]]} (${n(s)})` : `All (${data.topics.length})`}</button>
            ))}
          </span>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="filter topics" />
          <select value={weeks} onChange={(e) => setWeeks(Number(e.target.value))}>
            {[4, 8, 12, 26].map((w) => <option key={w} value={w}>{w} weeks</option>)}
          </select>
        </div>
        {data.topics.length === 0 && <div className="muted">No topics yet: they come from the daily digests (a few days of digests show a trend).</div>}
        {rows.length > 0 && (
          <table className="radar-trends">
            <thead><tr><th>Topic</th><th>Trend</th><th title={`Days per week, from the week of ${data.weeks[0]}`}>Weeks</th><th>This week</th><th>Week before</th><th>First seen</th><th>Last seen</th></tr></thead>
            <tbody>
              {rows.map((t) => (
                <tr key={t.name} data-testid="radar-trend" data-status={t.status}>
                  <td><b>{t.name}</b></td>
                  <td><span className={`chip radar-status ${t.status}`}>{STATUS[t.status]}</span></td>
                  <td><span className="radar-spark" title={t.counts.map((c, i) => `${data.weeks[i]}: ${c} day(s)`).join("\n")}>
                    {t.counts.map((c, i) => <span key={i} style={{ height: `${Math.max(2, (c / max) * 18)}px` }} className={c ? "" : "zero"} />)}</span></td>
                  <td>{t.last}</td><td>{t.prev}</td>
                  <td><button className="link-btn small" onClick={() => onNav({ tab: "digest", day: t.first })}>{t.first}</button></td>
                  <td><button className="link-btn small" onClick={() => onNav({ tab: "items", day: t.last_day, topic: t.name })}>{t.last_day}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------- settings

const listText = (v?: string[]) => (v ?? []).join(", ");
const textList = (v: string) => v.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);

function RadarSettings({ ov }: { ov: Overview }) {
  const [s, setS] = useState<Settings | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [gen, setGen] = useState(0);
  useEffect(() => { get<Settings>("/radar/settings").then(setS).catch((e) => setErr((e as ApiError).message)); }, []);
  const save = async (patch: Partial<Settings>) => {
    setErr(null);
    try {
      setS(await put<Settings>("/radar/settings", patch));
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
      radarChanged();
    } catch (e) {
      setErr((e as ApiError).message);
      get<Settings>("/radar/settings").then(setS).catch(() => undefined);
      setGen((g) => g + 1); // the inputs show what is saved again
    }
  };
  if (!s) return <div className="muted pad">{err ?? "Loading…"}</div>;
  const setSource = (id: string, patch: Partial<Source>) => {
    const sources = s.sources.map((x) => (x.id === id ? { ...x, ...patch } : x));
    setS({ ...s, sources }); // (shown at once; what the server saved comes back)
    void save({ sources });
  };
  return (
    <div className="insights-main" data-testid="radar-settings">
      <div className="insights-report insights-settings radar-settings" key={gen}>
        <div className="row nowrap"><b>AI Radar settings</b>{saved && <span className="muted small">Saved</span>}<span className="spacer" />{err && <span className="error-text small" role="alert">{err}</span>}</div>
        <div className="small strong">Your interests <span className="muted">(the digests are written for them; your stars and "not interested" marks count too)</span></div>
        <textarea rows={4} defaultValue={s.interests} onBlur={(e) => { if (e.target.value !== s.interests) void save({ interests: e.target.value }); }} data-testid="radar-interests" />
        <div className="small strong">Schedule</div>
        <div className="row small">
          <label><input type="checkbox" checked={s.schedule.enabled} onChange={(e) => void save({ schedule: { ...s.schedule, enabled: e.target.checked } })} data-testid="radar-schedule-on" /> Every day at</label>
          <input type="time" defaultValue={s.schedule.time} onBlur={(e) => { if (e.target.value && e.target.value !== s.schedule.time) void save({ schedule: { ...s.schedule, time: e.target.value } }); }} data-testid="radar-schedule-time" />
          <span>UTC+</span><input type="number" className="insights-num" defaultValue={s.timezone_offset} min={-12} max={14} onBlur={(e) => { if (Number(e.target.value) !== s.timezone_offset) void save({ timezone_offset: Number(e.target.value) }); }} />
          <span className="muted">fetch every source and write the day's digest of what is new</span>
        </div>
        <div className="row small" data-testid="radar-schedule-reports">
          <span>Then, once a period has ended, its report:</span>
          {(["week", "month", "quarter", "year"] as const).map((k) => (
            <label key={k}><input type="checkbox" checked={s.schedule.reports[k]} onChange={(e) => {
                const schedule = { ...s.schedule, reports: { ...s.schedule.reports, [k]: e.target.checked } };
                setS({ ...s, schedule }); // (shown at once; what the server saved comes back)
                void save({ schedule });
              }}
              data-testid={`radar-schedule-${k}`} /> {k === "week" ? "weekly" : k === "month" ? "monthly" : k === "quarter" ? "quarterly" : "yearly"}</label>
          ))}
        </div>
        {ov.schedule.held && <div className="muted small">{ov.schedule.held}</div>}
        <div className="small strong">Who writes the digests</div>
        <div className="row nowrap small">
          <select value={s.llm.mode} onChange={(e) => void save({ llm: { ...s.llm, mode: e.target.value as LlmCfg["mode"] } })} data-testid="radar-llm-mode">
            <option value="api">model endpoint ({s.endpoint.model}{s.endpoint.has_key ? "" : " — no API key: Repo Insights ⚙"})</option>
            <option value="agent">the app's agent</option>
          </select>
          {s.llm.mode === "agent" && <TaskAgentPicker value={s.llm} onChange={(v) => void save({ llm: v })} />}
          <span className="muted">(the endpoint and its key are Repo Insights'; on the agent, what is not set here comes from your agent preferences
            for Analysis, or Background tasks for the scheduled runs; a day's items can be long: a model with a large context helps)</span>
        </div>
        <div className="small strong">Data folder</div>
        <input className="mono" defaultValue={s.data_dir} onBlur={(e) => { if (e.target.value.trim() && e.target.value !== s.data_dir) void save({ data_dir: e.target.value.trim() }); }} data-testid="radar-data-dir" />
        <div className="small strong">Sources <span className="muted">({s.sources.filter((x) => x.enabled).length} of {s.sources.length} on)</span></div>
        <table className="radar-sources" data-testid="radar-sources">
          <thead><tr><th>On</th><th>Source</th><th>What</th><th>Last fetch</th><th /></tr></thead>
          <tbody>
            {s.sources.map((x) => <SourceRow key={x.id} src={x} state={ov.sources[x.id]} onChange={(p) => setSource(x.id, p)}
              onDelete={() => void save({ sources: s.sources.filter((y) => y.id !== x.id) })} />)}
          </tbody>
        </table>
        <AddSource ids={s.sources.map((x) => x.id)} onAdd={(src) => save({ sources: [...s.sources, src] })} />
      </div>
    </div>
  );
}

function SourceRow({ src, state, onChange, onDelete }: { src: Source; state?: SourceState; onChange: (p: Partial<Source>) => void; onDelete: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const num = (key: "min_stars" | "min_points" | "limit", label: string) => (
    <label className="small">{label} <input type="number" className="insights-num" defaultValue={src[key]} onBlur={(e) => { if (Number(e.target.value) !== src[key]) onChange({ [key]: Number(e.target.value) }); }} /></label>
  );
  const list = (key: "categories" | "repos" | "topics", label: string) => (
    <label className="small radar-src-list">{label} <input className="mono" defaultValue={listText(src[key])} onBlur={(e) => { if (e.target.value !== listText(src[key])) onChange({ [key]: textList(e.target.value) }); }} /></label>
  );
  return (
    <tr data-testid="radar-source" data-id={src.id} className={src.enabled ? "" : "off"}>
      <td><input type="checkbox" checked={src.enabled} onChange={(e) => onChange({ enabled: e.target.checked })} aria-label={`${src.name} on`} data-testid="radar-source-on" /></td>
      <td><b>{src.name}</b><div className="muted small">{src.type} · {KIND_LABEL[src.kind] ?? src.kind}</div></td>
      <td className="radar-src-what">
        {src.type === "arxiv" && list("categories", "categories")}
        {src.type === "gh_releases" && list("repos", "repositories")}
        {src.type === "gh_new" && <>{list("topics", "topics")} {num("min_stars", "min. stars")}</>}
        {src.type === "hn" && num("min_points", "min. points")}
        {src.type.startsWith("hf_") && src.type !== "hf_papers" && num("limit", "top")}
        {(src.type === "rss" || src.type === "page") && <a className="small mono" href={src.url} target="_blank" rel="noreferrer">{src.url}</a>}
        {src.type === "page" && <span className="muted small"> · links under {src.pattern}</span>}
      </td>
      <td className="small">
        {state?.error ? <span className="error-text" title={state.error}>✗ {state.error.slice(0, 80)}</span>
          : state?.ok_at ? <span className="muted">✓ {utc8(state.ok_at, false).slice(5)} · {state.new ?? 0} new of {state.total ?? 0}</span>
          : <span className="muted">never</span>}
        {err && <div className="error-text">{err}</div>}
      </td>
      <td className="nowrap">
        <button className="icon-btn small" onClick={() => runRadar({ fetch: true, sources: [src.id] }).catch((e) => setErr((e as ApiError).message))} title="Fetch this source now" data-testid="radar-source-fetch">⟳</button>
        {!src.builtin && <button className="icon-btn small" onClick={async () => { if (await confirmAction({ title: `Remove ${src.name}?`, message: "What it fetched stays.", confirmLabel: "Remove" })) onDelete(); }} title="Remove" data-testid="radar-source-delete">🗑</button>}
      </td>
    </tr>
  );
}

function AddSource({ ids, onAdd }: { ids: string[]; onAdd: (s: Source) => Promise<void> }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [type, setType] = useState<"rss" | "page">("rss");
  const [kind, setKind] = useState("blog");
  const [pattern, setPattern] = useState("");
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "source";
  let id = slug;
  for (let k = 2; ids.includes(id); k++) id = `${slug}-${k}`;
  const add = async () => {
    await onAdd({ id, name: name.trim(), url: url.trim(), type, kind, enabled: true, ...(type === "page" ? { pattern: pattern.trim() || new URL(url.trim()).pathname } : {}) });
    setName(""); setUrl(""); setPattern("");
  };
  return (
    <form className="row radar-add" onSubmit={(e) => { e.preventDefault(); if (name.trim() && url.trim()) void add(); }} data-testid="radar-add-source">
      <span className="small strong">Add</span>
      <select value={type} onChange={(e) => setType(e.target.value as "rss" | "page")} title="A feed (RSS / Atom), or a page whose links to posts are watched (for sites without a feed)">
        <option value="rss">RSS / Atom feed</option><option value="page">Page of links</option>
      </select>
      <input value={name} onChange={(e) => setName(e.target.value)} placeholder="name" data-testid="radar-add-name" />
      <input className="mono radar-add-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder={type === "rss" ? "https://…/feed.xml" : "https://…/blog"} data-testid="radar-add-url" />
      {type === "page" && <input className="mono" value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="posts under, e.g. /blog/" title="The posts' addresses start with this path" />}
      <select value={kind} onChange={(e) => setKind(e.target.value)}>
        {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
      </select>
      <button className="btn small" disabled={!name.trim() || !/^https?:\/\/\S+$/.test(url.trim())} data-testid="radar-add-submit">Add source</button>
    </form>
  );
}

// ---------------------------------------------------------------------- dates

function addDays(day: string, n: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

