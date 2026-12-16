/* The editable inspector of a placed project Agent (the Designer's Agent node): its name, instructions, typed ports,
   outcomes, Model and Skill. Apply freezes the next revision of the Agent definition (backend/app/studio/quickagent.py;
   an Agent that binds its generated Skill gets that Skill regenerated from its ports) and the Designer re-pins this
   workflow's nodes of the edited revision to the new one: one undoable change of the draft. */
import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../../api";
import { type Item, requestId, sget, spost, storePath } from "../agentStudioApi";
import { cap, errText, type Msg, revisions, Status } from "./common";
import { type EditorCtx, Outcomes, PortList, useTypes } from "./StudioEditors";

type Body = Record<string, unknown>;
interface AgentView { definition: string; name: string; revision: string; number: number; body: Body; latest: { revision: string; number: number }; generatedSkill: boolean }
export interface Applied { definition: string; name: string; revision: string; number: number; handler: string }
const GENERATED = "generated";
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
const pick = (b: Body) => ({ instructions: b.instructions ?? "", interface: b.interface ?? {}, model: b.model ?? null, skill: b.skill ?? null });

export default function AgentInspector({ store, items, rev, ro, onApplied }: {
  store: string; items: Item[]; rev: string; ro: boolean; onApplied: (a: Applied, from: string) => Promise<void>;
}) {
  const base = storePath(store);
  const [view, setView] = useState<AgentView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [body, setBody] = useState<Body>({});
  const [skill, setSkill] = useState<string>(GENERATED);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const [diags, setDiags] = useState<{ path: string; message: string; code?: string }[]>([]);
  const { names } = useTypes(store, items);
  const reset = (v: AgentView) => { setName(v.name); setBody(clone(v.body)); setSkill(v.generatedSkill ? GENERATED : String(v.body.skill ?? "")); setDiags([]); };
  useEffect(() => {
    let live = true;
    setView(null); setErr(null);
    sget<{ definition: string }>(`${base}/revisions/${cap(rev)}`)
      .then((r) => sget<AgentView>(`${base}/agents/${cap(r.definition)}?revision=${cap(rev)}`))
      .then((v) => { if (live) { setView(v); reset(v); } })
      .catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [base, rev]);
  const ctx = useMemo(() => ({ body, set: setBody, diags, typeNames: names, items } as unknown as EditorCtx), [body, diags, names, items]);
  if (err) return <div className="small error-text" data-testid="as-d-agent-edit-error">{err}</div>;
  if (!view) return <div className="small muted">…</div>;
  const old = view.revision !== view.latest.revision;
  const was = { ...pick(view.body), skill: view.generatedSkill ? GENERATED : view.body.skill ?? null };
  const now = { ...pick(body), skill: skill || null };
  const dirty = name.trim() !== view.name || JSON.stringify(now) !== JSON.stringify(was);
  const off = ro || old || busy;
  const apply = async () => {
    setBusy(true); setMsg(null); setDiags([]);
    try {
      const a = await spost<Applied>(`${base}/agents/${cap(view.definition)}/apply`, {
        requestId: requestId("agent-apply"), baseRevision: view.revision, ...(name.trim() !== view.name ? { name: name.trim() } : {}),
        instructions: body.instructions ?? "", interface: body.interface ?? {}, model: body.model ?? null, skill: skill || null,
      });
      await onApplied(a, view.revision);
    } catch (e) {
      const ds = e instanceof ApiError && Array.isArray(e.details?.diagnostics) ? e.details.diagnostics as { path: string; message: string; code?: string }[] : [];
      setDiags(ds);
      setMsg({ text: `Not applied — ${errText(e)}`, error: true });
    } finally { setBusy(false); }
  };
  const models = revisions(items, "model"), skills = revisions(items, "skill");
  return (
    // a div, not a form: the port and outcome rows are forms of their own
    <div className="agentsys-form as-agent-edit" role="group" aria-label={`Configure ${view.name}`} data-testid="as-d-agent-edit" data-definition={view.definition} data-revision={view.revision} data-dirty={dirty ? "true" : "false"}>
      <h4>Configure {view.name} <span className="muted small">r{view.number} · Apply freezes r{view.latest.number + 1}</span></h4>
      {old && <div className="small muted" data-testid="as-d-agent-edit-old">This node pins r{view.number}; the Agent is at r{view.latest.number}. Pin the newest revision here to edit it.</div>}
      <fieldset className="wf-fieldset" disabled={off}>
        <label className="small as-block">Name
          <input value={name} onChange={(e) => setName(e.target.value)} data-testid="as-d-agent-name" aria-label="Agent name" />
        </label>
        <label className="small as-block">Instructions
          <textarea rows={3} value={typeof body.instructions === "string" ? body.instructions : ""} onChange={(e) => setBody({ ...body, instructions: e.target.value })} data-testid="as-d-agent-instructions" aria-label="Agent instructions" />
        </label>
        <div className="small muted">Inputs</div><PortList c={ctx} side="inputs" />
        <div className="small muted">Outputs</div><PortList c={ctx} side="outputs" />
        <div className="small muted">Outcomes</div><Outcomes c={ctx} />
        <label className="small as-input">Model
          <select value={typeof body.model === "string" ? body.model : ""} onChange={(e) => setBody({ ...body, model: e.target.value || null })} data-testid="as-d-agent-model" aria-label="Agent model">
            {!body.model && <option value="">the project's Local test model</option>}
            {typeof body.model === "string" && !models.some((m) => m.revision === body.model) && <option value={body.model}>{body.model}</option>}
            {models.map((m) => <option key={m.revision} value={m.revision}>{m.label}</option>)}
          </select>
        </label>
        <label className="small as-input">Skill
          <select value={skill} onChange={(e) => setSkill(e.target.value)} data-testid="as-d-agent-skill" aria-label="Agent skill">
            <option value={GENERATED}>Generated from the ports (updated on Apply)</option>
            {skill !== GENERATED && skill && !skills.some((s) => s.revision === skill) && <option value={skill}>{skill}</option>}
            {skills.map((s) => <option key={s.revision} value={s.revision}>{s.label}</option>)}
          </select>
        </label>
      </fieldset>
      {diags.length > 0 && <ul className="as-diags small" data-testid="as-d-agent-problems">{diags.map((d, i) => <li key={i} className="error-text" data-code={d.code ?? ""}><code>{d.path || "·"}</code> {d.message}</li>)}</ul>}
      <div className="as-row">
        <button type="button" className="btn small primary" disabled={!dirty || off || !name.trim()} onClick={() => void apply()} data-testid="as-d-agent-apply" title="Freeze the Agent's next revision and pin this workflow's nodes of it (Undo restores the old pin)">{busy ? "Applying…" : "Apply"}</button>
        <button type="button" className="btn small" disabled={!dirty || busy} onClick={() => reset(view)} data-testid="as-d-agent-reset">Reset</button>
        <Status msg={msg} test="as-d-agent-msg" />
      </div>
    </div>
  );
}
