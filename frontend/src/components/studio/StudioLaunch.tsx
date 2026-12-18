/* The launch dialog of a Studio workflow (like VS Code's Run and Debug): every entry point (the design bar's Run and
   Debug, F5 / Ctrl+F5, Runs & history, Run again on a run) opens it. It asks for the typed run inputs of the chosen
   frozen revision — a prompt as a text area, a folder with Browse…, a list of folders as rows, a structured value
   with the typed value editor, or a frozen value version — checks them before anything is stored, and launches the
   run normally or in debug mode (breakpoints and assertions). What the last launch used is kept per workflow as
   references only (the input versions it ran with, its rules and budget; never a typed value) and can prefill the
   next one; a run of the history prefills its revision and its exact input versions. The workflow's machine
   assignment is shown and never changed here; "runs on" overrides it for this launch only. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { T } from "../DataEditor";
import { ValueEditor } from "../DataEditor";
import { DocumentSource } from "../DocumentSource";
import { wireItems } from "../studioInteractionApi";
import { MixedInputs, type MixedItem } from "./MixedInputs";
import FolderPicker from "../FolderPicker";
import { readPersistentState, writePersistentState } from "../../persist";
import { type DefView, requestId, type Rule, type RunView, sget, spost, storePath, studioToken } from "../agentStudioApi";
import { cap, errText, j, type Msg, runName } from "./common";
import { LaunchMachinePick, launchMachine, useAssignmentState } from "./StudioMachine";
import type { ValueVersion } from "./StudioData";
import { setHostLive, useLive } from "./useLive";

export type LaunchMode = "normal" | "debug";
export interface HistoryRun { id: string; revision: number; status: string; mode: string }
interface Port { name: string; type: string; required: boolean; readers: string[] }
type FieldKind = "message" | "document" | "prompt" | "folder" | "folders" | "list" | "text" | "integer" | "number" | "boolean" | "enum" | "structured" | "json";
/** What the dialog remembers per workflow: the input versions the last launch ran with (omitted inputs are not in
    it), its rules and its budget. No typed value is kept in the browser, and the machine pick is for one launch. */
interface LaunchConfig { inputs: Record<string, string>; rules: Rule[]; budget: string }
type RuleDraft = { kind: "break" | "assert"; site: string; expr: string; round: string };

/** The most activations a run may take (the server's limit). */
export const MAX_BUDGET = 512;
const DRAFT: RuleDraft = { kind: "break", site: "", expr: "", round: "" };
const configKey = (store: string, definition: string) => `studio.launch.v2.${store}|${definition}`;
const legacyKey = (store: string, definition: string) => `studio.launch.${store}|${definition}`;
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
/** A message's typed value while it is written: its text and its mixed inputs (text files and pictures). */
interface MessageDraft {
  text: string; items: MixedItem[];
  /** the other parts of a value it was copied from (its references, locale, …): kept as they are */
  rest?: Record<string, unknown>;
  /** the pictures of that value that are not copied (a frozen picture is not sent again): to be added again */
  dropped?: string[];
}
/** The parts a message input may have; every other one makes it a structured value. */
const MESSAGE_PARTS = new Set(["text", "attachmentRefs", "contextRefs", "items", "locale"]);
const isMessageDraft = (v: unknown): v is MessageDraft => isObj(v) && typeof v.text === "string" && Array.isArray(v.items);
const EMPTY_MESSAGE: MessageDraft = { text: "", items: [] };
const positive = (s: string) => /^[1-9]\d*$/.test(s.trim()) && Number.isSafeInteger(Number(s.trim()));

/** The remembered settings, or null: anything not of the expected shape (an older format) is dropped. */
function readConfig(key: string): LaunchConfig | null {
  const c = readPersistentState<unknown>(key, null);
  if (!isObj(c) || !isObj(c.inputs) || !Array.isArray(c.rules)) return null;
  const inputs = Object.fromEntries(Object.entries(c.inputs).filter(([, v]) => typeof v === "string")) as Record<string, string>;
  const seen = new Set<string>();
  const rules = (c.rules as unknown[]).filter((r): r is Rule => isObj(r) && typeof r.id === "string" && !seen.has(r.id) && !!seen.add(r.id)
    && (r.kind === "break" || r.kind === "assert") && typeof r.site === "string" && !!r.site
    && (r.round === undefined || (Number.isSafeInteger(r.round) && (r.round as number) > 0)) && (r.expr === undefined || typeof r.expr === "string"));
  const budget = typeof c.budget === "string" && (c.budget === "" || (positive(c.budget) && Number(c.budget) <= MAX_BUDGET)) ? c.budget : "";
  return { inputs, rules, budget };
}
/** The next free id of a rule kind (b1, b2 … / a1, a2 …), also after rules were removed. */
function nextRuleId(rules: Rule[], kind: "break" | "assert"): string {
  const pre = kind === "break" ? "b" : "a";
  const ids = new Set(rules.map((r) => r.id));
  let n = 1 + Math.max(0, ...rules.map((r) => (r.id.startsWith(pre) && /^\d+$/.test(r.id.slice(1)) ? Number(r.id.slice(1)) : 0)));
  while (ids.has(`${pre}${n}`)) n++;
  return `${pre}${n}`;
}

const words = (name: string) => name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
const FOLDER_WORDS = new Set(["folder", "folders", "dir", "dirs", "directory", "directories", "path", "paths", "repo", "repos", "repository", "checkout", "workdir", "workspace", "root"]);
const PROMPT_WORDS = new Set(["prompt", "prompts", "question", "query", "instruction", "instructions", "task", "request", "message", "goal", "brief",
  "description", "note", "notes", "context", "evidence", "text", "body", "ask", "topic", "story", "summary", "spec", "requirements"]);
const isFolderName = (name: string) => words(name).some((w) => FOLDER_WORDS.has(w));
const isPromptName = (name: string) => words(name).some((w) => PROMPT_WORDS.has(w));

/** The run inputs of a revision: the top-level data records with an `input`, required unless `required: false`, and
    the nodes that read each. */
export function portsOf(body: Record<string, unknown> | null): Port[] {
  const data = (body?.data ?? {}) as Record<string, { input?: string; type: string; required?: boolean }>;
  const readers = new Map<string, string[]>();
  const walk = (nodes: Record<string, { in?: Record<string, string>; nodes?: Record<string, unknown> }> | undefined, pre: string) => {
    for (const [k, n] of Object.entries(nodes ?? {})) {
      for (const d of Object.values(n?.in ?? {})) readers.set(d, [...(readers.get(d) ?? []), pre + k]);
      if (n?.nodes) walk(n.nodes as typeof nodes, `${pre}${k}/`);
    }
  };
  walk(body?.nodes as Parameters<typeof walk>[0], "");
  return Object.entries(data).filter(([, d]) => typeof d.input === "string")
    .map(([id, d]) => ({ name: d.input!, type: d.type, required: d.required !== false, readers: [...new Set(readers.get(id) ?? [])] }));
}
/** Every node of a graph (also inside Loops), as `Loop/A` paths. */
export function sitesOf(body: Record<string, unknown> | null): string[] {
  const out: string[] = [];
  const walk = (nodes: Record<string, { nodes?: Record<string, unknown> }> | undefined, pre: string) => {
    for (const [k, n] of Object.entries(nodes ?? {})) { out.push(pre + k); if (n?.nodes) walk(n.nodes as Record<string, { nodes?: Record<string, unknown> }>, `${pre}${k}/`); }
  };
  walk(body?.nodes as Record<string, { nodes?: Record<string, unknown> }>, "");
  return out;
}

function resolve(t: T | string | undefined, types: Record<string, T>): T | null {
  let r: T | undefined = typeof t === "string" ? { ref: t } : t;
  for (let i = 0; i < 10 && r?.ref; i++) r = hasOwn(types, r.ref) ? types[r.ref] : undefined;
  return r ?? null;
}
/** Whether a value of a type may be shown and copied: every part of the type is known and public (a type not read
    yet, or a reference that does not resolve, is not). */
