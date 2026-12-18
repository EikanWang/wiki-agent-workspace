import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { type AnswerFormat, type ConversationRef, useConversationFormat } from "../answerFormat";
import MarkdownView from "./MarkdownView";
import { isRefHref, useRefOpen } from "./Refs";
import { PAGE_SELECT, PageSelection } from "./SelectionAsk";

/**
 * HTML answers. In HTML mode (the MD | HTML switch of the composers) the agent gives an answer that has a shape as
 * one self-contained page in a closing ```waw-html block (backend html_answers.py). The page is shown here in a
 * frame the server serves with an origin of its own: it can run its scripts, but it has no access to the app, its
 * cookies or the network, and cannot open windows or downloads. It talks to the app with five messages: its height,
 * a link to a file to open, a web link (shown with its URL: the user opens it), a text for the user's reply box
 * (waw.prompt), and the text the user selected in it (for "Ask about this", SelectionAsk.tsx).
 */

export type AnswerPart = { kind: "text"; text: string } | { kind: "page"; index: number; html: string } | { kind: "open"; text: string };

// the same block as the server's html_answers._BLOCK_RE: the page ends at its </html>, the closing fence may be missing
const BLOCK = /^```waw-html[ \t]*\r?\n([\s\S]*?<\/html>)\s*(?:```[ \t]*(?=\r?\n|(?![\s\S]))|(?![\s\S]))/gim;
const OPEN = /^```waw-html[ \t]*$/im;

/** An answer as text and pages, in order; `open` is a page that is still being written (or that never ended). */
export function splitAnswer(text: string): AnswerPart[] {
  if (!/```waw-html/i.test(text)) return [{ kind: "text", text }];
  const parts: AnswerPart[] = [];
  let at = 0;
  let index = 0;
  for (const m of text.matchAll(BLOCK)) {
    const start = m.index ?? 0;
    if (text.slice(at, start).trim()) parts.push({ kind: "text", text: text.slice(at, start) });
    parts.push({ kind: "page", index: index++, html: m[1] });
    at = start + m[0].length;
  }
  const rest = text.slice(at);
  const open = OPEN.exec(rest);
  if (open) {
    if (rest.slice(0, open.index).trim()) parts.push({ kind: "text", text: rest.slice(0, open.index) });
    parts.push({ kind: "open", text: rest.slice(open.index + open[0].length) });
  } else if (rest.trim()) parts.push({ kind: "text", text: rest });
  return parts;
}

/** The text of an answer without its pages (for what reads an answer as Markdown: its links, a preview). */
export function proseOf(text: string): string {
  return splitAnswer(text).filter((p) => p.kind === "text").map((p) => p.text).join("\n\n");
}

