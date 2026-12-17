/* Skill package editor (backend/app/skill_packages.py, docs/SKILL_PACKAGES.md): a draft of one Agent Skill package
   (SKILL.md plus its files) is edited as a list of operations against the saved version. The working tree, its diff
   against the origin and the diagnostics come from the server without writing anything; Save commits the operations
   if the draft token still matches. Text is edited by byte range of the saved file, so every byte the author did not
   touch (CRLF line endings, binary files, executable flags) stays as it was. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type React from "react";
import { TechDetails } from "./studio/TechDetails";
import { api, ApiError } from "../api";
import { renderMarkdown } from "../markdown";
import { usePersistentState } from "../persist";

// --------------------------------------------------------------------------- types
interface Entry { path: string; sha256: string; bytes: number; executable: boolean }
interface Tree { root: string; snapshot: string; identity: { digest: string; algorithm?: string }; entries: Entry[] }
interface Diag { severity: string; code: string; message: string; file?: string | null; line?: number | null; column?: number | null; repair?: string | null }
interface Reference { file: string; line: number; column: number; target: string; kind: string; path: string | null; exists: boolean }
interface Hunk { oldStart: number; oldLines: number; newStart: number; newLines: number; lines: { op: string; text: string }[] }
interface DiffFile { path: string; status: "added" | "removed" | "modified"; old: Omit<Entry, "path"> | null; new: Omit<Entry, "path"> | null; mode: boolean; content: boolean; binary?: boolean; hunks?: Hunk[] }
interface Diff { rootChanged: boolean; originRoot: string; root: string; files: DiffFile[] }
interface Origin { kind: string; label?: string; path?: string | null; transport?: string; notes?: string[]; forkedFrom?: string; identity: string; empty: boolean; [key: string]: unknown }
interface Summary { id: string; name: string; createdAt: string; savedAt: string; token: string; snapshot: string; files: number; origin: Origin; changed: boolean }
interface CheckResult { snapshot: string; identity: string; checkedAt: string; ok: boolean; errors: Diag[]; warnings: Diag[]; files: Entry[]; current?: boolean }
interface SnapshotInfo { snapshot: string; savedAt: string | null; head: boolean; files: number; checked: boolean; ok: boolean }
interface TreeView { tree: Tree; diff: Diff; diagnostics: Diag[]; references: Reference[] }
interface Draft extends Summary, TreeView { originTree: Tree; check: CheckResult | null; snapshots: SnapshotInfo[]; unchanged?: boolean }
interface Working extends TreeView { base: string; head: string; token: string; stale: boolean; dirty: boolean; file?: FileView | null }
interface FileView { path: string; sha256: string; bytes: number; executable: boolean; binary: boolean; text: string | null; hex?: string }
interface DraftList { drafts: Summary[]; host: string; limits: { maxFiles: number; maxBytes: number } }
interface ByteEdit { start: number; end: number; expected: string; replacement: string }
type Op =
  | { op: "edit"; path: string; edits: ByteEdit[] }
  | { op: "create"; path: string; content?: string; contentBase64?: string; executable?: boolean }
  | { op: "replace"; path: string; content?: string; contentBase64?: string }
  | { op: "rename"; from: string; to: string }
  | { op: "remove"; path: string }
  | { op: "mode"; path: string; executable: boolean }
  | { op: "restore"; path: string }
  | { op: "root"; name: string };

/** The Skill an Agent node of a workflow binds: what `skp:bound:<base64url JSON>` carries. */
export interface BoundRef { host: string; workflow: string; revision: number; nodePath: string[]; returnTo?: string }
interface Binding {
  schemaVersion: number; host: string; workflow: string; revision: number; nodePath: string[]; graphSchema: number; registry: string; registryDigest?: string | null; handler: string;
  role: string; skillRef: string; digest: string; outcomes: string[]; next: Record<string, unknown>; contract: Record<string, unknown>;
  sourceAccess: "readable" | "denied" | "unavailable";
}
interface Bound { binding: Binding; package: null | { root: string; snapshot: string; identity: { digest: string }; entries: Entry[]; readOnly: boolean }; diagnostics: Diag[] }

/** Where the editor's draft store is (WAW's own by default; Agent Studio embeds it on a store's project) and the
 * headers each request carries (for example the Studio principal). */
export interface SkillPackageApi { base: string; headers?: () => Record<string, string> }
const SkpApi = createContext<SkillPackageApi>({ base: "/skill-packages" });
function useSkp() {
  const c = useContext(SkpApi);
  return useMemo(() => {
    const headers = () => c.headers?.() ?? {};
    return {
      API: c.base,
      get: <T,>(path: string) => api<T>("GET", path, undefined, { headers: headers() }),
      post: <T,>(path: string, body?: unknown) => api<T>("POST", path, body ?? {}, { headers: headers() }),
      del: <T,>(path: string) => api<T>("DELETE", path, undefined, { headers: headers() }),
    };
  }, [c]);
}
const ENTRY = "SKILL.md";
const TEXT_LIMIT = 2 * 1024 * 1024; // the server shows a larger file as binary
const short = (s: string | null | undefined, n = 16) => (s ? s.replace(/^sha256:/, "").slice(0, n) : "—");
const errText = (e: unknown) => { const a = e as ApiError; return a?.code ? `${a.code}: ${a.message}` : String((e as Error)?.message ?? e); };
const when = (iso: string | null | undefined) => { if (!iso) return "—"; const d = new Date(iso); return isNaN(d.getTime()) ? iso : d.toLocaleString(); };
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const isMarkdown = (path: string) => /\.(md|markdown)$/i.test(path);
const returnKey = (id: string) => `waw.skp.return.${id}`;

interface Verification {
  available: boolean; reason: string; missing: string[]; opening: string;
  order: { step: string; offered: boolean; done: boolean; reason?: string; requires?: string; what?: string }[];
}

/** The host-supported order of test and publication (skill_verification.py): this host runs no candidate release
 * before publication, and says so; asking for it writes nothing. */
function HostTest({ url, snapshot, checked }: { url: string; snapshot: string; checked: boolean }) {
  const { get, post } = useSkp();
  const [v, setV] = useState<Verification | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  useEffect(() => {
    let on = true;
    setRefused(null);
    get<Verification>(`${url}/verification`).then((r) => { if (on) setV(r); }).catch(() => { if (on) setV(null); });
    return () => { on = false; };
  }, [url, snapshot, checked]);
  if (!v) return null;
  const ask = async () => {
    try {
      await post(`${url}/verification`, {});
    } catch (e) {
      setRefused((e as ApiError).message);
    }
  };
  return (
    <div className="skp-host-test small" data-testid="skp-host-test" data-available={String(v.available)}>
      <div><b>Order on this host:</b>{" "}
        {v.order.map((o, i) => (
          <span key={o.step} data-testid="skp-host-step" data-step={o.step} data-offered={String(o.offered)} title={o.reason ?? o.what ?? ""}
            className={o.offered ? "" : "muted"}>{i ? " → " : ""}{o.offered ? o.step : <s>{o.step}</s>}{o.done ? " ✓" : ""}</span>
        ))}
      </div>
      {!v.available && <div className="muted" data-testid="skp-host-test-gap">Host test not available: {v.reason}.{" "}
        <button type="button" className="btn small" onClick={() => void ask()} data-testid="skp-host-test-run">Run host test…</button></div>}
      {refused && <div className="error-text" role="alert" data-testid="skp-host-test-refused">{refused}</div>}
      <div className="muted">{v.opening}.</div>
    </div>
  );
}

// --------------------------------------------------------------------------- bytes
const utf8 = new TextEncoder();

function toBase64(bytes: Uint8Array): string {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, Array.from(bytes.subarray(i, i + 0x8000)));
  return btoa(s);
}

/** The id of the read-only view of a bound Skill (`agentSys` value): `skp:bound:<base64url JSON>`. */
export function boundSkillId(ref: BoundRef): string {
  return `skp:bound:${toBase64(utf8.encode(JSON.stringify(ref))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")}`;
}

/** Asks the app to show a Skill package draft (`skp:<id>`) or a bound Skill (`boundSkillId(...)`); App listens. */
export function openSkillPackage(id: string) {
  window.dispatchEvent(new CustomEvent("waw:open-skill-package", { detail: { id } }));
}

function parseBound(text: string): BoundRef | null {
  try {
    const bin = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
    const v = JSON.parse(new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0))));
    if (typeof v?.host !== "string" || typeof v.workflow !== "string" || !Number.isInteger(v.revision) || !Array.isArray(v.nodePath) || v.nodePath.some((p: unknown) => typeof p !== "string")) return null;
    return { host: v.host, workflow: v.workflow, revision: v.revision, nodePath: v.nodePath, returnTo: typeof v.returnTo === "string" ? v.returnTo : undefined };
  } catch {
    return null;
  }
}

// --------------------------------------------------------------------------- text edits by original byte range
/** The text as a textarea holds it (CRLF and a lone CR are one LF) and, for each of its positions, the position in
 * the raw text: a shown line break maps to the start of the raw one, so a range of shown text never cuts a CRLF. */
function shown(raw: string): { text: string; at: Uint32Array } {
  const at = new Uint32Array(raw.length + 1);
  const parts: string[] = [];
  let from = 0, n = 0;
  for (let i = 0; i < raw.length; i++) {
    at[n++] = i;
    if (raw.charCodeAt(i) !== 13) continue;
    parts.push(raw.slice(from, i), "\n");
    if (raw.charCodeAt(i + 1) === 10) i++;
    from = i + 1;
  }
  parts.push(raw.slice(from));
  at[n] = raw.length;
  return { text: parts.join(""), at: at.subarray(0, n + 1) };
}

/** The line ending new lines of a file get: CRLF when the file has more CRLF than bare LF. */
function lineEnding(raw: string): string {
  const crlf = raw.split("\r\n").length - 1;
  return crlf > raw.split("\n").length - 1 - crlf ? "\r\n" : "\n";
}

function splitLines(text: string): string[] {
  const out: string[] = [];
  let from = 0;
  for (let i = text.indexOf("\n"); i >= 0; i = text.indexOf("\n", from)) { out.push(text.slice(from, i + 1)); from = i + 1; }
  if (from < text.length) out.push(text.slice(from));
  return out;
}

/** The runs of lines that differ: [start in a, end in a, start in b, end in b), by longest common subsequence. */
function lineHunks(a: string[], b: string[]): [number, number, number, number][] {
  const n = a.length, m = b.length;
  if (!n || !m || n * m > 4_000_000) return n || m ? [[0, n, 0, m]] : [];
  const w = m + 1;
  const lcs = new Uint16Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) lcs[i * w + j] = a[i] === b[j] ? lcs[(i + 1) * w + j + 1] + 1 : Math.max(lcs[(i + 1) * w + j], lcs[i * w + j + 1]);
  const out: [number, number, number, number][] = [];
  let i = 0, j = 0, open: [number, number] | null = null;
  const close = () => { if (open) out.push([open[0], i, open[1], j]); open = null; };
  while (i < n && j < m) {
    if (a[i] === b[j]) { close(); i++; j++; continue; }
    open ??= [i, j];
    if (lcs[(i + 1) * w + j] >= lcs[i * w + j + 1]) i++; else j++;
  }
  if (i < n || j < m) open ??= [i, j];
  i = n; j = m;
  close();
  return out;
}