function publicOnly(t: T | string | undefined, types: Record<string, T>, depth = 0): boolean {
  if (depth > 12) return false;
  let r: T | undefined = typeof t === "string" ? { ref: t } : t;
  for (let i = 0; r; i++) {
    if (i >= 10 || (r.visibility && r.visibility !== "public")) return false;
    if (!r.ref) break;
    r = hasOwn(types, r.ref) ? types[r.ref] : undefined;
  }
  if (!r) return false;
  return (r.fields ?? []).every((f) => (!f.visibility || f.visibility === "public") && publicOnly(f.type, types, depth + 1))
    && (!r.item || publicOnly(r.item, types, depth + 1)) && (!r.value || publicOnly(r.value, types, depth + 1));
}
function kindOf(p: Port, types: Record<string, T>): FieldKind {
  const r = resolve(p.type, types);
  if (!r) return "json";
  if (r.kind === "document") return "document";
  // only the catalog MixedMessage takes documents and pictures (the server refuses items for any other type, also
  // UserMessage), so only it is written as a message with mixed inputs
  if (p.type === MIXED_TYPE && isMessageType(r, types)) return "message";
  if (r.kind === "enum") return "enum";
  if (r.kind === "scalar") {
    if (r.base === "boolean") return "boolean";
    if (r.base === "finiteNumber") return "number";
    if (r.base === "integer" || r.base === "positiveInteger") return "integer";
    return isFolderName(p.name) ? "folder" : isPromptName(p.name) ? "prompt" : "text";
  }
  if (r.kind === "list") {
    const item = resolve(r.item, types);
    if (item?.kind === "scalar" && item.base === "string") return isFolderName(p.name) ? "folders" : "list";
  }
  return "structured";
}
const MIXED_TYPE = "MixedMessage";
/** Whether a record is a message with mixed inputs (as MixedMessage): a required text, a list of items of name, media
    type and text, and otherwise only lists of references and a locale. Any other record keeps its typed editor. */
function isMessageType(r: T, types: Record<string, T>): boolean {
  if (r.kind !== "record") return false;
  const fields = r.fields ?? [], by = new Map(fields.map((f) => [f.id, f]));
  if (!fields.every((f) => MESSAGE_PARTS.has(f.id))) return false;
  const text = by.get("text"), items = by.get("items");
  const isString = (t: T | undefined) => { const x = resolve(t, types); return x?.kind === "scalar" && x.base === "string"; };
  if (!text?.required || !isString(text.type) || !items) return false;
  const list = resolve(items.type, types), item = list?.kind === "list" ? resolve(list.item, types) : null;
  const parts = new Map((item?.kind === "record" ? item.fields ?? [] : []).map((f) => [f.id, f]));
  if (!["name", "mediaType", "text"].every((k) => parts.has(k) && isString(parts.get(k)!.type))) return false;
  for (const ref of ["attachmentRefs", "contextRefs"]) {
    const f = by.get(ref);
    if (!f) continue;
    const l = resolve(f.type, types);
    if (l?.kind !== "list" || !isString(l.item)) return false;
  }
  return !by.has("locale") || isString(by.get("locale")!.type);
}
/** A message value as the dialog writes it: its documents and new pictures; a frozen picture (kept by the server by
    its digest) is not sent again and is named to be added again. Its other parts are kept as they are. */
function messageDraft(v: unknown): MessageDraft | undefined {
  if (!isObj(v)) return undefined;
  const { text, items, ...rest } = v;
  const kept: MixedItem[] = [], dropped: string[] = [];
  for (const it of Array.isArray(items) ? items : []) {
    if (!isObj(it)) continue;
    const name = typeof it.name === "string" ? it.name : "", mediaType = typeof it.mediaType === "string" ? it.mediaType : "";
    if (typeof it.text === "string") kept.push({ name, mediaType, text: it.text });
    else if (typeof it.data_url === "string") kept.push({ name, mediaType, data_url: it.data_url });
    else dropped.push(name || "a picture");
  }
  return { text: typeof text === "string" ? text : "", items: kept, ...(Object.keys(rest).length ? { rest } : {}), ...(dropped.length ? { dropped } : {}) };
}

/** The problem of a typed value against its type (null: none): every required field present, nothing null that is
    not nullable, every scalar of its base, every enumeration value known, every collection key distinct. */
function problemOf(v: unknown, t: T | string | undefined, types: Record<string, T>, at: string, depth = 0): string | null {
  const r = resolve(t, types);
  if (!r || depth > 24) return null;
  const where = at ? `${at}: ` : "";
  if (v === null) return `${where}null is not allowed here`;
  switch (r.kind) {
    case "scalar":
      if (r.base === "boolean") return typeof v === "boolean" ? null : `${where}expected true or false`;
      if (r.base === "string") return typeof v === "string" ? null : `${where}expected a text`;
      if (typeof v !== "number" || !Number.isFinite(v)) return `${where}expected a number`;
      if ((r.base === "integer" || r.base === "positiveInteger") && !Number.isInteger(v)) return `${where}expected a whole number`;
      if (r.base === "positiveInteger" && v <= 0) return `${where}expected a whole number above 0`;
      return null;
    case "enum":
      return typeof v === "string" && (r.values ?? []).includes(v) ? null : `${where}expected one of ${(r.values ?? []).join(", ")}`;
    case "record": {
      if (!isObj(v)) return `${where}expected a record`;
      for (const f of r.fields ?? []) {
        const fp = at ? `${at}.${f.label ?? f.id}` : f.label ?? f.id;
        if (!hasOwn(v, f.id)) { if (f.required) return `${fp} is required`; continue; }
        if (v[f.id] === null) { if (f.nullable) continue; return `${fp} cannot be null`; }
        const e = problemOf(v[f.id], f.type, types, fp, depth + 1);
        if (e) return e;
      }
      return null;
    }
    case "list": case "collection": {
      if (!Array.isArray(v)) return `${where}expected a list`;
      const keys = new Set<string>();
      for (let i = 0; i < v.length; i++) {
        const e = problemOf(v[i], r.item, types, `${at || "item"} ${i + 1}`, depth + 1);
        if (e) return e;
        if (r.kind === "collection" && r.key && isObj(v[i])) {
          const k = JSON.stringify((v[i] as Record<string, unknown>)[r.key]);
          if (keys.has(k)) return `${at || "row"} ${i + 1}: its ${r.key} is already used by another row`;
          keys.add(k);
        }
      }
      return null;
    }
    case "map": {
      if (!isObj(v)) return `${where}expected a map`;
      for (const [k, x] of Object.entries(v)) { const e = problemOf(x, r.value, types, `${at || "entry"} ${k}`, depth + 1); if (e) return e; }
      return null;
    }
    case "document":
      if (!isObj(v) || typeof v.text !== "string") return `${where}expected a document`;
      return v.mediaType === r.mediaType ? null : `${where}the type requires ${String(r.mediaType)}`;
    case "artifact":
      return isObj(v) && typeof v.ref === "string" && !!v.ref && Number.isSafeInteger(v.version) && (v.version as number) >= 1 ? null : `${where}an artifact needs a reference and a version from 1`;
    default:
      return null;
  }
}
const listOf = (v: unknown): string[] | undefined => (Array.isArray(v) ? v.map((x) => (typeof x === "string" ? x : JSON.stringify(x))) : undefined);
/** The text a field shows for a stored value of its kind. */
function shownValue(kind: FieldKind, v: unknown): unknown {
  if (v === undefined || v === null) return undefined;
  if (kind === "message") return messageDraft(v);
  if (kind === "document") return isObj(v) && "text" in v ? String(v.text ?? "") : String(v);
  if (kind === "folders" || kind === "list") return listOf(v);
  if (kind === "integer" || kind === "number") return typeof v === "number" ? String(v) : typeof v === "string" ? v : undefined;
  if (kind === "json") return typeof v === "string" ? v : JSON.stringify(v, null, 2);
  return v;
}
/** Nothing given: never set, an empty text where a text stands for a value, or a folder of only spaces. A list given
    as no rows is an empty list, which is a value. */
