/* The Interaction Panel (Run Time): one composer per store tab, an explicit target (Run Time; Design Time is shown and
   disabled), the selected frozen workflow revision, the transcript of the current run projected from its event log,
   the open clarification questions with their own answer box, and the run's other pending actions listed separately
   (an approval is never given from the composer). Mounted as the Interact tab of the Designer's dock. A message can
   carry mixed inputs (text files and pictures) with its text, or be inputs only. */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api";
import { requestId, sget, storePath } from "./agentStudioApi";
import type { Wait } from "./agentStudioApi";
import { MixedInputs, type MixedItem } from "./studio/MixedInputs";
import { cap } from "./studio/common";
import { answerQuestion, openQuestions, runView, sendMessage, transcript, wireItems } from "./studioInteractionApi";
import type { Question, Receipt, Transcript } from "./studioInteractionApi";

export interface RevisionChoice { revision: string; label: string }

interface Props {
  store: string;
  project: string;
  workflow: string;
  /** Frozen workflow revisions of this project; the newest is never substituted for the selected one. */
  revisions: RevisionChoice[];
  /** What the composer's unsent text belongs to inside the project (the workflow definition): a buffer is never
   offered to another project or workflow. */
  scope?: string;
  designTimeReason?: string;
  /** Open the run (and its operation at an event cursor, on its node) in the run view. */
  onOpenRun?: (run: string, op?: string, cursor?: number, node?: string | null) => void;
  pollMs?: number;
}

const TERMINAL = new Set(["completed", "partial", "blocked", "failed"]);
const bufferKey = (store: string, project: string, scope: string) => `waw.studio.composer.${store}.${project}.${scope}`;
const loadBuffer = (key: string) => sessionStorage.getItem(key) ?? "";
// the mixed inputs of an unsent message, per buffer (kept in memory: pictures are too large for session storage)
const itemBuffers = new Map<string, MixedItem[]>();
const itemNames = (xs: readonly { name: string }[]) => xs.map((x) => x.name).join(", ");
const describe = (e: unknown) => (e instanceof ApiError ? `${e.code}: ${e.message}` : String(e));
/** refused by the server (4xx): a deliberate new request follows; a lost answer (no status: network, timeout) or a
    server error is retried with the same request id */
const refused = (e: unknown) => e instanceof ApiError && e.status >= 400 && e.status < 500;
const denied = (e: unknown) => e instanceof ApiError && (e.status === 403 || e.status === 404);

/* What a buffer's submission is doing, per buffer key, outside the panel: a panel closed and opened again while a
   message is on its way shows it as still sending (and sends nothing twice), and its answer is applied to the buffer
   it was sent from, clearing only the draft it sent (not one written after it). */
interface Sending { text: string; items: string; revision: string }
const sending = new Map<string, Sending>();
/** the request id a lost response is retried with, and the revision it was sent to, until the buffer is edited or
    another revision is chosen (the same id is never sent to another revision) */
const sendKeys = new Map<string, { rid: string; revision: string }>();
/** each buffer's chosen revision: a panel opened again (also while sending, or to retry) keeps it, not the newest */
const chosenRevisions = new Map<string, string>();
/** each buffer's edit generation: a response clears the draft only when it is still the one sent */
const drafts = new Map<string, number>();
/** the last submission's run or error, shown again when the panel opens on the buffer */
const outcomes = new Map<string, { run?: string; error?: string }>();
/** additions to a buffer's inputs that were stopped (the composer closed or showed another buffer meanwhile) */
const stopped = new Map<string, string[]>();
const listeners = new Set<(key: string) => void>();
const notify = (key: string) => { for (const l of listeners) l(key); };
const edited = (key: string) => { drafts.set(key, (drafts.get(key) ?? 0) + 1); sendKeys.delete(key); };

/** The catalog type whose messages carry documents and pictures (`items`); any other message input takes text only. */
const MIXED_TYPE = "MixedMessage";
/** Each frozen revision's message input type (the `request` port the panel sends to), as read from the server. */
const portTypes = new Map<string, string | null>();
async function portType(store: string, revision: string): Promise<string | null> {
  const k = `${store}|${revision}`;
  if (portTypes.has(k)) return portTypes.get(k)!;
  const r = await sget<{ body: { data?: Record<string, { input?: string; type?: string }> } }>(`${storePath(store)}/revisions/${cap(revision)}`);
  const t = Object.values(r.body?.data ?? {}).find((d) => d?.input === "request")?.type ?? null;
  portTypes.set(k, t);
  return t;
}

