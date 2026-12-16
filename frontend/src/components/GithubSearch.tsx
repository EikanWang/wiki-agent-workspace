import { ReactNode, useRef, useState } from "react";
import { ApiError, get } from "../api";
import GhUser from "./GhUser";
import type { ReviewPR } from "./ReviewsPanel";

export type FoundPr = ReviewPR & { kind: "pr" };
/** An issue a GitHub search found: as in the Issues list, without a level. */
export interface FoundIssue {
  kind: "issue" | "rfc"; repo: string; number: number; title: string; url: string; state: string; author: string | null;
  updated_at: string; labels: { name: string; color: string | null }[]; comments: number;
  xpu: boolean; related: string[]; assigned: boolean; why: string[];
}
export type Found = FoundPr | FoundIssue;
type SearchState = "open" | "closed" | "all";
type SearchKind = "all" | "pr" | "issue";

export const ago = (iso: string) => {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  return s < 3600 ? `${Math.max(1, Math.round(s / 60))}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`;
};

/** A search of pull requests and issues on GitHub (the box of Reviews and of PR Development; shown by githubSearchBox). */
export function useGithubSearch() {
  const [text, setText] = useState<string | null>(null); // null: the box is closed
  const [state, setState] = useState<SearchState>("open");
  const [kind, setKind] = useState<SearchKind>("all");
  const [results, setResults] = useState<{ items: Found[]; total: number; query: string } | null>(null);
  const [searching, setSearching] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const seq = useRef(0);
  const run = async (st = state, k = kind) => {
    if (!text?.trim()) return;
    const n = ++seq.current;
    setSearching(true);
    setErr(null);
    try {
      const r = await get<{ items: Found[]; total: number; query: string }>(`/github/search?${new URLSearchParams({ q: text.trim(), state: st, kind: k })}`);
      if (n === seq.current) setResults(r);
    } catch (e) {
      if (n === seq.current) setErr((e as ApiError).message);
    } finally {
      if (n === seq.current) setSearching(false);
    }
  };
  const close = () => { seq.current++; setText(null); setResults(null); setErr(null); setSearching(false); };
  return { text, setText, state, setState, kind, setKind, results, searching, err, run, close };
}
export type GithubSearch = ReturnType<typeof useGithubSearch>;

/** The search box and what it found (`id` prefixes the test ids). Called while its owner renders, so the owner's
 *  rows are made in the order shown. `pr` gives a pull request's row; an issue's row opens the issue. */
export function githubSearchBox(s: GithubSearch, o: { id: string; pr: (p: FoundPr) => ReactNode; onOpenIssue: (i: FoundIssue) => void; indent?: boolean;
  /** false: the caller shows its own button that opens the search (s.setText("")); nothing is shown while it is closed */
  opener?: boolean }) {
  const what = s.kind === "pr" ? "PRs" : s.kind === "issue" ? "issues" : "PRs and issues";
  if (s.text === null && o.opener === false) return null;
  return (
    <div className="reviews-search">
      {s.text === null ? (
        <button className="link-btn small" onClick={() => s.setText("")} data-testid={`${o.id}-search-open`}>🔍 Search pull requests and issues on GitHub…</button>
      ) : (
        <>
          <div className="reviews-row">
            <input autoFocus className="reviews-filter" value={s.text} onChange={(e) => s.setText(e.target.value)} placeholder="xpu repo:pytorch/pytorch · author:me · owner/repo#123 · a PR or issue link"
              title="GitHub's search syntax; pull requests and issues are found (is:pr or is:issue in the text decides)"
              onKeyDown={(e) => { if (e.key === "Enter") void s.run(); if (e.key === "Escape") s.close(); }} data-testid={`${o.id}-search`} />
            <button className="icon-btn small" onClick={s.close} aria-label="Close search">×</button>
          </div>
          <div className="reviews-row reviews-search-opts">
            <select value={s.kind} onChange={(e) => { const k = e.target.value as SearchKind; s.setKind(k); void s.run(s.state, k); }} aria-label="Pull requests or issues" data-testid={`${o.id}-search-kind`}>
              <option value="all">PRs and issues</option>
              <option value="pr">Pull requests</option>
              <option value="issue">Issues</option>
            </select>
            <select value={s.state} onChange={(e) => { const st = e.target.value as SearchState; s.setState(st); void s.run(st); }} aria-label="State" data-testid={`${o.id}-search-state`}>
              <option value="open">Open</option>
              <option value="closed">Closed / merged</option>
              <option value="all">All</option>
            </select>
            <span className="spacer" />
            {s.searching && <span className="muted small">Searching…</span>}
          </div>
          {s.err && <div className="tree-error small">{s.err}</div>}
          {s.results && (
            <div className="reviews-results" data-testid={`${o.id}-results`}>
              <div className="muted small">{s.results.items.length} of {s.results.total} · <code>{s.results.query}</code></div>
              {s.results.items.map((x) => (x.kind === "pr" ? o.pr(x) : <FoundIssueRow key={`${x.repo}#${x.number}`} i={x} indent={o.indent} onOpen={o.onOpenIssue} />))}
              {s.results.items.length === 0 && <div className="muted small">Nothing found{s.state === "open" ? ` among open ${what} (choose Closed / merged to include those)` : ""}.</div>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function FoundIssueRow({ i, indent, onOpen }: { i: FoundIssue; indent?: boolean; onOpen: (i: FoundIssue) => void }) {
  const open = i.state === "OPEN";
  return (
    <button className={`review-pr ${open ? "" : "draft"}`} onClick={() => onOpen(i)}
      title={`${i.repo}#${i.number}\n${i.title}${i.why.length ? `\n${i.why.join("; ")}` : ""}\nOpens the issue in a tab`}
      data-testid="found-issue" data-number={i.number} data-repo={i.repo} data-kind={i.kind} data-state={i.state.toLowerCase()}>
      {indent && <span className="review-check-space" />}
      <span className={`ci-dot ${i.kind === "rfc" ? "pending" : "none"}`} aria-hidden />
      <span className="review-pr-main">
        <span className="review-pr-title">
          <span className="git-badge" data-testid="found-issue-kind">{i.kind === "rfc" ? "RFC" : "issue"}</span>{" "}
          {!open && <><span className="pr-status closed">Closed</span>{" "}</>}{i.title}
        </span>
        <span className="review-pr-meta muted small">
          {i.repo}#{i.number} · <GhUser login={i.author} bold={false} inButton /> · {ago(i.updated_at)} · 💬 {i.comments}
          {i.xpu && <span className="git-badge review-todo" title={i.why.join("; ")}> XPU</span>}
          {!i.xpu && i.related.length > 0 && <span className="git-badge" title={`Mentions ${i.related.join(", ")}`}> related: {i.related.slice(0, 2).join(", ")}</span>}
          {i.assigned && <span className="git-badge" title="Assigned to you"> assigned</span>}
          {i.labels.slice(0, 2).map((l) => (
            <span key={l.name} className="review-label" style={l.color ? { borderColor: `#${l.color}` } : undefined}>{l.name}</span>
          ))}
        </span>
      </span>
    </button>
  );
}
