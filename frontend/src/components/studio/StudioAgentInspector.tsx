/* The editable inspector of a placed project Agent (the Designer's Agent node): its name, instructions, typed ports,
   outcomes, Model and Skill. Apply freezes the next revision of the Agent definition (backend/app/studio/quickagent.py;
   an Agent that binds its generated Skill gets that Skill regenerated from its ports; content an existing revision has
   is that revision) and the Designer re-pins this workflow's nodes of the edited revision to it: one undoable change of
   the draft. */
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api";
import { type Item, requestId, sget, spost, storePath } from "../agentStudioApi";
import { cap, errText, type Msg, revisions, Status } from "./common";
import { AgentsMdChoice } from "./AgentsMd";
import { type EditorCtx, Outcomes, PortList, useTypes } from "./StudioEditors";
import { useModelList } from "../NativeCanvas";
import { useLive } from "./useLive";

type Body = Record<string, unknown>;
type LiveChoice = { provider: string; model: string };
interface AgentView {
  definition: string; project: string; name: string; revision: string; number: number; body: Body; latest: { revision: string; number: number }; generatedSkill: boolean;
  liveModel: LiveChoice | null; draft: string | null;
}
const LIVE = "__live";
export interface Applied { definition: string; name: string; revision: string; number: number; handler: string; created?: boolean }
const GENERATED = "generated";
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
// edits not applied yet, per store and Agent revision: selecting another node (or another tab) keeps them for the return
interface Kept { name: string; body: Body; skill: string; live: LiveChoice | null }
const pending = new Map<string, Kept>();
/** Forget kept edits (tests and a store reset). */
export const forgetAgentEdits = () => pending.clear();
// the choice as the author sees it (the inherited pins are recomputed when the next revision is frozen)
const choiceOf = (v: unknown) => {
  if (!v || typeof v !== "object") return null;
  const { inherited: _, ...rest } = v as Record<string, unknown>;
  return rest;
};
const pick = (b: Body) => ({ instructions: b.instructions ?? "", interface: b.interface ?? {}, model: b.model ?? null, skill: b.skill ?? null, agentsMd: choiceOf(b.agentsMd), workspace: b.workspace === "write" ? "write" : "read" });
// a live Model's model setting may end in #level, its reasoning level (hostcli.split_model in the backend)
const liveModelText = (model?: string) => {
  const [id, level] = (model ?? "").split("#");
  return `${id || "its default model"}${level ? ` · reasoning level ${level}` : ""}`;
};

