/* Mixed inputs: an ordered list of documents (UTF-8 text, JSON, XML, …) and pictures (PNG, JPEG, WebP) sent along
   with a message or a run. Items are chosen from the computer, dropped, pasted, or written inline; each is previewed
   and can be edited (documents), moved up or down, or taken out. The same file may be added more than once. The
   list is controlled by its owner: `items` is exactly what goes to the server (each {name, mediaType, text} or
   {name, mediaType, data_url}). */
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";

export type MixedItem =
  | { name: string; mediaType: string; text: string }
  | { name: string; mediaType: string; data_url: string };

export const MIXED_LIMITS = { items: 32, imageBytes: 5 * 1024 * 1024, docBytes: 128 * 1024, totalBytes: 16 * 1024 * 1024 };
export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];

export const isImage = (i: MixedItem): i is { name: string; mediaType: string; data_url: string } => "data_url" in i;
/** The application/* types of plain-text formats the server takes as documents (mixed_inputs.TEXT_APPLICATION). */
const TEXT_APPLICATION = new Set([
  "application/yaml", "application/x-yaml", "application/toml", "application/x-toml", "application/javascript",
  "application/x-javascript", "application/ecmascript", "application/typescript", "application/x-typescript",
  "application/x-sh", "application/x-shellscript", "application/sql", "application/x-sql", "application/csv",
  "application/x-ndjson", "application/ndjson", "application/x-jsonlines", "application/graphql",
  "application/x-python", "application/x-python-code", "application/x-tex", "application/x-latex",
  "application/x-httpd-php", "application/x-perl", "application/x-ruby", "application/x-subrip",
]);
/** Whether a media type is a document the server takes (UTF-8 text). */
export const isDocType = (t: string) => /^text\/[\w.+-]+$/.test(t) || t === "application/json" || t === "application/xml"
  || /^application\/[\w.-]+\+(json|xml|yaml)$/.test(t) || TEXT_APPLICATION.has(t);
const utf8 = new TextEncoder();
/** The bytes an item weighs (a picture decoded, a document as UTF-8). */
export const itemBytes = (i: MixedItem) => isImage(i) ? base64Bytes(i.data_url.slice(i.data_url.indexOf(",") + 1)) : utf8.encode(i.text).length;
/** The bytes base64 `b` decodes to (its `=` padding is not data). */
export const base64Bytes = (b: string) => {
  const n = b.replace(/\s+/g, "").length;
  const pad = b.endsWith("==") ? 2 : b.endsWith("=") ? 1 : 0;
  return Math.max(0, Math.floor((n * 3) / 4) - pad);
};
export const totalBytes = (items: MixedItem[]) => items.reduce((n, i) => n + itemBytes(i), 0);

const EXT: Record<string, string> = {
  txt: "text/plain", text: "text/plain", log: "text/plain", md: "text/markdown", markdown: "text/markdown", csv: "text/csv", tsv: "text/tab-separated-values",
  html: "text/html", htm: "text/html", css: "text/css", yaml: "text/yaml", yml: "text/yaml", toml: "text/x-toml", ini: "text/plain", cfg: "text/plain", conf: "text/plain",
  env: "text/plain", properties: "text/plain", rst: "text/x-rst", adoc: "text/plain", tex: "text/x-tex", srt: "text/plain", vtt: "text/vtt",
  json: "application/json", jsonl: "text/plain", ndjson: "text/plain", geojson: "application/geo+json", xml: "application/xml",
  svg: "application/xml", xsd: "application/xml", xsl: "application/xml", xslt: "application/xml", rss: "application/rss+xml", atom: "application/atom+xml",
  js: "text/javascript", mjs: "text/javascript", cjs: "text/javascript", ts: "text/x-typescript", tsx: "text/x-typescript", jsx: "text/javascript",
  py: "text/x-python", rb: "text/x-ruby", go: "text/x-go", rs: "text/x-rust", java: "text/x-java", kt: "text/x-kotlin", c: "text/x-c", h: "text/x-c",
  cpp: "text/x-c++", hpp: "text/x-c++", cs: "text/x-csharp", php: "text/x-php", pl: "text/x-perl", swift: "text/x-swift", lua: "text/x-lua",
  sh: "text/x-shellscript", bash: "text/x-shellscript", zsh: "text/x-shellscript", sql: "text/x-sql", graphql: "text/plain", diff: "text/x-diff", patch: "text/x-diff",
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", webp: "image/webp",
};
/** A file's media type: the browser's when the server takes it, else from its extension (browsers often leave .md,
 * .yaml, … untyped, and give some text files a type of another kind: .ts as video/mp2t, .svg as image/svg+xml). */
