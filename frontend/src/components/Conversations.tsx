import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { ApiError, del, get, patch } from "../api";
import { confirmAction } from "./Confirm";
import { usePersistentState } from "../persist";
import { ChatIcon, CodeIcon, FilesIcon, InsightsIcon, PullRequestIcon, RadarIcon, ServerIcon, TodoIcon, WikiIcon } from "./Icons";

export type ConvArea = "wiki" | "chat" | "local" | "machine" | "pr" | "dev" | "insights" | "radar" | "todos";

/** One agent conversation of the window (GET /conversations): a discussion, a chat or a side question of a chat. */
export interface Conversation {
  thread_id: string;
  area: ConvArea;
  workspace_id: string;
  workspace_name: string;
  document_id: string;
  path: string;
  context: Record<string, unknown>;
  chat_title: string | null;
  question: string;
  quote: string | null;
  heading: string | null;
  file: string | null;
  side: boolean;
  side_of: string | null;
  side_of_question: string | null;
  side_quote: string | null;
  agent_review: boolean | null;
  last_activity: string;
  created_at: string;
  messages: number;
  last_answer: string | null;
  state: "idle" | "running" | "needs_you" | "failed" | "cancelled" | "interrupted";
  agent: { provider: string; model: string | null; variant: string | null; name: string | null } | null;
  label: string | null;
  pinned: boolean;
  archived?: boolean;
}

export const AREAS: { id: ConvArea; label: string; icon: (p: { size?: number }) => React.ReactElement }[] = [
  { id: "wiki", label: "Wiki", icon: WikiIcon },
  { id: "chat", label: "Chats", icon: ChatIcon },
  { id: "local", label: "Local files", icon: FilesIcon },
  { id: "machine", label: "Machines", icon: ServerIcon },
  { id: "pr", label: "Reviews", icon: PullRequestIcon },
  { id: "dev", label: "PR Development", icon: CodeIcon },
  { id: "insights", label: "Repo Insights", icon: InsightsIcon },
  { id: "radar", label: "AI Radar", icon: RadarIcon },
  { id: "todos", label: "To-do list", icon: TodoIcon },
];
const AREA = Object.fromEntries(AREAS.map((a) => [a.id, a])) as Record<ConvArea, (typeof AREAS)[number]>;

const str = (v: unknown) => (typeof v === "string" && v ? v : null);

function timeAgo(iso: string): string {
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min`;
  if (d < 86400) return `${Math.floor(d / 3600)} h`;
  if (d < 7 * 86400) return `${Math.floor(d / 86400)} d`;
  return new Date(iso).toLocaleDateString();
}

/** What a conversation is for: the user's name for it, else its chat's title, else its first question. */
export function topicOf(c: Conversation): string {
  return c.label || (c.side ? c.question : c.chat_title || c.question) || "(no question yet)";
}

/** Where a conversation is: the folder / machine / PR / workspace it belongs to, most significant first. */
export function whereOf(c: Conversation): { text: string; title: string; mono?: boolean }[] {
  const x = c.context;
  const out: { text: string; title: string; mono?: boolean }[] = [];
  const add = (text: string | null, title: string, mono = false) => { if (text) out.push({ text, title, mono }); };
  switch (c.area) {
    case "wiki":
      add(c.workspace_name, "wiki folder");
      add(str(x.page), "page", true);
      add(c.heading ? `§ ${c.heading}` : null, "section");
      break;
    case "chat": {
      const about = x.about as { path?: string; kind?: string } | null;
      add(c.workspace_name, "wiki folder");
      add(about?.path ? about.path : "whole folder", about?.path ? `about this ${about.kind ?? "part"}` : "about the whole folder", !!about?.path);
      if (x.scope === "control_center") add("Control Center", "scope");
      break;
    }
    case "local":
      add(str(x.machine) ?? "this server", "where the files are");
      add(str(x.path), str(x.kind) === "file" ? "file" : "folder", true);
      add(str(x.wiki_name) ? `wiki ${str(x.wiki_name)}` : null, "reference wiki (read-only)");
      break;
    case "machine":
      add(str(x.machine), "the machine the agent drives");
      add(str(x.mode) === "machine" ? "agent on the machine" : str(x.mode) ? "agent on this server" : null, "where the agent runs");
      break;
    case "pr":
      add(`${str(x.repo)}#${x.number}`, "pull request", true);
      add(str(x.pr_title), "title");
      break;
    case "dev":
      add(str(x.name), "development workspace");
      add(str(x.branch), "branch", true);
      add(x.repo && x.number ? `${str(x.repo)}#${x.number}` : null, "pull request", true);
      add(c.file, "file", true);
      if (x.archived) add("archived", "the workspace is archived");
      break;
    case "insights":
      add(str(x.repo), "repository", true);
      add(x.chat ? "trend chat" : str(x.material), "about");
      break;
    case "radar":
      add(x.chat ? "radar chat" : str(x.item) ?? str(x.material), "about", !!x.item);
      break;
    case "todos":
      add("to-do", "a to-do of your list");
      break;
  }
  return out;
}

