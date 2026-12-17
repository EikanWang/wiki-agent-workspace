/* AGENTS.md files in Agent Studio (backend/app/studio/agentsmd.py): the editor of an AGENTS.md component (its Markdown,
   scope and where it was imported from) and an Agent's choice of them (the project-wide files it inherits, its own in
   order, whether the agent CLI's own AGENTS.md discovery is turned off) with a preview of what the Agent is given. */
import { useEffect, useRef, useState } from "react";
import { type Diag, type Item, spost } from "../agentStudioApi";
import { cap, errText, FieldDiags, type Msg, revisions, Status } from "./common";
import type { EditorCtx } from "./StudioEditors";

type Body = Record<string, unknown>;
export interface AgentsMdChoiceValue { inherit?: boolean; files?: string[]; isolate?: boolean; inherited?: string[] }
interface PreviewFile { revision: string; name: string; number: number; scope: string; inherited: boolean; text: string; bytes: number }
export interface AgentsMdPreview {
  chosen: boolean; inherit: boolean; isolate: boolean; files: PreviewFile[]; bytes: number; stale: boolean; cli: string | null;
  prompt: string; diagnostics: Diag[]; limits: { files: number; file: number; total: number };
}
const str = (v: unknown) => (typeof v === "string" ? v : "");
const kb = (n: number) => `${(n / 1024).toFixed(1)} KB`;

