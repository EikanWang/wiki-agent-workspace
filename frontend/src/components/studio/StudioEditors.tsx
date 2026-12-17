/* The editor of one Agent Studio component other than a workflow (handoff Component_Editors.md §1): one form per kind,
   so an author never writes a body as JSON. Every change is checked by the store as it is made (the diagnostics
   show at their field); Save draft, Validate and Freeze are the same for every kind. Model: its adapter, the settings
   that adapter declares and an isolated prompt test (declared and observed capabilities side by side). Tool: its
   registered operation's contract, the editable subset (scope, typed ports when the operation has none, timeout,
   default arguments), an argument preview and an isolated test against a fixture read or the isolated sink. Policy:
   each requested rule beside its effective result and a permit / deny preview that calls no provider. Role and
   Agent: the public ports and outcomes and the Model, Skill, Tool, Policy and Role pins. Type: TypeEditor.tsx;
   Skill: SkillEditor.tsx (WAW's Skill package editor on the store's package drafts). */
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { T } from "../DataEditor";
import ModelChoice from "../ModelChoice";
import ModelPicker from "../ModelPicker";
import {
  type Capability, type DefView, type Diag, type Draft, type Item, requestId, sdel, sget, spost, sput, storePath,
} from "../agentStudioApi";
import {
  type Base, baseOf, cap, diagsOf, Diags, errText, FieldDiags, isMachineId, j, type Msg, Pairs, RawJson, revisions, RevSelect, Status, TechDetails, TypeSelect, ValueInput,
} from "./common";

interface Dependents { dependents?: { revision: string; definition: string; number: number; name: string; kind: string; site: string }[] }
import { AgentsMdChoice, AgentsMdForm } from "./AgentsMd";
import { SkillEditor } from "./SkillEditor";
import { TypeEditor } from "./TypeEditor";

type Body = Record<string, unknown>;
export interface EditorCtx {
  store: string; project: string; base: string; items: Item[]; types: Record<string, T>; typeNames: string[]; caps: Capability[];
  diags: Diag[]; body: Body; set: (b: Body) => void; view: DefView;
}
const obj = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** The catalog's types and the project's own (the latest frozen revision of each Type component). */
export function useTypes(store: string, items: Item[]): { types: Record<string, T>; names: string[] } {
  const [core, setCore] = useState<Record<string, T>>({});
  const [own, setOwn] = useState<Record<string, T>>({});
  const base = storePath(store);
  useEffect(() => { sget<{ types: Record<string, T> }>(`${base}/types`).then((r) => setCore(r.types)).catch(() => undefined); }, [base]);
  const latest = items.filter((i) => i.kind === "type" && i.revisions.length).map((i) => i.revisions[i.revisions.length - 1].revision).join(",");
  useEffect(() => {
    let live = true;
    const ids = latest ? latest.split(",") : [];
    Promise.all(ids.map((r) => sget<{ name: string; body: { type?: T } }>(`${base}/revisions/${cap(r)}`).catch(() => null))).then((rs) => {
      if (!live) return;
      const out: Record<string, T> = {};
      for (const r of rs) if (r?.body?.type) out[r.name] = r.body.type;
      setOwn(out);
    });
    return () => { live = false; };
  }, [base, latest]);
  return useMemo(() => {
    const types = { ...core, ...own };
    return { types, names: Object.keys(types).sort() };
  }, [core, own]);
}

// --------------------------------------------------------------------------- the shell
/** `revision` (optional): open that frozen revision (its number) instead of the latest, e.g. the exact Skill a placed
    Agent pins; `note` says why it was opened. */
