/* The data inspector of an Agent Studio workflow (backend/app/studio/data.py), below the canvas's own data inspector:
   the frozen versions of a run input (edited with WAW's typed value editor and frozen as the next version, based on
   the one shown — no type or graph revision changes), author attachments an artifact field names (metadata only,
   never the bytes), a literal edited with the same editor and applied to the draft, the preview of the projection
   site that reads the data (nothing runs, nothing is stored), and the impact of the data's type on every component
   pinning it, with the adoption of its latest revision by this workflow (refused at the port that reads it when the
   change is incompatible). A document is a text field, never rendered. */
import { useCallback, useEffect, useMemo, useState } from "react";
import { type EdCtx, type Fixture, type NRegistry, type T, ValueEditor } from "../DataEditor";
import { type Editor, nodeAt, type WDef } from "../NativeCanvas";
import { asBody, type Diag, type Item, requestId, sget, spost, storePath } from "../agentStudioApi";
import { cap, diagsOf, errText, isMachineId, j, type Msg, Status, TechDetails } from "./common";

export interface ValueVersion { inputVersion: string; port: string; number: number; type: string; typeRevision: { revision: string; number: number } | null; value: unknown; digest: string; origin: string; baseVersion: string | null }

/** The project's frozen value versions, and the same as fixtures for the canvas (the newest version of a port first:
    the rows of a folded collection are listed from it). */
export function useStudioValues(store: string, project: string, workflow: string): { values: ValueVersion[]; fixtures: Fixture[]; reload: () => void } {
  const [values, setValues] = useState<ValueVersion[]>([]);
  const reload = useCallback(() => {
    sget<{ values: ValueVersion[] }>(`${storePath(store)}/projects/${cap(project)}/data/values`).then((r) => setValues(r.values)).catch(() => undefined);
  }, [store, project]);
  useEffect(() => { reload(); }, [reload]);
  const fixtures = useMemo(() => [...values].reverse().map((v): Fixture => ({ name: `${v.port} v${v.number}`, workflow, title: `${v.port} v${v.number}`, inputs: { [v.port]: v.value } })), [values, workflow]);
  return { values, fixtures, reload };
}

const last = <X,>(xs: X[]): X | undefined => xs[xs.length - 1];
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const resolve = (types: Record<string, T>, t: T | undefined): T => {
  let r: T = t ?? {};
  for (let i = 0; i < 10 && r.ref; i++) r = types[r.ref] ?? {};
  return r;
};
const recOf = (def: WDef, key: string): { id: string; scope: string; rec: { type: string; input?: string; literal?: unknown } } | null => {
  const i = key.lastIndexOf("/"), scope = i < 0 ? "" : key.slice(0, i), id = key.slice(i + 1);
  const holder = scope ? nodeAt(def, scope) : def;
  const rec = (holder?.data ?? {})[id];
  return rec ? { id, scope, rec } : null;
};
/** The nodes of the scope reading `id` ({path, port}); a node of a Loop names its path. */
function readers(def: WDef, scope: string, id: string): { path: string; port: string; ins: Record<string, string> }[] {
  const nodes = (scope ? nodeAt(def, scope)?.nodes : def.nodes) ?? {};
  return Object.entries(nodes).flatMap(([nid, n]) => Object.entries(n.in ?? {}).filter(([, d]) => d === id).map(([port]) => ({ path: scope ? `${scope}/${nid}` : nid, port, ins: (n.in ?? {}) as Record<string, string> })));
}

export interface StudioDataProps { store: string; project: string; ed: Editor; reg: NRegistry; dkey: string; items: Item[]; values: ValueVersion[]; reloadValues: () => void; onSelect: (node: string) => void; onCommitted: (revision: number, text: string) => Promise<void>; ro: boolean }