const typeOf = (f: File) => {
  const t = (f.type || "").toLowerCase().split(";")[0].trim();
  if (t && (IMAGE_TYPES.includes(t) || isDocType(t))) return t;
  return EXT[(f.name.split(".").pop() ?? "").toLowerCase()] ?? t;
};
const ACCEPT = [...IMAGE_TYPES, "text/*", "application/json", "application/xml", ...TEXT_APPLICATION, ...Object.keys(EXT).map((e) => `.${e}`)].join(",");

const size = (n: number) => n >= 1024 * 1024 ? `${Math.round((n / 1024 / 1024) * 10) / 10} MiB` : n >= 1024 ? `${Math.round((n / 1024) * 10) / 10} KiB` : `${n} B`;
const LIMIT_TEXT = `up to ${MIXED_LIMITS.items} items: PNG, JPEG or WebP pictures of at most ${size(MIXED_LIMITS.imageBytes)}, UTF-8 text, JSON, XML, YAML, code or other plain-text documents of at most ${size(MIXED_LIMITS.docBytes)}, ${size(MIXED_LIMITS.totalBytes)} in all`;

/** The namespace the browser puts its own <parsererror> report in (learnt once from a document that cannot parse):
 * a document's own element of that name, in its own (or no) namespace, is content, not an error. */
let errorNs: string | null | undefined;
const parserErrorNs = () => {
  if (errorNs === undefined) errorNs = new DOMParser().parseFromString("<", "application/xml").getElementsByTagName("parsererror")[0]?.namespaceURI ?? null;
  return errorNs;
};
export const wellFormedXml = (text: string) => {
  const doc = new DOMParser().parseFromString(text, "application/xml");
  const ns = parserErrorNs();
  return !(ns ? doc.getElementsByTagNameNS(ns, "parsererror") : doc.getElementsByTagName("parsererror")).length;
};

