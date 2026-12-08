import { Fragment, createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ACTION_LABEL, Action, STATUS_LABEL, Status } from "./AgentFindings";
import { AnswerFormat, ApiError, del, get, patch, post } from "../api";
import { useConversationFormat } from "../answerFormat";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { writeClipboard } from "../clipboard";
import { CopyLinesButton, linesText, sideOf, useCopyLines } from "../diffCopy";
import { renderGithubMarkdown } from "../markdown";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import MentionTextarea from "./MentionTextarea";
import GhUser from "./GhUser";
import { loadReviews } from "./ReviewsPanel";
import { Line, SplitCols, UnifiedCols, buildSplitRows, numColStyle, parseUnified } from "./DiffReview";
import { DISCARD_REASONS, TeachBox } from "./ReviewLearning";
import { PASTE_HINT, PictureStrip, picturesOnly, usePictures } from "./Pictures";
import { defClick } from "./DefinitionPeek";

/** A review thread on GitHub (line or whole-file), with all its comments. */
export interface GhThread {
  id: string; resolved: boolean; outdated: boolean; resolved_by: string | null; path: string; line: number | null; original_line: number | null;
  start_line: number | null; side: "LEFT" | "RIGHT"; start_side: string | null; subject: "LINE" | "FILE"; total: number; diff_hunk: string | null;
  comments: { id: number; author: string | null; body: string; created_at: string | null; url: string | null; avatar?: string | null; association?: string | null }[];
}
/** A comment written here, published with the next review. */
export interface GhDraft {
  id: string; path: string; subject: "line" | "file" | "pr"; side: "LEFT" | "RIGHT"; line: number; start_side: string | null; start_line: number | null; line_text: string; body: string;
  /** agent: suggested by an agent review; published only once applied (decision accepted) */
  origin?: "user" | "agent"; decision?: "accepted" | "proposed" | "discarded"; thread_id?: string | null;
  /** the evidence-linked finding the agent comment reports (its details open from the comment) */
  finding?: string | null;
  /** the same comment in the other comment styles (written by the agent; structured also from its finding) */
  styles?: Partial<Record<CommentStyle, string>>;
  /** the style chosen for this comment; null: the PR tab's global style */
  style?: CommentStyle | null;
  /** that finding's judgment in its latest round (shown next to the comment, not posted) */
  finding_info?: { action: Action; status: Status; state: "open" | "resolved"; round: string } | null;
  /** review learning: what the agent first wrote (edited: you changed it), why you discarded it, its severity */
  original_body?: string | null; edited?: boolean; discard_reason?: string | null; severity?: "blocker" | "major" | "minor" | "nit" | null; category?: string | null;
}
export interface PrFile { path: string; previous_path: string | null; status: string; additions: number; deletions: number; unified: string; binary_or_large: boolean; viewed: "VIEWED" | "UNVIEWED" | "DISMISSED" }

type Sel = { from: number; to: number }; // indices into the parsed lines, inclusive

const EXPAND_STEP = 20; // lines per click, as on GitHub
const TRAILING = -1; // the gap after the last hunk (its end is known once the file is loaded)
const ALL: Record<number, { top: number; bottom: number }> = new Proxy({}, { get: () => ({ top: Number.MAX_SAFE_INTEGER, bottom: 0 }) });
/** Hidden lines before hunk `k` (new-file line numbers from..to; old = new + delta), or after the last one. */
export interface Gap { k: number; from: number; to: number; delta: number }

/**
 * The diff's lines with the revealed parts of each gap inserted (context lines from the file at the PR's head).
 * Each gap's expander takes the place of the hunk header that follows it; a fully revealed gap has none.
 */
export function expandLines(base: Line[], content: string[] | null, reveal: Record<number, { top: number; bottom: number }>, trailing = true): { lines: Line[]; expanders: Map<number, Gap> } {
  const out: Line[] = [];
  const expanders = new Map<number, Gap>();
  let k = 0;
  let newEnd = 1;
  let oldEnd = 1;
  const ctx = (n: number, delta: number): Line => ({ kind: "ctx", text: content![n - 1] ?? "", raw: " " + (content![n - 1] ?? ""), oldNo: n + delta, newNo: n, hunkIndex: -1, expanded: true });
  const gap = (g: Gap, header: Line | null) => {
    const r = reveal[g.k] ?? { top: 0, bottom: 0 };
    const to = g.k === TRAILING ? (content ? content.length : Number.MAX_SAFE_INTEGER) : g.to;
    const len = Math.max(0, to - g.from + 1);
    const top = content ? Math.min(r.top, len) : 0;
    const bottom = content ? Math.min(r.bottom, len - top) : 0;
    for (let n = g.from; n < g.from + top; n++) out.push(ctx(n, g.delta));
    const rest = len - top - bottom;
    if (rest > 0) {
      const marker: Line = header ?? { kind: "hunk", text: "", raw: "", oldNo: null, newNo: null, hunkIndex: -1 };
      expanders.set(out.length, { k: g.k, from: g.from + top, to: g.k === TRAILING ? to : to - bottom, delta: g.delta });
      out.push(marker);
    } else if (header && len === 0) out.push(header); // nothing hidden here: the plain hunk header
    for (let n = to - bottom + 1; n <= to; n++) out.push(ctx(n, g.delta));
  };
  for (const ln of base) {
    if (ln.kind === "hunk") {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(ln.raw);
      const oldStart = m ? Number(m[1]) : oldEnd;
      const newStart = m ? Number(m[2]) : newEnd;
      gap({ k, from: k === 0 ? 1 : newEnd, to: newStart - 1, delta: oldStart - newStart }, ln);
      k++;
      newEnd = newStart;
      oldEnd = oldStart;
      continue;
    }
    if (ln.kind === "add" || ln.kind === "ctx") newEnd = (ln.newNo ?? newEnd) + 1;
    if (ln.kind === "del" || ln.kind === "ctx") oldEnd = (ln.oldNo ?? oldEnd) + 1;
    out.push(ln);
  }
  if (k > 0 && trailing) gap({ k: TRAILING, from: newEnd, to: 0, delta: oldEnd - newEnd }, null);
  return { lines: out, expanders };
}