export default function StudioData(p: StudioDataProps) {
  const d = recOf(p.ed.def, p.dkey);
  if (!d) return null;
  const ctx: EdCtx = { types: p.reg.types, hidden: new Map(), viewer: "", onError: () => undefined };
  const projectType = p.items.find((i) => i.kind === "type" && i.name === d.rec.type && i.revisions.length);
  return (
    <div className="agentsys-form" data-testid="as-data" data-data={p.dkey} data-type={d.rec.type}>
      {typeof d.rec.input === "string" && <Values {...p} id={d.id} port={d.rec.input} type={d.rec.type} ctx={ctx} />}
      {d.rec.literal !== undefined && <Literal {...p} id={d.id} scope={d.scope} type={d.rec.type} literal={d.rec.literal} ctx={ctx} />}
      {projectType && <Impact {...p} type={d.rec.type} stamp={projectType.revisions.length} />}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------------- values
function Values({ store, project, ed, reg, values, reloadValues, id, port, type, ctx, ro, ...p }: StudioDataProps & { id: string; port: string; type: string; ctx: EdCtx }) {
  const base = storePath(store);
  const mine = values.filter((v) => v.port === port);
  const [ver, setVer] = useState<string | null>(null);
  const shown = mine.find((v) => v.inputVersion === ver) ?? mine[mine.length - 1] ?? null;
  const [work, setWork] = useState<unknown>(undefined);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setWork(shown ? structuredClone(shown.value) : undefined); }, [shown?.inputVersion]); // eslint-disable-line react-hooks/exhaustive-deps
  const edited = JSON.stringify(work) !== JSON.stringify(shown?.value);
  const freeze = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await spost<{ inputVersion: string }>(`${base}/inputs`, { project, port, type, value: work, ...(shown ? { baseVersion: shown.inputVersion } : {}), requestId: requestId("value") });
      setVer(r.inputVersion);
      reloadValues();
      setMsg({ text: `value version ${mine.length + 1} of ${port} frozen${shown ? ` (based on v${shown.number})` : ""}: no type or workflow revision changed` });
    } catch (e) { setMsg({ text: errText(e), error: true }); }
    finally { setBusy(false); }
  };
  const t = resolve(reg.types, { ref: type });
  const artifacts = t.kind === "record" ? (t.fields ?? []).filter((f) => resolve(reg.types, f.type).kind === "artifact").map((f) => f.id) : [];
  return (
    <fieldset className="wf-fieldset" data-testid="as-data-values" data-port={port} data-count={mine.length}>
      <legend>Values of the run input {port} ({type})</legend>
      {mine.length > 0 && <label className="small">version{" "}
        <select value={shown?.inputVersion ?? ""} onChange={(e) => setVer(e.target.value)} data-testid="as-data-version">
          {mine.map((v) => <option key={v.inputVersion} value={v.inputVersion}>v{v.number}{v.baseVersion ? ` (from v${mine.find((x) => x.inputVersion === v.baseVersion)?.number ?? "?"})` : ""}</option>)}
        </select></label>}
      {!mine.length && <div className="small muted">No version yet: enter a value and freeze it (a run launched from the dock freezes one too).</div>}
      <div className="as-data-value" data-testid="as-data-value" data-version={shown?.inputVersion ?? ""}>
        <ValueEditor t={{ ref: type }} value={work} onChange={setWork} path={`as.${id}`} pp="" ctx={ctx} name={id} required />
      </div>
      {artifacts.map((f) => <Artifact key={f} store={store} project={project} field={f} value={isObj(work) ? work[f] : undefined} />)}
      {artifacts.length > 0 && !ro && <Attach store={store} project={project} fields={artifacts} onAttached={(f, ref) => setWork({ ...(isObj(work) ? work : {}), [f]: { ref, version: 1 } })} />}
      <span className="as-row">
        <button className="btn small primary" disabled={busy || work === undefined || (!!shown && !edited)} onClick={() => void freeze()} data-testid="as-data-freeze"
          title="Freeze this value as the next version of the run input (the type and the workflow keep their revisions)">Freeze as v{mine.length + 1}</button>
        {edited && shown && <button className="btn small" onClick={() => setWork(structuredClone(shown.value))} data-testid="as-data-revert">Revert</button>}
      </span>
      <Status msg={msg} test="as-data-msg" />
      <Preview store={store} project={project} ed={ed} reg={reg} values={values} id={id} scope="" given={work} reloadValues={reloadValues} ctx={ctx} ro={ro} {...p} />
    </fieldset>
  );
}

