import { useSyncExternalStore } from "react";
import { ApiError, getCsrf, getWorkspace, post } from "./api";
import { chooseAction } from "./components/Confirm";

/**
 * Uploads from the browser's machine into a folder: of the wiki tree, of Local files, or of a PR Development worktree.
 * Files are picked (several, or a whole folder) or dropped (files and folders). A batch asks once what to do with
 * names that already exist there (replace, keep both, skip); each file then goes in its own request, with progress.
 */
export interface UploadTarget {
  target: "wiki" | "local" | "dev";
  /** the folder: wiki-relative, absolute (or machine:/path) for Local files, worktree-relative for a dev workspace */
  dir: string;
  devId?: string;
  /** the wiki folder (X-Workspace) the wiki path is in */
  workspace?: string | null;
  /** how the folder is named to the user */
  label: string;
}
export interface Picked { file: File; rel: string }
export interface UploadResult { done: string[]; skipped: string[]; failed: { rel: string; error: string }[]; cancelled: boolean }

// ---------------------------------------------------------------- what was picked or dropped

/** Files of an <input type=file> (a folder picked with webkitdirectory keeps its sub-paths). */
export function filesFromInput(list: FileList | null): Picked[] {
  return [...(list ?? [])].map((f) => ({ file: f, rel: (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name }));
}

/** Whether a drag carries files from the desktop (not a row of the app's own trees). */
export const dragHasFiles = (e: React.DragEvent) => [...e.dataTransfer.types].includes("Files");

/** Files dropped from the desktop, folders walked (their sub-paths kept). */
export async function filesFromDrop(dt: DataTransfer): Promise<Picked[]> {
  const entries = [...dt.items].map((i) => (i.kind === "file" ? i.webkitGetAsEntry?.() : null));
  if (!entries.some((e) => e?.isDirectory)) return [...dt.files].map((f) => ({ file: f, rel: f.name }));
  const out: Picked[] = [];
  const walk = async (entry: FileSystemEntry, prefix: string): Promise<void> => {
    if (entry.isFile) {
      const f = await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej));
      out.push({ file: f, rel: prefix + entry.name });
    } else if (entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader();
      for (;;) { // readEntries returns the entries in chunks
        const batch = await new Promise<FileSystemEntry[]>((res, rej) => reader.readEntries(res, rej));
        if (!batch.length) break;
        for (const c of batch) await walk(c, `${prefix}${entry.name}/`);
      }
    }
  };
  for (const e of entries) if (e) await walk(e, "");
  return out;
}

/** Opens the browser's file picker (several files, or one folder with everything in it). */
export function pickFiles(folder: boolean): Promise<Picked[]> {
  return new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    if (folder) (input as HTMLInputElement & { webkitdirectory: boolean }).webkitdirectory = true;
    input.style.display = "none";
    input.onchange = () => { resolve(filesFromInput(input.files)); input.remove(); };
    input.addEventListener("cancel", () => { resolve([]); input.remove(); });
    document.body.appendChild(input);
    input.click();
  });
}

// ---------------------------------------------------------------- progress (shown by <UploadHost/>)

export interface Progress { label: string; total: number; index: number; name: string; loaded: number; size: number; failed: number; done: boolean; message: string | null }
let progress: Progress | null = null;
let abortCurrent: (() => void) | null = null;
let cancelled = false;
const subs = new Set<() => void>();
const set = (p: Progress | null) => { progress = p; subs.forEach((f) => f()); };
export const useUploadProgress = () => useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => progress);
export function cancelUpload() { cancelled = true; abortCurrent?.(); }
export function dismissUpload() { if (progress?.done) set(null); }

