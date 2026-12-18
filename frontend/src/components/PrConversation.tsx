import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnswerFormat, ApiError, get, post } from "../api";
import { useConversationFormat } from "../answerFormat";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { confirmAction } from "./Confirm";
import { renderGithubMarkdown } from "../markdown";
import { timeAgo, utc8 } from "../time";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import MentionTextarea from "./MentionTextarea";
import GhUser, { GhAvatar } from "./GhUser";
import Octicon from "./Octicons";
import { GhThread } from "./PrDiff";
import { loadReviews } from "./ReviewsPanel";
import { ComposerInputs, INPUTS_HINT, useComposerInputs, type MixedItem } from "./ComposerInputs";
import type { PrData } from "./PrView";

/** GitHub's Conversation tab, for the PR Overview: the description and the timeline (comments, reviews with their
 * line comments, commits and events, "Load more…" in the middle of a long one), the merge box (reviews, checks,
 * conflicts), the comment box, and the side column (reviewers, assignees, labels, milestone, linked issues,
 * participants). */

type Pr = PrData["pr"];
export type AskFn = (quote: string, label: string, question: string, items?: MixedItem[], format?: AnswerFormat) => Promise<void>;

export interface ConvLine { id: number; path: string; line: number | null; outdated: boolean; body: string; url: string | null; reply: boolean; reply_to?: number | null; author?: string | null; avatar?: string | null; created_at?: string | null; hunk: string }
interface Label { name: string; color: string | null }
interface Subject { kind: "issue" | "pr"; repo: string | null; number: number; title: string; url: string | null; state: string | null; draft?: boolean }
interface Commit { sha: string; short: string; message: string; url: string | null; ci: string | null; author: string | null; avatar: string | null; created_at: string | null }
/** An item of the timeline (backend github_hub.timeline_item): a comment, a review, commits, an event, or "more". */
export interface TlItem {
  kind: string; key?: string; id?: number; author: string | null; avatar?: string | null; bot?: boolean; association?: string | null;
  created_at: string | null; url?: string | null; body?: string; state?: string; minimized?: string | null;
  line_comments?: number; comments?: ConvLine[]; loaded?: number; commits?: Commit[]; added?: Label[]; removed?: Label[]; people?: string[];
  reviewer?: string | null; message?: string; ref?: string | null; before?: string | null; before_url?: string | null; after?: string | null;
  after_url?: string | null; source?: Subject | null; will_close?: boolean; previous?: string | null; current?: string | null; commit?: string | null;
  commit_url?: string | null; base?: string | null; milestone?: string | null; count?: number;
}
export interface ConvDetails {
  assignees: { login: string; avatar: string | null }[]; milestone: { title: string; url: string | null } | null; closing: Subject[];
  participants: { total: number; people: { login: string; avatar: string | null }[] };
}

export const STATE_CLASS: Record<string, string> = { SUCCESS: "success", NEUTRAL: "success", SKIPPED: "none", FAILURE: "failure", ERROR: "failure", TIMED_OUT: "failure", CANCELLED: "failure", STARTUP_FAILURE: "failure", ACTION_REQUIRED: "failure", PENDING: "pending", IN_PROGRESS: "pending", QUEUED: "pending", WAITING: "pending", EXPECTED: "pending" };
const REVIEW_LABEL: Record<string, string> = { APPROVED: "approved", CHANGES_REQUESTED: "requested changes", COMMENTED: "commented", DISMISSED: "dismissed", PENDING: "pending" };
const ASSOCIATION: Record<string, string> = { OWNER: "Owner", MEMBER: "Member", COLLABORATOR: "Collaborator", CONTRIBUTOR: "Contributor", FIRST_TIME_CONTRIBUTOR: "First-time contributor", FIRST_TIMER: "First-time contributor" };

/**
 * A reply to a line comment is shown inside the original comment's thread (not as its own review), so a reply-only
 * review without text disappears. Replies whose original comment is not loaded stay put. Other items pass through.
 */
export function groupConversation(items: TlItem[]): { items: TlItem[]; threads: Map<number, ConvLine[]> } {
  const byId = new Map<number, ConvLine>();
  for (const c of items) for (const lc of c.comments ?? []) byId.set(lc.id, lc);
  const root = (lc: ConvLine): ConvLine => {
    let r = lc;
    const seen = new Set<number>();
    while (r.reply_to && byId.has(r.reply_to) && !seen.has(r.id)) {
      seen.add(r.id);
      r = byId.get(r.reply_to)!;
    }
    return r;
  };
  const threads = new Map<number, ConvLine[]>();
  const moved = new Set<number>();
  for (const lc of byId.values()) {
    const r = root(lc);
    if (r.id !== lc.id) {
      moved.add(lc.id);
      threads.set(r.id, [...(threads.get(r.id) ?? []), lc]);
    }
  }
  for (const list of threads.values()) list.sort((a, b) => (a.created_at ?? "").localeCompare(b.created_at ?? ""));
  const out = items
    .filter((c) => !(c.kind === "review" && !(c.body ?? "").trim() && (c.comments ?? []).length > 0 && (c.line_comments ?? 0) <= (c.comments ?? []).length
      && (c.comments ?? []).every((lc) => moved.has(lc.id))))
    .map((c) => (c.comments ? { ...c, loaded: c.comments.length, comments: c.comments.filter((lc) => !moved.has(lc.id)) } : c));
  return { items: out, threads };
}

/** "3 days ago", the exact time (UTC+8) on hover; a link when there is one. */
function When({ at, url }: { at: string | null | undefined; url?: string | null }) {
  if (!at) return null;
  const text = timeAgo(at);
  return url ? <a className="ghc-when" href={url} target="_blank" rel="noreferrer" title={utc8(at)}>{text}</a>
    : <span className="ghc-when" title={utc8(at)}>{text}</span>;
}

/** Author / association / bot labels at the right of a comment's header, as on GitHub. */
function Badges({ login, association, bot, prAuthor }: { login: string | null | undefined; association?: string | null; bot?: boolean; prAuthor: string | null }) {
  const assoc = ASSOCIATION[association ?? ""];
  return (
    <span className="ghc-badges">
      {login && login === prAuthor && <span className="ghc-label" title="This user is the author of this pull request">Author</span>}
      {assoc && <span className="ghc-label" title={`This user is a ${assoc.toLowerCase()} of this repository`}>{assoc}</span>}
      {bot && <span className="ghc-label" title="A bot (GitHub App)">bot</span>}
    </span>
  );
}

function Who({ login, avatar, bot, size = 20 }: { login: string | null | undefined; avatar?: string | null; bot?: boolean; size?: number }) {
  return (
    <>
      <GhAvatar login={login} url={avatar} size={size} link square={bot} />{" "}
      <GhUser login={login} />{bot ? <span className="ghc-label inline">bot</span> : null}
    </>
  );
}