export default function AgentInspector({ store, items, rev, ro, onApplied, onLeave }: {
  store: string; items: Item[]; rev: string; ro: boolean;
  /** re-pin this workflow's nodes of `from` to the frozen revision; resolves to what the author should check */
  onApplied: (a: Applied, from: string, names?: { from: string; to: string }) => Promise<string[]>;
  /** the inspector closes with edits not applied (they are kept) */
  onLeave?: (name: string) => void;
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
  // frozen, but the workflow not re-pinned yet (the palette could not be read): Retry finishes it
  const [unpinned, setUnpinned] = useState<{ a: Applied; from: string; names?: { from: string; to: string } } | null>(null);
  const [restored, setRestored] = useState(false);
  // a live Model chosen here (Apply makes it, or reuses the same one): the explicit opt-in into live calls
  const [live, setLive] = useState<LiveChoice | null>(null);
  const lo = useLive(base);
  const list = useModelList(live?.provider || null);
  const key = `${store}|${rev}`;
  const { names } = useTypes(store, items);
  const reset = (v: AgentView) => { pending.delete(key); setRestored(false); setName(v.name); setBody(clone(v.body)); setSkill(v.generatedSkill ? GENERATED : String(v.body.skill ?? "")); setLive(null); setDiags([]); };
  useEffect(() => {
    let live = true;
    setView(null); setErr(null);
    sget<{ definition: string }>(`${base}/revisions/${cap(rev)}`)
      .then((r) => sget<AgentView>(`${base}/agents/${cap(r.definition)}?revision=${cap(rev)}`))
      .then((v) => {
        if (!live) return;
        setView(v);
        const k = pending.get(key);
        if (k) { setName(k.name); setBody(clone(k.body)); setSkill(k.skill); setLive(k.live); setDiags([]); setRestored(true); } else reset(v);
      })
      .catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [base, rev]); // eslint-disable-line react-hooks/exhaustive-deps
  // what is shown is kept while it differs from the revision; leaving with such edits says they are kept
  // (once Apply froze them they are no edits any more, whatever the re-pin does)
  const frozen = useRef(false);
  const shown = useRef("");
  useEffect(() => () => { if (!frozen.current && pending.has(key)) onLeave?.(shown.current); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const ctx = useMemo(() => ({ body, set: setBody, diags, typeNames: names, items } as unknown as EditorCtx), [body, diags, names, items]);
  if (err) return <div className="small error-text" data-testid="as-d-agent-edit-error">{err}</div>;
  if (!view) return <div className="small muted">…</div>;
  const old = view.revision !== view.latest.revision;
  const was = { ...pick(view.body), skill: view.generatedSkill ? GENERATED : view.body.skill ?? null };
  const now = { ...pick(body), skill: skill || null };
  const dirty = name.trim() !== view.name || JSON.stringify(now) !== JSON.stringify(was) || live !== null;
  const off = ro || old || busy || !!unpinned;
  shown.current = view.name;
  if (!frozen.current) { if (dirty) pending.set(key, { name, body, skill, live }); else pending.delete(key); }
  const finish = async (u: NonNullable<typeof unpinned>) => {
    setBusy(true);
    try {
      const notes = await onApplied(u.a, u.from, u.names);
      pending.delete(key);
      setUnpinned(null);
      setMsg(notes.length ? { text: `To check: ${notes.join("; ")}` } : null);
      // the revision shown had this content already (a rename over a project Skill, the same live Model): the node keeps
      // its pin, so no other inspector replaces this one, and it reads the Agent as it is now
      if (u.a.revision === u.from) await sget<AgentView>(`${base}/agents/${cap(u.a.definition)}?revision=${cap(u.from)}`)
        .then((v) => { frozen.current = false; setView(v); reset(v); },
          (e) => setMsg({ text: `${u.a.name} could not be read again — ${errText(e)}: select its node again`, error: true }));
    } catch (e) {
      setUnpinned(u);
      // (an earlier revision is no newest one: the binding below offers only the newest)
      const earlier = u.a.created === false;
      setMsg({ text: `${u.a.name} r${u.a.number} ${earlier ? "already has this content" : "is frozen"}, but this workflow was not re-pinned — ${errText(e)}. Retry${earlier ? "" : `, or pin r${u.a.number} from the binding below`}.`, error: true });
    } finally { setBusy(false); }
  };
  const apply = async () => {
    setBusy(true); setMsg(null); setDiags([]);
    let a: Applied;
    try {
      a = await spost<Applied>(`${base}/agents/${cap(view.definition)}/apply`, {
        requestId: requestId("agent-apply"), baseRevision: view.revision, ...(name.trim() !== view.name ? { name: name.trim() } : {}),
        instructions: body.instructions ?? "", interface: body.interface ?? {}, model: body.model ?? null, skill: skill || null,
        agentsMd: choiceOf(body.agentsMd), workspace: body.workspace === "write" ? "write" : "read",
        ...(live ? { liveModel: { provider: live.provider, model: live.model.trim() } } : {}),
      });
    } catch (e) {
      const ds = e instanceof ApiError && Array.isArray(e.details?.diagnostics) ? e.details.diagnostics as { path: string; message: string; code?: string }[] : [];
      setDiags(ds);
      setMsg({ text: `Not applied — ${errText(e)}`, error: true });
      setBusy(false);
      return;
    }
    // the revision is frozen: whatever happens next, the edits are not lost and nothing says "not applied"
    frozen.current = true;
    pending.delete(key);
    await finish({ a, from: view.revision, ...(a.name !== view.name ? { names: { from: view.name, to: a.name } } : {}) });
  };
  const models = revisions(items, "model"), skills = revisions(items, "skill");
  const canLive = !!lo?.live && lo.providers.length > 0;
  const liveNote = !lo ? "" : !lo.live ? "Live model calls are off. The host owner can enable them in Runs & history → Launch."
    : !lo.providers.length ? "This host enables no agent CLI that answers live." : "";
  return (
    // a div, not a form: the port and outcome rows are forms of their own
    <div className="agentsys-form as-agent-edit" role="group" aria-label={`Configure ${view.name}`} data-testid="as-d-agent-edit" data-definition={view.definition} data-revision={view.revision} data-dirty={dirty ? "true" : "false"}>
      <h4>Configure {view.name} <span className="muted small">r{view.number} · Apply freezes r{view.latest.number + 1}</span></h4>
      {restored && dirty && <div className="small muted" data-testid="as-d-agent-kept">Your unapplied edits were kept: Apply or Reset them.</div>}
      {view.draft && <div className="small error-text" data-testid="as-d-agent-draft">{view.name} has an unsaved draft in Definitions: freeze or discard it there first (Apply never freezes past it).</div>}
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
          <select value={live ? LIVE : typeof body.model === "string" ? body.model : ""} data-testid="as-d-agent-model" aria-label="Agent model"
            onChange={(e) => { if (e.target.value === LIVE) { setLive({ provider: lo?.providers[0] ?? "", model: "" }); return; } setLive(null); setBody({ ...body, model: e.target.value || null }); }}>
            {!body.model && <option value="">the project's Local test model</option>}
            <option value={LIVE} disabled={!canLive}>＋ Live model: one of this host's agent CLIs…</option>
            {typeof body.model === "string" && !models.some((m) => m.revision === body.model) && <option value={body.model}>{body.model}</option>}
            {models.map((m) => <option key={m.revision} value={m.revision}>{m.label}</option>)}
          </select>
        </label>
        {view.liveModel && !live && <div className="small muted" data-testid="as-d-agent-live-now">Live: {view.liveModel.provider} · {liveModelText(view.liveModel.model)}. Each run calls it and spends that account's credits. No workflow tools; {lo?.behaviour?.[view.liveModel.provider] ?? "the CLI applies its own configured permissions."}</div>}
        {liveNote && <div className="small muted" data-testid="as-d-agent-live-off">{liveNote}</div>}
        {live && <div className="as-agent-live" role="group" aria-label="Live model" data-testid="as-d-agent-live">
          <label className="small as-input">Provider
            <select value={live.provider} onChange={(e) => setLive({ provider: e.target.value, model: "" })} data-testid="as-d-agent-live-provider" aria-label="Live provider">
              {!lo?.providers.includes(live.provider) && <option value={live.provider}>{live.provider || "—"} (not enabled here)</option>}
              {(lo?.providers ?? []).map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
          <label className="small as-input">Model
            <input value={live.model} onChange={(e) => setLive({ ...live, model: e.target.value })} list="as-d-agent-live-models" spellCheck={false}
              placeholder={list?.default_model ? `${list.default_model} (default)` : "the provider's default"} data-testid="as-d-agent-live-model" aria-label="Live model identifier" />
            <datalist id="as-d-agent-live-models">{(list?.models ?? []).map((m) => <option key={m.id} value={m.id}>{m.label ?? m.id}</option>)}</datalist>
          </label>
          <div className="small muted">Apply binds a live Model of this provider and model (made once, reused). Each run calls the host's CLI and spends its account's credits; the generated Skill describes the ports in prose.</div>
          <div className="small muted" data-testid="as-d-agent-live-tools"><b>Workflow tools:</b> none. This Agent's Tools and Sources are not offered to the CLI; it answers from its inputs.</div>
          <div className="small muted" data-testid="as-d-agent-live-behaviour"><b>The CLI itself:</b> {lo?.behaviour?.[live.provider] ?? "it applies its own configured permissions."} Studio does not sandbox it.</div>
        </div>}
        <label className="small as-input" title="In a Task Force attempt, its live CLI may change files of the attempt's workspace (and commit in a Git worktree). Elsewhere, and when this is off, its turns start read-only where the CLI supports it.">
          <input type="checkbox" checked={body.workspace === "write"} data-testid="as-d-agent-workspace" aria-label="Edits files in its Task Force workspace"
            onChange={(e) => { const b = { ...body }; if (e.target.checked) b.workspace = "write"; else delete b.workspace; setBody(b); }} />
          {" "}Edits files in its Task Force workspace
        </label>
        <label className="small as-input">Skill
          <select value={skill} onChange={(e) => setSkill(e.target.value)} data-testid="as-d-agent-skill" aria-label="Agent skill">
            <option value={GENERATED}>Generated from the ports (updated on Apply)</option>
            {skill !== GENERATED && skill && !skills.some((s) => s.revision === skill) && <option value={skill}>{skill}</option>}
            {skills.map((s) => <option key={s.revision} value={s.revision}>{s.label}</option>)}
          </select>
        </label>
      </fieldset>
      <AgentsMdChoice base={base} project={view.project} items={items} value={body.agentsMd} model={body.model} live={live} disabled={off}
        revision={dirty ? null : view.revision} onChange={(v) => { const b = { ...body }; if (v) b.agentsMd = v; else delete b.agentsMd; setBody(b); }}
        onRefresh={off || dirty || !name.trim() ? undefined : () => void apply()} />
      {diags.length > 0 && <ul className="as-diags small" data-testid="as-d-agent-problems">{diags.map((d, i) => <li key={i} className="error-text" data-code={d.code ?? ""}><code>{d.path || "·"}</code> {d.message}</li>)}</ul>}
      <div className="as-row">
        <button type="button" className="btn small primary" disabled={!dirty || off || !name.trim()} onClick={() => void apply()} data-testid="as-d-agent-apply" title="Freeze the Agent's next revision and pin this workflow's nodes of it (Undo restores the old pin)">{busy ? "Applying…" : "Apply"}</button>
        <button type="button" className="btn small" disabled={!dirty || busy} onClick={() => reset(view)} data-testid="as-d-agent-reset">Reset</button>
        {unpinned && <button type="button" className="btn small" disabled={busy} onClick={() => void finish(unpinned)} data-testid="as-d-agent-retry">Retry pinning r{unpinned.a.number}</button>}
        <Status msg={msg} test="as-d-agent-msg" />
      </div>
    </div>
  );
}
