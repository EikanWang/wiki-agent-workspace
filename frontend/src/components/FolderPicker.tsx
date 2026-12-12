import { useEffect, useRef, useState } from "react";
import { ApiError, WorkspaceInfo, get } from "../api";
import { FileIcon } from "./FileIcon";

export interface DirListing {
  path: string;
  parent: string | null;
  is_git: boolean;
  open_as: string | null;
  entries: { name: string; path: string; is_git: boolean }[];
  /** (asked with files=true) the folder's files */
  files?: { name: string; path: string }[];
}

/** Clickable path segments: /local_disk › eikan › rel */
export function Breadcrumbs({ path, onGo }: { path: string; onGo: (p: string) => void }) {
  const parts = path.split("/").filter(Boolean);
  return (
    <div className="breadcrumbs small" data-testid="folder-breadcrumbs">
      <button className="link-btn" onClick={() => onGo("/")} title="/">/</button>
      {parts.map((p, i) => {
        const to = "/" + parts.slice(0, i + 1).join("/");
        return (
          <span key={to}>
            {i > 0 && <span className="muted"> › </span>}
            <button className="link-btn" onClick={() => onGo(to)} title={to}>{p}</button>
          </span>
        );
      })}
    </div>
  );
}

/** Quick places: home, the file system root, and the folders open in this window (and where they live). */
export function Places({ onGo, remote = false }: { onGo: (p: string) => void; remote?: boolean }) {
  const [roots, setRoots] = useState<{ name: string; root: string }[]>([]);
  useEffect(() => {
    if (remote) return;  // (the open folders live on this server)
    get<{ workspaces: WorkspaceInfo[] }>("/workspaces").then((r) => setRoots(r.workspaces.filter((w) => w.available).map((w) => ({ name: w.name, root: w.root })))).catch(() => undefined);
  }, [remote]);
  const parents = [...new Set(roots.map((r) => r.root.replace(/\/[^/]+\/?$/, "") || "/"))].filter((p) => !roots.some((r) => r.root === p));
  return (
    <div className="places small" data-testid="folder-places">
      <span className="muted">Go to:</span>
      <button className="chip-btn" onClick={() => onGo("~")} data-testid="place-home">~ home</button>
      <button className="chip-btn" onClick={() => onGo("/")}>/</button>
      {roots.map((r) => <button key={r.root} className="chip-btn" onClick={() => onGo(r.root)} title={r.root}>{r.name}</button>)}
      {parents.map((p) => <button key={p} className="chip-btn" onClick={() => onGo(p)} title={p}>{p.split("/").filter(Boolean).pop() ?? "/"}/</button>)}
    </div>
  );
}

/**
 * Browse the server's file system and choose a folder (used for reference folders, a repository's local checkout,
 * …). Click a folder to enter it; "Choose" takes the folder shown. `requireGit`: only Git checkouts can be chosen.
 * `machine`: browse that machine's file system instead (over ssh); `machines`: the machines one may switch to (this
 * server first). `file`: choose a file instead (those whose name `match`es are listed; click one, then "Choose").
 * `onChoose` gets the path and the machine it is on ("local": this server).
 */