async function submit(key: string, store: string, project: string, revision: string, text: string, items: MixedItem[]) {
  if (sending.has(key)) return;
  const kept = sendKeys.get(key);
  const rid = kept && kept.revision === revision ? kept.rid : requestId("msg"), gen = drafts.get(key) ?? 0;
  sendKeys.set(key, { rid, revision });
  chosenRevisions.set(key, revision);
  sending.set(key, { text, items: itemNames(items), revision });
  outcomes.delete(key);
  notify(key);
  try {
    const res = await sendMessage(store, { target: "runtime", project, revision, requestId: rid,
                                           message: { text, attachmentRefs: [], contextRefs: [], ...(items.length ? { items: wireItems(items) } : {}) } });
    if (sendKeys.get(key)?.rid === rid) sendKeys.delete(key);
    if ((drafts.get(key) ?? 0) === gen) { sessionStorage.setItem(key, ""); if (items.length) itemBuffers.delete(key); edited(key); }
    outcomes.set(key, { run: res.run });
  } catch (e) {
    // the buffer stays for a deliberate retry; no fictitious run is shown
    if (refused(e) && sendKeys.get(key)?.rid === rid) sendKeys.delete(key);
    outcomes.set(key, { error: describe(e) });
  } finally {
    sending.delete(key);
    notify(key);
  }
}

