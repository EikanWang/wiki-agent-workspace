import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import TabCloseMenu, { useTabMenu } from "./TabCloseMenu";
import monaco from "./webide/monaco";
import type * as M from "monaco-editor";
import { ApiError, get, post, put } from "../api";
import { langFor, outline, registerLanguages } from "./webide/languages";
import { renderMarkdown } from "../markdown";
import SheetView from "./SheetView";
import { HtmlFileView } from "./HtmlAnswer";
import { onMachine, parentOfLocal, splitLocal } from "../localPath";
import { attachBlame, blameStatus, cachedRepo, type BlameHandle, type BlameInfo, type BlameState } from "./webide/blame";

/**
 * The editor of Local files: tabs over Monaco (VS Code's editor) for any file on the server or on a machine
 * (`machine:/path`) — syntax highlighting,
 * find/replace, outline (Ctrl+Shift+O), conditional saves (Ctrl+S; a file changed on disk is never overwritten
 * silently), clean tabs follow changes on disk; Markdown with a preview; HTML rendered in the sandbox of HTML answers
 * (its saved version); images shown; other binaries downloadable.
 */

/** a part of a file the user selected to ask the agent about (lines: 1-based, when known) */
export interface LocalQuote { text: string; lines: [number, number] | null }

interface Tab { path: string; dirty: boolean; kind: "text" | "image" | "binary"; stale: "changed" | "deleted" | null; readonly: boolean; note?: string; sha?: string }

const IMAGE = /\.(png|jpe?g|gif|webp|bmp|ico|svg)$/i;
const HTML = /\.html?$/i;