const pageTitle = (html: string) => (/<title[^>]*>([\s\S]*?)<\/title>/i.exec(html)?.[1] ?? "").replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim();
const size = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} kB`);

// (the same list as the server's html_answers.SANDBOX: no allow-same-origin, so the page is not this app)
const SANDBOX = "allow-scripts allow-forms";
const MIN_HEIGHT = 80;
const MAX_HEIGHT = 20000;

/** An agent's answer: Markdown, with its HTML pages shown in place once the answer is stored. `rendering`: the text is
 * the answer's rewrite in that form (its pages are served from there). */
export function AgentAnswer({ text, threadId, messageId, ready, className = "", rendering }: { text: string; threadId?: string; messageId: string; ready: boolean; className?: string; rendering?: AnswerFormat }) {
  const parts = useMemo(() => splitAnswer(text), [text]);
  if (parts.length === 1 && parts[0].kind === "text") return <MarkdownView text={text} className={className} />;
  return (
    <>
      {parts.map((p, k) => {
        if (p.kind === "text") return <MarkdownView key={k} text={p.text} className={className} />;
        if (p.kind === "page" && ready && threadId) return <PageCard key={k} src={`/api/v1/threads/${threadId}/messages/${messageId}/pages/${p.index}${rendering ? `?format=${rendering}` : ""}`} html={p.html} />;
        if (!ready) return <div key={k} className="html-answer writing muted small" data-testid="html-answer-writing">Writing the page… {size((p.kind === "page" ? p.html : p.text).length)}</div>;
        return <BrokenPage key={k} source={p.kind === "page" ? p.html : p.text} />;
      })}
    </>
  );
}

/** A page whose block never ended (the answer was cut): its source, for what it is worth. */
function BrokenPage({ source }: { source: string }) {
  return (
    <details className="html-answer broken" data-testid="html-answer-broken">
      <summary className="small">The page of this answer is incomplete (the answer ended before the page did). Show what was written</summary>
      <pre className="html-answer-source">{source}</pre>
    </details>
  );
}

/** An answer where its pages cannot be shown (a session's transcript in the Agents monitor): the text, and each page folded as its source. */
export function AnswerOutline({ text, className = "" }: { text: string; className?: string }) {
  const parts = useMemo(() => splitAnswer(text), [text]);
  if (parts.length === 1 && parts[0].kind === "text") return <MarkdownView text={text} className={className} />;
  return (
    <>
      {parts.map((p, k) => p.kind === "text" ? <MarkdownView key={k} text={p.text} className={className} /> : (
        <details key={k} className="html-answer broken" data-testid="html-answer-outline">
          <summary className="small">HTML page{p.kind === "page" && pageTitle(p.html) ? `: ${pageTitle(p.html)}` : ""} (shown in its conversation). Show its source</summary>
          <pre className="html-answer-source">{p.kind === "page" ? p.html : p.text}</pre>
        </details>
      ))}
    </>
  );
}

/** Put a text into the reply box of the conversation `from` is in (after what is already typed there). */
function toReplyBox(from: HTMLElement, text: string): boolean {
  for (let el = from.parentElement; el; el = el.parentElement) {
    const boxes = Array.from(el.querySelectorAll("textarea")).filter((t) => !t.disabled && !t.readOnly && t.offsetParent !== null);
    const box = boxes[boxes.length - 1];
    if (!box) continue;
    const typed = box.value.trimEnd();
    // through the native setter, then an input event: that is what React's onChange listens to
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(box, typed ? `${typed}\n\n${text}` : text);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.focus();
    box.scrollIntoView({ block: "nearest" });
    return true;
  }
  return false;
}

function PageCard({ src, html }: { src: string; html: string }) {
  const openRef = useRefOpen();
  const card = useRef<HTMLDivElement>(null);
  const inline = useRef<HTMLIFrameElement>(null);
  const full = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(320);
  // a page sized by the frame (100vh plus a margin) grows a little each time the frame does: stop following it
  const growth = useRef({ height: 320, at: 0, streak: 0, frozen: false });
  // the page scrolls itself only when the frame cannot take all of it (frozen, or taller than MAX_HEIGHT)
  const fit = (on: boolean) => inline.current?.contentWindow?.postMessage({ waw: "fit", on }, "*");
  const [source, setSource] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const title = useMemo(() => pageTitle(html), [html]);

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      // only this card's frames are listened to (their origin is opaque: the window is what identifies them)
      const fromInline = !!e.source && e.source === inline.current?.contentWindow;
      const d = e.data as { waw?: unknown; height?: unknown; text?: unknown; href?: unknown; left?: unknown; right?: unknown; bottom?: unknown } | null;
      if (!(fromInline || (!!e.source && e.source === full.current?.contentWindow)) || !d || typeof d !== "object") return;
      if (d.waw === "select") {
        // where the selection is in the page → in the window (clamped to the frame: the page says where, not the app)
        const box = (fromInline ? inline.current : full.current)?.getBoundingClientRect();
        const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
        const quote = typeof d.text === "string" ? d.text.trim().slice(0, 20000) : "";
        const detail: PageSelection | null = quote && box ? {
          quote, over: !fromInline,
          x: Math.min(box.right, Math.max(box.left, box.left + (num(d.left) + num(d.right)) / 2)),
          y: Math.min(box.bottom, Math.max(box.top, box.top + num(d.bottom))) + 6,
        } : null;
        card.current?.dispatchEvent(new CustomEvent(PAGE_SELECT, { bubbles: true, detail }));
      } else if (d.waw === "height" && typeof d.height === "number" && Number.isFinite(d.height)) {
        if (!fromInline) return;
        const h = Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, Math.ceil(d.height)));
        const g = growth.current;
        const old = g.height;
        let next = h;
        if (g.frozen) next = old;
        else if (h > old) {
          const now = performance.now();
          g.streak = h - old <= 64 && now - g.at < 400 ? g.streak + 1 : 0;
          g.at = now;
          if (g.streak >= 8) { g.frozen = true; next = Math.max(old, Math.round(window.innerHeight * 0.8)); }
        } else g.streak = 0;
        g.height = next;
        setHeight(next);
        fit(!g.frozen && next < MAX_HEIGHT);
      } else if (d.waw === "prompt" && typeof d.text === "string" && d.text.trim()) {
        const text = d.text.slice(0, 20000);
        setExpanded(false);
        if (card.current && toReplyBox(card.current, text)) setNote("In your reply box: check it and send");
        else void navigator.clipboard?.writeText(text).then(() => setNote("Copied: paste it as your reply"), () => setNote("Could not copy the text"));
      } else if (d.waw === "link" && typeof d.href === "string" && d.href.length <= 2000 && /^(https?:\/\/|mailto:)[^\s]+$/i.test(d.href)) {
        setLink(d.href); // the page cannot open it itself: the user sees where it goes, and opens it
      } else if (d.waw === "open" && typeof d.href === "string" && openRef && isRefHref(d.href)) {
        setExpanded(false);
        openRef(d.href);
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [openRef]);
  useEffect(() => {
    if (!note) return;
    const t = window.setTimeout(() => setNote(null), 6000);
    return () => window.clearTimeout(t);
  }, [note]);
  useEffect(() => {
    if (!expanded) return;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setExpanded(false); }
    };
    window.addEventListener("keydown", key, true);
    return () => window.removeEventListener("keydown", key, true);
  }, [expanded]);

  const label = title || "Page";
  const linkBar = link && (
    <div className="html-answer-link small" data-testid="html-answer-link">
      <span className="muted">Link in the page:</span>
      <a href={link} target="_blank" rel="noopener noreferrer" title={`Open in a new tab: ${link}`} onClick={() => setLink(null)}>{link} ↗</a>
      <span className="spacer" />
      <button type="button" className="icon-btn" onClick={() => setLink(null)} aria-label="Dismiss the link" title="Dismiss">×</button>
    </div>
  );
  const frame = (which: "inline" | "full") => (
    <iframe ref={which === "inline" ? inline : full} src={src} sandbox={SANDBOX} title={label} referrerPolicy="no-referrer" className="html-answer-frame"
      style={which === "inline" ? { height } : undefined} data-testid={which === "inline" ? "html-answer-frame" : "html-answer-frame-full"} />
  );
  return (
    <div className="html-answer" ref={card} data-testid="html-answer">
      <div className="html-answer-head">
        {note ? <span className="html-answer-title html-answer-note" role="status" data-testid="html-answer-note">{note}</span>
          : <span className="html-answer-title" title={label}>{label}</span>}
        <span className="spacer" />
        <button type="button" className="link-btn small" onClick={() => setSource((v) => !v)} title={source ? "Show the page" : "Show the page's HTML source"} data-testid="html-answer-source-toggle">{source ? "Page" : "Source"}</button>
        <a className="link-btn small" href={`${src}${src.includes("?") ? "&" : "?"}download=1`} download title={`Save the page as a file (${size(html.length)})`} data-testid="html-answer-download">Download</a>
        <button type="button" className="link-btn small" onClick={() => setExpanded(true)} title="Show the page over the whole window" data-testid="html-answer-expand">Expand</button>
      </div>
      {!expanded && linkBar}
      {source ? <pre className="html-answer-source" data-testid="html-answer-source">{html}</pre> : frame("inline")}
      {expanded && createPortal(
        <div className="modal-backdrop html-answer-backdrop" onClick={() => setExpanded(false)} data-testid="html-answer-full">
          <div className="html-answer-full" onClick={(e) => e.stopPropagation()}>
            <div className="html-answer-head">
              <span className="html-answer-title">{label}</span>
              <span className="spacer" />
              <button type="button" className="icon-btn" onClick={() => setExpanded(false)} aria-label="Close" title="Close (Esc)" data-testid="html-answer-full-close">×</button>
            </div>
            {linkBar}
            {frame("full")}
          </div>
        </div>,
        document.body,
      )}
    </div>
  );
}

/**
 * An HTML file of a wiki folder (a distilled page, …) as a page: in the same sandbox as the pages of answers (served by
 * /html-view with their rules), filling the reader and scrolling itself. A relative link opens that file of the folder
 * (`onOpen`), an absolute one goes where a link of an answer goes, a web link is shown for the user to open.
 * `resolveLocal` (Local files, whose pages are not trusted): a file link is shown for the user to open — only one that
 * `resolveLocal` turns into a file next to the page —, nothing else the page sends opens or copies anything.
 */
export function HtmlFileView({ src, title, onOpen, resolveLocal }: { src: string; title: string; onOpen: (href: string) => void; resolveLocal?: (href: string) => string | null }) {
  const openRef = useRefOpen();
  const frame = useRef<HTMLIFrameElement>(null);
  const [link, setLink] = useState<string | null>(null);
  const [file, setFile] = useState<string | null>(null);
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const d = e.data as { waw?: unknown; href?: unknown; text?: unknown } | null;
      if (!e.source || e.source !== frame.current?.contentWindow || !d || typeof d !== "object") return;
      if (d.waw === "link" && typeof d.href === "string" && d.href.length <= 2000 && /^(https?:\/\/|mailto:)[^\s]+$/i.test(d.href)) setLink(d.href);
      else if (resolveLocal) {
        if (d.waw === "open" && typeof d.href === "string" && d.href.length <= 4000) setFile(resolveLocal(d.href));
      } else if (d.waw === "open" && typeof d.href === "string" && d.href.length <= 4000) {
        if (d.href.startsWith("/") || /^[a-z][a-z0-9+.-]*:/i.test(d.href)) {
          if (openRef && isRefHref(d.href)) openRef(d.href);
        } else onOpen(d.href);
      } else if (d.waw === "prompt" && typeof d.text === "string" && d.text.trim()) {
        void navigator.clipboard?.writeText(d.text.slice(0, 20000));
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [openRef, onOpen, resolveLocal]);
  return (
    <div className="html-file-view" data-testid="html-file-view">
      {file && (
        <div className="html-answer-link small" data-testid="html-file-link">
          <span className="muted">File link in the page:</span>
          <button type="button" className="link-btn mono" title={`Open ${file}`} onClick={() => { setFile(null); onOpen(file); }} data-testid="html-file-link-open">{file}</button>
          <span className="spacer" />
          <button type="button" className="icon-btn" onClick={() => setFile(null)} aria-label="Dismiss the link" title="Dismiss">×</button>
        </div>
      )}
      {link && (
        <div className="html-answer-link small" data-testid="html-answer-link">
          <span className="muted">Link in the page:</span>
          <a href={link} target="_blank" rel="noopener noreferrer" title={`Open in a new tab: ${link}`} onClick={() => setLink(null)}>{link} ↗</a>
          <span className="spacer" />
          <button type="button" className="icon-btn" onClick={() => setLink(null)} aria-label="Dismiss the link" title="Dismiss">×</button>
        </div>
      )}
      <iframe ref={frame} src={src} sandbox={SANDBOX} title={title} referrerPolicy="no-referrer" className="html-file-frame" data-testid="html-file-frame" />
    </div>
  );
}

/**
 * The MD | HTML switch of a composer: the form of its conversation's answers. `thread`: the conversation replied to
 * (its form, changed at once); else `value` / `onChange` for a conversation the composer starts (useConversationFormat).
 */
export function AnswerFormatSwitch({ thread, value, onChange }: { thread?: ConversationRef; value?: AnswerFormat; onChange?: (f: AnswerFormat) => void }) {
  const [own, setOwn] = useConversationFormat(thread);
  const format = value ?? own;
  const set = onChange ?? setOwn;
  const which = thread ? "This conversation's answers" : "The answers of the new conversation";
  return (
    <span className="mode-switch answer-format" role="group" aria-label="Answer format" data-testid="answer-format" data-format={format}>
      <button type="button" className={format === "markdown" ? "active" : ""} aria-pressed={format === "markdown"} onClick={() => set("markdown")}
        title={`${which} as Markdown text (until you switch; new conversations start with your default, in the account menu)`} data-testid="answer-format-markdown">MD</button>
      <button type="button" className={format === "html" ? "active" : ""} aria-pressed={format === "html"} onClick={() => set("html")}
        title={`${which}: those that have a shape (options to compare, a flow, data, a report on work done) as an HTML page shown in the conversation; short answers stay text (until you switch)`} data-testid="answer-format-html">HTML</button>
    </span>
  );
}
