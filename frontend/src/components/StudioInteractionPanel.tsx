/* The Interaction Panel (Run Time): one composer per store tab, an explicit target (Run Time; Design Time is shown and
   disabled), the selected frozen workflow revision, the transcript of the current run projected from its event log,
   the open clarification questions with their own answer box, and the run's other pending actions listed separately
   (an approval is never given from the composer). Mounted as the Interact tab of the Designer's dock. */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api";
import { requestId } from "./agentStudioApi";
import type { Wait } from "./agentStudioApi";
import { answerQuestion, openQuestions, runView, sendMessage, transcript } from "./studioInteractionApi";
import type { Question, Receipt, Target, Transcript } from "./studioInteractionApi";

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
const describe = (e: unknown) => (e instanceof ApiError ? `${e.code}: ${e.message}` : String(e));
const denied = (e: unknown) => e instanceof ApiError && (e.status === 403 || e.status === 404);

export function StudioInteractionPanel({ store, project, workflow, revisions, scope = "", designTimeReason, onOpenRun, pollMs = 1500 }: Props) {
  const target: Target = "runtime";
  const [revision, setRevision] = useState<string>(revisions[0]?.revision ?? "");
  const bkey = bufferKey(store, project, scope);
  const [buf, setBuf] = useState(() => ({ key: bkey, text: loadBuffer(bkey) }));
  if (buf.key !== bkey) setBuf({ key: bkey, text: loadBuffer(bkey) }); // another scope: its own buffer, never this one
  const text = buf.key === bkey ? buf.text : loadBuffer(bkey);
  const setText = (t: string) => { setBuf({ key: bkey, text: t }); sessionStorage.setItem(bkey, t); };
  const [run, setRun] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [tr, setTr] = useState<Transcript | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [others, setOthers] = useState<Wait[]>([]);
  const [error, setError] = useState<string | null>(null);
  // a lost response is retried with the same request id; any edit of the text makes a new, deliberate submission
  const sendKey = useRef<string | null>(null);

  useEffect(() => {
    if (!revisions.some((r) => r.revision === revision)) setRevision(revisions[0]?.revision ?? "");
  }, [revisions, revision]);
  // another project: its run and cached fields are not this project's
  useEffect(() => { setRun(null); setTr(null); setQuestions([]); setOthers([]); setError(null); }, [store, project]);

  const clear = useCallback(() => { setTr(null); setQuestions([]); setOthers([]); }, []);

  const refresh = useCallback(async (rid: string) => {
    try {
      const [t, qs, v] = await Promise.all([transcript(store, rid), openQuestions(store, rid), runView(store, rid)]);
      setTr(t);
      setQuestions(qs);
      const asked = new Set(qs.map((q) => q.wait));
      setOthers((v.waits ?? []).filter((w) => !asked.has(w.wait)));
      return v.status;
    } catch (e) {
      if (denied(e)) clear(); // access lost: drop what was shown, never fall back to the stale copy
      setError(describe(e));
      return "denied";
    }
  }, [store, clear]);

  useEffect(() => {
    if (!run) return;
    let live = true;
    let timer: number | undefined;
    const loop = async () => {
      const status = await refresh(run);
      if (live && !TERMINAL.has(status) && status !== "denied") timer = window.setTimeout(() => void loop(), pollMs);
    };
    void loop();
    return () => { live = false; if (timer) window.clearTimeout(timer); };
  }, [run, refresh, pollMs]);

  const send = async () => {
    const body = text;
    if (!body.trim() || !revision || pending !== null) return;
    sendKey.current = sendKey.current ?? requestId("msg");
    setPending(body);
    setError(null);
    setRun(null);
    clear(); // the previous run's transcript is not shown under a new message
    try {
      const res = await sendMessage(store, { target, project, revision, requestId: sendKey.current,
                                             message: { text: body, attachmentRefs: [], contextRefs: [] } });
      sendKey.current = null;
      setPending(null);
      setBuf({ key: bkey, text: "" });
      sessionStorage.setItem(bkey, "");
      setRun(res.run);
    } catch (e) {
      // the buffer stays for a deliberate retry; no fictitious run is shown
      setPending(null);
      setError(describe(e));
      if (e instanceof ApiError && e.status < 500) sendKey.current = null;
    }
  };

  return (
    <section className="as-panel as-interaction" aria-label="Interact" data-testid="as-interaction">
      <div role="log" aria-label="Conversation" data-testid="as-ip-transcript">
        {tr?.items.map((i) => (
          <div key={`${i.kind}-${i.cursor}-${"turn" in i ? i.turn : i.op}`} className={`as-ip-item as-ip-${i.kind}`} data-testid={`as-ip-t-${i.kind}`}>
            {i.kind === "message" && <><b className="small">You</b> <span className="as-pre">{i.text}</span> <span className="small muted">version {i.version}</span></>}
            {i.kind === "question" && <><b className="small">Question {i.questionId}</b> <span className="as-pre">{i.prompt}</span> <span className="small muted">fields {i.fields.join(", ")}</span></>}
            {i.kind === "answer" && <><b className="small">Answer to {i.questionId}</b> <span className="as-pre">{i.text}</span></>}
          </div>
        ))}
        {pending !== null && <div className="as-ip-item muted" data-testid="as-ip-pending">sending… <span className="as-pre">{pending}</span></div>}
        {tr?.result && (
          <div className="as-ip-item as-ip-result" data-testid="as-ip-result">
            <b className="small">Result</b> {tr.result.status}{tr.result.exitReason ? ` (${tr.result.exitReason})` : ""}{" "}
            <button className="btn small" onClick={() => onOpenRun?.(tr.run, tr.result!.op, tr.result!.cursor, tr.result!.node)} data-testid="as-ip-result-op" data-op={tr.result.op} data-cursor={tr.result.cursor} data-node={tr.result.node ?? ""}>operation {tr.result.op}</button>
            <pre className="as-pre">{JSON.stringify(tr.result.outputs, null, 2)}</pre>
          </div>
        )}
      </div>
      {questions.map((q) => <QuestionBox key={q.wait} store={store} q={q} onDone={() => run && void refresh(run)} onError={setError} />)}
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
            <select value={revision} disabled={pending !== null} onChange={(e) => { setRevision(e.target.value); sendKey.current = null; }} data-testid="as-ip-revision" aria-label="Workflow revision">
              {revisions.map((r) => <option key={r.revision} value={r.revision}>{r.label}</option>)}
            </select>
          </label>
          <span className="muted">Draft edits are excluded.</span>
        </> : <span className="muted">Draft only. Freeze this workflow to start a run.</span>}
      </div>
      <form className="as-row" onSubmit={(e) => { e.preventDefault(); void send(); }}>
        <textarea value={text} disabled={pending !== null} onChange={(e) => { setText(e.target.value); sendKey.current = null; }} rows={3}
                  onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }}
                  aria-label="Message" data-testid="as-ip-text" placeholder="Write a request for the selected workflow" />
        <button className="btn small primary" aria-keyshortcuts="Control+Enter Meta+Enter" title="Ctrl or ⌘ + Enter" disabled={!text.trim() || !revision || pending !== null} data-testid="as-ip-send">Start run</button>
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
      if (e instanceof ApiError && e.status < 500) key.current = null;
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
