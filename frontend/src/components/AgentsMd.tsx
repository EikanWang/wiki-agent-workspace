import { useEffect, useState } from "react";
import { api, ApiError, getIn } from "../api";
import FolderPicker from "./FolderPicker";

export interface AgentsMdFile { path: string; source: string; native: boolean; missing?: boolean }

/** A path on a machine: `<machine>:/path` (an agent system's skills and AGENTS.md files may be on one). */
export const ON_MACHINE = /^([A-Za-z0-9][A-Za-z0-9._-]{0,62}):(\/.*)$/;
export const onMachine = (p: string) => { const m = ON_MACHINE.exec(p); return m && m[1] !== "local" ? m[1] : null; };
export const atMachine = (path: string, machine: string) => (machine === "local" ? path : `${machine}:${path}`);

/** The AGENTS.md files given to an agent, in order: those chosen, else (null) those its CLI would load by itself. */
export const ticked = (files: AgentsMdFile[], chosen: string[] | null) => chosen ?? files.filter((f) => f.native).map((f) => f.path);

/**
 * A checklist of AGENTS.md files: those the agent CLI would load by itself (ticked by default) and those of the skill,
 * reference and open folders (unticked), plus one added by path. `machines` (an agent system's agent): a file can also
 * be browsed for, here or on those machines (`<machine>:/path`).
 */
export function AgentsMdList({ files, chosen, onChange, busy, error, testid = "agents-md", machines }: {
  files: AgentsMdFile[]; chosen: string[] | null; onChange: (next: string[] | null) => void; busy?: boolean; error?: string | null; testid?: string;
  machines?: string[];
}) {
  const [draft, setDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [browsing, setBrowsing] = useState(false);
  const on = ticked(files, chosen);
  const all = [...files, ...on.filter((p) => !files.some((f) => f.path === p)).map((p) => ({ path: p, source: "added", native: false }))];
  const toggle = (p: string) => onChange(on.includes(p) ? on.filter((x) => x !== p) : [...on, p]);
  const add = () => {
    const p = draft.trim();
    setErr(null);
    if (!p) return;
    if (!(p.startsWith("/") || (machines && onMachine(p))) || !p.toLowerCase().endsWith(".md")) {
      setErr(machines ? "Give the absolute path of a Markdown file (…/AGENTS.md), or <machine>:/…/AGENTS.md for one on a machine." : "Give the absolute path of a Markdown file (…/AGENTS.md).");
      return;
    }
    if (!on.includes(p)) onChange([...on, p]);
    setDraft("");
  };
  const picked = (path: string, machine: string) => {
    setBrowsing(false);
    const p = atMachine(path, machine);
    if (!on.includes(p)) onChange([...on, p]);
  };
  return (
    <div className="agents-md-list" data-testid={testid}>
      {all.length === 0 && <span className="muted small">No AGENTS.md found: add one by path.</span>}
      {all.map((f) => (
        <label key={f.path} className="agents-md-row" title={f.path}>
          <input type="checkbox" checked={on.includes(f.path)} disabled={busy} onChange={() => toggle(f.path)} data-testid={`${testid}-file`} data-path={f.path} />
          <span className="mono small agents-md-path">{f.path}</span>
          <span className={`muted small${"missing" in f && f.missing ? " warn" : ""}`}>· {"missing" in f && f.missing ? "not found now" : f.source}{f.native ? " (loaded by the CLI)" : ""}</span>
        </label>
      ))}
      <div className="agentsys-ref-add">
        <input value={draft} onChange={(e) => { setDraft(e.target.value); setErr(null); }} placeholder="/path/to/AGENTS.md" className="mono" disabled={busy}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} data-testid={`${testid}-input`} />
        <button className="btn small" onClick={add} disabled={!draft.trim() || busy} data-testid={`${testid}-add`}>Add</button>
        {machines && <button className="btn small" onClick={() => setBrowsing(true)} disabled={busy} data-testid={`${testid}-browse`}
          title="Pick an AGENTS.md (or any Markdown file) on this server or on a machine">Browse…</button>}
        {chosen !== null && <button className="link-btn small" onClick={() => onChange(null)} disabled={busy} data-testid={`${testid}-reset`}
          title="Give the files the agent CLI loads by itself">default</button>}
      </div>
      {(err || error) && <span className="small warn" data-testid={`${testid}-error`}>{err || error}</span>}
      {browsing && machines && (
        <FolderPicker title="Add an AGENTS.md file" hint="Open folders, then click the file (AGENTS.md, CLAUDE.md or another Markdown file)."
          machines={machines} file={{ what: "Markdown file", match: (n) => /\.md$/i.test(n) }} confirmLabel="Add this file"
          onChoose={picked} onClose={() => setBrowsing(false)} />
      )}
    </div>
  );
}

interface Choice { supported: boolean; files: AgentsMdFile[]; chosen: string[] | null; working_folder: string | null }

/**
 * The AGENTS.md files of this chat (or of the discussions of a wiki page). Until some are chosen the agent loads what
 * its CLI finds; once chosen it gets exactly those, and the CLI's own lookup is turned off.
 */
export default function AgentsMdChip({ workspace, docId }: { workspace: string | null; docId: string }) {
  const [data, setData] = useState<Choice | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!workspace) return;
    let alive = true;
    getIn<Choice>(workspace, `/agents-md?doc_id=${encodeURIComponent(docId)}`)
      .then((r) => { if (alive) setData(r); })
      .catch(() => { if (alive) setData(null); });
    return () => { alive = false; };
  }, [workspace, docId, open]);
  if (!data?.supported) return null;
  const on = ticked(data.files, data.chosen);
  const save = async (next: string[] | null) => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api<{ chosen: string[] | null }>("PUT", "/agents-md", { doc_id: docId, files: next }, { workspace });
      const known = new Set(data.files.map((f) => f.path));
      setData({ ...data, chosen: r.chosen, files: [...data.files, ...(r.chosen ?? []).filter((p) => !known.has(p)).map((p) => ({ path: p, source: "added", native: false }))] });
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="skills-chip-wrap">
      <button className={`chip chip-btn${data.chosen !== null ? " chip-on" : ""}`} onClick={() => setOpen(!open)} data-testid="agents-md-chip"
        title={data.chosen === null ? "AGENTS.md: the agent loads what its CLI finds. Click to choose." : "AGENTS.md: the agent gets only the files chosen here"}>
        {on.length} AGENTS.md{data.chosen === null ? "" : " ✓"}
      </button>
      {open && (
        <div className="skills-pop" data-testid="agents-md-pop" onClick={(e) => e.stopPropagation()}>
          <div className="row nowrap"><b>AGENTS.md files for this chat</b><span className="spacer" /><button className="icon-btn small" onClick={() => setOpen(false)}>×</button></div>
          <span className="muted small">
            {data.chosen === null
              ? "Now: what the agent CLI loads by itself (ticked). Tick or untick to choose: the agent then gets only the ticked files, in this order, and its CLI's own lookup is turned off."
              : "The agent gets only the ticked files, in this order; its CLI's own AGENTS.md lookup is off. \"default\" goes back to what the CLI loads by itself."}
          </span>
          <AgentsMdList files={data.files} chosen={data.chosen} onChange={(n) => void save(n)} busy={busy} error={err} testid="agents-md" />
        </div>
      )}
    </span>
  );
}
