import { useCallback, useEffect, useState } from "react";
import { get, post } from "./api";

export type TodoStatus = "open" | "doing" | "done";
export type TodoSource = "insights" | "radar" | "manual";
export interface Todo {
  id: string; title: string; notes: string; status: TodoStatus; source: TodoSource; repo: string | null; source_key: string | null;
  source_label: string | null; name_key: string | null; context: string; assignee: string | null; due: string | null; issue_url: string | null;
  created_at: string | null; updated_at: string | null; done_at: string | null; source_path?: string | null;
}
export interface NewTodo { title: string; source: TodoSource; repo?: string | null; source_key?: string | null; source_label?: string | null; context?: string; notes?: string }
export type TodoNames = Record<string, { id: string; status: TodoStatus }>;

const CHANGED = "waw-todos-changed";
const OPEN = "waw-open-todo";

/** Tells every to-do list and badge to load again. */
export function todosChanged() { window.dispatchEvent(new Event(CHANGED)); }

/** Shows a to-do in the To-do list view (App listens). */
export function openTodo(id: string) { window.dispatchEvent(new CustomEvent(OPEN, { detail: id })); }

export function useOpenTodo(on: (id: string) => void) {
  useEffect(() => {
    const f = (e: Event) => on(String((e as CustomEvent).detail));
    window.addEventListener(OPEN, f);
    return () => window.removeEventListener(OPEN, f);
  }, [on]);
}

export async function addTodos(items: NewTodo[], extra: { assignee?: string | null; due?: string | null } = {}) {
  const r = await post<{ added: Todo[]; existing: Todo[] }>("/todos", { items, ...extra });
  todosChanged();
  return r;
}

/** Today in the browser's time zone (YYYY-MM-DD): a to-do due before it is overdue. */
export function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export const overdue = (t: Todo) => t.status !== "done" && !!t.due && t.due < today();

/** Every to-do (loaded again when they change, and every minute so that what becomes overdue shows). */
export function useTodos(enabled: boolean) {
  const [todos, setTodos] = useState<Todo[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setTodos((await get<{ todos: Todo[] }>("/todos")).todos);
      setErr(null);
    } catch (e) { setErr((e as Error).message); }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    void load();
    window.addEventListener(CHANGED, load);
    const t = setInterval(() => void load(), 60_000);
    return () => { window.removeEventListener(CHANGED, load); clearInterval(t); };
  }, [enabled, load]);
  return { todos, err, reload: load };
}

/** The new things of `repo` (or "AI Radar") already in the to-do list, by name key. */
export function useTodoNames(repo: string) {
  const [names, setNames] = useState<TodoNames>({});
  const load = useCallback(async () => {
    try { setNames((await get<{ names: TodoNames }>(`/todos/names?repo=${encodeURIComponent(repo)}`)).names); } catch { /* the badges just lack it */ }
  }, [repo]);
  useEffect(() => {
    void load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, [load]);
  return names;
}