export default function FolderPicker({ title, hint, start, requireGit = false, confirmLabel = "Choose this folder", machine, machines, file, onChoose, onClose }: {
  title: string;
  hint?: string;
  start?: string;
  requireGit?: boolean;
  confirmLabel?: string;
  machine?: string;
  machines?: string[];
  file?: { what: string; match: (name: string) => boolean };
  onChoose: (path: string, machine: string) => void;
  onClose: () => void;
}) {
  const [where, setWhere] = useState(machine || "local");
  const [picked, setPicked] = useState<string | null>(null);
  const [path, setPath] = useState(start || "~");
  const [typed, setTyped] = useState(start || "");  // (empty at home: placeholder; Enter on it goes home)
  const [listing, setListing] = useState<DirListing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState(false);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const edited = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  // the listing shown may update the path box when a folder was asked for (Go, a click); a listing that comes by
  // itself (the fallback to home) does not touch the box while you are in it (it would mix with what you type)
  const asked = useRef(false);  // (the start folder's listing was not asked for: it must not overwrite what you type)
  const go = (p: string) => {
    edited.current = false;
    asked.current = true;
    if (p !== path) setLoading(true); // at once: "Choose" must not take the folder still shown while the new one loads
    setFilter("");
    setPicked(null);
    setPath(p);
  };
  const switchTo = (m: string) => {
    if (m === where) return;
    edited.current = false;
    asked.current = true;
    setLoading(true);
    setListing(null);
    setError(null);
    setFilter("");
    setPicked(null);
    setWhere(m);
    setPath("~");
  };
  useEffect(() => {
    let alive = true;
    setLoading(true);
    const base = where !== "local" ? `/machines/${encodeURIComponent(where)}/fs/dirs` : "/fs/dirs";
    get<DirListing>(`${base}?path=${encodeURIComponent(path)}&hidden=${hidden}${file ? "&files=true" : ""}`)
      .then((l) => {
        if (!alive) return;
        setListing(l);
        // only a folder you went to (Go, Enter, a click) is written into the box — never the first listing, which can
        // arrive while you type and would mix with it ("Selected:" and the breadcrumbs show where you are)
        if (asked.current && !edited.current) setTyped(l.path);
        asked.current = false;
        setError(null);
      })
      .catch((e) => {
        if (!alive) return;
        setError((e as ApiError).message);
        // a start path that is gone: begin at home instead (unless another folder was asked for meanwhile)
        if (!listing && path !== "~") setPath((cur) => { if (cur === path) asked.current = false; return cur === path ? "~" : cur; });
      })
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, hidden, where]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const shown = (name: string) => !filter || name.toLowerCase().includes(filter.toLowerCase());
  const entries = (listing?.entries ?? []).filter((e) => shown(e.name));
  const fileEntries = file ? (listing?.files ?? []).filter((f) => file.match(f.name) && shown(f.name)) : [];
  // a folder that could not be listed is not chosen: "Choose" takes only the folder shown, after a successful listing
  const remote = where !== "local";
  const ok = !!listing && !loading && !error && (file ? !!picked : !requireGit || listing.is_git);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal folder-picker" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={title} data-testid="folder-picker">
        <div className="modal-head">
          <span>{title}</span>
          <button className="icon-btn" onClick={onClose} aria-label="Close">×</button>
        </div>
        {hint && <div className="muted small">{hint} You are browsing {remote ? `the file system of ${where}` : "the server's file system"}.</div>}
        {!!machines?.length && (
          <label className="small row nowrap">Browse
            <select value={where} onChange={(e) => switchTo(e.target.value)} data-testid="folder-picker-machine">
              <option value="local">this server</option>
              {machines.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          </label>
        )}
        <Places onGo={go} remote={remote} />
        <div className="row">
          <input ref={input} className="path-input" value={typed} onChange={(e) => { edited.current = true; setTyped(e.target.value); }} onKeyDown={(e) => { if (e.key === "Enter") go(e.currentTarget.value.trim() || "~"); }}
            placeholder="/absolute/path (Enter to open)" data-testid="folder-picker-path" />
          <button className="btn small" onClick={() => go(typed.trim() || "~")}>Go</button>
          <label className="small"><input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} /> hidden</label>
        </div>
        {listing && <Breadcrumbs path={listing.path} onGo={go} />}
        <input className="dir-filter" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={file ? "Filter the folders and files shown…" : "Filter the folders shown…"} data-testid="folder-picker-filter" />
        <div className="dir-list" data-testid="folder-picker-list">
          {listing?.parent && <button className="list-item" onClick={() => go(listing.parent!)} data-testid="folder-picker-up"><span>‹ ..</span></button>}
          {entries.map((e) => (
            <button key={e.path} className="list-item" onClick={() => go(e.path)} data-testid="folder-picker-entry" data-name={e.name}>
              <span className="dir-entry"><FileIcon item={{ type: "dir", kind: "dir" }} /> {e.name}</span>
              {e.is_git && <span className="git-badge clean">git</span>}
            </button>
          ))}
          {fileEntries.map((f) => (
            <button key={f.path} className={`list-item${picked === f.path ? " selected" : ""}`} onClick={() => setPicked(f.path)}
              onDoubleClick={() => onChoose(f.path, where)} data-testid="folder-picker-file" data-name={f.name}>
              <span className="dir-entry"><FileIcon item={{ type: "file", kind: /\.md$/i.test(f.name) ? "markdown" : "file" }} /> {f.name}</span>
            </button>
          ))}
          {listing && entries.length === 0 && fileEntries.length === 0 && (
            <div className="muted small pad">{filter ? "Nothing matches." : file ? `No subfolders and no ${file.what} here.` : "No subfolders."}</div>
          )}
          {loading && !listing && <div className="muted small pad">Loading…</div>}
        </div>
        {listing && (file ? (
          <div className="small" data-testid="folder-picker-selected">
            {picked ? <>Selected: <code>{picked}</code>{remote ? ` on ${where}` : ""}</> : <span className="muted">Click a {file.what} to select it.</span>}
          </div>
        ) : (
          <div className="small" data-testid="folder-picker-selected">
            Selected: <code>{listing.path}</code>{listing.is_git ? " · Git repository" : requireGit ? " · not a Git checkout — open the checkout's top folder" : ""}
          </div>
        ))}
        {error && <div className="error-text small" role="alert">{error}</div>}
        <div className="row">
          <span className="spacer" />
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!ok} onClick={() => { if (file) { if (picked) onChoose(picked, where); } else if (listing) onChoose(listing.path, where); }} data-testid="folder-picker-choose">{confirmLabel}</button>
        </div>
      </div>
    </div>
  );
}
