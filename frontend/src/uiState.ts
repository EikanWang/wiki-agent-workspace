import { useEffect, useState } from "react";
import { api, ApiError, getCsrf } from "./api";

/**
 * The layout (folded panels, their sizes, `waw.prefs`) belongs to the account, not to one browser: these
 * localStorage keys are mirrored to the server (`/ui-state`, per login identity). The account's copy is loaded
 * into localStorage before App renders (and again after a sign-in, remounting App), so every reader just reads
 * localStorage; writers use `uiSet`, which also queues the change for the server (debounced; sent with keepalive
 * when the page goes away). Changes not confirmed by the server yet are kept in `waw.uiState.unsent`, so a reload
 * right after a change, or a server that could not be reached, loses nothing.
 */
const KEEP = new Set([
  "local.editorFolded", "machine.mainFolded", "dev.mainFolded", "dev.bottomOpen", "dev.bottomHeight", "dev.logFolded", "pr.mainFolded",
  "mon.stageFolded", "insights.mainFolded", "insights.discOpen", "insights.discMode", "insights.discWidth",
  "todos.mainFolded", "todos.discOpen", "todos.discMode", "todos.discWidth",
  "chat.sideOpen", "chat.sideMode", "chat.sideWidth", "conversations.filters",
]);
const EXACT = new Set([
  "waw.prefs", "waw.mon.list", "waw.insights.folded", "waw.insights.years", "waw.dev.myprs.open", "waw.dev.myprs.folded",
  "waw.reviews.collapsed", "waw.monitors.open",
]);
const UNSENT = "waw.uiState.unsent";
const DEBOUNCE_MS = 500;

export function isSynced(key: string): boolean {
  return key.startsWith("waw.pane.") || EXACT.has(key) || (key.startsWith("waw.keep.") && KEEP.has(key.slice(9)));
}

type Changes = Record<string, string | null>;

function unsent(): Changes {
  try {
    const v = JSON.parse(localStorage.getItem(UNSENT) || "{}");
    return v && typeof v === "object" ? (v as Changes) : {};
  } catch {
    return {};
  }
}

function saveUnsent(c: Changes): void {
  try {
    if (Object.keys(c).length) localStorage.setItem(UNSENT, JSON.stringify(c));
    else localStorage.removeItem(UNSENT);
  } catch {
    /* ignore quota errors */
  }
}

let ready = false; // the account's layout is loaded: changes go to the server
let sending = false;
let timer: number | undefined;

function schedule(delay = DEBOUNCE_MS): void {
  if (!ready) return;
  window.clearTimeout(timer);
  timer = window.setTimeout(() => void flush(), delay);
}

async function flush(closing = false): Promise<void> {
  if (!ready) return;
  const changes = unsent();
  if (!Object.keys(changes).length) return;
  if (!closing && (sending || !getCsrf())) {
    schedule(sending ? DEBOUNCE_MS : 2000); // one write at a time (so they arrive in order); none before the session's CSRF token is known
    return;
  }
  sending = true;
  const sent = () => {
    const now = unsent();
    for (const [k, v] of Object.entries(changes)) if (now[k] === v) delete now[k];
    saveUnsent(now);
  };
  try {
    await api("PUT", "/ui-state", { state: changes }, { workspace: null, keepalive: closing });
    sent();
  } catch (e) {
    const status = (e as ApiError).status;
    if (status === 400 || status === 413) sent(); // refused: sending it again would not help
    else if (status !== 401 && status !== 403) schedule(5000); // e.g. the server restarting: again later
  } finally {
    sending = false;
  }
}

if (typeof window !== "undefined") window.addEventListener("pagehide", () => void flush(true));

/** Send the changes not saved on the server yet now (before signing out). */
export async function flushUiState(): Promise<void> {
  window.clearTimeout(timer);
  await flush(true);
}

/** Write a localStorage key (null removes it); a layout key is also saved for the account on the server. */
export function uiSet(key: string, raw: string | null): void {
  if (isSynced(key) && localStorage.getItem(key) !== raw) {
    saveUnsent({ ...unsent(), [key]: raw });
    schedule();
  }
  if (raw === null) localStorage.removeItem(key);
  else localStorage.setItem(key, raw);
}

function syncedLocalKeys(): string[] {
  const keys: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k && isSynced(k)) keys.push(k);
  }
  return keys;
}

/** Load the account's layout into localStorage. The account's copy wins over this browser's, except for changes
 * made here that the server has not confirmed; an account without one takes this browser's layout. */
async function hydrate(timeoutMs: number): Promise<void> {
  ready = false;
  let state: Record<string, unknown>;
  try {
    state = (await api<{ state: Record<string, unknown> }>("GET", "/ui-state", undefined, { workspace: null, timeoutMs })).state ?? {};
  } catch (e) {
    // not signed in: nothing to load yet (loaded after the sign-in); server slow or unreachable: this browser's layout
    if ((e as ApiError).status !== 401) {
      ready = true;
      schedule();
    }
    return;
  }
  const pending = unsent();
  const server = Object.entries(state).filter((e): e is [string, string] => isSynced(e[0]) && typeof e[1] === "string");
  try {
    if (!server.length) {
      for (const k of syncedLocalKeys()) pending[k] = localStorage.getItem(k);
    } else {
      const known = new Set(server.map(([k]) => k));
      for (const k of syncedLocalKeys()) if (!known.has(k) && !(k in pending)) localStorage.removeItem(k);
      for (const [k, v] of server) if (!(k in pending)) localStorage.setItem(k, v);
    }
  } catch {
    /* ignore quota errors */
  }
  saveUnsent(pending);
  ready = true;
  schedule(0);
}

let generation: number | null = null;
const listeners = new Set<() => void>();

/** Load the account's layout, then (re)render App: at start (waits at most `timeoutMs` for the server) and after a sign-in. */
export async function loadUiState(timeoutMs = 1500): Promise<void> {
  await hydrate(timeoutMs);
  generation = (generation ?? -1) + 1;
  listeners.forEach((f) => f());
}

/** null until the layout is loaded; then a number that changes when App should be rendered afresh. */
export function useUiStateGeneration(): number | null {
  const [g, setG] = useState(generation);
  useEffect(() => {
    const f = () => setG(generation);
    listeners.add(f);
    f();
    return () => void listeners.delete(f);
  }, []);
  return g;
}