const absent = (kind: FieldKind, v: unknown) => v === undefined
  || (kind === "message" && (!isMessageDraft(v) || (!v.text.trim() && !v.items.length)))
  || (kind === "folder" && typeof v === "string" && !v.trim())
  || ((kind === "text" || kind === "prompt" || kind === "document" || kind === "json" || kind === "integer" || kind === "number" || kind === "enum") && v === "");
/** The controls a field's focus goes to (the first of them). */
const FOCUS = "[data-focus], [data-focus-wrap] textarea, [data-focus-wrap] input, [data-focus-wrap] select, [data-focus-wrap] button";

/** The problem of a typed value (null: it can be launched), and a hint that does not block the launch. */
function check(p: Port, kind: FieldKind, v: unknown, r: T | null, types: Record<string, T>, bad: boolean): { error: string | null; hint: string | null } {
  if (absent(kind, v)) {
    if (!p.required) return { error: null, hint: null };
    return { error: kind === "folder" ? "Choose or type a folder." : kind === "folders" ? "Add a folder, or choose an empty list." : kind === "list" ? "Add an item, or choose an empty list."
      : kind === "message" ? "Write a message, or add a text file or a picture." : kind === "boolean" ? "Choose true or false." : kind === "enum" ? "Choose a value." : "Enter a value.", hint: null };
  }
  if (kind === "integer") {
    const s = String(v).trim();
    if (!/^-?\d+$/.test(s) || !Number.isSafeInteger(Number(s))) return { error: "Enter a whole number.", hint: null };
    if (r?.base === "positiveInteger" && Number(s) <= 0) return { error: "Enter a whole number above 0.", hint: null };
  }
  if (kind === "number" && (String(v).trim() === "" || !Number.isFinite(Number(String(v).trim())))) return { error: "Enter a number.", hint: null };
  if (kind === "enum" && !(r?.values ?? []).includes(String(v))) return { error: `Choose one of ${(r?.values ?? []).join(", ")}.`, hint: null };
  if (kind === "structured") {
    if (bad) return { error: "Complete or correct the highlighted fields.", hint: null };
    const e = problemOf(v, p.type, types, "");
    if (e) return { error: `${e.charAt(0).toUpperCase()}${e.slice(1)}.`, hint: null };
  }
  if (kind === "folders") {
    const xs = listOf(v) ?? [];
    const empty = xs.findIndex((x) => !x.trim());
    if (empty >= 0) return { error: `Folder ${empty + 1} is empty: type or browse a folder, or remove the row.`, hint: null };
    if (xs.some((x) => !/^(\/|~)/.test(x.trim()))) return { error: null, hint: "Some folders are not absolute paths: they are read relative to where the run works." };
  }
  if (kind === "folder" && typeof v === "string" && !/^(\/|~)/.test(v.trim())) return { error: null, hint: "Not an absolute path: it is read relative to where the run works." };
  return { error: null, hint: null };
}
/** The value a field's text stands for, as the input version stores it. */
function valueFor(kind: FieldKind, v: unknown, r: T | null): unknown {
  switch (kind) {
    case "message": {
      // the references the type declares are kept (none are given here); the items are sent when there are some
      const m = isMessageDraft(v) ? v : EMPTY_MESSAGE, has = (id: string) => (r?.fields ?? []).some((f) => f.id === id);
      return { ...(has("attachmentRefs") ? { attachmentRefs: [] } : {}), ...(has("contextRefs") ? { contextRefs: [] } : {}), ...m.rest,
        text: m.text, ...(m.items.length || has("items") ? { items: wireItems(m.items) } : {}) };
    }
    case "document": return { mediaType: r?.mediaType, text: String(v ?? "") };
    case "integer": case "number": return Number(String(v).trim());
    case "folders": return (listOf(v) ?? []).map((x) => x.trim());
    case "list": return listOf(v) ?? [];
    case "folder": return String(v).trim();
    case "json": { try { return JSON.parse(String(v)); } catch { return v; } }
    default: return v;
  }
}
const keep = <V,>(o: Record<string, V>, ok: (k: string, v: V) => boolean): Record<string, V> => {
  const out = Object.fromEntries(Object.entries(o).filter(([k, v]) => ok(k, v)));
  return Object.keys(out).length === Object.keys(o).length ? o : out;
};

export interface LaunchDialogProps {
  store: string; project: string; workflow: string; view: DefView; history: HistoryRun[]; values: ValueVersion[];
  /** The registry's types (the project's own with the release's); the store's core types are read as well. */
  types: Record<string, T>;
  mode: LaunchMode; setMode: (m: LaunchMode) => void;
  /** A run whose revision and input versions prefill the dialog (Run again). */
  from?: string | null;
  /** The node selected on the canvas: the suggested site of a new breakpoint. */
  selected?: string | null;
  onClose: () => void; onLaunched: (run: string, status: string) => void; onAssign: () => void;
}