function agentOf(c: Conversation): string | null {
  if (!c.agent) return null;
  const model = c.agent.model ? c.agent.model.split("/").pop() : null;
  return [c.agent.provider, model, c.agent.variant].filter(Boolean).join(" · ");
}

const STATE_LABEL: Record<string, string> = { running: "working", needs_you: "needs you", failed: "failed", cancelled: "cancelled", interrupted: "interrupted" };

function StateDot({ c }: { c: Conversation }) {
  if (c.state === "idle") return null;
  return <span className={`conv-state conv-state-${c.state}`} title={STATE_LABEL[c.state]} data-testid="conv-state">{STATE_LABEL[c.state]}</span>;
}

/** The window's conversations, re-read every few seconds while shown (`reviews`: with the agent reviews of PRs;
 * `archived`: the archived ones instead). */
export function useConversations(active: boolean, reviews: boolean, hidden: ConvArea[] = [], archived = false) {
  const exclude = [...hidden].sort().join(",");
  const [items, setItems] = useState<Conversation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const r = await get<{ items: Conversation[] }>(`/conversations?limit=300${reviews ? "&reviews=true" : ""}${exclude ? `&exclude=${exclude}` : ""}${archived ? "&archived=true" : ""}`);
      setItems(r.items);
      setError(null);
    } catch (e) {
      setError((e as ApiError).message);
    }
  }, [reviews, exclude, archived]);
  useEffect(() => {
    if (!active) return;
    void load();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void load(); }, 8000);
    return () => window.clearInterval(t);
  }, [active, load]);
  return { items, error, reload: load };
}

/** `hidden`: the parts of the app whose sessions are never listed (a setting); `areas`: the chips picked to narrow the list. */
export interface ConvFilters { q: string; areas: ConvArea[]; sides: boolean; reviews: boolean; busy: boolean; hidden?: ConvArea[] }
export function useConvFilters() {
  return usePersistentState<ConvFilters>("conversations.filters", { q: "", areas: [], sides: true, reviews: false, busy: false, hidden: [] });
}

