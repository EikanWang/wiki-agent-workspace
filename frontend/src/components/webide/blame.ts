import type * as M from "monaco-editor";
import monaco from "./monaco";
import { utc8 } from "../../time";

/**
 * Git blame of the current line in the Monaco editors (Local files, PR Development): the action "Git: Blame Current
 * Line" (Ctrl+Alt+B, right-click, F1), offered only while the shown file is in a Git repository. The answer stays at
 * the end of the line (hover it for the whole commit message) until the cursor leaves the line or the text changes.
 */

export interface BlameInfo {
  repo: boolean;
  tracked?: boolean;
  toplevel?: string | null;
  commit?: string | null;
  uncommitted?: boolean;
  line?: number;
  orig_line?: number;
  path?: string | null;
  author?: string | null;
  author_email?: string | null;
  author_time?: number | null;
  summary?: string | null;
  message?: string | null;
  previous?: string | null;
  boundary?: boolean;
}

export type BlameState = { line: number; info: BlameInfo | null; error?: string; note?: string } | null;

/** The status-bar button: its label and tooltip. */
export function blameStatus(s: BlameState | "loading"): { label: string; title: string } {
  const how = "Git blame of the current line: who changed it last, when and in which commit (Ctrl+Alt+B)";
  if (s === "loading") return { label: "Blame…", title: how };
  if (!s) return { label: "Blame", title: how };
  if (s.info) return { label: blameText(s.info), title: `Line ${s.line}: ${blameDetails(s.info)}\n\nClick to blame the current line again` };
  return { label: s.note ?? `Blame failed: ${s.error}`, title: how };
}

export function ago(sec: number, now = Date.now()): string {
  const d = Math.max(0, now / 1000 - sec);
  const n = (v: number, unit: string) => `${v} ${unit}${v === 1 ? "" : "s"} ago`;
  if (d < 60) return "just now";
  if (d < 3600) return n(Math.floor(d / 60), "minute");
  if (d < 86400) return n(Math.floor(d / 3600), "hour");
  if (d < 30 * 86400) return n(Math.floor(d / 86400), "day");
  if (d < 365 * 86400) return n(Math.floor(d / (30 * 86400)), "month");
  return n(Math.floor(d / (365 * 86400)), "year");
}

/** One line: "Ann Dev, 3 days ago · Fix the parser (1a2b3c4)". */
export function blameText(b: BlameInfo): string {
  if (!b.repo) return "Not in a Git repository";
  if (!b.tracked) return "Not tracked by Git yet";
  if (b.uncommitted || !b.commit) return "You · Not committed yet";
  const when = b.author_time ? `, ${ago(b.author_time)}` : "";
  return `${b.author ?? "?"}${when} · ${b.summary ?? ""} (${b.commit.slice(0, 7)})`;
}

