/* The AGENTS.md files of an Agent placed in a workflow (backend native/inline.py): the workflow's shared files
   (top-level `agentsMd`, given to each Agent that inherits them) and the Agent's own, in order. Each is the text of a
   library AGENTS.md revision (/library/agents-md, copied with its `name@revision`, so the workflow's revision pins it)
   or written in place; the Agent's calls then turn off the agent CLI's own AGENTS.md discovery unless told not to. */
import { useEffect, useState } from "react";
import { get, post } from "../api";

export interface WfAgentsMdFile { ref?: string; title?: string; text: string }
export interface WfAgentsMdChoice { inherit?: boolean; files?: WfAgentsMdFile[]; isolate?: boolean }
interface LibRev { ref: string; name: string; revision: number; text: string; sha256: string; description?: string }
interface LibFile { name: string; revisions: LibRev[] }

const filesOf = (v: unknown): WfAgentsMdFile[] => (Array.isArray(v) ? v.filter((f): f is WfAgentsMdFile => !!f && typeof f === "object" && typeof (f as WfAgentsMdFile).text === "string") : []);
const errText = (e: unknown) => String((e as Error)?.message ?? e);
const kb = (fs: WfAgentsMdFile[]) => `${(fs.reduce((n, f) => n + new TextEncoder().encode(f.text).length, 0) / 1024).toFixed(1)} KB`;

let libCache: Promise<{ files: LibFile[] }> | null = null;
function useLibrary(on: boolean): { files: LibFile[]; reload: () => void; error: string | null } {
  const [files, setFiles] = useState<LibFile[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!on) return;
    let alive = true;
    if (!libCache) { libCache = get<{ files: LibFile[] }>("/library/agents-md"); libCache.catch(() => { libCache = null; }); }
    libCache.then((r) => { if (alive) { setFiles(r.files); setError(null); } }).catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [on, n]);
  return { files, error, reload: () => { libCache = null; setN((x) => x + 1); } };
}

/** An ordered list of AGENTS.md files: add a library revision, write one, import a host file (made a library revision),
    reorder, remove. */
function FileList({ files, onChange, ro, test }: { files: WfAgentsMdFile[]; onChange: (f: WfAgentsMdFile[]) => void; ro: boolean; test: string }) {
  const lib = useLibrary(true);
  const [pick, setPick] = useState("");
  const [path, setPath] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const revs = lib.files.flatMap((f) => [...f.revisions].reverse());
  const move = (i: number, d: number) => { const f = [...files]; const [x] = f.splice(i, 1); f.splice(i + d, 0, x); onChange(f); };
  const add = (r: LibRev) => onChange([...files, { ref: r.ref, title: `${r.name} r${r.revision}`, text: r.text }]);
  const importHost = async () => {
    setMsg(null);
    try {
      const got = await post<{ text: string; origin: { path: string; sha256: string } }>("/library/agents-md/import", { path: path.trim() });
      const base = got.origin.path.split("/").filter(Boolean).slice(-2, -1)[0] ?? "agents";
      const name = (base.toLowerCase().replace(/[^a-z0-9_.-]/g, "-").replace(/^[^a-z]+/, "") || "agents").slice(0, 60);
      const r = await post<LibRev>("/library/agents-md", { name, text: got.text, origin: got.origin });
      lib.reload(); add(r); setPath(""); setMsg(`imported as ${r.ref}`);
    } catch (e) { setMsg(errText(e)); }
  };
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
          {revs.map((r) => <option key={r.ref} value={r.ref}>{r.ref}{r.description ? ` — ${r.description}` : ""}</option>)}
        </select>
        <button className="btn small" disabled={ro || !pick} onClick={() => { const r = revs.find((x) => x.ref === pick); if (r) add(r); setPick(""); }} data-testid={`${test}-add`}>Add</button>
        <button className="btn small" disabled={ro} onClick={() => onChange([...files, { title: `AGENTS.md ${files.length + 1}`, text: "" }])} data-testid={`${test}-write`}>Write one</button>
      </span>
      <span className="ncv-line">
        <input value={path} disabled={ro} onChange={(e) => setPath(e.target.value)} placeholder="/path/to/AGENTS.md on this host" size={30} aria-label="AGENTS.md path on this host" data-testid={`${test}-path`} />
        <button className="btn small" disabled={ro || !path.trim()} onClick={() => void importHost()} data-testid={`${test}-import`}>Import</button>
        {msg && <span className="muted" data-testid={`${test}-msg`}>{msg}</span>}
        {lib.error && <span className="error-text">the library could not be read ({lib.error})</span>}
      </span>
      {files.length > 0 && <span className="muted">{files.length} file(s), {kb(files)}</span>}
    </div>
  );
}

export function WorkflowAgentsMd({ value, shared, onChange, onShared, ro, problems }: {
  value: unknown; shared: unknown; onChange: (v: WfAgentsMdChoice | null) => void; onShared: (f: WfAgentsMdFile[]) => void; ro: boolean; problems: React.ReactNode;
}) {
  const v = value && typeof value === "object" && !Array.isArray(value) ? value as WfAgentsMdChoice : null;
  const own = filesOf(v?.files), common = filesOf(shared);
  const set = (p: Partial<WfAgentsMdChoice>) => onChange({ inherit: !!v?.inherit, files: own, ...(v?.isolate === false ? { isolate: false } : {}), ...p });
  const given = v ? [...(v.inherit ? common : []), ...own] : [];
  return (
    <fieldset className="wf-fieldset" data-testid="ncv-agent-agentsmd" data-on={v ? "true" : "false"}>
      <legend>AGENTS.md files</legend>
      <label className="ncv-line small"><input type="checkbox" checked={!!v} disabled={ro} onChange={(e) => onChange(e.target.checked ? { inherit: true, files: [] } : null)} data-testid="ncv-agent-agentsmd-on" />
        Choose the AGENTS.md files this Agent is given</label>
      {!v && <div className="small muted">Off: no AGENTS.md file is given, and the agent CLI loads whatever AGENTS.md it finds itself, as before.</div>}
      {v && <>
        <label className="ncv-line small"><input type="checkbox" checked={!!v.inherit} disabled={ro} onChange={(e) => set({ inherit: e.target.checked })} data-testid="ncv-agent-agentsmd-inherit" />
          Inherit the workflow's shared files first</label>
        <label className="ncv-line small"><input type="checkbox" checked={v.isolate !== false} disabled={ro} onChange={(e) => set({ isolate: e.target.checked })} data-testid="ncv-agent-agentsmd-isolate" />
          Turn off the agent CLI's own AGENTS.md discovery (opencode: a standalone run; codex still reads $CODEX_HOME/AGENTS.md; Antigravity, the opencode server and remote machines can't turn it off)</label>
        <div className="small muted">This Agent's own files, in order:</div>
        <FileList files={own} ro={ro} test="ncv-agent-agentsmd-own" onChange={(f) => set({ files: f })} />
      </>}
      <details data-testid="ncv-agentsmd-shared"><summary className="small">The workflow's shared files ({common.length})</summary>
        <FileList files={common} ro={ro} test="ncv-agentsmd-shared-list" onChange={onShared} />
      </details>
      {v && <details data-testid="ncv-agent-agentsmd-preview"><summary className="small">Preview: {given.length} file(s) given, {kb(given)}</summary>
        <pre className="small" data-testid="ncv-agent-agentsmd-preview-text">{given.map((f, i) => `## ${f.title || f.ref || `AGENTS.md ${i + 1}`}\n\n${f.text}`).join("\n\n")}</pre>
      </details>}
      {problems}
    </fieldset>
  );
}
