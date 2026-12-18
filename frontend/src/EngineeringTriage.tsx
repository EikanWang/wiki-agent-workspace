import { useEffect, useState } from "react";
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
 * scheduling fields (priority, depends on, conflicts) of a suggestion explicitly. A duplicate is only shown: it
 * never closes an item.
 */
export function EngineeringTriage({ repoId, ids, onRefresh }: { repoId: string; ids: string[]; onRefresh: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<TriageSuggestion[] | null>(null);
  const [asked, setAsked] = useState<string[]>([]);
  const [rows, setRows] = useState<Record<string, RowState>>({});

  useEffect(() => { setSuggestions(null); setRows({}); setErr(null); }, [repoId]);

  const run = async () => {
    if (!ids.length || busy) return;
    const ok = await confirmAction({
      title: "Suggest triage",
      message: `The titles, labels and descriptions of ${ids.length} selected item${ids.length === 1 ? "" : "s"} are sent to the agent `
        + "configured for this task (secret-looking text is masked). The agent only suggests; nothing changes until you apply a suggestion.",
      confirmLabel: "Send to the agent", danger: false,
    });
    if (!ok) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await post<{ suggestions: TriageSuggestion[] }>(`/engineering/repos/${encodeURIComponent(repoId)}/triage`, { ids });
      setSuggestions(r.suggestions ?? []);
      setAsked(ids);
      setRows({});
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  const apply = async (s: TriageSuggestion) => {
    setRows((r) => ({ ...r, [s.id]: "applying" }));
    try {
      await post(`/engineering/items/${encodeURIComponent(s.id)}/edit`, { priority: s.priority, depends_on: s.depends_on, conflicts: s.conflicts });
      setRows((r) => ({ ...r, [s.id]: "applied" }));
      return true;
    } catch (e) {
      setRows((r) => ({ ...r, [s.id]: { error: (e as ApiError).message } }));
      return false;
    }
  };

  const pending = (suggestions ?? []).filter((s) => rows[s.id] === undefined || typeof rows[s.id] === "object");
  const applyAll = async () => {
    let any = false;
    for (const s of pending) any = (await apply(s)) || any;
    if (any) onRefresh();
  };
  const missing = suggestions ? asked.filter((id) => !suggestions.some((s) => s.id === id)) : [];

  return (
    <div className="engineering-triage" data-testid="engineering-triage">
      <div className="row">
        <button className="btn" disabled={!ids.length || busy} onClick={run} data-testid="triage-run"
          title={ids.length ? "Ask the agent for scheduling suggestions" : "Select backlog items first"}>
          {busy ? "Asking the agent…" : `Suggest triage${ids.length ? ` (${ids.length})` : ""}`}
        </button>
        {suggestions && pending.length > 1 && (
          <button className="btn" onClick={applyAll} data-testid="triage-apply-all">Apply all ({pending.length})</button>
        )}
        {suggestions && <button className="btn" onClick={() => setSuggestions(null)} data-testid="triage-clear">Clear</button>}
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
                  <span className="mono">{s.id}</span>
                  <span className="chip" data-testid="triage-priority">{s.priority}</span>
                  {s.category && <span className="chip">{s.category}</span>}
                  {s.complexity && <span className="chip">{s.complexity}</span>}
                  <span className="spacer" />
                  {st === "applied" ? <span className="muted small">Applied</span> : (
                    <>
                      <button className="btn" disabled={st === "applying"} data-testid="triage-apply"
                        onClick={async () => { if (await apply(s)) onRefresh(); }}>{st === "applying" ? "Applying…" : "Apply"}</button>
                      <button className="btn" disabled={st === "applying"} onClick={() => setRows((r) => ({ ...r, [s.id]: "dismissed" }))}>Dismiss</button>
                    </>
                  )}
                </div>
                <div className="small">
                  Depends on: <span className="mono">{s.depends_on.join(", ") || "none"}</span>
                  {" · "}Conflicts: <span className="mono">{s.conflicts.join(", ") || "none"}</span>
                </div>
                {s.duplicate_of && <div className="small warn" data-testid="triage-duplicate">Possible duplicate of <span className="mono">{s.duplicate_of}</span> (review it yourself; nothing is closed)</div>}
                {s.reason && <div className="small muted">{s.reason}</div>}
                {typeof st === "object" && <div className="error-text small" role="alert">{st.error}</div>}
              </li>
            );
          })}
        </ul>
      )}
      {missing.length > 0 && <div className="muted small">No suggestion for: <span className="mono">{missing.join(", ")}</span></div>}
    </div>
  );
}