/** The metadata of the attachment an artifact field names (never its bytes). */
function Artifact({ store, project, field, value }: { store: string; project: string; field: string; value: unknown }) {
  const ref = isObj(value) && typeof value.ref === "string" ? value.ref : null;
  const [meta, setMeta] = useState<{ ref: string; sha256: string; size: number; mediaType: string } | { error: string } | null>(null);
  useEffect(() => {
    if (!ref) { setMeta(null); return; }
    let live = true;
    sget<{ ref: string; sha256: string; size: number; mediaType: string }>(`${storePath(store)}/projects/${cap(project)}/data/attachments/${cap(ref)}`)
      .then((m) => live && setMeta(m)).catch((e) => live && setMeta({ error: errText(e) }));
    return () => { live = false; };
  }, [store, project, ref]);
  if (!ref) return null;
  return (
    <div className="small" data-testid="as-data-artifact" data-field={field} data-ref={ref} data-known={meta && "sha256" in meta ? "true" : "false"}>
      {field}: {isMachineId(ref) ? "a stored file" : <code>{ref}</code>}{meta && "sha256" in meta ? <> · {meta.mediaType} · {meta.size} bytes (the bytes are not shown)</> : meta ? <span className="error-text"> · {meta.error}</span> : " …"}
      <TechDetails rows={[["Artifact", ref], ["sha256", meta && "sha256" in meta ? meta.sha256 : ""]]} />
    </div>
  );
}

