import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError } from "../api";
import { COMPOSER_HINT, composerKeyDown } from "./keys";
import { ComposerInputs, useComposerInputs, type MixedItem } from "./ComposerInputs";
import { AnswerFormatSwitch } from "./HtmlAnswer";
import { type AnswerFormat, type ConversationRef, useAccountAnswerFormat, useConversationFormat } from "../answerFormat";

/** The part of an agent's answer the user selected, and where it is. */
export interface PickedPart {
  quote: string;
  messageId: string | null;
  threadId: string | null;
  /** where it was selected, in words (from `contextOf`) */
  context?: string;
}

/**
 * A selection inside a page of an HTML answer (HtmlAnswer.tsx). The page is a frame of its own origin, so the app does
 * not see it: the page reports it, and the card of the page sends this event (from inside its message) with the
 * selected text and where it is in the window; `detail` is null when the selection is gone.
 */
export const PAGE_SELECT = "waw-page-select";
export interface PageSelection {
  quote: string;
  x: number;
  y: number;
  /** in the page shown over the whole window (Expand): the box goes over it */
  over: boolean;
}

/** As the user's message: the selected part quoted, then the question. */
export function quotedQuestion(quote: string, question: string): string {
  return `${quote.split("\n").map((l) => `> ${l}`).join("\n")}\n\n${question}`;
}

/** After what is already typed: the selected part quoted, ready for the question below it. */
export function withQuote(typed: string, quote: string): string {
  const before = typed.trimEnd();
  return `${before ? `${before}\n\n` : ""}${quotedQuestion(quote, "")}`;
}

/** Focus a reply box with the caret at its end (once React has put the new text in). */
export function focusAtEnd(box: React.RefObject<HTMLTextAreaElement | null>) {
  window.requestAnimationFrame(() => {
    const el = box.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
    el.scrollTop = el.scrollHeight;
  });
}

/**
 * Select a part of an agent's answer inside `container` → "Ask about this": a question about just that part, typed in
 * a small box next to the selection (where the answer goes: `hint`).
 */
