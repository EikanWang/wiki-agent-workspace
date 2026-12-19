import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentSession, ApiError, del, get, post, put } from "../api";
import { MaterialAgentPicker, Started, useInsightsDiscussion } from "./InsightsDiscussions";
import type { AgentConfig } from "./AgentPreferences";
import { Columns, useColumns } from "./Columns";
import { confirmAction } from "./Confirm";
import { utc8 } from "../time";

/** AI Radar · People: the people the owner follows privately (only the server's owner signed in with GitHub sees it). */

type ProfileKind = "github" | "x" | "facebook" | "linkedin" | "bluesky" | "mastodon" | "youtube" | "blog" | "other";
interface ProfileState { at?: string; ok_at?: string; error?: string | null; new?: number; total?: number }
export interface Profile {
  id?: string; kind: ProfileKind; handle?: string | null; url?: string | null; feed?: string | null; page?: string | null; pattern?: string; state?: ProfileState;
  /** where "Find profiles" found it (not saved) */
  found?: string[];
}
interface Discovered { login: string; name: string; bio: string; company: string; location: string; url: string; profiles: Profile[]; notes: string[] }
export interface Person {
  id: string; name: string; note: string; enabled: boolean; include_in_digest: boolean; profiles: Profile[];
  items?: number; unread?: number; starred?: number; latest?: string | null;
}
interface PeopleOverview { people: Person[]; running: boolean; fetching: string | null; unread: number }
interface PersonItem {
  id: string; title: string; url: string; summary?: string; published?: string | null; fetched?: string; score?: number | null; tags?: string[];
  extra?: { network?: ProfileKind; what?: string; profile?: string }; star?: boolean; read?: boolean;
}

const KINDS: [ProfileKind, string, string][] = [
  ["github", "GitHub", "🐙"], ["x", "X / Twitter", "𝕏"], ["facebook", "Facebook", "📘"], ["linkedin", "LinkedIn", "💼"], ["bluesky", "Bluesky", "🦋"],
  ["mastodon", "Mastodon", "🐘"], ["youtube", "YouTube", "▶️"], ["blog", "Blog / site", "📝"], ["other", "Other", "🔗"]];
const KIND_LABEL = Object.fromEntries(KINDS.map(([k, l]) => [k, l])) as Record<ProfileKind, string>;
const KIND_ICON = Object.fromEntries(KINDS.map(([k, , i]) => [k, i])) as Record<ProfileKind, string>;
/** a suggested feed for a handle (editable): bridges for the sites without feeds, the sites' own feeds where they have them */
const FEED_FOR: Partial<Record<ProfileKind, (h: string) => string>> = {
  x: (h) => `https://rsshub.app/twitter/user/${h}`,
  facebook: (h) => `https://rsshub.app/facebook/page/${h}`,
  bluesky: (h) => `https://bsky.app/profile/${h}/rss`,
  mastodon: (h) => { const [u, inst] = h.replace(/^@/, "").split("@"); return inst ? `https://${inst}/@${u}.rss` : ""; },
  youtube: (h) => (/^UC[\w-]{10,}$/.test(h) ? `https://www.youtube.com/feeds/videos.xml?channel_id=${h}` : ""),
};
const HINT: Partial<Record<ProfileKind, string>> = {
  github: "Their public activity through the app's GitHub login: new repositories, releases, pull requests and issues they open, repositories they star.",
  x: "X has no public feed: give a bridge's feed — RSSHub (https://rsshub.app/twitter/user/<handle>, or your own RSSHub), or a nitter instance (https://<nitter>/<handle>/rss).",
  facebook: "Facebook has no public feed: give a bridge's feed (e.g. your RSSHub's /facebook/page/<page>) or a public page to watch for new links.",
  linkedin: "LinkedIn has no public feed: give a feed from a bridge you trust (e.g. a self-hosted RSSHub) or a public page; else keep it as a link.",
  bluesky: "Bluesky profiles have a feed: https://bsky.app/profile/<handle>/rss.",
  mastodon: "Mastodon profiles have a feed: https://<instance>/@<user>.rss (handle as user@instance).",
  youtube: "A channel's feed: https://www.youtube.com/feeds/videos.xml?channel_id=<UC… id>.",
  blog: "A blog's RSS / Atom feed, or its list of posts (a page whose new links are watched).",
};

