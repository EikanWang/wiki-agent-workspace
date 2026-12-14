import { useEffect, useState } from "react";
import { api, ApiError, getIn } from "../api";

interface Skill { name: string; description: string; path: string; folder: string; own: boolean; ticked: boolean }
interface Listing { supported: boolean; skills: Skill[]; chosen: string[] | null }

/**
 * The skills an agent turn of this chat (or of a wiki page's discussions) gets. By default those of its own folders
 * (the folder or file it is about and its project, the window's folder, its reference folders); those of the other
 * open and connected folders are listed unticked. Ticking or unticking saves the choice for this chat; "default" goes
 * back. Without a chat (or where it can't be chosen) the list is read-only.
 */
export default function SkillsChip({ workspace, docId }: { workspace: string | null; docId?: string | null }) {
  const [data, setData] = useState<Listing | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!workspace) return;
    let alive = true;
    getIn<Listing>(workspace, `/agent-skills${docId ? `?doc_id=${encodeURIComponent(docId)}` : ""}`)
      .then((r) => { if (alive) setData(r); })
      .catch(() => { if (alive) setData(null); });
    return () => { alive = false; };
  }, [workspace, docId, open]);
  if (!data) return null;
  const skills = data.skills;
  const on = skills.filter((s) => s.ticked).map((s) => s.path);
  const editable = data.supported && !!docId;
  const save = async (next: string[] | null) => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api<Listing>("PUT", "/agent-skills", { doc_id: docId, paths: next }, { workspace }));
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const toggle = (p: string) => void save(on.includes(p) ? on.filter((x) => x !== p) : [...on, p]);
  const row = (s: Skill) => (
    <label key={s.path} className="agents-md-row small" title={s.path}>
      {editable && <input type="checkbox" checked={s.ticked} disabled={busy} onChange={() => toggle(s.path)} data-testid="skills-item" data-path={s.path} />}
      <span><b>{s.name}</b> <span className="muted">— {s.description || "no description"}</span> <span className="muted mono">{s.folder.split("/").pop()}</span></span>
    </label>
  );
  const own = skills.filter((s) => s.own);
  const other = skills.filter((s) => !s.own);
  return (
    <span className="skills-chip-wrap">
      <button className={`chip chip-btn${data.chosen !== null ? " chip-on" : ""}`} onClick={() => setOpen(!open)} data-testid="skills-chip"
        title={data.chosen === null ? "Skills the agent gets: those of this chat's own folders. Click to choose." : "Skills the agent gets: those chosen for this chat"}>
        {on.length} skill{on.length === 1 ? "" : "s"}{data.chosen === null ? "" : " ✓"}
      </button>
      {open && (
        <div className="skills-pop" data-testid="skills-list" onClick={(e) => e.stopPropagation()}>
          <div className="row nowrap"><b>{editable ? "Skills for this chat" : "Skills loaded for the agent"}</b><span className="spacer" />
            {editable && data.chosen !== null && <button className="link-btn small" onClick={() => void save(null)} disabled={busy} data-testid="skills-reset"
              title="Only the skills of this chat's own folders">default</button>}
            <button className="icon-btn small" onClick={() => setOpen(false)}>×</button></div>
          {editable && <span className="muted small">
            {data.chosen === null
              ? "Now: the skills of this chat's own folders (ticked). Tick or untick to choose: the agent then gets only the ticked skills, and those of its own folders you untick are turned off for it."
              : "The agent gets only the ticked skills. \"default\" goes back to those of this chat's own folders."}
          </span>}
          {skills.length === 0 && <div className="muted small">None in the connected folders (<code>.opencode/skills</code>, <code>.claude/skills</code>, <code>.agents/skills</code>, <code>.codex/skills</code>).</div>}
          {own.length > 0 && other.length > 0 && <div className="muted small"><b>This chat's folders</b></div>}
          {own.map(row)}
          {other.length > 0 && <div className="muted small"><b>Other open and connected folders</b></div>}
          {other.map(row)}
          {err && <span className="small warn" data-testid="skills-error">{err}</span>}
        </div>
      )}
    </span>
  );
}
