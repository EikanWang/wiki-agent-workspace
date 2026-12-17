/* The library's AGENTS.md files (backend workflows/library.py, /library/agents-md), read once and shared by every
   picker and the Library: a new file or revision made anywhere is announced to all of them, which read the list again. */
import { useEffect, useState } from "react";
import { get, post } from "../api";

export interface LibAgentsMdUse { workflow: string; revision: number; head: boolean; where: string }
export interface LibAgentsMdRev {
  ref: string; name: string; revision: number; text: string; sha256: string; description?: string; createdAt?: string;
  origin?: { path: string; sha256: string }; created?: boolean; callers?: LibAgentsMdUse[]; historical?: LibAgentsMdUse[];
}
export interface LibAgentsMdFile { name: string; revisions: LibAgentsMdRev[] }
export interface NewAgentsMd { name: string; text: string; description?: string; origin?: { path: string; sha256: string }; create?: boolean; base?: number }

let cache: Promise<LibAgentsMdFile[]> | null = null;
const subscribers = new Set<() => void>();

export function loadAgentsMd(): Promise<LibAgentsMdFile[]> {
  if (!cache) {
    const p = get<{ files: LibAgentsMdFile[] }>("/library/agents-md").then((r) => r.files);
    cache = p;
    p.catch(() => { if (cache === p) cache = null; });
  }
  return cache;
}

/** The list changed (or may have): every subscriber reads it again. */
export function agentsMdChanged() {
  cache = null;
  for (const f of [...subscribers]) f();
}

/** A new file (`create`) or the next revision of one (`base`: the revision it revises); announced to every reader. */
export async function addAgentsMd(body: NewAgentsMd): Promise<LibAgentsMdRev> {
  const r = await post<LibAgentsMdRev>("/library/agents-md", body);
  agentsMdChanged();
  return r;
}

export const importHostFile = (path: string) => post<{ text: string; origin: { path: string; sha256: string } }>("/library/agents-md/import", { path });

/** A name for a file imported from `path`: its parent folder's, made a valid library name. */
export const nameFromPath = (path: string) => {
  const base = path.split("/").filter(Boolean).slice(-2, -1)[0] ?? "agents";
  return (base.toLowerCase().replace(/[^a-z0-9_.-]/g, "-").replace(/^[^a-z]+/, "") || "agents").slice(0, 60);
};

export function useAgentsMdLibrary(on = true): { files: LibAgentsMdFile[]; error: string | null; reload: () => void } {
  const [files, setFiles] = useState<LibAgentsMdFile[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!on) return;
    const bump = () => setN((x) => x + 1);
    subscribers.add(bump);
    return () => { subscribers.delete(bump); };
  }, [on]);
  useEffect(() => {
    if (!on) return;
    let alive = true;
    loadAgentsMd().then((f) => { if (alive) { setFiles(f); setError(null); } })
      .catch((e) => { if (alive) setError(String((e as Error)?.message ?? e)); });
    return () => { alive = false; };
  }, [on, n]);
  return { files, error, reload: agentsMdChanged };
}