/** The byte ranges of `raw` (the file as saved) that turn it into what the textarea holds. Only the lines the author
 * changed are in a range, and inside a changed line only the changed part: the other bytes are not sent, so they
 * stay as saved. A line break the author typed gets the file's own line ending. */
function deriveEdits(raw: string, text: string): ByteEdit[] {
  const { text: base, at } = shown(raw);
  if (base === text) return [];
  const eol = lineEnding(raw);
  const a = splitLines(base), b = splitLines(text);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const starts = [0];
  for (const line of a) starts.push(starts[starts.length - 1] + line.length);
  const spans: { from: number; to: number; replacement: string }[] = [];
  for (const [a1, a2, b1, b2] of lineHunks(a.slice(head, a.length - tail), b.slice(head, b.length - tail))) {
    const oldSeg = base.slice(starts[head + a1], starts[head + a2]);
    const newSeg = b.slice(head + b1, head + b2).join("");
    const max = Math.min(oldSeg.length, newSeg.length);
    let p = 0;
    while (p < max && oldSeg.charCodeAt(p) === newSeg.charCodeAt(p)) p++;
    if (p && (oldSeg.charCodeAt(p - 1) & 0xfc00) === 0xd800) p--; // not between the halves of a surrogate pair
    let s = 0;
    while (s < max - p && oldSeg.charCodeAt(oldSeg.length - 1 - s) === newSeg.charCodeAt(newSeg.length - 1 - s)) s++;
    if (s && (oldSeg.charCodeAt(oldSeg.length - s) & 0xfc00) === 0xdc00) s--;
    spans.push({ from: at[starts[head + a1] + p], to: at[starts[head + a2] - s], replacement: newSeg.slice(p, newSeg.length - s).replace(/\n/g, eol) });
  }
  const out: ByteEdit[] = [];
  let pos = 0, bytes = 0;
  for (const sp of spans) {
    bytes += utf8.encode(raw.slice(pos, sp.from)).length;
    const expected = raw.slice(sp.from, sp.to);
    const start = bytes;
    bytes += utf8.encode(expected).length;
    pos = sp.to;
    if (expected !== sp.replacement) out.push({ start, end: bytes, expected, replacement: sp.replacement });
  }
  return out;
}

/** The index of the last operation that gives `path` its content or its name (-1: none does). */
function lastTouch(ops: Op[], path: string): number {
  const hits = (p: string) => p === path || path.startsWith(p + "/");
  for (let i = ops.length - 1; i >= 0; i--) {
    const o = ops[i];
    if (o.op === "rename" ? hits(o.from) || hits(o.to) : o.op !== "mode" && o.op !== "root" && hits(o.path)) return i;
  }
  return -1;
}

function describe(o: Op): string {
  switch (o.op) {
    case "edit": return `Edit ${o.path}: ${plural(o.edits.length, "byte range")} (${o.edits.map((e) => `${e.start}–${e.end}`).slice(0, 4).join(", ")}${o.edits.length > 4 ? ", …" : ""})`;
    case "create": return `New file ${o.path}${o.contentBase64 !== undefined ? " (uploaded)" : ""}`;
    case "replace": return `Replace the content of ${o.path} (uploaded)`;
    case "rename": return `Move ${o.from} → ${o.to}`;
    case "remove": return `Remove ${o.path}`;
    case "mode": return `${o.path}: executable ${o.executable ? "on" : "off"}`;
    case "restore": return `Restore ${o.path} from the origin`;
    case "root": return `Rename the package to ${o.name}`;
  }
}

// --------------------------------------------------------------------------- unsaved work that outlives the view
/* The operations not saved yet, per draft, and for each `edit` operation the raw text it was derived from. They are
   kept here (not in the component) so leaving the view by another way than the list never drops the author's text. */
const stash = new Map<string, { base: string; token: string; ops: Op[] }>();
const baseOf = new WeakMap<Op, string>();
const binaryOf = new Map<string, boolean>(); // by content sha256
let stashVersion = 0;
const stashSubs = new Set<() => void>();
const onUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
const stashChanged = () => {
  stashVersion++;
  // the browser asks before the page is closed or reloaded while any draft has unsaved operations
  if (stash.size) window.addEventListener("beforeunload", onUnload); else window.removeEventListener("beforeunload", onUnload);
  stashSubs.forEach((f) => f());
};
const useStash = () => useSyncExternalStore((f) => { stashSubs.add(f); return () => { stashSubs.delete(f); }; }, () => stashVersion);
// A project package can stay mounted behind the shared workspace. Only consult the
// editor belonging to the list being used, even if both stores have the same draft id.
const leaveGuards = new Map<string, () => Promise<boolean>>();
let flash: string | null = null;

/** Before the open draft is left: asks Save / Discard / Cancel when it has unsaved operations. False: stay. */
export function leaveSkillPackage(base = "/skill-packages"): Promise<boolean> {
  return leaveGuards.get(base)?.() ?? Promise.resolve(true);
}

// --------------------------------------------------------------------------- safe preview
function frontmatter(text: string): { keys: [string, string][]; state: "ok" | "missing" | "unterminated"; body: string } {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  if (lines[0]?.trim() !== "---") return { keys: [], state: "missing", body: text };
  const end = lines.findIndex((l, i) => i > 0 && l.trim() === "---");
  const keys: [string, string][] = [];
  for (const l of lines.slice(1, end < 0 ? undefined : end)) {
    const m = /^([A-Za-z0-9_-]+)\s*:\s*(.*)$/.exec(l);
    if (!m) continue;
    let v = m[2].trim();
    if (/^".*"$/.test(v)) { try { v = String(JSON.parse(v)); } catch { /* shown as written */ } }
    keys.push([m[1], v]);
  }
  return end < 0 ? { keys, state: "unterminated", body: "" } : { keys, state: "ok", body: lines.slice(end + 1).join("\n") };
}

/** Markdown through the app's sanitising renderer, then made inert: no element that loads or runs anything is left.
 * An image becomes a line of text, a link to a package file selects that file, a remote link opens only on a click
 * (rel="noreferrer noopener"). Everything is done in a <template>, whose content never loads. */
function safePreview(src: string, path: string): string {
  const tpl = document.createElement("template");
  tpl.innerHTML = renderMarkdown(src, path, { imageUrl: (rel) => `skp-file:${rel}` });
  tpl.content.querySelectorAll("img, picture, video, audio, source, track, iframe, frame, object, embed, link, meta, base, form, input, button, textarea, select, script, style, svg, math, canvas").forEach((el) => {
    if (el.tagName !== "IMG") { el.remove(); return; }
    const src = el.getAttribute("src") || "";
    const from = src.length > 160 ? `${src.slice(0, 160)}…` : src;
    const span = document.createElement("span");
    span.className = "skp-inert";
    span.setAttribute("data-testid", "skp-inert-image");
    span.textContent = `[image${el.getAttribute("alt") ? ` “${el.getAttribute("alt")}”` : ""}: ${from.startsWith("skp-file:") ? from.slice(9) : from || "no source"} · not loaded]`;
    el.replaceWith(span);
  });
  tpl.content.querySelectorAll("*").forEach((el) => {
    for (const a of Array.from(el.attributes)) if (/^(on|src|srcset|poster|background|ping|action|formaction|style$)/i.test(a.name)) el.removeAttribute(a.name);
  });
  tpl.content.querySelectorAll("a").forEach((a) => {
    const href = a.getAttribute("href") || "";
    const internal = a.getAttribute("data-internal");
    const external = a.hasAttribute("data-external");
    for (const n of ["data-internal", "data-external", "data-anchor", "target", "rel"]) a.removeAttribute(n);
    if (external) {
      a.setAttribute("rel", "noreferrer noopener");
      a.setAttribute("target", "_blank");
      a.setAttribute("referrerpolicy", "no-referrer");
      a.setAttribute("title", `${href} (opens only when you follow it)`);
    } else if (internal !== null) {
      a.setAttribute("href", "#");
      a.setAttribute("data-skp-path", internal);
      a.setAttribute("title", `${internal} (a file of this package)`);
    } else if (href.startsWith("#")) {
      a.setAttribute("data-skp-anchor", href.slice(1));
    } else {
      a.removeAttribute("href");
    }
  });
  return tpl.innerHTML;
}