// what the server refuses in any document (mixed_inputs): control characters other than tab and line ends, and
// UTF-16 halves without their pair (they have no UTF-8 form)
const CONTROL = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/;
const LONE_SURROGATE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;
const JSON_DEPTH = 200;
const XML_DECL = /^\uFEFF?<\?xml\s[^>]*?\bencoding\s*=\s*(["'])([^"']*)\1/;
/** Whether an XML text's own DTD (the internal subset of its DOCTYPE, which only the prolog may hold) declares an
 * entity, as the server's parser reads it: comments, processing instructions and quoted literals are skipped, so a
 * DOCTYPE shown in a comment or CDATA section, or a "]>" inside a comment of the subset, is not mistaken for one. */
function declaresXmlEntities(text: string): boolean {
  let i = text.startsWith("\uFEFF") ? 1 : 0;
  const skipPast = (end: string) => { const k = text.indexOf(end, i); i = k < 0 ? text.length : k + end.length; };
  const skipQuoted = () => { const q = text[i++]; skipPast(q); };
  // the prolog: an XML declaration, comments, processing instructions and white space, then perhaps the DOCTYPE
  for (;;) {
    while (i < text.length && /\s/.test(text[i])) i++;
    if (text.startsWith("<!--", i)) { i += 4; skipPast("-->"); }
    else if (text.startsWith("<?", i)) { i += 2; skipPast("?>"); }
    else if (text.startsWith("<!DOCTYPE", i)) break;
    else return false;
  }
  i += 9;
  while (i < text.length && text[i] !== "[") {
    if (text[i] === ">") return false; // (no internal subset)
    if (text[i] === '"' || text[i] === "'") skipQuoted(); else i++;
  }
  i++;
  while (i < text.length && text[i] !== "]") {
    if (text.startsWith("<!--", i)) { i += 4; skipPast("-->"); }
    else if (text.startsWith("<?", i)) { i += 2; skipPast("?>"); }
    else if (text.startsWith("<!ENTITY", i)) return true;
    else if (text.startsWith("<!", i)) {
      // another markup declaration (ELEMENT, ATTLIST, NOTATION): to its end, past its quoted literals
      i += 2;
      while (i < text.length && text[i] !== ">") { if (text[i] === '"' || text[i] === "'") skipQuoted(); else i++; }
      i++;
    } else i++;
  }
  return false;
}
/** How deep a JSON text's arrays and objects nest (brackets inside strings do not count). */
const jsonDepth = (text: string) => {
  let depth = 0, level = 0, inStr = false, esc = false;
  for (const ch of text) {
    if (inStr) { if (esc) esc = false; else if (ch === "\\") esc = true; else if (ch === '"') inStr = false; }
    else if (ch === '"') inStr = true;
    else if (ch === "[" || ch === "{") depth = Math.max(depth, ++level);
    else if (ch === "]" || ch === "}") level -= 1;
  }
  return depth;
};

/** Why a document's text cannot go as `mediaType` (null: it can): the server's checks, made before it is sent. */
function docProblem(name: string, mediaType: string, text: string): string | null {
  if (utf8.encode(text).length > MIXED_LIMITS.docBytes) return `${name} is larger than ${size(MIXED_LIMITS.docBytes)}.`;
  if (CONTROL.test(text)) return `${name} contains control characters.`;
  if (LONE_SURROGATE.test(text)) return `${name} is not valid UTF-8 text.`;
  if (mediaType === "application/json" || mediaType === "text/json" || mediaType.endsWith("+json")) {
    if (jsonDepth(text) > JSON_DEPTH) return `${name} is not valid JSON (it nests deeper than ${JSON_DEPTH} levels).`;
    try { JSON.parse(text.replace(/^\uFEFF/, "")); } catch (e) { return `${name} is not valid JSON (${e instanceof Error ? e.message : String(e)}).`; }
  }
  if (mediaType === "application/xml" || mediaType.endsWith("+xml") || mediaType === "text/xml") {
    const enc = XML_DECL.exec(text)?.[2].trim().toLowerCase();
    if (enc && !["utf-8", "utf8", "us-ascii", "ascii"].includes(enc)) return `${name} declares the encoding ${enc}: an XML input is UTF-8.`;
    if ((enc === "us-ascii" || enc === "ascii") && !/^[\x00-\x7f]*$/.test(text.replace(/^\uFEFF/, ""))) return `${name} declares the encoding ${enc} but has non-ASCII characters.`;
    if (declaresXmlEntities(text)) return `${name} declares XML entities, which are not accepted.`;
    if (!wellFormedXml(text)) return `${name} is not well-formed XML.`;
  }
  return null;
}

const readAs = (f: File, how: "url" | "bytes") => new Promise<string | ArrayBuffer>((ok, fail) => {
  const r = new FileReader();
  r.onload = () => ok(r.result as string | ArrayBuffer);
  r.onerror = () => fail(r.error);
  if (how === "url") r.readAsDataURL(f); else r.readAsArrayBuffer(f);
});

/** Read one file as an item, or say why it cannot be one (its own type, size and content; the limits of the whole
 * list are checked when it is added, against the list as it is then). */
async function readItem(f: File): Promise<{ item: MixedItem } | { error: string }> {
  const name = f.name || "pasted";
  const mediaType = typeOf(f);
  const image = IMAGE_TYPES.includes(mediaType);
  if (!image && !isDocType(mediaType)) return { error: `${name}${mediaType ? ` (${mediaType})` : ""} is not a PNG, JPEG or WebP picture nor a UTF-8 text, JSON or XML document.` };
  const limit = image ? MIXED_LIMITS.imageBytes : MIXED_LIMITS.docBytes;
  if (f.size > limit) return { error: `${name} is larger than ${size(limit)}.` };
  try {
    if (image) {
      const url = String(await readAs(f, "url"));
      const data_url = url.replace(/^data:[^;,]*/, `data:${mediaType}`);
      if (!data_url.startsWith(`data:${mediaType};base64,`)) return { error: `Could not read ${name}.` };
      return { item: { name, mediaType, data_url } };
    }
    let text: string;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(await readAs(f, "bytes") as ArrayBuffer); } catch { return { error: `${name} is not UTF-8 text.` }; }
    const why = docProblem(name, mediaType, text);
    return why ? { error: why } : { item: { name, mediaType, text } };
  } catch {
    return { error: `Could not read ${name}.` };
  }
}

/** `have` with the items read appended in their order, as far as the count and total limits allow (each one left
 * out is named). */
function appendWithin(have: MixedItem[], read: ({ item: MixedItem } | { error: string })[]): { next: MixedItem[]; errors: string[] } {
  const next = [...have], errors: string[] = [];
  let total = totalBytes(have);
  for (const r of read) {
    if ("error" in r) { errors.push(r.error); continue; }
    const n = itemBytes(r.item);
    if (next.length >= MIXED_LIMITS.items) { errors.push(`At most ${MIXED_LIMITS.items} items: ${r.item.name} was not added.`); continue; }
    if (total + n > MIXED_LIMITS.totalBytes) { errors.push(`${r.item.name} would make the inputs larger than ${size(MIXED_LIMITS.totalBytes)} in all.`); continue; }
    next.push(r.item);
    total += n;
  }
  return { next, errors };
}

const FORMATS = [
  { mediaType: "text/plain", label: "Text", ext: "txt" },
  { mediaType: "application/json", label: "JSON", ext: "json" },
  { mediaType: "application/xml", label: "XML", ext: "xml" },
  { mediaType: "text/markdown", label: "Markdown", ext: "md" },
  { mediaType: "text/yaml", label: "YAML", ext: "yaml" },
  { mediaType: "text/csv", label: "CSV", ext: "csv" },
];
const FORMAT_EXT = /\.(txt|json|xml|md|yaml|csv)$/;

interface Props {
  items: MixedItem[];
  onChange: (items: MixedItem[]) => void;
  disabled?: boolean;
  /** true while files are being read (their items are not in `items` yet) */
  onBusy?: (busy: boolean) => void;
  /** another element (e.g. a message box) whose pasted and dropped files are added too */
  pasteTarget?: RefObject<HTMLElement | null>;
  /** files still being read when this unmounts (e.g. the owner shows another draft) are not added anywhere, nor is
   * an input still being written: their names, so that the owner can say so */
  onCancelled?: (names: string[]) => void;
}

/** The inputs of one message or run: add (choose, drop, paste, write), preview, edit, reorder and remove them.
 * `onBusy(true)` while it holds something not yet in `items` (files being read, an input being written or edited):
 * the owner should not send meanwhile. Additions are queued and each is checked against the list as it then is; an
 * owner that shows another list remounts this (another `key`): what was still being read is dropped (onCancelled). */
export function MixedInputs({ items, onChange, disabled, onBusy, pasteTarget, onCancelled }: Props) {
  // the list as last given or as this changed it (its owner may not have rendered it yet)
  const latest = useRef(items);
  const seen = useRef(items);
  if (seen.current !== items) { seen.current = items; latest.current = items; }
  const changeRef = useRef(onChange);
  changeRef.current = onChange;
  const busyRef = useRef(onBusy);
  busyRef.current = onBusy;
  const cancelRef = useRef(onCancelled);
  cancelRef.current = onCancelled;
  const commit = (next: MixedItem[]) => { latest.current = next; changeRef.current(next); };

  const [pending, setPending] = useState(0);
  const waiting = useRef<string[][]>([]); // the names of the queued additions, in order
  const queue = useRef<Promise<void>>(Promise.resolve());
  const alive = useRef(true);
  const [errors, setErrors] = useState<string[]>([]);
  // the input being written (`of`: null) or edited (`of`: the item edited, found again by identity when saved)
  const [entry, setEntry] = useState<{ of: MixedItem | null; name: string; mediaType: string; text: string } | null>(null);
  const editing = useRef(false);
  editing.current = !!entry;
  const entryRef = useRef(entry);
  entryRef.current = entry;
  const [entryError, setEntryError] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const busy = pending > 0 || !!entry;
  const reported = useRef(false);
  useEffect(() => {
    if (busy === reported.current) return;
    reported.current = busy;
    busyRef.current?.(busy);
  }, [busy]);
  // (in the commit that unmounts this, before any read still under way can finish)
  useLayoutEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      const open = entryRef.current;
      const lost = [...waiting.current.flat(), ...(open && open.text.trim() ? [`${open.name.trim() || "the input"} (being written)`] : [])];
      waiting.current = [];
      if (lost.length) cancelRef.current?.(lost);
      if (reported.current) { reported.current = false; busyRef.current?.(false); }
    };
  }, []);

  const add = (files: File[]) => {
    if (!files.length || disabled) return;
    if (editing.current) {
      setErrors([`Finish or cancel the input you are writing first: ${files.map((f) => f.name || "pasted").join(", ")} ${files.length === 1 ? "was" : "were"} not added.`]);
      return;
    }
    const names = files.map((f) => f.name || "pasted");
    if (!waiting.current.length) setErrors([]);
    waiting.current.push(names);
    setPending((n) => n + 1);
    queue.current = queue.current.then(async () => {
      // the limits of the whole list are checked before each file is read, against the list as it now is and what
      // this batch read so far (a file's size is what it weighs as an input), so that nothing beyond them is read
      const read: ({ item: MixedItem } | { error: string })[] = [];
      let count = latest.current.length, total = totalBytes(latest.current);
      for (const f of files) {
        const name = f.name || "pasted";
        if (count >= MIXED_LIMITS.items) { read.push({ error: `At most ${MIXED_LIMITS.items} items: ${name} was not added.` }); continue; }
        if (total + f.size > MIXED_LIMITS.totalBytes) { read.push({ error: `${name} would make the inputs larger than ${size(MIXED_LIMITS.totalBytes)} in all.` }); continue; }
        const got = await readItem(f);
        if (!alive.current) return;
        if ("item" in got) { count += 1; total += itemBytes(got.item); }
        read.push(got);
      }
      const { next, errors: errs } = appendWithin(latest.current, read);
      waiting.current.shift();
      if (next.length !== latest.current.length) commit(next);
      if (errs.length) setErrors((e) => [...e, ...errs]);
    }).catch(() => undefined).finally(() => { if (alive.current) setPending((n) => n - 1); });
  };
  const addRef = useRef(add);
  addRef.current = add;

  const filesOf = (d: DataTransfer | null) => Array.from(d?.files ?? []);
  useEffect(() => {
    const el = pasteTarget?.current;
    if (!el) return;
    const paste = (e: ClipboardEvent) => {
      const files = filesOf(e.clipboardData);
      if (!files.length) return;
      e.preventDefault(); // the file, not its name; text copied along with it still goes into the box
      const plain = e.clipboardData?.getData("text/plain");
      if (plain) document.execCommand("insertText", false, plain);
      addRef.current(files);
    };
    const dragOver = (e: DragEvent) => { if (Array.from(e.dataTransfer?.types ?? []).includes("Files")) e.preventDefault(); };
    const drop = (e: DragEvent) => { const files = filesOf(e.dataTransfer); if (files.length) { e.preventDefault(); addRef.current(files); } };
    el.addEventListener("paste", paste);
    el.addEventListener("dragover", dragOver);
    el.addEventListener("drop", drop);
    return () => { el.removeEventListener("paste", paste); el.removeEventListener("dragover", dragOver); el.removeEventListener("drop", drop); };
  }, [pasteTarget]);

  // moving and removing wait for the input being written or edited (its place could change under it)
  const move = (k: number, d: number) => {
    const cur = latest.current, j = k + d;
    if (editing.current || j < 0 || j >= cur.length) return;
    const next = [...cur];
    [next[k], next[j]] = [next[j], next[k]];
    commit(next);
  };
  const remove = (k: number) => {
    if (editing.current) return;
    commit(latest.current.filter((_, n) => n !== k));
    setErrors([]);
  };
  const openEntry = (at: number | null) => {
    if (editing.current) return;
    editing.current = true;
    setEntryError(null);
    const cur = latest.current;
    if (at === null) {
      const n = cur.filter((i) => !isImage(i)).length + 1;
      setEntry({ of: null, name: `input-${n}.txt`, mediaType: "text/plain", text: "" });
    } else {
      const it = cur[at];
      if (it && !isImage(it)) setEntry({ of: it, name: it.name, mediaType: it.mediaType, text: it.text });
      else editing.current = false;
    }
  };
  const setFormat = (mediaType: string) => setEntry((e) => {
    if (!e) return e;
    const f = FORMATS.find((x) => x.mediaType === mediaType);
    const name = f && FORMAT_EXT.test(e.name) ? e.name.replace(FORMAT_EXT, `.${f.ext}`) : e.name;
    return { ...e, mediaType, name };
  });
  const closeEntry = () => { editing.current = false; setEntry(null); setEntryError(null); };
  const saveEntry = () => {
    if (!entry) return;
    const name = entry.name.trim();
    if (!name) { setEntryError("Give it a name."); return; }
    const why = docProblem(name, entry.mediaType, entry.text);
    if (why) { setEntryError(why); return; }
    const cur = latest.current;
    const at = entry.of ? cur.indexOf(entry.of) : -1;
    if (entry.of && at < 0) { setEntryError(`${entry.of.name} is no longer in the list: cancel, or copy what you wrote.`); return; }
    const item: MixedItem = { name, mediaType: entry.mediaType, text: entry.text };
    const rest = at >= 0 ? cur.filter((_, n) => n !== at) : cur;
    if (at < 0 && cur.length >= MIXED_LIMITS.items) { setEntryError(`At most ${MIXED_LIMITS.items} items.`); return; }
    if (totalBytes(rest) + itemBytes(item) > MIXED_LIMITS.totalBytes) { setEntryError(`The inputs would be larger than ${size(MIXED_LIMITS.totalBytes)} in all.`); return; }
    commit(at >= 0 ? cur.map((x, n) => (n === at ? item : x)) : [...cur, item]);
    closeEntry();
  };

  const full = items.length >= MIXED_LIMITS.items;
  const total = totalBytes(items);
  return (
    <div className={`mixed-inputs${over ? " drop" : ""}`} data-testid="mixed-inputs" data-count={items.length} data-bytes={total} data-busy={busy ? "true" : "false"} data-pending={pending}
      onDragOver={(e) => { if (!disabled && Array.from(e.dataTransfer.types).includes("Files")) { e.preventDefault(); setOver(true); } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { setOver(false); const files = filesOf(e.dataTransfer); if (files.length) { e.preventDefault(); add(files); } }}
      onPaste={(e) => { const files = filesOf(e.clipboardData); if (files.length && !(pasteTarget?.current?.contains(e.target as Node))) { e.preventDefault(); add(files); } }}>
      {items.length > 0 && (
        <ol className="mixed-list" data-testid="mixed-list">
          {items.map((it, k) => (
            <li key={k} className={`mixed-item${entry?.of === it ? " editing" : ""}`} data-editing={entry?.of === it ? "true" : undefined} data-testid="mixed-item" data-name={it.name} data-media-type={it.mediaType} data-kind={isImage(it) ? "image" : "text"}>
              <span className="mixed-preview">
                {isImage(it) ? <img src={it.data_url} alt={it.name} data-testid="mixed-item-image" />
                  : <pre data-testid="mixed-item-text">{it.text.length > 300 ? `${it.text.slice(0, 300)}…` : it.text || "(empty)"}</pre>}
              </span>
              <span className="mixed-meta small">
                <b data-testid="mixed-item-name">{it.name}</b>
                <span className="muted"> · {it.mediaType} · {size(itemBytes(it))}</span>
              </span>
              <span className="mixed-actions">
                {!isImage(it) && <button type="button" className="icon-btn small" disabled={disabled || !!entry} onClick={() => openEntry(k)} aria-label={`Edit ${it.name}`} data-testid="mixed-item-edit" title="Edit">✎</button>}
                <button type="button" className="icon-btn small" disabled={disabled || !!entry || k === 0} onClick={() => move(k, -1)} aria-label={`Move ${it.name} up`} data-testid="mixed-item-up" title="Move up">↑</button>
                <button type="button" className="icon-btn small" disabled={disabled || !!entry || k === items.length - 1} onClick={() => move(k, 1)} aria-label={`Move ${it.name} down`} data-testid="mixed-item-down" title="Move down">↓</button>
                <button type="button" className="icon-btn small" disabled={disabled || !!entry} onClick={() => remove(k)} aria-label={`Remove ${it.name}`} data-testid="mixed-item-remove" title="Remove">×</button>
              </span>
            </li>
          ))}
        </ol>
      )}
      {entry && (
        <div className="mixed-entry" data-testid="mixed-entry">
          <div className="as-row small">
            <select value={entry.mediaType} onChange={(e) => setFormat(e.target.value)} disabled={disabled} aria-label="Format" data-testid="mixed-entry-format">
              {FORMATS.map((f) => <option key={f.mediaType} value={f.mediaType}>{f.label}</option>)}
              {!FORMATS.some((f) => f.mediaType === entry.mediaType) && <option value={entry.mediaType}>{entry.mediaType}</option>}
            </select>
            <input value={entry.name} onChange={(e) => setEntry({ ...entry, name: e.target.value })} disabled={disabled} aria-label="Name" data-testid="mixed-entry-name" />
          </div>
          <textarea rows={5} value={entry.text} onChange={(e) => setEntry({ ...entry, text: e.target.value })} disabled={disabled} aria-label="Content" data-testid="mixed-entry-text"
            placeholder={entry.mediaType === "application/json" ? '{"key": "value"}' : entry.mediaType === "application/xml" ? "<root>…</root>" : "Text"} />
          {entryError && <div className="warn small" role="alert" data-testid="mixed-entry-error">{entryError}</div>}
          <div className="as-row">
            <button type="button" className="btn small primary" disabled={disabled} onClick={saveEntry} data-testid="mixed-entry-save">{entry.of ? "Save" : "Add"}</button>
            <button type="button" className="btn small" onClick={closeEntry} data-testid="mixed-entry-cancel">Cancel</button>
          </div>
        </div>
      )}
      <div className="as-row small mixed-bar">
        <button type="button" className="btn small" disabled={disabled || full || !!entry} onClick={() => input.current?.click()} data-testid="mixed-choose"
          title={full ? `At most ${MIXED_LIMITS.items} items` : entry ? "Finish or cancel the input you are writing first" : `Add files: ${LIMIT_TEXT}. You can also drop or paste them.`}>Add files…</button>
        <input ref={input} type="file" multiple hidden accept={ACCEPT} disabled={disabled} data-testid="mixed-choose-input"
          onChange={(e) => { const files = Array.from(e.target.files ?? []); e.target.value = ""; add(files); }} />
        <button type="button" className="btn small" disabled={disabled || full || !!entry} onClick={() => openEntry(null)} data-testid="mixed-write" title="Write a text, JSON, XML, Markdown, YAML or CSV input">Write input…</button>
        {pending > 0 && <span className="muted" data-testid="mixed-reading">Reading files…</span>}
        {entry && <span className="muted" data-testid="mixed-entry-open">Add or cancel the input you are writing before sending.</span>}
        {items.length > 0 && <span className="muted" data-testid="mixed-summary">{items.length} input{items.length === 1 ? "" : "s"} · {size(total)}</span>}
      </div>
      {errors.length > 0 && <ul className="warn small mixed-errors" role="alert" data-testid="mixed-errors">{errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
    </div>
  );
}
