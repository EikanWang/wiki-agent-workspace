import { useEffect, useState, useSyncExternalStore } from "react";
import { get, put, type AnswerFormat } from "./api";

export type { AnswerFormat } from "./api";

/**
 * The form of the agent's answers: Markdown or HTML, where an answer that has a shape (options, a flow, data, a
 * report) comes as a page shown in the conversation. Each conversation has its form (threads.answer_format), shown
 * and changed by its composer's MD | HTML switch (PUT /threads/{id}/answer-format); a new conversation starts with
 * the account's default (the account menu, GET / PUT /answer-format) and the form chosen in its composer goes with
 * its first message (body field answer_format). The server keeps turns whose answer the app reads itself Markdown.
 */

const OLD_KEY = "waw.answerFormat";
let accountDefault: AnswerFormat = "markdown";
let loading: Promise<void> | null = null;
// a conversation's form as changed here, over its thread data until that is reloaded: {form, the data's form then}
const changedHere = new Map<string, { f: AnswerFormat; base: AnswerFormat | null }>();
const listeners = new Set<() => void>();
let version = 0;

function changed() {
  version++;
  listeners.forEach((l) => l());
}

function load() {
  if (loading) return;
  loading = get<{ default: AnswerFormat }>("/answer-format").then(
    (r) => {
      accountDefault = r.default === "html" ? "html" : "markdown";
      changed();
      // (the one setting of earlier versions, kept in this browser: it becomes the account's default once)
      try {
        if (localStorage.getItem(OLD_KEY) === "html" && accountDefault === "markdown") void setAccountAnswerFormat("html").catch(() => undefined);
        localStorage.removeItem(OLD_KEY);
      } catch {
        /* no storage */
      }
    },
    () => {
      loading = null; // (not signed in yet: the next switch asks again)
    },
  );
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  load();
  return () => listeners.delete(l);
}

const useVersion = () => useSyncExternalStore(subscribe, () => version);

/** Another sign-in: its own default and conversations. */
export function forgetAnswerFormats(): void {
  accountDefault = "markdown";
  loading = null;
  changedHere.clear();
  changed();
}

/** The form new conversations start with, for the signed-in account. */
export function useAccountAnswerFormat(): AnswerFormat {
  useVersion();
  return accountDefault;
}

export async function setAccountAnswerFormat(f: AnswerFormat): Promise<void> {
  const r = await put<{ default: AnswerFormat }>("/answer-format", { default: f });
  accountDefault = r.default;
  changed();
}

export type ConversationRef = { id: string; answer_format?: AnswerFormat | null } | null | undefined;

/**
 * The form of a conversation's next answers and a way to change it. With a thread, its form (changed on the server
 * at once); without one (a conversation still to start), the form chosen here, the account's default until then: the
 * caller sends it as `answer_format` with the first message.
 */
export function useConversationFormat(thread: ConversationRef): [AnswerFormat, (f: AnswerFormat) => void] {
  useVersion();
  const id = thread?.id ?? null;
  const stored = thread?.answer_format ?? null;
  const [draft, setDraft] = useState<AnswerFormat | null>(null);
  useEffect(() => setDraft(null), [id]);
  if (!id) return [draft ?? accountDefault, setDraft];
  const here = changedHere.get(id);
  // (the thread data may not have been reloaded since: what was chosen here counts until the data says otherwise)
  const value = here && (stored === here.base || stored === here.f) ? here.f : stored ?? accountDefault;
  const change = (f: AnswerFormat) => {
    const previous = changedHere.get(id);
    changedHere.set(id, { f, base: stored });
    changed();
    put(`/threads/${id}/answer-format`, { format: f }).catch(() => {
      if (previous) changedHere.set(id, previous);
      else changedHere.delete(id);
      changed();
    });
  };
  return [value, change];
}