async function sha256(text: string): Promise<string | null> {
  try {
    const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch { return null; }
}

// --------------------------------------------------------------------------- the AGENTS.md component
export function AgentsMdForm({ c }: { c: EditorCtx }) {
  const [path, setPath] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const text = str(c.body.text);
  const origin = c.body.origin as { path?: string; sha256?: string } | undefined;
  const setField = (k: string, v: unknown) => { const b: Body = { ...c.body }; if (v === undefined || v === "") delete b[k]; else b[k] = v; c.set(b); };
  const imported = (t: string, o: { path: string; sha256: string } | null) => {
    const b: Body = { ...c.body, text: t };
    if (o) b.origin = o; else delete b.origin;
    c.set(b);
  };
  const fromHost = async () => {
    setMsg(null);
    try {
      const r = await spost<{ text: string; origin: { path: string; sha256: string } }>(`${c.base}/agents-md/import`, { path: path.trim() });
      imported(r.text, r.origin); setMsg({ text: `imported ${r.origin.path}` });
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  const fromUpload = async (f: File | undefined) => {
    if (!f) return;
    const t = await f.text();
    const h = await sha256(t);
    imported(t, h ? { path: f.name, sha256: h } : null);
    setMsg({ text: `read ${f.name}` });
  };
  return (
    <div className="as-form" data-testid="as-agentsmd-form">
      <div className="as-row small">
        <label className="as-input">Scope{" "}
          <select value={str(c.body.scope) || "agent"} onChange={(e) => setField("scope", e.target.value)} data-testid="as-agentsmd-scope" aria-label="AGENTS.md scope">
            <option value="agent">per Agent (an Agent picks it)</option>
            <option value="project">project-wide (every Agent that inherits project files)</option>
          </select>
        </label>
        <FieldDiags list={c.diags} path="scope" />
      </div>
      <label className="small as-block">Description
        <input value={str(c.body.description)} maxLength={500} onChange={(e) => setField("description", e.target.value)} data-testid="as-agentsmd-description" aria-label="AGENTS.md description" />
      </label>
      <FieldDiags list={c.diags} path="description" />
      <label className="small as-block">Instructions (Markdown, at most 64 KB)
        <textarea rows={12} value={text} onChange={(e) => setField("text", e.target.value)} spellCheck={false} data-testid="as-agentsmd-text" aria-label="AGENTS.md text" />
      </label>
      <div className="small muted" data-testid="as-agentsmd-size">{kb(new TextEncoder().encode(text).length)}</div>
      <FieldDiags list={c.diags} path="text" />
      <fieldset className="wf-fieldset"><legend>Import</legend>
        <div className="as-row small">
          <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/home/me/repo/AGENTS.md" size={36} data-testid="as-agentsmd-path" aria-label="AGENTS.md path on this host" />
          <button type="button" className="btn small" disabled={!path.trim()} onClick={() => void fromHost()} data-testid="as-agentsmd-import">Import from host</button>
          <label className="btn small">Upload…<input type="file" accept=".md,.markdown,text/markdown,text/plain" hidden onChange={(e) => void fromUpload(e.target.files?.[0])} data-testid="as-agentsmd-upload" /></label>
          <Status msg={msg} test="as-agentsmd-msg" />
        </div>
        {origin?.path && <div className="small muted" data-testid="as-agentsmd-origin">Imported from <code>{origin.path}</code>. The text is copied: later changes to that file are not followed (import it again for a new revision).</div>}
        <FieldDiags list={c.diags} path="origin" />
      </fieldset>
    </div>
  );
}

// --------------------------------------------------------------------------- an Agent's choice
/** An Agent's AGENTS.md files: off (as before: none given, the CLI's own discovery not turned off) or the project-wide
    files when it inherits them, then its own in order. `preview` posts to the project's preview route: of the frozen
    `revision` (its pinned files) when one is given, else of the choice being edited. `live`: a live Model chosen but
    not applied yet (its agent CLI decides the warnings). `disabled` locks the choice, never the preview. `onRefresh`:
    the inspector's Apply of the same fields, offered when the preview says the inherited pins are out of date. */
export function AgentsMdChoice({ base, project, items, value, onChange, model, live, revision, diags, disabled, onRefresh }: {
  base: string; project: string; items: Item[]; value: unknown; onChange: (v: AgentsMdChoiceValue | null) => void;
  model?: unknown; live?: { provider: string } | null; revision?: string | null; diags?: Diag[]; disabled?: boolean; onRefresh?: () => void;
}) {
  const v = value && typeof value === "object" && !Array.isArray(value) ? value as AgentsMdChoiceValue : null;
  const files = Array.isArray(v?.files) ? v!.files.filter((x): x is string => typeof x === "string") : [];
  const all = revisions(items, "agentsmd");
  const labelOf = (r: string) => all.find((x) => x.revision === r)?.label ?? "a revision not in this project";
  const [add, setAdd] = useState("");
  const [pv, setPv] = useState<AgentsMdPreview | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const set = (p: Partial<AgentsMdChoiceValue>) => { const n: AgentsMdChoiceValue = { inherit: !!v?.inherit, files, isolate: v?.isolate !== false, ...p }; onChange(n); };
  const move = (i: number, d: number) => { const f = [...files]; const [x] = f.splice(i, 1); f.splice(i + d, 0, x); set({ files: f }); };
  const key = JSON.stringify([v ? { inherit: v.inherit, files, isolate: v.isolate } : null, model ?? null, live?.provider ?? null, revision ?? null]);
  // the preview shown is always of the choice shown: a change drops it, and an answer to an older choice is ignored
  const current = useRef(key);
  current.current = key;
  useEffect(() => { setPv(null); setMsg(null); }, [key]);
  const preview = async () => {
    const asked = key;
    setMsg(null);
    const req: Record<string, unknown> = revision ? { revision } : { agentsMd: v ? { inherit: !!v.inherit, files, isolate: v.isolate !== false } : null };
    if (typeof model === "string" && model) req.model = model;
    if (live?.provider) req.liveModel = { provider: live.provider };
    try {
      const r = await spost<AgentsMdPreview>(`${base}/projects/${cap(project)}/agents-md/preview`, req);
      if (current.current === asked) setPv(r);
    } catch (e) { if (current.current === asked) setMsg({ text: errText(e), error: true }); }
  };
  return (
    <div className="wf-fieldset" data-testid="as-agentsmd-choice" data-on={v ? "true" : "false"} data-pinned={revision ? "true" : "false"}>
      <fieldset className="as-plain" disabled={disabled} style={{ border: 0, padding: 0, margin: 0 }}>
      <legend>AGENTS.md files</legend>
      <label className="small as-input"><input type="checkbox" checked={!!v} onChange={(e) => onChange(e.target.checked ? { inherit: true, files: [], isolate: true } : null)} data-testid="as-agentsmd-on" aria-label="Choose this Agent's AGENTS.md files" />
        Choose the AGENTS.md files this Agent is given</label>
      {!v && <div className="small muted">Off: the Agent is given no AGENTS.md file, and the agent CLI loads whatever AGENTS.md it finds itself, as before.</div>}
      {v && <>
        <label className="small as-input"><input type="checkbox" checked={!!v.inherit} onChange={(e) => set({ inherit: e.target.checked })} data-testid="as-agentsmd-inherit" aria-label="Inherit the project's AGENTS.md files" />
          Inherit the project-wide files first (pinned at the revision current when the Agent is frozen)</label>
        <label className="small as-input"><input type="checkbox" checked={v.isolate !== false} onChange={(e) => set({ isolate: e.target.checked })} data-testid="as-agentsmd-isolate" aria-label="Turn off the CLI's own AGENTS.md discovery" />
          Turn off the agent CLI's own AGENTS.md discovery (where the CLI allows it)</label>
        <ol className="small" data-testid="as-agentsmd-files">
          {files.map((r, i) => (
            <li key={r} data-testid="as-agentsmd-file" data-revision={r}>{labelOf(r)}{" "}
              <button type="button" className="btn small" disabled={i === 0} onClick={() => move(i, -1)} aria-label={`Move ${labelOf(r)} up`} data-testid="as-agentsmd-up">↑</button>
              <button type="button" className="btn small" disabled={i === files.length - 1} onClick={() => move(i, 1)} aria-label={`Move ${labelOf(r)} down`} data-testid="as-agentsmd-down">↓</button>
              <button type="button" className="btn small" onClick={() => set({ files: files.filter((x) => x !== r) })} aria-label={`Remove ${labelOf(r)}`} data-testid="as-agentsmd-remove">✕</button>
            </li>
          ))}
        </ol>
        <div className="as-row small">
          <select value={add} onChange={(e) => setAdd(e.target.value)} data-testid="as-agentsmd-add-select" aria-label="AGENTS.md revision to add">
            <option value="">{all.length ? "add an AGENTS.md revision…" : "no AGENTS.md component in this project yet"}</option>
            {all.filter((r) => !files.includes(r.revision)).map((r) => <option key={r.revision} value={r.revision}>{r.label}</option>)}
          </select>
          <button type="button" className="btn small" disabled={!add} onClick={() => { set({ files: [...files, add] }); setAdd(""); }} data-testid="as-agentsmd-add">Add</button>
        </div>
        {diags && <FieldDiags list={diags} path="agentsMd" />}
        {diags && <FieldDiags list={diags} path="agentsMd.files" />}
      </>}
      </fieldset>
      <div className="as-row small">
        <button type="button" className="btn small" onClick={() => void preview()} data-testid="as-agentsmd-preview"
          title={revision ? "The files this frozen revision pins" : "The files the choice being edited would pin now"}>Preview effective instructions</button>
        <span className="muted" data-testid="as-agentsmd-preview-of">{revision ? "of the frozen revision (its pins)" : "of the unapplied choice"}</span>
        <Status msg={msg} />
      </div>
      {pv && <div className="small" data-testid="as-agentsmd-preview-out" data-stale={pv.stale ? "true" : "false"} data-isolate={pv.isolate ? "true" : "false"}>
        {pv.chosen ? <div>{pv.files.length ? `${pv.files.length} file(s), ${kb(pv.bytes)} of ${kb(pv.limits.total)}` : "No AGENTS.md file given"}{pv.cli ? ` · agent CLI: ${pv.cli}` : " · a Model that is not an agent CLI (nothing to turn off)"}</div>
          : <div>Not chosen: the Agent is given no AGENTS.md file.</div>}
        <ol>{pv.files.map((f) => <li key={f.revision} data-testid="as-agentsmd-preview-file" data-inherited={f.inherited ? "true" : "false"}>{f.name} · r{f.number}{f.inherited ? " (project-wide, inherited)" : ""} · {kb(f.bytes)}</li>)}</ol>
        {pv.diagnostics.length > 0 && <ul className="as-diags" data-testid="as-agentsmd-warnings">{pv.diagnostics.map((d, i) => <li key={i} className={d.severity === "error" ? "error-text" : "muted"} data-code={d.code}>{d.message}</li>)}</ul>}
        {pv.stale && onRefresh && <button type="button" className="btn small" onClick={onRefresh} data-testid="as-agentsmd-refresh"
          title="Freeze the next revision of this Agent with the same fields: it pins the project-wide files of now">Refresh the inherited pins (Apply again)</button>}
        {pv.prompt && <details><summary>The system message part they make</summary><pre className="as-pre" data-testid="as-agentsmd-prompt">{pv.prompt}</pre></details>}
      </div>}
    </div>
  );
}
