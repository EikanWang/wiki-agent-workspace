/* Validate & Improve → Discuss: the target's one durable conversation. Each message gets one reply from the chosen
   agent CLI (it only answers; it changes nothing). Find gaps asks it to analyse the latest results: the gaps it names
   and the cases it suggests are listed under its reply, and a suggested case is added (or kept as a holdout) here.
   Improvement sessions write their progress notes into the same thread. Holdout cases are never shown to the agent here (only
   a separate judge turn scoring a judged criterion sees a case, one at a time). */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePersistentState } from "../../persist";
import MarkdownView from "../MarkdownView";
import { COMPOSER_HINT, composerKeyDown } from "../keys";
import { AgentReceipt } from "../AgentPreferences";
import type { Message } from "./validateApi";
import { Gaps, criterionText, useVi } from "./ValidateParts";

const POLL_MS = 1500;
const FIND_GAPS = "Find the gaps in the latest results and suggest cases that would catch them.";

export function ValidateDiscuss({ active }: { active: boolean }) {
  const { c, target, readOnly, act, ticks, reload, focus, caseTitle, test, busy, key, agentAction, agentOnce, agentNow, openSession } = useVi();
  // every message read so far, by ID: a read of the latest 500 updates those it has and adds the new ones, and the
  // ones it no longer reaches (pushed out by new arrivals) or an older page read stay
  const [known, setKnown] = useState<Map<string, Message> | null>(null);
  const merge = useCallback((list: Message[]) => setKnown((m) => {
    const n = new Map(m ?? []);
    for (const x of list) n.set(x.id, x);
    return n;
  }), []);
  const messages = useMemo(() => known && [...known.values()].sort((a, b) => a.seq - b.seq), [known]);
  // whether messages older than the earliest one read exist
  const [more, setMore] = useState(false);
  const earliest = useRef(Infinity);
  const [paging, setPaging] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [text, setText] = usePersistentState<string>(`validate.text.${key}`, "");
  const [mode, setMode] = useState<"discuss" | "find-gaps">("discuss");
  const [poll, setPoll] = useState(0);
  const log = useRef<HTMLDivElement>(null);
  // retried replies (id → seq), read on their own until they are done: one older than the latest 500 is not in them
  const retried = useRef<Map<string, number>>(new Map());
  const [watching, setWatching] = useState(0);
  const watch = useCallback((m: Message) => {
    if (m.status === "pending") retried.current.set(m.id, m.seq); else retried.current.delete(m.id);
    setWatching(retried.current.size);
  }, []);
  useEffect(() => { retried.current.clear(); setWatching(0); }, [target.id]);

  useEffect(() => {
    let on = true;
    const watched = [...retried.current.entries()];
    const own = Promise.all(watched.map(([id, seq]) => c.messages(target.id, undefined, { after: seq - 1, limit: 1 })
      .then((r) => r.messages.filter((x) => x.id === id)).catch(() => [] as Message[])));
    Promise.all([c.messages(target.id), own]).then(([r, extra]) => {
      if (!on) return;
      const first = r.messages[0]?.seq ?? Infinity;
      // older than everything read before: its `more` tells whether still older ones exist
      if (first <= earliest.current) { earliest.current = first; setMore(!!r.more); }
      const read = [...extra.flat(), ...r.messages];
      merge(read);
      for (const [id] of watched) {
        const now = read.find((x) => x.id === id);
        if (now && now.status !== "pending") retried.current.delete(id);
      }
      setWatching(retried.current.size);
      setPending(r.pending);
      setFailed(null);
    })
      .catch((e) => { if (on) setFailed(String((e as Error).message ?? e)); });
    return () => { on = false; };
  }, [c, target.id, ticks.message, poll, merge]);
  // a reply under way: read again until it is done (the event bus announces it too)
  useEffect(() => {
    if (!active || (!pending && !watching)) return;
    const t = window.setTimeout(() => setPoll((n) => n + 1), POLL_MS);
    return () => window.clearTimeout(t);
  }, [active, pending, watching, messages]);
  const retry = (m: Message) => void agentAction((agent) => act("Retry", (rid) => c.retry(m.id, rid, agent), ["message"], { retry: m.id, agent }))
    .then((r) => { if (!r) return; merge([r]); watch(r); setPending(true); });
  // the agent a retry runs with: a one-off choice (over the settings now), else the one the reply was sent with
  const retryAgent = (m: Message) => agentOnce ?? m.agent ?? agentNow;
  const loadOlder = useCallback(async () => {
    const first = earliest.current;
    if (first === Infinity) return;
    setPaging(true);
    setPageError(null);
    try {
      const r = await c.messages(target.id, first);
      earliest.current = Math.min(first, r.messages[0]?.seq ?? first);
      merge(r.messages);
      setMore(!!r.more && r.messages.length > 0);
    } catch (e) {
      // not tried again by itself: the user retries
      setPageError(String((e as Error).message ?? e));
    } finally { setPaging(false); }
  }, [c, target.id, merge]);
  // a message asked for (a session's analysis) older than the loaded ones: read back page by page until it is in
  const wanted = focus?.message ?? null;
  useEffect(() => { setPageError(null); }, [wanted, focus?.at]);
  useEffect(() => {
    if (!wanted || !messages || paging || pageError || !more || messages.some((m) => m.id === wanted)) return;
    void loadOlder();
  }, [wanted, messages, paging, pageError, more, loadOlder]);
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
    const r = await agentAction((agent) => act("Send", (rid) => c.send(target.id, body, mode, rid, agent), ["message"], { text: body, mode, agent }));
    if (!r) return;
    setText("");
    merge([r.user, r.reply]);
    setPending(true);
  };
  const adopt = (m: Message, index: number, holdout: boolean) =>
    void act("Add case", (rid) => c.addCase(target.id, { fromMessage: m.id, index, holdout }, rid), ["case", "target"], { fromMessage: m.id, index, holdout });

  return <div className="vi-discuss">
    <div className="vi-log" role="log" aria-label="Discussion" ref={log} data-testid={`${test}-log`} data-pending={pending ? "true" : "false"}>
      {failed && <div className="small error-text" role="alert">The discussion could not be read — {failed}</div>}
      {messages === null && !failed && <div className="small muted">Reading the discussion…</div>}
      {pageError && <div className="small error-text" role="alert" data-testid={`${test}-older-error`}>Earlier messages could not be read — {pageError}{" "}
        <button className="link-btn small" disabled={paging} onClick={() => void loadOlder()} data-testid={`${test}-older-retry`}>Try again</button></div>}
      {more && !pageError && <div className="as-row small"><button className="link-btn small" disabled={paging} onClick={() => void loadOlder()} data-testid={`${test}-older`}>{paging ? "Reading earlier messages…" : "Show earlier messages"}</button></div>}
      {wanted && messages && !more && !shownWanted && <div className="small muted" data-testid={`${test}-message-missing`}>The message asked for is no longer in the discussion.</div>}
      {messages?.length === 0 && <div className="agentsys-empty small muted">Describe a real case that went wrong, or ask the agent to find the gaps in the latest evaluation. The discussion is kept with this target. Holdout cases are never shown to the agent you discuss with or that fixes the design; a judged criterion is scored by a separate judge turn that sees that one case alone.</div>}
      {messages?.map((m) => <div key={m.id} className={`vi-msg vi-msg-${m.role}`} data-testid={`${test}-message`} data-message={m.id} data-role={m.role} data-status={m.status} data-mode={m.mode}>
        <div className="small vi-msg-who">
          <b>{m.role === "user" ? "You" : m.role === "system" || m.mode === "session" ? "Session" : "Agent"}</b>
          {m.agent && m.role === "agent" && <span className="muted" data-testid={`${test}-message-agent`}> · {m.agent.provider || m.agent.system_id ? <AgentReceipt config={m.agent} /> : "default agent"}</span>}
          {m.mode === "find-gaps" && <span className="muted"> · find gaps</span>}
          {m.sessionId && <button className="link-btn small" onClick={() => void openSession(m.sessionId!)} data-testid={`${test}-message-session`}>open session</button>}
        </div>
        {m.status === "pending" ? <div className="small muted" role="status">Thinking…</div>
          : m.text ? <MarkdownView text={m.text} /> : null}
        {m.status === "failed" && <div className="small error-text" role="alert">{m.error ?? "The agent did not answer."}{" "}
          {m.role === "agent" && m.mode !== "session" && <>
            <button className="btn small" disabled={!!readOnly || !!busy} data-testid={`${test}-retry`} onClick={() => retry(m)}>Retry</button>
            <span className="small muted" data-testid={`${test}-retry-agent`} data-source={agentOnce ? "action" : m.agent ? "message" : "settings"}
              data-provider={retryAgent(m).provider ?? ""} data-model={retryAgent(m).model ?? ""}>{" "}with {retryAgent(m).provider || retryAgent(m).system_id
                ? <AgentReceipt config={retryAgent(m)} /> : "the default agent"}{agentOnce ? " (your choice for the next action)" : m.agent ? " (as it was sent)" : ""}</span>
          </>}</div>}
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
