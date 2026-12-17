/* The AGENTS.md files of an Agent placed in a workflow (backend native/inline.py): the workflow's shared files
   (top-level `agentsMd`, given to each Agent that inherits them) and the Agent's own, in order. Each is the text of a
   library AGENTS.md revision (/library/agents-md, copied with its `name@revision`, so the workflow's revision pins it)
   or written in place; the Agent's calls then turn off the agent CLI's own AGENTS.md discovery unless told not to.
   The preview is the backend's (POST /workflows/agents/agents-md/preview): the same text the Agent's calls get. */
import { useEffect, useRef, useState } from "react";
import { post } from "../api";
import { addAgentsMd, importHostFile, type LibAgentsMdRev, nameFromPath, useAgentsMdLibrary } from "./agentsMdLibrary";

export interface WfAgentsMdFile { ref?: string; title?: string; text: string }
export interface WfAgentsMdChoice { inherit?: boolean; files?: WfAgentsMdFile[]; isolate?: boolean }
interface Preview {
  files: { label: string; bytes: number; sha256: string }[]; bytes: number; isolate: boolean; prompt: string;
  problems: { path: string; code: string; message: string }[]; limits: { files: number; file: number; total: number };
}

const filesOf = (v: unknown): WfAgentsMdFile[] => (Array.isArray(v) ? v.filter((f): f is WfAgentsMdFile => !!f && typeof f === "object" && typeof (f as WfAgentsMdFile).text === "string") : []);
const errText = (e: unknown) => String((e as Error)?.message ?? e);
const kb = (n: number) => `${(n / 1024).toFixed(1)} KB`;
const bytesOf = (fs: WfAgentsMdFile[]) => fs.reduce((n, f) => n + new TextEncoder().encode(f.text).length, 0);
const NAME = /^[a-z][a-z0-9_.-]{0,62}$/;

/** Import a Markdown file of this server into the library under a name the author confirms: a new file, or — only when
    asked for — the next revision of the file of that name. Resolves to the revision made. */
function ImportHost({ ro, test, onAdded }: { ro: boolean; test: string; onAdded: (r: LibAgentsMdRev) => void }) {
  const lib = useAgentsMdLibrary(true);
  const [path, setPath] = useState("");
  const [got, setGot] = useState<{ text: string; origin: { path: string; sha256: string } } | null>(null);
  const [name, setName] = useState("");
  const [revise, setRevise] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const existing = lib.files.find((f) => f.name === name.trim());
  const last = existing?.revisions[existing.revisions.length - 1];
  const read = async () => {
    setMsg(null);
    try { const r = await importHostFile(path.trim()); setGot(r); setName(nameFromPath(r.origin.path)); setRevise(false); } catch (e) { setMsg(errText(e)); }
  };
  const save = async () => {
    if (!got) return;
    setMsg(null);
    try {
      const r = await addAgentsMd({ name: name.trim(), text: got.text, origin: got.origin, ...(existing && revise ? { base: last!.revision } : { create: true }) });
      onAdded(r); setGot(null); setPath("");
      setMsg(r.created === false ? `the same text as ${r.ref}: added it` : `imported as ${r.ref}`);
    } catch (e) { setMsg(errText(e)); }
  };
  return (
    <div className="small" data-testid={`${test}-importer`}>
      <span className="ncv-line">
        <input value={path} disabled={ro} onChange={(e) => setPath(e.target.value)} placeholder="/path/to/AGENTS.md on this host" size={30} aria-label="AGENTS.md path on this host" data-testid={`${test}-path`} />
        <button className="btn small" disabled={ro || !path.trim()} onClick={() => void read()} data-testid={`${test}-import`}>Import…</button>
      </span>
      {got && <span className="ncv-line" data-testid={`${test}-import-form`}>
        <label>Library name <input value={name} onChange={(e) => setName(e.target.value)} maxLength={63} spellCheck={false} aria-label="Library name of the imported file" data-testid={`${test}-import-name`} /></label>
        {existing && <label title="Off: a new file needs another name"><input type="checkbox" checked={revise} onChange={(e) => setRevise(e.target.checked)} data-testid={`${test}-import-revise`} />
          {` as r${last!.revision + 1} of the existing ${existing.name}`}</label>}
        <button className="btn small" disabled={!NAME.test(name.trim()) || (!!existing && !revise)} onClick={() => void save()} data-testid={`${test}-import-save`}>Add to the library</button>
        <button className="btn small" onClick={() => setGot(null)}>Cancel</button>
        {existing && !revise && <span className="muted" data-testid={`${test}-import-taken`}>{existing.name} is another file of the library: choose another name, or tick to revise it.</span>}
        {!NAME.test(name.trim()) && <span className="muted">a name is a lowercase letter, then letters, digits, . _ or -</span>}
      </span>}
      {msg && <span className="muted" data-testid={`${test}-msg`}>{msg}</span>}
    </div>
  );
}

