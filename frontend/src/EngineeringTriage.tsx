import { useEffect, useRef, useState } from "react";
import { ApiError, post } from "./api";
import { confirmAction } from "./components/Confirm";

/** One suggestion of the agent for a backlog item; nothing changes until the owner applies it. */
export interface TriageSuggestion {
  id: string;
  priority: "high" | "medium" | "low";
  depends_on: string[];
  conflicts: string[];
  category: string;
  complexity: string;
  duplicate_of: string;
  reason: string;
}

type RowState = "applying" | "applied" | "dismissed" | { error: string };

/**
 * AI triage of the selected backlog items: asks the configured agent (read-only) for priority, dependency, conflict
 * key, category, complexity and duplicate suggestions, shows each with its reason and lets the owner apply the
 * scheduling fields (priority, depends on, conflicts) of a suggestion explicitly. A suggestion keeps the item's
 * current dependencies and conflict keys and only adds to them. A duplicate is only shown: it never closes an item.
 * `names` (item ID → issue title) shows titles instead of IDs where it has them.
 */
export function EngineeringTriage({ repoId, ids, onRefresh, names }: { repoId: string; ids: string[]; onRefresh: () => void; names?: Record<string, string> }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<TriageSuggestion[] | null>(null);
  const [asked, setAsked] = useState<string[]>([]);
  const [rows, setRows] = useState<Record<string, RowState>>({});
  const [applying, setApplying] = useState(false);
  // a new repository (or a cleared list) starts a new generation: answers of an older one are dropped
  const gen = useRef(0);
  const inFlight = useRef(false); // (a second click before the next render sees the lock)
  const locked = busy || applying;

  useEffect(() => {
    gen.current += 1;
    inFlight.current = false;
    setSuggestions(null); setRows({}); setErr(null); setBusy(false); setApplying(false);
    return () => { gen.current += 1; }; // stop a batch if the selected items or their saved scheduling fields change
  }, [repoId]);

  const name = (id: string) => names?.[id] || id;
  const ref = (id: string) => names?.[id]
    ? <span title={id}>{names[id]}</span>
    : <span className="mono">{id}</span>;
  const list = (xs: string[]) => xs.length ? xs.map((x, i) => <span key={x}>{i ? ", " : ""}{ref(x)}</span>) : "none";

  const clear = () => { gen.current += 1; setSuggestions(null); setRows({}); setErr(null); };

  const run = async () => {
    if (!ids.length || locked || inFlight.current) return;
    const g = gen.current;
    const ok = await confirmAction({
      title: "Suggest triage",
      message: `The titles, labels and descriptions of ${ids.length} selected item${ids.length === 1 ? "" : "s"} are sent to the agent `
        + "configured for this task (secret-looking text is masked). The agent only suggests; nothing changes until you apply a suggestion.",
      confirmLabel: "Send to the agent", danger: false,
    });
    if (!ok || g !== gen.current) return;
    const asking = [...ids];
    setBusy(true);
    setErr(null);
    try {
      const r = await post<{ suggestions: TriageSuggestion[] }>(`/engineering/repos/${encodeURIComponent(repoId)}/triage`, { ids: asking });
      if (g !== gen.current) return;
      setSuggestions(r.suggestions ?? []);
      setAsked(asking);
      setRows({});
    } catch (e) {
      if (g === gen.current) setErr((e as ApiError).message);
    } finally {
      if (g === gen.current) setBusy(false);
    }
  };

  const applyOne = async (s: TriageSuggestion, g: number) => {
    setRows((r) => ({ ...r, [s.id]: "applying" }));
    try {
      await post(`/engineering/items/${encodeURIComponent(s.id)}/edit`, { priority: s.priority, depends_on: s.depends_on, conflicts: s.conflicts });
      if (g === gen.current) setRows((r) => ({ ...r, [s.id]: "applied" }));
      return true;
    } catch (e) {
      if (g === gen.current) setRows((r) => ({ ...r, [s.id]: { error: (e as ApiError).message } }));
      return false;
    }
  };

  /** Applies the given suggestions one after another; every control stays locked until the last one is done. */
  const apply = async (batch: TriageSuggestion[]) => {
    if (locked || inFlight.current || !batch.length) return;
    const g = gen.current;
    inFlight.current = true;
    setApplying(true);
    let any = false;
    try {
      for (const s of batch) {
        if (g !== gen.current) break;
        any = (await applyOne(s, g)) || any;
      }
    } finally {
      if (g === gen.current) { inFlight.current = false; setApplying(false); }
    }
    if (any) onRefresh();
  };

  const pending = (suggestions ?? []).filter((s) => rows[s.id] === undefined || typeof rows[s.id] === "object");
  const missing = suggestions ? asked.filter((id) => !suggestions.some((s) => s.id === id)) : [];

  return (
    <div className="engineering-triage" data-testid="engineering-triage">
      <div className="row">
        <button className="btn" disabled={!ids.length || locked} onClick={run} data-testid="triage-run"
          title={ids.length ? "Ask the agent for scheduling suggestions" : "Select backlog items first"}>
          {busy ? "Asking the agent…" : `Suggest triage${ids.length ? ` (${ids.length})` : ""}`}
        </button>
        {suggestions && pending.length > 1 && (
          <button className="btn" disabled={locked} onClick={() => apply(pending)} data-testid="triage-apply-all">Apply all ({pending.length})</button>
        )}
        {suggestions && <button className="btn" disabled={locked} onClick={clear} data-testid="triage-clear">Clear</button>}
        <span className="spacer" />
      </div>
      {err && <div className="error-text" role="alert" data-testid="triage-error">{err}</div>}
      {suggestions && !suggestions.length && <div className="muted small" data-testid="triage-empty">The agent made no usable suggestion.</div>}
      {suggestions && suggestions.length > 0 && (
        <ul className="triage-list" data-testid="triage-list">
          {suggestions.map((s) => {
            const st = rows[s.id];
            if (st === "dismissed") return null;
            return (
              <li key={s.id} className="triage-item" data-testid={`triage-item-${s.id}`}>
                <div className="row">
                  <strong title={s.id}>{name(s.id)}</strong>
                  {names?.[s.id] && <span className="mono muted small">{s.id}</span>}
                  <span className="chip" data-testid="triage-priority">{s.priority}</span>
                  {s.category && <span className="chip">{s.category}</span>}
                  {s.complexity && <span className="chip">{s.complexity}</span>}
                  <span className="spacer" />
                  {st === "applied" ? <span className="muted small">Applied</span> : (
                    <>
                      <button className="btn" disabled={locked} data-testid="triage-apply"
                        onClick={() => apply([s])}>{st === "applying" ? "Applying…" : "Apply"}</button>
                      <button className="btn" disabled={locked} onClick={() => setRows((r) => ({ ...r, [s.id]: "dismissed" }))}>Dismiss</button>
                    </>
                  )}
                </div>
                <div className="small">
                  Depends on: {list(s.depends_on)}
                  {" · "}Conflicts: <span className="mono">{s.conflicts.join(", ") || "none"}</span>
                </div>
                {s.duplicate_of && <div className="small warn" data-testid="triage-duplicate">Possible duplicate of {ref(s.duplicate_of)} (review it yourself; nothing is closed)</div>}
                {s.reason && <div className="small muted">{s.reason}</div>}
                {typeof st === "object" && <div className="error-text small" role="alert">{st.error}</div>}
              </li>
            );
          })}
        </ul>
      )}
      {missing.length > 0 && <div className="muted small">No suggestion for: {list(missing)}</div>}
    </div>
  );
}