export default function LaunchDialog({ store, project, workflow, view, history, values, types: regTypes, mode, setMode, from, selected, onClose, onLaunched, onAssign }: LaunchDialogProps) {
  const base = storePath(store);
  const key = configKey(store, view.definition);
  const saved = useMemo(() => readConfig(key), [key]);
  const newest = view.revisions.length ? view.revisions[view.revisions.length - 1].number : null;
  const [number, setNumber] = useState<number | null>(newest);
  const [rev, setRev] = useState<{ revision: string; body: Record<string, unknown> } | null>(null);
  // the store's core types; until they are read (or if they cannot be), no version's value is shown
  const [core, setCore] = useState<Record<string, T> | null>(null);
  const types = useMemo(() => ({ ...core, ...regTypes }), [core, regTypes]);
  const [source, setSource] = useState<string>(from ?? (saved ? "last" : "blank"));
  // a run of the history being read (its inputs prefill the form), or the reason it could not be read
  const [prefill, setPrefill] = useState<{ run: string; error?: string } | null>(from ? { run: from } : null);
  const seq = useRef(0);
  const [vals, setVals] = useState<Record<string, unknown>>({});
  const [frozen, setFrozen] = useState<Record<string, string>>(from ? {} : saved?.inputs ?? {});
  const [rules, setRules] = useState<Rule[]>(from ? [] : saved?.rules ?? []);
  const [rule, setRule] = useState<RuleDraft>(DRAFT);
  const [budget, setBudget] = useState(from ? "" : saved?.budget ?? "");
  const [onMachine, setOnMachine] = useState("");
  // the structured fields' own errors, of this form generation (a new source or revision starts a new one)
  const [gen, setGen] = useState(0);
  const genNow = useRef(gen);
  genNow.current = gen;
  const [bad, setBad] = useState<Record<string, Set<string>>>({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  // the message inputs whose mixed inputs are still being read: nothing is launched until they are in
  const [reading, setReading] = useState<ReadonlySet<string>>(new Set());
  // per message input, what was still being read or written when its editor was replaced (a new start, a version
  // switch, another revision): it was not added, and the field says so until dismissed
  const [stoppedReads, setStoppedReads] = useState<Record<string, string[]>>({});
  const stoppedFor = (port: string) => (names: string[]) => { if (!unmounting.current) setStoppedReads((x) => ({ ...x, [port]: [...(x[port] ?? []), ...names] })); };
  const dismissStopped = (port: string) => setStoppedReads((x) => { const n = { ...x }; delete n[port]; return n; });
  const readingFor = (port: string, b: boolean) => setReading((x) => {
    if (b === x.has(port)) return x;
    const n = new Set(x); if (b) n.add(port); else n.delete(port); return n;
  });
  const submitting = useRef(false);
  const [msg, setMsg] = useState<Msg>(null);
  const [browse, setBrowse] = useState<{ port: string; index?: number; start?: string; added?: boolean } | null>(null);
  const browseFrom = useRef<HTMLElement | null>(null);
  // the machine assignment: undefined until read; a failed read is not taken for this server (the run would follow
  // the assignment the server has), so it must be read again or a target chosen for this launch
  const machine = useAssignmentState(store, view.definition);
  const assignment = machine.assignment;
  const assigned = assignment ?? null;
  const host = useLive(base);
  const [savingLive, setSavingLive] = useState(false);
  // per input, the editor of its new value: a version switch starts a new one (its errors are those of the new one)
  const [editor, setEditor] = useState<Record<string, number>>({});
  const editorNow = useRef(editor);
  editorNow.current = editor;
  const dialog = useRef<HTMLDialogElement>(null);
  const main = useRef<HTMLDivElement>(null);
  const pickerBox = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(null);
  const focused = useRef(false);
  const unmounting = useRef(false);
  const browsing = useRef(false);
  browsing.current = !!browse;
  const close = useRef(onClose);
  close.current = onClose;
  const busyNow = useRef(busy);
  busyNow.current = busy;
  const portTypes = useRef<Record<string, string>>({});

  useEffect(() => {
    const d = dialog.current;
    unmounting.current = false;
    opener.current = document.activeElement;
    if (d && !d.open) { try { d.showModal(); } catch { d.setAttribute("open", ""); } }
    const cancel = (e: Event) => { e.preventDefault(); if (!browsing.current && !busyNow.current) close.current(); };
    // the browser may close a modal dialog by itself (a repeated Escape): the dialog then closes here as well
    const closed = () => { if (!unmounting.current) close.current(); };
    d?.addEventListener("cancel", cancel);
    d?.addEventListener("close", closed);
    return () => {
      unmounting.current = true;
      seq.current++;
      d?.removeEventListener("cancel", cancel);
      d?.removeEventListener("close", closed);
      if (d?.open) d.close();
      const o = opener.current as HTMLElement | null;
      if (o?.isConnected) o.focus({ preventScroll: true });
    };
  }, []);
  // older versions kept typed values in the browser: they are dropped
  useEffect(() => { writePersistentState(legacyKey(store, view.definition), null); }, [store, view.definition]);
  useEffect(() => { sget<{ types: Record<string, T> }>(`${base}/types`).then((r) => setCore(r.types)).catch(() => undefined); }, [base]);
  // "this server" picked while the assignment was not known is what following no assignment does
  useEffect(() => { if (assignment === null && onMachine === "-") setOnMachine(""); }, [assignment]);
  const pick = view.revisions.find((r) => r.number === number);
  useEffect(() => {
    setRev(null);
    if (!pick) return;
    let live = true;
    sget<{ revision: string; body: Record<string, unknown> }>(`${base}/revisions/${cap(pick.revision)}`)
      .then((r) => { if (live) setRev(r); }).catch((e) => { if (live) setMsg({ text: errText(e), error: true }); });
    return () => { live = false; };
  }, [base, pick?.revision]);

  // a new start: its revision and input versions; the typed values and the structured fields' errors start over
  const apply = (s: { number: number | null; frozen: Record<string, string>; rules?: Rule[]; budget?: string }) => {
    setNumber(s.number);
    setFrozen(s.frozen);
    setVals({});
    setReading(new Set());
    if (s.rules) setRules(s.rules);
    if (s.budget !== undefined) setBudget(s.budget);
    setRule((x) => ({ ...DRAFT, kind: x.kind }));
    setTried(false);
    setBad({});
    setGen((g) => g + 1);
  };
  const startFrom = (s: string) => {
    const n = ++seq.current;
    setSource(s);
    setMsg(null);
    if (s === "blank") { setPrefill(null); apply({ number: newest, frozen: {}, rules: [], budget: "" }); return; }
    if (s === "last") { setPrefill(null); apply({ number: newest, frozen: saved?.inputs ?? {}, rules: saved?.rules ?? [], budget: saved?.budget ?? "" }); return; }
    // a run of the history: nothing can be edited or launched until its inputs are in, and a later choice wins
    setPrefill({ run: s });
    sget<RunView>(`${base}/runs/${cap(s)}`).then((v) => {
      if (n !== seq.current) return;
      const at = view.revisions.find((r) => r.revision === v.revision)?.number;
      if (at == null) { setPrefill({ run: s, error: "its revision is not one of this workflow's" }); return; }
      const f: Record<string, string> = {};
      for (const [port, vid] of Object.entries(v.inputs ?? {})) if (typeof vid === "string") f[port] = vid;
      apply({ number: at, frozen: f });
      setPrefill(null);
    }).catch((e) => { if (n === seq.current) setPrefill({ run: s, error: errText(e) }); });
  };
  useEffect(() => { if (from) startFrom(from); }, []);

  const current = !!rev && rev.revision === pick?.revision;
  const ports = useMemo(() => portsOf(current ? rev!.body : null), [current, rev]);
  const sites = useMemo(() => sitesOf(current ? rev!.body : null), [current, rev]);
  // with a revision read: only its inputs keep a value, a typed value only for an input of the same type, a version
  // only one of the input's type; a rule being written forgets a node the revision does not have
  useEffect(() => {
    if (!current) return;
    const by = new Map(ports.map((p) => [p.name, p]));
    setFrozen((f) => keep(f, (port, vid) => {
      const p = by.get(port), v = values.find((x) => x.inputVersion === vid);
      return !!p && (!v || v.type === p.type);
    }));
    setVals((v) => keep(v, (port) => !!by.get(port) && portTypes.current[port] === by.get(port)!.type));
    portTypes.current = Object.fromEntries(ports.map((p) => [p.name, p.type]));
    setRule((x) => (x.site && !sites.includes(x.site) ? { ...x, site: "" } : x));
  }, [current, rev, gen]);

  const fields = ports.map((p) => {
    const kind = kindOf(p, types), r = resolve(p.type, types);
    const versions = values.filter((x) => x.port === p.name);
    const fv = frozen[p.name];
    const version = fv ? versions.find((x) => x.inputVersion === fv) ?? values.find((x) => x.inputVersion === fv) : undefined;
    const usesVersion = !!fv;
    const v = vals[p.name];
    const c = usesVersion
      ? { error: version ? (version.type !== p.type ? `v${version.number} is a ${version.type}, this input takes ${p.type}.` : null) : "This value version is not in the project any more.", hint: null }
      : check(p, kind, v, r, types, !!bad[p.name]?.size);
    // a version's value is shown (and copied into a new value) only when it is of this input's type, and the type is
    // read and public in every part
    const shown = !!version && core !== null && version.type === p.type && publicOnly(p.type, types);
    const veil = !version ? "—" : core === null ? "🔒 not shown until the types are read" : version.type !== p.type ? "🔒 a value of another type: not shown here" : "🔒 restricted value: not shown here";
    return { p, kind, r, versions, version, usesVersion, v, shown, veil, ...c };
  });
  const invalid = fields.filter((f) => f.error);
  const stale = mode === "debug" && current ? rules.filter((r) => !sites.includes(r.site)) : [];
  const budgetBad = budget.trim() !== "" && !(positive(budget) && Number(budget) <= MAX_BUDGET);
  const roundBad = rule.round.trim() !== "" && !positive(rule.round);
  const locked = busy || !!prefill;
  const ready = current && !prefill;
  // a launch waits for the inputs, the machine assignment (where Browse… and the run go), the live setting and the
  // folder picker; one launch at a time
  const targetKnown = assignment !== undefined || (machine.error !== null && onMachine !== "");
  const canLaunch = ready && !busy && !browse && targetKnown && !savingLive && !reading.size;

  // the first input to fill in has the focus once the inputs are known (otherwise the launch button)
  useEffect(() => {
    if (focused.current || !ready) return;
    focused.current = true;
    requestAnimationFrame(() => {
      const d = dialog.current;
      if (browsing.current || (d && !d.contains(document.activeElement) && document.activeElement !== document.body)) return;
      const first = invalid[0] ? d?.querySelector<HTMLElement>(`[data-field="${CSS.escape(invalid[0].p.name)}"] :is(${FOCUS})`) : null;
      (first ?? d?.querySelector<HTMLElement>('[data-testid="as-launch-go"]'))?.focus();
    });
  }, [ready]);
  useEffect(() => {
    if (rule.site || !selected || !sites.includes(selected)) return;
    setRule((x) => ({ ...x, site: selected }));
  }, [sites, selected]);
  // the folder picker is the only part that takes the focus while it is open; Browse… gets it back
  useEffect(() => {
    const m = main.current;
    if (!m) return;
    if (browse) {
      m.setAttribute("inert", "");
      requestAnimationFrame(() => (pickerBox.current?.querySelector<HTMLElement>('[data-testid="folder-picker-path"]') ?? pickerBox.current?.querySelector<HTMLElement>("input, button"))?.focus());
    } else m.removeAttribute("inert");
  }, [!!browse]);

  const reports = useRef(new Map<string, (path: string, b: boolean) => void>());
  const reportFor = useCallback((port: string, ed: number) => {
    const k = `${gen}|${port}|${ed}`;
    let f = reports.current.get(k);
    if (!f) {
      const g = gen;
      f = (path: string, b: boolean) => {
        if (g !== genNow.current || ed !== (editorNow.current[port] ?? 0)) return;  // an editor of an earlier start
        setBad((x) => {
          const s = new Set(x[port] ?? []);
          if (b === s.has(path)) return x;
          if (b) s.add(path); else s.delete(path);
          return { ...x, [port]: s };
        });
      };
      reports.current.set(k, f);
    }
    return f;
  }, [gen]);
  const setVal = (port: string, v: unknown) => setVals((x) => {
    if (v !== undefined) return { ...x, [port]: v };
    const n = { ...x }; delete n[port]; return n;
  });
  // an editor of an earlier start (or version switch) no longer holds the launch
  const busyFor = (port: string, ed: number) => {
    const g = gen;
    return (b: boolean) => { if (g === genNow.current && ed === (editorNow.current[port] ?? 0)) readingFor(port, b); };
  };
  // a change of a message, only from its editor of this start and version (a file read that ends after a new start
  // or a version switch is dropped, not added to the new value)
  const messageFor = (port: string, ed: number) => {
    const g = gen;
    return (part: Partial<MessageDraft>) => {
      if (g !== genNow.current || ed !== (editorNow.current[port] ?? 0)) return;
      setVals((x) => ({ ...x, [port]: { ...(isMessageDraft(x[port]) ? x[port] as MessageDraft : EMPTY_MESSAGE), ...part } }));
    };
  };
  const pickVersion = (port: string, vid: string) => {
    readingFor(port, false);
    // a new value starts from the version that was chosen, so it can be edited instead of typed again; from an empty
    // field when that value is not shown. A value typed before a version was chosen is not brought back.
    const f = fields.find((x) => x.p.name === port);
    setVal(port, !vid && f?.usesVersion && f.shown && f.version ? shownValue(f.kind, f.version.value) : undefined);
    setBad((x) => { if (!x[port]) return x; const n = { ...x }; delete n[port]; return n; });
    setEditor((x) => ({ ...x, [port]: (x[port] ?? 0) + 1 }));
    setFrozen((x) => { const n = { ...x }; if (vid) n[port] = vid; else delete n[port]; return n; });
  };
  const addRule = () => {
    if (!rule.site || roundBad || (rule.kind === "assert" && !rule.expr.trim())) return;
    const r: Rule = { id: nextRuleId(rules, rule.kind), kind: rule.kind, site: rule.site, ...(rule.round.trim() ? { round: Number(rule.round) } : {}), ...(rule.kind === "assert" ? { expr: rule.expr.trim() } : {}) };
    setRules([...rules, r]);
    setRule((x) => ({ ...x, round: "", expr: "" }));
  };
  const changeLive = async (live: boolean) => {
    setSavingLive(true);
    try { await setHostLive(live); setMsg(null); } catch (e) { setMsg({ text: errText(e), error: true }); } finally { setSavingLive(false); }
  };
  const launch = async () => {
    if (!canLaunch || submitting.current || !rev) return;
    setTried(true);
    if (invalid.length || budgetBad || stale.length) {
      const parts = [
        invalid.length ? `${invalid.length === 1 ? "One input needs" : `${invalid.length} inputs need`} your attention.` : "",
        budgetBad ? `The budget is a whole number from 1 to ${MAX_BUDGET}.` : "",
        stale.length ? `Remove the ${stale.length === 1 ? "rule" : "rules"} at ${stale.map((r) => r.site).join(", ")}: not a node of revision ${number}.` : "",
      ].filter(Boolean);
      setMsg({ text: parts.join(" "), error: true });
      const first = invalid[0], at = first?.p.name;
      // a folder list with an empty row: that row
      const row = first && !first.usesVersion && first.kind === "folders" ? (listOf(first.v) ?? []).findIndex((x) => !x.trim()) : -1;
      const sel = at ? `[data-field="${CSS.escape(at)}"] ${row >= 0 ? `[data-testid="as-run-item"][data-index="${row}"]` : `:is(${FOCUS})`}` : budgetBad ? '[data-testid="as-run-budget"]' : `[data-testid="as-run-rule"][data-stale="true"] button`;
      requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>(sel)?.focus());
      return;
    }
    submitting.current = true;
    setBusy(true); setMsg(null);
    try {
      const inputs: Record<string, string> = {};
      for (const f of fields) {
        if (f.usesVersion && f.version) { inputs[f.p.name] = f.version.inputVersion; continue; }
        if (absent(f.kind, f.v)) continue;  // an optional input left out
        const r = await spost<{ inputVersion: string }>(`${base}/inputs`, { project, port: f.p.name, type: f.p.type, value: valueFor(f.kind, f.v, f.r), requestId: requestId("input") });
        inputs[f.p.name] = r.inputVersion;
      }
      let plan: string | undefined;
      if (mode === "debug" && rules.length) plan = (await spost<{ plan: string }>(`${base}/plans`, { project, rules })).plan;
      const body: Record<string, unknown> = { project, revision: rev.revision, inputs, mode, requestId: requestId("run"), ...(plan ? { plan } : {}), ...(budget.trim() ? { budget: Number(budget) } : {}), ...launchMachine(onMachine, assigned) };
      const r = await spost<{ run: string; status: string }>(`${base}/runs`, body);
      writePersistentState(key, { inputs, rules, budget: budget.trim() } satisfies LaunchConfig);
      onLaunched(r.run, r.status);
    } catch (e) {
      setMsg({ text: `The run was not launched — ${errText(e)}`, error: true });
      setBusy(false);
    } finally {
      submitting.current = false;
    }
  };
  const keys = (e: React.KeyboardEvent) => {
    const t = e.target as HTMLElement;
    // the Escape that closes the folder picker does not cancel the dialog as well (the picker closes itself)
    if (e.key === "Escape" && browsing.current) { e.preventDefault(); return; }
    if (browsing.current) return;
    if (e.key === "F5" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) { e.preventDefault(); e.stopPropagation(); void launch(); return; }
    if (e.key === "Enter" && t.tagName === "INPUT" && t.hasAttribute("data-enter")) { e.preventDefault(); void launch(); }
  };
  const openBrowse = (b: { port: string; index?: number; start?: string; added?: boolean }) => {
    browseFrom.current = document.activeElement as HTMLElement | null;
    setBrowse(b);
  };
  const target = onMachine === "-" ? "local" : onMachine || assigned?.machine || "local";
  const canBrowse = targetKnown && !locked;
  const verb = mode === "debug" ? "Start debugging" : "Run";
  const title = `${mode === "debug" ? "Debug" : "Run"} ${workflow}`;
  const required = ports.filter((p) => p.required).length;
  const fromRun = prefill ? history.find((h) => h.id === prefill.run) : undefined;

  return (
    <dialog ref={dialog} className="as-launch-dialog" aria-labelledby="as-launch-title" aria-describedby="as-launch-desc" onKeyDown={keys} aria-busy={busy || (!!prefill && !prefill.error) || undefined}
      data-testid="as-launch-dialog" data-mode={mode} data-ready={ready ? "true" : "false"} data-prefill={prefill ? (prefill.error ? "failed" : "loading") : ""}>
      <div ref={main} className="as-launch" data-testid="as-launch">
        <header className="as-launch-head">
          <h2 id="as-launch-title" data-testid="as-launch-title">{title}</h2>
          <button type="button" className="icon-btn" aria-label="Cancel" onClick={onClose} disabled={busy} data-testid="as-launch-close">×</button>
        </header>
        <p id="as-launch-desc" className="small muted">
          {ports.length ? `Give the ${ports.length === 1 ? "input" : `${ports.length} inputs`} this run starts with${required < ports.length ? ` (${required} required)` : ""}.` : current ? "This revision takes no inputs." : "Reading the revision…"}
          {" "}Ctrl+Enter launches, Escape cancels.
        </p>
        <div className="as-launch-body">
          <div className="as-launch-grid">
            <label className="as-launch-opt">Mode
              <select value={mode} onChange={(e) => setMode(e.target.value as LaunchMode)} disabled={locked} data-testid="as-run-mode">
                <option value="normal">Run (normal)</option>
                <option value="debug">Debug (breakpoints and assertions)</option>
              </select>
            </label>
            <label className="as-launch-opt">Revision
              <select value={number ?? ""} onChange={(e) => { setNumber(Number(e.target.value)); setTried(false); }} disabled={locked} data-testid="as-run-revision">
                {[...view.revisions].reverse().map((r) => <option key={r.revision} value={r.number}>{r.number}{r.number === newest ? " (newest)" : ""}</option>)}
              </select>
            </label>
            <label className="as-launch-opt">Start from
              <select value={source} onChange={(e) => startFrom(e.target.value)} disabled={busy} data-testid="as-launch-from">
                {saved && <option value="last">Last used settings</option>}
                <option value="blank">Empty form</option>
                {history.length > 0 && <optgroup label="Run history (its exact inputs)">
                  {history.map((h) => <option key={h.id} value={h.id}>{runName(history, h.id)} · r{h.revision} · {h.mode} · {h.status}</option>)}
                </optgroup>}
              </select>
            </label>
          </div>
          {prefill && (
            <div className={`small as-launch-prefill${prefill.error ? " error-text" : " muted"}`} role={prefill.error ? "alert" : "status"} data-testid="as-launch-prefill" data-state={prefill.error ? "failed" : "loading"}>
              {prefill.error ? <>
                The inputs of {fromRun ? runName(history, fromRun.id) : "the run"} could not be read — {prefill.error}. Nothing can be launched from it until they are.{" "}
                <button type="button" className="btn small" onClick={() => startFrom(prefill.run)} data-testid="as-launch-prefill-retry">Retry</button>{" "}
                <button type="button" className="btn small" onClick={() => startFrom("blank")} data-testid="as-launch-prefill-blank">Use an empty form</button>
              </> : <>Reading the inputs of {fromRun ? runName(history, fromRun.id) : "the run"}…</>}
            </div>
          )}
          <fieldset className="as-launch-lock" disabled={locked}>
            <fieldset className="as-launch-section" data-testid="as-launch-inputs">
              <legend>Inputs</legend>
              {!current ? <div className="small muted" role="status">Reading revision {number}…</div> : !ports.length ? <div className="small muted">No inputs.</div> : fields.map((f) => {
                const id = `as-launch-${f.p.name}`, err = tried ? f.error : null;
                const described = [err && `${id}-error`, f.hint && `${id}-hint`, `${id}-about`].filter(Boolean).join(" ");
                const common = { id, "aria-invalid": err ? true : undefined, "aria-required": f.p.required || undefined, "aria-describedby": described, "data-focus": "" } as const;
                return (
                  <div key={`${gen}|${f.p.name}`} className={`as-launch-field${err ? " invalid" : ""}`} data-testid="as-launch-field" data-field={f.p.name} data-kind={f.kind} data-invalid={f.error ? "true" : "false"}>
                    <div className="as-launch-label">
                      <label htmlFor={f.usesVersion || f.kind === "structured" || f.kind === "folders" || f.kind === "list" ? undefined : id}><b>{f.p.name}</b>{f.p.required ? <span aria-hidden="true" className="error-text"> *</span> : <span className="muted"> (optional)</span>}</label>
                      <span id={`${id}-about`} className="small muted">{f.p.type}{f.p.readers.length ? ` · read by ${f.p.readers.join(", ")}` : ""}</span>
                      {(f.versions.length > 0 || frozen[f.p.name]) && <select className="as-launch-version" value={frozen[f.p.name] ?? ""} onChange={(e) => pickVersion(f.p.name, e.target.value)} data-testid="as-run-version" data-port={f.p.name} aria-label={`${f.p.name}: a frozen value version`}>
                        <option value="">a new value…</option>
                        {frozen[f.p.name] && !f.versions.some((x) => x.inputVersion === frozen[f.p.name]) && <option value={frozen[f.p.name]}>{f.version ? `v${f.version.number} (${f.version.type})` : "a version not in this project"}</option>}
                        {[...f.versions].reverse().map((x) => <option key={x.inputVersion} value={x.inputVersion} title={x.origin ?? undefined}>v{x.number}</option>)}
                      </select>}
                    </div>
                    {f.usesVersion ? (
                      <pre className="as-pre as-launch-frozen" data-testid="as-launch-frozen" tabIndex={0} data-focus="" aria-label={`${f.p.name}: the value of ${f.version ? `v${f.version.number}` : "the version"}`}
                        aria-invalid={err ? true : undefined} aria-describedby={described}>
                        {!f.shown || !f.version ? f.veil : typeof f.version.value === "string" ? f.version.value : j(f.version.value)}</pre>
                    ) : f.kind === "message" ? (
                      <MessageField common={common} name={f.p.name} value={isMessageDraft(f.v) ? f.v : null} disabled={locked} editorKey={`${gen}|${editor[f.p.name] ?? 0}`}
                        onChange={messageFor(f.p.name, editor[f.p.name] ?? 0)} onBusy={busyFor(f.p.name, editor[f.p.name] ?? 0)}
                        onCancelled={stoppedFor(f.p.name)} />
                    ) : f.kind === "document" ? (
                      <span data-focus-wrap=""><DocumentSource media={f.r?.mediaType ?? ""} text={String(f.v ?? "")} label={`${f.p.name}: ${f.p.type} source`} onChange={(v) => setVal(f.p.name, v)} test="as-run-input" port={f.p.name} /></span>
                    ) : f.kind === "prompt" ? (
                      <textarea {...common} className="as-launch-prompt" rows={4} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name}
                        placeholder={`Type the ${f.p.name}…`} spellCheck />
                    ) : f.kind === "folder" ? (
                      <span className="as-launch-path">
                        <input {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} data-enter="" placeholder="/absolute/path/to/folder" spellCheck={false} />
                        <button type="button" className="btn small" disabled={!canBrowse} onClick={() => openBrowse({ port: f.p.name, start: String(f.v ?? "").trim() || undefined })} data-testid="as-launch-browse" data-port={f.p.name} aria-label={`Browse for ${f.p.name}`} aria-haspopup="dialog">Browse…</button>
                      </span>
                    ) : f.kind === "folders" || f.kind === "list" ? (
                      <ListField name={f.p.name} folders={f.kind === "folders"} items={listOf(f.v)} optional={!f.p.required} onChange={(xs) => setVal(f.p.name, xs)} describedBy={described} invalid={!!err}
                        canBrowse={canBrowse} onBrowse={(index, start, added) => openBrowse({ port: f.p.name, index, start, added })} />
                    ) : f.kind === "boolean" ? (
                      <select {...common} value={f.v === true ? "true" : f.v === false ? "false" : ""} onChange={(e) => setVal(f.p.name, e.target.value === "" ? undefined : e.target.value === "true")} data-testid="as-run-input" data-port={f.p.name}>
                        <option value="">choose…</option><option value="true">true</option><option value="false">false</option>
                      </select>
                    ) : f.kind === "enum" ? (
                      <select {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name}>
                        <option value="">choose…</option>{(f.r?.values ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
                      </select>
                    ) : f.kind === "integer" || f.kind === "number" ? (
                      <input {...common} type="number" step={f.kind === "integer" ? 1 : "any"} min={f.r?.base === "positiveInteger" ? 1 : undefined} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)}
                        data-testid="as-run-input" data-port={f.p.name} data-enter="" className="as-launch-number" />
                    ) : f.kind === "structured" ? (
                      <div className="as-launch-structured" data-focus-wrap="" aria-describedby={described}>
                        <ValueEditor key={editor[f.p.name] ?? 0} t={{ ref: f.p.type }} value={f.v} onChange={(v) => setVal(f.p.name, v)} path={`launch.${f.p.name}`} pp="" name={f.p.name} required={f.p.required}
                          ctx={{ types, hidden: new Map(), viewer: "", onError: reportFor(f.p.name, editor[f.p.name] ?? 0) }} />
                      </div>
                    ) : f.kind === "json" ? (
                      <textarea {...common} className="as-json" rows={3} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} placeholder="a JSON value, or text" spellCheck={false} />
                    ) : (
                      <input {...common} value={String(f.v ?? "")} onChange={(e) => setVal(f.p.name, e.target.value)} data-testid="as-run-input" data-port={f.p.name} data-enter="" className="as-launch-text" />
                    )}
                    {!!stoppedReads[f.p.name]?.length && (
                      <div className="small warn" role="status" data-testid="as-run-message-cancelled">
                        Not added (the form started over, or another version or revision was chosen, while {stoppedReads[f.p.name].length === 1 ? "it was" : "they were"} read or written): {stoppedReads[f.p.name].join(", ")}. Add {stoppedReads[f.p.name].length === 1 ? "it" : "them"} again if needed.{" "}
                        <button type="button" className="link-btn" onClick={() => dismissStopped(f.p.name)} data-testid="as-run-message-cancelled-dismiss">Dismiss</button>
                      </div>
                    )}
                    {err && <span id={`${id}-error`} className="small error-text" data-testid="as-launch-error">{err}</span>}
                    {f.hint && !f.usesVersion && <span id={`${id}-hint`} className="small muted" data-testid="as-launch-hint">{f.hint}</span>}
                  </div>
                );
              })}
            </fieldset>
            <fieldset className="as-launch-section" data-testid="as-launch-where">
              <legend>Where it runs</legend>
              <div className="small" data-testid="as-launch-assignment">
                {machine.error !== null ? <span className="error-text" role="alert" data-testid="as-launch-assignment-error">The machine assignment could not be read ({machine.error}): where the run goes is not known. Retry, or choose where it runs for this launch.{" "}
                  <button type="button" className="btn small" onClick={machine.retry} data-testid="as-launch-assignment-retry">Retry</button></span>
                  : assignment === undefined ? "Reading the machine assignment…" : machine.unsupported ? "Machine assignment is not available here: runs run on this server." : assigned ? <>Assigned to <b>{assigned.machine}</b>{assigned.envScript ? <> · env <code>{assigned.envScript}</code></> : null}{assigned.workDir ? <> · folder <code>{assigned.workDir}</code></> : null}</> : "No machine assigned: runs run on this server."}
                {assignment !== undefined && !machine.unsupported && <>{" "}<button type="button" className="link-btn" onClick={onAssign} data-testid="as-launch-assign">{assigned ? "Change the assignment…" : "Assign a machine…"}</button></>}
              </div>
              <div className="as-row">
                <LaunchMachinePick value={onMachine} onChange={setOnMachine} assigned={assigned} unknown={machine.error !== null} />
                <span className="small muted">{onMachine ? "For this launch only; the assignment stays." : machine.error !== null ? "Nothing is launched until a target is chosen." : "Follows the assignment."}</span>
              </div>
              {host && <div className="as-row small">
                <label><input type="checkbox" checked={host.live} disabled={savingLive || !!studioToken()} onChange={(e) => void changeLive(e.target.checked)} data-testid="as-launch-live" /> Call live models</label>
                <span className="muted">{savingLive ? "Saving…" : "Host-wide until restart · uses provider credits"}{studioToken() ? " · owner only" : ""}</span>
              </div>}
              <label className="small">Budget (activations){" "}
                <input type="number" min={1} max={MAX_BUDGET} step={1} value={budget} onChange={(e) => setBudget(e.target.value)} size={6} placeholder="default" data-testid="as-run-budget" data-enter=""
                  aria-invalid={tried && budgetBad ? true : undefined} aria-describedby={tried && budgetBad ? "as-launch-budget-error" : undefined} />
              </label>
              {tried && budgetBad && <span id="as-launch-budget-error" className="small error-text" data-testid="as-launch-budget-error">A whole number from 1 to {MAX_BUDGET}.</span>}
            </fieldset>
            {mode === "debug" && (
              <fieldset className="as-launch-section as-block" data-testid="as-run-rules">
                <legend>Breakpoints and assertions</legend>
                <div className="as-row small">
                  <select value={rule.kind} onChange={(e) => setRule({ ...rule, kind: e.target.value as "break" | "assert" })} data-testid="as-run-rule-kind" aria-label="Rule kind"><option value="break">breakpoint</option><option value="assert">assertion</option></select>
                  at <select value={rule.site} onChange={(e) => setRule({ ...rule, site: e.target.value })} data-testid="as-run-rule-site" aria-label="Rule site"><option value="">node…</option>{sites.map((s) => <option key={s} value={s}>{s}</option>)}</select>
                  Round <input type="number" min={1} step={1} value={rule.round} onChange={(e) => setRule({ ...rule, round: e.target.value })} size={3} placeholder="any" data-testid="as-run-rule-round" aria-label="Round"
                    aria-invalid={roundBad || undefined} aria-describedby={roundBad ? "as-launch-round-error" : undefined} />
                  {rule.kind === "assert" && <input value={rule.expr} onChange={(e) => setRule({ ...rule, expr: e.target.value })} placeholder="left >= 0" data-testid="as-run-rule-expr" aria-label="Assertion" />}
                  <button type="button" className="btn small" disabled={!rule.site || roundBad || (rule.kind === "assert" && !rule.expr.trim())} onClick={addRule} data-testid="as-run-rule-add">Add rule</button>
                </div>
                {roundBad && <span id="as-launch-round-error" className="small error-text" data-testid="as-launch-round-error">A Round is a whole number from 1 (empty: any Round).</span>}
                {!rules.length && <div className="small muted">No rules: the run is recorded for the debugger and does not stop.</div>}
                <ul className="as-list small" aria-label="Rules">
                  {rules.map((r, i) => {
                    const gone = current && !sites.includes(r.site);
                    return <li key={r.id} data-testid="as-run-rule" data-id={r.id} data-site={r.site} data-kind={r.kind} data-stale={gone ? "true" : "false"}>{r.kind === "break" ? "breakpoint" : "assertion"} at <code>{r.site}</code>{r.round ? ` Round ${r.round}` : ""}{r.expr ? `: ${r.expr}` : ""}{gone ? <span className="error-text"> (not in this revision: remove it)</span> : null}{" "}
                      <button type="button" className="link-btn" onClick={() => setRules(rules.filter((_, n) => n !== i))} aria-label={`Remove the ${r.kind === "break" ? "breakpoint" : "assertion"} at ${r.site}`}>remove</button></li>;
                  })}
                </ul>
              </fieldset>
            )}
          </fieldset>
        </div>
        <footer className="as-launch-foot">
          <span className={`small as-launch-msg ${msg?.error ? "error-text" : "muted"}`} role={msg?.error ? "alert" : "status"} data-testid="as-msg" data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={busy} data-testid="as-launch-cancel">Cancel</button>
          <button type="button" className="btn primary" disabled={!canLaunch} onClick={() => void launch()} data-testid="as-launch-go"
            aria-keyshortcuts={mode === "debug" ? "F5" : "Control+F5"}>{busy ? "Launching…" : verb}</button>
        </footer>
      </div>
      {browse && <div ref={pickerBox}><FolderPicker title={`Choose ${browse.port}`} hint={`The folder for the input ${browse.port}, on ${target === "local" ? "this server" : target} (where the run goes).`} start={browse.start} machine={target === "local" ? undefined : target}
        onClose={() => {
          const b = browse;
          setBrowse(null);
          // Browse and add… that chose nothing leaves no empty row behind
          if (b.added && b.index !== undefined) setVals((x) => {
            const xs = listOf(x[b.port]) ?? [];
            return xs.length === b.index! + 1 && !xs[b.index!].trim() ? { ...x, [b.port]: xs.slice(0, -1) } : x;
          });
          const back = browseFrom.current;
          requestAnimationFrame(() => { if (back?.isConnected) back.focus(); });
        }} onChoose={(path) => {
          const b = browse;
          setBrowse(null);
          if (b.index === undefined) setVal(b.port, path);
          else setVals((x) => { const xs = [...(listOf(x[b.port]) ?? [])]; xs[b.index!] = path; return { ...x, [b.port]: xs }; });
          requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>(`[data-field="${CSS.escape(b.port)}"] [data-testid="${b.index === undefined ? "as-run-input" : "as-run-item"}"]${b.index === undefined ? "" : `[data-index="${b.index}"]`}`)?.focus());
        }} /></div>}
    </dialog>
  );
}