export const peopleChanged = () => window.dispatchEvent(new Event("waw-radar-people-changed"));

export function usePeople(owner: boolean) {
  const [ov, setOv] = useState<PeopleOverview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try { setOv(await get<PeopleOverview>("/radar/people")); setErr(null); } catch (e) { setErr((e as ApiError).message); }
  }, []);
  useEffect(() => {
    if (!owner) { setOv(null); return; }
    void load();
    const on = () => void load();
    window.addEventListener("waw-radar-people-changed", on);
    window.addEventListener("waw-radar-changed", on);
    return () => { window.removeEventListener("waw-radar-people-changed", on); window.removeEventListener("waw-radar-changed", on); };
  }, [owner, load]);
  useEffect(() => {
    if (!ov?.running) return;
    const t = setInterval(() => void load(), 1500);
    return () => clearInterval(t);
  }, [ov?.running, load]);
  // a fetch just ended: the timeline loads again too
  const [was, setWas] = useState(false);
  useEffect(() => {
    if (was && !ov?.running) peopleChanged();
    setWas(!!ov?.running);
  }, [ov?.running]); // eslint-disable-line react-hooks/exhaustive-deps
  return { ov, err, load };
}

const PRIVATE_NOTE = "Private: only you (signed in with GitHub as the server's owner) see the people you follow and what they post. "
  + "They are not in AI Radar's items, digests, reports or chats, never sent to the digest model unless you include a person, and left out of the backup export.";