function send(t: UploadTarget, it: Picked, onExists: string, onProgress: (n: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const q = new URLSearchParams({ target: t.target, dir: t.dir, path: it.rel, on_exists: onExists, ...(t.devId ? { dev_id: t.devId } : {}) });
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `/api/v1/uploads/file?${q}`);
    const ws = t.workspace !== undefined ? t.workspace : getWorkspace();
    if (ws) xhr.setRequestHeader("X-Workspace", ws);
    const csrf = getCsrf();
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) return resolve();
      let msg = xhr.statusText;
      try { msg = JSON.parse(xhr.responseText).error.message; } catch { /* not JSON */ }
      reject(new Error(msg || `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("the connection failed"));
    xhr.onabort = () => reject(new Error("cancelled"));
    abortCurrent = () => xhr.abort();
    xhr.send(it.file);
  });
}

/** Upload a batch into one folder; asks once about names that exist there. */
export async function uploadAll(t: UploadTarget, items: Picked[]): Promise<UploadResult> {
  const res: UploadResult = { done: [], skipped: [], failed: [], cancelled: false };
  if (!items.length) return res;
  if (progress && !progress.done) throw new ApiError(409, "BUSY", "another upload is still running", {});
  const opts = t.workspace !== undefined ? { workspace: t.workspace } : undefined;
  const check = await post<{ exists: string[]; invalid: Record<string, string>; max_size: number }>(
    "/uploads/check", { target: t.target, dir: t.dir, dev_id: t.devId, paths: items.map((i) => i.rel) }, opts);
  for (const [rel, why] of Object.entries(check.invalid)) res.failed.push({ rel, error: why });
  for (const it of items) if (it.file.size > check.max_size) res.failed.push({ rel: it.rel, error: `larger than ${Math.round(check.max_size / 2 ** 20)} MiB` });
  const bad = new Set(res.failed.map((f) => f.rel));
  let todo = items.filter((i) => !bad.has(i.rel));
  const exists = new Set(check.exists.filter((r) => !bad.has(r)));
  let onExists = "fail";
  if (exists.size && todo.length) {
    const names = [...exists].slice(0, 8).map((r) => `• ${r}`).join("\n");
    const choice = await chooseAction({
      title: exists.size === 1 ? `"${[...exists][0]}" already exists` : `${exists.size} of these already exist`,
      message: `In ${t.label}:\n${names}${exists.size > 8 ? `\n… and ${exists.size - 8} more` : ""}`,
      actions: [
        { key: "skip", label: exists.size === 1 ? "Skip it" : "Skip them", hint: "upload only the new ones" },
        { key: "keep", label: "Keep both", hint: "the uploaded copy gets \" (1)\" in its name" },
        { key: "replace", label: "Replace", danger: true, hint: "the existing files are overwritten" },
      ],
    });
    if (choice === null) return { ...res, cancelled: true };
    if (choice === "skip") { res.skipped = [...exists]; todo = todo.filter((i) => !exists.has(i.rel)); }
    else onExists = choice;
  }
  cancelled = false;
  const base: Progress = { label: t.label, total: todo.length, index: 0, name: "", loaded: 0, size: 0, failed: res.failed.length, done: false, message: null };
  for (let i = 0; i < todo.length && !cancelled; i++) {
    const it = todo[i];
    set({ ...base, index: i, name: it.rel, size: it.file.size, failed: res.failed.length });
    try {
      await send(t, it, exists.has(it.rel) ? onExists : "fail", (n) => set({ ...progress!, loaded: n }));
      res.done.push(it.rel);
    } catch (e) {
      if (cancelled) break;
      res.failed.push({ rel: it.rel, error: (e as Error).message });
    }
  }
  abortCurrent = null;
  res.cancelled = cancelled;
  const parts = [`${res.done.length} uploaded`, res.skipped.length ? `${res.skipped.length} skipped` : "", res.failed.length ? `${res.failed.length} failed` : "", res.cancelled ? "cancelled" : ""];
  set({ ...base, index: todo.length, done: true, failed: res.failed.length,
    message: `${parts.filter(Boolean).join(" · ")}${res.failed.length ? ` — ${res.failed.slice(0, 3).map((f) => `${f.rel}: ${f.error}`).join("; ")}` : ""}` });
  if (!res.failed.length && !res.cancelled) window.setTimeout(() => { if (progress?.done) set(null); }, 5000);
  return res;
}

/** A batch that could not start (e.g. the folder is gone): said where the upload results are. */
export function showUploadError(label: string, message: string) {
  set({ label, total: 0, index: 0, name: "", loaded: 0, size: 0, failed: 1, done: true, message });
}