/** A message input: its text, and its mixed inputs (text files and pictures, also pasted or dropped into the text). */
function MessageField({ common, name, value, disabled, editorKey, onChange, onBusy, onCancelled }: {
  common: Record<string, unknown>; name: string; value: MessageDraft | null; disabled: boolean; editorKey: string;
  onChange: (part: Partial<MessageDraft>) => void; onBusy: (busy: boolean) => void;
  onCancelled: (names: string[]) => void;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  return (
    <div className="as-launch-message" data-testid="as-run-message" data-port={name} data-count={value?.items.length ?? 0}>
      <textarea {...common} ref={box} className="as-launch-prompt" rows={4} value={value?.text ?? ""} onChange={(e) => onChange({ text: e.target.value })}
        data-testid="as-run-input" data-port={name} placeholder={`Type the ${name}, or add text files and pictures…`} spellCheck />
      {!!value?.dropped?.length && (
        <div className="small warn" role="status" data-testid="as-run-message-dropped" data-count={value.dropped.length}>
          {value.dropped.length === 1 ? "A picture" : `${value.dropped.length} pictures`} of the version {value.dropped.length === 1 ? "is" : "are"} not copied into the new value:{" "}
          {value.dropped.map((n, i) => <span key={i}>{i ? ", " : ""}<code data-testid="as-run-message-dropped-name">{n}</code></span>)}. Add {value.dropped.length === 1 ? "it" : "them"} again to send {value.dropped.length === 1 ? "it" : "them"} with this run.{" "}
          <button type="button" className="link-btn" disabled={disabled} onClick={() => onChange({ dropped: undefined })} data-testid="as-run-message-dropped-dismiss">Dismiss</button>
        </div>
      )}
      <MixedInputs key={editorKey} items={value?.items ?? []} disabled={disabled} onChange={(items) => onChange({ items })} onBusy={onBusy} pasteTarget={box} onCancelled={onCancelled} />
    </div>
  );
}

/** A list of texts (folders, with Browse…): one row each, added, removed and reordered by buttons. Not given (no
    value) and an empty list (a value with no rows) are told apart. */
function ListField({ name, folders, items, optional, onChange, onBrowse, canBrowse, describedBy, invalid }: {
  name: string; folders: boolean; items: string[] | undefined; optional: boolean; onChange: (xs: string[] | undefined) => void; onBrowse: (index: number, start?: string, added?: boolean) => void;
  canBrowse: boolean; describedBy: string; invalid: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const what = folders ? "folder" : "item";
  const rows = items ?? [];
  const focusRow = (i: number) => requestAnimationFrame(() => (box.current?.querySelector<HTMLElement>(`[data-testid="as-run-item"][data-index="${i}"]`) ?? box.current?.querySelector<HTMLElement>('[data-testid="as-run-item-add"]'))?.focus());
  const add = () => { onChange([...rows, ""]); focusRow(rows.length); };
  return (
    <div ref={box} className="as-launch-list" role="group" aria-label={name} aria-describedby={describedBy} data-testid="as-run-list" data-port={name} data-state={items === undefined ? "absent" : rows.length ? "items" : "empty"}>
      {items === undefined ? <span className="small muted">Not given{optional ? " (left out of the run)" : ""}.</span>
        : !rows.length && <span className="small muted" data-testid="as-run-list-empty">An empty list (no {what}s).</span>}
      {rows.map((x, i) => (
        <div key={i} className="as-launch-path" data-testid="as-run-row">
          <input value={x} onChange={(e) => onChange(rows.map((y, n) => (n === i ? e.target.value : y)))} aria-label={`${name}: ${what} ${i + 1}`} aria-invalid={invalid || undefined}
            data-testid="as-run-item" data-index={i} data-focus={i === 0 ? "" : undefined} placeholder={folders ? "/absolute/path/to/folder" : ""} spellCheck={false}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) { e.preventDefault(); add(); } }} />
          {folders && <button type="button" className="btn small" disabled={!canBrowse} onClick={() => onBrowse(i, x.trim() || undefined)} aria-label={`Browse for ${what} ${i + 1}`} aria-haspopup="dialog" data-testid="as-launch-browse" data-port={name} data-index={i}>Browse…</button>}
          <button type="button" className="btn small" disabled={i === 0} onClick={() => { const xs = [...rows]; [xs[i - 1], xs[i]] = [xs[i], xs[i - 1]]; onChange(xs); }} aria-label={`Move ${what} ${i + 1} up`}>↑</button>
          <button type="button" className="btn small" onClick={() => { onChange(rows.filter((_, n) => n !== i)); focusRow(Math.max(0, i - 1)); }} aria-label={`Remove ${what} ${i + 1}`} data-testid="as-run-item-remove">✕</button>
        </div>
      ))}
      <span className="as-row">
        <button type="button" className="btn small" onClick={add} data-testid="as-run-item-add" data-focus={rows.length ? undefined : ""}>+ Add {what}</button>
        {folders && <button type="button" className="btn small" disabled={!canBrowse} onClick={() => { onChange([...rows, ""]); onBrowse(rows.length, undefined, true); }} aria-haspopup="dialog" data-testid="as-run-item-browse">Browse and add…</button>}
        {items === undefined && <button type="button" className="btn small" onClick={() => onChange([])} data-testid="as-run-list-set-empty">Use an empty list</button>}
        {items !== undefined && optional && <button type="button" className="btn small" onClick={() => onChange(undefined)} data-testid="as-run-list-clear">Leave out</button>}
      </span>
    </div>
  );
}
