import { useCallback, useEffect, useRef, useState } from "react";
import { get, post } from "./api";

export type TodoStatus = "open" | "doing" | "done";
export type TodoSource = "insights" | "radar" | "manual";
export type TodoPriority = "high" | "normal" | "low";
export interface Todo {
  id: string; title: string; notes: string; status: TodoStatus; priority: TodoPriority; source: TodoSource; repo: string | null; source_key: string | null;
  source_label: string | null; name_key: string | null; context: string; assignee: string | null; due: string; issue_url: string | null;
  /** its GitHub issue is being made (from this or another tab) */
  issue_pending?: boolean;
  /** pending: being made; uncertain: GitHub's answer was unclear or lost (or the server stopped half-way), so whether it
   * made the issue is not known — it is not made again until GitHub is checked */
  issue_state?: "pending" | "uncertain" | null;
  /** what was sent then */
  issue_attempt?: { repo?: string | null; title?: string | null; at?: string | null } | null;
  created_at: string | null; updated_at: string | null; done_at: string | null; source_path?: string | null;
  /** the summary, report or digest it came from is still there (null: a to-do of your own) */
  source_exists?: boolean | null;
}
export interface NewTodo { title: string; source: TodoSource; repo?: string | null; source_key?: string | null; source_label?: string | null; context?: string; notes?: string }
export type TodoNames = Record<string, { id: string; status: TodoStatus }>;

const CHANGED = "waw-todos-changed";
const OPEN = "waw-open-todo";

/** Tells every to-do list and badge to load again. */
export function todosChanged() {
  namesInFlight.clear(); // an earlier request may have read the list before this write
  window.dispatchEvent(new Event(CHANGED));
}

/** Shows a to-do in the To-do list view (App listens). */
export function openTodo(id: string) { window.dispatchEvent(new CustomEvent(OPEN, { detail: id })); }

export function useOpenTodo(on: (id: string) => void) {
  useEffect(() => {
    const f = (e: Event) => on(String((e as CustomEvent).detail));
    window.addEventListener(OPEN, f);
    return () => window.removeEventListener(OPEN, f);
  }, [on]);
}

export async function addTodos(items: NewTodo[], extra: { assignee?: string | null; due?: string | null; priority?: TodoPriority } = {}) {
  const r = await post<{ added: Todo[]; existing: Todo[] }>("/todos", { items, ...extra, due: extra.due || today(7) });
  todosChanged();
  return r;
}

/** Today in the browser's time zone (YYYY-MM-DD): a to-do due before it is overdue. */
export function today(daysAhead = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + daysAhead);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export const overdue = (t: Todo) => t.status !== "done" && t.due < today();

/** Every to-do while `enabled` (the To-do list shows): loaded again when they change, and every minute so that what
 * becomes overdue shows. A failed load keeps what was shown and says why (`err`; `reload` tries again). */
export function useTodos(enabled: boolean) {
  const [todos, setTodos] = useState<Todo[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const latest = useRef(0);
  const load = useCallback(async () => {
    const request = ++latest.current;
    try {
      const result = await get<{ todos: Todo[] }>("/todos");
      if (request !== latest.current) return;
      setTodos(result.todos);
      setErr(null);
    } catch (e) { if (request === latest.current) setErr((e as Error).message || "the to-dos could not be loaded"); }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    void load();
    window.addEventListener(CHANGED, load);
    const refresh = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", refresh);
    const t = setInterval(refresh, 60_000);
    return () => { latest.current++; window.removeEventListener(CHANGED, load); document.removeEventListener("visibilitychange", refresh); clearInterval(t); };
  }, [enabled, load]);
  return { todos, err, reload: load };
}

/** How many to-dos are overdue (the activity bar's badge) while the list itself is not loaded: a small request, again
 * when they change, every minute while the page is visible and when it becomes visible again. */
export function useOverdueCount(enabled: boolean) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let latest = 0;
    const load = async () => {
      const request = ++latest;
      try {
        const result = await get<{ overdue: number }>(`/todos/summary?today=${today()}`);
        if (request === latest) setN(result.overdue);
      } catch { /* the badge keeps what it showed */ }
    };
    void load();
    const vis = () => { if (document.visibilityState === "visible") void load(); };
    window.addEventListener(CHANGED, load);
    document.addEventListener("visibilitychange", vis);
    const t = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, 60_000);
    return () => { latest++; window.removeEventListener(CHANGED, load); document.removeEventListener("visibilitychange", vis); clearInterval(t); };
  }, [enabled]);
  return n;
}

// the badges of several texts of the same repository (e.g. reports shown together) share one request
const namesInFlight = new Map<string, Promise<TodoNames>>();
function loadNames(repo: string): Promise<TodoNames> {
  let p = namesInFlight.get(repo);
  if (!p) {
    p = get<{ names: TodoNames }>(`/todos/names?repo=${encodeURIComponent(repo)}`).then((r) => r.names).finally(() => {
      if (namesInFlight.get(repo) === p) namesInFlight.delete(repo);
    });
    namesInFlight.set(repo, p);
  }
  return p;
}

/** The new things of `repo` (or "AI Radar") already in the to-do list, by name key. */
export function useTodoNames(repo: string) {
  const [names, setNames] = useState<TodoNames>({});
  useEffect(() => {
    let latest = 0;
    const load = async () => {
      const request = ++latest;
      try {
        const result = await loadNames(repo);
        if (request === latest) setNames(result);
      } catch { /* the badges just lack it */ }
    };
    void load();
    window.addEventListener(CHANGED, load);
    return () => { latest++; window.removeEventListener(CHANGED, load); };
  }, [repo]);
  return names;
}