export default function ComponentEditor({ store, project, item, items, onChanged, revision, note }: { store: string; project: string; item: Item; items: Item[]; onChanged: () => void; revision?: number; note?: React.ReactNode }) {
  const base = storePath(store);
  const [view, setView] = useState<DefView | null>(null);
  const [body, setBodyState] = useState<Body>({});
  const [edited, setEdited] = useState(0);
  const [diags, setDiags] = useState<Diag[]>([]);
  const [msg, setMsg] = useState<Msg>(null);
  const [deps, setDeps] = useState<unknown>(null);
  const [caps, setCaps] = useState<Capability[]>([]);
  const { types, names } = useTypes(store, items);
  const seq = useRef(0);
  const [pinned, setPinned] = useState(revision);
  const load = useCallback(async () => {
    try {
      const v = await sget<DefView>(`${base}/definitions/${cap(item.definition)}${pinned ? `?revision=${pinned}` : ""}`);
      setView(v);
      setBodyState(obj(v.draft?.body ?? v.body));
      setEdited(0);
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  }, [base, item.definition, pinned]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { sget<{ capabilities: Capability[] }>(`${base}/capabilities`).then((r) => setCaps(r.capabilities)).catch(() => undefined); }, [base]);
  const check = useCallback(async (b: Body) => {
    const n = ++seq.current;
    const r = await spost<{ valid: boolean; diagnostics: Diag[] }>(`${base}/projects/${cap(project)}/check`, { kind: item.kind, body: b, definition: item.definition });
    if (n === seq.current) setDiags(r.diagnostics);
    return r;
  }, [base, project, item.kind, item.definition]);
  // every change is checked as it is made (the last answer wins); nothing is stored until Save draft
  useEffect(() => {
    if (!view || item.kind === "skill") return;
    const t = window.setTimeout(() => { void check(body).catch(() => undefined); }, edited ? 300 : 0);
    return () => window.clearTimeout(t);
  }, [body, view?.definition, check]);
  if (!view) return <div className="muted">{msg?.text ?? "Loading…"}</div>;
  const draft = view.draft;
  const set = (b: Body) => { setBodyState(b); setEdited((x) => x + 1); };
  const act = async (f: () => Promise<string>) => {
    setMsg(null);
    try { setMsg({ text: await f() }); } catch (e) { setMsg({ text: errText(e), error: true }); const ds = diagsOf(e); if (ds.length) setDiags(ds); }
  };
  const save = async (): Promise<Draft> => {
    if (item.kind === "skill") {
      // a Skill's body is written by Adopt (the checked package snapshot): Freeze takes the Studio draft as it is
      const v = await sget<DefView>(`${base}/definitions/${cap(item.definition)}`);
      if (!v.draft) throw new Error("adopt a checked package snapshot first");
      return v.draft;
    }
    const d = draft ? await sput<Draft>(`${base}/drafts/${cap(draft.draft)}`, { generation: draft.generation, body })
      : await spost<Draft>(`${base}/drafts`, { project, definition: item.definition, body, baseRevision: view.revision ?? undefined, requestId: requestId("draft") });
    setView({ ...view, draft: d });
    setEdited(0);
    return d;
  };
  const validate = () => act(async () => {
    const r = await check(item.kind === "skill" ? obj(view.draft?.body ?? view.body) : body);
    return r.valid ? "valid" : `${r.diagnostics.length} diagnostics`;
  });
  const saveDraft = () => act(async () => { const d = await save(); setBodyState(obj(d.body)); onChanged(); return `draft saved (generation ${d.generation})`; });
  const freeze = () => act(async () => {
    const d = await save();
    const r = await spost<{ revision: string; number: number; created: boolean; diagnostics: Diag[] }>(`${base}/drafts/${cap(d.draft)}/freeze`, { generation: d.generation, requestId: requestId("freeze") });
    await sdel(`${base}/drafts/${cap(d.draft)}`);
    setDiags(r.diagnostics); if (pinned) setPinned(undefined); else await load(); onChanged();
    return r.created ? `revision ${r.number} frozen` : `identical to revision ${r.number}`;
  });
  const discard = () => act(async () => { if (draft) await sdel(`${base}/drafts/${cap(draft.draft)}`); await load(); onChanged(); return "draft discarded"; });
  const archive = () => act(async () => { await spost(`${base}/definitions/${cap(item.definition)}/archive`, { archived: !view.archived }); await load(); onChanged(); return view.archived ? "restored" : "archived"; });
  const dependents = () => act(async () => { if (!view.revision) return "no revision"; setDeps(await sget(`${base}/revisions/${cap(view.revision)}/dependents`)); return "dependents loaded"; });
  const ctx: EditorCtx = { store, project, base, items, types, typeNames: names, caps, diags, body, set, view };
  const unsaved = edited > 0;
  const otherDraft = !!pinned && item.kind === "skill" && !!draft && draft.baseRevision !== view.revision;
  return (
    <div className="as-editor" data-testid="as-editor" data-kind={item.kind} data-definition={item.definition} data-revision={view.revision ?? ""} data-draft={draft ? "true" : "false"} data-unsaved={unsaved ? "true" : "false"}>
      <div className="agentsys-head">
        <span className="agentsys-name" data-testid="as-title">{item.name}</span>
        <span className="small muted" data-testid="as-editor-state">{item.kind} · {view.number ? `revision ${view.number}` : "never frozen"}{draft ? ` · draft generation ${draft.generation}` : ""}{unsaved ? " · unsaved changes" : ""}{view.archived ? " · archived" : ""}</span>
        <Status msg={msg} />
      </div>
      {pinned && note && <div className="small" data-testid="as-editor-pinned" data-revision={view.revision ?? ""}>{note}
        {otherDraft && <span className="muted" data-testid="as-editor-pinned-draft"> Your open draft of this Skill starts from another revision, so the package below is this revision's own (Adopt is off; open the Skill from the definitions to edit the draft).</span>}</div>}
      <div className="as-row">
        <button className="btn small" onClick={() => void validate()} data-testid="as-validate">Validate</button>
        {item.kind !== "skill" && <button className="btn small" onClick={() => void saveDraft()} data-testid="as-save-draft">Save draft</button>}
        <button className="btn small primary" disabled={otherDraft} onClick={() => void freeze()} data-testid="as-freeze"
          title={otherDraft ? "The package shown is the pinned revision, not your draft: open the Skill from the definitions to freeze the draft" : undefined}>Freeze revision</button>
        {draft && <button className="btn small" onClick={() => void discard()} data-testid="as-discard">Discard draft</button>}
        <button className="btn small" disabled={!view.revision} onClick={() => void dependents()} data-testid="as-dependents">Dependents</button>
        <button className="btn small" onClick={() => void archive()} data-testid="as-archive">{view.archived ? "Restore" : "Archive"}</button>
      </div>
      <Diags list={diags} />
      {item.kind === "model" && <ModelForm c={ctx} />}
      {item.kind === "tool" && <ToolForm c={ctx} />}
      {item.kind === "policy" && <PolicyForm c={ctx} />}
      {item.kind === "role" && <RoleForm c={ctx} />}
      {item.kind === "source" && <SourceForm c={ctx} />}
      {item.kind === "agent" && <AgentForm c={ctx} />}
      {item.kind === "agentsmd" && <AgentsMdForm c={ctx} />}
      {item.kind === "type" && <TypeEditor c={ctx} />}
      {item.kind === "skill" && <SkillEditor store={store} project={project} item={item} view={view} pinned={!!pinned} onAdopted={async (text) => { await load(); onChanged(); setMsg({ text }); }} />}
      {deps != null && <div className="small" data-testid="as-dependents-list">{(deps as Dependents).dependents?.length
        ? <ul>{(deps as Dependents).dependents!.map((d, i) => <li key={i}>{d.name} · r{d.number} ({d.kind}) uses it at <code>{d.site}</code></li>)}</ul>
        : "Nothing you can see uses this revision."}
        <RawJson value={deps} test="as-dependents-out" /></div>}
      <div className="small muted">Revisions: {view.revisions.map((r) => `r${r.number}`).join(" · ") || "none"}</div>
      <TechDetails rows={view.revisions.flatMap((r): [string, string][] => [[`r${r.number} id`, r.revision], [`r${r.number} digest`, r.digest]])} test="as-revisions-tech" />
    </div>
  );
}

// --------------------------------------------------------------------------- Model
type ModelCaps = NonNullable<Capability["declared"]>;
type Spec = { model: string | null; modalities: { input: string[]; output: string[] }; structuredOutput: boolean; toolSupport: boolean; limits: { outputTokens: number | null; timeMs: number | null }; connection: string | null };
interface ModelTest {
  requested: { provider: string; settings: Record<string, unknown> } & Partial<Spec>;
  declared: (ModelCaps & { provider: string; label?: string; capabilities: string[]; settings: Record<string, string>; build: string }) | null;
  observed: { provider: string; implementation: string; capabilities: string[]; model: string | null; usageReported: boolean } | null;
  comparison: { capability: string; requested: unknown; declared: unknown; observed: unknown; state: "match" | "mismatch" | "not observed" }[];
  ran: boolean; error: { code: string; message: string } | null;
  usage: { metric: string; report: string; value: unknown; unit: string }[]; isolated: boolean; outcome?: string; values?: Record<string, unknown>; diagnostics: Diag[]; providerCalls: number; recorded?: boolean;
}
const shown = (v: unknown): string => (v == null ? "—" : Array.isArray(v) ? v.join(", ") || "none" : typeof v === "boolean" ? (v ? "yes" : "no") : String(v));
/** The pinned model fields a newly chosen adapter starts from: everything it declares (its default model, its
    modalities and options, its limits), and no connection. */
const fromAdapter = (d: ModelCaps | undefined): Body => (d ? {
  ...(d.models.length ? { model: d.models[0] } : {}), modalities: { input: [...d.modalities.input], output: [...d.modalities.output] },
  structuredOutput: d.structuredOutput, toolSupport: d.toolSupport, limits: { ...d.limits },
} : {});
function ModelForm({ c }: { c: EditorCtx }) {
  const providers = c.caps.filter((x) => x.kind === "provider");
  const provider = typeof c.body.provider === "string" ? c.body.provider : "";
  const entry = providers.find((x) => x.ref === provider);
  const pd = entry?.descriptor as { label?: string; description?: string; settings?: Record<string, string> } | undefined;
  const dc = entry?.declared;
  // the vocabulary and the host's connections are the same for every adapter: shown before one is chosen
  const options = entry?.options ?? providers.find((p) => p.options)?.options;
  const vocab = options?.modalities ?? [];
  const hostConnections = options?.connections ?? [];
  const hintId = useId();
  // until an adapter is chosen every pinned field is shown, disabled, with why
  const off = dc ? {} : { disabled: true, "aria-describedby": hintId };
  const modelId = typeof c.body.model === "string" ? c.body.model : "";
  const settings = obj(c.body.settings);
  const declared = pd?.settings ?? {};
  const extra = Object.keys(settings).filter((k) => !(k in declared));
  const modalities = obj(c.body.modalities);
  const limits = obj(c.body.limits);
  const connection = typeof c.body.connection === "string" ? c.body.connection : "";
  const [opt, setOpt] = useState({ name: "", value: "" });
  const [skill, setSkill] = useState<string | null>(null);
  const [inputs, setInputs] = useState<[string, unknown][]>([]);
  const [test, setTest] = useState<ModelTest | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const declaredOf = useMemo(() => new Map(providers.map((p) => [p.ref, p.declared])), [c.caps]);
  const setField = (k: string, v: unknown) => {
    const b = { ...c.body };
    if (v === undefined) delete b[k]; else b[k] = v;
    c.set(b);
  };
  const setSetting = (k: string, v: unknown) => {
    const s = { ...settings };
    if (v === undefined) delete s[k]; else s[k] = v;
    setField("settings", s);
  };
  const pick = (v: { provider?: string; model?: string } | null) => {
    const ref = v?.provider ?? "";
    if (ref !== provider) {
      // a new adapter: the pinned fields start from what it declares (the settings stay, each checked against it)
      const b: Body = { ...c.body, provider: ref };
      for (const k of ["model", "modalities", "structuredOutput", "toolSupport", "limits", "connection"]) delete b[k];
      c.set({ ...b, ...fromAdapter(declaredOf.get(ref)) });
    }
  };
  // a field the body omits resolves to what the adapter declares (shown so; a change pins it)
  const modsOf = (side: "input" | "output") => (Array.isArray(modalities[side]) ? strs(modalities[side]) : dc?.modalities[side] ?? []);
  const flag = (k: "structuredOutput" | "toolSupport") => (typeof c.body[k] === "boolean" ? c.body[k] === true : !!dc?.[k]);
  const toggle = (side: "input" | "output", m: string) => {
    const cur = modsOf(side);
    setField("modalities", { ...modalities, [side]: cur.includes(m) ? cur.filter((x) => x !== m) : [...cur, m] });
  };
  const setLimit = (k: "outputTokens" | "timeMs", raw: string) => {
    const l = { ...limits };
    if (raw.trim() === "") delete l[k]; else l[k] = /^\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw;
    setField("limits", l);
  };
  const run = async () => {
    setMsg(null);
    try { setTest(await spost<ModelTest>(`${c.base}/projects/${cap(c.project)}/models/test`, { model: c.body, skill, inputs: Object.fromEntries(inputs.filter(([k]) => k.trim())) })); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const not = (ok: boolean | undefined) => (ok ? null : <span className="muted"> (not declared)</span>);
  return (
    <div className="as-form" data-testid="as-model-form">
      <fieldset className="wf-fieldset">
        <legend>Adapter and model</legend>
        <div className="as-row small" data-testid="as-model-adapter-field">
          <label className="as-input">adapter{" "}
            <ModelChoice value={provider ? { provider } : null} onChange={pick}
              source={{ providers: providers.map((p) => ({ name: p.ref, label: `${String(p.descriptor.label ?? p.ref)} · ${p.ref}` })), placeholder: "select an installed adapter…", test: "as-model-provider", label: "Adapter" }} />
          </label>
          <FieldDiags list={c.diags} path="provider" />
        </div>
        <div className="as-row small" data-testid="as-model-identifier-field">
          <label className="as-input">model identifier{" "}
            <select value={modelId} onChange={(e) => setField("model", e.target.value || undefined)} data-testid="as-model-identifier-select" aria-label="Model identifier" {...(dc && !dc.models.length ? { disabled: true } : off)}>
              {(!dc || !modelId) && <option value="">{dc ? (dc.models.length ? `default (${dc.models[0]})` : "none declared by this adapter") : "—"}</option>}
              {(dc?.models ?? []).map((m) => <option key={m} value={m}>{m}</option>)}
              {modelId && !(dc?.models ?? []).includes(modelId) && <option value={modelId}>{modelId} (not declared)</option>}
            </select>
          </label>
          <FieldDiags list={c.diags} path="model" />
        </div>
        {!dc && <div className="small muted" id={hintId} data-testid="as-model-caps-hint">choose an adapter: its declared capabilities set what is allowed</div>}
        {pd && <div className="small muted" data-testid="as-model-id">adapter <code>{provider}</code> · model <code data-testid="as-model-identifier">{modelId || (dc?.models[0] ?? "—")}</code> · pack {entry?.pack} · {pd.description}</div>}
        {dc && <div className="small" data-testid="as-model-declared" data-capabilities={[...(dc.structuredOutput ? ["structured"] : []), ...vocab.filter((m) => dc.modalities.output.includes(m)), ...(dc.toolSupport ? ["tools"] : [])].join(",")}>
          declared: models {shown(dc.models)} · input {shown(dc.modalities.input)} · output {shown(dc.modalities.output)} · structured output {shown(dc.structuredOutput)} · tool support {shown(dc.toolSupport)} · output limit {shown(dc.limits.outputTokens)} tokens · time limit {shown(dc.limits.timeMs)} ms · connection {dc.connection}{dc.legacy ? " · (an older declaration: no model identifier or limits of its own)" : ""}
        </div>}
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-model-caps" data-enabled={dc ? "true" : "false"}>
        <legend>Capabilities (allowed by the adapter)</legend>
        {!dc && <div className="small muted" aria-hidden="true">choose an adapter: its declared capabilities set what is allowed</div>}
        {(["input", "output"] as const).map((side) => (
          <div key={side} className="as-row small" data-testid="as-model-modalities" data-side={side}>
            {side} modalities
            {[...vocab, ...modsOf(side).filter((m) => !vocab.includes(m))].map((m) => (
              <label key={m} className="as-input"><input type="checkbox" checked={modsOf(side).includes(m)} onChange={() => toggle(side, m)} data-testid="as-model-modality" data-modality={m} aria-label={`${side} ${m}`} {...off} />{m}{dc && not(dc.modalities[side].includes(m))}</label>
            ))}
            <FieldDiags list={c.diags} path={`modalities.${side}`} />
          </div>
        ))}
        <FieldDiags list={c.diags} path="modalities" />
        <div className="as-row small">
          <label className="as-input"><input type="checkbox" checked={flag("structuredOutput")} onChange={(e) => setField("structuredOutput", e.target.checked)} data-testid="as-model-structured" aria-label="Structured output" {...off} />structured output{dc && not(dc.structuredOutput)}</label>
          <FieldDiags list={c.diags} path="structuredOutput" />
        </div>
        <div className="as-row small">
          <label className="as-input"><input type="checkbox" checked={flag("toolSupport")} onChange={(e) => setField("toolSupport", e.target.checked)} data-testid="as-model-tools" aria-label="Tool support" {...off} />tool support{dc && not(dc.toolSupport)}</label>
          <FieldDiags list={c.diags} path="toolSupport" />
        </div>
        {([["outputTokens", "output limit", "tokens"], ["timeMs", "time limit", "ms"]] as const).map(([k, label, unit]) => (
          <div key={k} className="as-row small" data-testid="as-model-limit" data-name={k}>
            <label className="as-input">{label} <input value={limits[k] == null ? "" : String(limits[k])} onChange={(e) => setLimit(k, e.target.value)} inputMode="numeric" size={9} placeholder={shown(dc?.limits[k])} data-testid="as-model-limit-value" aria-label={`${label} (${unit})`} {...off} /> {unit}{dc && <span className="muted"> (at most {shown(dc.limits[k])})</span>}</label>
            <FieldDiags list={c.diags} path={`limits.${k}`} />
          </div>
        ))}
        <div className="as-row small">
          <label className="as-input">connection{" "}
            <select value={connection} onChange={(e) => setField("connection", e.target.value || undefined)} data-testid="as-model-connection" aria-label="Connection reference" {...off}>
              <option value="">{dc?.connection === "none" ? "none (this adapter needs none)" : "none"}</option>
              {hostConnections.map((x) => <option key={x} value={x}>{x}</option>)}
              {connection && !hostConnections.includes(connection) && <option value={connection}>{connection} (not authorized on this host)</option>}
            </select>
          </label>
          <span className="muted">{hostConnections.length ? `authorized here: ${hostConnections.join(", ")}` : "this host authorizes no connection reference"}</span>
          <FieldDiags list={c.diags} path="connection" />
        </div>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-model-settings">
        <legend>Settings (from the adapter)</legend>
        {!pd && <div className="small muted">Select an adapter: its settings appear here.</div>}
        {Object.entries(declared).map(([k, t]) => {
          const b: Base = baseOf(t, c.types);
          return (
            <div key={k} className="as-row" data-testid="as-model-setting" data-name={k} data-state={k in settings ? "set" : "absent"}>
              <label className="small as-input">{k} <span className="muted">{t}</span>
                <ValueInput base={b === "other" ? "string" : b} value={settings[k]} onChange={(v) => setSetting(k, v)} test="as-model-setting-value" port={k} label={`Setting ${k}`} />
              </label>
              {k in settings && <button type="button" className="btn small" onClick={() => setSetting(k, undefined)} data-testid="as-model-setting-clear" aria-label={`Clear ${k}`}>✕</button>}
              <FieldDiags list={c.diags} path={`settings.${k}`} />
            </div>
          );
        })}
        {extra.map((k) => (
          <div key={k} className="as-row" data-testid="as-model-setting" data-name={k} data-state="unsupported">
            <span className="small"><code>{k}</code> = <code>{JSON.stringify(settings[k])}</code></span>
            <button type="button" className="btn small" onClick={() => setSetting(k, undefined)} data-testid="as-model-setting-clear" aria-label={`Remove ${k}`}>Remove</button>
            <FieldDiags list={c.diags} path={`settings.${k}`} />
          </div>
        ))}
        {pd && <form className="as-row small" onSubmit={(e) => { e.preventDefault(); if (opt.name.trim()) { setSetting(opt.name.trim(), declared[opt.name.trim()] ? opt.value : (/^-?\d+$/.test(opt.value) ? Number(opt.value) : opt.value)); setOpt({ name: "", value: "" }); } }}>
          other option <input value={opt.name} onChange={(e) => setOpt({ ...opt, name: e.target.value })} placeholder="name" size={12} aria-label="Option name" data-testid="as-model-option-name" />
          <input value={opt.value} onChange={(e) => setOpt({ ...opt, value: e.target.value })} placeholder="value" size={8} aria-label="Option value" data-testid="as-model-option-value" />
          <button className="btn small" disabled={!opt.name.trim()} data-testid="as-model-option-add">Add option</button>
          <span className="muted">(an option the adapter does not declare is refused at its field)</span>
        </form>}
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-model-test">
        <legend>Isolated prompt test</legend>
        <div className="small muted">Calls the adapter once with this draft's fields and settings, a Skill revision and the values below, under the Model's limits. No run, dispatch or usage is recorded.</div>
        <label className="small">Skill <RevSelect items={c.items} kind="skill" value={skill} onChange={setSkill} test="as-model-test-skill" /></label>
        <Pairs rows={inputs} onChange={setInputs} test="as-model-test-input" />
        <button type="button" className="btn small primary" disabled={!provider} onClick={() => void run()} data-testid="as-model-test-go">Run test</button>
        <Status msg={msg} test="as-model-test-msg" />
        {test && (
          <div className="as-block" data-testid="as-model-test-out" data-ran={test.ran ? "true" : "false"} data-calls={test.providerCalls} data-recorded={test.recorded ? "true" : "false"}>
            <table className="as-table"><thead><tr><th></th><th>requested</th><th>declared</th><th>observed</th></tr></thead><tbody>
              <tr><td>adapter</td><td>{test.requested.provider}</td><td>{test.declared?.provider ?? "—"}</td><td data-testid="as-model-test-impl">{test.observed?.implementation ?? "—"}</td></tr>
              <tr data-testid="as-model-test-identity" data-state={test.comparison.find((r) => r.capability === "model")?.state ?? "not observed"}><td>model identity</td><td data-testid="as-model-test-identity-requested">{shown(test.requested.model)}</td><td>{shown(test.declared?.models)}</td><td data-testid="as-model-test-identity-observed">{shown(test.observed?.model)}</td></tr>
              <tr data-testid="as-model-test-declared-row"><td>declared capabilities</td><td>—</td><td data-testid="as-model-test-declared" colSpan={2}>{(test.declared?.capabilities ?? []).join(", ") || "—"}</td></tr>
              <tr data-testid="as-model-test-observed-row"><td>observed capabilities</td><td>—</td><td>—</td><td data-testid="as-model-test-observed">{test.observed ? test.observed.capabilities.join(", ") || "none" : "—"}</td></tr>
              <tr><td>settings</td><td><code>{JSON.stringify(test.requested.settings)}</code></td><td><code>{JSON.stringify(test.declared?.settings ?? {})}</code></td><td>—</td></tr>
              <tr><td>usage</td><td>—</td><td>—</td><td>{test.usage.map((u) => `${u.metric}: ${u.value ?? u.report}`).join(", ") || "none"}</td></tr>
            </tbody></table>
            <table className="as-table" data-testid="as-model-test-caps"><thead><tr><th>capability</th><th>requested</th><th>declared</th><th>observed</th><th>check</th></tr></thead><tbody>
              {test.comparison.map((r) => (
                <tr key={r.capability} data-testid="as-model-test-cap" data-capability={r.capability} data-state={r.state}>
                  <td>{r.capability}</td><td>{shown(r.requested)}</td><td data-testid="as-model-test-cap-declared">{shown(r.declared)}</td><td data-testid="as-model-test-cap-observed">{shown(r.observed)}</td>
                  <td className={r.state === "mismatch" ? "error-text" : r.state === "match" ? undefined : "muted"}>{r.state}</td>
                </tr>
              ))}
            </tbody></table>
            <div className="small" data-testid="as-model-test-result">{test.ran ? (test.error ? `failed: ${test.error.code} — ${test.error.message}` : `outcome ${test.outcome} · ${JSON.stringify(test.values)}`) : "not run"} · provider calls {test.providerCalls} · {test.recorded === false || !test.ran ? "nothing recorded" : "recorded"}</div>
            <Diags list={test.diagnostics} test="as-model-test-diags" />
          </div>
        )}
      </fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- Tool
interface ToolContract { capability: string; label?: string; description?: string; effect: string; sink?: string; resources: string[]; grants: string[]; scopes: string[]; retry: string; inputs: Record<string, string>; result: string | null; typesFrom: string; timeoutMs: number | null; action: string }
interface ToolPreview { contract: ToolContract; args: Record<string, unknown>; diagnostics: Diag[]; valid: boolean; policy: { allow: string[] | null }; decision: string; code: string | null; reason: string | null; providerCalls: number; executed: boolean }
interface ToolRun { run: string; status: string; reason: string | null; code: string | null; result: unknown; record: unknown; resultDiagnostics: Diag[]; sink: { effect: string; tool: string; key: string; body: unknown }[]; providerCalls: number }
function ToolForm({ c }: { c: EditorCtx }) {
  const tools = c.caps.filter((x) => x.kind === "tool");
  const capability = typeof c.body.capability === "string" ? c.body.capability : "";
  const scope = typeof c.body.scope === "string" ? c.body.scope : "read";
  const ports = Object.entries(obj(c.body.inputs)) as [string, string][];
  const args = obj(c.body.args);
  const [policy, setPolicy] = useState<string | null>(null);
  const [pv, setPv] = useState<ToolPreview | null>(null);
  const [res, setRes] = useState<ToolRun | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [port, setPort] = useState({ name: "", type: "" });
  const req = useRef(0);
  const tool = useMemo(() => {
    const b: Body = { capability, scope };
    for (const k of ["inputs", "result", "timeoutMs", "args", "sources"]) if (c.body[k] !== undefined) b[k] = c.body[k];
    return b;
  }, [c.body, capability, scope]);
  useEffect(() => {
    if (!capability) { setPv(null); return; }
    const n = ++req.current;
    const t = window.setTimeout(() => {
      spost<ToolPreview>(`${c.base}/projects/${cap(c.project)}/tools/preview`, { tool, policy, args })
        .then((r) => { if (n === req.current) { setPv(r); setMsg(null); } })
        .catch((e) => { if (n === req.current) { setPv(null); setMsg({ text: errText(e), error: true }); } });
    }, 250);
    return () => window.clearTimeout(t);
  }, [tool, policy, c.base, c.project]);
  const contract = pv?.contract;
  const readsSources = tools.find((t) => t.ref === capability)?.descriptor.sources === true;
  const fixed = contract?.typesFrom === "operation";
  const inputs: Record<string, string> = contract?.inputs ?? Object.fromEntries(ports);
  const setArg = (k: string, v: unknown) => { const a = { ...args }; if (v === undefined) delete a[k]; else a[k] = v; c.set({ ...c.body, args: a }); };
  const setPorts = (next: [string, string][]) => c.set({ ...c.body, inputs: Object.fromEntries(next) });
  const execute = async () => {
    setMsg(null); setRes(null);
    try { setRes(await spost<ToolRun>(`${c.base}/projects/${cap(c.project)}/tools/execute`, { tool, policy, args, requestId: requestId("tooltest") })); }
    catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  return (
    <div className="as-form" data-testid="as-tool-form">
      <fieldset className="wf-fieldset">
        <legend>Registered operation</legend>
        <select value={capability} onChange={(e) => c.set({ ...c.body, capability: e.target.value })} data-testid="as-tool-capability" aria-label="Tool operation">
          <option value="">select an installed operation…</option>
          {capability && !tools.some((t) => t.ref === capability) && <option value={capability}>{capability} (not installed)</option>}
          {tools.map((t) => <option key={t.ref} value={t.ref}>{String(t.descriptor.label ?? t.ref)} · {t.ref}</option>)}
        </select>
        <FieldDiags list={c.diags} path="capability" />
        {contract && (
          <table className="as-table" data-testid="as-tool-contract" data-effect={contract.effect} data-types-from={contract.typesFrom}><tbody>
            <tr><td>operation</td><td>{contract.label} <code>{contract.action}</code> <span className="muted">{contract.description}</span></td></tr>
            <tr><td>effect</td><td data-testid="as-tool-effect">{contract.effect}{contract.sink ? ` (${contract.sink} sink)` : ""}</td></tr>
            <tr><td>resources</td><td>{contract.resources.join(", ") || "none"}</td></tr>
            <tr><td>grants</td><td data-testid="as-tool-grants">{contract.grants.join(", ")}</td></tr>
            <tr><td>retry class</td><td data-testid="as-tool-retry">{contract.retry}</td></tr>
            <tr><td>types</td><td>{contract.typesFrom === "operation" ? "pinned by the operation" : "pinned by this Tool"}: {Object.entries(contract.inputs).map(([k, t]) => `${k}: ${t}`).join(", ") || "no inputs"} → {contract.result ?? "no result type"}</td></tr>
          </tbody></table>
        )}
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-tool-subset">
        <legend>What this Tool sets</legend>
        <label className="small">scope{" "}
          <select value={scope} onChange={(e) => c.set({ ...c.body, scope: e.target.value })} data-testid="as-tool-scope" aria-label="Scope">
            {(contract?.scopes ?? ["read", "write"]).concat(contract && !contract.scopes.includes(scope) ? [scope] : []).map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <FieldDiags list={c.diags} path="scope" />
        {!fixed && <div className="as-block" data-testid="as-tool-ports">
          <div className="small muted">Typed input ports</div>
          {ports.map(([k, t], i) => (
            <div key={i} className="as-row small" data-testid="as-tool-port" data-name={k}>
              <code>{k}</code>
              <TypeSelect names={c.typeNames} value={t} onChange={(v) => setPorts(ports.map((p, n) => (n === i ? [k, v] : p)))} test="as-tool-port-type" label={`Type of ${k}`} />
              <button type="button" className="btn small" onClick={() => { setPorts(ports.filter((_, n) => n !== i)); setArg(k, undefined); }} aria-label={`Remove port ${k}`}>✕</button>
              <FieldDiags list={c.diags} path={`inputs.${k}`} />
            </div>
          ))}
          <form className="as-row small" onSubmit={(e) => { e.preventDefault(); if (port.name.trim() && port.type) { setPorts([...ports, [port.name.trim(), port.type]]); setPort({ name: "", type: "" }); } }}>
            <input value={port.name} onChange={(e) => setPort({ ...port, name: e.target.value })} placeholder="port" size={10} aria-label="New port name" data-testid="as-tool-port-name" />
            <TypeSelect names={c.typeNames} value={port.type} onChange={(v) => setPort({ ...port, type: v })} test="as-tool-port-new-type" label="New port type" />
            <button className="btn small" disabled={!port.name.trim() || !port.type} data-testid="as-tool-port-add">Add port</button>
          </form>
          <label className="small">result type <TypeSelect names={c.typeNames} value={c.body.result} allowNone onChange={(v) => { const b = { ...c.body }; if (v) b.result = v; else delete b.result; c.set(b); }} test="as-tool-result" label="Result type" /></label>
          <FieldDiags list={c.diags} path="result" />
        </div>}
        <label className="small">timeout (ms){" "}
          <input type="number" min={1} value={typeof c.body.timeoutMs === "number" ? c.body.timeoutMs : ""} placeholder="none"
            onChange={(e) => { const b = { ...c.body }; if (e.target.value === "") delete b.timeoutMs; else b.timeoutMs = Number(e.target.value); c.set(b); }} size={8} data-testid="as-tool-timeout" aria-label="Timeout in milliseconds" />
        </label>
        <FieldDiags list={c.diags} path="timeoutMs" />
        {(readsSources || strs(c.body.sources).length > 0) && <div className="as-block" data-testid="as-tool-sources">
          <div className="small muted">Sources (pinned-scope Sources this Tool also sees; project-scope Sources are always seen)</div>
          <SourcePins c={c} />
        </div>}
        <div className="as-block" data-testid="as-tool-args">
          <div className="small muted">Default arguments</div>
          {Object.keys(inputs).length ? Object.entries(inputs).map(([k, t]) => {
            const b: Base = baseOf(t, c.types);
            return (
              <div key={k} className="as-row small">
                <label className="as-input">{k} <span className="muted">{t}</span>
                  <ValueInput base={b === "other" ? "string" : b} value={args[k]} onChange={(v) => setArg(k, v)} test="as-tool-arg" port={k} label={`Argument ${k}`} />
                </label>
                <FieldDiags list={[...c.diags, ...(pv?.diagnostics ?? [])]} path={`args.${k}`} />
              </div>
            );
          }) : <Pairs rows={Object.entries(args)} onChange={(rows) => c.set({ ...c.body, args: Object.fromEntries(rows.filter(([k]) => k.trim())) })} test="as-tool-arg-pairs" />}
        </div>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-tool-test">
        <legend>Preview and isolated test</legend>
        <label className="small">under policy <RevSelect items={c.items} kind="policy" value={policy} onChange={setPolicy} test="as-tool-policy" none="none (host ceiling)" /></label>
        {pv && <div className="as-block" data-testid="as-tool-preview" data-decision={pv.decision} data-valid={pv.valid ? "true" : "false"} data-calls={pv.providerCalls}>
          <div className="small">arguments <code data-testid="as-tool-preview-args">{JSON.stringify(pv.args)}</code></div>
          <div className="small" data-testid="as-tool-decision" data-decision={pv.decision}>{pv.decision === "permit" ? "permitted" : `denied (${pv.code}): ${pv.reason}`}{pv.decision === "permit" && pv.reason ? ` — ${pv.reason}` : ""} · executed: no · provider calls {pv.providerCalls}</div>
          <Diags list={pv.diagnostics} test="as-tool-preview-diags" />
        </div>}
        <button type="button" className="btn small primary" disabled={!pv} onClick={() => void execute()} data-testid="as-tool-execute">{contract?.effect === "write" ? "Test: write to the isolated sink" : "Test: read"}</button>
        <Status msg={msg} test="as-tool-msg" />
        {res && <div className="as-block" data-testid="as-tool-run" data-status={res.status} data-sink={res.sink.length}>
          <div className="small" data-testid="as-tool-run-status">{res.status}{res.reason ? `: ${res.reason}` : ""}{res.code ? ` (${res.code})` : ""} · test run</div>
          <TechDetails rows={[["Test run id", res.run]]} />
          {res.result !== null && <pre className="as-pre" data-testid="as-tool-run-result">{j(res.result)}</pre>}
          <div className="small" data-testid="as-tool-run-sink">isolated sink: {res.sink.length ? res.sink.map((s) => <code key={s.effect} data-testid="as-tool-sink-row">{s.key} {JSON.stringify(s.body)}</code>) : "no write"}</div>
          <Diags list={res.resultDiagnostics} test="as-tool-result-diags" />
        </div>}
      </fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- Policy
// The vocabulary (host grants, effects, Roles, Tools with their operation, inputs and record result fields, limits)
// comes from the server (`GET …/policies/vocabulary`); the form holds no grant or operation names of its own.
interface PolicyTool { tool: string; label: string; name: string; operation: string; effect: string | null; scope: string; inputs: Record<string, string>; result: string | null; fields: string[] | null }
interface PolicyVocab {
  grants: { grant: string; granted: boolean; never: boolean }[]; effects: { effect: string; granted: boolean }[];
  roles: { revision: string; label: string }[]; tools: PolicyTool[]; operations: { operation: string; effects: string[] }[];
  limits: { name: string; scope: string; min: number; max: number; default: number; unit: string }[]; selector: { prefix: string };
}
interface RuleEffect { role: string | null; tool: string | null; operations: string[] | null; effect: string | null; resources: Record<string, unknown[]> | null; fields: string[] | null; limits: { maxCalls: number }; required: boolean }
interface PolicyRuleRow { rule: string; kind?: string; index?: number; requested: unknown; effective: unknown; denied?: boolean; reason: string | null; inherits?: string[] }
interface PolicyPreview { rules: PolicyRuleRow[]; effective: string[] | null; requests: { index: number; capability?: string; scope?: string; decision: string; code: string | null; reason: string | null; rule?: number }[]; providerCalls: number; dispatches: number; viewer: { actor: string; capabilities: string[] } }
interface PolicyRequest { tool: string; role?: string; args?: Record<string, unknown> }
type Rule = Record<string, unknown>;
const without = (r: Rule, k: string, v: unknown): Rule => { const n = { ...r }; if (v === undefined) delete n[k]; else n[k] = v; return n; };
const listText = (v: unknown[] | undefined) => (v ?? []).map(String).join(", ");
const parseList = (s: string): string[] => s.split(",").map((x) => x.trim()).filter(Boolean);

function effectText(e: RuleEffect): string {
  const ops = e.operations === null ? "every operation" : e.operations.length ? e.operations.join(", ") : "no operation";
  const res = e.resources ? Object.entries(e.resources).map(([k, v]) => `${k} ∈ {${listText(v)}}`).join(", ") : "every resource";
  const fields = e.fields === null ? "every field" : e.fields.length ? e.fields.join(", ") : "no field";
  return `${e.role ?? "any role"} may call ${ops} on ${e.tool ?? "every pinned Tool"} (${res}) with effect ≤ ${e.effect ?? "nothing"}, projecting ${fields}, at most ${e.limits.maxCalls} call${e.limits.maxCalls === 1 ? "" : "s"}${e.required ? " · required" : ""}`;
}

function PolicyRule({ rule, i, vocab, diags, row, onChange, onRemove }: { rule: Rule; i: number; vocab: PolicyVocab; diags: Diag[]; row?: PolicyRuleRow; onChange: (r: Rule) => void; onRemove: () => void }) {
  const p = `rules[${i}]`;
  const tool = vocab.tools.find((t) => t.tool === rule.tool);
  const ops = Array.isArray(rule.operations) ? strs(rule.operations) : null;
  const opChoices = tool ? [tool.operation] : vocab.operations.map((o) => o.operation);
  const res = obj(rule.resources) as Record<string, unknown[]>;
  const fields = Array.isArray(rule.fields) ? strs(rule.fields) : null;
  const lim = obj(rule.limits);
  const maxCalls = vocab.limits.find((l) => l.name === "maxCalls");
  const setRes = (port: string, v: unknown[] | undefined) => {
    const next = without(res, port, v);
    onChange(without(rule, "resources", Object.keys(next).length ? next : undefined));
  };
  const eff = row?.effective as RuleEffect | undefined;
  return (
    <div className="as-policy-rule" data-testid="as-policy-rule-card" data-index={i} data-denied={row?.denied ? "true" : "false"}>
      <div className="as-block small" data-testid="as-policy-rule-form">
        <div className="as-row"><b>Rule {i + 1}</b><button type="button" className="btn small" onClick={onRemove} data-testid="as-policy-rule-remove" aria-label={`Remove rule ${i + 1}`}>Remove</button></div>
        <label>role <select value={typeof rule.role === "string" ? rule.role : ""} onChange={(e) => onChange(without(rule, "role", e.target.value || undefined))} data-testid="as-policy-rule-role" aria-label={`Role of rule ${i + 1}`}>
          <option value="">any role (inherit)</option>
          {vocab.roles.map((r) => <option key={r.revision} value={r.revision}>{r.label}</option>)}
        </select></label>
        <FieldDiags list={diags} path={`${p}.role`} />
        <label>Tool <select value={typeof rule.tool === "string" ? rule.tool : ""} onChange={(e) => onChange(without(rule, "tool", e.target.value || undefined))} data-testid="as-policy-rule-tool" aria-label={`Tool of rule ${i + 1}`}>
          <option value="">every pinned Tool (inherit)</option>
          {vocab.tools.map((t) => <option key={t.tool} value={t.tool}>{t.label} — {t.operation} ({t.scope})</option>)}
        </select></label>
        <FieldDiags list={diags} path={`${p}.tool`} />
        <div className="as-row">operations
          <label className="as-input"><input type="checkbox" checked={ops === null} onChange={() => onChange(without(rule, "operations", ops === null ? [] : undefined))} data-testid="as-policy-rule-ops-all" />every operation (inherit)</label>
          {ops !== null && opChoices.map((o) => <label key={o} className="as-input"><input type="checkbox" checked={ops.includes(o)} data-testid="as-policy-rule-op" data-op={o}
            onChange={() => onChange({ ...rule, operations: ops.includes(o) ? ops.filter((x) => x !== o) : [...ops, o] })} />{o}</label>)}
          {ops !== null && !ops.length && <span className="muted">none allowed</span>}
        </div>
        <FieldDiags list={diags} path={`${p}.operations`} />
        <div className="as-block" data-testid="as-policy-rule-resources">resources
          {tool ? Object.keys(tool.inputs).map((port) => (
            <div key={port} className="as-row">
              <label className="as-input"><input type="checkbox" checked={port in res} onChange={() => setRes(port, port in res ? undefined : [])} data-testid="as-policy-rule-res-on" data-port={port} />select {port}</label>
              {port in res && <input value={listText(res[port])} onChange={(e) => setRes(port, parseList(e.target.value))} placeholder={`value, prefix${vocab.selector.prefix}`} size={18} data-testid="as-policy-rule-res" data-port={port} aria-label={`Allowed ${port} values of rule ${i + 1}`} />}
              {port in res && !(res[port] ?? []).length && <span className="muted">none selected: permits nothing</span>}
            </div>
          )) : <span className="muted">every resource (select a Tool to restrict its inputs)</span>}
          {tool && !Object.keys(tool.inputs).length && <span className="muted">{tool.name} declares no inputs</span>}
        </div>
        <FieldDiags list={diags} path={`${p}.resources`} />
        <div className="as-row" data-testid="as-policy-rule-fields">projection
          {tool?.fields ? <>
            <label className="as-input"><input type="checkbox" checked={fields === null} onChange={() => onChange(without(rule, "fields", fields === null ? [] : undefined))} data-testid="as-policy-rule-fields-all" />every field (inherit)</label>
            {fields !== null && tool.fields.map((f) => <label key={f} className="as-input"><input type="checkbox" checked={fields.includes(f)} data-testid="as-policy-rule-field" data-field={f}
              onChange={() => onChange({ ...rule, fields: fields.includes(f) ? fields.filter((x) => x !== f) : [...fields, f] })} />{f}</label>)}
          </> : <span className="muted">{tool ? `the result of ${tool.name} has no record type: every field` : "every field (select a Tool with a record result to project it)"}</span>}
        </div>
        <FieldDiags list={diags} path={`${p}.fields`} />
        <label>effect ceiling <select value={typeof rule.effect === "string" ? rule.effect : ""} onChange={(e) => onChange(without(rule, "effect", e.target.value || undefined))} data-testid="as-policy-rule-effect" aria-label={`Effect ceiling of rule ${i + 1}`}>
          <option value="">the host ceiling (inherit)</option>
          {vocab.effects.map((x) => <option key={x.effect} value={x.effect}>≤ {x.effect}{x.granted ? "" : " (not granted on this host now)"}</option>)}
        </select></label>
        <FieldDiags list={diags} path={`${p}.effect`} />
        {maxCalls && <label>at most <input type="number" min={maxCalls.min} max={maxCalls.max} value={typeof lim.maxCalls === "number" ? lim.maxCalls : ""} placeholder={`${maxCalls.default} (host)`} size={8} data-testid="as-policy-rule-maxcalls" aria-label={`Call limit of rule ${i + 1}`}
          onChange={(e) => { const l = without(lim, "maxCalls", e.target.value === "" ? undefined : Number(e.target.value)); onChange(without(rule, "limits", Object.keys(l).length ? l : undefined)); }} /> {maxCalls.unit}</label>}
        <FieldDiags list={diags} path={`${p}.limits`} />
        <label className="as-input"><input type="checkbox" checked={rule.required === true} onChange={() => onChange(without(rule, "required", rule.required === true ? undefined : true))} data-testid="as-policy-rule-required" />required (an Agent bound to this Policy must be able to call it)</label>
        <FieldDiags list={diags} path={`${p}.required`} />
      </div>
      <div className="as-block small as-policy-result" data-testid="as-policy-rule" data-rule={`rule ${i + 1}`} data-denied={row?.denied ? "true" : "false"}>
        <div className="muted">Effective on this host</div>
        {row ? <>
          <div data-testid="as-policy-effective">{eff ? effectText(eff) : "none"}</div>
          <div data-testid="as-policy-rule-reason" className={row.denied ? "error-text" : "muted"}>{row.reason ? `${row.denied ? "denied" : "narrowed"}: ${row.reason}` : "no denial"}</div>
          {!!row.inherits?.length && <div className="muted" data-testid="as-policy-rule-inherits">inherits {row.inherits.join("; ")}</div>}
        </> : <span className="muted">…</span>}
      </div>
    </div>
  );
}

function RequestBuilder({ vocab, onAdd }: { vocab: PolicyVocab; onAdd: (r: PolicyRequest) => void }) {
  const [tool, setTool] = useState("");
  const [role, setRole] = useState("");
  const [args, setArgs] = useState<Record<string, string>>({});
  const t = vocab.tools.find((x) => x.tool === tool);
  return (
    <form className="as-row" data-testid="as-policy-req" onSubmit={(e) => { e.preventDefault(); if (t) { onAdd({ tool, ...(role ? { role } : {}), args: Object.fromEntries(Object.entries(args).filter(([k]) => k in t.inputs)) }); setArgs({}); } }}>
      <select value={tool} onChange={(e) => setTool(e.target.value)} data-testid="as-policy-req-tool" aria-label="Requested Tool">
        <option value="">Tool…</option>
        {vocab.tools.map((x) => <option key={x.tool} value={x.tool}>{x.label}</option>)}
      </select>
      <select value={role} onChange={(e) => setRole(e.target.value)} data-testid="as-policy-req-role" aria-label="Requesting role">
        <option value="">no role</option>
        {vocab.roles.map((r) => <option key={r.revision} value={r.revision}>as {r.label}</option>)}
      </select>
      {t && Object.keys(t.inputs).map((k) => <input key={k} value={args[k] ?? ""} onChange={(e) => setArgs({ ...args, [k]: e.target.value })} placeholder={k} size={10} data-testid="as-policy-req-arg" data-port={k} aria-label={`Request argument ${k}`} />)}
      <button className="btn small" disabled={!t} data-testid="as-policy-req-add">Preview this request</button>
    </form>
  );
}

function PolicyForm({ c }: { c: EditorCtx }) {
  const allow = strs(c.body.allow);
  const rules = Array.isArray(c.body.rules) ? (c.body.rules as unknown[]).map(obj) : null;
  const [vocab, setVocab] = useState<PolicyVocab | null>(null);
  const [reqs, setReqs] = useState<PolicyRequest[]>([]);
  const [pv, setPv] = useState<PolicyPreview | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const req = useRef(0);
  const known = c.items.filter((i) => i.kind === "tool" || i.kind === "role").map((i) => `${i.definition}:${i.revisions.length}:${i.archived}`).join(",");
  useEffect(() => {
    sget<PolicyVocab>(`${c.base}/projects/${cap(c.project)}/policies/vocabulary`).then(setVocab).catch((e) => setMsg({ text: errText(e), error: true }));
  }, [c.base, c.project, known]);
  useEffect(() => {
    const n = ++req.current;
    const t = window.setTimeout(() => {
      spost<PolicyPreview>(`${c.base}/projects/${cap(c.project)}/policies/preview`, { policy: c.body, requests: reqs })
        .then((r) => { if (n === req.current) { setPv(r); setMsg(null); } }).catch((e) => n === req.current && setMsg({ text: errText(e), error: true }));
    }, 200);
    return () => window.clearTimeout(t);
  }, [c.body, reqs, c.base, c.project]);
  const toggle = (g: string) => c.set({ ...c.body, allow: allow.includes(g) ? allow.filter((x) => x !== g) : [...allow, g] });
  const setRules = (next: Rule[] | null) => c.set(without(c.body, "rules", next ?? undefined));
  const budget = vocab?.limits.find((l) => l.name === "budget");
  const plain = (pv?.rules ?? []).filter((r) => r.kind !== "rule");
  const named = (v: string) => (isMachineId(v) ? "a revision not in this project" : v);
  const label = (r: PolicyRequest) => `${vocab?.tools.find((t) => t.tool === r.tool)?.label ?? named(r.tool)}${r.role ? ` as ${vocab?.roles.find((x) => x.revision === r.role)?.label ?? named(r.role)}` : ""}${r.args && Object.keys(r.args).length ? ` ${JSON.stringify(r.args)}` : ""}`;
  const asked = (rev: string) => reqs.some((r) => r.tool === rev && !r.role && !r.args);
  return (
    <div className="as-form" data-testid="as-policy-form">
      <Status msg={msg} test="as-policy-msg" />
      <fieldset className="wf-fieldset" data-testid="as-policy-allow">
        <legend>Requested host grants</legend>
        <div className="small muted">The host's grant registry. A Policy only narrows it: no allow list inherits the host ceiling, an empty list permits nothing.</div>
        <label className="small as-input"><input type="checkbox" checked={c.body.allow === undefined} onChange={() => c.set(without(c.body, "allow", c.body.allow === undefined ? [] : undefined))} data-testid="as-policy-allow-inherit" />inherit the host ceiling (no allow list)</label>
        {c.body.allow !== undefined && vocab?.grants.map((g) => (
          <label key={g.grant} className="small as-input"><input type="checkbox" checked={allow.includes(g.grant)} onChange={() => toggle(g.grant)} data-testid="as-policy-grant" data-grant={g.grant} />{g.grant}{g.never ? <span className="muted"> (never on this host)</span> : !g.granted ? <span className="muted"> (revoked on this host now)</span> : null}</label>
        ))}
        <FieldDiags list={c.diags} path="allow" />
        <label className="small">budget ({budget?.unit ?? "activations"}){" "}
          <input type="number" min={budget?.min ?? 1} max={budget?.max} value={typeof c.body.budget === "number" ? c.body.budget : ""} placeholder={budget ? `launch (${budget.default})` : "launch"} size={8} data-testid="as-policy-budget" aria-label="Budget"
            onChange={(e) => c.set({ ...c.body, budget: e.target.value === "" ? null : Number(e.target.value) })} />
        </label>
        <FieldDiags list={c.diags} path="budget" />
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-policy-rules" data-rules={rules === null ? "inherit" : String(rules.length)}>
        <legend>Tool rules</legend>
        {rules === null
          ? <div className="small muted" data-testid="as-policy-rules-none">No rules: every pinned Tool is limited only by the grants above and the host ceiling.</div>
          : !rules.length && <div className="small error-text" data-testid="as-policy-rules-empty">An empty rule list permits no tool call.</div>}
        {vocab && rules?.map((r, i) => <PolicyRule key={i} rule={r} i={i} vocab={vocab} diags={c.diags} row={pv?.rules.find((x) => x.kind === "rule" && x.index === i)}
          onChange={(n) => setRules(rules.map((x, k) => (k === i ? n : x)))} onRemove={() => setRules(rules.filter((_, k) => k !== i))} />)}
        <FieldDiags list={c.diags.filter((d) => d.path === "rules")} path="rules" />
        <div className="as-row">
          <button type="button" className="btn small" onClick={() => setRules([...(rules ?? []), {}])} data-testid="as-policy-rule-add">Add rule</button>
          {rules !== null && <button type="button" className="btn small" onClick={() => setRules(null)} data-testid="as-policy-rules-clear">No rules (inherit)</button>}
        </div>
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-policy-preview">
        <legend>Effective authority</legend>
        {pv && <>
          <table className="as-table"><thead><tr><th>rule</th><th>requested</th><th>effective</th><th>denial reason</th></tr></thead><tbody>
            {plain.map((r) => <tr key={r.rule} data-testid="as-policy-rule" data-rule={r.rule} data-denied={r.denied ? "true" : "false"}><td>{r.rule}</td><td>{r.requested == null ? "—" : Array.isArray(r.requested) ? r.requested.join(", ") || "[]" : String(r.requested)}</td><td data-testid="as-policy-effective">{r.effective == null ? "none" : Array.isArray(r.effective) ? r.effective.join(", ") : String(r.effective)}</td><td>{r.reason ?? ""}</td></tr>)}
          </tbody></table>
          <div className="as-block small">
            <div className="muted">Permit / deny preview (no provider call): ask for a Tool revision, or build a request with a role and arguments</div>
            {vocab?.tools.map((t) => <label key={t.tool} className="as-input"><input type="checkbox" checked={asked(t.tool)} onChange={() => setReqs(asked(t.tool) ? reqs.filter((r) => !(r.tool === t.tool && !r.role && !r.args)) : [...reqs, { tool: t.tool }])} data-testid="as-policy-ask" data-label={t.label} />{t.label}</label>)}
            {vocab && !vocab.tools.length && <span className="muted">No Tool revision in this project yet.</span>}
            {vocab && <RequestBuilder vocab={vocab} onAdd={(r) => setReqs([...reqs, r])} />}
            {pv.requests.map((r) => <div key={r.index} className="as-row" data-testid="as-policy-request" data-decision={r.decision}>{reqs[r.index] ? label(reqs[r.index]) : r.capability} ({r.scope}): <b>{r.decision}</b>{r.reason ? ` — ${r.reason}` : ""}
              <button type="button" className="btn small" onClick={() => setReqs(reqs.filter((_, k) => k !== r.index))} aria-label={`Remove request ${r.index + 1}`} data-testid="as-policy-request-remove">✕</button></div>)}
            <div className="muted" data-testid="as-policy-calls" data-calls={pv.providerCalls} data-dispatches={pv.dispatches}>provider calls {pv.providerCalls} · dispatches {pv.dispatches} · viewed as {pv.viewer.actor} ({pv.viewer.capabilities.join(", ")})</div>
          </div>
        </>}
      </fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- Role
function ToolPins({ c, field = "tools" }: { c: EditorCtx; field?: string }) {
  const pinned = strs(c.body[field]);
  const tools = revisions(c.items, "tool");
  return (
    <div className="as-block" data-testid="as-tools">
      {tools.map((t) => <label key={t.revision} className="small as-input"><input type="checkbox" checked={pinned.includes(t.revision)} data-testid="as-tool-pin" data-label={t.label}
        onChange={() => c.set({ ...c.body, [field]: pinned.includes(t.revision) ? pinned.filter((x) => x !== t.revision) : [...pinned, t.revision] })} />{t.label}</label>)}
      {pinned.filter((r) => !tools.some((t) => t.revision === r)).map((r) => <span key={r} className="small error-text">{isMachineId(r) ? "A pinned Tool revision" : r} is not in this project <TechDetails rows={[["Revision", r]]} /></span>)}
      {!tools.length && <span className="small muted">No Tool revision in this project yet.</span>}
      <FieldDiags list={c.diags} path={field} />
    </div>
  );
}
function RoleForm({ c }: { c: EditorCtx }) {
  return (
    <div className="as-form" data-testid="as-role-form">
      <label className="small">title <input value={typeof c.body.title === "string" ? c.body.title : ""} onChange={(e) => c.set({ ...c.body, title: e.target.value })} data-testid="as-role-title" aria-label="Role title" /></label>
      <fieldset className="wf-fieldset"><legend>Tools of this role</legend><ToolPins c={c} /></fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- Source
const SOURCE_SCOPES: [string, string][] = [["project", "project: every source tool of the project sees it"], ["pinned", "pinned: only the Tools and Agents that pin it"]];
function GlobList({ c, field }: { c: EditorCtx; field: "include" | "exclude" }) {
  const list = strs(c.body[field]);
  const [text, setText] = useState(list.join("\n"));
  useEffect(() => { // changed from outside (another revision, a reload): show it
    if (text.split("\n").map((x) => x.trim()).filter(Boolean).join("\n") !== list.join("\n")) setText(list.join("\n"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list.join("\n")]);
  return (
    <label className="small as-block">{field} (one glob per line: <code>*</code> and <code>?</code> within a folder, <code>**</code> across folders)
      <textarea rows={3} value={text} data-testid={`as-source-${field}`} aria-label={`Source ${field} patterns`}
        onChange={(e) => { setText(e.target.value); c.set({ ...c.body, [field]: e.target.value.split("\n").map((x) => x.trim()).filter(Boolean) }); }} />
      <FieldDiags list={c.diags} path={field} />
    </label>
  );
}
function SourceForm({ c }: { c: EditorCtx }) {
  const str = (k: string) => (typeof c.body[k] === "string" ? (c.body[k] as string) : "");
  const scope = str("scope") || "project";
  return (
    <div className="as-form" data-testid="as-source-form">
      <fieldset className="wf-fieldset">
        <legend>Folder</legend>
        <label className="small as-block">location (<code>/path</code> or <code>~/path</code> on this server, <code>machine:/path</code> on a machine of the Machines view)
          <input value={str("location")} onChange={(e) => c.set({ ...c.body, location: e.target.value })} placeholder="/srv/docs or machine:/srv/docs" data-testid="as-source-location" aria-label="Source location" />
        </label>
        <FieldDiags list={c.diags} path="location" />
        <div className="small muted">The folder is read when a tool runs: keep its content stable while the runs that read it matter.</div>
        <GlobList c={c} field="include" />
        <GlobList c={c} field="exclude" />
      </fieldset>
      <fieldset className="wf-fieldset">
        <legend>Who sees it</legend>
        <select value={scope} onChange={(e) => c.set({ ...c.body, scope: e.target.value })} data-testid="as-source-scope" aria-label="Source scope">
          {SOURCE_SCOPES.concat(SOURCE_SCOPES.some(([k]) => k === scope) ? [] : [[scope, scope]]).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
        <FieldDiags list={c.diags} path="scope" />
        <label className="small as-block">description
          <textarea rows={2} value={str("description")} onChange={(e) => c.set({ ...c.body, description: e.target.value })} data-testid="as-source-description" aria-label="Source description" />
        </label>
        <FieldDiags list={c.diags} path="description" />
      </fieldset>
    </div>
  );
}
function SourcePins({ c }: { c: EditorCtx }) {
  const pinned = strs(c.body.sources);
  const all = revisions(c.items, "source");
  const set = (next: string[]) => { const b = { ...c.body }; if (next.length) b.sources = next; else delete b.sources; c.set(b); };
  return (
    <div className="as-block" data-testid="as-sources">
      {all.map((s) => <label key={s.revision} className="small as-input"><input type="checkbox" checked={pinned.includes(s.revision)} data-testid="as-source-pin" data-label={s.label}
        onChange={() => set(pinned.includes(s.revision) ? pinned.filter((x) => x !== s.revision) : [...pinned, s.revision])} />{s.label}</label>)}
      {pinned.filter((r) => !all.some((s) => s.revision === r)).map((r) => <span key={r} className="small error-text">{isMachineId(r) ? "A pinned revision" : r} is not in this project <TechDetails rows={[["Revision", r]]} /></span>)}
      {!all.length && <span className="small muted">No Source revision in this project yet.</span>}
      <FieldDiags list={c.diags} path="sources" />
    </div>
  );
}

// --------------------------------------------------------------------------- Agent
export function PortList({ c, side }: { c: EditorCtx; side: "inputs" | "outputs" }) {
  const iface = obj(c.body.interface);
  const ports = Object.entries(obj(iface[side])).map(([k, t]) => [k, typeof t === "string" ? t : String(obj(t).type ?? "")] as [string, string]);
  const [nw, setNw] = useState({ name: "", type: "" });
  const write = (next: [string, string][]) => {
    const i = { ...iface, [side]: Object.fromEntries(next) };
    if (side === "outputs") {
      // an outcome lists only outputs that exist
      const names = new Set(next.map(([k]) => k));
      i.outcomes = Object.fromEntries(Object.entries(obj(iface.outcomes)).map(([o, ps]) => [o, strs(ps).filter((p) => names.has(p))]));
    }
    c.set({ ...c.body, interface: i });
  };
  return (
    <div className="as-block" data-testid={`as-agent-${side}`}>
      {ports.map(([k, t], n) => (
        <div key={n} className="as-row small" data-testid="as-agent-port" data-side={side} data-name={k}>
          <code>{k}</code>
          <TypeSelect names={c.typeNames} value={t} onChange={(v) => write(ports.map((p, m) => (m === n ? [k, v] : p)))} test="as-agent-port-type" label={`Type of ${k}`} />
          <button type="button" className="btn small" onClick={() => write(ports.filter((_, m) => m !== n))} aria-label={`Remove ${side} ${k}`}>✕</button>
          <FieldDiags list={c.diags} path={`interface.${side}.${k}`} />
        </div>
      ))}
      <form className="as-row small" onSubmit={(e) => { e.preventDefault(); if (nw.name.trim() && nw.type) { write([...ports, [nw.name.trim(), nw.type]]); setNw({ name: "", type: "" }); } }}>
        <input value={nw.name} onChange={(e) => setNw({ ...nw, name: e.target.value })} placeholder="port" size={10} aria-label={`New ${side} port`} data-testid={`as-agent-${side}-name`} />
        <TypeSelect names={c.typeNames} value={nw.type} onChange={(v) => setNw({ ...nw, type: v })} test={`as-agent-${side}-type`} label={`New ${side} port type`} />
        <button className="btn small" disabled={!nw.name.trim() || !nw.type} data-testid={`as-agent-${side}-add`}>Add {side === "inputs" ? "input" : "output"}</button>
      </form>
      <FieldDiags list={c.diags} path={`interface.${side}`} />
    </div>
  );
}
export function Outcomes({ c }: { c: EditorCtx }) {
  const iface = obj(c.body.interface);
  const outs = Object.keys(obj(iface.outputs));
  const ocs = Object.entries(obj(iface.outcomes)).map(([o, ps]) => [o, strs(ps)] as [string, string[]]);
  const [name, setName] = useState("");
  const write = (next: [string, string[]][]) => c.set({ ...c.body, interface: { ...iface, outcomes: Object.fromEntries(next) } });
  return (
    <div className="as-block" data-testid="as-agent-outcomes">
      {ocs.map(([o, ps], n) => (
        <div key={n} className="as-row small" data-testid="as-agent-outcome" data-name={o}>
          <code>{o}</code> returns
          {outs.map((p) => <label key={p} className="as-input"><input type="checkbox" checked={ps.includes(p)} data-testid="as-agent-outcome-port" data-port={p}
            onChange={() => write(ocs.map((x, m) => (m === n ? [o, ps.includes(p) ? ps.filter((y) => y !== p) : outs.filter((y) => y === p || ps.includes(y))] : x)))} />{p}</label>)}
          <button type="button" className="btn small" onClick={() => write(ocs.filter((_, m) => m !== n))} aria-label={`Remove outcome ${o}`}>✕</button>
          <FieldDiags list={c.diags} path={`interface.outcomes.${o}`} />
        </div>
      ))}
      <form className="as-row small" onSubmit={(e) => { e.preventDefault(); if (name.trim()) { write([...ocs, [name.trim(), [...outs]]]); setName(""); } }}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="outcome" size={10} aria-label="New outcome" data-testid="as-agent-outcome-name" />
        <button className="btn small" disabled={!name.trim()} data-testid="as-agent-outcome-add">Add outcome</button>
      </form>
      <FieldDiags list={c.diags} path="interface.outcomes" />
    </div>
  );
}
function AgentForm({ c }: { c: EditorCtx }) {
  const pin = (k: string) => (v: string | null) => { const b = { ...c.body }; if (v == null && (k === "role")) delete b[k]; else b[k] = v; c.set(b); };
  const handler = c.view.revision ? `agent.${c.view.revision}` : null;
  return (
    <div className="as-form" data-testid="as-agent-form">
      <fieldset className="wf-fieldset"><legend>Public interface</legend>
        <div className="small muted">Inputs</div><PortList c={c} side="inputs" />
        <div className="small muted">Outputs</div><PortList c={c} side="outputs" />
        <div className="small muted">Outcomes</div><Outcomes c={c} />
      </fieldset>
      <fieldset className="wf-fieldset" data-testid="as-agent-bindings"><legend>Bindings (exact revisions)</legend>
        <div className="small">{handler ? `Placed on workflows as ${c.view.name} · r${c.view.number ?? "?"}` : <span className="muted">Placeable on workflows once frozen</span>}</div>
        {handler && <TechDetails rows={[["Handler", <span key="h" data-testid="as-agent-handler">{handler}</span>]]} />}
        <ModelPicker compact source={{
          models: { provider: "studio", models: revisions(c.items, "model").map((r) => ({ id: r.revision, label: r.label })), variants: [], can_select_model: true, default_model: null, default_variant: null, note: null },
          model: typeof c.body.model === "string" ? c.body.model : "", save: (m) => pin("model")(m || null), test: "as-agent-model", label: "as-agent-model", defaultLabel: "none",
          missing: `${isMachineId(c.body.model) ? "a model revision" : String(c.body.model)} (not in this project)` }} />
        <FieldDiags list={c.diags} path="model" />
        <label className="small as-input">Skill <RevSelect items={c.items} kind="skill" value={c.body.skill} onChange={pin("skill")} test="as-agent-skill" /></label><FieldDiags list={c.diags} path="skill" />
        <label className="small as-input">Role <RevSelect items={c.items} kind="role" value={c.body.role} onChange={pin("role")} test="as-agent-role" /></label><FieldDiags list={c.diags} path="role" />
        <label className="small as-input">Policy <RevSelect items={c.items} kind="policy" value={c.body.policy} onChange={pin("policy")} test="as-agent-policy" /></label><FieldDiags list={c.diags} path="policy" />
        <div className="small muted">Tools</div><ToolPins c={c} />
        <div className="small muted">Sources (pinned-scope Sources its source tools also see)</div><SourcePins c={c} />
      </fieldset>
      <AgentsMdChoice base={c.base} project={c.project} items={c.items} value={c.body.agentsMd} model={c.body.model} diags={c.diags}
        revision={c.view.revision && JSON.stringify(c.body) === JSON.stringify(c.view.body ?? {}) ? c.view.revision : null}
        onChange={(v) => { const b = { ...c.body }; if (v) b.agentsMd = v; else delete b.agentsMd; c.set(b); }} />
      <label className="small as-block">instructions
        <textarea rows={4} value={typeof c.body.instructions === "string" ? c.body.instructions : ""} onChange={(e) => c.set({ ...c.body, instructions: e.target.value })} data-testid="as-agent-instructions" />
      </label>
    </div>
  );
}
