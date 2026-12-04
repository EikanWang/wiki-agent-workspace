import { useSyncExternalStore } from "react";

/**
 * The form of the agent's answers, chosen by the user and remembered in this browser: Markdown (the default) or
 * HTML, where an answer that has a shape (options, a flow, data, a report) comes as a page shown in the
 * conversation. One setting for every conversation: `api.ts` sends it as the X-Answer-Format header, and the
 * server applies it to the turns of conversations (not to reviews, digests and other answers the app reads itself).
 */
export type AnswerFormat = "markdown" | "html";

const KEY = "waw.answerFormat";
const listeners = new Set<() => void>();

export function answerFormat(): AnswerFormat {
  try {
    return localStorage.getItem(KEY) === "html" ? "html" : "markdown";
  } catch {
    return "markdown";
  }
}

export function setAnswerFormat(f: AnswerFormat): void {
  try {
    if (f === "html") localStorage.setItem(KEY, f);
    else localStorage.removeItem(KEY);
  } catch {
    /* private mode: the choice lasts until the reload */
  }
  listeners.forEach((l) => l());
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  const onStorage = (e: StorageEvent) => {
    if (e.key === KEY) l();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(l);
    window.removeEventListener("storage", onStorage);
  };
}

export function useAnswerFormat(): AnswerFormat {
  return useSyncExternalStore(subscribe, answerFormat);
}