const side = (ln: Line): "LEFT" | "RIGHT" => (ln.kind === "del" ? "LEFT" : "RIGHT");
const lineNo = (ln: Line): number => (ln.kind === "del" ? ln.oldNo! : ln.newNo!);
/** owner/name of the PR an API base (/github/pr/{owner}/{repo}/{n}) belongs to: `#123` links point there */
const repoOf = (apiBase: string) => apiBase.split("/").slice(3, 5).join("/");
const md = (s: string, apiBase: string) => renderGithubMarkdown(s, repoOf(apiBase));
const ago = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "");

/**
 * One changed file of a pull request, GitHub-style: unified or side-by-side; click a line (drag / shift-click for
 * several) to write a review comment (published later with the review) or to ask the agent about those lines;
 * existing GitHub threads are shown at their lines and can be replied to.
 */
export function PrFileDiff({ file, layout, threads, drafts, apiBase, canAsk, collapsedDefault, onChanged, onAsk, onError, onViewed, onDefinition, onFinding }: {
  file: PrFile;
  layout: "unified" | "split";
  threads: GhThread[];
  onViewed: (viewed: boolean) => Promise<void>;
  drafts: GhDraft[];
  apiBase: string; // /github/pr/{owner}/{repo}/{n}
  canAsk: boolean;
  collapsedDefault: boolean;
  onChanged: () => Promise<void>;
  onAsk: (quote: string, label: string, question: string, images?: string[], format?: AnswerFormat) => Promise<void>;
  onError: (m: string) => void;
  /** Ctrl/⌘-click on a name in the code: go to its definition */
  onDefinition?: (symbol: string, path: string) => void;
  /** Details on an agent comment: open the finding it reports */
  onFinding?: (finding: string, from: HTMLElement) => void;
}) {
  const [collapsed, setCollapsed] = useState(collapsedDefault || file.viewed === "VIEWED");
  useEffect(() => { if (file.viewed === "VIEWED") setCollapsed(true); }, [file.viewed]);
  const [fileComposer, setFileComposer] = useState(false);
  const [fileText, setFileText] = useState("");
  const filePics = usePictures();
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const base = useMemo(() => parseUnified(file.unified).lines, [file.unified]);
  // expanding context, as on GitHub: the file at the PR's head fills the gaps between (and around) the hunks
  const [content, setContent] = useState<string[] | null>(null);
  const [reveal, setReveal] = useState<Record<number, { top: number; bottom: number }>>({});
  const [loadingContent, setLoadingContent] = useState(false);
  const [copied, setCopied] = useState(false);
  const canExpand = !file.binary_or_large && !["added", "removed"].includes(file.status);
  const { lines, expanders } = useMemo(() => expandLines(base, content, reveal, canExpand), [base, content, reveal, canExpand]);
  const fullyExpanded = !!content && expanders.size === 0;
  const loadContent = async (): Promise<string[] | null> => {
    if (content) return content;
    setLoadingContent(true);
    try {
      const r = await get<{ lines: string[] }>(`${apiBase}/file?path=${encodeURIComponent(file.path)}`);
      setContent(r.lines);
      return r.lines;
    } catch (e) {
      onError((e as ApiError).message);
      return null;
    } finally {
      setLoadingContent(false);
    }
  };
  const expand = async (g: Gap, how: "up" | "down" | "all") => {
    const c = await loadContent();
    if (!c) return;
    setReveal((r) => {
      const cur = r[g.k] ?? { top: 0, bottom: 0 };
      const to = g.k === TRAILING ? c.length : g.to;
      const remaining = Math.max(0, to - g.from + 1);
      if (how === "all" || remaining <= EXPAND_STEP) return { ...r, [g.k]: { top: cur.top + remaining, bottom: cur.bottom } };
      return { ...r, [g.k]: how === "down" ? { ...cur, top: cur.top + EXPAND_STEP } : { ...cur, bottom: cur.bottom + EXPAND_STEP } };
    });
  };
  const expandAll = async () => {
    const c = await loadContent();
    if (c) setReveal(ALL);
  };
  const rows = useMemo(() => (layout === "split" ? buildSplitRows(lines) : []), [layout, lines]);
  const [sel, setSel] = useState<Sel | null>(null);
  const [composer, setComposer] = useState<Sel | null>(null);
  // expanding inserts lines: keep a selection / an open composer on the same lines
  const prevLines = useRef(lines);
  useEffect(() => {
    const prev = prevLines.current;
    prevLines.current = lines;
    if (prev === lines) return;
    const map = (x: Sel | null) => {
      if (!x) return x;
      const a = lines.indexOf(prev[x.from]);
      const b = lines.indexOf(prev[x.to]);
      return a >= 0 && b >= 0 ? { from: a, to: b } : null;
    };
    setSel(map);
    setComposer(map);
  }, [lines]);
  const [text, setText] = useState("");
  const pics = usePictures();
  const [busy, setBusy] = useState(false);
  const anchor = useRef<number | null>(null);
  const dragging = useRef(false);

  useEffect(() => {
    const up = () => {
      if (!dragging.current) return;
      dragging.current = false;
      setSel((s) => {
        if (s) setComposer(s);
        return s;
      });
    };
    window.addEventListener("pointerup", up);
    return () => window.removeEventListener("pointerup", up);
  }, []);

  const commentable = (i: number) => lines[i] && ["add", "del", "ctx"].includes(lines[i].kind);
  const start = (i: number, shift: boolean) => {
    if (!commentable(i)) return;
    if (shift && sel) {
      const a = anchor.current ?? sel.from;
      const r = { from: Math.min(a, i), to: Math.max(a, i) };
      setSel(r);
      setComposer(r);
      return;
    }
    anchor.current = i;
    dragging.current = true;
    setSel({ from: i, to: i });
    setComposer(null);
  };
  const extend = (i: number) => {
    if (!dragging.current || anchor.current === null || !commentable(i)) return;
    setSel({ from: Math.min(anchor.current, i), to: Math.max(anchor.current, i) });
  };
  const inSel = (i: number) => !!sel && i >= sel.from && i <= sel.to;
  const cancel = () => { setComposer(null); setSel(null); setText(""); pics.clear(); };
  const copySide = useRef<"left" | "right" | null>(null);
  const copyText = sel ? linesText(lines.slice(sel.from, sel.to + 1), copySide.current) : null;
  useCopyLines(copyText);

  const selected = composer ? lines.slice(composer.from, composer.to + 1).filter((l) => ["add", "del", "ctx"].includes(l.kind)) : [];
  const label = () => {
    if (!selected.length) return file.path;
    const a = selected[0], b = selected[selected.length - 1];
    const n = (l: Line) => `${side(l) === "LEFT" ? "L" : "R"}${lineNo(l)}`;
    return `${file.path} ${selected.length === 1 ? n(a) : `${n(a)}–${n(b)}`}`;
  };

  const askFile = async () => {
    const q = fileText.trim() || (filePics.pictures.length ? picturesOnly(filePics.pictures.length) : "");
    if (!q) return;
    setBusy(true);
    try {
      await onAsk((file.unified || "").slice(0, 20000), `${file.path} (all of this file's changes)`, q, filePics.urls, askFormat);
      setFileText("");
      filePics.clear();
      setFileComposer(false);
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const addFileComment = async () => {
    if (!fileText.trim()) return;
    setBusy(true);
    try {
      await post(`${apiBase}/drafts`, { path: file.path, subject: "file", body: fileText });
      setFileText("");
      setFileComposer(false);
      await onChanged();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  // GitHub's "suggested change": the selected new-side lines, to be edited into the replacement
  const suggestable = selected.length > 0 && selected.every((l) => l.kind !== "del");
  const insertSuggestion = () => {
    const block = "```suggestion\n" + selected.map((l) => l.text).join("\n") + "\n```";
    setText((t) => (t.trim() ? `${t.replace(/\s+$/, "")}\n\n${block}` : block));
  };
  const addComment = async () => {
    if (!text.trim() || !selected.length) return;
    const first = selected[0], last = selected[selected.length - 1];
    setBusy(true);
    try {
      await post(`${apiBase}/drafts`, {
        path: file.path, side: side(last), line: lineNo(last),
        start_side: selected.length > 1 ? side(first) : null, start_line: selected.length > 1 ? lineNo(first) : null,
        line_text: selected.map((l) => l.raw).join("\n"), body: text,
      });
      cancel();
      await onChanged();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const ask = async () => {
    const q = text.trim() || (pics.pictures.length ? picturesOnly(pics.pictures.length) : "");
    if (!q || !selected.length) return;
    setBusy(true);
    try {
      await onAsk(selected.map((l) => l.raw).join("\n"), label(), q, pics.urls, askFormat);
      cancel();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  // GitHub threads and drafts, keyed by "SIDE:line" of the line they end on
  const lineThreads = threads.filter((t) => t.subject !== "FILE" && !t.outdated && t.line);
  const fileThreads = threads.filter((t) => t.subject === "FILE");
  const outdated = threads.filter((t) => t.subject !== "FILE" && (t.outdated || !t.line));
  const lineDrafts = drafts.filter((d) => d.subject !== "file");
  const fileDrafts = drafts.filter((d) => d.subject === "file");
  const at = (ln: Line) => {
    const k = `${side(ln)}:${lineNo(ln)}`;
    const alt = ln.kind === "ctx" ? `LEFT:${ln.oldNo}` : null; // context lines can carry LEFT comments too
    return {
      threads: lineThreads.filter((t) => `${t.side}:${t.line}` === k || `${t.side}:${t.line}` === alt),
      drafts: lineDrafts.filter((d) => `${d.side}:${d.line}` === k || `${d.side}:${d.line}` === alt),
    };
  };
  const total = threads.reduce((n, t) => n + t.comments.length, 0) + drafts.length;
  const unresolved = threads.filter((t) => !t.resolved).length;
  const threadProps = { apiBase, onChanged, onError, canAsk, onAsk };

  const composerNode = composer && (
    <div className="diff-composer" data-testid="pr-composer" onPointerDown={(e) => e.stopPropagation()}>
      <div className="muted small">{selected.length > 1 ? `Lines ${label().slice(file.path.length + 1)}` : `Line ${label().slice(file.path.length + 1)}`}</div>
      <PictureStrip pics={pics} />
      <MentionTextarea apiBase={apiBase} autoFocus rows={3} value={text} onValue={setText} placeholder={`Leave a review comment, or ask the agent about these lines (${COMPOSER_HINT}; ${PASTE_HINT} for the agent)`}
        {...pics.handlers} onKeyDown={(e) => composerKeyDown(e, () => void (pics.pictures.length ? ask() : addComment()), setText, cancel)} data-testid="pr-composer-text" />
      <div className="row">
        <button className="btn small primary" disabled={busy || !text.trim() || pics.pictures.length > 0} onClick={() => void addComment()} title={pics.pictures.length ? "Pictures go to the agent only (Ask agent)" : "Saved here; published to GitHub when you submit the review"} data-testid="pr-add-comment">Add review comment</button>
        <button className="btn small" disabled={busy || (!text.trim() && !pics.pictures.length) || !canAsk} onClick={() => void ask()} title={canAsk ? "Ask the agent about these lines (the answer appears in the discussions panel)" : "Choose the agent's wiki first"} data-testid="pr-ask-lines">Ask agent</button>
        <button className="btn small" disabled={!suggestable} onClick={insertSuggestion} title={suggestable ? "Propose replacement code (GitHub 'suggested change')" : "Suggestions apply to new or unchanged lines"} data-testid="pr-suggest">Suggest change</button>
        <CopyLinesButton text={copyText ?? ""} testId="pr-copy-lines" />
        <button className="btn small" onClick={cancel}>Cancel</button>
        <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
      </div>
    </div>
  );

  const extras = (ln: Line, colSpan: number) => {
    const { threads, drafts: ds } = at(ln);
    return [
      ...threads.map((t) => (
        <tr key={`t${t.id}`} className="diff-comment-row"><td colSpan={colSpan}><ThreadBox thread={t} {...threadProps} /></td></tr>
      )),
      ...ds.map((d) => (
        <tr key={`d${d.id}`} className="diff-comment-row"><td colSpan={colSpan}><DraftBox draft={d} apiBase={apiBase} onChanged={onChanged} onError={onError} canAsk={canAsk} onAsk={onAsk} onFinding={onFinding} /></td></tr>
      )),
    ];
  };
  /** Side by side, as on GitHub: a comment sits under its own half (old file left, new file right). */
  const splitExtras = (L: Line | null, R: Line | null, ri: number, composerHere: boolean) => {
    const items = (ln: Line | null, want: "LEFT" | "RIGHT") => {
      if (!ln) return [];
      const { threads, drafts: ds } = at(ln);
      const mine = (x: { side: string }) => x.side === want;
      return [
        ...threads.filter(mine).map((t) => <ThreadBox key={`t${t.id}`} thread={t} {...threadProps} />),
        ...ds.filter(mine).map((d) => <DraftBox key={`d${d.id}`} draft={d} apiBase={apiBase} onChanged={onChanged} onError={onError} canAsk={canAsk} onAsk={onAsk} onFinding={onFinding} />),
      ];
    };
    const left = items(L, "LEFT");
    const right = items(R, "RIGHT");
    const cl = composerHere && composer ? (lines[composer.to].kind === "del" ? "left" : "right") : null;
    if (!left.length && !right.length && !cl) return null;
    return (
      <tr key={`x${ri}`} className="diff-comment-row split">
        <td colSpan={2} className="side-left">{left}{cl === "left" && composerNode}</td>
        <td colSpan={2} className="side-right">{right}{cl === "right" && composerNode}</td>
      </tr>
    );
  };
  const cell = (i: number) => (lines[i]?.expanded ? {} : {
    onPointerDown: (e: React.PointerEvent) => { if (e.button !== 0) return; e.preventDefault(); copySide.current = sideOf(e); start(i, e.shiftKey); },
    onPointerEnter: () => extend(i),
  });
  const has = (ln: Line) => { const x = at(ln); return x.threads.length + x.drafts.length > 0; };
  const expanderButtons = (g: Gap | undefined) => {
    if (!g || !canExpand) return null;
    const n = g.k === TRAILING ? (content ? content.length - g.from + 1 : null) : g.to - g.from + 1;
    if (n !== null && n <= 0) return null;
    const small = n !== null && n <= EXPAND_STEP;
    const b = (how: "up" | "down" | "all", glyph: string, title: string) => (
      <button className="expander" disabled={loadingContent} onClick={(e) => { e.stopPropagation(); void expand(g, how); }} title={title} data-testid={`pr-expand-${how}`}>{glyph}</button>
    );
    if (small) return b("all", "↕", `Show ${n} hidden line${n === 1 ? "" : "s"}`);
    return (
      <span className="expanders">
        {g.k !== 0 && b("down", "↓", `Show ${EXPAND_STEP} more lines below the previous change`)}
        {g.k !== TRAILING && b("up", "↑", `Show ${EXPAND_STEP} more lines above this change`)}
        {n !== null && b("all", "↕", `Show all ${n} hidden lines`)}
      </span>
    );
  };

  return (
    <section className={`diff-file ${collapsed ? "collapsed" : ""}`} data-testid="pr-file" data-file={file.path}>
      <header className="diff-file-head" onClick={() => setCollapsed((c) => !c)}>
        <span className="chev">{collapsed ? "›" : "⌄"}</span>
        <span className="diff-path" title={file.path}>{file.previous_path && file.previous_path !== file.path ? `${file.previous_path} → ` : ""}{file.path}</span>
        <button className={`icon-btn small copy-path ${copied ? "done" : ""}`} title={copied ? "Copied" : "Copy the file path"} aria-label="Copy the file path"
          onClick={(e) => { e.stopPropagation(); void writeClipboard(file.path).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }); }}
          data-testid="pr-copy-path">{copied ? "✓" : "⧉"}</button>
        <span className={`chip git ${file.status}`}>{file.status}</span>
        <span className="muted small"><span className="add">+{file.additions}</span> <span className="del">−{file.deletions}</span></span>
        {total > 0 && <span className="chip" data-testid="pr-file-comments" title={`${unresolved} unresolved thread(s)`}>{total} comment{total > 1 ? "s" : ""}</span>}
        {file.viewed === "DISMISSED" && <span className="chip pending" title="You marked this file viewed, but it changed since">changed since viewed</span>}
        <span className="spacer" />
        {canAsk && !file.binary_or_large && (
          <button className="btn small" onClick={(e) => { e.stopPropagation(); setCollapsed(false); setFileComposer(true); }} title="Ask the agent about this file's changes (or comment on the whole file)" data-testid="pr-file-ask">Ask agent</button>
        )}
        {canExpand && (
          fullyExpanded ? (
            <button className="btn small" onClick={(e) => { e.stopPropagation(); setReveal({}); }} title="Show only the changed lines again" data-testid="pr-collapse-all">Collapse expanded</button>
          ) : (
            <button className="btn small" disabled={loadingContent} onClick={(e) => { e.stopPropagation(); setCollapsed(false); void expandAll(); }} title="Show the whole file around the changes" data-testid="pr-file-expand-all">{loadingContent ? "Loading…" : "Expand all"}</button>
          )
        )}
        <button className="btn small" onClick={(e) => { e.stopPropagation(); setCollapsed(false); setFileComposer(true); }} title="Comment on the whole file" data-testid="pr-file-comment">Comment on file</button>
        <label className={`viewed-box ${file.viewed === "VIEWED" ? "on" : ""}`} onClick={(e) => e.stopPropagation()} title="Mark as viewed (also on GitHub); viewed files fold">
          <input type="checkbox" checked={file.viewed === "VIEWED"} onChange={(e) => { const v = e.target.checked; if (v) setCollapsed(true); void onViewed(v); }} data-testid="pr-viewed" />
          <span>Viewed</span>
        </label>
      </header>
      {!collapsed && (fileThreads.length > 0 || fileDrafts.length > 0 || fileComposer) && (
        <div className="pr-file-level pad" data-testid="pr-file-level">
          {fileThreads.map((t) => <ThreadBox key={t.id} thread={t} {...threadProps} />)}
          {fileDrafts.map((d) => <DraftBox key={d.id} draft={d} apiBase={apiBase} onChanged={onChanged} onError={onError} canAsk={canAsk} onAsk={onAsk} onFinding={onFinding} />)}
          {fileComposer && (
            <div className="diff-composer" data-testid="pr-file-composer">
              <div className="muted small">The whole file: comment on it (published with your review), or ask the agent about its changes</div>
              <PictureStrip pics={filePics} />
              <MentionTextarea apiBase={apiBase} autoFocus rows={3} value={fileText} onValue={setFileText} placeholder={`Comment on ${file.path} (${COMPOSER_HINT}; ${PASTE_HINT} for the agent)`}
                {...filePics.handlers} onKeyDown={(e) => composerKeyDown(e, () => void (filePics.pictures.length ? askFile() : addFileComment()), setFileText, () => setFileComposer(false))} data-testid="pr-file-composer-text" />
              <div className="row">
                <button className="btn small primary" disabled={busy || !fileText.trim() || filePics.pictures.length > 0} onClick={() => void addFileComment()} title={filePics.pictures.length ? "Pictures go to the agent only (Ask agent)" : undefined} data-testid="pr-file-composer-add">Add review comment</button>
                <button className="btn small" disabled={busy || (!fileText.trim() && !filePics.pictures.length) || !canAsk} onClick={() => void askFile()} title={canAsk ? "Ask the agent about this file's changes; the answer is in the discussions panel" : "Choose the agent's wiki first"} data-testid="pr-file-composer-ask">Ask agent</button>
                <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
                <button className="btn small" onClick={() => { setFileComposer(false); filePics.clear(); }}>Cancel</button>
              </div>
            </div>
          )}
        </div>
      )}
      {!collapsed && file.binary_or_large && <div className="muted small pad">No textual diff (binary or too large) — see it on GitHub.</div>}
      {!collapsed && outdated.length > 0 && (
        <details className="pr-outdated pad">
          <summary className="muted small">{outdated.length} comment thread{outdated.length > 1 ? "s" : ""} on code that changed since (outdated)</summary>
          {outdated.map((t) => <ThreadBox key={t.id} thread={t} {...threadProps} />)}
        </details>
      )}
      {!collapsed && !file.binary_or_large && layout === "unified" && (
        <table className="diff-table" data-testid="pr-diff-unified" style={numColStyle(lines)} {...defClick(onDefinition && ((sym) => onDefinition(sym, file.path)))}>
          <UnifiedCols />
          <tbody>
            {lines.map((ln, i) => {
              if (ln.kind === "file") return null;
              if (ln.kind === "hunk") return <tr key={i} className="diff-line hunk"><td className="no expander-cell" colSpan={2}>{expanderButtons(expanders.get(i))}</td><td className="code">{ln.raw}</td></tr>;
              return (
                <Fragment key={i}>
                  <tr className={`diff-line ${ln.kind} ${ln.expanded ? "expanded" : ""} ${inSel(i) ? "selected" : ""} ${has(ln) ? "has-comments" : ""}`} {...cell(i)} data-testid="pr-diff-row" data-side={side(ln)} data-line={lineNo(ln)} title="Click to comment or ask; drag or shift-click for several lines; Ctrl/⌘-click a name to go to its definition">
                    <td className="no">{ln.oldNo ?? ""}</td>
                    <td className="no">{ln.newNo ?? ""}</td>
                    <td className="code"><span className="marker">{ln.kind === "add" ? "+" : ln.kind === "del" ? "-" : " "}</span>{ln.text || " "}</td>
                  </tr>
                  {extras(ln, 3)}
                  {composer?.to === i && <tr className="diff-composer-row"><td colSpan={3}>{composerNode}</td></tr>}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
      {!collapsed && !file.binary_or_large && layout === "split" && (
        <table className="diff-table split" data-testid="pr-diff-split" style={numColStyle(lines)} {...defClick(onDefinition && ((sym) => onDefinition(sym, file.path)))}>
          <SplitCols />
          <tbody>
            {rows.map((row, ri) => {
              if (row.hunk !== undefined) return <tr key={ri} className="diff-line hunk"><td className="no expander-cell">{expanderButtons(expanders.get(row.hunk))}</td><td className="code" colSpan={3}>{lines[row.hunk].raw}</td></tr>;
              const L = row.left !== null ? lines[row.left] : null;
              const R = row.right !== null ? lines[row.right] : null;
              return (
                <Fragment key={ri}>
                  <tr className={`diff-line split-row ${L?.expanded ? "expanded" : ""}`} data-testid="pr-diff-row">
                    <td className={`no ${L ? L.kind : "empty"}`}>{L?.oldNo ?? ""}</td>
                    <td className={`code left ${L ? L.kind : "empty"} ${L && inSel(row.left!) ? "selected" : ""}`} {...(L ? cell(row.left!) : {})} data-side="LEFT" data-line={L ? lineNo(L) : ""}>
                      {L ? <><span className="marker">{L.kind === "del" ? "-" : " "}</span>{L.text || " "}</> : ""}
                    </td>
                    <td className={`no ${R ? R.kind : "empty"}`}>{R?.newNo ?? ""}</td>
                    <td className={`code right ${R ? R.kind : "empty"} ${R && inSel(row.right!) ? "selected" : ""}`} {...(R ? cell(row.right!) : {})} data-side="RIGHT" data-line={R ? lineNo(R) : ""}>
                      {R ? <><span className="marker">{R.kind === "add" ? "+" : " "}</span>{R.text || " "}</> : ""}
                    </td>
                  </tr>
                  {splitExtras(L, R, ri, !!composer && (row.left === composer.to || row.right === composer.to))}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function ThreadBox({ thread, apiBase, onChanged, onError, canAsk, onAsk }: {
  thread: GhThread; apiBase: string; onChanged: () => Promise<void>; onError: (m: string) => void;
  canAsk: boolean; onAsk: (quote: string, label: string, question: string, images?: string[], format?: AnswerFormat) => Promise<void>;
}) {
  const [reply, setReply] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const askPics = usePictures();
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const askThread = () => run(async () => {
    const q = (asking ?? "").trim() || (askPics.pictures.length ? picturesOnly(askPics.pictures.length) : "");
    if (!q) return;
    await onAsk(transcript(), `thread on ${where}`, q, askPics.urls, askFormat);
    setAsking(null);
    askPics.clear();
  });
  const [show, setShow] = useState(!thread.resolved);
  const [busy, setBusy] = useState(false);
  useEffect(() => setShow(!thread.resolved), [thread.resolved]);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const first = thread.comments[0];
  const where = thread.subject === "FILE" ? thread.path : `${thread.path} ${thread.side === "LEFT" ? "L" : "R"}${thread.line ?? thread.original_line ?? "?"}`;
  const transcript = () => {
    const code = thread.diff_hunk ? thread.diff_hunk.split("\n").slice(-8).join("\n") + "\n\n" : "";
    return code + thread.comments.map((c) => `${c.author}: ${c.body}`).join("\n\n");
  };
  return (
    <div className={`gh-thread ${thread.resolved ? "resolved" : ""}`} data-testid="gh-thread" data-resolved={thread.resolved ? "1" : "0"}>
      {thread.resolved && (
        <button className="link-btn small gh-resolved-head" onClick={() => setShow((v) => !v)} data-testid="gh-thread-toggle">
          {show ? "▾" : "▸"} Resolved{thread.resolved_by ? ` by ${thread.resolved_by}` : ""} · {first?.author}: {first?.body.slice(0, 60)}
        </button>
      )}
      {show && (
        <>
          {thread.comments.map((c) => (
            <div key={c.id} className="gh-comment">
              <div className="gh-comment-head small"><GhUser login={c.author} /> <span className="muted">{ago(c.created_at)}</span>{c.url && <> · <a href={c.url} target="_blank" rel="noreferrer">GitHub</a></>}</div>
              <div className="markdown-body gh-comment-body" dangerouslySetInnerHTML={{ __html: md(c.body, apiBase) }} />
            </div>
          ))}
          {thread.total > thread.comments.length && <div className="muted small">… {thread.total - thread.comments.length} more on GitHub</div>}
          {reply === null && asking === null && (
            <div className="row gh-thread-actions">
              <button className="link-btn small" onClick={() => setReply("")} data-testid="gh-reply">Reply…</button>
              <button className="link-btn small" disabled={busy} onClick={() => void run(async () => { await post(`${apiBase}/threads/${thread.id}/resolve`, { resolved: !thread.resolved }); await onChanged(); })} data-testid="gh-resolve">
                {thread.resolved ? "Unresolve" : "Resolve conversation"}
              </button>
              <button className="link-btn small" disabled={!canAsk} onClick={() => setAsking("")} title={canAsk ? "Ask the agent about this thread" : "Choose the agent's wiki first"} data-testid="gh-ask">Ask agent…</button>
              {first && <TeachBox apiBase={apiBase} body={first.body} path={thread.path} line={thread.line ?? thread.original_line} lineText={thread.diff_hunk?.split("\n").slice(-6).join("\n")} author={first.author} onError={onError} />}
            </div>
          )}
          {reply !== null && (
            <div className="gh-reply-box">
              <MentionTextarea apiBase={apiBase} autoFocus rows={2} value={reply} onValue={setReply} placeholder={`Reply on GitHub (${COMPOSER_HINT})`}
                onKeyDown={(e) => composerKeyDown(e, () => void run(async () => { await post(`${apiBase}/comments/${first.id}/reply`, { body: reply }); setReply(null); void loadReviews(false); await onChanged(); }), (v) => setReply(v), () => setReply(null))} data-testid="gh-reply-text" />
              <div className="row">
                <button className="btn small primary" disabled={busy || !reply.trim()} onClick={() => void run(async () => { await post(`${apiBase}/comments/${first.id}/reply`, { body: reply }); setReply(null); void loadReviews(false); await onChanged(); })} title="Posted to GitHub right away" data-testid="gh-reply-send">Reply on GitHub</button>
                <button className="btn small" onClick={() => setReply(null)}>Cancel</button>
              </div>
            </div>
          )}
          {asking !== null && (
            <div className="gh-reply-box">
              <PictureStrip pics={askPics} />
              <textarea autoFocus rows={2} value={asking} onChange={(e) => setAsking(e.target.value)} placeholder={`Ask the agent about this thread, e.g. "Is the reviewer right?" (${COMPOSER_HINT}; ${PASTE_HINT})`}
                {...askPics.handlers} onKeyDown={(e) => composerKeyDown(e, () => void askThread(), (v) => setAsking(v), () => setAsking(null))} data-testid="gh-ask-text" />
              <div className="row">
                <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
                <button className="btn small primary" disabled={busy || (!asking.trim() && !askPics.pictures.length)} onClick={() => void askThread()} data-testid="gh-ask-send">Ask agent</button>
                <button className="btn small" onClick={() => setAsking(null)}>Cancel</button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** How the agent's comments read (and are published): as the agent wrote them, or structured from their findings. */
/** A comment style: "default" (as the agent writes review comments; fixed) or one you defined (Comment styles…). */
export type CommentStyle = string;
export interface StyleDef { id: string; label: string; instruction: string }
export const DEFAULT_STYLE: StyleDef = { id: "default", label: "Default", instruction: "As the agent writes review comments by default" };
/** The PR tab's style for all agent comments and the styles you defined. */
export const CommentStyleContext = createContext<{ style: CommentStyle; styles: StyleDef[] }>({ style: "default", styles: [] });
export const styleLabel = (id: CommentStyle, defs: StyleDef[]) => (id === "default" ? "Default" : defs.find((d) => d.id === id)?.label ?? id);
/** The style a draft is shown and published in (its own choice wins), and its text in it: your edited text in every
 * style, else the agent's text in that style, else its default body (`missing`). Same rule as the backend's draft_text. */
export function draftText(d: GhDraft, global: CommentStyle): { style: CommentStyle; text: string; missing: boolean } {
  const style = d.style ?? global;
  if (d.edited || style === "default") return { style, text: d.body, missing: false };
  const t = d.styles?.[style];
  return { style, text: t || d.body, missing: !t };
}

export function DraftBox({ draft, apiBase, onChanged, onError, canAsk = false, onAsk, onFinding }: {
  draft: GhDraft; apiBase: string; onChanged: () => Promise<void>; onError: (m: string) => void;
  canAsk?: boolean; onAsk?: (quote: string, label: string, question: string, images?: string[], format?: AnswerFormat) => Promise<void>;
  onFinding?: (finding: string, from: HTMLElement) => void;
}) {
  const { style: globalStyle, styles: defs } = useContext(CommentStyleContext);
  const { style, text, missing } = draftText(draft, defs.some((d) => d.id === globalStyle) ? globalStyle : "default");
  const styled = draft.origin === "agent" && Object.keys(draft.styles ?? {}).length > 0;
  const [edit, setEdit] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [original, setOriginal] = useState(false);
  const agent = draft.origin === "agent";
  const decision = draft.decision ?? "accepted";
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  const save = () => run(async () => { await patch(`${apiBase}/drafts/${draft.id}`, { body: edit }); setEdit(null); await onChanged(); });
  const remove = () => run(async () => { await del(`${apiBase}/drafts/${draft.id}`); await onChanged(); });
  const decide = (d: "accepted" | "proposed" | "discarded") => run(async () => { await patch(`${apiBase}/drafts/${draft.id}`, { decision: d }); await onChanged(); });
  const restyle = (v: string) => run(async () => { await patch(`${apiBase}/drafts/${draft.id}`, { style: v }); await onChanged(); });
  const because = (r: string) => run(async () => { await patch(`${apiBase}/drafts/${draft.id}`, { discard_reason: draft.discard_reason === r ? "" : r }); await onChanged(); });
  const where = draft.subject === "pr" ? "the pull request" : draft.subject === "file" ? draft.path : `${draft.path} ${draft.side === "LEFT" ? "L" : "R"}${draft.start_line ? `${draft.start_line}–` : ""}${draft.line}`;
  const askPics = usePictures();
  const [askFormat, setAskFormat] = useConversationFormat(null); // (each ask starts a conversation)
  const ask = () => onAsk && run(async () => {
    const q = (asking ?? "").trim() || (askPics.pictures.length ? picturesOnly(askPics.pictures.length) : "");
    await onAsk(`${draft.line_text ? draft.line_text + "\n\n" : ""}Suggested review comment (by the agent): ${text}`, `suggested comment on ${where}`, q, askPics.urls, askFormat);
    setAsking(null);
    askPics.clear();
  });
  return (
    <div className={`gh-thread draft ${agent ? `agent ${decision}` : ""}`} data-testid="pr-draft" data-id={draft.id} data-origin={draft.origin ?? "user"} data-decision={decision} data-finding={draft.finding ?? undefined}>
      <div className="gh-comment-head small">
        {agent ? <span className="chip agent">Agent suggestion</span> : <span className="chip pending">Pending</span>}{" "}
        {draft.subject === "pr" && <span className="chip" title="Not on a line: published as part of the review's summary">general comment</span>}{" "}
        {agent && draft.severity && <span className={`chip sev ${draft.severity}`} title={draft.category ? `${draft.severity} · ${draft.category}` : draft.severity} data-testid="pr-draft-severity">{draft.severity}{draft.category ? ` · ${draft.category}` : ""}</span>}{" "}
        {agent && draft.finding_info && (
          <span className="pr-draft-finding" title="The agent's judgment of the finding this comment reports (shown here only, not posted)" data-testid="pr-draft-finding">
            <span className={`ev-action ${draft.finding_info.state === "resolved" ? "resolved" : draft.finding_info.action}`} data-testid="pr-draft-action">
              {draft.finding_info.state === "resolved" ? "Resolved" : ACTION_LABEL[draft.finding_info.action] ?? draft.finding_info.action}</span>{" "}
            <span className={`ev-status ${draft.finding_info.status}`} data-testid="pr-draft-status">{STATUS_LABEL[draft.finding_info.status] ?? draft.finding_info.status}</span>
          </span>
        )}{" "}
        {agent && draft.finding && onFinding && (
          <button className="btn small pr-draft-details" onClick={(e) => onFinding(draft.finding!, e.currentTarget)} aria-haspopup="dialog"
            title={`The steps, evidence and review rounds of finding ${draft.finding}`} data-testid="pr-draft-details">Details</button>
        )}{" "}
        {styled && (
          <select className="pr-draft-style small" value={draft.style ?? ""} disabled={busy || !!draft.edited} onChange={(e) => void restyle(e.target.value)}
            aria-label="Style of this comment" data-testid="pr-draft-style"
            title={draft.edited ? "You edited this comment: it is published as you wrote it" : "The style of this comment (else the PR tab's style)"}>
            <option value="">Style: as the PR ({styleLabel(globalStyle, defs)})</option>
            {[DEFAULT_STYLE, ...defs].map((d) => <option key={d.id} value={d.id} disabled={d.id !== "default" && !draft.styles?.[d.id]} title={d.instruction}>Style: {d.label}</option>)}
            {draft.style && draft.style !== "default" && !defs.some((d) => d.id === draft.style) && <option value={draft.style}>Style: {draft.style} (removed)</option>}
          </select>
        )}{" "}
        {styled && missing && <span className="muted small" data-testid="pr-draft-style-missing">(no {styleLabel(style, defs)} text: the default)</span>}{" "}
        {agent && draft.edited && <button className="chip chip-btn edited" onClick={() => setOriginal((v) => !v)} title="You edited the agent's text: show what it wrote" data-testid="pr-draft-edited">edited {original ? "▾" : "▸"}</button>}{" "}
        <span className="muted">{agent ? (decision === "accepted" ? "applied: published when you submit the review" : decision === "discarded" ? "discarded: not published" : "not published unless you apply it") : "published when you submit the review"}</span>
      </div>
      {agent && (
        <div className="pr-decision" role="radiogroup" aria-label="Decision" data-testid="pr-draft-decision">
          {([["accepted", "Apply"], ["proposed", "Undecided"], ["discarded", "Discard"]] as const).map(([v, label]) => (
            <label key={v} className={`pr-decision-opt ${v} ${decision === v ? "on" : ""}`}>
              <input type="radio" name={`decision-${draft.id}`} checked={decision === v} disabled={busy} onChange={() => void decide(v)} data-testid={`pr-draft-${v}`} /> {label}
            </label>
          ))}
        </div>
      )}
      {agent && decision === "discarded" && (
        <div className="row small pr-discard-reasons" data-testid="pr-draft-reasons">
          <span className="muted">Why? (the agent learns from it)</span>
          {DISCARD_REASONS.map(([k, label]) => (
            <button key={k} className={`chip chip-btn reason ${draft.discard_reason === k ? "on" : ""}`} aria-pressed={draft.discard_reason === k} disabled={busy} onClick={() => void because(k)} data-testid={`pr-draft-reason-${k}`}>{label}</button>
          ))}
        </div>
      )}
      {agent && draft.edited && original && <div className="muted small pr-draft-original" data-testid="pr-draft-original">The agent wrote: {draft.original_body}</div>}
      {edit === null ? (
        <>
          {!(agent && decision === "discarded") && <div className="markdown-body gh-comment-body" dangerouslySetInnerHTML={{ __html: md(text, apiBase) }} />}
          {agent && decision === "discarded" && <div className="muted small gh-discarded">{text.slice(0, 120)}{text.length > 120 ? "…" : ""}</div>}
          {asking === null && (
            <div className="row gh-thread-actions">
              <button className="link-btn small" onClick={() => setEdit(text)}>Edit</button>
              {agent && onAsk && <button className="link-btn small" disabled={!canAsk} onClick={() => setAsking("")} title="Discuss this suggestion with the agent" data-testid="pr-draft-ask">Discuss with agent…</button>}
              <button className="link-btn small danger" onClick={() => void remove()} data-testid="pr-draft-delete">Delete</button>
              {decision !== "discarded" && <TeachBox apiBase={apiBase} body={text} path={draft.path} line={draft.line || null} lineText={draft.line_text} onError={onError} />}
            </div>
          )}
          {asking !== null && (
            <div className="gh-reply-box">
              <PictureStrip pics={askPics} />
              <textarea autoFocus rows={2} value={asking} onChange={(e) => setAsking(e.target.value)} placeholder={`e.g. "Is this really a bug? Show me where." (${COMPOSER_HINT}; ${PASTE_HINT})`}
                {...askPics.handlers} onKeyDown={(e) => composerKeyDown(e, () => void ask(), (v) => setAsking(v), () => setAsking(null))} data-testid="pr-draft-ask-text" />
              <div className="row">
                <AnswerFormatSwitch value={askFormat} onChange={setAskFormat} />
                <button className="btn small primary" disabled={busy || (!asking.trim() && !askPics.pictures.length)} onClick={() => void ask()} data-testid="pr-draft-ask-send">Ask agent</button>
                <button className="btn small" onClick={() => setAsking(null)}>Cancel</button>
              </div>
            </div>
          )}
        </>
      ) : (
        <>
          <MentionTextarea apiBase={apiBase} autoFocus rows={3} value={edit} onValue={setEdit} onKeyDown={(e) => composerKeyDown(e, () => void save(), (v) => setEdit(v), () => setEdit(null))} />
          <div className="row">
            <button className="btn small primary" onClick={() => void save()} disabled={!edit.trim()}>Save</button>
            <button className="btn small" onClick={() => setEdit(null)}>Cancel</button>
          </div>
        </>
      )}
    </div>
  );
}

/** "Finish your review": summary + Comment / Approve / Request changes → one review on GitHub. */
export function SubmitReview({ apiBase, drafts, undecided = 0, fromGithub = 0, owner, onDone, onError }: { apiBase: string; drafts: number; undecided?: number; fromGithub?: number; owner: string | null; onDone: (url: string | null, learned: { agent: number; missed: number }) => Promise<void>; onError: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [body, setBody] = useState("");
  const [event, setEvent] = useState<"COMMENT" | "APPROVE" | "REQUEST_CHANGES">("COMMENT");
  const [busy, setBusy] = useState(false);
  const { style } = useContext(CommentStyleContext);
  const submit = async () => {
    setBusy(true);
    try {
      const r = await post<{ url: string | null; learning?: { agent: number; missed: number } }>(`${apiBase}/review`, { event, body, style });
      setOpen(false);
      setBody("");
      void loadReviews(false); // the Reviews list moves this PR at once (only the list reloads)
      await onDone(r.url, r.learning ?? { agent: 0, missed: 0 });
    } catch (e) {
      onError((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="ws-menu-anchor">
      <button className={`btn small ${drafts ? "primary" : ""}`} onClick={() => setOpen((v) => !v)} aria-expanded={open} data-testid="pr-finish-review">
        Finish review{drafts ? ` (${drafts})` : ""} ▾
      </button>
      {open && (
        <div className="ws-menu pr-submit" data-testid="pr-submit">
          {undecided > 0 && <div className="small reviews-note" data-testid="pr-submit-undecided">{undecided} agent suggestion(s) are undecided and will not be published (choose Apply to include them).</div>}
          {fromGithub > 0 && <div className="small reviews-note" data-testid="pr-submit-github">Your pending review on github.com has {fromGithub} comment(s); they are submitted with this review.</div>}
          <MentionTextarea apiBase={apiBase} rows={4} value={body} onValue={setBody} placeholder="Summary (optional, Markdown)" data-testid="pr-submit-body" />
          {(["COMMENT", "APPROVE", "REQUEST_CHANGES"] as const).map((ev) => (
            <label key={ev} className="pr-submit-opt">
              <input type="radio" name="review-event" checked={event === ev} onChange={() => setEvent(ev)} data-testid={`pr-event-${ev.toLowerCase()}`} />
              <span><b>{{ COMMENT: "Comment", APPROVE: "Approve", REQUEST_CHANGES: "Request changes" }[ev]}</b>
                <span className="muted small"> — {{ COMMENT: "general feedback, no decision", APPROVE: "approve merging these changes", REQUEST_CHANGES: "feedback that must be addressed" }[ev]}</span></span>
            </label>
          ))}
          <div className="row">
            <button className="btn small primary" disabled={busy || (!drafts && !fromGithub && !body.trim() && event !== "APPROVE")} onClick={() => void submit()} data-testid="pr-submit-send">
              {busy ? "Publishing…" : `Submit review${drafts ? ` with ${drafts} comment${drafts > 1 ? "s" : ""}` : ""}`}
            </button>
            <span className="muted small">posted on GitHub as <b>{owner ?? "you"}</b></span>
          </div>
        </div>
      )}
    </span>
  );
}