export function StudioInteractionPanel({ store, project, workflow, revisions, scope = "", designTimeReason, onOpenRun, pollMs = 1500 }: Props) {
  const bkey = bufferKey(store, project, scope);
  // the buffer's chosen revision while it is offered, else the newest
  const pickRevision = (key: string) => {
    const c = sending.get(key)?.revision ?? chosenRevisions.get(key);
    return c && revisions.some((r) => r.revision === c) ? c : revisions[0]?.revision ?? "";
  };
  const [rev, setRev] = useState(() => ({ key: bkey, revision: pickRevision(bkey) }));
  if (rev.key !== bkey) setRev({ key: bkey, revision: pickRevision(bkey) });
  const revision = rev.key === bkey ? rev.revision : pickRevision(bkey);
  const setRevision = (r: string) => { chosenRevisions.set(bkey, r); sendKeys.delete(bkey); setRev({ key: bkey, revision: r }); };
  const [buf, setBuf] = useState(() => ({ key: bkey, text: loadBuffer(bkey) }));
  if (buf.key !== bkey) setBuf({ key: bkey, text: loadBuffer(bkey) }); // another scope: its own buffer, never this one
  const text = buf.key === bkey ? buf.text : loadBuffer(bkey);
  const setText = (t: string) => { setBuf({ key: bkey, text: t }); sessionStorage.setItem(bkey, t); edited(bkey); };
  const [itemBuf, setItemBuf] = useState(() => ({ key: bkey, items: itemBuffers.get(bkey) ?? [] }));
  if (itemBuf.key !== bkey) setItemBuf({ key: bkey, items: itemBuffers.get(bkey) ?? [] });
  const items = itemBuf.key === bkey ? itemBuf.items : itemBuffers.get(bkey) ?? [];
  const setItemsFor = (key: string, xs: MixedItem[]) => {
    if (xs.length) itemBuffers.set(key, xs); else itemBuffers.delete(key);
    edited(key);
    setItemBuf((b) => (b.key === key ? { key, items: xs } : b));
  };
  // the selected revision's message input type: text files and pictures are offered and sent only once it is read
  // and is a MixedMessage (while it is read, or if it cannot be, the message is text only; a failed read is retried)
  const [inputType, setInputType] = useState<{ key: string; type: string | null } | { key: string; error: string } | null>(null);
  const [lookup, setLookup] = useState(0);
  useEffect(() => {
    if (!revision) return;
    const k = `${store}|${revision}`;
    if (portTypes.has(k)) { setInputType({ key: k, type: portTypes.get(k)! }); return; }
    let live = true;
    portType(store, revision).then((type) => { if (live) setInputType({ key: k, type }); })
      .catch((e) => { if (live) setInputType({ key: k, error: describe(e) }); });
    return () => { live = false; };
  }, [store, revision, lookup]);
  const typeNow = inputType?.key === `${store}|${revision}` ? inputType : null;
  const knownType = typeNow && "type" in typeNow ? typeNow : null;
  const typeError = typeNow && "error" in typeNow ? typeNow.error : null;
  const takesItems = knownType?.type === MIXED_TYPE;
  const retryLookup = () => { setInputType(null); setLookup((n) => n + 1); };
  const [reading, setReading] = useState(false);
  useEffect(() => { setReading(false); }, [bkey]); // the inputs being read belong to the other scope's composer
  const [run, setRun] = useState<string | null>(() => outcomes.get(bkey)?.run ?? null);
  const pending = sending.get(bkey) ?? null;
  const [notice, setNotice] = useState<string[]>(() => stopped.get(bkey) ?? []);
  const [tr, setTr] = useState<Transcript | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [others, setOthers] = useState<Wait[]>([]);
  const [error, setError] = useState<string | null>(() => outcomes.get(bkey)?.error ?? null);
  const box = useRef<HTMLTextAreaElement>(null);

  // a revision no longer offered (or offered only now): the chosen one again if it is, else the newest
  useEffect(() => {
    if (!revisions.some((r) => r.revision === revision)) {
      const c = sending.get(bkey)?.revision ?? chosenRevisions.get(bkey);
      setRev({ key: bkey, revision: c && revisions.some((r) => r.revision === c) ? c : revisions[0]?.revision ?? "" });
    }
  }, [revisions, revision, bkey]);
  const clear = useCallback(() => { setTr(null); setQuestions([]); setOthers([]); }, []);
  // another buffer (project or workflow): its own run, draft and submission, never this one's
  const shown = useRef(bkey);
  useEffect(() => {
    if (shown.current === bkey) return;
    shown.current = bkey;
    const o = outcomes.get(bkey);
    setRun(o?.run ?? null); clear(); setError(o?.error ?? null); setNotice(stopped.get(bkey) ?? []);
  }, [bkey, clear]);
  // a submission of this buffer started, or answered (also one sent before this panel was opened)
  useEffect(() => {
    const l = (key: string) => {
      if (key !== shown.current) return;
      setBuf({ key, text: loadBuffer(key) });
      setItemBuf({ key, items: itemBuffers.get(key) ?? [] });
      setNotice(stopped.get(key) ?? []);
      if (sending.has(key)) { setRun(null); clear(); setError(null); return; } // the previous run is not shown under a new message
      const o = outcomes.get(key);
      setRun(o?.run ?? null); setError(o?.error ?? null);
    };
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, [clear]);

  // the run and its questions are read before its transcript: a run read as ended is shown with a transcript read
  // after its end, so with its result (read together, the transcript could be one from before the end), and with
  // nothing left to answer (the questions read alongside could be from before the end). A read that returns after
  // the panel moved on (another run, or closed: `live` false) changes nothing.
  const refresh = useCallback(async (rid: string, live: () => boolean) => {
    try {
      const [v, qs] = await Promise.all([runView(store, rid), openQuestions(store, rid)]);
      const t = await transcript(store, rid);
      if (!live()) return "gone";
      const ended = TERMINAL.has(v.status);
      setTr(t);
      setQuestions(ended ? [] : qs);
      const asked = new Set(qs.map((q) => q.wait));
      setOthers(ended ? [] : (v.waits ?? []).filter((w) => !asked.has(w.wait)));
      return v.status;
    } catch (e) {
      if (!live()) return "gone";
      if (denied(e)) clear(); // access lost: drop what was shown, never fall back to the stale copy
      setError(describe(e));
      return "denied";
    }
  }, [store, clear]);

  // the run is read until it has ended, one read at a time so that none lands after a later one; an answer asks for
  // the next read at once (or right after the one on its way)
  const readNow = useRef(() => {});
  useEffect(() => {
    if (!run) return;
    let live = true, inFlight = false, again = false;
    let timer: number | undefined;
    const loop = async () => {
      window.clearTimeout(timer);
      if (inFlight) { again = true; return; }
      inFlight = true;
      let status: string;
      do { again = false; status = await refresh(run, () => live); } while (live && again && status !== "denied");
      inFlight = false;
      if (live && !TERMINAL.has(status) && status !== "denied") timer = window.setTimeout(() => void loop(), pollMs);
    };
    readNow.current = () => void loop();
    void loop();
    return () => { live = false; readNow.current = () => {}; window.clearTimeout(timer); };
  }, [run, refresh, pollMs]);

  // a revision whose input takes text only is sent the text; the buffer's inputs stay for one that takes them
  const sent = takesItems ? items : [];
  const busy = reading && takesItems;
  const send = () => {
    if ((!text.trim() && !sent.length) || busy || !revision || pending !== null) return;
    stopped.delete(bkey);
    void submit(bkey, store, project, revision, text, sent);
  };
  const cancelled = (key: string) => (names: string[]) => { stopped.set(key, [...(stopped.get(key) ?? []), ...names]); notify(key); };
  const dismiss = () => { stopped.delete(bkey); setNotice([]); };

  return (
    <section className="as-panel as-interaction" aria-label="Interact" data-testid="as-interaction">
      <div role="log" aria-label="Conversation" data-testid="as-ip-transcript">
        {tr?.items.map((i) => (
          <div key={`${i.kind}-${i.cursor}-${"turn" in i ? i.turn : i.op}`} className={`as-ip-item as-ip-${i.kind}`} data-testid={`as-ip-t-${i.kind}`}>
            {i.kind === "message" && <><b className="small">You</b> <span className="as-pre">{i.text}</span>
              {!!i.items?.length && <span className="small muted" data-testid="as-ip-t-items" data-count={i.items.length}> with {i.items.map((x, n) => <span key={n}>{n ? ", " : ""}<code data-testid="as-ip-t-item">{x.name}</code></span>)}</span>}
              {" "}<span className="small muted">version {i.version}</span></>}
            {i.kind === "question" && <><b className="small">Question {i.questionId}</b> <span className="as-pre">{i.prompt}</span> <span className="small muted">fields {i.fields.join(", ")}</span></>}
            {i.kind === "answer" && <><b className="small">Answer to {i.questionId}</b> <span className="as-pre">{i.text}</span></>}
          </div>
        ))}
        {pending !== null && <div className="as-ip-item muted" data-testid="as-ip-pending">sending… <span className="as-pre">{pending.text}</span>{pending.items && <span className="small"> with {pending.items}</span>}</div>}
        {tr?.result && (
          <div className="as-ip-item as-ip-result" data-testid="as-ip-result">
            <b className="small">Result</b> {tr.result.status}{tr.result.exitReason ? ` (${tr.result.exitReason})` : ""}{" "}
            {/* a run stopped between its steps (cancelled, out of budget, access removed) ended at no operation */}
            <button className="btn small" onClick={() => onOpenRun?.(tr.run, tr.result!.op ?? undefined, tr.result!.cursor, tr.result!.node)} data-testid="as-ip-result-op" data-op={tr.result.op ?? ""} data-cursor={tr.result.cursor} data-node={tr.result.node ?? ""}>{tr.result.op ? `operation ${tr.result.op}` : "open run"}</button>
            <pre className="as-pre">{JSON.stringify(tr.result.outputs, null, 2)}</pre>
          </div>
        )}
      </div>
      {questions.map((q) => <QuestionBox key={q.wait} store={store} q={q} onDone={() => readNow.current()} onError={setError} />)}
      {others.length > 0 && (
        <div className="as-block" data-testid="as-ip-other-actions">
          <div className="small muted">Other pending actions of this run (separately scoped; not answered from here)</div>
          {others.map((w) => (
            <div key={w.wait} className="as-row small" data-testid="as-ip-other" data-node={w.node} data-grant={w.grant ?? ""}>
              <span>{w.node}{w.label && w.label !== w.node ? ` (${w.label})` : ""} · needs <code>{w.grant}</code></span>
              {onOpenRun && <button className="btn small" onClick={() => onOpenRun(run ?? w.run)} data-testid="as-ip-other-open">open run</button>}
            </div>
          ))}
        </div>
      )}
      <div className="as-row small" data-testid="as-ip-target">
        <span role="group" aria-label="Interaction mode" className="ncv-seg">
          <button className="btn small toggle on" aria-pressed="true" data-testid="as-ip-runtime">Run Time</button>
          <button className="btn small" disabled aria-pressed="false" data-testid="as-ip-design" title={designTimeReason ?? "Design Time is a later milestone"}>Design Time</button>
        </span>
        <strong>{workflow}</strong>
        {revisions.length ? <>
          <label>Frozen revision{" "}
            <select value={revision} disabled={pending !== null} onChange={(e) => setRevision(e.target.value)} data-testid="as-ip-revision" aria-label="Workflow revision">
              {revisions.map((r) => <option key={r.revision} value={r.revision}>{r.label}</option>)}
            </select>
          </label>
          <span className="muted">Draft edits are excluded.</span>
        </> : <span className="muted">Draft only. Freeze this workflow to start a run.</span>}
      </div>
      {takesItems ? <div className="as-block" data-testid="as-ip-mixed" data-count={items.length}>
        <MixedInputs key={bkey} items={items} disabled={pending !== null}
                     onChange={(xs) => setItemsFor(bkey, xs)} onBusy={setReading} pasteTarget={box} onCancelled={cancelled(bkey)} />
        {notice.length > 0 && (
          <div className="small warn" role="status" data-testid="as-ip-cancelled">
            Not added (the composer was closed or switched while {notice.length === 1 ? "it was" : "they were"} read or written): {notice.join(", ")}. Add {notice.length === 1 ? "it" : "them"} again if needed.{" "}
            <button type="button" className="link-btn" onClick={dismiss} data-testid="as-ip-cancelled-dismiss">Dismiss</button>
          </div>
        )}
      </div> : revision && (
        <div className="as-block small muted" data-testid="as-ip-text-only" data-count={items.length}
             data-state={knownType ? "known" : typeError ? "failed" : "loading"} data-type={knownType?.type ?? ""}>
          {knownType ? <>This revision's input (<code>{knownType.type ?? "untyped"}</code>) takes text only: text files and pictures need a{" "}
            <code>{MIXED_TYPE}</code> input.</>
            : typeError ? <span role="alert" data-testid="as-ip-type-error">The input type of this revision could not be read ({typeError}), so only text can be sent.{" "}
              <button type="button" className="link-btn" onClick={retryLookup} data-testid="as-ip-type-retry">Retry</button></span>
            : <span data-testid="as-ip-type-loading">Checking whether this revision takes text files and pictures… Text can be sent meanwhile.</span>}
          {items.length > 0 && <> {items.length === 1 ? "The input added" : `The ${items.length} inputs added`} ({itemNames(items)}) {items.length === 1 ? "is" : "are"} kept, not sent, for a revision that takes them.</>}
        </div>
      )}
      <form className="as-row" onSubmit={(e) => { e.preventDefault(); void send(); }}>
        <textarea ref={box} value={text} disabled={pending !== null} onChange={(e) => setText(e.target.value)} rows={3}
                  onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }}
                  aria-label="Message" data-testid="as-ip-text"
                  placeholder={takesItems ? "Write a request for the selected workflow, or add text files and pictures" : "Write a request for the selected workflow"} />
        <button className="btn small primary" aria-keyshortcuts="Control+Enter Meta+Enter" title="Ctrl or ⌘ + Enter" disabled={(!text.trim() && !sent.length) || busy || !revision || pending !== null} data-testid="as-ip-send">Start run</button>
      </form>
      {error && <div className="small" role="alert" data-testid="as-ip-error">{error}</div>}
    </section>
  );
}

