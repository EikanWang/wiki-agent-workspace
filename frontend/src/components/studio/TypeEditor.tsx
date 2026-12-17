/* The editor of a Type component: one draft shown as a form (the type tree), a table (its fields) or raw (the
   stored definition), and a sample value typed in WAW's value form (DataEditor's ValueEditor) and checked by the
   store — absent, null, false and zero stay distinct, and pasted text with a key written twice is refused. */
import { useEffect, useRef, useState } from "react";
import { type EdCtx, type T, TypeTree, ValueEditor } from "../DataEditor";
import { type Diag, spost } from "../agentStudioApi";
import { cap, Diags, errText, FieldDiags, j, type Msg, Status, TypeSelect } from "./common";
import type { EditorCtx } from "./StudioEditors";
import { documentFormats } from "../DocumentSource";

const KINDS = ["scalar", "enum", "record", "collection", "list", "map", "document", "artifact"] as const;
const BASES = ["integer", "finiteNumber", "string", "boolean"];
interface Field { id: string; type: T; required: boolean; nullable: boolean; visibility?: string; label?: string }
const fresh = (k: string): T => (k === "scalar" ? { kind: k, base: "integer" } : k === "enum" ? { kind: k, values: ["a"] } : k === "record" ? { kind: k, fields: [] }
  : k === "collection" ? { kind: k, item: { kind: "record", fields: [{ id: "id", type: { ref: "Text" }, required: true, nullable: false } as never] }, key: "id" }
    : k === "list" ? { kind: k, item: { ref: "Integer" } } : k === "map" ? { kind: k, value: { ref: "Integer" } } : k === "document" ? { kind: k, mediaType: "text/markdown" } : { kind: k });

