/* The inputs of a chat composer (wiki discussions, folder chats, Development, Diff, PR asks): an ordered list of
   documents (UTF-8 text, JSON, XML, …) and pictures, the same as a Studio discussion's (MixedInputs), sent with the
   message as `items` ([{name, mediaType, text} | {name, mediaType, data_url}], in order). Files pasted or dropped
   into the composer's text box are added too. A composer with a draft key keeps its unsent inputs per draft (a
   discussion, a chat, …) while the page is open, like its text. */
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type RefObject } from "react";
import { MixedInputs, isImage, type MixedItem } from "./studio/MixedInputs";
import { MessageImages, picturesOnly } from "./Pictures";
import type { SentInput } from "../api";

export type { MixedItem };

const NONE: MixedItem[] = [];
const drafts = new Map<string, MixedItem[]>();
const listeners = new Set<() => void>();
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };
const write = (key: string, items: MixedItem[]) => {
  if (items.length) drafts.set(key, items); else drafts.delete(key);
  listeners.forEach((f) => f());
};

/** The text sent when a message has only inputs (the server wants some text). */
export const inputsOnly = (items: MixedItem[]) =>
  items.every(isImage) ? picturesOnly(items.length) : `Please look at the attached input${items.length > 1 ? "s" : ""}.`;

/** The part of a request body that carries a message's inputs. */
export const inputsBody = (items?: MixedItem[] | null) => (items?.length ? { items } : {});

/** The composer's placeholder hint. */
export const INPUTS_HINT = "paste or drop pictures and text files";

/** The inputs of one composer. `draftKey`: the draft they belong to (e.g. `reply.<thread>`); without one they live as
 * long as the composer. */
export function useComposerInputs(draftKey?: string) {
  const anon = useId();
  const key = draftKey !== undefined ? `draft:${draftKey}` : `anon:${anon}`;
  useEffect(() => (draftKey === undefined ? () => write(key, NONE) : undefined), [key, draftKey]);
  const items = useSyncExternalStore(subscribe, () => drafts.get(key) ?? NONE);
  const [busyIn, setBusyIn] = useState<string | null>(null);
  const busy = busyIn === key;
  const set = useCallback((next: MixedItem[]) => write(key, next), [key]);
  const onBusy = useCallback((b: boolean) => setBusyIn((cur) => (b ? key : cur === key ? null : cur)), [key]);
  /** Take out the inputs as they are now (once sent): those added meanwhile stay. */
  const clear = useCallback(() => {
    const sent = new Set(items);
    write(key, (drafts.get(key) ?? NONE).filter((i) => !sent.has(i)));
  }, [key, items]);
  return {
    key, items, busy, set, clear, onBusy,
    /** The text to send with `text` typed ("" while there is nothing to send, or files are still being read). */
    message: (text: string) => (busy ? "" : text.trim() || (items.length ? inputsOnly(items) : "")),
    /** Whether a message with `text` can be sent now. */
    canSend: (text: string) => !busy && (!!text.trim() || items.length > 0),
  };
}

export type ComposerInputsState = ReturnType<typeof useComposerInputs>;

const TEXT_BOX = "textarea, input:not([type]), input[type=text], input[type=search]";

/** The text box of the composer around `box` (the nearest one, after it in the page when there are several). */
function textBoxNear(box: HTMLElement): HTMLElement | null {
  for (let el = box.parentElement; el && el !== document.body; el = el.parentElement) {
    const found = Array.from(el.querySelectorAll<HTMLElement>(TEXT_BOX)).filter((t) => !box.contains(t));
    if (found.length) return found.find((t) => box.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING) ?? found[0];
  }
  return null;
}

/** The inputs going with the next message: add (choose, drop, paste, write), preview, edit, reorder, remove. */
export function ComposerInputs({ pics, disabled }: { pics: ComposerInputsState; disabled?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const [target, setTarget] = useState<RefObject<HTMLElement | null> | undefined>(undefined);
  useLayoutEffect(() => {
    const el = box.current ? textBoxNear(box.current) : null;
    if (el !== (target?.current ?? null)) setTarget(el ? { current: el } : undefined);
  });
  const [lost, setLost] = useState<string[]>([]);
  return (
    <div ref={box} className="composer-inputs" data-testid="composer-inputs">
      <MixedInputs key={pics.key} items={pics.items} onChange={(next) => { setLost([]); pics.set(next); }} disabled={disabled} onBusy={pics.onBusy} pasteTarget={target}
        onCancelled={(names) => setLost(names)} />
      {lost.length > 0 && <div className="warn small" role="status" data-testid="composer-inputs-lost">Not added (another message is shown): {lost.join(", ")}</div>}
    </div>
  );
}

/** The inputs sent with a message, in their order: each one's name (a document opens as text, a picture shows below
 * as a thumbnail). */
export function MessageInputs({ threadId, items }: { threadId?: string; items?: SentInput[] | null }) {
  if (!items?.length) return null;
  const url = (i: SentInput) => (threadId && i.attachment ? `/api/v1/threads/${threadId}/attachments/${i.attachment}` : null);
  const image = (i: SentInput) => (i.kind ? i.kind === "image" : i.mediaType.startsWith("image/"));
  const pictures = items.filter((i) => image(i) && i.attachment).map((i) => i.attachment as string);
  return (
    <div className="small muted msg-inputs" data-testid="msg-inputs" data-count={items.length}>
      {items.length === 1 ? "Input" : `${items.length} inputs`} sent:{" "}
      {items.map((p, i) => {
        const href = url(p);
        return (
          <span key={i}>{i ? ", " : ""}
            {href && !image(p)
              ? <a href={href} target="_blank" rel="noreferrer" data-testid="msg-input-name" data-media-type={p.mediaType}><code>{p.name}</code></a>
              : <code data-testid="msg-input-name" data-media-type={p.mediaType}>{p.name}</code>}
          </span>
        );
      })}
      <MessageImages threadId={threadId} names={pictures} />
    </div>
  );
}