/** An ordered list of AGENTS.md files: add a library revision, write one, import a host file (made a library revision),
    reorder, remove. */
function FileList({ files, onChange, ro, test }: { files: WfAgentsMdFile[]; onChange: (f: WfAgentsMdFile[]) => void; ro: boolean; test: string }) {
  const lib = useAgentsMdLibrary(true);
  const [pick, setPick] = useState("");
  const revs = lib.files.flatMap((f) => [...f.revisions].reverse());
  const listed = new Set(files.map((f) => f.ref).filter(Boolean));
  const move = (i: number, d: number) => { const f = [...files]; const [x] = f.splice(i, 1); f.splice(i + d, 0, x); onChange(f); };
  const add = (r: LibAgentsMdRev) => { if (!listed.has(r.ref)) onChange([...files, { ref: r.ref, title: `${r.name} r${r.revision}`, text: r.text }]); };
  return (
    <div className="small" data-testid={test}>
      <ol>
        {files.map((f, i) => (
          <li key={i} data-testid={`${test}-file`} data-ref={f.ref ?? ""}>
            {f.title || f.ref || `AGENTS.md ${i + 1}`}{f.ref ? <span className="muted"> ({f.ref}, copied)</span> : <span className="muted"> (written here)</span>}{" "}
            <button className="btn small" disabled={ro || i === 0} onClick={() => move(i, -1)} aria-label="Move up" data-testid={`${test}-up`}>↑</button>
            <button className="btn small" disabled={ro || i === files.length - 1} onClick={() => move(i, 1)} aria-label="Move down" data-testid={`${test}-down`}>↓</button>
            <button className="btn small" disabled={ro} onClick={() => onChange(files.filter((_, j) => j !== i))} aria-label="Remove" data-testid={`${test}-remove`}>✕</button>
            {!f.ref && <textarea rows={3} value={f.text} disabled={ro} onChange={(e) => onChange(files.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} aria-label="AGENTS.md text" data-testid={`${test}-text`} />}
          </li>))}
      </ol>
      <span className="ncv-line">
        <select value={pick} disabled={ro} onChange={(e) => setPick(e.target.value)} aria-label="Library AGENTS.md revision" data-testid={`${test}-pick`}>
          <option value="">{revs.length ? "a library AGENTS.md revision…" : "the library has no AGENTS.md file yet"}</option>
          {revs.filter((r) => !listed.has(r.ref)).map((r) => <option key={r.ref} value={r.ref}>{r.ref}{r.description ? ` — ${r.description}` : ""}</option>)}
        </select>
        <button className="btn small" disabled={ro || !pick} onClick={() => { const r = revs.find((x) => x.ref === pick); if (r) add(r); setPick(""); }} data-testid={`${test}-add`}>Add</button>
        <button className="btn small" disabled={ro} onClick={() => onChange([...files, { title: `AGENTS.md ${files.length + 1}`, text: "" }])} data-testid={`${test}-write`}>Write one</button>
      </span>
      <ImportHost ro={ro} test={test} onAdded={add} />
      {lib.error && <span className="error-text">the library could not be read ({lib.error})</span>}
      {files.length > 0 && <span className="muted">{files.length} file(s), {kb(bytesOf(files))}</span>}
    </div>
  );
}

/** The backend's preview of what the Agent is given; an answer to an older choice is never shown. */
function usePreview(on: boolean, spec: unknown, shared: unknown): { pv: Preview | null; error: string | null } {
  const [pv, setPv] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = JSON.stringify([spec ?? null, shared ?? null]);
  const seq = useRef(0);
  useEffect(() => {
    const n = ++seq.current;
    setPv(null); setError(null);
    if (!on) return;
    const t = window.setTimeout(() => {
      post<Preview>("/workflows/agents/agents-md/preview", { spec: { agentsMd: spec }, shared: filesOf(shared) })
        .then((r) => { if (n === seq.current) setPv(r); })
        .catch((e) => { if (n === seq.current) setError(errText(e)); });
    }, 250);
    return () => window.clearTimeout(t);
  }, [on, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return { pv, error };
}

export function WorkflowAgentsMd({ value, shared, onChange, onShared, ro, problems }: {
  value: unknown; shared: unknown; onChange: (v: WfAgentsMdChoice | null) => void; onShared: (f: WfAgentsMdFile[]) => void; ro: boolean; problems: React.ReactNode;
}) {
  const v = value && typeof value === "object" && !Array.isArray(value) ? value as WfAgentsMdChoice : null;
  const own = filesOf(v?.files), common = filesOf(shared);
  const set = (p: Partial<WfAgentsMdChoice>) => onChange({ inherit: !!v?.inherit, files: own, ...(v?.isolate === false ? { isolate: false } : {}), ...p });
  const [open, setOpen] = useState(false);
  const { pv, error } = usePreview(!!v && open, v, shared);
  return (
    <fieldset className="wf-fieldset" data-testid="ncv-agent-agentsmd" data-on={v ? "true" : "false"}>
      <legend>AGENTS.md files</legend>
      <label className="ncv-line small"><input type="checkbox" checked={!!v} disabled={ro} onChange={(e) => onChange(e.target.checked ? { inherit: true, files: [] } : null)} data-testid="ncv-agent-agentsmd-on" />
        Choose the AGENTS.md files this Agent is given</label>
      {!v && <div className="small muted">Off: no AGENTS.md file is given, and the agent CLI loads whatever AGENTS.md it finds itself, as before.</div>}
      {v && <>
        <label className="ncv-line small"><input type="checkbox" checked={!!v.inherit} disabled={ro} onChange={(e) => set({ inherit: e.target.checked })} data-testid="ncv-agent-agentsmd-inherit" />
          Inherit the workflow's shared files first (a library revision the Agent also lists is given once, where it lists it)</label>
        <label className="ncv-line small"><input type="checkbox" checked={v.isolate !== false} disabled={ro} onChange={(e) => set({ isolate: e.target.checked })} data-testid="ncv-agent-agentsmd-isolate" />
          Turn off the agent CLI's own AGENTS.md discovery (opencode: a standalone run; codex still reads $CODEX_HOME/AGENTS.md; Antigravity, the opencode server and remote machines can't turn it off)</label>
        <div className="small muted">This Agent's own files, in order:</div>
        <FileList files={own} ro={ro} test="ncv-agent-agentsmd-own" onChange={(f) => set({ files: f })} />
      </>}
      <details data-testid="ncv-agentsmd-shared"><summary className="small">The workflow's shared files ({common.length})</summary>
        <FileList files={common} ro={ro} test="ncv-agentsmd-shared-list" onChange={onShared} />
      </details>
      {v && <details data-testid="ncv-agent-agentsmd-preview" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary className="small">Preview: what the Agent's calls are given</summary>
        {error && <div className="error-text small" role="alert">{error}</div>}
        {open && !pv && !error && <div className="small muted">…</div>}
        {pv && <div className="small" data-testid="ncv-agent-agentsmd-preview-out" data-files={pv.files.length}>
          <div>{pv.files.length ? `${pv.files.length} of at most ${pv.limits.files} file(s), ${kb(pv.bytes)} of ${kb(pv.limits.total)}` : "No AGENTS.md file given"}</div>
          <ol>{pv.files.map((f, i) => <li key={i} data-testid="ncv-agent-agentsmd-preview-file">{f.label} · {kb(f.bytes)}</li>)}</ol>
          {pv.problems.map((p, i) => <div key={i} className="error-text" role="alert" data-testid="ncv-agent-agentsmd-preview-problem" data-code={p.code}>⚠ {p.message}</div>)}
          {pv.prompt && <pre className="small" data-testid="ncv-agent-agentsmd-preview-text">{pv.prompt}</pre>}
        </div>}
      </details>}
      {problems}
    </fieldset>
  );
}
