import { UploadButton, dropUpload } from "./UploadButton";
import { UploadTarget } from "../upload";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, post, put } from "../api";
import { NamedFileIcon } from "./FileIcon";
import FolderPicker from "./FolderPicker";
import { onMachine, parentOfLocal, splitLocal } from "../localPath";

interface Root { path: string; name: string; exists: boolean; machine: string | null; error?: string }
interface Item { name: string; path: string; dir: boolean; size: number; link: boolean }

/**
 * Local files: any folder or file on the server — or on a machine of the Machines view (`machine:/path`, over ssh) —
 * browsed and edited like a file manager (no wiki features). Open folders stay in the list (server-side); a file can
 * be opened by its path.
 */
export default function LocalPanel({ activePath, reveal, onOpen, onClosedFile, onChat }: {
  activePath: string | null;
  /** a folder to show (a link of an answer): unfolded down to it in the open folder that holds it, else opened */
  reveal?: { path: string; at: number } | null;
  onOpen: (path: string) => void;
  /** a file / folder was deleted or renamed: tabs under it react */
  onClosedFile: (oldPath: string, newPath: string | null) => void;
  /** chat with the agent about a folder / file */
  onChat: (path: string, kind: "folder" | "file") => void;
}) {
  const [roots, setRoots] = useState<Root[] | null>(null);
  const [dirs, setDirs] = useState<Record<string, Item[]>>({});
  const [open, setOpen] = useState<Set<string>>(() => new Set(JSON.parse(localStorage.getItem("waw.local.open") || "[]")));
  const [hidden, setHidden] = useState(() => localStorage.getItem("waw.local.hidden") === "1");
  const [pick, setPick] = useState<string | null>(null); // where a folder is being chosen: "local" or a machine
  const [machines, setMachines] = useState<string[]>([]);
  const [filePath, setFilePath] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { localStorage.setItem("waw.local.open", JSON.stringify([...open])); }, [open]);
  useEffect(() => { localStorage.setItem("waw.local.hidden", hidden ? "1" : "0"); }, [hidden]);

  const load = useCallback(async (path: string) => {
    try {
      const r = await get<{ items: Item[] }>(`/local/list?path=${encodeURIComponent(path)}&hidden=${hidden}`);
      setDirs((d) => ({ ...d, [path]: r.items }));
    } catch (e) {
      if ((e as ApiError).code === "FOLDER_NOT_FOUND") setOpen((o) => { const n = new Set(o); n.delete(path); return n; });
      else setErr((e as ApiError).message);
    }
  }, [hidden]);
  useEffect(() => {
    void get<{ machines: { name: string; kind: string }[] }>("/machines")
      .then((r) => setMachines(r.machines.filter((m) => m.kind === "machine" && m.name !== "local").map((m) => m.name))).catch(() => undefined);
  }, []);
  useEffect(() => {
    void get<{ roots: Root[] }>("/local/roots").then((r) => setRoots(r.roots)).catch((e) => setErr((e as ApiError).message));
  }, []);
  const refreshAll = useCallback(() => {
    for (const r of roots ?? []) if (open.has(r.path)) void load(r.path);
    for (const p of open) void load(p);
  }, [roots, open, load]);
  useEffect(() => { refreshAll(); }, [roots, hidden]); // eslint-disable-line react-hooks/exhaustive-deps

  const saveRoots = async (list: string[]) => {
    try {
      const r = await put<{ roots: Root[] }>("/local/roots", { roots: list });
      setRoots(r.roots);
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const addRoot = async (p: string) => {
    await saveRoots([...(roots ?? []).map((r) => r.path), p]);
    setOpen((o) => new Set(o).add(p));
    void load(p);
  };
  const toggle = (p: string) => setOpen((o) => {
    const n = new Set(o);
    if (n.has(p)) n.delete(p);
    else { n.add(p); void load(p); }
    return n;
  });
  const parentOf = parentOfLocal;
  const [shown, setShown] = useState<string | null>(null);
  const revealed = useRef(0);
  useEffect(() => {
    if (!reveal || !roots || revealed.current === reveal.at) return;
    revealed.current = reveal.at;
    const p = reveal.path;
    const under = (r: string) => p === r || p.startsWith(r.endsWith("/") ? r : `${r}/`);
    const root = roots.filter((r) => r.exists && under(r.path)).sort((a, b) => b.path.length - a.path.length)[0];
    setShown(p);
    if (!root) { void addRoot(p); return; }
    const chain: string[] = [];
    for (let d = p; d !== root.path && d.length > root.path.length; d = parentOf(d)) chain.unshift(d);
    chain.unshift(root.path);
    setOpen((o) => { const n = new Set(o); chain.forEach((d) => n.add(d)); return n; });
    for (const d of chain) void load(d);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reveal, roots]);
  useEffect(() => {
    if (!shown) return;
    const row = document.querySelector(`.local-panel [data-path="${CSS.escape(shown)}"]`);
    if (row) row.scrollIntoView({ block: "nearest" });
  }, [shown, dirs, roots]);
  const create = async (dir: string, kind: "file" | "dir") => {
    const name = window.prompt(kind === "file" ? `New file in ${dir}:` : `New folder in ${dir}:`);
    if (!name?.trim()) return;
    const p = `${dir.replace(/\/$/, "")}/${name.trim()}`;
    try {
      if (kind === "file") await put("/local/file", { path: p, text: "", create: true });
      else await post("/local/mkdir", { path: p });
      setOpen((o) => new Set(o).add(dir));
      await load(dir);
      if (kind === "file") onOpen(p);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const uploadTarget = (dir: string): UploadTarget => ({ target: "local", dir, label: dir });
  const afterUpload = (dir: string) => () => { setOpen((o) => new Set(o).add(dir)); void load(dir); };
  const drop = (dir: string) => dropUpload(() => uploadTarget(dir), afterUpload(dir), setErr);
  const rename = async (it: Item) => {
    const to = window.prompt(splitLocal(it.path).machine ? "Rename / move to (machine:/absolute/path, on the same machine):" : "Rename / move to (absolute path):", it.path);
    if (!to?.trim() || to.trim() === it.path) return;
    try {
      await post("/local/rename", { path: it.path, new_path: to.trim() });
      onClosedFile(it.path, to.trim());
      await load(parentOf(it.path));
      if (parentOf(to.trim()) !== parentOf(it.path)) void load(parentOf(to.trim()));
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const remove = async (it: Item) => {
    if (!window.confirm(`Delete ${it.path}${it.dir ? " and everything in it" : ""}? This cannot be undone.`)) return;
    try {
      await post("/local/delete", { path: it.path });
      onClosedFile(it.path, null);
      await load(parentOf(it.path));
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  const render = (dir: string, depth: number): React.ReactNode => {
    const items = dirs[dir];
    if (!items) return <div className="muted small local-row" style={{ paddingLeft: depth * 12 + 20 }}>Loading…</div>;
    if (!items.length) return <div className="muted small local-row" style={{ paddingLeft: depth * 12 + 20 }}>(empty)</div>;
    return items.map((it) => (
      <div key={it.path}>
        <div className={`local-row ${it.path === activePath || it.path === shown ? "selected" : ""}`} style={{ paddingLeft: depth * 12 + 6 }} title={it.path}
          onClick={() => (it.dir ? toggle(it.path) : onOpen(it.path))} data-testid="local-item" data-path={it.path} {...drop(it.dir ? it.path : parentOf(it.path))}>
          <span className="local-twisty">{it.dir ? (open.has(it.path) ? "▾" : "▸") : ""}</span>
          <NamedFileIcon name={it.name} dir={it.dir} link={it.link} open={it.dir && open.has(it.path)} />
          <span className="local-name">{it.name}</span>
          <span className="local-actions">
            <button className="icon-btn small" title={`Chat with the agent about this ${it.dir ? "folder" : "file"}`} onClick={(e) => { e.stopPropagation(); onChat(it.path, it.dir ? "folder" : "file"); }} data-testid="local-chat-item">💬</button>
            {it.dir && <button className="icon-btn small" title="New file" onClick={(e) => { e.stopPropagation(); void create(it.path, "file"); }}>+</button>}
            {it.dir && <UploadButton target={() => uploadTarget(it.path)} after={afterUpload(it.path)} onError={setErr} testId="local-upload" />}
            <button className="icon-btn small" title="Rename / move" onClick={(e) => { e.stopPropagation(); void rename(it); }}>✎</button>
            <button className="icon-btn small" title="Delete" onClick={(e) => { e.stopPropagation(); void remove(it); }} data-testid="local-delete">🗑</button>
          </span>
        </div>
        {it.dir && open.has(it.path) && render(it.path, depth + 1)}
      </div>
    ));
  };
  return (
    <div className="local-panel" data-testid="local-panel">
      <div className="local-head">
        <b>Local files</b>
        <span className="spacer" />
        <button className="icon-btn small" title="Open a folder of this server" onClick={() => setPick("local")} data-testid="local-open-folder">📂</button>
        {machines.length > 0 && (
          <select className="local-machine-pick small" value="" title="Open a folder on a machine (Machines view), over ssh"
            onChange={(e) => { if (e.target.value) setPick(e.target.value); }} data-testid="local-open-remote">
            <option value="">🖥</option>
            {machines.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        )}
        <button className={`icon-btn small ${hidden ? "on" : ""}`} title={hidden ? "Hide hidden files" : "Show hidden files"} onClick={() => setHidden(!hidden)}>.*</button>
        <button className="icon-btn small" title="Refresh" onClick={refreshAll}>↻</button>
      </div>
      <form className="local-file-open" onSubmit={(e) => { e.preventDefault(); if (filePath.trim()) { onOpen(filePath.trim()); setFilePath(""); } }}>
        <input value={filePath} onChange={(e) => setFilePath(e.target.value)} placeholder={machines.length ? "Open a file: /path or machine:/path" : "Open a file: /absolute/path"} className="mono" data-testid="local-open-file" />
      </form>
      {err && <div className="error-text small local-pad">{err} <button className="icon-btn small" onClick={() => setErr(null)}>×</button></div>}
      <div className="local-tree">
        {roots?.length === 0 && (
          <div className="muted small local-pad">
            Browse and edit any folder or file on the server — or on one of your machines — like a file manager. 💬 on a folder or file chats with the agent about it.
            <div className="row"><button className="btn small primary" onClick={() => setPick("local")} data-testid="local-open-folder-empty">Open a folder…</button>
              {machines.map((m) => <button key={m} className="btn small" onClick={() => setPick(m)} data-testid="local-open-remote-empty" data-machine={m}>Open a folder on {m}…</button>)}</div>
          </div>
        )}
        {roots?.map((r) => (
          <div key={r.path}>
            <div className={`local-row root ${r.path === shown ? "selected" : ""}`} onClick={() => toggle(r.path)} title={r.error ? `${r.path}\n${r.error}` : r.path} data-testid="local-root" data-path={r.path} {...(r.exists ? drop(r.path) : {})}>
              <span className="local-twisty">{open.has(r.path) ? "▾" : "▸"}</span>
              <b className="local-name">{r.name}</b>
              {r.machine && <span className="chip local-machine" title={`on the machine ${r.machine} (over ssh)`} data-testid="local-root-machine">{r.machine}</span>}
              {!r.exists && <span className="warn small" data-testid="local-root-missing"> {r.error ? "unreachable" : "missing"}</span>}
              <span className="local-actions">
                {r.exists && <button className="icon-btn small" title="Chat with the agent about this folder" onClick={(e) => { e.stopPropagation(); onChat(r.path, "folder"); }} data-testid="local-chat-root">💬</button>}
                <button className="icon-btn small" title="New file" onClick={(e) => { e.stopPropagation(); void create(r.path, "file"); }} data-testid="local-new-file">+</button>
                <button className="icon-btn small" title="New folder" onClick={(e) => { e.stopPropagation(); void create(r.path, "dir"); }}>⊞</button>
                {r.exists && <UploadButton target={() => uploadTarget(r.path)} after={afterUpload(r.path)} onError={setErr} testId="local-upload-root" />}
                <button className="icon-btn small" title="Close this folder (nothing is deleted)" onClick={(e) => { e.stopPropagation(); void saveRoots((roots ?? []).filter((x) => x.path !== r.path).map((x) => x.path)); }} data-testid="local-close-root">✕</button>
              </span>
            </div>
            {open.has(r.path) && r.exists && render(r.path, 1)}
          </div>
        ))}
      </div>
      {pick && (
        <FolderPicker title={pick === "local" ? "Open a folder" : `Open a folder on ${pick}`} hint="Browse and edit its files (no wiki features)." confirmLabel="Open this folder"
          machine={pick === "local" ? undefined : pick}
          onClose={() => setPick(null)} onChoose={(p) => { const m = pick === "local" ? null : pick; setPick(null); void addRoot(onMachine(m, p)); }} />
      )}
    </div>
  );
}