function QuestionBox({ store, q, onDone, onError }: { store: string; q: Question; onDone: () => void; onError: (m: string) => void }) {
  const [text, setText] = useState("");
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const key = useRef<string | null>(null);
  const submit = async () => {
    key.current = key.current ?? requestId("answer");
    try {
      setReceipt(await answerQuestion(store, q, text, key.current));
      key.current = null;
      setText("");
      onDone();
    } catch (e) {
      if (refused(e)) key.current = null;
      onError(describe(e));
    }
  };
  const deadline = q.deadline ? new Date(q.deadline * 1000).toLocaleString() : null;
  return (
    <form className="as-block" data-testid="as-ip-question" data-unsaved={!!text.trim()} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <div className="small"><b>{q.prompt}</b></div>
      <div className="small muted">
        {q.callPath ?? q.node} · round {q.round ?? "?"} · fields {q.fields.join(", ")}
        {q.turnsLeft !== null ? ` · ${q.turnsLeft} repl${q.turnsLeft === 1 ? "y" : "ies"} left` : ""}{deadline ? ` · until ${deadline}` : ""}
      </div>
      <div className="as-row">
        <input value={text} onChange={(e) => { setText(e.target.value); key.current = null; }} aria-label={`Answer ${q.questionId}`} data-testid="as-ip-answer" />
        <button className="btn small primary" disabled={!text.trim()} data-testid="as-ip-answer-send">Answer</button>
      </div>
      {receipt && <div className="small muted" data-testid="as-ip-receipt">receipt {receipt.receipt} · {receipt.state}</div>}
    </form>
  );
}
