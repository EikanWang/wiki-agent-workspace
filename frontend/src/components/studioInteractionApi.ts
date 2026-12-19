/* The Interaction Panel API (/api/v1/studio, backend/app/studio/interaction_routes.py): send one message to the
   selected Run Time target, list a run's open clarification questions, answer one and read the transcript at a cut.
   Every value shown comes from the server; the panel never computes a digest or a question identity itself. */
import { sget, spost, storePath } from "./agentStudioApi";
import type { RunView } from "./agentStudioApi";

export type Target = "runtime" | "design";

/** One mixed input of a message: a text file's text, or a picture as a data URL. */
export type MessageItem = { name: string; mediaType: string; text: string } | { name: string; mediaType: string; data_url: string };
/** A message: its text may be empty when it carries items. */
export interface MessageBody { text: string; attachmentRefs: string[]; contextRefs: string[]; items?: MessageItem[] }
/** The items in the shape the server takes (only their name, media type and text or data URL). */
export const wireItems = (xs: readonly object[]): MessageItem[] => xs.map((x) => {
  const o = x as Record<string, unknown>, name = String(o.name ?? ""), mediaType = String(o.mediaType ?? "");
  return typeof o.data_url === "string" ? { name, mediaType, data_url: o.data_url } : { name, mediaType, text: String(o.text ?? "") };
});
export interface Sent { run: string; revision: string; inputVersion: string; digest: string; origin: string; status: string; replayed?: boolean }
export interface Question {
  wait: string; run: string; invocation: string; op: string; node: string; round: number | null; callPath: string | null;
  purpose: string; questionId: string; revision: number; subjectDigest: string; deadline: number | null;
  fields: string[]; editable: string[]; prompt: string; turnsLeft: number | null; status: string;
}
export interface Receipt { receipt: string; wait: string; questionId: string; version: string | null; state: string; reason?: string; replayed?: boolean }
export type Item =
  | { kind: "message"; turn: number; version: string; text: string | null; digest: string | null; origin: string; cursor: number; correctionOf?: string;
      items?: { name: string; mediaType?: string }[] | null }
  | { kind: "question"; cursor: number; op: string; wait: string; questionId: string; revision: number; prompt: string; fields: string[]; deadline: number | null; callPath: string | null; round: number | null }
  | { kind: "answer"; turn: number; version: string; cursor: number; text: string | null; questionId: string; receipt: string; op: string };
export interface Transcript {
  run: string; project: string; revision: string; mode: string; cut: number; items: Item[];
  result: { status: string; exitReason: string | null; outputs: Record<string, unknown>; op: string | null; cursor: number; node: string | null } | null;
  open: Question[];
}

const cap = encodeURIComponent;

export const sendMessage = (store: string, body: { target: Target; project: string; revision: string; message: MessageBody; requestId: string; mode?: string; correctionOf?: string }) =>
  spost<Sent>(`${storePath(store)}/messages`, body);
export const openQuestions = (store: string, run: string) =>
  sget<{ questions: Question[] }>(`${storePath(store)}/runs/${cap(run)}/questions`).then((r) => r.questions);
export const answerQuestion = (store: string, q: Question, text: string, requestId: string, attachmentRefs: string[] = []) =>
  spost<Receipt>(`${storePath(store)}/runs/${cap(q.run)}/waits/${cap(q.wait)}/answers`, {
    requestId, questionId: q.questionId, expectedWaitRevision: q.revision, subjectDigest: q.subjectDigest, answer: { text, attachmentRefs },
  });
export const transcript = (store: string, run: string, cut?: number) =>
  sget<Transcript>(`${storePath(store)}/runs/${cap(run)}/transcript${cut !== undefined ? `?cut=${cut}` : ""}`);
export const runView = (store: string, run: string) => sget<RunView>(`${storePath(store)}/runs/${cap(run)}`);