/** "Ask agent…" under a comment: the question goes to the agent with the comment (and its code) as the quote. */
export function AskComment({ quote, label, canAsk, onAsk }: { quote: string; label: string; canAsk: boolean; onAsk: AskFn }) {
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pics = useComposerInputs();
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const close = () => { setText(null); pics.clear(); }; // (Cancel / Escape: the question and its inputs go)
  const send = async () => {
    const q = pics.message(text ?? "");
    if (!pics.canSend(text ?? "")) return;
    setBusy(true);
    setErr(null);
    try {
      await onAsk(quote.slice(0, 20000), label, q, pics.items, askFormat);
      setText(null);
      pics.clear();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  if (text === null) {
    return (
      <button className="link-btn small ghc-ask" disabled={!canAsk} onClick={() => setText("")} title={canAsk ? "Ask the agent about this comment" : "Choose the agent's wiki first"} data-testid="pr-conv-ask">Ask agent…</button>
    );
  }
  return (
    <div className="gh-reply-box ghc-ask-box">
      <ComposerInputs pics={pics} />
      <textarea autoFocus rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Ask the agent about this comment, e.g. "Is the reviewer right?" (${COMPOSER_HINT}; ${INPUTS_HINT})`} onKeyDown={(e) => composerKeyDown(e, () => void send(), setText, close)} data-testid="pr-conv-ask-text" />
      {err && <div className="small del">{err}</div>}
      <div className="row">
        <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
        <button className="btn small primary" disabled={busy || !pics.canSend(text)} onClick={() => void send()} data-testid="pr-conv-ask-send">Ask agent</button>
        <button className="btn small" onClick={close} data-testid="ask-cancel">Cancel</button>
      </div>
    </div>
  );
}

export function ResolveConversation({ thread, apiBase, onChanged, onError }: {
  thread: GhThread; apiBase: string; onChanged: () => Promise<void>; onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const resolve = async () => {
    setBusy(true);
    try {
      await post(`${apiBase}/threads/${thread.id}/resolve`, { resolved: !thread.resolved });
      await onChanged();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="ghc-resolve" data-testid="pr-conv-resolution" data-resolved={thread.resolved ? "1" : "0"}>
      {thread.resolved && <span className="muted small">Resolved{thread.resolved_by ? ` by ${thread.resolved_by}` : ""}</span>}
      <button className="btn small" disabled={busy} onClick={() => void resolve()} title="Update this conversation on GitHub immediately" data-testid="pr-conv-resolve">
        {thread.resolved ? "Unresolve conversation" : "Resolve conversation"}
      </button>
    </span>
  );
}

/** The last lines of a diff hunk, ending at the commented line, with their line numbers (as GitHub shows a thread). */
function DiffTail({ hunk, lines = 4 }: { hunk: string; lines?: number }) {
  const rows = useMemo(() => {
    const out: { o: number | null; n: number | null; t: string; k: string }[] = [];
    let o: number | null = null;
    let n: number | null = null;
    for (const raw of hunk.split("\n")) {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw);
      if (m) { o = Number(m[1]); n = Number(m[2]); continue; }
      if (raw.startsWith("\\")) continue;
      const k = raw.startsWith("+") ? "add" : raw.startsWith("-") ? "del" : "ctx";
      out.push({ o: k === "add" ? null : o, n: k === "del" ? null : n, t: raw, k });
      if (k !== "add" && o !== null) o++;
      if (k !== "del" && n !== null) n++;
    }
    return out.slice(-lines);
  }, [hunk, lines]);
  if (!rows.length) return null;
  return (
    <div className="ghc-diff-wrap"><table className="ghc-diff" data-testid="pr-conv-hunk">
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className={r.k}>
            <td className="ghc-ln">{r.o ?? ""}</td><td className="ghc-ln">{r.n ?? ""}</td>
            <td className="ghc-code">{r.t || " "}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}

/** A line comment's thread inside its review: the file, the code, the comments, then reply / resolve / ask. */
function ConvThread({ root, replies, thread, reviewAuthor, prAuthor, apiBase, canAsk, onAsk, onChanged, onError, jumpTo, md }: {
  root: ConvLine; replies: ConvLine[]; thread: GhThread | undefined; reviewAuthor: string | null; prAuthor: string | null; apiBase: string;
  canAsk: boolean; onAsk: AskFn; onChanged: () => Promise<void>; onError: (m: string) => void; jumpTo: (path: string) => void; md: (s: string) => string;
}) {
  const resolved = !!thread?.resolved;
  const [open, setOpen] = useState(!resolved); // resolved threads start folded, as on GitHub
  const [reply, setReply] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const outdated = thread?.outdated ?? root.outdated;
  const line = thread?.line ?? root.line;
  // the thread's comments as GitHub has them, plus replies only the conversation has (in the order they were written)
  const comments = useMemo(() => {
    const list: { id: number; author: string | null; avatar?: string | null; association?: string | null; body: string; created_at: string | null; url: string | null }[] =
      thread ? [...thread.comments] : [{ id: root.id, author: root.author ?? reviewAuthor, avatar: root.avatar, body: root.body, created_at: root.created_at ?? null, url: root.url }];
    for (const r of replies) if (!list.some((c) => c.id === r.id)) list.push({ id: r.id, author: r.author ?? null, avatar: r.avatar, body: r.body, created_at: r.created_at ?? null, url: r.url });
    if (!list.length) return [];
    const [first, ...rest] = list;
    return [first, ...rest.sort((a, b) => (a.created_at ?? "").localeCompare(b.created_at ?? ""))];
  }, [thread, root, replies, reviewAuthor]);
  const send = async () => {
    if (!reply?.trim()) return;
    setBusy(true);
    try {
      await post(`${apiBase}/comments/${root.id}/reply`, { body: reply });
      setReply(null);
      void loadReviews(false);
      await onChanged();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const hunk = thread?.diff_hunk || root.hunk;
  const who = comments[0]?.author ?? reviewAuthor ?? "?";
  return (
    <div className={`ghc-box ghc-thread ${resolved ? "resolved" : ""} ${open ? "" : "folded"}`} data-testid="pr-conv-line" data-resolved={resolved ? "1" : "0"}>
      <div className="ghc-thread-head">
        <button className="link-btn ghc-path" onClick={() => jumpTo(root.path)} title={`Show ${root.path} in Files`} data-testid="pr-conv-path">{root.path}</button>
        {outdated && <span className="ghc-label warn" data-testid="pr-conv-outdated">Outdated</span>}
        {resolved && <span className="ghc-label" title={thread?.resolved_by ? `Resolved by ${thread.resolved_by}` : undefined}>Resolved</span>}
        <span className="spacer" />
        {resolved && (
          <button className="link-btn small" onClick={() => setOpen((v) => !v)} aria-expanded={open} data-testid="pr-conv-toggle">
            <Octicon name={open ? "fold" : "unfold"} size={14} /> {open ? "Hide resolved" : "Show resolved"}
          </button>
        )}
      </div>
      {open && (
        <>
          {hunk && <DiffTail hunk={hunk} />}
          <div className="ghc-thread-comments">
            {comments.map((c, i) => (
              <div key={c.id} className="ghc-tc" data-testid={i === 0 ? "pr-conv-first" : "pr-conv-reply"}>
                <GhAvatar login={c.author} url={c.avatar} size={24} link className="ghc-tc-avatar" />
                <div className="ghc-tc-main">
                  <div className="ghc-tc-head">
                    <GhUser login={c.author} /> <When at={c.created_at} url={c.url} />
                    <span className="spacer" />
                    <Badges login={c.author} association={c.association} prAuthor={prAuthor} />
                  </div>
                  <div className="markdown-body gh-comment-body" dangerouslySetInnerHTML={{ __html: md(c.body) }} />
                </div>
              </div>
            ))}
            {thread && thread.total > thread.comments.length && <div className="muted small ghc-tc-more">… {thread.total - thread.comments.length} more on GitHub</div>}
          </div>
          {reply !== null && (
            <div className="gh-reply-box ghc-reply-box">
              <MentionTextarea apiBase={apiBase} autoFocus rows={2} value={reply} onValue={setReply} placeholder={`Reply on GitHub (${COMPOSER_HINT})`}
                onKeyDown={(e) => composerKeyDown(e, () => void send(), (v) => setReply(v), () => setReply(null))} data-testid="pr-conv-reply-text" />
              <div className="row">
                <button className="btn small primary" disabled={busy || !reply.trim()} onClick={() => void send()} title="Posted to GitHub right away" data-testid="pr-conv-reply-send">Reply</button>
                <button className="btn small" onClick={() => setReply(null)}>Cancel</button>
              </div>
            </div>
          )}
          <div className="ghc-thread-foot">
            {reply === null && <button className="ghc-reply-open" onClick={() => setReply("")} data-testid="pr-conv-reply-open">Reply…</button>}
            <AskComment canAsk={canAsk} label={`comment by ${who} on ${root.path}${line ? `:${line}` : ""}`} onAsk={onAsk}
              quote={`${root.hunk ? root.hunk + "\n\n" : ""}${comments.map((c) => `${c.author ?? "?"}: ${c.body}`).join("\n\n")}`} />
            <span className="spacer" />
            {thread && <ResolveConversation thread={thread} apiBase={apiBase} onChanged={onChanged} onError={onError} />}
          </div>
        </>
      )}
    </div>
  );
}

/** A comment box: the avatar outside on the left, a header ("alice commented 3 days ago"), the text. */
function CommentBox({ login, avatar, bot, association, at, url, body, prAuthor, me, minimized, testId, kind, ask, children }: {
  login: string | null; avatar?: string | null; bot?: boolean; association?: string | null; at: string | null; url?: string | null; body: string;
  prAuthor: string | null; me: string | null; minimized?: string | null; testId: string; kind?: string; ask: ReactNode; children?: ReactNode;
}) {
  const [show, setShow] = useState(!minimized);
  return (
    <div className="ghc-item ghc-comment" data-testid={testId} data-kind={kind}>
      <GhAvatar login={login} url={avatar} size={40} link square={bot} className="ghc-avatar" />
      <div className={`ghc-box ghc-caret ${login && login === me ? "mine" : ""}`}>
        <div className="ghc-box-head">
          <span className="ghc-head-text"><GhUser login={login} />{bot ? <span className="ghc-label inline">bot</span> : null} <span className="muted">commented</span> <When at={at} url={url} /></span>
          <span className="spacer" />
          <Badges login={login} association={association} prAuthor={prAuthor} />
        </div>
        {minimized && (
          <div className="ghc-minimized muted small">
            This comment was marked as {minimized}.{" "}
            <button className="link-btn small" onClick={() => setShow((v) => !v)} data-testid="pr-conv-minimized">{show ? "Hide comment" : "Show comment"}</button>
          </div>
        )}
        {show && children}
        {show && !children && body.trim() !== "" && <div className="markdown-body gh-comment-body ghc-body" dangerouslySetInnerHTML={{ __html: body }} />}
        <div className="ghc-box-foot">{ask}</div>
      </div>
    </div>
  );
}

const REVIEW_TEXT: Record<string, string> = { APPROVED: "approved these changes", CHANGES_REQUESTED: "requested changes", COMMENTED: "reviewed", DISMISSED: "reviewed" };
const REVIEW_ICON: Record<string, string> = { APPROVED: "check", CHANGES_REQUESTED: "file-diff", COMMENTED: "eye", DISMISSED: "eye" };

function Badge({ icon, tone = "" }: { icon: string; tone?: string }) {
  return <span className={`ghc-badge ${tone}`}><Octicon name={icon} size={16} /></span>;
}

function SubjectLink({ s }: { s: Subject }) {
  const closed = s.state === "CLOSED" || s.state === "MERGED";
  const icon = s.kind === "pr" ? (s.state === "MERGED" ? "git-merge" : s.state === "CLOSED" ? "git-pull-request-closed" : s.draft ? "git-pull-request-draft" : "git-pull-request")
    : closed ? "issue-closed" : "issue-opened";
  const tone = s.state === "MERGED" ? "merged" : closed ? (s.kind === "pr" ? "closed" : "done") : s.draft ? "draft" : "open";
  return (
    <a className="ghc-ref" href={s.url ?? undefined} target="_blank" rel="noreferrer" data-pr={s.repo && s.kind === "pr" ? `${s.repo}/${s.number}` : undefined}>
      <span className={`ghc-ref-icon ${tone}`}><Octicon name={icon} size={16} /></span>
      <span className="ghc-ref-text"><span className="ghc-ref-title">{s.title}</span> <span className="muted">{s.repo ? `${s.repo}#${s.number}` : `#${s.number}`}</span></span>
    </a>
  );
}

function LabelChip({ l }: { l: Label }) {
  const c = (l.color || "ededed").replace(/^#/, "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(c.slice(i, i + 2), 16) || 0);
  const light = (r * 299 + g * 587 + b * 114) / 1000 > 150;
  return <span className="ghc-chip" style={{ background: `#${c}`, color: light ? "#1f2328" : "#ffffff" }} title={l.name}>{l.name}</span>;
}

const people = (list: string[]) => list.map((x, i) => (
  <span key={x}>{i > 0 ? (i === list.length - 1 ? " and " : ", ") : ""}<GhUser login={x} /></span>
));

const CI_ICON: Record<string, [string, string]> = { success: ["check", "success"], failure: ["x", "failure"], pending: ["dot-fill", "pending"] };

/** A one-line event of the timeline (labels, pushes, requests, references, renames, state changes) or a commit list. */
function EventLine({ it, pr, prUrl }: { it: TlItem; pr: Pr; prUrl: string }) {
  const actor = <Who login={it.author} avatar={it.avatar} bot={it.bot} />;
  const when = <When at={it.created_at} />;
  const line = (icon: string, text: ReactNode, tone = "", extra?: ReactNode) => (
    <div className="ghc-item ghc-event" data-testid="pr-conv-event" data-kind={it.kind}>
      <Badge icon={icon} tone={tone} />
      <div className="ghc-event-main">
        <div className="ghc-event-text">{actor} {text} {when}</div>
        {extra}
      </div>
    </div>
  );
  const sha = (short: string | null | undefined, url: string | null | undefined) => short ? (url ? <a className="ghc-sha" href={url} target="_blank" rel="noreferrer">{short}</a> : <code className="ghc-sha">{short}</code>) : null;
  const branch = (b: string | null | undefined) => <code className="ghc-branch">{b ?? "?"}</code>;
  switch (it.kind) {
    case "commits": {
      const list = it.commits ?? [];
      return (
        <div className="ghc-item ghc-event ghc-commits" data-testid="pr-conv-event" data-kind="commits">
          <Badge icon="repo-push" />
          <div className="ghc-event-main">
            <div className="ghc-event-text">{actor} added {list.length} commit{list.length === 1 ? "" : "s"} {when}</div>
            <ul className="ghc-commit-list">
              {list.map((c) => {
                const ci = CI_ICON[STATE_CLASS[c.ci ?? ""] ?? ""];
                return (
                  <li key={c.sha} className="ghc-commit" data-testid="pr-conv-commit">
                    <span className="ghc-commit-dot"><Octicon name="git-commit" size={14} /></span>
                    <GhAvatar login={c.author} url={c.avatar} size={16} />
                    <a className="ghc-commit-msg" href={`${prUrl}/commits/${c.sha}`} target="_blank" rel="noreferrer" title={c.message}>{c.message}</a>
                    <span className="spacer" />
                    {ci && <span className={`ghc-ci ${ci[1]}`} title={`Checks: ${(c.ci ?? "").toLowerCase()}`} data-testid="pr-conv-commit-ci" data-state={ci[1]}><Octicon name={ci[0]} size={14} /></span>}
                    <a className="ghc-sha" href={`${prUrl}/commits/${c.sha}`} target="_blank" rel="noreferrer">{c.short}</a>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
      );
    }
    case "force_pushed":
      return line("repo-push", <>force-pushed the {branch(it.ref ?? pr.head)} branch from {sha(it.before, it.before_url)} to {sha(it.after, it.after_url)}</>);
    case "labels": {
      const add = it.added ?? [];
      const rm = it.removed ?? [];
      const n = add.length + rm.length;
      return line("tag", <>
        {add.length > 0 && <>added {add.map((l) => <LabelChip key={l.name} l={l} />)}</>}
        {add.length > 0 && rm.length > 0 && " and "}
        {rm.length > 0 && <>removed {rm.map((l) => <LabelChip key={l.name} l={l} />)}</>}
        {` label${n === 1 ? "" : "s"}`}
      </>);
    }
    case "review_requested":
      return line("eye", <>requested a review from {people(it.people ?? [])}</>);
    case "review_request_removed":
      return line("x", <>removed the request for review from {people(it.people ?? [])}</>);
    case "review_dismissed":
      return line("x", <>dismissed {it.reviewer && it.reviewer === it.author ? "their" : <><GhUser login={it.reviewer} />’s</>} stale review</>, "",
        it.message ? <div className="ghc-event-note muted small">{it.message}</div> : null);
    case "assigned":
      return line("person", (it.people ?? []).length === 1 && it.people![0] === it.author ? <>self-assigned this</> : <>assigned {people(it.people ?? [])}</>);
    case "unassigned":
      return line("person", (it.people ?? []).length === 1 && it.people![0] === it.author ? <>removed their assignment</> : <>unassigned {people(it.people ?? [])}</>);
    case "cross_referenced":
      return line("cross-reference", <>{it.will_close ? "linked an issue that may be closed by" : "mentioned"} this pull request</>, "", it.source ? <SubjectLink s={it.source} /> : null);
    case "connected":
      return line("cross-reference", <>linked an issue that may be closed by this pull request</>, "", it.source ? <SubjectLink s={it.source} /> : null);
    case "renamed":
      return line("pencil", <>changed the title <del className="ghc-old-title">{it.previous}</del> <b>{it.current}</b></>);
    case "converted_to_draft":
      return line("git-pull-request-draft", <>marked this pull request as draft</>);
    case "ready_for_review":
      return line("eye", <>marked this pull request as ready for review</>);
    case "merged":
      return line("git-merge", <>merged commit {sha(it.commit, it.commit_url)} into {branch(it.base ?? pr.base)}</>, "merged");
    case "closed":
      return line("git-pull-request-closed", <>closed this</>, "closed");
    case "reopened":
      return line("git-pull-request", <>reopened this</>, "open");
    case "base_changed":
      return line("git-branch", <>changed the base branch from {branch(it.previous)} to {branch(it.current)}</>);
    case "head_deleted":
      return line("git-branch", <>deleted the {branch(it.ref)} branch</>);
    case "auto_merge_enabled":
      return line("git-merge", <>enabled auto-merge</>);
    case "milestoned":
      return line("milestone", <>added this to the <b>{it.milestone}</b> milestone</>);
    case "demilestoned":
      return line("milestone", <>removed this from the <b>{it.milestone}</b> milestone</>);
    default:
      return null;
  }
}

interface TimelineProps {
  pr: Pr; repo: string; apiBase: string; timeline: TlItem[]; threads: GhThread[]; me: string | null; canAsk: boolean; onAsk: AskFn;
  onChanged: () => Promise<void>; onError: (m: string) => void; jumpTo: (path: string) => void; bodyHtml: string;
}

/** The timeline: the description, then everything in order, with "Load more…" for the hidden middle of a long one. */
export function PrTimeline({ pr, repo, apiBase, timeline, threads, me, canAsk, onAsk, onChanged, onError, jumpTo, bodyHtml }: TimelineProps) {
  const md = (s: string) => renderGithubMarkdown(s, repo);
  const more = timeline.find((x) => x.kind === "more");
  // the middle loaded with "Load more…", kept while the timeline around it is the same (its cursors)
  const [mid, setMid] = useState<{ start: string; end: string | null; items: TlItem[]; after: string | null; left: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const cur = mid && more && mid.start === more.after && mid.end === (more.before ?? null) ? mid : null;
  const loadMore = async () => {
    if (!more?.after) return;
    const after = cur ? cur.after : more.after;
    if (!after) return;
    setLoading(true);
    try {
      const r = await get<{ items: TlItem[]; loaded: number; after: string | null; more: boolean }>(
        `${apiBase}/timeline?after=${encodeURIComponent(after)}${more.before ? `&before=${encodeURIComponent(more.before)}` : ""}`);
      setMid({ start: more.after, end: more.before ?? null, items: [...(cur?.items ?? []), ...r.items], after: r.more ? r.after : null, left: r.more ? Math.max(1, (cur?.left ?? more.count ?? 0) - r.loaded) : 0 });
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setLoading(false);
    }
  };
  const shown = useMemo(() => {
    if (!more) return timeline;
    const i = timeline.indexOf(more);
    const rest: TlItem[] = cur && !cur.after ? [] : [{ ...more, count: cur ? cur.left : more.count }];
    return [...timeline.slice(0, i), ...(cur?.items ?? []), ...rest, ...timeline.slice(i + 1)];
  }, [timeline, more, cur]);
  const conv = useMemo(() => groupConversation(shown), [shown]);
  const threadOf = useMemo(() => new Map(threads.flatMap((t) => t.comments.map((c) => [c.id, t] as const))), [threads]);
  const prAuthor = pr.author;

  const review = (c: TlItem) => {
    const state = c.state ?? "COMMENTED";
    // its line comments that start a thread (a reply is shown in the thread it answers, as on GitHub)
    const roots = (c.comments ?? []).filter((lc) => {
      const t = threadOf.get(lc.id);
      return t ? t.comments[0]?.id === lc.id : true;
    });
    const body = (c.body ?? "").trim();
    if (!body && roots.length === 0 && state === "COMMENTED") return null; // replies only: in their threads
    return (
      <div key={c.key ?? `r${c.id}`} className={`ghc-item ghc-review ${state.toLowerCase()}`} data-testid="pr-conv-item" data-kind="review">
        <div className="ghc-event ghc-review-head">
          <Badge icon={REVIEW_ICON[state] ?? "eye"} tone={state === "APPROVED" ? "approved" : state === "CHANGES_REQUESTED" ? "changes" : ""} />
          <div className="ghc-event-text">
            <Who login={c.author} avatar={c.avatar} bot={c.bot} /> <span className={`pr-review-state ${state.toLowerCase()}`}>{REVIEW_TEXT[state] ?? state.toLowerCase()}</span>{" "}
            <When at={c.created_at} url={c.url} />
            {state === "DISMISSED" && <span className="ghc-label">Dismissed</span>}
          </div>
        </div>
        {body && (
          <div className={`ghc-box ghc-review-box ${c.author && c.author === me ? "mine" : ""}`}>
            <div className="ghc-box-head">
              <span className="ghc-head-text"><GhAvatar login={c.author} url={c.avatar} size={20} square={c.bot} /> <GhUser login={c.author} />{c.bot ? <span className="ghc-label inline">bot</span> : null} <span className="muted">left a comment</span></span>
              <span className="spacer" />
              <Badges login={c.author} association={c.association} prAuthor={prAuthor} />
            </div>
            <div className="markdown-body gh-comment-body ghc-body" dangerouslySetInnerHTML={{ __html: md(body) }} />
            <div className="ghc-box-foot">
              <AskComment canAsk={canAsk} label={`review by ${c.author ?? "?"}`} onAsk={onAsk} quote={`${c.author ?? "?"} (${REVIEW_LABEL[state] ?? "reviewed"}):\n${body}`} />
            </div>
          </div>
        )}
        {roots.map((lc) => (
          <ConvThread key={lc.id} root={lc} replies={conv.threads.get(lc.id) ?? []} thread={threadOf.get(lc.id)} reviewAuthor={c.author} prAuthor={prAuthor}
            apiBase={apiBase} canAsk={canAsk} onAsk={onAsk} onChanged={onChanged} onError={onError} jumpTo={jumpTo} md={md} />
        ))}
        {(c.line_comments ?? 0) > (c.loaded ?? 0) && <div className="muted small ghc-review-more">… {(c.line_comments ?? 0) - (c.loaded ?? 0)} more line comments in Files</div>}
      </div>
    );
  };

  return (
    <div className="ghc-timeline" data-testid="pr-conversation">
      <CommentBox login={pr.author} avatar={pr.author_avatar} bot={pr.author_bot} association={pr.author_association} at={pr.created_at} url={pr.url}
        body="" prAuthor={prAuthor} me={me} testId="pr-desc-box"
        ask={<AskComment canAsk={canAsk} label="the PR description" onAsk={onAsk} quote={`${pr.author ?? "?"} (the pull request's description):\n${pr.body || "(no description)"}`} />}>
        <article className="markdown-body gh-comment-body ghc-body pr-description" dangerouslySetInnerHTML={{ __html: bodyHtml }} data-testid="pr-description" />
      </CommentBox>
      {conv.items.map((c) => {
        if (c.kind === "comment") {
          return (
            <CommentBox key={c.key ?? `c${c.id}`} login={c.author} avatar={c.avatar} bot={c.bot} association={c.association} at={c.created_at} url={c.url}
              body={md(c.body ?? "")} prAuthor={prAuthor} me={me} minimized={c.minimized} testId="pr-conv-item" kind="comment"
              ask={(c.body ?? "").trim() ? <AskComment canAsk={canAsk} label={`comment by ${c.author ?? "?"}`} onAsk={onAsk} quote={`${c.author ?? "?"} (commented):\n${c.body}`} /> : null} />
          );
        }
        if (c.kind === "review") return review(c);
        if (c.kind === "more") {
          return (
            <div key="more" className="ghc-more" data-testid="pr-timeline-more">
              <span className="ghc-more-count">{c.count} hidden item{c.count === 1 ? "" : "s"}</span>
              <button className="link-btn" disabled={loading} onClick={() => void loadMore()} data-testid="pr-timeline-load">{loading ? "Loading…" : "Load more…"}</button>
            </div>
          );
        }
        return <EventLine key={c.key ?? `${c.kind}${c.created_at}`} it={c} pr={pr} prUrl={pr.url} />;
      })}
    </div>
  );
}

type CheckRow = PrData["pr"]["checks"][number];

/** GitHub's groups of checks in the merge box, in its order. */
const CHECK_GROUPS: [string, string, (s: string) => boolean][] = [
  ["failing", "failing", (s) => STATE_CLASS[s] === "failure" && s !== "CANCELLED"],
  ["cancelled", "cancelled", (s) => s === "CANCELLED"],
  ["pending", "pending", (s) => STATE_CLASS[s] === "pending" && s !== "IN_PROGRESS"],
  ["in-progress", "in progress", (s) => s === "IN_PROGRESS"],
  ["successful", "successful", (s) => STATE_CLASS[s] === "success"],
  ["skipped", "skipped", (s) => !STATE_CLASS[s] || STATE_CLASS[s] === "none"],
];

const took = (a?: string | null, b?: string | null) => {
  const t = a && b ? (Date.parse(b) - Date.parse(a)) / 1000 : NaN;
  if (!(t >= 0)) return "";
  return t < 60 ? `${Math.round(t)}s` : t < 3600 ? `${Math.round(t / 60)}m` : `${Math.floor(t / 3600)}h ${Math.round((t % 3600) / 60)}m`;
};

/** A check's status line, worded as GitHub's merge box words it. */
function checkStatus(c: CheckRow): string {
  if (c.description) return c.description;
  const d = took(c.started_at, c.completed_at);
  switch (c.state) {
    case "SUCCESS": return d ? `Successful in ${d}` : "Successful";
    case "FAILURE": case "ERROR": case "TIMED_OUT": case "STARTUP_FAILURE": return d ? `Failing after ${d}` : "Failing";
    case "CANCELLED": return d ? `Cancelled after ${d}` : "Cancelled";
    case "SKIPPED": return "Skipped";
    case "NEUTRAL": return d ? `Completed in ${d}` : "Neutral";
    case "ACTION_REQUIRED": return "Action required";
    case "IN_PROGRESS": return "In progress — This check has started…";
    case "QUEUED": case "PENDING": case "WAITING": case "REQUESTED": case "EXPECTED": return "Queued — Waiting to run this check…";
    default: return c.state.toLowerCase().replace(/_/g, " ");
  }
}

const MERGE_TEXT: Record<string, [string, string, string]> = {
  MERGE: ["Merge pull request", "Create a merge commit", "All commits from this branch will be added to the base branch via a merge commit."],
  SQUASH: ["Squash and merge", "Squash and merge", "The commits from this branch will be combined into one commit in the base branch."],
  REBASE: ["Rebase and merge", "Rebase and merge", "The commits from this branch will be rebased and added to the base branch."],
};

/** GitHub's merge button: the chosen method, ▾ to choose another, then a confirm step with the commit's title and
 *  message; and "You can also merge this with the command line". */
function MergeButton({ pr, apiBase, enabled, onChanged, onError }: { pr: Pr; apiBase: string; enabled: boolean; onChanged: () => void; onError: (m: string) => void }) {
  const methods = pr.merge_methods?.length ? pr.merge_methods : ["MERGE", "SQUASH", "REBASE"];
  const [method, setMethod] = useState(methods.includes(pr.merge_default ?? "") ? pr.merge_default! : methods[0]);
  const [menu, setMenu] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [cli, setCli] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return;
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setMenu(false); };
    document.addEventListener("mousedown", out);
    return () => document.removeEventListener("mousedown", out);
  }, [menu]);
  const start = () => {
    setTitle(method === "SQUASH" ? `${pr.title} (#${pr.number})` : `Merge pull request #${pr.number} from ${pr.head}`);
    setMessage(method === "MERGE" ? pr.title : "");
    setConfirm(true);
  };
  const merge = async () => {
    setBusy(true);
    try {
      await post(`${apiBase}/merge`, { method, title: method === "REBASE" ? null : title, message: method === "REBASE" ? null : message });
      setConfirm(false);
      onChanged();
      void loadReviews(true);
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const label = MERGE_TEXT[method]?.[0] ?? method;
  return (
    <div className="ghc-mb-merge" data-testid="pr-merge-actions">
      {confirm ? (
        <div className="ghc-mb-confirm" data-testid="pr-merge-confirm">
          {method !== "REBASE" && (
            <>
              <input value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Commit title" data-testid="pr-merge-title" />
              <textarea value={message} onChange={(e) => setMessage(e.target.value)} rows={3} placeholder="Add an optional extended description…" aria-label="Commit message" data-testid="pr-merge-message" />
            </>
          )}
          <div className="ghc-mb-confirm-foot">
            <button className="ghc-btn primary" disabled={busy || (method !== "REBASE" && !title.trim())} onClick={() => void merge()} data-testid="pr-merge-confirm-btn">
              {busy ? "Merging…" : `Confirm ${label.toLowerCase().replace("merge pull request", "merge")}`}
            </button>
            <button className="ghc-btn" disabled={busy} onClick={() => setConfirm(false)}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="ghc-mb-merge-row">
          <div className="ghc-split" ref={box}>
            <button className={`ghc-btn ${enabled ? "primary" : ""}`} disabled={!enabled} onClick={start} data-testid="pr-merge-btn" data-method={method}>{label}</button>
            <button className={`ghc-btn ${enabled ? "primary" : ""} ghc-split-caret`} disabled={!enabled && methods.length < 2} onClick={() => setMenu((v) => !v)}
              aria-label="Select merge method" aria-expanded={menu} data-testid="pr-merge-method"><Octicon name="triangle-down" size={16} /></button>
            {menu && (
              <ul className="ghc-merge-menu" role="menu" data-testid="pr-merge-menu">
                {methods.map((m) => (
                  <li key={m} role="menuitemradio" aria-checked={m === method} onClick={() => { setMethod(m); setMenu(false); }} data-testid="pr-merge-method-item" data-method={m}>
                    <span className="ghc-menu-check">{m === method ? <Octicon name="check" size={16} /> : null}</span>
                    <span><b>{MERGE_TEXT[m]?.[1] ?? m}</b><span className="ghc-mb-sub">{MERGE_TEXT[m]?.[2]}</span></span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <span className="ghc-mb-cli-hint">You can also merge this with the command line. <button className="link-btn ghc-link" onClick={() => setCli((v) => !v)} aria-expanded={cli} data-testid="pr-merge-cli-toggle">View command line instructions.</button></span>
        </div>
      )}
      {cli && (
        <div className="ghc-mb-cli" data-testid="pr-merge-cli">
          <div><b>Check out the branch and test the changes:</b></div>
          <pre>{`gh pr checkout ${pr.number} --repo ${pr.repo}`}</pre>
          <div><b>Merge it {MERGE_TEXT[method] ? `(${MERGE_TEXT[method][1].toLowerCase()})` : ""}:</b></div>
          <pre>{`gh pr merge ${pr.number} --repo ${pr.repo} --${method === "MERGE" ? "merge" : method.toLowerCase()}`}</pre>
        </div>
      )}
    </div>
  );
}

/** GitHub's merge box: reviews, workflows awaiting approval, checks (grouped by state, with Run CI and Ask agent
 *  about failures), whether the branch merges (Ready for review for a draft), and the merge button. */
export function MergeBox({ pr, apiBase, canAsk, onAsk, onChanged, onError }: { pr: Pr; apiBase: string; canAsk: boolean; onAsk: AskFn; onChanged: () => void; onError: (m: string) => void }) {
  const counts = pr.check_counts ?? (() => {
    const c = { failing: 0, successful: 0, skipped: 0, pending: 0, total: pr.checks.length };
    for (const x of pr.checks) {
      const k = STATE_CLASS[x.state];
      if (k === "failure") c.failing++;
      else if (k === "success") c.successful++;
      else if (k === "pending") c.pending++;
      else c.skipped++;
    }
    return c;
  })();
  const [showChecks, setShowChecks] = useState(counts.failing > 0 || counts.pending > 0);
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  const [showReviews, setShowReviews] = useState<string | null>(null);
  const [awaiting, setAwaiting] = useState<{ id: number; name: string | null; url: string | null }[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const open = pr.state === "OPEN";
  useEffect(() => {
    if (!open) return;
    let live = true;
    get<{ runs: { id: number; name: string | null; url: string | null }[] }>(`${apiBase}/workflow-approvals`)
      .then((r) => { if (live) setAwaiting(r.runs); }).catch(() => undefined);
    return () => { live = false; };
  }, [apiBase, open, pr.head_sha]);
  const approveRuns = async () => {
    setBusy("approve");
    try {
      for (const r of awaiting) await post(`${apiBase}/ci`, { action: "approve", run_id: r.id });
      setAwaiting([]);
      window.setTimeout(onChanged, 2500); // GitHub needs a moment to start them
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  const markReady = async () => {
    setBusy("ready");
    try {
      await post(`${apiBase}/state`, { action: "ready" });
      onChanged();
      void loadReviews(true);
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  const approvers = pr.reviews.filter((r) => r.state === "APPROVED");
  const changers = pr.reviews.filter((r) => r.state === "CHANGES_REQUESTED");
  const n = (v: number, one: string, many = `${one}s`) => `${v} ${v === 1 ? one : many}`;
  const review: [string, string, string, string] | null = pr.review_decision === "APPROVED" ? ["check", "success", "Changes approved", `${n(approvers.length, "approving review")} by reviewers with write access.`]
    : pr.review_decision === "CHANGES_REQUESTED" ? ["file-diff", "failure", "Changes requested", `${n(changers.length, "review")} requesting changes by reviewers with write access.`]
    : pr.review_decision === "REVIEW_REQUIRED" && pr.reviews.length ? ["code-review", "none", "Changes reviewed", "No applicable reviews submitted by reviewers with write access."]
    : pr.review_decision === "REVIEW_REQUIRED" ? ["code-review", "pending", "Review required", "At least 1 approving review is required by reviewers with write access."]
    : approvers.length ? ["check", "success", "Approved", `${n(approvers.length, "approving review")}.`] : null;
  const reviewGroups = ([["approved", "check", "success", approvers, n(approvers.length, "approval")],
    ["changes", "file-diff", "failure", changers, n(changers.length, "change request")]] as const).filter((g) => g[3].length > 0);
  const parts = [counts.failing && `${counts.failing} failing`, counts.pending && `${counts.pending} pending`, counts.skipped && `${counts.skipped} skipped`,
    counts.successful && `${counts.successful} successful`].filter(Boolean) as string[];
  const checksLine = parts.length ? `${parts.length > 1 ? `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}` : parts[0]} check${counts.total === 1 ? "" : "s"}` : "";
  const checks: [string, string, string] = counts.total === 0 ? ["dot", "none", "No checks reported on the head commit"]
    : counts.failing ? ["x", "failure", "Some checks were not successful"]
    : counts.pending ? ["dot-fill", "pending", "Some checks haven’t completed yet"] : ["check", "success", "All checks have passed"];
  const merged = pr.state === "MERGED";
  const conflict = pr.mergeable === "CONFLICTING" || pr.merge_state === "DIRTY";
  const mergeRow: [string, string, string, string] = merged ? ["git-merge", "merged", "Pull request successfully merged and closed", "The changes are in the base branch."]
    : pr.state === "CLOSED" ? ["git-pull-request-closed", "failure", "Closed with unmerged commits", "This pull request is closed."]
    : pr.draft ? ["git-pull-request-draft", "none", "This pull request is still a work in progress", "Draft pull requests cannot be merged."]
    : conflict ? ["alert", "failure", "This branch has conflicts that must be resolved", "Resolve the conflicts on GitHub or locally."]
    : pr.merge_state === "BEHIND" ? ["alert", "pending", "This branch is out-of-date with the base branch", "Merge the latest changes from the base branch into this branch."]
    : pr.mergeable === "MERGEABLE" ? ["check", "success", "This branch has no conflicts with the base branch",
      pr.merge_state === "BLOCKED" ? "Merging is blocked until the requirements above are met." : pr.merge_state === "UNSTABLE" ? "Some checks failed, but merging is allowed." : "Merging can be performed automatically."]
    : ["dot", "none", "Checking for the ability to merge automatically…", "GitHub has not computed it yet; ↻ checks again."];
  const canMerge = open && !pr.draft && pr.mergeable === "MERGEABLE" && ["CLEAN", "UNSTABLE", "HAS_HOOKS"].includes(pr.merge_state ?? "");
  const tone = merged ? "merged" : pr.state === "CLOSED" ? "closed" : pr.draft ? "draft" : conflict || counts.failing || pr.review_decision === "CHANGES_REQUESTED" ? "blocked" : "open";
  const row = (testId: string, icon: string, cls: string, title: string, sub: ReactNode, extra?: ReactNode) => (
    <div className="ghc-mb-row" data-testid={testId} data-state={cls}>
      <span className={`ghc-mb-icon ${cls}`}><Octicon name={icon} size={16} /></span>
      <div className="ghc-mb-text"><div className="ghc-mb-title">{title}</div><div className="ghc-mb-sub">{sub}</div></div>
      {extra}
    </div>
  );
  const groups = CHECK_GROUPS.map(([key, word, test]) => [key, word, pr.checks.slice(0, 80).filter((c) => test(c.state))] as const).filter((g) => g[2].length > 0);
  return (
    <div className="ghc-merge" data-testid="pr-merge-box">
      <span className={`ghc-merge-icon ${tone}`}><Octicon name={merged ? "git-merge" : pr.state === "CLOSED" ? "git-pull-request-closed" : pr.draft ? "git-pull-request-draft" : "git-merge"} size={24} /></span>
      <div className="ghc-box ghc-merge-box ghc-caret">
        {review && (
          <div className="ghc-mb-section">
            {row("pr-merge-reviews", review[0], review[1], review[2], review[3], reviewGroups.length > 0 && (
              <button className="icon-btn ghc-mb-chevron" onClick={() => setShowReviews((v) => (v === null ? reviewGroups[0][0] : null))} aria-expanded={showReviews !== null}
                aria-label={showReviews !== null ? "Hide reviews" : "Show reviews"} data-testid="pr-merge-reviews-toggle"><Octicon name={showReviews !== null ? "chevron-up" : "chevron-down"} size={16} /></button>
            ))}
            {reviewGroups.map(([key, icon, cls, list, text]) => (
              <div key={key} className="ghc-mb-sub-row" data-testid="pr-merge-review-group" data-group={key}>
                <button className="ghc-mb-group" onClick={() => setShowReviews((v) => (v === key ? null : key))} aria-expanded={showReviews === key}>
                  <span className={`ghc-ci ${cls}`}><Octicon name={icon} size={16} /></span> {text} <Octicon name={showReviews === key ? "chevron-down" : "chevron-right"} size={12} />
                </button>
                {showReviews === key && (
                  <ul className="ghc-mb-reviewers">
                    {list.map((r, i) => <li key={i}><GhAvatar login={r.author} url={r.avatar} size={20} link /> <GhUser login={r.author} /></li>)}
                  </ul>
                )}
              </div>
            ))}
          </div>
        )}
        {open && awaiting.length > 0 && row("pr-merge-approval", "alert", "pending", `${n(awaiting.length, "workflow")} awaiting approval`,
          <>{awaiting.length === 1 ? "This workflow requires" : "These workflows require"} approval from a maintainer. <a className="ghc-link" href="https://docs.github.com/actions/managing-workflow-runs/approving-workflow-runs-from-public-forks" target="_blank" rel="noreferrer">Learn more about approving workflows.</a></>,
          <button className="ghc-btn ghc-mb-action" disabled={busy !== null} onClick={() => void approveRuns()} title={awaiting.map((r) => r.name).join(", ")} data-testid="pr-approve-workflows">
            {busy === "approve" ? "Approving…" : "Approve workflows to run"}
          </button>)}
        <div className="ghc-mb-section">
          {row("pr-merge-checks", checks[0], checks[1], checks[2], checksLine,
            pr.checks.length > 0 && <button className="icon-btn ghc-mb-chevron" onClick={() => setShowChecks((v) => !v)} aria-expanded={showChecks}
              aria-label={showChecks ? "Hide all checks" : "Show all checks"} title={showChecks ? "Hide all checks" : "Show all checks"} data-testid="pr-checks-toggle">
              <Octicon name={showChecks ? "chevron-up" : "chevron-down"} size={16} /></button>)}
          {showChecks && pr.checks.length > 0 && (
            <div className="ghc-checks-wrap" data-testid="pr-checks-groups">
              {groups.map(([key, word, list]) => (
                <div key={key} className="ghc-check-group" data-testid="pr-check-group" data-group={key}>
                  <button className="ghc-mb-group" onClick={() => setFolded((f) => ({ ...f, [key]: !f[key] }))} aria-expanded={!folded[key]}>
                    {list.length} {word} check{list.length === 1 ? "" : "s"} <Octicon name={folded[key] ? "chevron-right" : "chevron-down"} size={12} />
                  </button>
                  {!folded[key] && (
                    <ul className="ghc-checks pr-checks" data-testid="pr-checks">
                      {list.map((c, i) => {
                        const k = STATE_CLASS[c.state] ?? "none";
                        const ic = k === "success" ? "check" : k === "failure" ? (c.state === "CANCELLED" ? "skip" : "x") : k === "pending" ? "dot-fill" : "skip";
                        const name = c.workflow ? `${c.workflow} / ${c.name}${c.event ? ` (${c.event})` : ""}` : c.name;
                        return (
                          <li key={i} data-state={k}>
                            <span className={`ghc-ci ${k}`} title={c.state.toLowerCase()}><Octicon name={ic} size={16} /></span>
                            {c.logo ? <img className="ghc-check-logo" src={c.logo} alt="" width={20} height={20} /> : <span className="ghc-check-logo" />}
                            <span className="ghc-check-text" title={`${name ?? ""} — ${checkStatus(c)}`}>
                              <span className="ghc-check-name">{name}</span> <span className="ghc-check-state">{checkStatus(c)}</span>
                            </span>
                            {k === "failure" && c.name && <CiAsk apiBase={apiBase} canAsk={canAsk} onAsk={onAsk} checks={[c.name]} label={c.name} compact />}
                            {c.url && <a className="ghc-link ghc-check-details" href={c.url} target="_blank" rel="noreferrer">Details</a>}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              ))}
              {counts.total > pr.checks.length && <div className="ghc-mb-group muted"><a className="ghc-link" href={`${pr.url}/checks`} target="_blank" rel="noreferrer">… {counts.total - pr.checks.length} more checks on GitHub</a></div>}
            </div>
          )}
          <div className="ghc-mb-ci">
            <CiControls apiBase={apiBase} onChanged={onChanged} onError={onError} />
            {counts.failing > 0 && <CiAsk apiBase={apiBase} canAsk={canAsk} onAsk={onAsk} label="all failing checks" />}
          </div>
        </div>
        {row("pr-merge-state", mergeRow[0], mergeRow[1], mergeRow[2], mergeRow[3],
          open && pr.draft && <button className="ghc-btn ghc-mb-action" disabled={busy !== null} onClick={() => void markReady()} data-testid="pr-merge-ready">{busy === "ready" ? "Marking…" : "Ready for review"}</button>)}
        {open && <MergeButton key={pr.head_sha ?? ""} pr={pr} apiBase={apiBase} enabled={canMerge} onChanged={onChanged} onError={onError} />}
      </div>
    </div>
  );
}

/** "Add a comment": Write / Preview, @-mentions, Comment (posted on GitHub at once). */
export function ConvComposer({ repo, apiBase, me, meAvatar, text, setText, busy, onSend }: {
  repo: string; apiBase: string; me: string | null; meAvatar?: string | null; text: string; setText: (v: string) => void; busy: boolean; onSend: () => void;
}) {
  const [tab, setTab] = useState<"write" | "preview">("write");
  const preview = useMemo(() => (tab === "preview" && text.trim() ? renderGithubMarkdown(text, repo) : ""), [tab, text, repo]);
  return (
    <div className="ghc-item ghc-comment ghc-composer" data-testid="pr-conv-composer">
      <GhAvatar login={me} url={meAvatar} size={40} className="ghc-avatar" />
      <div className="ghc-box ghc-caret">
        <div className="ghc-box-head ghc-tabs" role="tablist" aria-label="Comment">
          <button role="tab" aria-selected={tab === "write"} className={tab === "write" ? "on" : ""} onClick={() => setTab("write")} data-testid="pr-conv-write">Write</button>
          <button role="tab" aria-selected={tab === "preview"} className={tab === "preview" ? "on" : ""} onClick={() => setTab("preview")} data-testid="pr-conv-preview-tab">Preview</button>
          <span className="spacer" />
          <span className="muted small">Add a comment</span>
        </div>
        <div className="ghc-compose-body">
          {tab === "write" ? (
            <MentionTextarea apiBase={apiBase} rows={4} value={text} onValue={setText} placeholder={`Add your comment here… (posted on GitHub; ${COMPOSER_HINT})`}
              onKeyDown={(e) => composerKeyDown(e, onSend, setText, () => setText(""))} data-testid="pr-conv-text" />
          ) : preview ? <div className="markdown-body gh-comment-body ghc-preview" dangerouslySetInnerHTML={{ __html: preview }} data-testid="pr-conv-preview" />
            : <div className="muted ghc-preview" data-testid="pr-conv-preview">Nothing to preview</div>}
        </div>
        <div className="ghc-compose-foot">
          <span className="muted small"><Octicon name="comment" size={14} /> Markdown is supported. For line comments and approval use <b>Files</b> and <b>Finish review</b>.</span>
          <span className="spacer" />
          <button className="btn small primary" disabled={busy || !text.trim()} onClick={onSend} data-testid="pr-conv-send">Comment</button>
        </div>
      </div>
    </div>
  );
}

interface Candidate { login: string; name: string | null; source: string; requested?: boolean }

const RV_ICON: Record<string, [string, string, string]> = {
  APPROVED: ["check", "success", "approved"], CHANGES_REQUESTED: ["file-diff", "failure", "requested changes"], COMMENTED: ["comment", "none", "commented"],
  DISMISSED: ["x", "none", "dismissed"], PENDING: ["dot-fill", "pending", "pending"],
};

/** Reviews given and requested; request a review from someone (with suggestions) or cancel a request — on GitHub. */
function Reviewers({ apiBase, reviews, requested, avatars, onChanged, onError }: {
  apiBase: string; reviews: { author: string | null; state: string; avatar?: string | null }[]; requested: string[]; avatars: Record<string, string>;
  onChanged: () => void; onError: (m: string) => void;
}) {
  const [q, setQ] = useState<string | null>(null);
  const [items, setItems] = useState<Candidate[]>([]);
  const [sel, setSel] = useState(0);
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  useEffect(() => {
    if (q === null) return;
    const n = ++seq.current;
    const t = window.setTimeout(() => {
      get<{ candidates: Candidate[] }>(`${apiBase}/reviewer-candidates?q=${encodeURIComponent(q.trim())}`)
        .then((r) => { if (n === seq.current) { setItems(r.candidates); setSel(0); } })
        .catch(() => undefined);
    }, q ? 200 : 0);
    return () => window.clearTimeout(t);
  }, [q, apiBase]);
  const [note, setNote] = useState<string | null>(null);
  const change = async (body: { add?: string[]; remove?: string[] }) => {
    setBusy(true);
    try {
      await post(`${apiBase}/reviewers`, body);
      setNote(body.add?.length ? `Review requested from ${body.add.join(", ")} on GitHub.` : `Request cancelled on GitHub.`);
      onChanged();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const add = (login: string) => {
    setQ(null);
    void change({ add: [login] });
  };
  const remove = async (login: string) => {
    if (!(await confirmAction({ title: `Cancel the review request for ${login}?`, message: "GitHub removes the pending request (their earlier reviews stay).", confirmLabel: "Cancel request" }))) return;
    void change({ remove: [login] });
  };
  const open = items.filter((c) => !c.requested);
  const icon = (state: string) => {
    const [name, cls, label] = RV_ICON[state] ?? ["dot", "none", state.toLowerCase()];
    return <span className={`ghc-rv-state ${cls}`} title={label}><Octicon name={name} size={14} /><span className="ghc-sr"> {label}</span></span>;
  };
  return (
    <section className="ghc-side-section" data-testid="pr-reviewers">
      <h4>Reviewers</h4>
      {reviews.length === 0 && requested.length === 0 && <div className="muted small">No reviews</div>}
      <ul className="ghc-people pr-reviews" data-testid="pr-reviews">
        {reviews.map((r, i) => (
          <li key={i} data-testid="pr-review-item" data-state={r.state}>
            <GhAvatar login={r.author} url={r.avatar} size={20} link /> <GhUser login={r.author} />
            <span className="spacer" />
            {r.author && !requested.includes(r.author) && !r.author.endsWith("[bot]") && (
              <button className="icon-btn small rerequest" disabled={busy} onClick={() => void change({ add: [r.author!] })}
                title={`Re-request review from ${r.author} (GitHub notifies them; e.g. after you addressed their comments)`} aria-label={`Re-request review from ${r.author}`} data-testid="pr-reviewer-rerequest"><Octicon name="sync" size={14} /></button>
            )}
            {r.author && requested.includes(r.author) && (
              <>
                <span className="muted small" data-testid="pr-rerequested">re-requested</span>
                <button className="icon-btn small" disabled={busy} onClick={() => void remove(r.author!)} title={`Cancel the review request for ${r.author}`} aria-label={`Remove ${r.author}`} data-testid="pr-reviewer-remove">×</button>
              </>
            )}
            {icon(r.state)}
          </li>
        ))}
        {requested.filter((x) => !reviews.some((r) => r.author === x)).map((x) => (
          <li key={x} data-testid="pr-requested">
            <GhAvatar login={x} url={avatars[x]} size={20} link /> <GhUser login={x} />
            <span className="spacer" />
            <button className="icon-btn small" disabled={busy} onClick={() => void remove(x)} title={`Cancel the review request for ${x}`} aria-label={`Remove ${x}`} data-testid="pr-reviewer-remove">×</button>
            <span className="ghc-rv-state pending" title="Awaiting requested review"><Octicon name="dot-fill" size={14} /><span className="ghc-sr"> awaiting review</span></span>
          </li>
        ))}
      </ul>
      {note && <div className="muted small" data-testid="pr-reviewer-note">{note}</div>}
      {q === null ? (
        <button className="link-btn small" onClick={() => setQ("")} data-testid="pr-reviewer-add">+ Request a review…</button>
      ) : (
        <span className="mention-wrap">
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or login" data-testid="pr-reviewer-input"
            onBlur={() => window.setTimeout(() => setQ(null), 200)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setQ(null);
              else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setSel((i) => (open.length ? (i + (e.key === "ArrowDown" ? 1 : open.length - 1)) % open.length : 0)); }
              else if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); const c = open[sel]; if (c) add(c.login); else if (/^[\w.-]+$/.test(q.trim())) add(q.trim()); }
            }} />
          {open.length > 0 && (
            <ul className="mention-list" role="listbox" data-testid="pr-reviewer-list">
              {open.map((c, i) => (
                <li key={c.login} role="option" aria-selected={i === sel} className={i === sel ? "on" : ""} onMouseDown={(e) => { e.preventDefault(); add(c.login); }} onMouseEnter={() => setSel(i)} data-testid="pr-reviewer-item">
                  <b>{c.login}</b>{c.name ? <span className="muted"> {c.name}</span> : null}{c.source !== "repository" ? <span className="muted small"> · {c.source}</span> : null}
                </li>
              ))}
            </ul>
          )}
        </span>
      )}
    </section>
  );
}

interface MenuItem { key: string; label: string; sub?: string | null; color?: string | null }

/** A side-column heading with GitHub's ⚙ menu: a filter box and a check list; a click adds or removes the item on
 *  GitHub at once. `load` gives the items matching the filter (the selected ones are listed first). */
function SideMenu({ title, testid, selected, load, apply, children }: {
  title: string; testid: string; selected: MenuItem[]; load: (q: string) => Promise<MenuItem[]>;
  apply: (key: string, on: boolean) => Promise<boolean>; children: ReactNode;
}) {
  const [q, setQ] = useState<string | null>(null);
  const [items, setItems] = useState<MenuItem[]>([]);
  const [sel, setSel] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const seq = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (q === null) return;
    const n = ++seq.current;
    const t = window.setTimeout(() => {
      load(q.trim()).then((r) => { if (n === seq.current) { setItems(r); setSel(0); } }).catch(() => undefined);
    }, q ? 200 : 0);
    return () => window.clearTimeout(t);
  }, [q, load]);
  useEffect(() => {
    if (q === null) return;
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setQ(null); };
    document.addEventListener("mousedown", out);
    return () => document.removeEventListener("mousedown", out);
  }, [q]);
  const [over, setOver] = useState<Record<string, boolean>>({}); // changed here, until the PR is reloaded
  const selKeys = selected.map((s) => s.key.toLowerCase()).join("\n");
  useEffect(() => setOver({}), [selKeys]);
  const was = new Set(selKeys ? selKeys.split("\n") : []);
  const on = new Set([...was].filter((k) => over[k] !== false));
  Object.entries(over).forEach(([k, v]) => { if (v) on.add(k); });
  const ql = (q ?? "").trim().toLowerCase();
  const match = (x: MenuItem) => !ql || `${x.label} ${x.sub ?? ""}`.toLowerCase().includes(ql); // (also while the search runs)
  const shown = [...selected.filter(match), ...items.filter((x) => !was.has(x.key.toLowerCase()) && match(x))];
  const toggle = async (x: MenuItem) => {
    const k = x.key.toLowerCase();
    const want = !on.has(k);
    setBusy(x.key);
    try { if (await apply(x.key, want)) setOver((o) => ({ ...o, [k]: want })); } finally { setBusy(null); }
  };
  return (
    <section className="ghc-side-section" data-testid={testid}>
      <div className="ghc-side-head" ref={box}>
        <h4>{title}</h4>
        <button className="icon-btn small" onClick={() => setQ(q === null ? "" : null)} title={`Edit ${title.toLowerCase()}`} aria-label={`Edit ${title.toLowerCase()}`}
          aria-expanded={q !== null} data-testid={`${testid}-edit`}><Octicon name="gear" size={14} /></button>
        {q !== null && (
          <div className="ghc-side-menu" data-testid={`${testid}-menu`}>
            <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setSel(0); }} placeholder="Filter" data-testid={`${testid}-filter`}
              onKeyDown={(e) => {
                if (e.key === "Escape") setQ(null);
                else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setSel((i) => (shown.length ? (i + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length : 0)); }
                else if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); const c = shown[sel]; if (c && !busy) void toggle(c); }
              }} />
            <ul role="listbox" aria-multiselectable="true">
              {shown.map((x, i) => (
                <li key={x.key} role="option" aria-selected={on.has(x.key.toLowerCase())} className={i === sel ? "on" : ""} data-testid={`${testid}-item`}
                  onMouseEnter={() => setSel(i)} onMouseDown={(e) => { e.preventDefault(); if (!busy) void toggle(x); }}>
                  <span className="ghc-menu-check">{busy === x.key ? "…" : on.has(x.key.toLowerCase()) ? <Octicon name="check" size={14} /> : null}</span>
                  {x.color !== undefined && <span className="ghc-menu-dot" style={{ background: `#${(x.color || "ededed").replace(/^#/, "")}` }} />}
                  <span className="ghc-menu-text"><b>{x.label}</b>{x.sub ? <span className="muted small"> {x.sub}</span> : null}</span>
                </li>
              ))}
              {shown.length === 0 && <li className="muted small">Nothing matches</li>}
            </ul>
          </div>
        )}
      </div>
      {children}
    </section>
  );
}

/** The side column, in GitHub's order: Reviewers, Assignees, Labels, Milestone, Development, Participants (then the
 * app's own sections, given as children). */
export function PrSidebar({ pr, details, apiBase, onChanged, onError, children }: {
  pr: Pr; details: ConvDetails | undefined; apiBase: string; onChanged: () => void; onError: (m: string) => void; children?: ReactNode;
}) {
  const loadPeople = useCallback((q: string) => get<{ candidates: { login: string; name: string | null; me: boolean }[] }>(`${apiBase}/assignee-candidates?q=${encodeURIComponent(q)}`)
    .then((r) => r.candidates.map((c) => ({ key: c.login, label: c.login, sub: c.me ? "(you)" : c.name }))), [apiBase]);
  const loadLabels = useCallback((q: string) => get<{ labels: { name: string; color: string | null; description: string | null }[] }>(`${apiBase}/label-candidates?q=${encodeURIComponent(q)}`)
    .then((r) => r.labels.map((l) => ({ key: l.name, label: l.name, sub: l.description, color: l.color }))), [apiBase]);
  const change = (what: "assignees" | "labels") => async (key: string, on: boolean) => {
    try {
      await post(`${apiBase}/${what}`, on ? { add: [key] } : { remove: [key] });
      onChanged();
      return true;
    } catch (e) {
      onError((e as ApiError).message);
      return false;
    }
  };
  return (
    <div className="ghc-side">
      <Reviewers apiBase={apiBase} reviews={pr.reviews} requested={pr.requested.filter(Boolean) as string[]} avatars={pr.avatars ?? {}} onChanged={onChanged} onError={onError} />
      <SideMenu title="Assignees" testid="pr-assignees" selected={(details?.assignees ?? []).map((a) => ({ key: a.login, label: a.login }))}
        load={loadPeople} apply={change("assignees")}>
        {!details?.assignees.length ? <div className="muted small">No one assigned</div> : (
          <ul className="ghc-people">{details.assignees.map((a) => <li key={a.login}><GhAvatar login={a.login} url={a.avatar} size={20} link /> <GhUser login={a.login} /></li>)}</ul>
        )}
      </SideMenu>
      <SideMenu title="Labels" testid="pr-labels" selected={pr.labels.map((l) => ({ key: l.name, label: l.name, color: l.color }))}
        load={loadLabels} apply={change("labels")}>
        {pr.labels.length === 0 ? <div className="muted small">None yet</div> : <div className="ghc-chips">{pr.labels.map((l) => <LabelChip key={l.name} l={l} />)}</div>}
      </SideMenu>
      <section className="ghc-side-section" data-testid="pr-milestone">
        <h4>Milestone</h4>
        {details?.milestone ? <a className="small ghc-milestone" href={details.milestone.url ?? undefined} target="_blank" rel="noreferrer"><Octicon name="milestone" size={14} /> {details.milestone.title}</a>
          : <div className="muted small">No milestone</div>}
      </section>
      <section className="ghc-side-section" data-testid="pr-development">
        <h4>Development</h4>
        {details?.closing.length ? (
          <>
            <div className="muted small">Successfully merging this pull request may close these issues.</div>
            <ul className="ghc-dev">{details.closing.map((s) => <li key={`${s.repo}#${s.number}`}><SubjectLink s={s} /></li>)}</ul>
          </>
        ) : <div className="muted small">No linked issues</div>}
      </section>
      {details && details.participants.total > 0 && (
        <section className="ghc-side-section" data-testid="pr-participants">
          <h4>{details.participants.total} participant{details.participants.total === 1 ? "" : "s"}</h4>
          <div className="ghc-participants">{details.participants.people.map((u) => <GhAvatar key={u.login} login={u.login} url={u.avatar} size={26} link />)}</div>
        </section>
      )}
      {children}
    </div>
  );
}

interface CiFailure { name: string; conclusion: string; url: string | null; log_path: string | null; lines: number; excerpt: string | null; error: string | null }

/** Ask the agent about failing CI: the server downloads the failing jobs' logs first, so the agent can read them. */
export function CiAsk({ apiBase, canAsk, onAsk, checks, label, compact = false }: {
  apiBase: string; canAsk: boolean; onAsk: AskFn; checks?: string[]; label: string; compact?: boolean;
}) {
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const pics = useComposerInputs();
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const close = () => { setText(null); pics.clear(); }; // (Cancel / Escape: the note and its inputs go)
  const send = async () => {
    if (pics.busy) return;
    setBusy("Downloading the CI logs…");
    setErr(null);
    try {
      const r = await post<{ failures: CiFailure[]; total_failed: number; logs_dir: string }>(`${apiBase}/ci-failures`, { checks: checks ?? null });
      if (!r.failures.length) throw new ApiError(404, "NO_FAILURES", "no failing check found (it may have been re-run)", {});
      const quote = [
        `CI failures of this PR (${r.total_failed} failing${r.failures.length < r.total_failed ? `; ${r.failures.length} downloaded` : ""}). Full logs are saved on the server; read them (search for "##[error]", "FAILED", "Traceback").`,
        ...r.failures.map((f) => [
          `### ${f.name} — ${f.conclusion}`, f.url ? `Link: ${f.url}` : "",
          f.log_path ? `Full log (${f.lines} lines): ${f.log_path}` : `No log: ${f.error ?? "not available"}`,
          f.excerpt ? "Excerpt (the output leading to the error):\n" + f.excerpt : "",
        ].filter(Boolean).join("\n")),
      ].join("\n\n");
      setBusy("Asking the agent…");
      const q = (text ?? "").trim() || "Investigate these CI failures.";
      await onAsk(quote.slice(0, 20000), `CI: ${label}`, `${q}\n\nRead the full CI logs listed above, find the root cause of each failure, and say whether it is caused by this PR (point at the change), a flaky or known issue, or the CI infrastructure; suggest a fix or a re-run.`, pics.items, askFormat);
      setText(null);
      pics.clear();
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  if (text === null) {
    return (
      <button className={`link-btn small ${compact ? "ci-ask-compact" : ""}`} disabled={!canAsk} onClick={() => setText("")}
        title={canAsk ? `Ask the agent about the CI failure${checks ? ` of ${label}` : "s"}: it reads the logs and investigates` : "Choose the agent's wiki first"} data-testid={compact ? "pr-ci-ask-one" : "pr-ci-ask"}>
        {compact ? "Ask" : "Ask agent about the failures…"}
      </button>
    );
  }
  return (
    <div className="gh-reply-box ci-ask-box" data-testid="pr-ci-ask-box">
      <ComposerInputs pics={pics} />
      <textarea autoFocus rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Optional: what to look at, e.g. "only the XPU jobs" (${COMPOSER_HINT}; ${INPUTS_HINT})`} onKeyDown={(e) => composerKeyDown(e, () => void send(), setText, close)} data-testid="pr-ci-ask-text" />
      {err && <div className="small del" role="alert" data-testid="pr-ci-ask-error">{err}</div>}
      <div className="row">
        <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
        <button className="btn small primary" disabled={!!busy || pics.busy} onClick={() => void send()} data-testid="pr-ci-ask-send">{busy ?? "Investigate"}</button>
        <button className="btn small" onClick={close} data-testid="ask-cancel">Cancel</button>
      </div>
    </div>
  );
}

interface CiRun { id: number; name: string; status: string; conclusion: string | null; url: string | null; attempt: number; event: string }
interface CiInfo { head_sha: string; head: string; runs: CiRun[]; workflows: { id: number; name: string; path: string }[]; ciflow_labels: string[]; ciflow_on: string[] }

/** Trigger CI on GitHub: re-run (failed jobs or all) / cancel the PR's workflow runs, ciflow/* labels, manual workflows. */
export function CiControls({ apiBase, onChanged, onError }: { apiBase: string; onChanged: () => void; onError: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<CiInfo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [wf, setWf] = useState<number | "">("");
  const load = async () => {
    try {
      setInfo(await get<CiInfo>(`${apiBase}/workflows`));
    } catch (e) {
      onError((e as ApiError).message);
    }
  };
  useEffect(() => { if (open) void load(); }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = async (key: string, body: Record<string, unknown>, done: string) => {
    if (body.action === "cancel" && !(await confirmAction({ title: "Cancel this workflow run?", message: "Its running jobs stop on GitHub.", confirmLabel: "Cancel run" }))) return;
    setBusy(key);
    try {
      await post(`${apiBase}/ci`, body);
      setNote(done);
      window.setTimeout(() => { void load(); onChanged(); }, 2500); // GitHub needs a moment to show the new state
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  };
  if (!open) return <button className="link-btn small" onClick={() => setOpen(true)} data-testid="pr-ci-open">▶ Run CI…</button>;
  return (
    <div className="pr-ci-box" data-testid="pr-ci-box">
      <div className="row"><b className="small">Run CI</b><span className="spacer" /><button className="icon-btn small" onClick={() => setOpen(false)} aria-label="Close">×</button></div>
      {!info && <div className="muted small">Loading…</div>}
      {note && <div className="muted small" data-testid="pr-ci-note">{note}</div>}
      {info && info.ciflow_labels.length > 0 && (
        <div className="small">
          <div className="muted">ciflow labels (adding one starts those workflows):</div>
          <div className="pr-ciflow">
            {info.ciflow_labels.map((lb) => {
              const on = info.ciflow_on.includes(lb);
              return (
                <label key={lb} className="pr-ciflow-item">
                  <input type="checkbox" checked={on} disabled={busy !== null} data-testid="pr-ciflow" data-label={lb}
                    onChange={() => void act(lb, { action: on ? "unlabel" : "label", label: lb }, on ? `Removed ${lb}.` : `Added ${lb}: its workflows start on GitHub.`)} /> {lb.replace("ciflow/", "")}
                </label>
              );
            })}
          </div>
        </div>
      )}
      {info && (
        <ul className="pr-ci-runs small" data-testid="pr-ci-runs">
          {info.runs.length === 0 && <li className="muted">No workflow runs for the head commit.</li>}
          {info.runs.map((r) => {
            const running = r.status !== "completed";
            const failed = ["failure", "timed_out", "cancelled", "startup_failure"].includes(r.conclusion ?? "");
            return (
              <li key={r.id} data-testid="pr-ci-run" data-name={r.name}>
                <span className={`ci-dot ${running ? "pending" : failed ? "failure" : r.conclusion === "success" ? "success" : "none"}`} />{" "}
                {r.url ? <a href={r.url} target="_blank" rel="noreferrer">{r.name}</a> : r.name}
                <span className="muted"> · {running ? r.status.replace("_", " ") : r.conclusion}{r.attempt > 1 ? ` · attempt ${r.attempt}` : ""}</span>{" "}
                {failed && <button className="link-btn small" disabled={busy !== null} onClick={() => void act(`f${r.id}`, { action: "rerun_failed", run_id: r.id }, `Re-running the failed jobs of ${r.name}.`)} data-testid="pr-ci-rerun-failed">re-run failed</button>}{" "}
                {!running && <button className="link-btn small" disabled={busy !== null} onClick={() => void act(`a${r.id}`, { action: "rerun", run_id: r.id }, `Re-running ${r.name}.`)} data-testid="pr-ci-rerun">re-run all</button>}
                {running && <button className="link-btn small danger" disabled={busy !== null} onClick={() => void act(`c${r.id}`, { action: "cancel", run_id: r.id }, `Cancelling ${r.name}.`)} data-testid="pr-ci-cancel">cancel</button>}
              </li>
            );
          })}
        </ul>
      )}
      {info && info.workflows.length > 0 && (
        <div className="row small">
          <select value={wf} onChange={(e) => setWf(e.target.value ? Number(e.target.value) : "")} data-testid="pr-ci-workflow" aria-label="Workflow">
            <option value="">Start a workflow by hand…</option>
            {info.workflows.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
          <button className="btn small" disabled={!wf || busy !== null} onClick={() => wf && void act("d", { action: "dispatch", workflow_id: wf }, `Started on ${info.head}.`)}
            title={`Runs on the PR's branch ${info.head} (workflows with a manual trigger only)`} data-testid="pr-ci-dispatch">Run on {info.head}</button>
        </div>
      )}
    </div>
  );
}