// --------------------------------------------------------------------------- small parts
/** An in-app dialog: Escape or a click outside cancels; Cancel has the focus unless the dialog has a field. */
function Dialog({ id, title, onCancel, children, buttons, field }: { id: string; title: string; onCancel: () => void; children?: React.ReactNode; buttons?: React.ReactNode; field?: boolean }) {
  const cancel = useRef<HTMLButtonElement>(null);
  const close = useRef(onCancel);
  close.current = onCancel;
  useEffect(() => {
    if (!field) cancel.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close.current(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [field]);
  return (
    <div className="confirm-backdrop" onClick={onCancel}>
      <div className="confirm-box skp-dialog" role="alertdialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()} data-testid={`${id}-dialog`}>
        <div className="confirm-title">{title}</div>
        {children}
        <div className="row confirm-buttons">
          <span className="spacer" />
          <button type="button" ref={cancel} className="btn" onClick={onCancel} data-testid={`${id}-cancel`}>Cancel</button>
          {buttons}
        </div>
      </div>
    </div>
  );
}

function DiagRow({ d, onOpen }: { d: Diag; onOpen?: (path: string, line?: number | null) => void }) {
  const where = d.file ? `${d.file}${d.line ? `:${d.line}${d.column ? `:${d.column}` : ""}` : ""}` : "package";
  return (
    <div className={`skp-diag ${d.severity}`} data-testid="skp-diagnostic" data-code={d.code} data-severity={d.severity}>
      <span className={`chip skp-sev ${d.severity}`}>{d.severity}</span>
      <span className="mono small">{d.code}</span>
      {d.file && onOpen ? <button type="button" className="skp-link mono small" onClick={() => onOpen(d.file!, d.line)} data-testid="skp-diagnostic-open" title="Show this place in the source">{where}</button>
        : <span className="mono small muted">{where}</span>}
      <span className="skp-diag-text">{d.message}{d.repair && <span className="muted"> {d.repair}</span>}</span>
    </div>
  );
}

function BinaryInfo({ f }: { f: FileView }) {
  const hex = (f.hex ?? "").match(/.{1,2}/g) ?? [];
  const rows: string[] = [];
  for (let i = 0; i < hex.length; i += 16) rows.push(`${i.toString(16).padStart(4, "0")}  ${hex.slice(i, i + 16).join(" ")}`);
  return (
    <div className="skp-binary" data-testid="skp-binary">
      <div><strong>binary – preserved byte for byte</strong></div>
      <div className="muted small">It is not shown as text and cannot be edited here; it can be replaced by an upload, moved, removed, and its executable flag can be changed.</div>
      <div className="small">size <span className="mono" data-testid="skp-binary-size">{f.bytes}</span> bytes
        <TechDetails rows={[["SHA-256", <span data-testid="skp-binary-sha">{f.sha256}</span>]]} /></div>
      <pre className="skp-hex" data-testid="skp-binary-hex" aria-label={`First ${hex.length} bytes of ${f.path}`}>{rows.join("\n") || "(empty)"}</pre>
    </div>
  );
}

const readBytes = async (f: File) => new Uint8Array(await f.arrayBuffer());

// --------------------------------------------------------------------------- the editor of one draft
type Tab = "preview" | "diff" | "diagnostics" | "review" | "export";
const TABS: [Tab, string][] = [["preview", "Preview"], ["diff", "Diff"], ["diagnostics", "Diagnostics"], ["review", "Review"], ["export", "Export"]];
interface EditorProps { id: string; onOpen: (id: string) => void; onReturn: (to: string) => void; onChanged: () => void; onClosed: () => void }

function Editor({ id, onOpen, onReturn, onChanged, onClosed }: EditorProps) {
  const { API, get, post } = useSkp();
  const [draft, setDraft] = useState<Draft | null>(null);
  // the saved version the operations are made against, and the token that lets them be saved onto it
  const [saved, setSaved] = useState<{ token: string; snapshot: string } | null>(null);
  const [ops, setOpsState] = useState<Op[]>([]);
  const [work, setWork] = useState<TreeView | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [file, setFile] = useState<FileView | null>(null);
  // the text file in the editor: `raw` is the text the next `edit` operation is derived from, `text` what is shown
  const [buf, setBuf] = useState<{ path: string; raw: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<Tab>("preview");
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{ token?: string; snapshot?: string; savedAt?: string } | null>(null);
  const [check, setCheck] = useState<CheckResult | null>(null);
  const [ask, setAsk] = useState<{ resolve: (ok: boolean) => void } | null>(null);
  const [pending, setPending] = useState<{ title: string; next: Op[]; path: string | null; affected: Reference[] } | null>(null);
  const [form, setForm] = useState<{ kind: "new" | "rename" | "root"; value: string } | null>(null);
  const [host, setHost] = useState<DraftList | null>(null);
  const [skillMd, setSkillMd] = useState<string | null>(null);
  const [exp, setExp] = useState<{ format: "directory" | "zip"; target: string; error?: string; done?: { target: string; files: number; format: string } }>({ format: "directory", target: "" });
  const [, setProbed] = useState(0);
  const live = useRef({ draft, saved, ops, sel, buf });
  live.current = { draft, saved, ops, sel, buf };
  const req = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const area = useRef<HTMLTextAreaElement>(null);
  const url = `${API}/drafts/${id}`;
  const returnHint = useMemo(() => sessionStorage.getItem(returnKey(id)), [id]);
  // a draft made from a bound Skill names the workflow it was opened from (also in another tab, or after a restart)
  const boundWf = draft?.origin.kind === "bound" && typeof draft.origin.workflow === "string" ? `wf:${draft.origin.workflow}` : null;
  const returnTo = returnHint ?? boundWf;

  const setOps = useCallback((next: Op[]) => {
    live.current.ops = next;
    setOpsState(next);
    const s = live.current.saved;
    if (next.length && s) stash.set(`${API}/${id}`, { base: s.snapshot, token: s.token, ops: next }); else stash.delete(`${API}/${id}`);
    stashChanged();
  }, [API, id]);

  /** The working tree of `next` and, with `loadFile`, the selected file as it is in that tree. Nothing is written.
   * Null: the server refused the operations, or a newer request has replaced this one. */
  const sync = useCallback(async (next: Op[], path: string | null, loadFile: boolean): Promise<TreeView | null> => {
    const n = ++req.current;
    const { draft: d, saved: s } = live.current;
    if (!d || !s) return null;
    try {
      let view: TreeView, f: FileView | null = null;
      if (!next.length && s.snapshot === d.snapshot) {
        view = d;
        if (loadFile && path && d.tree.entries.some((e) => e.path === path)) f = await get<FileView>(`${url}/file?path=${encodeURIComponent(path)}&snapshot=${s.snapshot}`);
      } else {
        const w = await post<Working>(`${url}/working`, { base: s.snapshot, ops: next, ...(loadFile && path ? { file: path } : {}) });
        view = w;
        f = w.file ?? null;
        if (w.stale) setConflict((c) => c ?? { token: w.token, snapshot: w.head });
      }
      if (n !== req.current) return null;
      setWork(view);
      if (loadFile) {
        if (f) binaryOf.set(f.sha256, f.binary);
        const b = f && !f.binary && f.text !== null ? { path: f.path, raw: f.text, text: shown(f.text).text } : null;
        live.current.buf = b;
        setFile(f);
        setBuf(b);
      }
      return view;
    } catch (e) {
      if (n === req.current) setMsg({ text: errText(e), error: true });
      return null;
    }
  }, [url]);

  /** Load the saved draft. `restore`: with the operations this draft still had unsaved when its view was left. */
  const load = useCallback(async (restore: boolean) => {
    window.clearTimeout(timer.current);
    try {
      const d = await get<Draft>(url);
      const st = restore ? stash.get(`${API}/${id}`) : undefined;
      const s = st ? { token: st.token, snapshot: st.base } : { token: d.token, snapshot: d.snapshot };
      live.current.draft = d;
      live.current.saved = s;
      setDraft(d);
      setSaved(s);
      setFailed(null);
      setOps(st?.ops ?? []);
      setCheck(d.check && d.check.snapshot === s.snapshot ? d.check : null);
      setConflict(s.snapshot !== d.snapshot ? { token: d.token, snapshot: d.snapshot, savedAt: d.savedAt } : null);
      const has = (p: string | null) => !!p && d.tree.entries.some((e) => e.path === p);
      const path = has(live.current.sel) ? live.current.sel : has(ENTRY) ? ENTRY : d.tree.entries[0]?.path ?? null;
      live.current.sel = path;
      setSel(path);
      await sync(st?.ops ?? [], path, true);
      if (st) setMsg({ text: `${plural(st.ops.length, "unsaved operation")} of this draft restored: nothing you wrote was dropped.` });
    } catch (e) {
      setFailed(errText(e));
    }
  }, [id, url, setOps, sync]);
  useEffect(() => {
    if (flash) { setMsg({ text: flash }); flash = null; }
    void load(true);
    return () => window.clearTimeout(timer.current);
  }, [load]);
  useEffect(() => { get<DraftList>(`${API}/drafts`).then(setHost).catch(() => { /* the limits are shown when known */ }); }, []);

  const view: TreeView | null = work ?? draft;

  /** Typing: the file's one `edit` operation is derived again from the text it started from. */
  const onType = (text: string) => {
    const b = live.current.buf;
    if (!b || busy) return;
    const cur = live.current.ops;
    const i = lastTouch(cur, b.path);
    const prev = i >= 0 ? cur[i] : null;
    const base = prev && prev.op === "edit" && prev.path === b.path ? baseOf.get(prev) : undefined;
    const raw = base ?? b.raw;
    const edits = deriveEdits(raw, text);
    const op: Op | null = edits.length ? { op: "edit", path: b.path, edits } : null;
    if (op) baseOf.set(op, raw);
    const next = base !== undefined ? (op ? cur.map((o, k) => (k === i ? op : o)) : cur.filter((_, k) => k !== i)) : op ? [...cur, op] : cur;
    const nb = { path: b.path, raw, text };
    live.current.buf = nb;
    setBuf(nb);
    if (next !== cur) setOps(next);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void sync(live.current.ops, live.current.sel, false), 300);
  };

  /** Replace the operation list, if the server accepts it; the selected file is read again from the new tree. */
  const tryOps = useCallback(async (next: Op[], path: string | null = live.current.sel): Promise<boolean> => {
    window.clearTimeout(timer.current);
    setBusy(true);
    setMsg(null);
    let v = await sync(next, path, true);
    const has = (t: Tree | undefined) => !!t?.entries.some((e) => e.path === path);
    if (v && path && !has(v.tree) && !has(live.current.draft?.originTree)) { // the selected file is gone for good: show the entry file
      path = v.tree.entries.some((e) => e.path === ENTRY) ? ENTRY : v.tree.entries[0]?.path ?? null;
      v = await sync(next, path, true);
    }
    const ok = !!v;
    if (ok) {
      setOps(next);
      live.current.sel = path;
      setSel(path);
      setForm(null);
    }
    setBusy(false);
    return ok;
  }, [setOps, sync]);

  const select = useCallback(async (path: string | null, line?: number | null) => {
    window.clearTimeout(timer.current);
    live.current.sel = path;
    setSel(path);
    setForm(null);
    setBusy(true);
    const ok = await sync(live.current.ops, path, true);
    setBusy(false);
    if (!ok || !line) return;
    window.setTimeout(() => {
      const el = area.current, t = live.current.buf?.text;
      if (!el || t == null) return;
      const lines = t.split("\n"), at = Math.min(line, lines.length) - 1;
      const from = lines.slice(0, at).reduce((n, l) => n + l.length + 1, 0);
      el.focus();
      el.setSelectionRange(from, from + lines[at].length);
    }, 0);
  }, [sync]);

  const save = useCallback(async (): Promise<boolean> => {
    const s = live.current.saved;
    if (!s) return false;
    window.clearTimeout(timer.current);
    setBusy(true);
    setMsg(null);
    try {
      const d = await post<Draft>(`${url}/save`, { token: s.token, ops: live.current.ops });
      const ns = { token: d.token, snapshot: d.snapshot };
      live.current.draft = d;
      live.current.saved = ns;
      setDraft(d);
      setSaved(ns);
      setOps([]);
      setConflict(null);
      setCheck(d.check && d.check.snapshot === d.snapshot ? d.check : null);
      setExp((x) => ({ format: x.format, target: x.target }));
      const has = (p: string | null) => !!p && d.tree.entries.some((e) => e.path === p);
      const path = has(live.current.sel) ? live.current.sel : has(ENTRY) ? ENTRY : d.tree.entries[0]?.path ?? null;
      live.current.sel = path;
      setSel(path);
      await sync([], path, true);
      setMsg({ text: d.unchanged ? "Nothing to save: the operations leave the saved version as it is." : "Saved as snapshot. Open Details for its ID." });
      onChanged();
      return true;
    } catch (e) {
      // a conflict keeps the text and the operations exactly as they are: the author decides what happens to them
      const a = e as ApiError;
      if (a.status === 409 && a.code === "draft_conflict") setConflict(a.details as { token?: string; snapshot?: string; savedAt?: string });
      setMsg({ text: errText(e), error: true });
      return false;
    } finally {
      setBusy(false);
    }
  }, [url, setOps, sync, onChanged]);

  const fork = async () => {
    const s = live.current.saved;
    if (!s) return;
    window.clearTimeout(timer.current);
    setBusy(true);
    try {
      const d = await post<Draft>(`${url}/fork`, { base: s.snapshot, ops: live.current.ops });
      if (returnTo) sessionStorage.setItem(returnKey(d.id), returnTo);
      setOps([]); // they are the saved version of the new draft now
      flash = `Saved as a separate draft (snapshot ${short(d.snapshot)}). The draft it was made from is as it was saved elsewhere.`;
      onChanged();
      onOpen(d.id);
    } catch (e) {
      setMsg({ text: errText(e), error: true });
    }
    setBusy(false);
  };

  const runCheck = async () => {
    const s = live.current.saved;
    if (!s) return;
    setBusy(true);
    setMsg(null);
    try {
      const c = await post<CheckResult>(`${url}/check`, { snapshot: s.snapshot });
      setCheck(c);
      setDraft((d) => d && { ...d, snapshots: d.snapshots.map((x) => (x.snapshot === c.snapshot ? { ...x, checked: true, ok: c.ok } : x)) });
      onChanged();
      setMsg(c.ok ? { text: `Check passed for snapshot ${short(c.snapshot)}: it can be exported.` }
        : { text: `Check found ${plural(c.errors.length, "blocking error")} in snapshot ${short(c.snapshot)}: it can be edited and saved, not exported.`, error: true });
      setTab("export");
    } catch (e) {
      setMsg({ text: errText(e), error: true });
    }
    setBusy(false);
  };

  const doExport = async (snapshot: string) => {
    setBusy(true);
    setExp((x) => ({ format: x.format, target: x.target }));
    try {
      const r = await post<{ target: string; format: string; files: Entry[] }>(`${url}/export`, { snapshot, format: exp.format, target: exp.target.trim() });
      setExp((x) => ({ ...x, done: { target: r.target, files: r.files.length, format: r.format } }));
    } catch (e) {
      setExp((x) => ({ ...x, error: errText(e) }));
    }
    setBusy(false);
  };

  /** A move or a removal is shown with the references it would break (a trial working tree) before it is applied. */
  const propose = async (title: string, add: Op[], path: string | null) => {
    const s = live.current.saved;
    if (!s) return;
    window.clearTimeout(timer.current);
    setBusy(true);
    setMsg(null);
    try {
      const cur = live.current.ops;
      const [now, trial] = await Promise.all([
        post<Working>(`${url}/working`, { base: s.snapshot, ops: cur }),
        post<Working>(`${url}/working`, { base: s.snapshot, ops: [...cur, ...add] }),
      ]);
      const key = (r: Reference) => `${r.file}\n${r.line}\n${r.column}\n${r.target}`;
      const before = new Set(now.references.filter((r) => !r.exists).map(key));
      setPending({ title, next: [...cur, ...add], path, affected: trial.references.filter((r) => !r.exists && !before.has(key(r))) });
    } catch (e) {
      setMsg({ text: errText(e), error: true });
    }
    setBusy(false);
  };

  const upload = async (f: File | undefined, to: string | null) => {
    if (!f) return;
    const path = (to ?? "").trim() || f.name;
    const exists = !!view?.tree.entries.some((e) => e.path === path);
    const contentBase64 = toBase64(await readBytes(f));
    await tryOps([...live.current.ops, exists ? { op: "replace", path, contentBase64 } : { op: "create", path, contentBase64 }], path);
  };

  const undo = () => {
    const cur = live.current.ops, last = cur[cur.length - 1];
    if (!last) return;
    void tryOps(cur.slice(0, -1), last.op === "rename" && live.current.sel === last.to ? last.from : live.current.sel);
  };

  // leaving with unsaved operations asks first (the list, Close, Reopen and Return all come through here)
  useEffect(() => {
    const guard = () => (live.current.ops.length === 0 ? Promise.resolve(true)
      : new Promise<boolean>((resolve) => setAsk((prev) => { prev?.resolve(false); return { resolve }; })));
    leaveGuards.set(API, guard);
    return () => { if (leaveGuards.get(API) === guard) leaveGuards.delete(API); };
  }, [API]);
  const leave = async (then: () => void) => { if (await leaveSkillPackage(API)) then(); };

  // which files are binary (the tree does not say): asked once per content, a few files at a time
  const treeId = view?.tree.snapshot;
  useEffect(() => {
    const { draft: d, saved: s } = live.current;
    if (!view || !d || !s) return;
    let stop = false;
    void (async () => {
      let asked = 0;
      for (const e of view.tree.entries) {
        if (stop || asked >= 200) break;
        if (binaryOf.has(e.sha256)) continue;
        if (e.bytes > TEXT_LIMIT || e.path === live.current.buf?.path) { binaryOf.set(e.sha256, e.bytes > TEXT_LIMIT); continue; }
        asked++;
        const same = (t: Tree) => t.entries.some((x) => x.path === e.path && x.sha256 === e.sha256);
        const q = `${url}/file?path=${encodeURIComponent(e.path)}`;
        try {
          const f = s.snapshot === d.snapshot && same(d.tree) ? await get<FileView>(`${q}&snapshot=${s.snapshot}`)
            : same(d.originTree) ? await get<FileView>(`${q}&origin=true`)
            : (await post<Working>(`${url}/working`, { base: s.snapshot, ops: live.current.ops, file: e.path })).file;
          if (f && f.sha256 === e.sha256) binaryOf.set(e.sha256, f.binary);
        } catch { /* the mark stays unknown */ }
      }
      if (!stop) setProbed((v) => v + 1);
    })();
    return () => { stop = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [treeId, url]);

  // SKILL.md as it is in the working tree, for the metadata block (the editor's own text while it is open there)
  const mdSha = view?.tree.entries.find((e) => e.path === ENTRY)?.sha256 ?? null;
  const editingMd = buf?.path === ENTRY;
  useEffect(() => {
    const s = live.current.saved;
    if (!mdSha || editingMd || !s) return;
    let on = true;
    const cur = live.current.ops;
    (cur.length ? post<Working>(`${url}/working`, { base: s.snapshot, ops: cur, file: ENTRY }).then((w) => w.file ?? null)
      : get<FileView>(`${url}/file?path=${ENTRY}&snapshot=${s.snapshot}`))
      .then((f) => { if (on) setSkillMd(f?.text ?? null); }).catch(() => { if (on) setSkillMd(null); });
    return () => { on = false; };
  }, [mdSha, editingMd, url]);
  const mdText = editingMd ? buf!.text : mdSha ? skillMd : null;
  const meta = useMemo(() => (mdText == null ? null : frontmatter(mdText)), [mdText]);

  const previewHtml = useMemo(() => {
    if (tab !== "preview" || !buf || !isMarkdown(buf.path)) return null;
    return safePreview(buf.path === ENTRY ? frontmatter(buf.text).body : buf.text, buf.path);
  }, [tab, buf]);

  const rows = useMemo(() => {
    if (!view) return { files: [], removed: [] as string[] };
    const by = new Map(view.diff.files.map((f) => [f.path, f]));
    const gone = view.diff.files.filter((f) => f.status === "removed");
    const used = new Set<string>();
    const files = view.tree.entries.map((e) => {
      const d = by.get(e.path);
      let status: string = d?.status ?? "same", from: string | undefined;
      if (d?.status === "added") {
        const src = gone.find((g) => !used.has(g.path) && g.old?.sha256 === e.sha256);
        if (src) { used.add(src.path); status = "renamed"; from = src.path; }
      }
      return { ...e, status, from, mode: !!d?.mode };
    });
    return { files, removed: gone.filter((g) => !used.has(g.path)).map((g) => g.path) };
  }, [view]);

  const onPreviewClick = (e: React.MouseEvent) => {
    const a = (e.target as HTMLElement).closest("a");
    if (!a) return;
    const path = a.getAttribute("data-skp-path");
    if (path !== null) {
      e.preventDefault();
      if (view?.tree.entries.some((x) => x.path === path)) void select(path);
      else setMsg({ text: `${path} is not a file of this package.`, error: true });
    } else if (a.hasAttribute("data-skp-anchor")) {
      e.preventDefault();
    }
  };

  const shell = (body: React.ReactNode) => <div className="agentsys-view skp-view" data-testid="skp-view" data-id={id} data-mode="draft">{body}</div>;
  if (failed) {
    return shell(<>
      <div className="skp-msg error" role="alert" data-testid="skp-msg">{failed}</div>
      <div className="row skp-pad">
        {returnTo && <button type="button" className="btn" onClick={() => onReturn(returnTo)} data-testid="skp-return">Return to workflow</button>}
        <button type="button" className="btn" onClick={onClosed} data-testid="skp-close">Close</button>
      </div>
    </>);
  }
  const [details, setDetails] = usePersistentState("studio.packages.details", false);
  const [side, setSide] = useState(true);
  if (!draft || !saved || !view) return shell(<div className="muted skp-pad">Loading the draft…</div>);

  const n = ops.length;
  const entry = view.tree.entries.find((e) => e.path === sel) ?? null;
  const originEntry = draft.originTree.entries.find((e) => e.path === sel) ?? null;
  const canRestore = !!sel && !!originEntry && (!entry || entry.sha256 !== originEntry.sha256 || entry.executable !== originEntry.executable);
  const priv = view.diagnostics.filter((d) => d.code === "private_material");
  const errors = view.diagnostics.filter((d) => d.severity === "error").length;
  const checked = check && check.snapshot === saved.snapshot ? check : null;
  const count: Partial<Record<Tab, number>> = { diff: view.diff.files.length + (view.diff.rootChanged ? 1 : 0), diagnostics: view.diagnostics.length, review: n };
  const originRows = Object.entries(draft.origin).filter(([k, v]) => k !== "identity" && k !== "empty" && v != null && v !== "" && !(Array.isArray(v) && !v.length));
  const addOp = (op: Op, path: string | null = sel) => void tryOps([...live.current.ops, op], path);

  return shell(<>
    <div className="agentsys-head skp-head">
      <span className="skp-title" data-testid="skp-title">{view.tree.root}</span>
      <span className="chip">Skill package draft</span>
      <span className={n ? "skp-dirty on" : "skp-dirty muted"} data-testid="skp-dirty" data-count={n}>unsaved changes: {plural(n, "operation")}</span>
      <span className="spacer" />
      <button type="button" className="btn small primary" onClick={() => void save()} disabled={!n || busy} data-testid="skp-save" title="Save the operations as the next saved version of this draft">Save</button>
      <button type="button" className="btn small" onClick={undo} disabled={!n || busy} data-testid="skp-undo" title="Take the last unsaved operation back (the Review tab lists them)">Undo</button>
      <button type="button" className="btn small" onClick={() => void runCheck()} disabled={n > 0 || busy} data-testid="skp-check"
        title={n ? "Save first: Check examines the saved snapshot" : "Check the saved snapshot; a snapshot whose check passed can be exported"}>Check</button>
      {n > 0 && <span className="muted small" data-testid="skp-check-hint">save first</span>}
      <button type="button" className="btn small" onClick={() => void leave(() => void load(false))} disabled={busy} data-testid="skp-reopen" title="Open the saved version of this draft again">Reopen</button>
      {returnTo && <button type="button" className="btn small" onClick={() => void leave(() => onReturn(returnTo))} data-testid="skp-return" title="Back to the workflow this Skill is bound in">Return to workflow</button>}
      <span className="skp-head-sep" aria-hidden="true" />
      <button type="button" className="btn small" aria-expanded={details} aria-controls="skp-identity" onClick={() => setDetails(!details)} data-testid="skp-details"
        title={details ? "Hide the origin, draft token and saved snapshot" : "Show the origin, draft token and saved snapshot"}>{details ? "Hide details" : "Details"}</button>
      <button type="button" className="btn small" aria-expanded={side} aria-controls="skp-side" onClick={() => setSide(!side)} data-testid="skp-side-toggle"
        title={side ? "Hide the preview, changes, diagnostics and review: the editor takes the width" : "Show the preview, changes, diagnostics and review beside the editor"}>{side ? "Hide side panel" : "Side panel"}</button>
      <button type="button" className="btn small" onClick={() => void leave(onClosed)} data-testid="skp-close">Close</button>
    </div>
    <div className="skp-ident" id="skp-identity" data-testid="skp-identity" hidden={!details}>
      <span>origin <code data-testid="skp-origin" data-value={draft.origin.identity} title={`Origin identity: ${draft.origin.identity} (${draft.origin.label ?? draft.origin.kind}). It never changes for this draft.`}>{draft.origin.identity.startsWith("sha256:") ? "sha256:" : ""}{short(draft.origin.identity)}…</code></span>
      <span>draft token <code data-testid="skp-token" title="The generation of this draft: a save is accepted only with the current token">{saved.token}</code></span>
      <span>saved snapshot <code data-testid="skp-snapshot" data-value={saved.snapshot} title={`Saved snapshot: ${saved.snapshot}`}>{short(saved.snapshot)}…</code></span>
    </div>
    {msg && <div className={`skp-msg ${msg.error ? "error" : ""}`} role={msg.error ? "alert" : "status"} data-testid="skp-msg">{msg.text}</div>}
    {conflict && (
      <div className="skp-conflict" role="alert" data-testid="skp-conflict">
        <span>This draft was saved from somewhere else{conflict.savedAt ? ` (${when(conflict.savedAt)})` : ""}{conflict.snapshot ? `, as snapshot ${short(conflict.snapshot)}` : ""}.
          Your text and your {plural(n, "unsaved operation")} are kept here until you choose.</span>
        <button type="button" className="btn small" onClick={() => { setMsg(null); void load(false); }} disabled={busy} data-testid="skp-conflict-reload" title="Load the newer saved version; your unsaved operations are discarded">Reload (discard mine)</button>
        <button type="button" className="btn small primary" onClick={() => void fork()} disabled={busy} data-testid="skp-conflict-fork" title="Keep both: your version becomes a draft of its own with the same origin">Save as separate draft</button>
      </div>
    )}
    {priv.length > 0 && (
      <div className="skp-private" role="alert" data-testid="skp-private">
        <strong>Private material: review before export.</strong>
        {priv.map((d, i) => (
          <div key={i} data-testid="skp-private-item" data-severity={d.severity}>
            <span className={`chip skp-sev ${d.severity}`}>{d.severity}</span> {d.message} <span className="muted">{d.repair}</span>
          </div>
        ))}
      </div>
    )}

    <div className={`skp-panes${side ? "" : " side-folded"}`}>
      <div className="skp-explorer" data-testid="skp-explorer">
        <div className="skp-pane-head">
          <span className="panel-title">Files</span>
          <span className="muted small" data-testid="skp-file-count">{view.tree.entries.length}</span>
          <span className="spacer" />
          <button type="button" className="btn small" onClick={() => setForm({ kind: "new", value: "" })} disabled={busy} data-testid="skp-new-file" title="Add a file to the package">+ File</button>
          <button type="button" className="btn small" onClick={() => setForm({ kind: "root", value: view.tree.root })} disabled={busy} data-testid="skp-root" title="Rename the package root">Root…</button>
        </div>
        {form?.kind === "new" && (
          <form className="skp-form" onSubmit={(e) => { e.preventDefault(); const p = form.value.trim(); if (p) addOp({ op: "create", path: p, content: "" }, p); }}>
            <input autoFocus value={form.value} onChange={(e) => setForm({ kind: "new", value: e.target.value })} placeholder="references/guide.md" aria-label="Path of the new file" data-testid="skp-new-file-path" />
            <button type="submit" className="btn small primary" disabled={!form.value.trim() || busy} data-testid="skp-new-file-create">Create</button>
            <label className="btn small skp-upload" title="Add an uploaded file at this path (or under its own name)">Upload…
              <input type="file" disabled={busy} onChange={(e) => { void upload(e.target.files?.[0], form.value); e.target.value = ""; }} aria-label="Upload a file into the package" data-testid="skp-upload" /></label>
            <button type="button" className="btn small" onClick={() => setForm(null)} data-testid="skp-form-cancel">Cancel</button>
          </form>
        )}
        {form?.kind === "root" && (
          <form className="skp-form" onSubmit={(e) => { e.preventDefault(); const name = form.value.trim(); if (name && name !== view.tree.root) addOp({ op: "root", name }); else setForm(null); }}>
            <input autoFocus value={form.value} onChange={(e) => setForm({ kind: "root", value: e.target.value })} aria-label="Name of the package root" data-testid="skp-root-name" />
            <button type="submit" className="btn small primary" disabled={!form.value.trim() || busy} data-testid="skp-root-apply">Rename</button>
            <button type="button" className="btn small" onClick={() => setForm(null)} data-testid="skp-form-cancel">Cancel</button>
          </form>
        )}
        <ul className="skp-files" aria-label="Files of the package">
          {rows.files.map((f) => {
            const bin = binaryOf.get(f.sha256);
            return (
              <li key={f.path}>
                <button type="button" className={`skp-file ${f.path === sel ? "selected" : ""}`} onClick={() => void select(f.path)} aria-current={f.path === sel}
                  data-testid="skp-file" data-path={f.path} data-status={f.status} data-executable={f.executable} data-binary={bin === undefined ? "unknown" : String(bin)}
                  title={`${f.path} · ${f.bytes} bytes${f.from ? ` · renamed from ${f.from}` : ""}`}>
                  <span className="skp-file-path mono">{f.path}</span>
                  {bin && <span className="skp-mark bin" title="binary: preserved byte for byte" data-testid="skp-mark-binary">bin</span>}
                  {f.executable && <span className="skp-mark exec" title="executable" data-testid="skp-mark-exec">x</span>}
                  {f.mode && <span className="skp-mark modified" title="executable flag changed against the origin">mode</span>}
                  {f.status !== "same" && <span className={`skp-mark ${f.status}`} title={f.from ? `renamed from ${f.from}` : `${f.status} against the origin`} data-testid="skp-mark-status">{f.status === "added" ? "A" : f.status === "renamed" ? "R" : "M"}</span>}
                </button>
              </li>
            );
          })}
          {rows.removed.map((p) => (
            <li key={`-${p}`} className="skp-removed" data-testid="skp-removed" data-path={p}>
              <span className="skp-file-path mono" title={`${p} · removed against the origin`}>{p}</span>
              <span className="skp-mark removed" title="removed against the origin">D</span>
              <button type="button" className="btn small" onClick={() => addOp({ op: "restore", path: p }, p)} disabled={busy} data-testid="skp-restore-removed" aria-label={`Restore ${p} from the origin`}>Restore</button>
            </li>
          ))}
        </ul>
      </div>

      <div className="skp-editor" data-testid="skp-editor">
        {sel && entry ? (<>
          <div className="skp-pane-head">
            <span className="mono skp-file-name" data-testid="skp-file-path">{sel}</span>
            <span className="muted small" data-testid="skp-file-info">{entry.bytes} bytes</span>
            <TechDetails key={entry.sha256} rows={[["SHA-256", entry.sha256]]} />
            <span className="spacer" />
            <label className="skp-flag"><input type="checkbox" checked={entry.executable} disabled={busy} onChange={() => addOp({ op: "mode", path: sel, executable: !entry.executable })} data-testid="skp-exec" /> executable</label>
            <button type="button" className="btn small" onClick={() => setForm({ kind: "rename", value: sel })} disabled={busy} data-testid="skp-rename" title="Rename or move this file">Move…</button>
            <label className="btn small skp-upload" title="Replace the content with an uploaded file">Replace…
              <input type="file" disabled={busy} onChange={(e) => { void upload(e.target.files?.[0], sel); e.target.value = ""; }} aria-label={`Replace ${sel} by an upload`} data-testid="skp-replace" /></label>
            {canRestore && <button type="button" className="btn small" onClick={() => addOp({ op: "restore", path: sel })} disabled={busy} data-testid="skp-restore" title="The origin's file again">Restore</button>}
            <button type="button" className="btn small danger" onClick={() => void propose(`Remove ${sel}`, [{ op: "remove", path: sel }], null)} disabled={busy} data-testid="skp-remove">Remove</button>
          </div>
          {form?.kind === "rename" && (
            <form className="skp-form" onSubmit={(e) => { e.preventDefault(); const to = form.value.trim(); if (to && to !== sel) void propose(`Move ${sel} to ${to}`, [{ op: "rename", from: sel, to }], to); else setForm(null); }}>
              <input autoFocus value={form.value} onChange={(e) => setForm({ kind: "rename", value: e.target.value })} aria-label={`New path of ${sel}`} data-testid="skp-rename-to" />
              <button type="submit" className="btn small primary" disabled={!form.value.trim() || busy} data-testid="skp-rename-apply">Move</button>
              <button type="button" className="btn small" onClick={() => setForm(null)} data-testid="skp-form-cancel">Cancel</button>
            </form>
          )}
          {buf && buf.path === sel ? (<>
            <textarea ref={area} className="skp-source mono" value={buf.text} onChange={(e) => onType(e.target.value)} readOnly={busy} spellCheck={false}
              aria-label={`Source of ${sel}`} data-testid="skp-source" data-path={sel} />
            <div className="muted small skp-foot" data-testid="skp-eol">line endings: {lineEnding(buf.raw) === "\r\n" ? "CRLF" : "LF"} · an edit is saved as byte ranges of the saved file, the bytes you did not touch stay as they are</div>
          </>) : file && file.path === sel && file.binary ? <BinaryInfo f={file} />
            : <div className="muted skp-pad">Loading…</div>}
        </>) : sel ? (
          <div className="skp-pad" data-testid="skp-file-gone">
            <span className="mono">{sel}</span> is not in the working tree.
            {canRestore && <> <button type="button" className="btn small" onClick={() => addOp({ op: "restore", path: sel })} disabled={busy} data-testid="skp-restore">Restore from the origin</button></>}
          </div>
        ) : <div className="muted skp-pad">Select a file of the package.</div>}
      </div>

      <div className="skp-side" id="skp-side" hidden={!side}>
        <div className="agentsys-tabs skp-tabs" role="tablist" aria-label="Views of the package">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? "active" : ""} onClick={() => setTab(k)} data-testid={`skp-tab-${k}`}>
              {label}{count[k] ? <span className={`skp-count ${k === "diagnostics" && errors ? "error" : ""}`}>{count[k]}</span> : null}
            </button>
          ))}
        </div>
        <div className="skp-tab-body" role="tabpanel" aria-label={TABS.find(([k]) => k === tab)?.[1]}>
          {tab === "preview" && (
            <div className="skp-preview" data-testid="skp-preview" onClick={onPreviewClick}>
              <div className="muted small">Safe preview: nothing is fetched and nothing runs. Images and embedded content are shown as text; a remote link opens only when you follow it.</div>
              {!sel || !entry ? <div className="muted">Select a file.</div>
                : buf && buf.path === sel ? (isMarkdown(sel) ? (<>
                  {sel === ENTRY && meta && meta.keys.length > 0 && (
                    <table className="skp-kv" data-testid="skp-preview-meta"><tbody>{meta.keys.map(([k, v], i) => <tr key={i}><th>{k}</th><td>{v}</td></tr>)}</tbody></table>
                  )}
                  <div className="markdown-body compact" data-testid="skp-preview-body" dangerouslySetInnerHTML={{ __html: previewHtml ?? "" }} />
                </>) : <pre className="skp-plain" data-testid="skp-preview-text">{buf.text}</pre>)
                : file?.binary ? <div className="muted">No preview of a binary file: it is preserved byte for byte.</div> : null}
            </div>
          )}

          {tab === "diff" && (
            <div className="skp-diff" data-testid="skp-diff">
              <div className="muted small">The working tree against the origin ({draft.origin.label ?? draft.origin.kind}).</div>
              {view.diff.rootChanged && <div className="skp-diff-file" data-testid="skp-diff-root">Package root renamed: <span className="mono">{view.diff.originRoot}</span> → <span className="mono">{view.diff.root}</span></div>}
              {!view.diff.files.length && !view.diff.rootChanged && <div className="muted" data-testid="skp-diff-empty">No change against the origin.</div>}
              {view.diff.files.map((f) => {
                const row = rows.files.find((r) => r.path === f.path);
                return (
                  <div key={f.path} className="skp-diff-file" data-testid="skp-diff-file" data-path={f.path} data-status={f.status}>
                    <div className="skp-diff-head">
                      <span className={`skp-mark ${f.status}`}>{f.status}</span>
                      {f.new ? <button type="button" className="skp-link mono" onClick={() => void select(f.path)}>{f.path}</button> : <span className="mono">{f.path}</span>}
                      {row?.from && <span className="muted small">renamed from {row.from}</span>}
                      {f.mode && <span className="muted small">executable: {String(f.old?.executable)} → {String(f.new?.executable)}</span>}
                    </div>
                    {f.content && f.binary && <div className="muted small">binary or large content: {f.old ? `${short(f.old.sha256, 12)} (${f.old.bytes} bytes)` : "none"} → {f.new ? `${short(f.new.sha256, 12)} (${f.new.bytes} bytes)` : "none"}</div>}
                    {f.hunks?.map((h, i) => (
                      <pre key={i} className="skp-hunk">
                        <div className="skp-dl hunk">@@ -{h.oldStart},{h.oldLines} +{h.newStart},{h.newLines} @@</div>
                        {h.lines.map((l, k) => <div key={k} className={`skp-dl ${l.op === "+" ? "add" : l.op === "-" ? "del" : ""}`}>{l.op}{l.text.replace(/\n$/, "").replace(/\r/g, "␍")}</div>)}
                      </pre>
                    ))}
                  </div>
                );
              })}
            </div>
          )}

          {tab === "diagnostics" && (
            <div className="skp-diags" data-testid="skp-diagnostics">
              <div className="muted small">{n ? "Of the working tree (the saved version with your unsaved operations)." : "Of the saved snapshot."} An error blocks the export, not editing or saving.</div>
              {!view.diagnostics.length && <div className="muted" data-testid="skp-diagnostics-empty">No diagnostics.</div>}
              {view.diagnostics.map((d, i) => <DiagRow key={i} d={d} onOpen={(p, line) => void select(p, line)} />)}
            </div>
          )}

          {tab === "review" && (
            <div className="skp-review" data-testid="skp-review">
              <section className="skp-block" data-testid="skp-ops">
                <h4>Unsaved operations <span className="muted small">({n})</span></h4>
                {!n ? <div className="muted small">None: the working tree is the saved snapshot.</div> : (
                  <ol className="skp-oplist">
                    {ops.map((o, i) => (
                      <li key={i} data-testid="skp-op" data-op={o.op}>
                        <span>{describe(o)}</span>
                        <button type="button" className="btn small" onClick={() => void tryOps(ops.filter((_, k) => k !== i))} disabled={busy} data-testid="skp-op-undo" title="Take this operation back (refused when a later one needs it)">Undo</button>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
              <section className="skp-block skp-editable" aria-label="Editable metadata" data-testid="skp-meta">
                <h4>Metadata <span className="chip">editable</span></h4>
                <div className="muted small">The frontmatter of {ENTRY} as written. It is part of the package: change it in the source.</div>
                {!meta ? <div className="muted small">The package has no {ENTRY}.</div> : (<>
                  {meta.state !== "ok" && <div className="skp-warn small">The frontmatter is {meta.state}.</div>}
                  <table className="skp-kv"><tbody>{meta.keys.map(([k, v], i) => <tr key={i} data-key={k}><th>{k}</th><td>{v}</td></tr>)}</tbody></table>
                  <button type="button" className="btn small" onClick={() => void select(ENTRY, 2)} data-testid="skp-meta-edit">Edit in the source</button>
                </>)}
              </section>
              <section className="skp-block skp-readonly" aria-label="Host information, read-only" data-testid="skp-host">
                <h4>Host information <span className="chip skp-ro">read-only</span></h4>
                <div className="muted small">Kept by the server about this draft. Nothing here is a file of the package, and nothing here can be edited.</div>
                <table className="skp-kv"><tbody>
                  {originRows.map(([k, v]) => <tr key={k} data-key={`origin.${k}`}><th>origin {k}</th><td className="mono">{typeof v === "string" ? v : JSON.stringify(v)}</td></tr>)}
                  <tr data-key="origin.identity"><th>origin identity</th><td className="mono">{draft.origin.identity}{draft.origin.empty ? " (empty origin)" : ""}</td></tr>
                  <tr data-key="draft"><th>draft</th><td className="mono">{draft.id}</td></tr>
                  <tr data-key="token"><th>draft token</th><td className="mono">{saved.token}</td></tr>
                  <tr data-key="snapshot"><th>saved snapshot</th><td className="mono">sha256:{saved.snapshot}</td></tr>
                  <tr data-key="working"><th>working tree</th><td className="mono" data-testid="skp-working">{view.tree.identity.digest}</td></tr>
                  <tr data-key="saved"><th>saved</th><td>{when(draft.savedAt)} · created {when(draft.createdAt)}</td></tr>
                  <tr data-key="host"><th>host</th><td className="mono">{host?.host ?? "—"}</td></tr>
                  <tr data-key="limits"><th>limits</th><td data-testid="skp-limits">{host ? `${host.limits.maxFiles} files, ${host.limits.maxBytes} bytes per package` : "—"}</td></tr>
                </tbody></table>
              </section>
              <section className="skp-block" data-testid="skp-snapshots">
                <h4>Saved versions</h4>
                {draft.snapshots.map((s) => (
                  <div key={s.snapshot} className="small" data-testid="skp-snapshot-row" data-snapshot={s.snapshot}>
                    <span className="mono">{short(s.snapshot)}</span> · {when(s.savedAt)} · {plural(s.files, "file")} · {s.checked ? (s.ok ? "check passed" : "check failed") : "not checked"}{s.head ? " · current" : ""}
                  </div>
                ))}
              </section>
            </div>
          )}

          {tab === "export" && (
            <div className="skp-export" data-testid="skp-export-tab">
              <HostTest url={url} snapshot={saved.snapshot} checked={!!checked?.ok} />
              <div data-testid="skp-check-state" data-state={checked ? (checked.ok ? "passed" : "failed") : "unchecked"}>
                Saved snapshot <span className="mono">{short(saved.snapshot)}</span>: {checked ? `check ${checked.ok ? "passed" : "failed"} (${when(checked.checkedAt)}), ${plural(checked.errors.length, "error")}, ${plural(checked.warnings.length, "warning")}` : "not checked"}.
              </div>
              {n > 0 && <div className="skp-warn small" data-testid="skp-export-unsaved">An export writes the saved snapshot. Your {plural(n, "unsaved operation")} {n === 1 ? "is" : "are"} not in it: save, then check again.</div>}
              {checked && [...checked.errors, ...checked.warnings].map((d, i) => <DiagRow key={i} d={d} onOpen={(p, line) => void select(p, line)} />)}
              {checked?.ok ? (<>
                <table className="skp-table">
                  <thead><tr><th>path</th><th>bytes</th><th>sha256</th><th>executable</th></tr></thead>
                  <tbody>
                    {checked.files.map((f) => (
                      <tr key={f.path} data-testid="skp-export-file" data-path={f.path}>
                        <td className="mono">{f.path}</td><td>{f.bytes}</td><td className="mono" title={f.sha256}>{short(f.sha256, 12)}</td><td>{f.executable ? "yes" : "no"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <form className="skp-form" onSubmit={(e) => { e.preventDefault(); void doExport(checked.snapshot); }}>
                  <select value={exp.format} onChange={(e) => setExp({ format: e.target.value as "directory" | "zip", target: exp.target })} aria-label="Export format" data-testid="skp-export-format">
                    <option value="directory">directory</option>
                    <option value="zip">zip</option>
                  </select>
                  <input value={exp.target} onChange={(e) => setExp({ format: exp.format, target: e.target.value })} aria-label="Export target (absolute path on the server)"
                    placeholder={exp.format === "directory" ? "/absolute/folder (the package folder is created in it)" : "/absolute/path/package.zip"} data-testid="skp-export-target" />
                  <button type="submit" className="btn small primary" disabled={busy} data-testid="skp-export">Export</button>
                  <a className="btn small" href={`/api/v1${url}/archive?snapshot=${checked.snapshot}`} download={`${view.tree.root}.zip`} data-testid="skp-export-download">Download .zip</a>
                </form>
                <div className="muted small">{exp.format === "directory" ? `Creates ${exp.target.trim().replace(/\/+$/, "") || "<target>"}/${checked.files.length ? draft.tree.root : "<root>"} with exactly these files.` : "Writes the archive as this file."} An existing target is never overwritten.</div>
                {exp.error && <div className="skp-msg error" role="alert" data-testid="skp-export-error">{exp.error}</div>}
                {exp.done && <div className="skp-msg" role="status" data-testid="skp-export-result">Exported {plural(exp.done.files, "file")} as {exp.done.format} to <span className="mono">{exp.done.target}</span>.</div>}
              </>) : <div className="muted small" data-testid="skp-export-blocked">Export is offered for a saved snapshot whose check passed. {n ? "Save, then run Check." : checked ? "Fix the errors, save, and check again." : "Run Check."}</div>}
            </div>
          )}
        </div>
      </div>
    </div>

    {ask && (
      <Dialog id="skp-unsaved" title="Unsaved changes" onCancel={() => { setAsk(null); ask.resolve(false); }} buttons={<>
        <button type="button" className="btn danger" onClick={() => { setOps([]); setAsk(null); ask.resolve(true); }} data-testid="skp-unsaved-discard">Discard</button>
        <button type="button" className="btn primary" onClick={() => void save().then((ok) => { setAsk(null); ask.resolve(ok); })} disabled={busy} data-testid="skp-unsaved-save">Save</button>
      </>}>
        <div className="confirm-message">“{view.tree.root}” has {plural(n, "unsaved operation")}. Save them as the next saved version, discard them, or stay here.</div>
      </Dialog>
    )}
    {pending && (
      <Dialog id="skp-refs" title={pending.title} onCancel={() => { setPending(null); void sync(live.current.ops, live.current.sel, false); }} buttons={
        <button type="button" className="btn danger-solid" onClick={() => { const p = pending; setPending(null); void tryOps(p.next, p.path); }} data-testid="skp-refs-confirm">{pending.title.split(" ")[0]}</button>
      }>
        <div className="confirm-message" data-testid="skp-affected-summary">
          {pending.affected.length ? `${plural(pending.affected.length, "reference")} in the package will point at nothing. Nothing is rewritten for you:` : "No reference in the package's Markdown files is affected."}
        </div>
        {pending.affected.length > 0 && (
          <ul className="skp-affected">
            {pending.affected.map((r, i) => <li key={i} className="mono small" data-testid="skp-affected" data-file={r.file}>{r.file}:{r.line}:{r.column} → {r.target}</li>)}
          </ul>
        )}
      </Dialog>
    )}
  </>);
}

// --------------------------------------------------------------------------- a bound Skill, read-only
const isRec = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.map((x) => String(x)) : []);

/** The contract of a binding, readable for both shapes the host sends: a schema-2 node maps each port to a state /
 * input path (the release's defaults, or the node's own explicit map); a native node has typed ports, each connected
 * to a data record or not, and the outputs each outcome writes. */
function Contract({ c }: { c: Record<string, unknown> }) {
  const explicit = isRec(c.explicit) ? c.explicit : null;
  const optional = strings(c.optional);
  const side = (key: "inputs" | "outputs") => {
    const ports = isRec(c[key]) ? Object.entries(c[key] as Record<string, unknown>) : [];
    const how = explicit ? (explicit[key] ? "explicit" : "default") : undefined;
    return (
      <div className="wfx-contract-side" data-testid={`skp-contract-${key}`} data-map={how}>
        <div><b>{key === "inputs" ? "Inputs" : "Outputs"}</b>{" "}
          {how && <span className="chip skp-ro" data-testid="skp-contract-map">{how === "explicit" ? "explicit map on the node (replaces the defaults)" : "the release's default map"}</span>}</div>
        {ports.length === 0 ? <div className="muted">none</div> : (
          <table className="skp-table wfx-ports"><tbody>
            {ports.map(([p, v]) => (isRec(v) ? (
              <tr key={p} data-testid="skp-contract-port" data-port={p}>
                <td>{p}</td><td>{String(v.type ?? "—")}</td><td>{v.required === false ? "optional" : "required"}</td>
                <td data-data={v.data == null ? "" : String(v.data)}>{v.data == null ? <span className="muted">not connected</span> : <>{key === "inputs" ? "← " : "→ "}{String(v.data)}{v.dataType != null && <span className="muted"> ({String(v.dataType)})</span>}</>}</td>
              </tr>
            ) : (
              <tr key={p} data-testid="skp-contract-port" data-port={p}>
                <td>{p}</td><td>{key === "inputs" ? "← " : "→ "}{typeof v === "string" ? v : JSON.stringify(v)}</td>
                {key === "inputs" && <td>{optional.includes(p) ? "optional" : "required"}</td>}
              </tr>
            )))}
          </tbody></table>
        )}
      </div>
    );
  };
  const list = (key: string, label: string) => (key in c ? (
    <div data-testid={`skp-contract-${key}`}><b>{label}</b> {strings(c[key]).length ? strings(c[key]).map((t) => <span key={t} className="chip skp-ro">{t}</span>) : <span className="muted">none</span>}</div>
  ) : null);
  return (
    <div className="wfx-contract mono" data-testid="skp-contract" data-shape={explicit ? "paths" : "ports"}>
      {side("inputs")}
      {side("outputs")}
      {isRec(c.outputSets) && (
        <div data-testid="skp-contract-outputSets"><b>Outputs by outcome</b>
          {Object.entries(c.outputSets).map(([o, ps]) => <div key={o} data-outcome={o}>{o}: {strings(ps).join(", ") || "—"}</div>)}</div>
      )}
      {list("tools", "Tools")}
      {list("resources", "Resources")}
      {list("grants", "Grants")}
      {"model" in c && <div data-testid="skp-contract-model"><b>Model</b> {c.model == null ? <span className="muted">none</span> : typeof c.model === "string" ? c.model : JSON.stringify(c.model)}</div>}
      <details><summary className="muted">as the host sent it</summary><pre className="skp-plain" data-testid="skp-contract-raw">{JSON.stringify(c, null, 2)}</pre></details>
    </div>
  );
}

function BoundView({ target, onOpen, onReturn, onChanged, onClosed }: { target: string; onOpen: (id: string) => void; onReturn: (to: string) => void; onChanged: () => void; onClosed: () => void }) {
  const { API, get, post } = useSkp();
  const ref = useMemo(() => parseBound(target), [target]);
  const [data, setData] = useState<Bound | null>(null);
  const [msg, setMsg] = useState<{ text: string; error?: boolean; code?: string } | null>(ref ? null : { text: "bad_reference: this is not a reference to a bound Skill.", error: true, code: "bad_reference" });
  const fail = (e: unknown) => setMsg({ text: errText(e), error: true, code: (e as ApiError)?.code });
  const [sel, setSel] = useState<string | null>(null);
  const [file, setFile] = useState<FileView | null>(null);
  const [busy, setBusy] = useState(false);
  const query = ref ? `host=${encodeURIComponent(ref.host)}&workflow=${encodeURIComponent(ref.workflow)}&revision=${ref.revision}&path=${encodeURIComponent(ref.nodePath.join("/"))}` : "";

  const openFile = useCallback(async (path: string) => {
    setSel(path);
    setFile(null);
    try {
      setFile(await get<FileView>(`${API}/bound/file?${query}&file=${encodeURIComponent(path)}`));
    } catch (e) {
      fail(e);
    }
  }, [query]);
  useEffect(() => {
    if (!query) return;
    let on = true;
    get<Bound>(`${API}/bound?${query}`).then((b) => {
      if (!on) return;
      setData(b);
      const first = b.binding.sourceAccess === "readable" && b.package ? (b.package.entries.find((e) => e.path === ENTRY) ?? b.package.entries[0])?.path : undefined;
      if (first) void openFile(first);
    }).catch((e) => { if (on) fail(e); });
    return () => { on = false; };
  }, [query, openFile]);

  const b = data?.binding;
  const pkg = b?.sourceAccess === "readable" ? data?.package ?? null : null; // no content without readable access
  const createDraft = async () => {
    if (!ref || !b) return;
    setBusy(true);
    setMsg(null);
    try {
      const d = await post<Draft>(`${API}/drafts`, { kind: "bound", host: ref.host, workflow: ref.workflow, revision: ref.revision, nodePath: ref.nodePath, digest: b.digest });
      if (ref.returnTo) sessionStorage.setItem(returnKey(d.id), ref.returnTo);
      flash = `Draft created from the bound Skill ${b.skillRef}. The workflow keeps the Skill it has; this draft is yours to edit.`;
      onChanged();
      onOpen(d.id);
    } catch (e) {
      fail(e);
    }
    setBusy(false);
  };
  const [binding, setBinding] = usePersistentState("studio.packages.binding", true);
  const row = (key: string, label: string, value: React.ReactNode) => <tr key={key} data-testid={`skp-binding-${key}`}><th>{label}</th><td className="mono">{value}</td></tr>;

  return (
    <div className="agentsys-view skp-view" data-testid="skp-view" data-mode="bound">
      <div className="agentsys-head skp-head">
        <span className="skp-title" data-testid="skp-title">{b ? b.skillRef : "Bound Skill"}</span>
        <span className="chip skp-ro">bound Skill · read-only</span>
        <span className="spacer" />
        {pkg && <button type="button" className="btn small primary" onClick={() => void createDraft()} disabled={busy} data-testid="skp-create-draft" title="Copy this package into a draft of your own; the workflow keeps the Skill it has">Create draft</button>}
        {ref?.returnTo ? <button type="button" className="btn small" onClick={() => void leaveSkillPackage(API).then((ok) => { if (ok) onReturn(ref.returnTo!); })} data-testid="skp-return"
          title="Back to the workflow, as it was left">Return to workflow</button>
          : <button type="button" className="btn small" onClick={onClosed} data-testid="skp-close">Close</button>}
      </div>
      {msg && <div className={`skp-msg ${msg.error ? "error" : ""}`} role={msg.error ? "alert" : "status"} data-testid="skp-msg" data-code={msg.code}>{msg.text}</div>}
      {!data && !msg && <div className="muted skp-pad">Resolving the binding…</div>}
      {!data && msg?.error && ref && (
        <div className="skp-bound" data-testid="skp-bound-error" data-code={msg.code}>
          <div className="skp-block skp-warn" role="status">No bound Skill is shown for <span className="mono">{ref.workflow}</span> revision {ref.revision}, node{" "}
            <span className="mono">{ref.nodePath.join(" / ")}</span>: the host answered <span className="mono">{msg.code ?? "an error"}</span>. There is no package to read and no draft to make.</div>
        </div>
      )}
      {data && b && (
        <div className="skp-bound">
          <details className="skp-block skp-readonly skp-fold" aria-label="Binding, read-only" data-testid="skp-binding" open={binding} onToggle={(e) => setBinding(e.currentTarget.open)}>
            <summary><h4>Binding <span className="chip skp-ro">read-only</span>{!binding && <span className="muted small skp-fold-hint"> {b.workflow} · revision {b.revision} · {b.nodePath.join(" / ")}</span>}</h4></summary>
            <div className="muted small">What the workflow host resolved for this Agent node. It is not part of the package and cannot be changed here.</div>
            <h5 className="wfx-sub">Coordinates</h5>
            <table className="skp-kv" data-testid="skp-binding-coordinates"><tbody>
              {row("host", "host", b.host)}
              {row("workflow", "workflow", b.workflow)}
              {row("revision", "revision", b.revision)}
              {row("node", "node path", b.nodePath.join(" / "))}
              {row("schema", "graph schema", b.graphSchema)}
            </tbody></table>
            <h5 className="wfx-sub">Resolved from the registry</h5>
            <table className="skp-kv" data-testid="skp-binding-resolved"><tbody>
              {row("registry", "registry release", <>{b.registry ?? "—"}{b.registryDigest && <span className="muted" data-testid="skp-binding-registry-digest" title={`manifest digest ${b.registryDigest}`}> · {b.registryDigest}</span>}</>)}
              {row("handler", "handler", b.handler ?? "—")}
              {row("role", "role", b.role ?? "—")}
              {row("skill", "Skill reference", b.skillRef ?? "—")}
              {row("digest", "digest", b.digest ?? "—")}
              {row("outcomes", "outcomes → next", (b.outcomes ?? []).length ? b.outcomes.map((o) => <div key={o} data-outcome={o}>{o} → {o in (b.next ?? {}) && b.next[o] != null ? (typeof b.next[o] === "string" ? String(b.next[o]) : JSON.stringify(b.next[o])) : "—"}</div>) : "—")}
            </tbody></table>
            <h5 className="wfx-sub">Contract <span className="muted">(authorised view)</span></h5>
            <div data-testid="skp-binding-contract"><Contract c={b.contract ?? {}} /></div>
            <h5 className="wfx-sub">Source</h5>
            <table className="skp-kv"><tbody>
              <tr data-testid="skp-binding-access"><th>source access</th><td><span className={`chip skp-sev ${b.sourceAccess === "readable" ? "" : "warning"}`} data-testid="skp-source-access" data-state={b.sourceAccess}>{b.sourceAccess}</span></td></tr>
            </tbody></table>
          </details>
          {data.diagnostics?.length > 0 && <div className="skp-block" data-testid="skp-bound-diagnostics">{data.diagnostics.map((d, i) => <DiagRow key={i} d={d} />)}</div>}
          {!pkg ? (
            <div className="skp-block skp-warn" role="status" data-testid="skp-no-source">
              {b.sourceAccess === "denied" ? "The source of this Skill is not readable for you: its files are not shown and no draft can be made from it."
                : b.sourceAccess === "unavailable" ? "The source of this Skill is not available on this host: there are no files to show and no draft can be made from it."
                : "The host returned no package for this Skill: there are no files to show."}
            </div>
          ) : (
            <section className="skp-block" aria-label="Package, read-only" data-testid="skp-bound-package">
              <h4>Package <span className="mono">{pkg.root}</span> <span className="chip skp-ro">read-only</span></h4>
              <div className="muted small">identity <span className="mono" data-testid="skp-bound-identity">{pkg.identity.digest}</span>
                {pkg.identity.digest === b.digest ? null
                  // a release that keeps a Skill as one instruction file names the digest of that file
                  : pkg.entries.length === 1 && b.digest === `sha256:${pkg.entries[0].sha256}` ? <span data-testid="skp-digest-file"> · the binding names the SHA-256 of its one file, <span className="mono">{pkg.entries[0].path}</span></span>
                  : <span className="skp-warn" data-testid="skp-digest-mismatch"> · differs from the digest the binding names</span>}</div>
              <div className="skp-panes two">
                <div className="skp-explorer">
                  <ul className="skp-files" aria-label="Files of the bound package">
                    {pkg.entries.map((e) => (
                      <li key={e.path}>
                        <button type="button" className={`skp-file ${e.path === sel ? "selected" : ""}`} onClick={() => void openFile(e.path)} aria-current={e.path === sel}
                          data-testid="skp-file" data-path={e.path} data-executable={e.executable} title={`${e.path} · ${e.bytes} bytes · sha256 ${e.sha256}`}>
                          <span className="skp-file-path mono">{e.path}</span>
                          {e.executable && <span className="skp-mark exec" title="executable">x</span>}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="skp-editor">
                  {!sel ? <div className="muted skp-pad">Select a file.</div> : !file ? <div className="muted skp-pad">Loading…</div>
                    : file.binary || file.text === null ? <BinaryInfo f={file} />
                    : <textarea className="skp-source mono" readOnly value={shown(file.text).text} spellCheck={false} aria-label={`Source of ${sel} (read-only)`} data-testid="skp-source" data-path={sel} />}
                </div>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- the sidebar list
type ListDialog = { kind: "new"; name: string; description: string; error?: string } | { kind: "import"; path: string; error?: string } | { kind: "delete"; draft: Summary; error?: string };

export function SkillPackagesList({ apiBase, headers, ...rest }: ListProps & { apiBase?: string; headers?: () => Record<string, string> }) {
  const conn = useMemo(() => ({ base: apiBase ?? "/skill-packages", headers }), [apiBase, headers]);
  return <SkpApi.Provider value={conn}><PackagesList {...rest} /></SkpApi.Provider>;
}
interface ListProps { active: string | null; onOpen: (id: string) => void; onDeleted?: (id: string) => void; version: number }
function PackagesList({ active, onOpen, onDeleted, version }: ListProps) {
  const { API, get, post, del } = useSkp();
  const [list, setList] = useState<Summary[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [dlg, setDlg] = useState<ListDialog | null>(null);
  const [busy, setBusy] = useState(false);
  useStash();
  const load = useCallback(async () => {
    try {
      setList((await get<DraftList>(`${API}/drafts`)).drafts);
      setErr(null);
    } catch (e) {
      setErr(errText(e));
    }
  }, []);
  useEffect(() => { void load(); }, [load, version]);

  const open = async (id: string) => {
    if (active === `skp:${id}`) return;
    if (await leaveSkillPackage(API)) onOpen(id);
  };
  /** New / Import: a refusal is shown in the dialog with the server's code, and nothing opens. */
  const create = async (body: Record<string, unknown>) => {
    setBusy(true);
    try {
      const d = await post<Draft>(`${API}/drafts`, body);
      setDlg(null);
      await load();
      await open(d.id);
    } catch (e) {
      setDlg((x) => x && { ...x, error: errText(e) });
    }
    setBusy(false);
  };
  const remove = async (d: Summary) => {
    setBusy(true);
    try {
      await del(`${API}/drafts/${d.id}`);
      stash.delete(`${API}/${d.id}`);
      stashChanged();
      sessionStorage.removeItem(returnKey(d.id));
      setDlg(null);
      onDeleted?.(d.id);
      await load();
    } catch (e) {
      setDlg((x) => x && { ...x, error: errText(e) });
    }
    setBusy(false);
  };

  return (
    <div className="skp-list" data-testid="skp-list">
      <div className="panel-head"><span className="panel-title">Skill packages</span></div>
      <div className="agentsys-new">
        <button type="button" className="btn primary" onClick={() => setDlg({ kind: "new", name: "", description: "" })} data-testid="skp-new" title="A new Skill package draft: SKILL.md with a name and a description">+ New</button>
        <button type="button" className="btn" onClick={() => setDlg({ kind: "import", path: "" })} data-testid="skp-import" title="Open a package folder or .zip archive as a separate draft; the original is never written">Import…</button>
      </div>
      {err && <div className="error-text" data-testid="skp-list-error">{err}</div>}
      {list?.length === 0 && <div className="muted small agentsys-about" data-testid="skp-list-empty">No draft yet: make a new package, or import a folder or a .zip archive.</div>}
      {list?.map((d) => (
        <div key={d.id} className={`list-item agentsys-item ${`skp:${d.id}` === active ? "selected" : ""}`} role="button" tabIndex={0}
          onClick={() => void open(d.id)} onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); void open(d.id); } }}
          data-testid="skp-item" data-id={d.id} data-name={d.name}>
          <span className="terminals-text">
            <span className="terminals-label">{d.name}
              {d.changed && <span className="skp-mark modified" title="The saved version differs from the origin" data-testid="skp-item-changed">changed</span>}
              {stash.has(`${API}/${d.id}`) && <span className="skp-mark added" title="Operations not saved yet" data-testid="skp-item-unsaved">unsaved</span>}
            </span>
            <span className="muted small" data-testid="skp-item-saved">saved {when(d.savedAt)} · {plural(d.files, "file")}</span>
          </span>
          <button type="button" className="icon-btn small danger" onClick={(e) => { e.stopPropagation(); setDlg({ kind: "delete", draft: d }); }}
            aria-label={`Delete the draft ${d.name}`} title="Delete this draft" data-testid="skp-delete">✕</button>
        </div>
      ))}

      {dlg?.kind === "new" && (
        <Dialog id="skp-new" title="New Skill package" field onCancel={() => setDlg(null)} buttons={
          <button type="submit" form="skp-new-form" className="btn primary" disabled={busy || !dlg.name.trim() || !dlg.description.trim()} data-testid="skp-new-create">Create</button>
        }>
          <form id="skp-new-form" className="skp-dialog-form" onSubmit={(e) => { e.preventDefault(); void create({ kind: "new", name: dlg.name.trim(), description: dlg.description.trim() }); }}>
            <label>Name <span className="muted small">(lowercase letters, digits, single hyphens)</span>
              <input autoFocus value={dlg.name} onChange={(e) => setDlg({ ...dlg, name: e.target.value })} placeholder="my-skill" data-testid="skp-new-name" /></label>
            <label>Description <span className="muted small">(what the Skill does and when to use it; one line)</span>
              <input value={dlg.description} onChange={(e) => setDlg({ ...dlg, description: e.target.value })} data-testid="skp-new-description" /></label>
          </form>
          {dlg.error && <div className="skp-msg error" role="alert" data-testid="skp-new-error">{dlg.error}</div>}
        </Dialog>
      )}
      {dlg?.kind === "import" && (
        <Dialog id="skp-import" title="Import a Skill package" field onCancel={() => setDlg(null)} buttons={
          <button type="submit" form="skp-import-form" className="btn primary" disabled={busy || !dlg.path.trim()} data-testid="skp-import-go">Import</button>
        }>
          <form id="skp-import-form" className="skp-dialog-form" onSubmit={(e) => { e.preventDefault(); void create({ kind: "import", path: dlg.path.trim() }); }}>
            <label>Folder or .zip archive on the server <span className="muted small">(absolute path)</span>
              <input autoFocus value={dlg.path} onChange={(e) => setDlg({ ...dlg, path: e.target.value })} placeholder="/home/me/skills/my-skill" data-testid="skp-import-path" /></label>
            <label>or a .zip archive from this computer
              <input type="file" accept=".zip,application/zip" disabled={busy} data-testid="skp-import-file"
                onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void readBytes(f).then((bytes) => create({ kind: "archive", name: f.name, base64: toBase64(bytes) })); }} /></label>
          </form>
          <div className="muted small">The package is copied into a draft. The folder or archive you import is never changed.</div>
          {dlg.error && <div className="skp-msg error" role="alert" data-testid="skp-import-error">{dlg.error}</div>}
        </Dialog>
      )}
      {dlg?.kind === "delete" && (
        <Dialog id="skp-delete" title={`Delete the draft “${dlg.draft.name}”?`} onCancel={() => setDlg(null)} buttons={
          <button type="button" className="btn danger-solid" onClick={() => void remove(dlg.draft)} disabled={busy} data-testid="skp-delete-confirm">Delete draft</button>
        }>
          <div className="confirm-message">The draft and its saved versions are deleted{stash.has(`${API}/${dlg.draft.id}`) ? ", with the operations not saved yet" : ""}. Its origin and anything you exported stay as they are.</div>
          {dlg.error && <div className="skp-msg error" role="alert" data-testid="skp-delete-error">{dlg.error}</div>}
        </Dialog>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- the view
/** `target` is what follows `skp:` in the app's selection: a draft id, or `bound:<base64url JSON BoundRef>`. */
/** `apiBase` / `headers`: another draft store with the same routes (Agent Studio's, on one project of a store). */
export default function SkillPackageEditor({ target, onOpen, onReturn, onChanged, onClosed, apiBase, headers }: { target: string; onOpen: (id: string) => void; onReturn: (to: string) => void; onChanged: () => void; onClosed: () => void; apiBase?: string; headers?: () => Record<string, string> }) {
  const conn = useMemo(() => ({ base: apiBase ?? "/skill-packages", headers }), [apiBase, headers]);
  return (
    <SkpApi.Provider value={conn}>
      {target.startsWith("bound:") ? <BoundView target={target.slice(6)} onOpen={onOpen} onReturn={onReturn} onChanged={onChanged} onClosed={onClosed} />
        : <Editor id={target} onOpen={onOpen} onReturn={onReturn} onChanged={onChanged} onClosed={onClosed} />}
    </SkpApi.Provider>
  );
}