/** A relative link of an HTML page to a file in the page's folder or below it, `..` resolved (null: anything else). */
function linkedLocal(page: string, href: string): string | null {
  const rel = href.split(/[?#]/)[0];
  if (!rel || rel.startsWith("/") || rel.startsWith("\\") || /^[a-z][a-z0-9+.-]*:/i.test(rel)) return null;
  let parts: string[];
  try { parts = decodeURIComponent(rel).split("/"); } catch { return null; }
  const out: string[] = [];
  for (const x of parts) {
    if (x === "" || x === ".") continue;
    if (x.includes("\0") || x.includes("\\")) return null;
    if (x === "..") {
      if (!out.length) return null; // above the page's folder
      out.pop();
    } else out.push(x);
  }
  if (!out.length) return null;
  const dir = parentOfLocal(page);
  return dir.endsWith("/") ? dir + out.join("/") : `${dir}/${out.join("/")}`;
}
const isDark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches;
const raw = (p: string) => `/api/v1/local/raw?path=${encodeURIComponent(p)}`;

export default function LocalEditor({ openRequest, renamed, onActive, onChat, onAsk }: {
  /** a file to open (from the panel) */
  openRequest: { path: string; at: number } | null;
  /** a file / folder was renamed (new path) or deleted (null) */
  renamed: { from: string; to: string | null; at: number } | null;
  onActive: (path: string | null) => void;
  /** chat with the agent about a file */
  onChat?: (path: string) => void;
  /** ask the agent about a selected part of a file */
  onAsk?: (path: string, quote: LocalQuote) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const [sel, setSel] = useState<(LocalQuote & { x: number; y: number }) | null>(null);
  const host = useRef<HTMLDivElement>(null);
  const ed = useRef<M.editor.IStandaloneCodeEditor | null>(null);
  const [tabs, setTabs] = useState<Tab[]>([]);
  const tabsRef = useRef<Tab[]>([]);
  tabsRef.current = tabs;
  const [active, setActive] = useState<string | null>(null);
  const activeRef = useRef<string | null>(null);
  activeRef.current = active;
  const base = useRef(new Map<string, { sha: string; version: number }>());
  const views = useRef(new Map<string, M.editor.ICodeEditorViewState | null>());
  const [err, setErr] = useState<string | null>(null);
  const [cursor, setCursor] = useState<{ line: number; col: number } | null>(null);
  const [mdPreview, setMdPreview] = useState<Record<string, boolean>>({});
  const [mdText, setMdText] = useState("");
  const blameRef = useRef<BlameHandle | null>(null);
  const [blame, setBlame] = useState<BlameState | "loading">(null);
  const [inRepo, setInRepo] = useState(false);
  // a file on a machine: the machine is the URI's authority (models of the same path on two machines are apart)
  const uriPaths = useRef(new Map<string, string>());
  const uri = (p: string) => {
    const { machine, path } = splitLocal(p);
    const u = machine ? monaco.Uri.from({ scheme: "file", authority: machine, path }) : monaco.Uri.file(p);
    uriPaths.current.set(u.toString(), p);
    return u;
  };
  const pathOf = (u: M.Uri) => uriPaths.current.get(u.toString()) ?? u.path;
  const model = (p: string) => monaco.editor.getModel(uri(p));

  useEffect(() => onActive(active), [active, onActive]);

  const show = useCallback((p: string) => {
    const e = ed.current;
    const cur = e?.getModel();
    if (e && cur && pathOf(cur.uri) !== p) views.current.set(pathOf(cur.uri), e.saveViewState());
    const m = model(p);
    if (e && m && cur !== m) {
      e.setModel(m);
      const v = views.current.get(p);
      if (v) e.restoreViewState(v);
      e.updateOptions({ readOnly: !!tabsRef.current.find((t) => t.path === p)?.readonly });
    }
    setActive(p);
    if (m) setMdText(m.getValue());
    setTimeout(() => e?.focus(), 0);
  }, []);

  const openFile = useCallback(async (p: string) => {
    setErr(null);
    if (!tabsRef.current.some((t) => t.path === p)) {
      let tab: Tab;
      if (IMAGE.test(p) && !/\.svg$/i.test(p)) tab = { path: p, dirty: false, kind: "image", stale: null, readonly: true };
      else {
        let f: { text: string | null; sha256: string | null; binary: boolean; too_large: boolean; writable: boolean; size: number };
        try {
          f = await get(`/local/file?path=${encodeURIComponent(p)}`);
        } catch (e) {
          setErr((e as ApiError).message);
          return;
        }
        if (f.binary || f.text === null) {
          tab = { path: p, dirty: false, kind: IMAGE.test(p) ? "image" : "binary", stale: null, readonly: true,
            note: f.too_large ? `${f.size.toLocaleString()} bytes — too large to edit here` : `${f.size.toLocaleString()} bytes — binary or not UTF-8 text` };
        } else {
          registerLanguages();
          const m = model(p) ?? monaco.editor.createModel(f.text, langFor(p), uri(p));
          base.current.set(p, { sha: f.sha256!, version: m.getAlternativeVersionId() });
          m.onDidChangeContent(() => {
            const b = base.current.get(p);
            const dirty = !!b && m.getAlternativeVersionId() !== b.version;
            setTabs((ts) => ts.map((t) => (t.path === p && t.dirty !== dirty ? { ...t, dirty } : t)));
            if (activeRef.current === p) setMdText(m.getValue());
          });
          tab = { path: p, dirty: false, kind: "text", stale: null, readonly: !f.writable, sha: f.sha256! };
        }
      }
      tabsRef.current = [...tabsRef.current, tab];
      setTabs(tabsRef.current);
    }
    show(p);
  }, [show]);

  const save = useCallback(async (p: string, overwrite = false): Promise<void> => {
    const t = tabsRef.current.find((x) => x.path === p);
    const m = model(p);
    const b = base.current.get(p);
    if (!t || !m || !b || t.kind !== "text") return;
    const text = m.getValue();
    const version = m.getAlternativeVersionId();
    try {
      const r = await put<{ sha256: string }>("/local/file", { path: p, text, base_sha256: b.sha });
      base.current.set(p, { sha: r.sha256, version });
      setTabs((ts) => ts.map((x) => (x.path === p ? { ...x, dirty: m.getAlternativeVersionId() !== version, stale: null, sha: r.sha256 } : x)));
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "FILE_CHANGED") {
        const cur = (ae.details?.current_sha256 as string | null) ?? null;
        if (overwrite || window.confirm(`${p} changed on disk since you opened it.\n\nOK: overwrite it with your version.\nCancel: keep your edits unsaved.`)) {
          if (cur === null) {
            const r = await put<{ sha256: string }>("/local/file", { path: p, text, create: true });
            base.current.set(p, { sha: r.sha256, version });
            setTabs((ts) => ts.map((x) => (x.path === p ? { ...x, dirty: false, stale: null, sha: r.sha256 } : x)));
            return;
          }
          base.current.set(p, { sha: cur, version: b.version });
          return save(p, true);
        }
        setTabs((ts) => ts.map((x) => (x.path === p ? { ...x, stale: cur === null ? "deleted" : "changed" } : x)));
      } else setErr(ae.message);
    }
  }, []);
  const saveRef = useRef(save);
  saveRef.current = save;

  const reload = useCallback(async (p: string) => {
    const m = model(p);
    if (!m) return;
    try {
      const f = await get<{ text: string | null; sha256: string }>(`/local/file?path=${encodeURIComponent(p)}`);
      if (f.text === null) return;
      if (f.text !== m.getValue()) {
        m.pushEditOperations([], [{ range: m.getFullModelRange(), text: f.text }], () => null);
        m.pushStackElement();
      }
      base.current.set(p, { sha: f.sha256, version: m.getAlternativeVersionId() });
      setTabs((ts) => ts.map((x) => (x.path === p ? { ...x, dirty: false, stale: null, sha: f.sha256 } : x)));
    } catch (e) {
      if ((e as ApiError).code === "FILE_NOT_FOUND") setTabs((ts) => ts.map((x) => (x.path === p ? { ...x, stale: "deleted" } : x)));
    }
  }, []);

  const close = (p: string, force = false) => {
    const t = tabsRef.current.find((x) => x.path === p);
    if (!force && t?.dirty && !window.confirm(`${p} has unsaved changes. Close it anyway?`)) return;
    const rest = tabsRef.current.filter((x) => x.path !== p);
    tabsRef.current = rest;
    setTabs(rest);
    model(p)?.dispose();
    // an HTML file opens rendered again (a Markdown file keeps its last choice)
    if (HTML.test(p)) setMdPreview((x) => { const n = { ...x }; delete n[p]; return n; });
    base.current.delete(p);
    views.current.delete(p);
    if (activeRef.current === p) {
      if (rest.length) show(rest[rest.length - 1].path);
      else { ed.current?.setModel(null); setActive(null); }
    }
  };

  const closeMany = (paths: string[], keep: string | null) => {
    const dirty = tabsRef.current.filter((t) => paths.includes(t.path) && t.dirty);
    if (dirty.length && !window.confirm(`${dirty.length === 1 ? dirty[0].path + " has" : dirty.length + " files have"} unsaved changes. Close anyway?`)) return;
    for (const p of paths) close(p, true);
    if (keep && tabsRef.current.some((t) => t.path === keep)) show(keep);
  };
  const tabMenu = useTabMenu();

  // editor
  useEffect(() => {
    if (!host.current) return;
    const e = monaco.editor.create(host.current, {
      model: null, automaticLayout: true, theme: isDark() ? "vs-dark" : "vs", fontSize: 13, minimap: { enabled: true },
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace", renderWhitespace: "selection",
      stickyScroll: { enabled: true }, bracketPairColorization: { enabled: true }, wordBasedSuggestions: "allDocuments", fixedOverflowWidgets: true,
    });
    ed.current = e;
    e.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => { if (activeRef.current) void saveRef.current(activeRef.current); });
    // git blame of the cursor's line; unsaved edits are sent along so the line numbers match what is shown
    const bl = attachBlame(e, {
      fetch: (m, line) => {
        const p = pathOf(m.uri);
        const b = base.current.get(p);
        const dirty = !b || m.getAlternativeVersionId() !== b.version;
        return post<BlameInfo>("/local/blame", { path: p, line, text: dirty ? m.getValue() : null });
      },
      onState: setBlame,
    });
    blameRef.current = bl;
    const subs: M.IDisposable[] = [
      { dispose: () => bl.dispose() },
      e.onDidChangeCursorPosition((ev) => setCursor({ line: ev.position.lineNumber, col: ev.position.column })),
      e.onDidChangeCursorSelection((ev) => {
        const m = e.getModel();
        const r = ev.selection;
        const text = m && !r.isEmpty() ? m.getValueInRange(r) : "";
        const at = text.trim() ? e.getScrolledVisiblePosition(r.getEndPosition()) : null;
        if (!at || !host.current || !root.current) { setSel(null); return; }
        const h = host.current.getBoundingClientRect();
        const o = root.current.getBoundingClientRect();
        const last = r.endColumn === 1 && r.endLineNumber > r.startLineNumber ? r.endLineNumber - 1 : r.endLineNumber;
        setSel({ text, lines: [r.startLineNumber, last], x: h.left - o.left + at.left, y: h.top - o.top + at.top + at.height + 4 });
      }),
      e.onDidScrollChange(() => setSel(null)),
      monaco.languages.registerDocumentSymbolProvider("*", {
        displayName: "local outline",
        provideDocumentSymbols: (m) => (m.uri.scheme === "file" && tabsRef.current.some((t) => t.path === pathOf(m.uri)) ? outline(m.getLanguageId(), m) : undefined),
      }),
    ];
    const before = (ev: BeforeUnloadEvent) => { if (tabsRef.current.some((t) => t.dirty)) { ev.preventDefault(); ev.returnValue = ""; } };
    window.addEventListener("beforeunload", before);
    // reopen the tabs of the last visit
    const saved = JSON.parse(localStorage.getItem("waw.local.tabs") || "null") as { tabs: string[]; active: string | null } | null;
    void (async () => {
      for (const p of saved?.tabs ?? []) await openFile(p);
      if (saved?.active && tabsRef.current.some((t) => t.path === saved.active)) show(saved.active);
    })();
    return () => {
      window.removeEventListener("beforeunload", before);
      subs.forEach((s) => s.dispose());
      e.dispose();
      for (const t of tabsRef.current) model(t.path)?.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => { localStorage.setItem("waw.local.tabs", JSON.stringify({ tabs: tabs.map((t) => t.path), active })); }, [tabs, active]);
  useEffect(() => { if (openRequest) void openFile(openRequest.path); }, [openRequest, openFile]);
  useEffect(() => {
    if (!renamed) return;
    for (const t of tabsRef.current.filter((x) => x.path === renamed.from || x.path.startsWith(renamed.from + "/"))) {
      if (renamed.to && !t.dirty) { const np = renamed.to + t.path.slice(renamed.from.length); close(t.path); void openFile(np); }
      else setTabs((ts) => ts.map((x) => (x.path === t.path ? { ...x, stale: "deleted" } : x)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [renamed]);
  // follow the disk (other editors, the agent, git, the terminal)
  useEffect(() => {
    const tick = async () => {
      const list = tabsRef.current.filter((t) => t.kind === "text");
      if (!list.length || document.visibilityState !== "visible") return;
      try {
        const r = await post<{ sha256: Record<string, string | null> }>("/local/stat", { paths: list.map((t) => t.path) });
        for (const t of list) {
          const disk = r.sha256[t.path];
          const b = base.current.get(t.path);
          if (!b || disk === undefined || disk === b.sha) continue; // (undefined: its machine cannot be reached now)
          if (disk === null) setTabs((ts) => ts.map((x) => (x.path === t.path ? { ...x, stale: "deleted" } : x)));
          else if (!t.dirty) await reload(t.path);
          else setTabs((ts) => ts.map((x) => (x.path === t.path ? { ...x, stale: "changed" } : x)));
        }
      } catch {
        /* offline */
      }
    };
    const iv = setInterval(() => void tick(), 4000);
    return () => clearInterval(iv);
  }, [reload]);

  useEffect(() => setSel(null), [active]);
  // Blame is offered for files in a Git repository
  const activeText = tabs.find((t) => t.path === active)?.kind === "text";
  useEffect(() => {
    setInRepo(false);
    blameRef.current?.setRepo(false);
    if (!active || !activeText) return;
    let alive = true;
    const dir = active.slice(0, active.lastIndexOf("/")) || active;
    void cachedRepo(`local:${dir}`, () => get<{ repo: boolean }>(`/local/git?path=${encodeURIComponent(active)}`)).then((r) => {
      if (!alive) return;
      setInRepo(r);
      blameRef.current?.setRepo(r);
    });
    return () => { alive = false; };
  }, [active, activeText]);
  const tab = tabs.find((t) => t.path === active) ?? null;
  const canAsk = !!onAsk && !!tab;
  // a selection in the Markdown preview: its lines when the text is found as is in the source
  const previewSelection = () => {
    const ws = window.getSelection();
    const text = ws && !ws.isCollapsed ? ws.toString() : "";
    if (!ws || !text.trim() || !root.current) { setSel(null); return; }
    const r = ws.getRangeAt(0).getBoundingClientRect();
    const o = root.current.getBoundingClientRect();
    const i = mdText.indexOf(text.trim());
    const lines: [number, number] | null = i < 0 ? null
      : [mdText.slice(0, i).split("\n").length, mdText.slice(0, i + text.trim().length).split("\n").length];
    setSel({ text, lines, x: r.right - o.left, y: r.bottom - o.top + 4 });
  };
  const isMd = !!tab && tab.kind === "text" && ["markdown", "mdx"].includes(langFor(tab.path));
  const isHtml = !!tab && tab.kind === "text" && HTML.test(tab.path);
  const preview = (isMd || isHtml) && mdPreview[tab!.path] !== false; // Markdown and HTML open in preview
  const html = useMemo(() => {
    if (!preview || !isMd || !tab) return "";
    const { machine, path } = splitLocal(tab.path);
    return renderMarkdown(mdText, path, { imageUrl: (p) => raw(onMachine(machine, "/" + p)) });
  }, [preview, isMd, mdText, tab]);
  const showEditor = !!tab && tab.kind === "text" && !preview;
  return (
    <div className="local-editor webide" data-testid="local-editor" ref={root}
      onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); if (active) void save(active); } }}>
      <div className="webide-tabs" role="tablist">
        {tabs.map((t) => (
          <div key={t.path} role="tab" aria-selected={t.path === active} className={`webide-tab ${t.path === active ? "active" : ""} ${t.stale ? "stale" : ""}`}
            onClick={() => show(t.path)} onAuxClick={(e) => { if (e.button === 1) close(t.path); }} onContextMenu={(e) => tabMenu.open(e, t.path)} title={t.path} data-testid="local-tab" data-path={t.path}>
            <span className="webide-tab-name">{t.path.split("/").pop()}</span>
            <button className="webide-tab-close" onClick={(e) => { e.stopPropagation(); close(t.path); }} aria-label={`Close ${t.path}`} data-dirty={t.dirty ? "1" : "0"}>{t.dirty ? "●" : "×"}</button>
          </div>
        ))}
        <TabCloseMenu at={tabMenu.at} keys={tabs.map((t) => t.path)} dirty={(p) => !!tabs.find((t) => t.path === p)?.dirty} path={(p) => p}
          onClose={closeMany} done={tabMenu.done} testId="local-tab-menu" />
      </div>
      {tab && (
        <div className="webide-crumbs muted small">
          <span className="webide-crumbs-path mono" title={tab.path}>{tab.path}</span>
          <span className="spacer" />
          {tab.readonly && tab.kind === "text" && <span className="chip">read-only</span>}
          {(isMd || isHtml) && (
            <span className="mode-switch" role="tablist">
              <button role="tab" className={preview ? "active" : ""} onClick={() => setMdPreview((x) => ({ ...x, [tab.path]: true }))}
                title={isHtml ? "The saved page, rendered in a sandbox: its scripts run with no access to the app, your files or the network" : undefined}
                data-testid={isHtml ? "local-html-preview" : "local-md-preview"}>Preview</button>
              <button role="tab" className={!preview ? "active" : ""} onClick={() => setMdPreview((x) => ({ ...x, [tab.path]: false }))}
                data-testid={isHtml ? "local-html-edit" : "local-md-edit"}>{isHtml ? "Source" : "Edit"}</button>
            </span>
          )}
          {onChat && <button className="btn small" onClick={() => onChat(tab.path)} title="Chat with the agent about this file" data-testid="local-chat-file">💬 Chat about this file</button>}
          {tab.kind === "text" && <button className="btn small" disabled={!tab.dirty} onClick={() => void save(tab.path)} data-testid="local-save">Save</button>}
        </div>
      )}
      {tab?.stale && (
        <div className="banner warn small" data-testid="local-stale">
          {tab.stale === "deleted" ? "This file was deleted or moved on disk." : "This file changed on disk while you have unsaved edits."}
          {tab.stale === "changed" && <button className="btn small" onClick={() => void reload(tab.path)}>Reload from disk (lose my edits)</button>}
          <button className="btn small" onClick={() => void save(tab.path, true)}>{tab.stale === "deleted" ? "Save again" : "Overwrite with mine"}</button>
        </div>
      )}
      {err && <div className="banner warn small" role="alert">{err} <button className="icon-btn small" onClick={() => setErr(null)}>×</button></div>}
      <div className="webide-editor" ref={host} style={{ display: showEditor ? undefined : "none" }} data-testid="local-monaco" />
      {tab && preview && isHtml && tab.dirty && (
        <div className="banner small" data-testid="local-html-unsaved">The preview shows the saved page: save (<kbd>Ctrl+S</kbd>) to see your edits.</div>
      )}
      {tab && preview && isHtml && (
        <HtmlFileView key={`${tab.path}:${tab.sha ?? ""}`} title={tab.path} onOpen={(p) => void openFile(p)} resolveLocal={(href) => linkedLocal(tab.path, href)}
          src={`/api/v1/local/html-view?path=${encodeURIComponent(tab.path)}&v=${(tab.sha ?? "").slice(0, 12)}`} />
      )}
      {preview && isMd && (
        <div className="webide-md-scroll local-md" onMouseUp={() => setTimeout(previewSelection, 0)} onScroll={() => setSel(null)} onClick={(e) => {
          const a = (e.target as HTMLElement).closest("a") as HTMLAnchorElement | null;
          if (a?.dataset.internal !== undefined) { e.preventDefault(); void openFile(onMachine(splitLocal(tab!.path).machine, "/" + a.dataset.internal)); }
        }}>
          <article className="markdown-body webide-md-body" dangerouslySetInnerHTML={{ __html: html }} data-testid="local-md-body" />
        </div>
      )}
      {canAsk && sel && (showEditor || (preview && isMd)) && (
        <button className="btn small primary local-ask-sel" style={{ left: Math.max(8, Math.min(sel.x, (root.current?.clientWidth ?? 400) - 230)), top: sel.y }}
          onMouseDown={(e) => e.preventDefault()} onClick={() => { onAsk!(tab!.path, { text: sel.text, lines: sel.lines }); setSel(null); }}
          title="Chat with the agent about the selected part of this file" data-testid="local-ask-selection">
          💬 Ask about the selection{sel.lines ? ` (${sel.lines[0] === sel.lines[1] ? `line ${sel.lines[0]}` : `lines ${sel.lines[0]}–${sel.lines[1]}`})` : ""}
        </button>
      )}
      {tab?.kind === "image" && (
        <div className="webide-viewer"><div className="image-view"><img src={raw(tab.path)} alt={tab.path} data-testid="local-image" /></div></div>
      )}
      {tab?.kind === "binary" && /\.xls[xm]$/i.test(tab.path) && <SheetView path={tab.path} download={raw(tab.path)} />}
      {tab?.kind === "binary" && !/\.xls[xm]$/i.test(tab.path) && (
        <div className="webide-empty" data-testid="local-binary">
          <div className="webide-empty-title">{tab.path.split("/").pop()}</div>
          <div className="muted small">{tab.note}</div>
          <a className="btn small" href={raw(tab.path)} download>Download</a>
        </div>
      )}
      {!tab && (
        <div className="webide-empty">
          <div className="webide-empty-title">Local files</div>
          <div className="muted small">Open a folder or a file on the left. <kbd>Ctrl+S</kbd> saves · <kbd>Ctrl+F</kbd> find · <kbd>Ctrl+Shift+O</kbd> outline · <kbd>Ctrl+Alt+B</kbd> blame the line (Git) · <kbd>F1</kbd> commands</div>
        </div>
      )}
      <div className="webide-status">
        <span>{tab ? tab.path : "Local files"}</span>
        <span className="spacer" />
        {inRepo && showEditor && (
          <button className="webide-status-btn waw-blame-status" onClick={() => { blameRef.current?.run(); ed.current?.focus(); }}
            title={blameStatus(blame).title} data-testid="local-blame">
            {blameStatus(blame).label}
          </button>
        )}
        {cursor && showEditor && <span>Ln {cursor.line}, Col {cursor.col}</span>}
        {tab?.kind === "text" && <span>{langFor(tab.path)}</span>}
      </div>
    </div>
  );
}
