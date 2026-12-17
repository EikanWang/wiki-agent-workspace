/* The debugger panes of a selected run (V13/UIX-04): data (the versions committed by the cut), computation (the
   activations), control (the routes taken) and checks (the verdicts), all read from one commit cut of the server
   (`GET runs/{run}/cut`), so they always agree. Pinning (an event, a verdict, a focused version, or Pin) keeps that
   cut: while the run goes on only the new-activity indication changes, and Live returns to the latest commit only
   when asked for. Every read is numbered and only the newest is shown — a slow (stale) reply never moves the cut
   or the focus. The focused version's producer chain is read at the same cut. */
import { useCallback, useEffect, useRef, useState } from "react";
import { sget, spost, storePath } from "../agentStudioApi";
import { cap, errText, TechDetails, textOf } from "./common";

interface CutEvent { cursor: number; run: string; callPath: string | null; kind: string; round: number | null; node: string | null; attempt: number | null; outcome: string | null; route: Record<string, unknown> | null }
interface CutVersion { version: string; run: string; callPath: string | null; data: string; round: number | null; type: unknown; node: string | null; value: unknown; cursor: number }
interface CutVerdict { run: string; rule: string; site: string; cursor: number; verdict: string; severity?: string; status?: string }
interface Cut { run: string; cut: string; cursor: number; commit: number; head: number; live: boolean; newer: number; focus: string | null; events: CutEvent[]; versions: CutVersion[]; verdicts: CutVerdict[]; positions: { run: string; callPath: string; kind: string; node: string | null; round: number | null }[] }
interface Link { version?: string; data?: string; node?: string | null; how?: string; round?: number | null }

const where = (callPath: string | null) => (callPath ? `${callPath}/` : "");

