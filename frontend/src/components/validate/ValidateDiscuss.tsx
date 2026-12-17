/* Validate & Improve → Discuss: the target's one durable conversation. Each message gets one reply from the chosen
   agent CLI (it only answers; it changes nothing). Find gaps asks it to analyse the latest results: the gaps it names
   and the cases it suggests are listed under its reply, and a suggested case is added (or kept as a holdout) here.
   Improvement sessions write their progress notes into the same thread. Holdout cases are never shown to the agent here (only
   a separate judge turn scoring a judged criterion sees a case, one at a time). */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePersistentState } from "../../persist";
import MarkdownView from "../MarkdownView";
import { COMPOSER_HINT, composerKeyDown } from "../keys";
import { answeringWith } from "../studio/AgentCliChoice";
import type { Message } from "./validateApi";
import { Gaps, criterionText, sessionTab, useVi } from "./ValidateParts";

const POLL_MS = 1500;
const FIND_GAPS = "Find the gaps in the latest results and suggest cases that would catch them.";

export function ValidateDiscuss({ active }: { active: boolean }) {
  const { c, target, readOnly, act, ticks, reload, go, focus, caseTitle, test, busy, key, agentReady, sessions } = useVi();
  const [latest, setMessages] = useState<Message[] | null>(null);
  // older pages read on demand (the server sends the latest 500): kept while the latest are read again
  const [older, setOlder] = useState<Message[]>([]);
  const [moreLatest, setMoreLatest] = useState(false);
  const [moreOlder, setMoreOlder] = useState<boolean | null>(null);
  const [paging, setPaging] = useState(false);
  const messages = useMemo(() => {
    if (!latest) return null;
    const first = latest[0]?.seq ?? Infinity;
    return [...older.filter((m) => m.seq < first), ...latest];
  }, [latest, older]);
  const more = older.length ? !!moreOlder : moreLatest;
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [text, setText] = usePersistentState<string>(`validate.text.${key}`, "");
  const [mode, setMode] = useState<"discuss" | "find-gaps">("discuss");
  const [poll, setPoll] = useState(0);
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let on = true;
    c.messages(target.id).then((r) => { if (on) { setMessages(r.messages); setMoreLatest(!!r.more); setPending(r.pending); setFailed(null); } })
      .catch((e) => { if (on) setFailed(String((e as Error).message ?? e)); });
    return () => { on = false; };
  }, [c, target.id, ticks.message, poll]);
  // a reply under way: read again until it is done (the event bus announces it too)
  useEffect(() => {
    if (!active || !pending) return;
    const t = window.setTimeout(() => setPoll((n) => n + 1), POLL_MS);
    return () => window.clearTimeout(t);
  }, [active, pending, messages]);
  const loadOlder = useCallback(async (): Promise<boolean> => {
    const first = messages?.[0]?.seq;
    if (first === undefined) return false;
    setPaging(true);
    try {
      const r = await c.messages(target.id, first);
      setOlder((l) => [...r.messages, ...l.filter((m) => m.seq >= first)]);
      setMoreOlder(!!r.more);
      return !!r.more;
    } catch (e) {
      setFailed(String((e as Error).message ?? e));
      return false;
    } finally { setPaging(false); }
  }, [c, target.id, messages]);
  // a message asked for (a session's analysis) older than the loaded ones: read back page by page until it is in
  const wanted = focus?.message ?? null;
  useEffect(() => {
    if (!wanted || !messages || paging || !more || messages.some((m) => m.id === wanted)) return;
    void loadOlder();
  }, [wanted, messages, paging, more, loadOlder]);
  // a new last message: scroll to the end; a message asked for: scroll to it (older pages keep the place)
  const lastId = messages?.[messages.length - 1]?.id ?? "";
  const shownWanted = !!wanted && !!messages?.some((m) => m.id === wanted);
  useEffect(() => {
    const el = log.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lastId, active]);
  useEffect(() => {
    const want = wanted && log.current?.querySelector(`[data-message="${CSS.escape(wanted)}"]`);
    if (want) (want as HTMLElement).scrollIntoView({ block: "start" });
  }, [wanted, shownWanted, focus?.at, active]);

  const canTalk = !readOnly && target.agent.available && !pending;
  const send = async () => {
    const body = text.trim() || (mode === "find-gaps" ? FIND_GAPS : "");
    if (!body || !canTalk || busy) return;
    if (!(await agentReady())) return;
    const r = await act("Send", (rid) => c.send(target.id, body, mode, rid), ["message"], { text: body, mode });
    if (!r) return;
    setText("");
    setMessages((l) => [...(l ?? []).filter((m) => m.id !== r.user.id && m.id !== r.reply.id), r.user, r.reply]);
    setPending(true);
  };
  const adopt = (m: Message, index: number, holdout: boolean) =>
    void act("Add case", (rid) => c.addCase(target.id, { fromMessage: m.id, index, holdout }, rid), ["case", "target"], { fromMessage: m.id, index, holdout });

  return <div className="vi-discuss">
    <div className="vi-log" role="log" aria-label="Discussion" ref={log} data-testid={`${test}-log`} data-pending={pending ? "true" : "false"}>
      {failed && <div className="small error-text" role="alert">The discussion could not be read — {failed}</div>}
      {messages === null && !failed && <div className="small muted">Reading the discussion…</div>}
      {more && <div className="as-row small"><button className="link-btn small" disabled={paging} onClick={() => void loadOlder()} data-testid={`${test}-older`}>{paging ? "Reading earlier messages…" : "Show earlier messages"}</button></div>}
      {wanted && messages && !more && !shownWanted && <div className="small muted" data-testid={`${test}-message-missing`}>The message asked for is no longer in the discussion.</div>}
      {messages?.length === 0 && <div className="agentsys-empty small muted">Describe a real case that went wrong, or ask the agent to find the gaps in the latest evaluation. The discussion is kept with this target. Holdout cases are never shown to the agent you discuss with or that fixes the design; a judged criterion is scored by a separate judge turn that sees that one case alone.</div>}
      {messages?.map((m) => <div key={m.id} className={`vi-msg vi-msg-${m.role}`} data-testid={`${test}-message`} data-message={m.id} data-role={m.role} data-status={m.status} data-mode={m.mode}>
        <div className="small vi-msg-who">
          <b>{m.role === "user" ? "You" : m.role === "system" || m.mode === "session" ? "Session" : "Agent"}</b>
          {m.agent && m.role === "agent" && <span className="muted"> · {answeringWith(m.agent) || "default agent"}</span>}
          {m.mode === "find-gaps" && <span className="muted"> · find gaps</span>}
          {m.sessionId && <button className="link-btn small" onClick={() => go(sessionTab(sessions, m.sessionId!), { session: m.sessionId! })} data-testid={`${test}-message-session`}>open session</button>}
        </div>
        {m.status === "pending" ? <div className="small muted" role="status">Thinking…</div>
          : m.text ? <MarkdownView text={m.text} /> : null}
        {m.status === "failed" && <div className="small error-text" role="alert">{m.error ?? "The agent did not answer."}{" "}
          {m.role === "agent" && m.mode !== "session" && <button className="btn small" disabled={!!readOnly || !!busy} data-testid={`${test}-retry`}
            onClick={() => void agentReady().then((ok) => ok ? act("Retry", (rid) => c.retry(m.id, rid), ["message"], { retry: m.id }) : undefined).then((r) => { if (r) setPending(true); })}>Retry</button>}</div>}
        <Gaps gaps={m.gaps} caseTitle={caseTitle} />
        {m.suggestedCases.length > 0 && <div className="vi-suggested" data-testid={`${test}-suggested`}>
          <div className="small"><b>Suggested cases</b></div>
          {m.suggestedCases.map((s, i) => <div key={i} className="vi-suggestion small" data-testid={`${test}-suggestion`}>
            <details className="vi-suggestion-body" data-testid={`${test}-suggestion-detail`}>
              <summary><b>{s.title}</b> · {(s.criteria ?? []).length} criteri{(s.criteria ?? []).length === 1 ? "on" : "a"}{s.holdout ? " · suggested as a holdout" : ""}</summary>
              {s.notes && <div className="muted">{s.notes}</div>}
              <div><b>Input</b></div>
              <pre className="as-pre vi-json" data-testid={`${test}-suggestion-input`}>{JSON.stringify(s.input ?? {}, null, 2)}</pre>
              <div><b>Criteria</b></div>
              <ul className="vi-criteria-results" data-testid={`${test}-suggestion-criteria`}>{(s.criteria ?? []).map((k, n) => <li key={n} data-kind={k.kind}><code>{k.id ?? `c${n + 1}`}</code> {criterionText(k)}</li>)}</ul>
              <div className="muted">Adding it checks it like a case you write; edit it afterwards under Cases.</div>
            </details>
            <span className="spacer" />
            <button className="btn small" disabled={!!readOnly || !!busy} onClick={() => adopt(m, i, false)} data-testid={`${test}-adopt`}>Add case</button>
            <button className="btn small" disabled={!!readOnly || !!busy} onClick={() => adopt(m, i, true)} data-testid={`${test}-adopt-holdout`}
              title="Kept from the discussing and fixing agent: it only checks that a fix generalises (a judge turn scoring its judged criteria sees it alone)">Add as holdout</button>
          </div>)}
        </div>}
      </div>)}
    </div>
    <form className="vi-composer" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <div className="as-row small" role="radiogroup" aria-label="What the agent does">
        <button type="button" role="radio" aria-checked={mode === "discuss"} className={`btn small${mode === "discuss" ? " toggle on" : ""}`} onClick={() => setMode("discuss")} data-testid={`${test}-say-discuss`}
          title="Talk about the workflow and the real cases">Discuss</button>
        <button type="button" role="radio" aria-checked={mode === "find-gaps"} className={`btn small${mode === "find-gaps" ? " toggle on" : ""}`} onClick={() => setMode("find-gaps")} data-testid={`${test}-say-gaps`}
          title="Analyse the latest results: the gaps and the cases that would catch them">Find gaps</button>
        <button type="button" className="btn small" onClick={() => reload("message")} data-testid={`${test}-log-refresh`}>Refresh</button>
      </div>
      <textarea rows={3} value={text} disabled={!!readOnly} onChange={(e) => setText(e.target.value)} maxLength={8000} aria-label="Message" data-testid={`${test}-text`}
        onKeyDown={(e) => composerKeyDown(e, () => void send(), setText)}
        placeholder={mode === "find-gaps" ? "Optional: what to look for (empty: the latest results)" : "Describe what happened and what should have happened"} />
      <div className="as-row">
        <span className="small muted">{pending ? "The agent is answering…" : !target.agent.available ? "No agent can answer here." : COMPOSER_HINT}</span>
        <span className="spacer" />
        <button className="btn small primary" disabled={!canTalk || !!busy || (mode === "discuss" && !text.trim())} data-testid={`${test}-send`}>{mode === "find-gaps" ? "Find gaps" : "Send"}</button>
      </div>
    </form>
  </div>;
}