const esc = (s: string) => s.replace(/[\\`*_{}[\]()#+\-.!|<>~]/g, "\\$&");

/** The hover: commit, author, date, whole message. */
export function blameHover(b: BlameInfo): string {
  if (!b.repo || !b.tracked || b.uncommitted || !b.commit) return esc(blameText(b));
  const who = `**${esc(b.author ?? "?")}**${b.author_email ? ` ${esc(`<${b.author_email}>`)}` : ""}`;
  const when = b.author_time ? `${esc(ago(b.author_time))} (${esc(utc8(b.author_time * 1000, false))})` : "";
  const moved = b.path && b.orig_line && (b.orig_line !== b.line) ? `\n\nline ${b.orig_line} of \`${b.path}\` in that commit` : "";
  return `${who}, ${when}\n\ncommit \`${b.commit}\`${b.boundary ? " (the first commit in this history)" : ""}${moved}\n\n---\n\n${esc(b.message ?? b.summary ?? "").replace(/\n/g, "  \n")}`;
}

/** The same as plain text (tooltips). */
export function blameDetails(b: BlameInfo): string {
  if (!b.repo || !b.tracked || b.uncommitted || !b.commit) return blameText(b);
  const when = b.author_time ? `, ${ago(b.author_time)} (${utc8(b.author_time * 1000, false)})` : "";
  return `${b.author ?? "?"}${b.author_email ? ` <${b.author_email}>` : ""}${when}\ncommit ${b.commit}\n\n${b.message ?? b.summary ?? ""}`;
}

export interface BlameHandle {
  /** whether the shown file is in a Git repository (the action is offered only then) */
  setRepo: (on: boolean) => void;
  run: () => void;
  clear: () => void;
  dispose: () => void;
}

export function attachBlame(ed: M.editor.IStandaloneCodeEditor, opts: {
  fetch: (model: M.editor.ITextModel, line: number) => Promise<BlameInfo>;
  onState?: (s: BlameState | "loading") => void;
}): BlameHandle {
  const inRepo = ed.createContextKey<boolean>("wawGitRepo", false);
  const decos = ed.createDecorationsCollection();
  let shown: { model: M.editor.ITextModel; line: number } | null = null;
  let seq = 0;

  const paint = (model: M.editor.ITextModel, line: number, text: string, hover: string | null, cls: string) => {
    const end = model.getLineMaxColumn(line);
    decos.set([
      { range: new monaco.Range(line, end, line, end),
        options: { after: { content: `\u2003${text}`, inlineClassName: `waw-blame-inline ${cls}`, cursorStops: monaco.editor.InjectedTextCursorStops.None },
          showIfCollapsed: true } },
      ...(hover ? [{ range: new monaco.Range(line, 1, line, end), options: { hoverMessage: { value: hover } } }] : []),
    ]);
  };
  const clear = () => {
    seq++;
    if (!shown) return;
    shown = null;
    decos.clear();
    opts.onState?.(null);
  };
  const run = () => {
    const model = ed.getModel();
    const pos = ed.getPosition();
    if (!model || !pos) return;
    const line = pos.lineNumber;
    const mine = ++seq;
    shown = { model, line };
    // the empty line after a final newline is not a line of the file for git
    if (line > 1 && line === model.getLineCount() && model.getLineContent(line) === "") {
      paint(model, line, "End of the file: no line to blame", null, "muted");
      opts.onState?.({ line, info: null, note: "End of the file: no line to blame" });
      return;
    }
    paint(model, line, "Blame…", null, "loading");
    opts.onState?.("loading");
    opts.fetch(model, line).then((info) => {
      if (mine !== seq || ed.getModel() !== model) return;
      paint(model, line, blameText(info), blameHover(info), info.commit ? "" : "muted");
      opts.onState?.({ line, info });
    }, (e: unknown) => {
      if (mine !== seq || ed.getModel() !== model) return;
      const msg = (e as { message?: string })?.message ?? String(e);
      paint(model, line, `Blame failed: ${msg}`, null, "error");
      opts.onState?.({ line, info: null, error: msg });
    });
  };
  const subs: M.IDisposable[] = [
    ed.addAction({ id: "waw.blame", label: "Git: Blame Current Line", precondition: "wawGitRepo", contextMenuGroupId: "navigation",
      contextMenuOrder: 99, keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyMod.Alt | monaco.KeyCode.KeyB], run }),
    ed.onDidChangeCursorPosition((e) => { if (shown && e.position.lineNumber !== shown.line) clear(); }),
    ed.onDidChangeModelContent(() => clear()),
    ed.onDidChangeModel(() => clear()),
  ];
  return {
    setRepo: (on) => { inRepo.set(on); if (!on) clear(); },
    run,
    clear,
    dispose: () => { subs.forEach((s) => s.dispose()); decos.clear(); },
  };
}

/** Whether files of a folder are in a Git repository, asked once a minute at most per folder. */
const repoCache = new Map<string, { at: number; repo: Promise<boolean> }>();
export function cachedRepo(key: string, ask: () => Promise<{ repo: boolean }>): Promise<boolean> {
  const hit = repoCache.get(key);
  if (hit && Date.now() - hit.at < 60_000) return hit.repo;
  const repo = ask().then((r) => !!r.repo, () => false);
  repoCache.set(key, { at: Date.now(), repo });
  return repo;
}