export default function StudioDebugPanes({ store, run, stamp, done, onPinned }: { store: string; run: string; stamp: string; done: boolean; onPinned: (pinned: boolean) => void }) {
  const base = `${storePath(store)}/runs/${cap(run)}`;
  const [cut, setCut] = useState<Cut | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [trace, setTrace] = useState<Link[] | null>(null);
  const pinned = useRef<string | null>(null);
  const seq = useRef(0);
  const polling = useRef(false);
  // only the answer to the newest action is shown: an older one arriving later is dropped, and a re-read of the
  // current cut (`poll`) never supersedes an action
  const acting = useRef(0);
  const show = useCallback(async (read: () => Promise<Cut>, poll?: "reread" | "tick", pinResult = !poll) => {
    if ((poll === "tick" && polling.current) || (poll && acting.current)) return;
    const n = poll ? seq.current : ++seq.current;
    if (poll === "tick") polling.current = true;
    if (!poll) acting.current++;
    try {
      const c = await read().finally(() => { if (!poll) acting.current--; });
      if (n !== seq.current || (poll && acting.current)) return;
      // The server's live flag means "at the head". Pinning today's head must still
      // hold it when the next event arrives, until the user explicitly chooses Live.
      const hold = poll ? pinned.current !== null : pinResult;
      pinned.current = hold ? c.cut : null;
      onPinned(hold);
      setCut({ ...c, live: !hold });
      setErr(null);
    } catch (e) { if (n === seq.current) setErr(errText(e)); } finally { if (poll === "tick") polling.current = false; }
  }, [onPinned]);
  const refresh = useCallback((poll: "reread" | "tick" = "reread") => show(() => sget<Cut>(`${base}/cut${pinned.current ? `?at=${cap(pinned.current)}` : ""}`), poll), [base, show]);
  const pin = (cursor: number, focus?: string) => { setTrace(null); return show(() => spost<Cut>(`${base}/pin`, { cursor, ...(focus ? { focus } : {}) })); };
  const live = () => { setTrace(null); return show(() => sget<Cut>(`${base}/cut`), undefined, false); };
  const step = (direction: "prev" | "next") => cut && show(() => sget<Cut>(`${base}/history?direction=${direction}&at=${cap(cut.cut)}`));
  useEffect(() => { pinned.current = null; setCut(null); setTrace(null); return () => { seq.current++; }; }, [run]);
  useEffect(() => { void refresh(); }, [refresh, stamp]);
  useEffect(() => {
    if (done) return;
    const t = window.setInterval(() => void refresh("tick"), 1000);
    return () => window.clearInterval(t);
  }, [refresh, done]);
  const producer = async (version: string) => {
    if (!cut) return;
    try {
      const r = await sget<{ chain: Link[] }>(`${base}/producer/${cap(version)}?at=${cap(cut.cut)}`);
      setTrace(r.chain);
      setErr(null);
    } catch (e) { setTrace(null); setErr(errText(e)); }
  };
  if (!cut) return <div className="small muted" data-testid="as-dbg">{err ?? "…"}</div>;
  const routes = cut.events.filter((e) => e.route);
  const focused = cut.versions.find((v) => v.version === cut.focus) ?? null;
  return (
    <div className="as-dbg" data-testid="as-dbg" data-live={cut.live ? "true" : "false"} data-commit={cut.commit} data-cut={cut.cut} data-focus={cut.focus ?? ""} data-newer={cut.newer}>
      <div className="as-row small" role="toolbar" aria-label="Cut">
        <span data-testid="as-dbg-state">{cut.live ? `live · event ${cut.commit}` : `pinned at event ${cut.commit}`}</span>
        <button className="btn small" disabled={!cut.live} onClick={() => void pin(cut.commit)} data-testid="as-dbg-pin">Pin</button>
        <button className="btn small" onClick={() => void step("prev")} data-testid="as-dbg-prev" title="The previous commit">◂</button>
        <button className="btn small" onClick={() => void step("next")} data-testid="as-dbg-next" title="The next commit">▸</button>
        {!cut.live && cut.newer > 0 && <span className="badge" role="status" data-testid="as-dbg-newer" data-newer={cut.newer}>{cut.newer} newer event{cut.newer === 1 ? "" : "s"}</span>}
        <button className="btn small" disabled={cut.live} onClick={() => void live()} data-testid="as-dbg-live">Live</button>
        {err && <span className="small error-text" data-testid="as-dbg-error">{err}</span>}
      </div>
      <div className="as-dbg-panes" style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 8 }}>
        <section data-testid="as-dbg-data" aria-label="Data">
          <h5>Data</h5>
          <ul className="as-list small">{cut.versions.map((v) => (
            <li key={v.version}><button className={v.version === cut.focus ? "active" : ""} onClick={() => void pin(cut.commit, v.version)} data-testid="as-dbg-version" data-data={v.data} data-version={v.version} data-focused={v.version === cut.focus ? "true" : "false"}>
              <code>{where(v.callPath)}{v.data}</code>{v.round ? ` R${v.round}` : ""} = {textOf(v.value)}</button></li>
          ))}</ul>
          {focused && <div className="small">
            <button className="link-btn" onClick={() => void producer(focused.version)} data-testid="as-dbg-producer">producer of {focused.data}</button>
            {trace && <ol className="small" data-testid="as-dbg-trace">{trace.map((l, i) => <li key={i} data-testid="as-dbg-link" data-how={l.how ?? ""} data-data={l.data ?? ""}>{l.data ?? "a recorded value"}{l.node ? ` at ${l.node}` : ""} · {l.how}{l.version && <TechDetails rows={[["Value version", l.version]]} />}</li>)}</ol>}
          </div>}
        </section>
        <section data-testid="as-dbg-computation" aria-label="Computation">
          <h5>Computation</h5>
          <ul className="as-list small">{cut.events.filter((e) => e.kind !== "start").map((e) => (
            <li key={e.cursor}><button onClick={() => void pin(e.cursor)} data-testid="as-dbg-event" data-cursor={e.cursor} data-kind={e.kind} data-node={e.node ?? ""}>
              {e.cursor}. {e.kind} <code>{where(e.callPath)}{e.node}</code>{e.round ? ` R${e.round}` : ""}{e.attempt && e.attempt > 1 ? ` #${e.attempt}` : ""}{e.outcome ? ` → ${e.outcome}` : ""}</button></li>
          ))}</ul>
        </section>
        <section data-testid="as-dbg-control" aria-label="Control">
          <h5>Control</h5>
          <ul className="as-list small">{routes.map((e) => (
            <li key={e.cursor} data-testid="as-dbg-route" data-node={e.node ?? ""} data-to={textOf(Object.values(e.route ?? {})[0])}>
              <code>{e.node}</code> {Object.entries(e.route ?? {}).map(([k, t]) => `${k} ${textOf(t)}`).join(", ")}</li>
          ))}</ul>
          <ul className="as-list small">{cut.positions.map((p) => <li key={p.run} data-testid="as-dbg-position" data-kind={p.kind}>{p.callPath || "root"}: {p.kind}{p.node ? ` at ${p.node}` : ""}</li>)}</ul>
        </section>
        <section data-testid="as-dbg-checks" aria-label="Checks">
          <h5>Checks</h5>
          <ul className="as-list small">{cut.verdicts.map((v, i) => (
            <li key={`${v.rule}-${v.cursor}-${i}`}><button onClick={() => void pin(v.cursor)} data-testid="as-dbg-verdict" data-rule={v.rule} data-verdict={v.verdict} data-cursor={v.cursor}>
              {v.rule} at <code>{v.site}</code>: {v.status === "unknown" ? "skipped" : v.verdict}{v.severity === "warning" ? " (warning)" : ""}</button></li>
          ))}</ul>
          {!cut.verdicts.length && <div className="small muted">no checks by this cut</div>}
        </section>
      </div>
    </div>
  );
}
