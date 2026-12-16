import { useCallback, useEffect, useRef, useState } from "react";
import { isSynced, uiSet } from "./uiState";
import { tabGet, tabSet } from "./tabState";

/**
 * Small UI state that survives a reload or closing the browser (localStorage): which sub-tab is shown, where a
 * long view was scrolled, text typed but not sent yet. Keys start with `waw.keep.`; old entries are pruned, except
 * the layout's (folds and sizes: kept for the account, see uiState.ts). Other keys are also kept per browser tab
 * (tabState.ts): a reload shows what this tab showed, even if another tab changed it since.
 */
const PREFIX = "waw.keep.";
const MAX_KEYS = 300;

function read<T>(key: string, fallback: T): T {
  try {
    const raw = isSynced(PREFIX + key) ? localStorage.getItem(PREFIX + key) : tabGet(PREFIX + key);
    return raw === null ? fallback : (JSON.parse(raw) as { v: T }).v;
  } catch {
    return fallback;
  }
}

/** The value remembered under `key` (outside a component), or `fallback`. */
export function readPersistentState<T>(key: string, fallback: T): T {
  return read(key, fallback);
}

export function writePersistentState(key: string, value: unknown): void {
  try {
    const raw = value === "" || value === null || value === undefined ? null : JSON.stringify({ v: value, t: Date.now() });
    if (!isSynced(PREFIX + key)) tabSet(PREFIX + key, raw, false);
    uiSet(PREFIX + key, raw);
  } catch {
    prune(true);
  }
}

/** Keep at most MAX_KEYS entries (oldest dropped); on a full storage drop half. */
function prune(hard = false): void {
  const entries: [string, number][] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (!k || !k.startsWith(PREFIX) || isSynced(k)) continue;
    try {
      entries.push([k, (JSON.parse(localStorage.getItem(k) || "{}") as { t?: number }).t ?? 0]);
    } catch {
      entries.push([k, 0]);
    }
  }
  const limit = hard ? Math.floor(entries.length / 2) : MAX_KEYS;
  if (entries.length <= limit) return;
  entries.sort((a, b) => a[1] - b[1]);
  for (const [k] of entries.slice(0, entries.length - limit)) localStorage.removeItem(k);
}
let pruned = false;
// the mounted users of each layout key: one that changes it updates the others (a fold shared by several pages)
const peers = new Map<string, Set<(v: unknown) => void>>();

/** useState that is remembered under `key` (re-read when the key changes; a layout key's users share it). */
export function usePersistentState<T>(key: string, initial: T): [T, (v: T | ((prev: T) => T)) => void] {
  if (!pruned) {
    pruned = true;
    prune();
  }
  const [state, setState] = useState<T>(() => read(key, initial));
  const keyRef = useRef(key);
  useEffect(() => {
    if (keyRef.current !== key) {
      keyRef.current = key;
      setState(read(key, initial));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const self = useCallback((v: unknown) => setState(v as T), []);
  useEffect(() => {
    if (!isSynced(PREFIX + key)) return;
    let users = peers.get(key);
    if (!users) peers.set(key, (users = new Set()));
    users.add(self);
    return () => {
      users.delete(self);
      if (!users.size) peers.delete(key);
    };
  }, [key, self]);
  const set = useCallback((v: T | ((prev: T) => T)) => {
    setState((prev) => {
      const next = typeof v === "function" ? (v as (p: T) => T)(prev) : v;
      const k = keyRef.current;
      writePersistentState(k, next);
      queueMicrotask(() => peers.get(k)?.forEach((f) => f !== self && f(next)));
      return next;
    });
  }, [self]);
  return [state, set];
}

/**
 * Remember where a scrolling element was (under `key`) and scroll back there once its content is `ready` —
 * retrying while the content is still growing (diffs and comments load in steps).
 */
export function useRestoredScroll(key: string, ready: boolean) {
  const el = useRef<HTMLElement | null>(null);
  const restored = useRef<string | null>(null);
  const ref = useCallback((node: HTMLElement | null) => {
    el.current = node;
  }, []);
  useEffect(() => {
    const node = el.current;
    if (!node) return;
    let timer: number | undefined;
    const save = () => writePersistentState(`scroll.${key}`, Math.round(node.scrollTop));
    const onScroll = () => {
      if (restored.current !== key) return; // not before the saved position was applied
      window.clearTimeout(timer);
      timer = window.setTimeout(save, 250);
    };
    node.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("pagehide", save);
    return () => {
      window.clearTimeout(timer);
      node.removeEventListener("scroll", onScroll);
      window.removeEventListener("pagehide", save);
    };
  }, [key, ready]);
  useEffect(() => {
    const node = el.current;
    if (!node || !ready || restored.current === key) return;
    const want = read<number>(`scroll.${key}`, 0);
    if (!want) {
      restored.current = key;
      return;
    }
    let tries = 0;
    let frame = 0;
    const stop = () => { restored.current = key; window.clearTimeout(frame); }; // the user scrolls: their choice wins
    node.addEventListener("wheel", stop, { once: true, passive: true });
    node.addEventListener("touchstart", stop, { once: true, passive: true });
    node.addEventListener("keydown", stop, { once: true });
    const step = () => {
      if (restored.current === key) return;
      node.scrollTop = want;
      if (Math.abs(node.scrollTop - want) <= 2 || ++tries > 120) {
        restored.current = key;
        return;
      }
      frame = window.setTimeout(step, 50); // content still loading: try again
    };
    step();
    return () => {
      window.clearTimeout(frame);
      node.removeEventListener("wheel", stop);
      node.removeEventListener("touchstart", stop);
      node.removeEventListener("keydown", stop);
    };
  }, [key, ready]);
  return ref;
}