export function PeoplePage({ person, onPerson, sessions }: { person: string | null; onPerson: (id: string | null) => void; sessions: AgentSession[] }) {
  const { ov, err } = usePeople(true);
  const [editing, setEditing] = useState<Person | "new" | null>(null);
  const [fetchErr, setFetchErr] = useState<string | null>(null);
  const cols = useColumns();
  const open = ov?.people.find((p) => p.id === person) ?? ov?.people[0] ?? null;
  const [discKey, setDiscKey] = useState<string | null>(null);
  const discItem = discKey?.startsWith("person-item:") ? discKey.slice("person-item:".length) : null;
  const [pendingAsk, setPendingAsk] = useState<{ key: string; days?: number; agent: AgentConfig } | null>(null);
  const disc = useInsightsDiscussion("@radar", discKey, sessions, (body) => post<Started>("/radar/discuss", body),
    { label: "timeline", onFold: () => cols.setMainFolded(true) }, "/radar/discussion");
  // the agent of the next discussion about one material (the person's summary, or one post): used once, and dropped
  // when turning to another person or post
  const [choice, setChoice] = useState<{ key: string; config: AgentConfig } | null>(null);
  const [rev, setRev] = useState(0);
  // another person: none of the previous one's discussion, pending ask or agent choice (reset while rendering, so that
  // nothing of theirs is looked up, asked or sent for the new one)
  const [shownPerson, setShownPerson] = useState(open?.id ?? null);
  if (shownPerson !== (open?.id ?? null)) {
    setShownPerson(open?.id ?? null);
    setDiscKey(null);
    setPendingAsk(null);
    setChoice(null);
  }
  const [seen, setSeen] = useState(discKey);
  if (seen !== discKey) {
    setSeen(discKey);
    if (choice && choice.key !== discKey) setChoice(null);
  }
  const choiceFor = (k: string) => (choice?.key === k ? choice.config : {});
  const agentFor = (k: string) => <MaterialAgentPicker lookup="/radar/discussion" materialKey={k} rev={rev} value={choiceFor(k)} onChange={(c) => setChoice({ key: k, config: c })} singleOnly />;
  useEffect(() => {
    if (pendingAsk && discKey === pendingAsk.key) {
      const p = pendingAsk;
      setPendingAsk(null);
      disc.ask({ ...(p.days ? { days: p.days } : {}), agent_config: p.agent })
        .then(() => { setChoice((c) => (c?.key === p.key ? null : c)); setRev((n) => n + 1); })
        .catch((e) => setFetchErr((e as ApiError).message));
    }
  }, [pendingAsk, discKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const askAbout = (key: string, days?: number) => { setDiscKey(key); setPendingAsk({ key, days, agent: choiceFor(key) }); };
  const fetchNow = async (id?: string) => {
    setFetchErr(null);
    try { await post("/radar/people/fetch", id ? { id } : {}); peopleChanged(); } catch (e) { setFetchErr((e as ApiError).message); }
  };
  if (!ov) return <div className="muted pad">{err ?? "Loading…"}</div>;
  return (
    <Columns cols={cols} mainLabel="timeline" panel={disc.panel} panelShown={disc.shown} list={<>
      <div className="banner small radar-private" title={PRIVATE_NOTE} data-testid="radar-people-private">🔒 Private: only you see the people you follow. Never sent to the digest model unless you include a person; not in the backup.</div>
      <div className="row nowrap">
        <button className="btn small primary" onClick={() => setEditing("new")} data-testid="radar-person-add">+ Person</button>
        <button className="btn small" disabled={ov.running || !ov.people.length} onClick={() => void fetchNow()} title="Fetch every person's profiles now (Fetch & digest and the schedule fetch them too)"
          data-testid="radar-people-fetch">{ov.running ? "Fetching…" : "Fetch all"}</button>
      </div>
      {fetchErr && <div className="error-text small">{fetchErr}</div>}
      <div className="insights-items" data-testid="radar-people-list">
        {ov.people.length === 0 && <div className="muted small pad">Nobody yet. Add someone to follow their GitHub activity and the feeds of their X, Facebook, LinkedIn … profiles.</div>}
        {ov.people.map((p) => (
          <button key={p.id} className={`list-item ${open?.id === p.id && editing !== "new" ? "selected" : ""}`} onClick={() => { setEditing(null); onPerson(p.id); }}
            data-testid="radar-person" data-id={p.id}>
            <span className="insights-item-main"><b>{p.name}{p.enabled ? "" : " (off)"}</b>
              <span className="muted small">{p.profiles.map((x) => KIND_ICON[x.kind]).join(" ")} · {p.items ?? 0} items{p.include_in_digest ? " · in digests" : ""}</span></span>
            {(p.unread ?? 0) > 0 && <span className="chip" data-testid="radar-person-unread">{p.unread}</span>}
          </button>
        ))}
      </div>
    </>} main={
      <div className="insights-main">
        {editing ? <PersonEditor key={editing === "new" ? "new" : editing.id} person={editing === "new" ? null : editing}
            onDone={(p) => { setEditing(null); if (p) onPerson(p.id); peopleChanged(); }} />
          : open ? <Timeline key={open.id} person={open} fetching={ov.running && (ov.fetching === null || ov.fetching === open.id)} selected={discItem}
              onFetch={() => void fetchNow(open.id)} onEdit={() => setEditing(open)} onSelect={(id) => setDiscKey(`person-item:${id}`)}
              onExplain={(id) => askAbout(`person-item:${id}`)} onSummary={(days) => askAbout(`person-summary:${open.id}`, days)} agentFor={agentFor}
              summaryOpen={discKey === `person-summary:${open.id}`} onRemoved={() => onPerson(null)} />
          : <div className="insights-report muted" data-testid="radar-people-empty">Add a person: their GitHub login, and for X / Twitter, Facebook, LinkedIn and other sites a feed (RSS / Atom, e.g. from an RSSHub or nitter bridge) or a public page to watch for new posts. Without one, LinkedIn's public posts, X's public timeline and a site's new links are read from the profile's page.</div>}
      </div>} />
  );
}

/** how a profile without a feed or a page is read from its public page (the server's `crawl_mode`); null: a link only */
function crawlMode(p: Profile): string | null {
  if (p.kind === "github" || p.feed || p.page) return null;
  if (p.kind === "linkedin" && (p.handle || /linkedin\.com\/in\/[^/?#]+/i.test(p.url ?? ""))) return "its public LinkedIn posts and articles";
  if (p.kind === "x" && p.handle) return "X's public timeline (X often refuses it)";
  if (p.kind === "blog" && p.url) return "new links on the site";
  return null;
}

function stateLine(s?: ProfileState) {
  if (!s || (!s.at && !s.ok_at)) return <span className="muted">not fetched yet</span>;
  return (<>
    {s.ok_at && <span className="muted">✓ {utc8(s.ok_at, false).slice(5)} · {s.new ?? 0} new of {s.total ?? 0}</span>}
    {s.error && <span className="error-text" title={s.error}> ✗ {s.error.slice(0, 100)}</span>}
  </>);
}

function Timeline({ person, fetching, selected, onFetch, onEdit, onSelect, onExplain, onSummary, summaryOpen, onRemoved, agentFor }: {
  person: Person; fetching: boolean; selected: string | null; onFetch: () => void; onEdit: () => void; onSelect: (id: string) => void;
  onExplain: (id: string) => void; onSummary: (days: number) => void; summaryOpen: boolean; onRemoved: () => void;
  /** the agent of the next discussion about a material here (`person-summary:<id>`, `person-item:<id>`) */
  agentFor?: (key: string) => React.ReactNode;
}) {
  const [days, setDays] = useState(7);
  const [its, setIts] = useState<PersonItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState<"all" | "unread" | "starred">("all");
  const [network, setNetwork] = useState("");
  const [more, setMore] = useState(100);
  const load = useCallback(() => get<{ items: PersonItem[] }>(`/radar/people/${person.id}/items`).then((r) => { setIts(r.items); setErr(null); })
    .catch((e) => setErr((e as ApiError).message)), [person.id]);
  useEffect(() => {
    void load();
    const on = () => void load();
    window.addEventListener("waw-radar-people-changed", on);
    return () => window.removeEventListener("waw-radar-people-changed", on);
  }, [load]);
  const shown = useMemo(() => (its ?? []).filter((x) => (filter === "all" || (filter === "unread" ? !x.read : x.star)) && (!network || x.extra?.network === network)), [its, filter, network]);
  const change = async (ids: string[], ch: { star?: boolean; read?: boolean }) => {
    setIts((cur) => cur && cur.map((x) => (ids.includes(x.id) ? { ...x, ...ch } : x)));
    try { await put(`/radar/people/${person.id}/marks`, { ids, ...ch }); peopleChanged(); } catch (e) { setErr((e as ApiError).message); void load(); }
  };
  const remove = async () => {
    if (!(await confirmAction({ title: `Stop following ${person.name}?`, message: "Their profiles, the items fetched and your marks are deleted.", confirmLabel: "Remove" }))) return;
    try { await del(`/radar/people/${person.id}`); peopleChanged(); onRemoved(); } catch (e) { setErr((e as ApiError).message); }
  };
  const networks = [...new Set((its ?? []).map((x) => x.extra?.network).filter(Boolean))] as ProfileKind[];
  return (
    <div className="insights-report" data-testid="radar-person-view" data-id={person.id}>
      <div className="row nowrap">
        <b>{person.name}</b>
        {person.include_in_digest && <span className="chip" title="Their new items go to the digest model and appear in the daily digests (every login sees those)">in digests</span>}
        {!person.enabled && <span className="chip">off</span>}
        <span className="spacer" />
        <span className="row nowrap radar-person-summary">
          <button className={`btn small ${summaryOpen ? "active" : ""}`} disabled={!its?.length}
            title="The agent summarizes what they did and posted across their profiles, and searches the web for their recent X and Facebook posts (marked &quot;found by search&quot;). A private discussion in the panel on the right."
            onClick={() => onSummary(days)} data-testid="radar-person-summary">✨ Summary</button>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} title="The days summarized" data-testid="radar-person-summary-days">
            {[7, 30, 90].map((d) => <option key={d} value={d}>last {d} days</option>)}
          </select>
          {agentFor?.(`person-summary:${person.id}`)}
        </span>
        <button className="btn small" disabled={fetching} onClick={onFetch} data-testid="radar-person-fetch">{fetching ? "Fetching…" : "⟳ Fetch now"}</button>
        <button className="btn small" onClick={onEdit} data-testid="radar-person-edit">Edit</button>
        <button className="btn small" onClick={() => void remove()} data-testid="radar-person-remove">Remove</button>
      </div>
      {person.note && <div className="muted small">{person.note}</div>}
      <table className="radar-sources" data-testid="radar-person-profiles">
        <tbody>
          {person.profiles.map((x) => (
            <tr key={x.id} data-testid="radar-person-profile" data-kind={x.kind}>
              <td className="nowrap">{KIND_ICON[x.kind]} {KIND_LABEL[x.kind]}</td>
              <td className="small mono">{x.url ? <a href={x.url} target="_blank" rel="noreferrer">{x.handle ? `@${x.handle}` : x.url}</a> : x.handle ? `@${x.handle}` : ""}
                {x.feed && <div className="muted">feed: {x.feed}</div>}{x.page && <div className="muted">page: {x.page} (links under {x.pattern})</div>}</td>
              <td className="small" data-testid="radar-person-profile-state">{x.kind !== "github" && !x.feed && !x.page && !crawlMode(x)
                ? <span className="muted">a link only (its site shows nothing without logging in: give a feed or a page)</span>
                : <>{crawlMode(x) && <span className="muted" data-testid="radar-person-profile-crawl">read from its page: {crawlMode(x)} · </span>}{stateLine(x.state)}</>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row nowrap small">
        <span className="mode-switch">
          {(["all", "unread", "starred"] as const).map((f) => <button key={f} className={filter === f ? "active" : ""} onClick={() => setFilter(f)} data-testid="radar-person-filter" data-filter={f}>{f[0].toUpperCase() + f.slice(1)}</button>)}
        </span>
        {networks.length > 1 && (
          <select value={network} onChange={(e) => setNetwork(e.target.value)}>
            <option value="">Everywhere</option>
            {networks.map((n) => <option key={n} value={n}>{KIND_LABEL[n]}</option>)}
          </select>
        )}
        <span className="spacer" />
        <button className="btn small" disabled={!shown.some((x) => !x.read)} onClick={() => void change(shown.filter((x) => !x.read).map((x) => x.id), { read: true })} data-testid="radar-person-all-read">Mark shown read</button>
      </div>
      {err && <div className="error-text small">{err}</div>}
      {its && its.length === 0 && <div className="muted">Nothing yet{fetching ? " (fetching…)" : ": Fetch now"}. A page's first fetch only notes what is there; its new links show from the next one.</div>}
      <div className="radar-list" data-testid="radar-person-items">
        {shown.slice(0, more).map((x) => (
          <div key={x.id} className={`radar-item ${x.read ? "read" : ""} ${selected === x.id ? "selected" : ""}`} data-testid="radar-person-item" data-id={x.id}
            onClick={(e) => { if (!(e.target as HTMLElement).closest("a, button")) onSelect(x.id); }}>
            <button className={`icon-btn small radar-star ${x.star ? "on" : ""}`} onClick={() => void change([x.id], { star: !x.star })} aria-pressed={!!x.star} data-testid="radar-star">{x.star ? "★" : "☆"}</button>
            <div className="radar-item-main">
              <div className="radar-item-title">
                <a href={x.url} target="_blank" rel="noreferrer" onClick={() => { if (!x.read) void change([x.id], { read: true }); }} data-testid="radar-person-item-link">{x.title}</a>
              </div>
              <div className="muted small radar-item-meta">
                {x.extra?.network && <span className="chip">{KIND_ICON[x.extra.network]} {KIND_LABEL[x.extra.network]}</span>}
                {(x.published || x.fetched) && <span>{(x.published ?? x.fetched ?? "").slice(0, 10)}</span>}
                {x.score != null && <span>· ★ {x.score}</span>}
                {(x.tags ?? []).slice(1, 4).map((t) => <span key={t} className="radar-tag">{t}</span>)}
              </div>
              {x.summary && <div className="small radar-item-summary">{x.summary}</div>}
            </div>
            <div className="radar-item-actions">
              <button className="btn small" onClick={() => onExplain(x.id)} title="Ask the agent about it: a private discussion in the panel on the right" data-testid="radar-person-explain">💬 Explain</button>
              {selected === x.id && agentFor?.(`person-item:${x.id}`)}
              <button className="icon-btn small" onClick={() => void change([x.id], { read: !x.read })} aria-pressed={!!x.read} title={x.read ? "Mark unread" : "Mark read"} data-testid="radar-read">{x.read ? "●" : "○"}</button>
            </div>
          </div>
        ))}
      </div>
      {shown.length > more && <button className="btn small" onClick={() => setMore((n) => n + 200)}>Show more ({shown.length - more})</button>}
    </div>
  );
}

function PersonEditor({ person, onDone }: { person: Person | null; onDone: (p: Person | null) => void }) {
  const [name, setName] = useState(person?.name ?? "");
  const [note, setNote] = useState(person?.note ?? "");
  const [enabled, setEnabled] = useState(person?.enabled ?? true);
  const [digest, setDigest] = useState(person?.include_in_digest ?? false);
  const [profiles, setProfiles] = useState<Profile[]>(person?.profiles.map(({ state: _s, ...x }) => x) ?? [{ kind: "github", handle: "" }]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (i: number, patch: Partial<Profile>) => setProfiles((ps) => ps.map((p, k) => (k === i ? { ...p, ...patch } : p)));
  const [finding, setFinding] = useState(false);
  const [found, setFound] = useState<string | null>(null);
  const [start, setStart] = useState("");
  const bare = (u?: string | null) => (u ?? "").toLowerCase().replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");
  const same = (a: Profile, b: Profile) => a.kind === b.kind && (a.handle && b.handle ? a.handle.replace(/^@/, "").toLowerCase() === b.handle.replace(/^@/, "").toLowerCase()
    : !!a.url && bare(a.url) === bare(b.url));
  /** fills the person from one of their accounts: a GitHub login, or the address of their site or a profile */
  const find = async (login: string) => {
    setFinding(true);
    setErr(null);
    setFound(null);
    try {
      const d = await post<Discovered>("/radar/people/discover", { login });
      if (!name.trim()) setName(d.name);
      if (!note.trim()) setNote([d.bio, d.company, d.location].filter(Boolean).join(" · ").slice(0, 1000));
      const gh = d.profiles.find((p) => p.kind === "github");
      // the GitHub row it started from (or an empty one) becomes their GitHub profile
      const typed = (q: Profile) => q.kind === "github" && !!gh && [login, ""].includes(String(q.handle ?? "").trim());
      const fresh = d.profiles.filter((p) => !profiles.some((q) => same(p, q) || (p.kind === "github" && typed(q))));
      const at = profiles.findIndex(typed);
      setProfiles([...profiles.map((q, k) => (k === at ? { ...q, handle: d.login, found: gh?.found } : q)), ...fresh]
        .filter((q) => q.kind !== "github" || String(q.handle ?? "").trim() || !gh).slice(0, 20));
      const feeds = fresh.filter((p) => p.feed).length;
      const who = d.login || d.name || "they";
      setFound((fresh.length ? `Found ${fresh.length} more profile${fresh.length > 1 ? "s" : ""} that ${who} published (${feeds} with a feed, fetched from the next Fetch). Check them, then ${person ? "Save" : "Follow"}.`
        : `Nothing more: ${who} published no other profile on GitHub or their site.`)
        + (d.notes.length ? ` ${d.notes.join("; ")}` : ""));
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setFinding(false);
    }
  };
  const save = async () => {
    setBusy(true);
    setErr(null);
    const body = { name, note, enabled, include_in_digest: digest, profiles: profiles.filter((p) => p.handle || p.url || p.feed || p.page)
      .map(({ found: _f, ...p }) => { const { monitor: _m, ...rest } = p as Profile & { monitor?: string }; return rest; }) };
    try {
      onDone(person ? await put<Person>(`/radar/people/${person.id}`, body) : await post<Person>("/radar/people", body));
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="insights-report insights-settings radar-person-editor" data-testid="radar-person-editor" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <b>{person ? `Edit ${person.name}` : "Follow a person"}</b>
      <div className="muted small">🔒 {PRIVATE_NOTE}</div>
      <div className="row nowrap">
        <input value={start} onChange={(e) => setStart(e.target.value)} placeholder="Set up from one account: GitHub login, or their site's or a profile's address (ezyang, ezyang.com)"
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (start.trim()) void find(start.trim()); } }} data-testid="radar-person-start" />
        <button type="button" className="btn small" disabled={finding || !start.trim()} onClick={() => void find(start.trim())}
          title="Find the name, the bio and every profile they published themselves: their GitHub profile's website, X account and social accounts, and what their own sites link (rel=&quot;me&quot;, profiles with their handle, their blog), each with its feed. Nothing is guessed from the name."
          data-testid="radar-person-start-find">{finding ? "Finding…" : "🔍 Find all their profiles"}</button>
      </div>
      <div className="row"><input value={name} onChange={(e) => setName(e.target.value)} placeholder="name" data-testid="radar-person-name" /></div>
      <div className="row"><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="note (optional): who they are, why you follow them" data-testid="radar-person-note" /></div>
      <div className="small strong">Profiles</div>
      {profiles.map((p, i) => {
        const suggest = FEED_FOR[p.kind]?.(String(p.handle ?? "").replace(/^@/, "").trim()) ?? "";
        return (
          <div key={i} className="radar-person-profile-edit" data-testid="radar-person-profile-edit">
            <div className="row nowrap">
              <select value={p.kind} onChange={(e) => set(i, { kind: e.target.value as ProfileKind })} data-testid="radar-profile-kind">
                {KINDS.map(([k, l, ic]) => <option key={k} value={k}>{ic} {l}</option>)}
              </select>
              <input value={p.handle ?? ""} onChange={(e) => set(i, { handle: e.target.value })} placeholder={p.kind === "github" ? "GitHub login or profile address (ezyang, https://github.com/ezyang)" : p.kind === "mastodon" ? "user@instance" : p.kind === "youtube" ? "channel id (UC…)" : "handle (optional)"}
                data-testid="radar-profile-handle" />
              {p.kind === "github" && <button type="button" className="btn small" disabled={finding || !String(p.handle ?? "").trim()} onClick={() => void find(String(p.handle).trim())}
                title="Read their GitHub profile and add the other profiles they published: its website, X account and social accounts, and what their own sites link (rel=&quot;me&quot;, profiles with their handle, their blog). Nothing is guessed from the name."
                data-testid="radar-profile-discover">{finding ? "Finding…" : "🔍 Find profiles"}</button>}
              <button type="button" className="icon-btn small" onClick={() => setProfiles((ps) => ps.filter((_, k) => k !== i))} title="Remove this profile" data-testid="radar-profile-remove">🗑</button>
            </div>
            {p.found && <div className="muted small" data-testid="radar-profile-found">found in: {p.found.join(", ")}{p.kind !== "github" && !p.feed && !p.page ? (crawlMode(p) ? ` · read from its page: ${crawlMode(p)}` : " · a link only until you give a feed or a page") : ""}</div>}
            {p.kind !== "github" && (<>
              <div className="row nowrap">
                <input className="mono" value={p.feed ?? ""} onChange={(e) => set(i, { feed: e.target.value })} placeholder="feed URL (RSS / Atom)" data-testid="radar-profile-feed" />
                {suggest && suggest !== p.feed && <button type="button" className="btn small" onClick={() => set(i, { feed: suggest })} title={`Use ${suggest} (edit it if you use another bridge)`}
                  data-testid="radar-profile-suggest">Suggest feed</button>}
              </div>
              <div className="row nowrap">
                <input className="mono" value={p.page ?? ""} onChange={(e) => set(i, { page: e.target.value })} placeholder="or a public page to watch for new links (optional)" data-testid="radar-profile-page" />
                {p.page && <input className="mono" value={p.pattern ?? ""} onChange={(e) => set(i, { pattern: e.target.value })} placeholder="links under, e.g. /posts/" title="The posts' addresses start with this path" />}
              </div>
              <div className="row"><input className="mono" value={p.url ?? ""} onChange={(e) => set(i, { url: e.target.value })} placeholder="profile address (optional, shown as a link)" data-testid="radar-profile-url" /></div>
            </>)}
            {HINT[p.kind] && <div className="muted small">{HINT[p.kind]}</div>}
          </div>
        );
      })}
      <div className="row">
        <button type="button" className="btn small" disabled={profiles.length >= 20} onClick={() => setProfiles((ps) => [...ps, { kind: "x", handle: "" }])} data-testid="radar-profile-add">+ Profile</button>
      </div>
      <label className="small"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Fetch with Fetch & digest and the schedule</label>
      <label className="small"><input type="checkbox" checked={digest} onChange={(e) => setDigest(e.target.checked)} data-testid="radar-person-digest" /> Include in the daily digests
        <span className="muted"> — off by default: their new items would be sent to the digest model and appear in the digests, which every login sees</span></label>
      {found && <div className="banner small" data-testid="radar-person-found">{found}</div>}
      {err && <div className="error-text small" role="alert">{err}</div>}
      <div className="row">
        <button className="btn small primary" disabled={busy || !name.trim()} data-testid="radar-person-save">{person ? "Save" : "Follow"}</button>
        <button type="button" className="btn small" onClick={() => onDone(null)}>Cancel</button>
      </div>
    </form>
  );
}