function Attach({ store, project, fields, onAttached }: { store: string; project: string; fields: string[]; onAttached: (field: string, ref: string) => void }) {
  const [open, setOpen] = useState(false);
  const [field, setField] = useState(fields[0]);
  const [media, setMedia] = useState("text/plain");
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  if (!open) return <button className="btn small" onClick={() => setOpen(true)} data-testid="as-data-attach-open">Attach an artifact…</button>;
  const go = async () => {
    try {
      const r = await spost<{ ref: string; created: boolean }>(`${storePath(store)}/projects/${cap(project)}/data/attachments`, { mediaType: media, text });
      onAttached(field, r.ref);
      setMsg({ text: `${r.ref} ${r.created ? "attached" : "already attached"}: ${field} names it (freeze the value to keep it)` });
      setText("");
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  return (
    <fieldset className="wf-fieldset" data-testid="as-data-attach">
      <legend>Attach an artifact</legend>
      <label className="small">field <select value={field} onChange={(e) => setField(e.target.value)} data-testid="as-data-attach-field">{fields.map((f) => <option key={f}>{f}</option>)}</select></label>
      <label className="small">media type <input value={media} onChange={(e) => setMedia(e.target.value)} size={14} data-testid="as-data-attach-media" /></label>
      <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} aria-label="Attachment text" data-testid="as-data-attach-text" />
      <button className="btn small" disabled={!media.trim()} onClick={() => void go()} data-testid="as-data-attach-go">Attach</button>
      <Status msg={msg} test="as-data-attach-msg" />
    </fieldset>
  );
}

// ---------------------------------------------------------------------------------------------------------- literal
function Literal({ ed, id, scope, type, literal, ctx, ro, ...p }: StudioDataProps & { id: string; scope: string; type: string; literal: unknown; ctx: EdCtx }) {
  const [work, setWork] = useState<unknown>(() => structuredClone(literal));
  useEffect(() => { setWork(structuredClone(literal)); }, [JSON.stringify(literal)]); // eslint-disable-line react-hooks/exhaustive-deps
  const edited = JSON.stringify(work) !== JSON.stringify(literal);
  const apply = () => {
    const c = structuredClone(ed.def);
    const holder = scope ? nodeAt(c, scope) : c;
    if (!holder?.data?.[id]) return;
    holder.data[id].literal = work;
    ed.run({ def: c, note: `The literal ${id} changed in the draft: freeze to make it a revision (the frozen revisions keep their own).` });
  };
  return (
    <fieldset className="wf-fieldset" data-testid="as-data-literal" data-data={id}>
      <legend>Literal {id} ({type})</legend>
      <ValueEditor t={{ ref: type }} value={work} onChange={setWork} path={`as.lit.${id}`} pp="" ctx={ctx} name={id} required />
      <span className="as-row">
        <button className="btn small primary" disabled={ro || !edited} onClick={apply} data-testid="as-data-literal-apply" title="Change the literal in the draft (the frozen revisions keep their own)">Apply to the draft</button>
        {edited && <button className="btn small" onClick={() => setWork(structuredClone(literal))} data-testid="as-data-literal-revert">Revert</button>}
      </span>
      <Preview {...p} ed={ed} id={id} scope={scope} literal={{ id, value: work }} ctx={ctx} ro={ro} />
    </fieldset>
  );
}

// ---------------------------------------------------------------------------------------------------------- preview
interface PreviewResult { node: string; ok: boolean; output: unknown; diagnostics: Diag[]; message?: string; note?: string }
/** Dispatch the projection site reading this data on the values shown (the draft's body with the literal as edited,
    the version chosen for every run input it reads): its output or its diagnostics. Nothing runs, nothing is stored. */
function Preview({ store, project, ed, values, id, scope, given, literal }: StudioDataProps & { id: string; scope: string; given?: unknown; literal?: { id: string; value: unknown }; ctx: EdCtx }) {
  const sites = readers(ed.def, scope, id);
  const [site, setSite] = useState("");
  const [pick, setPick] = useState<Record<string, string>>({});
  const [res, setRes] = useState<PreviewResult | { error: string } | null>(null);
  const at = sites.find((s) => s.path === site) ?? sites[0];
  if (!at) return null;
  const holder = (d: string) => recOf(ed.def, scope ? `${scope}/${d}` : d) ?? recOf(ed.def, d);
  const others = Object.entries(at.ins).filter(([, d]) => d !== id).map(([port, d]) => ({ port, d, input: holder(d)?.rec.input })).filter((x) => typeof x.input === "string") as { port: string; d: string; input: string }[];
  const go = async () => {
    setRes(null);
    try {
      const c = structuredClone(ed.def);
      if (literal) { const h = scope ? nodeAt(c, scope) : c; if (h?.data?.[literal.id]) h.data[literal.id].literal = literal.value; }
      const inputs: Record<string, string> = {};
      for (const o of others) { const v = pick[o.input] ?? last(values.filter((x) => x.port === o.input))?.inputVersion; if (v) inputs[o.input] = v; }
      setRes(await spost<PreviewResult>(`${storePath(store)}/projects/${cap(project)}/data/preview`, { body: asBody(c), node: at.path, inputs, ...(given !== undefined ? { values: { [id]: given } } : {}) }));
    } catch (e) { setRes({ error: errText(e) }); }
  };
  return (
    <fieldset className="wf-fieldset" data-testid="as-data-preview" data-node={at.path}>
      <legend>Preview the site that reads {id}</legend>
      {sites.length > 1 && <label className="small">site <select value={at.path} onChange={(e) => setSite(e.target.value)} data-testid="as-data-preview-site">{sites.map((s) => <option key={s.path} value={s.path}>{s.path}.{s.port}</option>)}</select></label>}
      {others.map((o) => {
        const vs = values.filter((x) => x.port === o.input);
        return (
          <label key={o.port} className="small">{o.port} ← {o.input}{" "}
            <select value={pick[o.input] ?? last(vs)?.inputVersion ?? ""} onChange={(e) => setPick({ ...pick, [o.input]: e.target.value })} data-testid="as-data-preview-input" data-port={o.input}>
              {!vs.length && <option value="">no version</option>}
              {vs.map((v) => <option key={v.inputVersion} value={v.inputVersion}>v{v.number}</option>)}
            </select></label>
        );
      })}
      <button className="btn small" onClick={() => void go()} data-testid="as-data-preview-go" title="Nothing runs and nothing is stored">Preview {at.path}</button>
      {res && "error" in res && <div className="small error-text" role="alert" data-testid="as-data-preview-error">{res.error}</div>}
      {res && !("error" in res) && <>
        <div className="small" data-testid="as-data-preview-state" data-ok={res.ok ? "true" : "false"}>{res.ok ? "the site's output (nothing ran, nothing was stored):" : `refused — ${res.message ?? ""}`}</div>
        {res.ok ? <pre className="as-pre" data-testid="as-data-preview-output">{j(res.output)}</pre>
          : <ul className="as-diags">{res.diagnostics.map((x, i) => <li key={i} className="error-text" data-testid="as-data-preview-diag" data-code={x.code}>{x.message}</li>)}</ul>}
      </>}
    </fieldset>
  );
}

// ---------------------------------------------------------------------------------------------------------- impact
interface Change { path: string; change: string; compatible: boolean; message: string }
interface Site { definition: string; name: string; kind: string; revision: string; number: number; pinned: { revision: string; number: number } | null; current: boolean; ports: { node: string; port: string; data: string }[]; inputs: string[]; changes: Change[]; compatible: boolean }
interface ImpactView { type: string; latest: { revision: string; number: number }; target: { revision: string; number: number }; sites: Site[] }

function Impact({ store, project, ed, type, stamp, onSelect, onCommitted, ro }: StudioDataProps & { type: string; stamp: number }) {
  const [v, setV] = useState<ImpactView | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [blocked, setBlocked] = useState<Diag[]>([]);
  const [busy, setBusy] = useState(false);
  const path = `${storePath(store)}/projects/${cap(project)}/data/types/${cap(type)}`;
  const load = useCallback(() => { sget<ImpactView>(`${path}/impact`).then(setV).catch((e) => setMsg({ text: errText(e), error: true })); }, [path]);
  useEffect(() => { load(); }, [load, stamp, ed.saved?.revision]);
  if (!v) return msg ? <Status msg={msg} test="as-data-impact-msg" /> : null;
  const adopt = async (s: Site) => {
    setBusy(true); setMsg(null); setBlocked([]);
    try {
      const r = await spost<{ number: number; from: { number: number }; to: { number: number } }>(`${path}/adopt`, { revision: s.revision, requestId: requestId("adopt") });
      await onCommitted(r.number, `Revision ${r.number}: ${type} r${r.to.number} adopted (was r${r.from.number}); every other caller keeps its pin.`);
      load();
    } catch (e) { setMsg({ text: errText(e), error: true }); setBlocked(diagsOf(e)); }
    finally { setBusy(false); }
  };
  return (
    <fieldset className="wf-fieldset" data-testid="as-data-impact" data-type={type} data-latest={v.latest.number}>
      <legend>Impact of {type} r{v.latest.number} on the components that pin {type}</legend>
      <table className="small as-table"><tbody>
        {v.sites.map((s) => (
          <tr key={s.definition} data-testid="as-data-site" data-name={s.name} data-kind={s.kind} data-pinned={s.pinned?.number ?? ""} data-current={s.current ? "true" : "false"} data-compatible={s.compatible ? "true" : "false"} data-mine={s.definition === ed.id ? "true" : "false"}>
            <td>{s.kind} <b>{s.name}</b> r{s.number}</td>
            <td>pins {type} r{s.pinned?.number ?? "?"}{s.current ? " (the latest)" : ""}</td>
            <td>{s.current ? "—" : s.changes.length ? <ul className="as-diags">{s.changes.map((c, i) => <li key={i} className={c.compatible ? "muted" : "error-text"} data-testid="as-data-change" data-change={c.change} data-path={c.path} data-compatible={c.compatible ? "true" : "false"}>{c.message}{c.compatible ? " · compatible" : " · incompatible"}</li>)}</ul> : "no change"}</td>
            <td>{s.ports.map((x) => `${x.node || "interface"}.${x.port}`).join(", ") || "—"}</td>
            <td>{s.definition === ed.id && s.kind === "workflow" && !s.current && <button className="btn small" disabled={ro || busy} onClick={() => void adopt(s)} data-testid="as-data-adopt"
              title={`A new revision of ${s.name} pinning ${type} r${v.latest.number}; every other caller keeps its pin`}>Adopt r{v.latest.number}</button>}</td>
          </tr>
        ))}
        {!v.sites.length && <tr><td className="muted">No frozen component pins {type} yet.</td></tr>}
      </tbody></table>
      <Status msg={msg} test="as-data-impact-msg" />
      {blocked.length > 0 && <ul className="as-diags" data-testid="as-data-blocked">{blocked.map((x, i) => (
        <li key={i} className="error-text" data-testid="as-data-blocked-at" data-path={x.path} data-node={x.node ?? ""} data-port={x.port ?? ""} data-code={x.code}>
          {x.node ? <button className="link-btn" onClick={() => onSelect(x.node!)} data-testid="as-data-blocked-go">{x.node}.{x.port}</button> : <code>{x.path}</code>} {x.message}
        </li>))}</ul>}
    </fieldset>
  );
}