export default function SelectionAsk({ container, onAsk, hint, testId = "sel-ask", within = ".msg.agent", label = "Ask about this", sendLabel = "Ask",
  pictures = true, optional = false, extra, quote, conversation, startFormat, contextOf }: {
  container: React.RefObject<HTMLElement | null>;
  /** `items`: the inputs going with the question (documents and pictures, in order); `format`: the form of the answer chosen in the box */
  onAsk: (part: PickedPart, question: string, items: MixedItem[], format: AnswerFormat) => Promise<void>;
  hint: string;
  testId?: string;
  /** what a selection must be inside (an agent's answer by default) */
  within?: string;
  label?: string;
  sendLabel?: string;
  /** inputs (documents, pictures) can go with the question */
  pictures?: boolean;
  /** the question may be left empty (a default one is asked) */
  optional?: boolean;
  /** more inside the open box, above its buttons (e.g. reference folders, the agent); a function: for the selected part */
  extra?: React.ReactNode | ((part: PickedPart) => React.ReactNode);
  /** a second choice, first in the bar: the selected part goes, quoted, into the conversation's own reply box */
  quote?: { label: string; onQuote: (part: PickedPart) => void };
  /** the question goes into an existing conversation: the box's MD | HTML switch is that conversation's form */
  conversation?: (part: PickedPart) => ConversationRef;
  /** a new conversation (a side question, a discussion) starts with this form (else the account's default) */
  startFormat?: AnswerFormat;
  /** describes where a selection is (the element it starts in) */
  contextOf?: (el: Element) => string | undefined;
}) {
  const [pick, setPick] = useState<(PickedPart & { x: number; y: number; over?: boolean }) | null>(null);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pics = useComposerInputs();
  const conv = pick && conversation ? conversation(pick) : null;
  const [convFormat, setConvFormat] = useConversationFormat(conv ?? undefined);
  const account = useAccountAnswerFormat();
  const [draftFormat, setDraftFormat] = useState<AnswerFormat | null>(null);
  const format = conv ? convFormat : draftFormat ?? startFormat ?? account;
  const openRef = useRef(false);
  openRef.current = open;
  const box = useRef<HTMLDivElement>(null);
  const [barWidth, setBarWidth] = useState(0);
  // the closed bar is centred on the selection: its real width (its labels vary)
  useLayoutEffect(() => {
    if (pick && !open && box.current) setBarWidth(box.current.offsetWidth);
  }, [pick, open]);

  useEffect(() => {
    const el = container.current;
    if (!el) return;
    const onUp = () => window.setTimeout(() => {
      if (openRef.current) return;
      const sel = window.getSelection();
      const quote = sel && !sel.isCollapsed ? sel.toString().trim() : "";
      const node = sel?.anchorNode ? (sel.anchorNode.nodeType === 1 ? (sel.anchorNode as Element) : sel.anchorNode.parentElement) : null;
      const msg = node?.closest<HTMLElement>(within);
      // (text selected in a box you type in is not a part to ask about)
      if (!quote || !msg || !el.contains(msg) || !sel?.rangeCount || node?.closest("textarea, input, [contenteditable]")) return setPick(null);
      const r = sel.getRangeAt(0).getBoundingClientRect();
      setPick({ quote: quote.slice(0, 20000), messageId: msg.dataset.messageId ?? null, threadId: msg.closest<HTMLElement>("[data-thread-id]")?.dataset.threadId ?? null,
        context: node && contextOf ? contextOf(node) : undefined, x: r.left + r.width / 2, y: r.bottom + 6 });
    }, 10);
    const onPage = (e: Event) => {
      if (openRef.current) return;
      const d = (e as CustomEvent<PageSelection | null>).detail;
      const msg = (e.target as Element | null)?.closest?.<HTMLElement>(within);
      if (!d || !d.quote || !msg || !el.contains(msg)) return setPick(null);
      setPick({ quote: d.quote.slice(0, 20000), messageId: msg.dataset.messageId ?? null, threadId: msg.closest<HTMLElement>("[data-thread-id]")?.dataset.threadId ?? null,
        x: d.x, y: d.y, over: d.over });
    };
    const onScroll = () => { if (!openRef.current) setPick(null); };
    const onDown = (e: MouseEvent) => {
      if (!openRef.current && !(e.target as Element | null)?.closest?.(".sel-ask")) setPick(null);
    };
    el.addEventListener("mouseup", onUp);
    el.addEventListener(PAGE_SELECT, onPage);
    el.addEventListener("scroll", onScroll, true);
    document.addEventListener("mousedown", onDown);
    return () => {
      el.removeEventListener("mouseup", onUp);
      el.removeEventListener(PAGE_SELECT, onPage);
      el.removeEventListener("scroll", onScroll, true);
      document.removeEventListener("mousedown", onDown);
    };
  }, [container, within, contextOf]);

  const close = () => {
    setPick(null);
    setOpen(false);
    setQ("");
    setErr(null);
    setDraftFormat(null);
    pics.clear();
  };
  const send = () => {
    const question = pics.message(q);
    if (!pick || (!pics.canSend(q) && !optional) || busy || pics.busy) return;
    setBusy(true);
    setErr(null);
    onAsk(pick, question, pics.items, format)
      .then(() => {
        close();
        window.getSelection()?.removeAllRanges();
      })
      .catch((e) => setErr((e as ApiError).message))
      .finally(() => setBusy(false));
  };

  if (!pick) return null;
  const w = open ? 360 : barWidth || (quote ? 240 : 120);
  const left = Math.max(8, Math.min(pick.x - w / 2, window.innerWidth - w - 8));
  const top = Math.max(8, Math.min(pick.y, window.innerHeight - (open ? (pics.items.length ? 340 : extra ? 370 : 270) : 40)));
  return (
    <div ref={box} className={`sel-ask ${open ? "open" : ""} ${pick.over ? "over-page" : ""}`} style={{ left, top, width: open ? w : undefined }} onMouseDown={(e) => !open && e.preventDefault()} data-testid={testId}>
      {!open ? (
        <div className="sel-ask-pill" role="toolbar" aria-label="Selected text">
          {quote && (
            <button type="button" onClick={() => { const p = pick; close(); window.getSelection()?.removeAllRanges(); quote.onQuote(p); }}
              data-testid={`${testId}-to-reply`}>{quote.label}</button>
          )}
          <button type="button" onClick={() => setOpen(true)} data-testid={`${testId}-open`}>{label}</button>
        </div>
      ) : (
        <>
          <blockquote className="sel-ask-quote" data-testid={`${testId}-quote`}>{pick.quote.length > 300 ? `${pick.quote.slice(0, 300)}…` : pick.quote}</blockquote>
          {pictures && <ComposerInputs pics={pics} disabled={busy} />}
          <textarea autoFocus rows={3} value={q} onChange={(e) => setQ(e.target.value)} disabled={busy}
            placeholder={`Your question about this part${optional ? ", or leave it empty to have it explained" : ""} (${COMPOSER_HINT})`}
            onKeyDown={(e) => composerKeyDown(e, send, setQ, close)} data-testid={`${testId}-input`} />
          {typeof extra === "function" ? extra(pick) : extra}
          <div className="sel-ask-bar">
            <span className="muted small">{hint}</span>
            <span className="spacer" />
            <AnswerFormatSwitch thread={conv ?? undefined} value={format} onChange={conv ? setConvFormat : setDraftFormat} />
            <button className="btn small" onClick={close}>Cancel</button>
            <button className="btn small primary" disabled={busy || pics.busy || (!optional && !pics.canSend(q))} onClick={send} data-testid={`${testId}-send`}>{busy ? "Asking…" : sendLabel}</button>
          </div>
          {err && <div className="error-text small" role="alert">{err}</div>}
        </>
      )}
    </div>
  );
}
