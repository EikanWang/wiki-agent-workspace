import { useEffect, useState } from "react";
import { ApiError, getIn } from "../api";
import { FileIcon } from "./FileIcon";

interface Listing {
  path: string;
  items: { path: string; name: string; type: "dir" | "file"; locked?: boolean }[];
  lock: { path: string } | null;
}

/**
 * Choose a folder of one of the wiki folders open in this window (where a chat is distilled into a page): pick the
 * wiki, then click folders to go in; "Choose" takes the folder shown. A locked folder cannot be chosen.
 */
export default function WikiFolderPicker({ wikis, start, onChoose, onClose }: {
  wikis: { id: string; name: string }[];
  start: { ws: string; folder: string };
  onChoose: (ws: string, folder: string) => void;
  onClose: () => void;
}) {
  const [ws, setWs] = useState(start.ws);
  const [path, setPath] = useState(start.folder);
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    getIn<Listing>(ws, `/files?path=${encodeURIComponent(path)}`)
      .then((l) => { if (alive) { setListing(l); setError(null); } })
      .catch((e) => {
        if (!alive) return;
        setError((e as ApiError).message);
        if (path) setPath(""); // a folder that is gone: the wiki's top
      })
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
  }, [ws, path]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const name = wikis.find((w) => w.id === ws)?.name ?? "wiki";
  const parts = path.split("/").filter(Boolean);
  const dirs = (listing?.items ?? []).filter((i) => i.type === "dir");
  const ok = !!listing && !loading && listing.path === path && !listing.lock;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal folder-picker" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Folder of the new page" data-testid="wiki-folder-picker">
        <div className="modal-head">
          <span>Folder of the new page</span>
          <button className="icon-btn" onClick={onClose} aria-label="Close">×</button>
        </div>
        <div className="muted small">Any wiki folder open in this window. Its locks apply, and the page is reviewed in that folder's Diff view.</div>
        <label className="small row nowrap">Wiki
          <select value={ws} onChange={(e) => { setListing(null); setPath(""); setWs(e.target.value); }} data-testid="wiki-folder-picker-wiki">
            {wikis.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        </label>
        <div className="breadcrumbs small" data-testid="wiki-folder-picker-crumbs">
          <button className="link-btn" onClick={() => setPath("")}>{name}</button>
          {parts.map((p, i) => {
            const to = parts.slice(0, i + 1).join("/");
            return <span key={to}><span className="muted"> › </span><button className="link-btn" onClick={() => setPath(to)}>{p}</button></span>;
          })}
        </div>
        <div className="dir-list" data-testid="wiki-folder-picker-list">
          {path && <button className="list-item" onClick={() => setPath(parts.slice(0, -1).join("/"))} data-testid="wiki-folder-picker-up"><span>‹ ..</span></button>}
          {dirs.map((d) => (
            <button key={d.path} className="list-item" onClick={() => setPath(d.path)} data-testid="wiki-folder-picker-entry" data-name={d.name}>
              <span className="dir-entry"><FileIcon item={{ type: "dir", kind: "dir" }} /> {d.name}</span>
              {d.locked && <span className="muted small" title="Locked: a page cannot be written here">🔒</span>}
            </button>
          ))}
          {listing && !loading && dirs.length === 0 && <div className="muted small pad">No subfolders.</div>}
          {loading && !listing && <div className="muted small pad">Loading…</div>}
        </div>
        <div className="small" data-testid="wiki-folder-picker-selected">
          Selected: <code>{name}/{path}</code>{listing?.lock ? " · locked" : ""}
        </div>
        {error && <div className="error-text small" role="alert">{error}</div>}
        <div className="row">
          <span className="spacer" />
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!ok} onClick={() => onChoose(ws, path)} data-testid="wiki-folder-picker-choose">Choose this folder</button>
        </div>
      </div>
    </div>
  );
}