/** ⚙ Parts shown: tick the parts of the app whose sessions the list (page, sidebar, activity badge) shows. */
function PartsMenu({ f, setF, compact = false }: { f: ConvFilters; setF: (u: (p: ConvFilters) => ConvFilters) => void; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const hidden = f.hidden ?? [];
  const parts = hidden.length ? (compact ? `${AREAS.length - hidden.length}/${AREAS.length}` : `${AREAS.length - hidden.length} of ${AREAS.length} parts`) : "";
  const label = [parts, f.sides ? "" : compact ? "no ↳" : "no side questions"].filter(Boolean).join(" · ") || (compact ? "" : "Parts shown");
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  const toggle = (a: ConvArea) => setF((p) => {
    const h = p.hidden ?? [];
    const next = h.includes(a) ? h.filter((x) => x !== a) : [...h, a];
    if (next.length === AREAS.length) return p; // at least one part stays shown
    return { ...p, hidden: next, areas: p.areas.filter((x) => !next.includes(x)) };
  });
  return (
    <div className="conv-parts" ref={ref}>
      <button className={`btn small ${hidden.length || !f.sides ? "conv-parts-on" : ""}`} onClick={() => setOpen((o) => !o)} aria-expanded={open}
        title="Choose the parts of the app whose sessions are listed, and whether side questions are" data-testid="conv-parts">
        ⚙ {label}
      </button>
      {open && (
        <div className="conv-parts-menu" role="menu" data-testid="conv-parts-menu">
          <div className="muted conv-parts-hint">List the sessions of:</div>
          {AREAS.map((a) => (
            <label key={a.id} className={`conv-parts-item area-${a.id}`}>
              <input type="checkbox" checked={!hidden.includes(a.id)} disabled={!hidden.includes(a.id) && hidden.length === AREAS.length - 1}
                onChange={() => toggle(a.id)} data-testid={`conv-part-${a.id}`} />
              <a.icon size={13} /> {a.label}
            </label>
          ))}
          <label className="conv-parts-item conv-parts-sides" title="The side questions asked about a chat's answers (listed under their chat)">
            <input type="checkbox" checked={f.sides} onChange={(e) => setF((p) => ({ ...p, sides: e.target.checked }))} data-testid="conv-part-sides" /> ↳ Side questions
          </label>
          {(hidden.length > 0 || !f.sides) && <button className="link-btn" onClick={() => setF((p) => ({ ...p, hidden: [], sides: true }))} data-testid="conv-parts-all">Show all</button>}
        </div>
      )}
    </div>
  );
}

function matches(c: Conversation, f: ConvFilters): boolean {
  if (f.hidden?.includes(c.area)) return false;
  if (f.areas.length && !f.areas.includes(c.area)) return false;
  if (!f.sides && c.side) return false;
  if (f.busy && c.state !== "running" && c.state !== "needs_you") return false;
  const q = f.q.trim().toLowerCase();
  if (!q) return true;
  const hay = [topicOf(c), c.question, c.chat_title, c.quote, c.side_quote, c.side_of_question, c.workspace_name, c.last_answer,
    agentOf(c), AREA[c.area].label, ...whereOf(c).map((w) => w.text)].filter(Boolean).join("\n").toLowerCase();
  return q.split(/\s+/).every((w) => hay.includes(w));
}

const dayOf = (iso: string) => {
  const d = new Date(iso);
  const today = new Date();
  const days = Math.round((new Date(today.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86400000);
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "This week" : "Earlier";
};

/**
 * Recent agent sessions: every discussion and chat of the window — Wiki pages, Chats (with their side questions),
 * Local files, Machines, Reviews, PR Development, Repo Insights, AI Radar — newest first. Each card says what the
 * conversation is for (your name for it, its chat's title or its first question) and where it is (folder, page,
 * machine, pull request…); clicking one opens it where it lives. ↑/↓ and Enter switch from the keyboard.
 */
export default function ConversationsPage({ items: recentItems, error: recentError, onOpen, onChanged }: {
  items: Conversation[] | null; error: string | null; onOpen: (c: Conversation) => void; onChanged: () => void;
}) {
  const [f, setF] = useConvFilters();
  const [showArchived, setShowArchived] = useState(false);
  const archivedList = useConversations(showArchived, f.reviews, f.hidden ?? [], true);
  const items = showArchived ? archivedList.items : recentItems;
  const actions = useSessionActions(items, () => {
    onChanged();
    if (showArchived) void archivedList.reload();
  });
  const { editing, setEditing, draft, setDraft, rename, actionErr } = actions;
  const error = actionErr ?? (showArchived ? archivedList.error : recentError);
  const [cursor, setCursor] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const visible = useMemo(() => (items ?? []).filter((c) => matches(c, f)), [items, f]);
  const counts = useMemo(() => {
    const n: Partial<Record<ConvArea, number>> = {};
    for (const c of items ?? []) if (matches(c, { ...f, areas: [] })) n[c.area] = (n[c.area] ?? 0) + 1;
    return n;
  }, [items, f]);
  useEffect(() => { setCursor(0); }, [f.q, f.areas.join(","), f.sides, f.busy]);
  useEffect(() => { searchRef.current?.focus(); }, []);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${cursor}"]`)?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  const toggleArea = (a: ConvArea) => setF((p) => ({ ...p, areas: p.areas.includes(a) ? p.areas.filter((x) => x !== a) : [...p.areas, a] }));
  const onKey = (e: React.KeyboardEvent) => {
    if (editing) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setCursor((k) => Math.min(visible.length - 1, k + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((k) => Math.max(0, k - 1)); }
    else if (e.key === "Enter" && visible[cursor]) { e.preventDefault(); onOpen(visible[cursor]); }
  };

  let lastDay = "";
  return (
    <div className="conv-page" onKeyDown={onKey} data-testid="conversations-page">
      <div className="conv-head">
        <h2>Recent agent sessions</h2>
        <span className="muted">Every discussion and chat — side questions included — newest first. Click one (or ↑ ↓ Enter) to switch to it.</span>
      </div>
      <div className="conv-toolbar">
        <input ref={searchRef} type="search" placeholder="Filter: words of the topic, folder, page, machine, PR, model…" value={f.q}
          onChange={(e) => setF((p) => ({ ...p, q: e.target.value }))} data-testid="conv-search" />
        <label title="List the side questions of chats (under their chat's topic)"><input type="checkbox" checked={f.sides} onChange={(e) => setF((p) => ({ ...p, sides: e.target.checked }))} data-testid="conv-sides" /> side questions</label>
        <label title="Only the sessions the agent is working in, or that wait for you"><input type="checkbox" checked={f.busy} onChange={(e) => setF((p) => ({ ...p, busy: e.target.checked }))} data-testid="conv-busy" /> working / needs you</label>
        {!f.hidden?.includes("pr") && <label title="Also the agent reviews of pull requests nobody followed up on (Agent review button, batches, automatic reviews)">
          <input type="checkbox" checked={f.reviews} onChange={(e) => setF((p) => ({ ...p, reviews: e.target.checked }))} data-testid="conv-reviews" /> agent reviews</label>}
        <label title="The sessions you archived (out of the list; nothing else changed): unarchive or delete them here">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} data-testid="conv-archived" /> archived</label>
        <PartsMenu f={f} setF={setF} />
      </div>
      <div className="conv-areas" role="group" aria-label="Parts of the app">
        <button className={`conv-chip ${f.areas.length === 0 ? "active" : ""}`} onClick={() => setF((p) => ({ ...p, areas: [] }))} data-testid="conv-area-all">All</button>
        {AREAS.filter((a) => counts[a.id] || f.areas.includes(a.id)).map((a) => (
          <button key={a.id} className={`conv-chip area-${a.id} ${f.areas.includes(a.id) ? "active" : ""}`} onClick={() => toggleArea(a.id)} data-testid={`conv-area-${a.id}`}>
            <a.icon size={13} /> {a.label} <span className="muted">{counts[a.id] ?? 0}</span>
          </button>
        ))}
      </div>
      {error && <div className="banner warn">{error}</div>}
      <div className="conv-list" ref={listRef} data-testid="conv-list">
        {items === null ? <div className="muted pad">Loading…</div> : visible.length === 0 ? (
          <div className="muted pad">{items.length ? "Nothing matches the filter." : showArchived ? "No archived sessions." : f.hidden?.length ? "No sessions in the parts shown (⚙ to choose them)." : "No agent conversations yet."}</div>
        ) : visible.map((c, k) => {
          const A = AREA[c.area];
          const day = c.pinned ? "Pinned" : dayOf(c.last_activity);
          const head = day !== lastDay ? <div className="conv-day" key={`d-${day}`}>{day}</div> : null;
          lastDay = day;
          const topic = topicOf(c);
          const sub = c.label ? (c.side ? c.question : c.chat_title && c.chat_title !== c.question ? `${c.chat_title} — ${c.question}` : c.question)
            : !c.side && c.chat_title && c.question && c.chat_title !== c.question ? c.question : null;
          return [head, (
            <div key={c.thread_id} data-index={k} className={`conv-card area-${c.area} ${k === cursor ? "cursor" : ""} ${c.side ? "side" : ""}`}
              onClick={() => { setCursor(k); onOpen(c); }} role="button" tabIndex={-1} data-testid="conv-item" data-thread={c.thread_id}>
              <div className="conv-row1">
                <span className={`conv-area area-${c.area}`} title={A.label}><A.icon size={13} /> {A.label}</span>
                {c.pinned && <span className="conv-pin" title="Pinned">📌</span>}
                {editing === c.thread_id ? (
                  <input className="conv-label-input" autoFocus value={draft} maxLength={120} placeholder="What is this session for?" onFocus={(e) => e.target.select()}
                    onClick={(e) => e.stopPropagation()} onChange={(e) => setDraft(e.target.value)} data-testid="conv-label-input"
                    onKeyDown={(e) => {
                      e.stopPropagation();
                      if (e.key === "Enter") rename(c);
                      if (e.key === "Escape") setEditing(null);
                    }} onBlur={() => { if (editing === c.thread_id) rename(c); }} />
                ) : <span className={`conv-topic ${c.label ? "named" : ""}`} title={topic} data-testid="conv-topic">{topic}</span>}
                <StateDot c={c} />
                <span className="conv-time muted" title={new Date(c.last_activity).toLocaleString()}>{timeAgo(c.last_activity)}</span>
                <SessionActions c={c} actions={actions} />
              </div>
              <div className="conv-where">
                {whereOf(c).map((w, i) => <span key={i} className={`conv-seg ${w.mono ? "mono" : ""}`} title={w.title}>{w.text}</span>)}
              </div>
              {sub && <div className="conv-sub">{sub}</div>}
              {c.side && (
                <div className="conv-sideof" title="A side question of a chat">↳ side question of «{c.chat_title}{c.side_of_question ? ` — ${c.side_of_question}` : ""}»
                  {c.side_quote && <> on <q>{c.side_quote}</q></>}</div>
              )}
              {!c.side && c.quote && <div className="conv-quote"><q>{c.quote}</q></div>}
              <div className="conv-foot muted">
                {c.last_answer && <span className="conv-answer">{c.last_answer}</span>}
                <span className="conv-meta">{[agentOf(c), `${c.messages} msg`].filter(Boolean).join(" · ")}</span>
              </div>
            </div>
          )];
        })}
      </div>
    </div>
  );
}

/** what Rename starts from: the session's name, else its chat's title (renaming a chat's conversation renames the chat) */
const nameOf = (c: Conversation) => c.label || (!c.side && c.chat_title) || "";
const renameTitle = (c: Conversation) => (!c.side && c.chat_title && !c.label ? "Rename (renames the chat)" : "Rename: what this session is for (shown first)");

function useSessionActions(items: Conversation[] | null, onChanged: () => void) {
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const startRename = (c: Conversation) => { setActionErr(null); setDraft(nameOf(c)); setEditing(c.thread_id); };
  const act = async (c: Conversation, run: () => Promise<unknown>) => {
    setBusy(c.thread_id);
    setActionErr(null);
    try {
      await run();
      onChanged();
    } catch (e) {
      setActionErr((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  const save = (c: Conversation, body: { name?: string; pinned?: boolean; archived?: boolean }) =>
    act(c, () => patch(`/conversations/${c.thread_id}`, body));
  const rename = (c: Conversation) => {
    setEditing(null);
    if (draft.trim() !== nameOf(c).trim()) void save(c, { name: draft });
  };
  const remove = async (c: Conversation) => {
    const sides = (items ?? []).filter((x) => x.side_of === c.thread_id).length;
    const ok = await confirmAction({
      title: "Delete this session?",
      message: `«${topicOf(c)}» (${AREA[c.area].label}) and all its messages are deleted for good${sides ? `, with its ${sides} side question${sides > 1 ? "s" : ""}` : ""}.`
        + (c.side ? "" : c.chat_title ? " A chat left without a conversation is archived." : "")
        + " Files the agent changed stay as they are. To only take it out of this list, archive it instead.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (ok) await act(c, () => del(`/conversations/${c.thread_id}`));
  };
  return { editing, setEditing, draft, setDraft, startRename, rename, busy, actionErr, save, remove };
}

function SessionActions({ c, actions, mini = false }: {
  c: Conversation; actions: ReturnType<typeof useSessionActions>; mini?: boolean;
}) {
  const { busy, startRename, save, remove } = actions;
  const prefix = mini ? "conv-mini" : "conv";
  return (
    <span className={mini ? "conv-mini-actions" : "conv-actions"} onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
      <button className="icon-btn small" aria-label="Rename" title={mini ? `${renameTitle(c)} — F2` : renameTitle(c)} disabled={busy === c.thread_id}
        onClick={() => startRename(c)} data-testid={mini ? "conv-mini-rename" : "conv-label"}>✎</button>
      {!c.archived && <button className="icon-btn small" aria-label={c.pinned ? "Unpin" : "Pin to the top"} title={c.pinned ? "Unpin" : "Pin to the top"} disabled={busy === c.thread_id}
        onClick={() => void save(c, { pinned: !c.pinned })} data-testid={`${prefix}-pin`}>{c.pinned ? "⊗" : "📌"}</button>}
      <button className="icon-btn small" aria-label={c.archived ? "Unarchive" : "Archive"} title={c.archived ? "Unarchive: back in the list" : "Archive: out of this list (the session itself stays where it is)"} disabled={busy === c.thread_id}
        onClick={() => void save(c, { archived: !c.archived })} data-testid={`${prefix}-archive`}>{c.archived ? "↩" : "🗄"}</button>
      <button className="icon-btn small danger" aria-label="Delete" title="Delete this session for good" disabled={busy === c.thread_id || c.state === "running" || c.state === "needs_you"}
        onClick={() => void remove(c)} data-testid={`${prefix}-delete`}>🗑</button>
    </span>
  );
}

/** The sidebar's short list: switch sessions or manage them without leaving the current one. */
export function ConversationsPanel({ items, error, active, onOpen, onShowAll, onChanged }: {
  items: Conversation[] | null; error: string | null; active: string | null; onOpen: (c: Conversation) => void; onShowAll: () => void;
  onChanged: () => void;
}) {
  const [f, setF] = useConvFilters();
  const visible = useMemo(() => (items ?? []).filter((c) => matches(c, f)), [items, f]);
  const actions = useSessionActions(items, onChanged);
  const { editing, setEditing, draft, setDraft, startRename, rename, actionErr } = actions;
  return (
    <div className="conv-panel" data-testid="conversations-panel">
      <div className="dev-panel-head conv-panel-head">
        <span>Agent sessions</span>
        <span className="conv-panel-tools"><PartsMenu f={f} setF={setF} compact />
        <button className="btn small" onClick={onShowAll} title="The full page: filters, names, pins" data-testid="conv-show-all">All…</button></span>
      </div>
      <input type="search" className="conv-panel-search" placeholder="Filter…" value={f.q} onChange={(e) => setF((p) => ({ ...p, q: e.target.value }))} data-testid="conv-panel-search" />
      {error && <div className="banner warn">{error}</div>}
      {actionErr && <div className="banner warn" data-testid="conv-mini-action-error">{actionErr}</div>}
      <div className="conv-panel-list">
        {items === null ? <div className="muted pad">Loading…</div> : visible.map((c) => {
          const A = AREA[c.area];
          const where = whereOf(c).slice(0, 2).map((w) => w.text).join(" › ");
          return (
            <div key={c.thread_id} className={`conv-mini area-${c.area} ${active === c.thread_id ? "active" : ""} ${editing === c.thread_id ? "editing" : ""}`}
              role="button" tabIndex={0} onClick={() => { if (editing !== c.thread_id) onOpen(c); }}
              onKeyDown={(e) => {
                if (editing === c.thread_id || e.target !== e.currentTarget) return;
                if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(c); }
                if (e.key === "F2" && actions.busy !== c.thread_id) { e.preventDefault(); startRename(c); }
              }}
              title={`${A.label}: ${topicOf(c)}\n${whereOf(c).map((w) => w.text).join(" › ")}`} data-testid="conv-mini" data-thread={c.thread_id}>
              <span className="conv-mini-icon"><A.icon size={14} /></span>
              <span className="conv-mini-body">
                {editing === c.thread_id ? (
                  <input className="conv-label-input conv-mini-input" autoFocus value={draft} maxLength={120} placeholder="What is this session for?" onFocus={(e) => e.target.select()}
                    onClick={(e) => e.stopPropagation()} onChange={(e) => setDraft(e.target.value)} data-testid="conv-mini-label-input"
                    onKeyDown={(e) => {
                      e.stopPropagation();
                      if (e.key === "Enter") void rename(c);
                      if (e.key === "Escape") setEditing(null);
                    }} onBlur={() => { if (editing === c.thread_id) void rename(c); }} />
                ) : <span className="conv-mini-topic" data-testid="conv-mini-topic">{c.side ? "↳ " : ""}{c.pinned ? "📌 " : ""}{topicOf(c)}</span>}
                <span className="conv-mini-where muted">{where}</span>
              </span>
              <span className="conv-mini-side">
                <span className="conv-mini-state"><StateDot c={c} /></span>
                <span className="muted">{timeAgo(c.last_activity)}</span>
                {editing !== c.thread_id && <SessionActions c={c} actions={actions} mini />}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