/** One node of a type definition: a reference to a named type, or a structure of one kind. */
function TypeNode({ t, onChange, path, c, depth = 0 }: { t: T | undefined; onChange: (t: T) => void; path: string; c: EditorCtx; depth?: number }) {
  const isRef = !!t && "ref" in t;
  const k = isRef ? "ref" : t?.kind ?? "";
  if (depth > 6) return <span className="small muted">(nested too deep to show: use the raw view)</span>;
  return (
    <div className="as-type-node" data-testid="as-type-node" data-path={path} data-kind={k}>
      <select value={k} onChange={(e) => onChange(e.target.value === "ref" ? { ref: "Integer" } : fresh(e.target.value))} data-testid="as-type-kind" data-path={path} aria-label={`Kind at ${path}`}>
        <option value="ref">a named type</option>
        {KINDS.map((x) => <option key={x} value={x}>{x}</option>)}
      </select>
      {isRef && <TypeSelect names={c.typeNames.filter((n) => n !== c.view.name)} value={t!.ref} onChange={(v) => onChange({ ...t, ref: v })} test="as-type-ref" label={`Type at ${path}`} />}
      {k === "scalar" && <>
        <select value={t!.base ?? ""} onChange={(e) => onChange({ ...t, base: e.target.value })} data-testid="as-type-base" data-path={path} aria-label={`Base at ${path}`}>
          {BASES.map((b) => <option key={b} value={b}>{b}</option>)}
        </select>
        <input value={t!.unit ?? ""} onChange={(e) => { const n = { ...t }; if (e.target.value) n.unit = e.target.value; else delete n.unit; onChange(n); }} placeholder="unit" size={6} data-testid="as-type-unit" data-path={path} aria-label={`Unit at ${path}`} />
      </>}
      {k === "enum" && <input value={(t!.values ?? []).join(", ")} onChange={(e) => onChange({ ...t, values: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} placeholder="a, b, c" data-testid="as-type-values" data-path={path} aria-label={`Values at ${path}`} />}
      {k === "document" && <>
        <select aria-label={`Document format at ${path}`} value={documentFormats.has(t!.mediaType ?? "") ? t!.mediaType : ""}
          onChange={(e) => onChange({ ...t, mediaType: e.target.value })}>
          {Array.from(documentFormats, ([media, name]) => <option key={media} value={media}>{name}</option>)}
          <option value="">Custom format</option>
        </select>
        {!documentFormats.has(t!.mediaType ?? "") && <input value={t!.mediaType ?? ""} onChange={(e) => onChange({ ...t, mediaType: e.target.value })} placeholder="Media type" data-testid="as-type-media" data-path={path} aria-label={`Media type at ${path}`} />}
      </>}
      {k === "collection" && <label className="small">key field <input value={t!.key ?? ""} onChange={(e) => onChange({ ...t, key: e.target.value })} size={8} data-testid="as-type-key" data-path={path} aria-label={`Key at ${path}`} /></label>}
      <FieldDiags list={c.diags} path={path} />
      {k === "record" && <Fields fields={(t!.fields ?? []) as unknown as Field[]} onChange={(f) => onChange({ ...t, fields: f as never })} path={path} c={c} depth={depth} />}
      {(k === "collection" || k === "list") && <div className="as-type-child"><span className="small muted">each {k === "collection" ? "row" : "item"}</span><TypeNode t={t!.item} onChange={(x) => onChange({ ...t, item: x })} path={`${path}.item`} c={c} depth={depth + 1} /></div>}
      {k === "map" && <div className="as-type-child"><span className="small muted">each value</span><TypeNode t={t!.value} onChange={(x) => onChange({ ...t, value: x })} path={`${path}.value`} c={c} depth={depth + 1} /></div>}
    </div>
  );
}
function Fields({ fields, onChange, path, c, depth }: { fields: Field[]; onChange: (f: Field[]) => void; path: string; c: EditorCtx; depth: number }) {
  const [id, setId] = useState("");
  const put = (i: number, f: Field) => onChange(fields.map((x, n) => (n === i ? f : x)));
  return (
    <div className="as-type-child as-block" data-testid="as-type-fields" data-path={path}>
      {fields.map((f, i) => (
        <div key={i} className="as-block" data-testid="as-type-field" data-field={f.id}>
          <div className="as-row small">
            <code>{f.id}</code>
            <label className="as-input"><input type="checkbox" checked={f.required === true} onChange={(e) => put(i, { ...f, required: e.target.checked })} data-testid="as-type-required" aria-label={`${f.id} required`} />required</label>
            <label className="as-input"><input type="checkbox" checked={f.nullable === true} onChange={(e) => put(i, { ...f, nullable: e.target.checked })} data-testid="as-type-nullable" aria-label={`${f.id} nullable`} />nullable</label>
            <select value={f.visibility ?? "public"} onChange={(e) => put(i, { ...f, visibility: e.target.value })} data-testid="as-type-visibility" aria-label={`${f.id} visibility`}><option value="public">public</option><option value="reviewer">reviewer</option></select>
            <button type="button" className="btn small" onClick={() => onChange(fields.filter((_, n) => n !== i))} aria-label={`Remove field ${f.id}`}>✕</button>
          </div>
          <TypeNode t={f.type} onChange={(t) => put(i, { ...f, type: t })} path={`${path}.fields[${i}].type`} c={c} depth={depth + 1} />
          <FieldDiags list={c.diags} path={`${path}.fields[${i}]`} />
        </div>
      ))}
      <form className="as-row small" onSubmit={(e) => { e.preventDefault(); if (id.trim()) { onChange([...fields, { id: id.trim(), type: { ref: "Integer" }, required: false, nullable: false }]); setId(""); } }}>
        <input value={id} onChange={(e) => setId(e.target.value)} placeholder="field" size={10} aria-label="New field" data-testid="as-type-field-name" data-path={path} />
        <button className="btn small" disabled={!id.trim()} data-testid="as-type-field-add" data-path={path}>Add field</button>
      </form>
    </div>
  );
}

/** The fields of a record type (or the row of a collection / list) as one table of the same draft. */
function FieldTable({ t, onChange, c }: { t: T | undefined; onChange: (t: T) => void; c: EditorCtx }) {
  const inner = t?.kind === "collection" || t?.kind === "list" ? t.item : t;
  const wrap = (f: Field[]) => (inner === t ? onChange({ ...t, fields: f as never }) : onChange({ ...t, item: { ...inner, fields: f as never } }));
  if (inner?.kind !== "record") return <div className="small muted" data-testid="as-type-table">A {t?.kind ?? (t?.ref ? `reference to ${t.ref}` : "type")} has no field table: use the form.</div>;
  const fields = (inner.fields ?? []) as unknown as Field[];
  const put = (i: number, f: Field) => wrap(fields.map((x, n) => (n === i ? f : x)));
  return (
    <table className="as-table" data-testid="as-type-table"><thead><tr><th>field</th><th>type</th><th>required</th><th>nullable</th><th>visibility</th></tr></thead><tbody>
      {fields.map((f, i) => (
        <tr key={i} data-testid="as-type-row" data-field={f.id}>
          <td><code>{f.id}</code></td>
          <td>{f.type && "ref" in f.type ? <TypeSelect names={c.typeNames} value={f.type.ref} onChange={(v) => put(i, { ...f, type: { ref: v } })} test="as-type-row-type" label={`Type of ${f.id}`} /> : <span className="small">{f.type?.kind}</span>}</td>
          <td><input type="checkbox" checked={f.required === true} onChange={(e) => put(i, { ...f, required: e.target.checked })} data-testid="as-type-row-required" aria-label={`${f.id} required`} /></td>
          <td><input type="checkbox" checked={f.nullable === true} onChange={(e) => put(i, { ...f, nullable: e.target.checked })} data-testid="as-type-row-nullable" aria-label={`${f.id} nullable`} /></td>
          <td>{f.visibility ?? "public"}</td>
        </tr>
      ))}
    </tbody></table>
  );
}

const VIEWS = { form: "Form", table: "Table", raw: "Raw" } as const;
export function TypeEditor({ c }: { c: EditorCtx }) {
  const [tab, setTab] = useState<keyof typeof VIEWS>("form");
  const t = c.body.type as T | undefined;
  const [raw, setRaw] = useState(j(t ?? {}));
  const [rawErr, setRawErr] = useState<string | null>(null);
  const [check, setCheck] = useState<{ valid: boolean; diagnostics: Diag[] } | null>(null);
  const [text, setText] = useState("");
  const [textCheck, setTextCheck] = useState<{ valid: boolean; diagnostics: Diag[]; value: unknown } | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const req = useRef(0);
  useEffect(() => { if (tab !== "raw") { setRaw(j(t ?? {})); setRawErr(null); } }, [t, tab]);
  const setType = (n: T) => c.set({ ...c.body, type: n });
  const hasSample = Object.prototype.hasOwnProperty.call(c.body, "sample");
  useEffect(() => {
    if (!t || !hasSample) { setCheck(null); return; }
    const n = ++req.current;
    const h = window.setTimeout(() => {
      spost<{ valid: boolean; diagnostics: Diag[] }>(`${c.base}/projects/${cap(c.project)}/values/check`, { type: t, value: c.body.sample })
        .then((r) => { if (n === req.current) setCheck(r); }).catch(() => undefined);
    }, 250);
    return () => window.clearTimeout(h);
  }, [t, c.body.sample, hasSample, c.base, c.project]);
  const checkText = async () => {
    setMsg(null);
    try {
      setTextCheck(await spost(`${c.base}/projects/${cap(c.project)}/values/check`, { type: t, text }));
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const edCtx: EdCtx = { types: { ...c.types, ...(t ? { [c.view.name]: t } : {}) }, hidden: new Map(), viewer: "", onError: () => undefined };
  return (
    <div className="as-form" data-testid="as-type-form">
      <div className="agentsys-tabs" role="tablist" aria-label="Type views">
        {(Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((v) => <button key={v} role="tab" aria-selected={tab === v} className={tab === v ? "active" : ""} onClick={() => setTab(v)} data-testid={`as-type-view-${v}`}>{VIEWS[v]}</button>)}
      </div>
      {tab === "form" && <TypeNode t={t} onChange={setType} path="type" c={c} />}
      {tab === "table" && <FieldTable t={t} onChange={setType} c={c} />}
      {tab === "raw" && <div className="as-block">
        <textarea className="as-json" rows={12} value={raw} onChange={(e) => setRaw(e.target.value)} spellCheck={false} data-testid="as-type-raw" aria-label="Raw type definition" />
        <div className="as-row">
          <button type="button" className="btn small" onClick={() => { try { setType(JSON.parse(raw) as T); setRawErr(null); } catch (e) { setRawErr(String(e)); } }} data-testid="as-type-raw-apply">Apply to the draft</button>
          {rawErr && <span className="small error-text" role="alert">{rawErr}</span>}
        </div>
      </div>}
      {t && <details className="small"><summary>structure</summary><TypeTree t={t} types={edCtx.types} /></details>}
      <fieldset className="wf-fieldset" data-testid="as-type-sample" data-state={hasSample ? "set" : "absent"}>
        <legend>Sample value (stored with the draft, checked against the type)</legend>
        {!t ? <div className="small muted">Define the type first.</div> : <>
          {hasSample ? <ValueEditor t={t} value={c.body.sample} onChange={(v) => c.set({ ...c.body, sample: v })} path="sample" pp="" ctx={edCtx} name="sample" required />
            : <button type="button" className="btn small" onClick={() => c.set({ ...c.body, sample: t.kind === "record" || t.kind === "map" ? {} : t.kind === "list" || t.kind === "collection" ? [] : null })} data-testid="as-type-sample-add">Add a sample</button>}
          {hasSample && <button type="button" className="btn small" onClick={() => { const b = { ...c.body }; delete b.sample; c.set(b); }} data-testid="as-type-sample-remove">Remove the sample</button>}
          {check && <div className="small" data-testid="as-type-sample-check" data-valid={check.valid ? "true" : "false"}>{check.valid ? "the sample is valid" : `${check.diagnostics.length} problems`}<Diags list={check.diagnostics} test="as-type-sample-diags" /></div>}
          <div className="small muted">The stored sample: <code data-testid="as-type-sample-json">{hasSample ? JSON.stringify(c.body.sample) : "absent"}</code></div>
        </>}
      </fieldset>
      {t && <fieldset className="wf-fieldset" data-testid="as-type-paste">
        <legend>Check a pasted value (not stored)</legend>
        <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} data-testid="as-type-text" aria-label="Pasted value" />
        <button type="button" className="btn small" onClick={() => void checkText()} data-testid="as-type-text-check">Check</button>
        <Status msg={msg} test="as-type-text-msg" />
        {textCheck && <div className="small" data-testid="as-type-text-result" data-valid={textCheck.valid ? "true" : "false"}>{textCheck.valid ? `valid: ${JSON.stringify(textCheck.value)}` : "refused"}<Diags list={textCheck.diagnostics} test="as-type-text-diags" /></div>}
      </fieldset>}
    </div>
  );
}
