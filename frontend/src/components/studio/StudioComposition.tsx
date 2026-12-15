/* Agent Studio composition panels (compositionApi.ts): turn an Agent leaf of a workflow draft into a child workflow,
   extract selected nodes as one, preview and adopt another revision at one dependency site of a revision (with the
   library's compatibility for that site, route repair, keep-as-draft and a stale-preview retry), roll the site back,
   and export or import a project. The panels hold no graph logic: every preview and check is the server's.

   Mounted by the Designer (StudioDesigner.tsx) through <ComposeSite>: in the inspector of a selected node (Convert
   for an Agent leaf, the binding of a call or Agent site of the frozen revision shown) and, for the nodes marked with
   Shift+click, Extract. A conversion is one step of the canvas history (`Editor.absorb`: the server saved it, Undo
   restores the exact prior node). <ProjectTransfer> is in the project's component list (AgentStudio.tsx). */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../../api";
import { asBody, type DefView, type Diag } from "../agentStudioApi";
import { type Editor, nodeAt } from "../NativeCanvas";
import {
  type BindingPreview, type CommitResult, compositionApi, type ConvertResult, type ExtractResult, type HistoryRow,
  type LibraryItem, newKey,
} from "./compositionApi";

type Msg = { text: string; error?: boolean } | null;
const diagsOf = (e: unknown): Diag[] => (e instanceof ApiError && Array.isArray(e.details?.diagnostics) ? (e.details.diagnostics as Diag[]) : []);
const textOf = (e: unknown) => (e instanceof ApiError ? `${e.code}: ${e.message}` : e instanceof Error ? e.message : String(e));
const isError = (d: Diag) => (d.severity ?? "error") === "error";

function Status({ msg, test }: { msg: Msg; test: string }) {
  return <span className={`small ${msg?.error ? "error-text" : "muted"}`} role="status" aria-live="polite" data-testid={test} data-error={msg?.error ? "true" : "false"}>{msg?.text ?? ""}</span>;
}
function Diags({ list, test }: { list: Diag[]; test: string }) {
  if (!list.length) return null;
  return <ul className="as-diags" data-testid={test}>{list.map((d, i) => <li key={i} className={isError(d) ? "error-text" : "muted"} data-code={d.code}><code>{d.path || "·"}</code> {d.message}{d.repair ? <span className="muted"> — {d.repair}</span> : null}</li>)}</ul>;
}
function useRun() {
  const [msg, setMsg] = useState<Msg>(null);
  const [diags, setDiags] = useState<Diag[]>([]);
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(fn: () => Promise<T>, ok?: (r: T) => string): Promise<T | undefined> => {
    setBusy(true); setMsg(null); setDiags([]);
    try { const r = await fn(); if (ok) setMsg({ text: ok(r) }); return r; }
    catch (e) { setMsg({ text: textOf(e), error: true }); setDiags(diagsOf(e)); return undefined; }
    finally { setBusy(false); }
  }, []);
  return { msg, diags, setDiags, busy, run };
}

/** What a conversion saves: the draft and the generation the editor read, and the editor's working copy. */
export interface Unsaved { draft: string; generation: number; body: Record<string, unknown>; layout: unknown }

/** Convert the Agent leaf `site` of a draft into a call of a new child workflow whose entry is the same Agent. */
export function ConvertLeaf({ store, site, prepare, onConverted }: {
  store: string; site: string; prepare: () => Promise<Unsaved>; onConverted: (r: ConvertResult) => void;
}) {
  const api = compositionApi(store);
  const { msg, diags, busy, run } = useRun();
  const [name, setName] = useState("");
  return (
    <div className="as-block" data-testid="cmp-convert" data-site={site}>
      <div className="small"><b>Convert {site} to a child workflow</b> — the child starts with the same Agent revision as its entry; {site} becomes a call of it.</div>
      <div className="as-row">
        <input className="input small" placeholder={`${site} workflow`} value={name} onChange={(e) => setName(e.target.value)} aria-label="Child workflow name" data-testid="cmp-convert-name" />
        <button className="btn small primary" disabled={busy} data-testid="cmp-convert-go"
          onClick={() => void run(async () => { const u = await prepare(); return api.convert(u.draft, u.generation, site, { body: u.body, layout: u.layout }, name.trim() || undefined); },
            (r) => `${r.child.name} r${r.child.number} created; ${Object.entries(r.outcomes).map(([a, b]) => `${a} → ${b}`).join(", ")}`).then((r) => r && onConverted(r))}>Convert</button>
      </div>
      <Status msg={msg} test="cmp-convert-msg" />
      <Diags list={diags} test="cmp-convert-diags" />
    </div>
  );
}

/** Extract the selected nodes of a draft as a child workflow: the preview names the boundary or what is missing. */
export function ExtractNodes({ store, draft, prepare, nodes, onExtracted }: {
  store: string; draft: string; nodes: string[]; onExtracted: (r: ExtractResult) => void;
  /** The draft and its generation when Extract is pressed (after the editor's pending saves). */
  prepare: () => Promise<{ draft: string; generation: number }>;
}) {
  const api = compositionApi(store);
  const { msg, diags, busy, run } = useRun();
  const [pv, setPv] = useState<ExtractResult | null>(null);
  const key = nodes.join(",");
  useEffect(() => {
    setPv(null);
    if (nodes.length) void run(() => api.extractPreview(draft, nodes)).then((r) => r && setPv(r));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, draft, key]);
  const blocked = !pv || pv.diagnostics.some(isError);
  return (
    <div className="as-block" data-testid="cmp-extract" data-nodes={key}>
      <div className="small"><b>Extract {nodes.length} node{nodes.length === 1 ? "" : "s"}</b> as a child workflow</div>
      {pv && <div className="small muted" data-testid="cmp-extract-boundary">enters at {pv.boundary.entry.join(", ") || "—"} · {pv.interface ? <>inputs {Object.entries(pv.interface.inputs).map(([p, t]) => `${p}: ${t}`).join(", ") || "none"} · outputs {Object.entries(pv.interface.outputs).map(([p, t]) => `${p}: ${t}`).join(", ") || "none"} · returns {pv.interface.returns.join(", ")}</> : "no callable interface yet (see the diagnostics)"}</div>}
      {pv && <Diags list={pv.diagnostics} test="cmp-extract-diags" />}
      <button className="btn small primary" disabled={busy || blocked} data-testid="cmp-extract-go"
        onClick={() => void run(async () => { const u = await prepare(); return api.extract(u.draft, u.generation, nodes); }, (r) => `extracted as ${r.callNode}`).then((r) => r && onExtracted(r))}>Extract</button>
      <Status msg={msg} test="cmp-extract-msg" />
      <Diags list={diags} test="cmp-extract-errors" />
    </div>
  );
}

/** One dependency site of a revision: pick a compatible revision from the library, preview the change (what is kept,
    which other sites keep their pin, the authority before and after), adopt it as a new revision of the caller, keep
    an incompatible result as a draft to repair, or roll the site back. */
export function SiteBinding({ store, project, revision, site, kind, refresh, onRevision }: {
  store: string; project: string; revision: string; site: string; kind?: string; onRevision: (r: CommitResult, text: string) => void;
  /** Changes when the project's catalog does (a revision frozen elsewhere): the library is read again. */
  refresh?: unknown;
}) {
  const api = compositionApi(store);
  const { msg, diags, busy, run } = useRun();
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [q, setQ] = useState("");
  const [target, setTarget] = useState("");
  const [repair, setRepair] = useState("");
  const [pv, setPv] = useState<BindingPreview | null>(null);
  const [key, setKey] = useState(newKey);
  const [history, setHistory] = useState<HistoryRow[]>([]);
  const load = useCallback(() => {
    void api.library(project, { q, kind, revision, site }).then(setItems).catch(() => setItems([]));
    void api.history(revision, site).then(setHistory).catch(() => setHistory([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, project, revision, site, kind, q, refresh]);
  useEffect(load, [load]);
  const parsedRepair = (): Record<string, unknown> | undefined => (repair.trim() ? JSON.parse(repair) : undefined);
  const preview = (t = target) => run(() => api.preview(revision, site, t, parsedRepair())).then((r) => { if (r) { setPv(r); setKey(newKey()); } });
  const adopted = (r: CommitResult) => r.activated ? `${r.to?.name ?? "binding"} adopted at ${site}: revision ${r.number}` : r.draft ? "kept as a draft: repair it before it can be frozen" : `the result is revision ${r.number}`;
  const rolled = (r: CommitResult) => r.created ? `${site} rolled back to ${r.to ? `${r.to.name} r${r.to.number}` : "its earlier binding"}: revision ${r.number}` : `that content is revision ${r.number}`;
  const commit = (asDraft: boolean) => pv && run(() => api.commit(pv, key, { repair: parsedRepair(), asDraft }), adopted)
    .then((r) => { if (r) { setPv(null); onRevision(r, adopted(r)); load(); } });
  const blocked = !pv || !pv.runnable || pv.diagnostics.some(isError);
  return (
    <div className="as-block" data-testid="cmp-binding" data-site={site}>
      <div className="small"><b>{site}</b></div>
      {history.length > 0 && <div className="small muted" data-testid="cmp-binding-history">{history.map((h) => `r${h.number}: ${h.binding ? `${h.binding.name} r${h.binding.number}` : "—"}`).join(" · ")}</div>}
      <div className="as-row">
        <input className="input small" placeholder="Search the library" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search the library" data-testid="cmp-library-q" />
        <select className="input small" value={target} onChange={(e) => { setTarget(e.target.value); if (e.target.value) void preview(e.target.value); }} aria-label="Revision to bind" data-testid="cmp-library">
          <option value="">Pick a revision…</option>
          {items.flatMap((it) => it.revisions.map((r) => (
            <option key={r.revision} value={r.revision} data-compatible={r.compatible === false ? "false" : "true"}>
              {it.name} r{r.number}{r.compatible === false ? ` — not compatible (${(r.problems ?? []).join(", ")})` : ""}
            </option>)))}
        </select>
      </div>
      {pv && (
        <div className="as-block" data-testid="cmp-preview" data-runnable={pv.runnable ? "true" : "false"}>
          <div className="small">{pv.from ? `${pv.from.name} r${pv.from.number}` : "—"} → {pv.to.name} r{pv.to.number} (caller head r{pv.head.number})</div>
          {pv.kept && <div className="small muted" data-testid="cmp-preview-kept">kept: inputs {pv.kept.in.join(", ") || "none"} · outputs {pv.kept.out.join(", ") || "none"} · routes {pv.kept.next.join(", ") || "none"}</div>}
          {pv.otherSites && pv.otherSites.length > 0 && <div className="small muted" data-testid="cmp-preview-others">unchanged: {pv.otherSites.map((s) => `${s.site} (r${s.revision})`).join(", ")}</div>}
          {pv.authority && <div className="small muted" data-testid="cmp-preview-authority">authority: {pv.authority.from.map((a) => (a.allow ?? []).join("+") || "none").join(", ")} → {pv.authority.to.map((a) => (a.allow ?? []).join("+") || "none").join(", ")}</div>}
          <Diags list={pv.diagnostics} test="cmp-preview-diags" />
          <label className="small">Repair (JSON: <code>next</code>, <code>in</code>, <code>out</code>, <code>data</code>)
            <textarea className="as-json" rows={3} value={repair} onChange={(e) => setRepair(e.target.value)} data-testid="cmp-repair" />
          </label>
          <div className="as-row">
            <button className="btn small" disabled={busy} onClick={() => void preview()} data-testid="cmp-preview-again">Preview again</button>
            <button className="btn small primary" disabled={busy || blocked} onClick={() => void commit(false)} data-testid="cmp-adopt">Adopt</button>
            <button className="btn small" disabled={busy || !blocked} onClick={() => void commit(true)} data-testid="cmp-keep-draft" title="Save the result as a draft to repair; it cannot be frozen while it has errors">Keep as draft</button>
          </div>
        </div>
      )}
      <div className="as-row">
        <button className="btn small" disabled={busy || history.length < 2} data-testid="cmp-rollback"
          onClick={() => void run(() => api.rollback(revision, site), rolled).then((r) => { if (r) { onRevision(r, rolled(r)); load(); } })}>Roll back this site</button>
      </div>
      <Status msg={msg} test="cmp-binding-msg" />
      <Diags list={diags} test="cmp-binding-errors" />
    </div>
  );
}

/** Export a project as one document, or import a document as a new project (refused whole, with paths, if any
    revision of it is invalid). */
export function ProjectTransfer({ store, project, onImported }: { store: string; project: string; onImported: (project: string) => void }) {
  const api = compositionApi(store);
  const { msg, diags, busy, run } = useRun();
  const [text, setText] = useState("");
  const [name, setName] = useState("");
  return (
    <div className="as-block" data-testid="cmp-transfer">
      <div className="as-row">
        <button className="btn small" disabled={busy} data-testid="cmp-export"
          onClick={() => void run(() => api.exportProject(project), () => "exported below").then((d) => d && setText(JSON.stringify(d, null, 1)))}>Export project</button>
      </div>
      <textarea className="as-json" rows={6} value={text} onChange={(e) => setText(e.target.value)} aria-label="Project document" data-testid="cmp-document" />
      <div className="as-row">
        <input className="input small" placeholder="New project name" value={name} onChange={(e) => setName(e.target.value)} aria-label="Imported project name" data-testid="cmp-import-name" />
        <button className="btn small primary" disabled={busy || !text.trim() || !name.trim()} data-testid="cmp-import"
          onClick={() => void run(() => api.importProject(text, name.trim()), (r) => `imported as ${r.project}`).then((r) => r && onImported(r.project))}>Import</button>
      </div>
      <Status msg={msg} test="cmp-transfer-msg" />
      <Diags list={diags} test="cmp-transfer-diags" />
    </div>
  );
}

/** The composition actions of the Designer for the node `path` of the canvas (null: the graph itself) and for the
    nodes marked on it. `view` is what the Designer loaded: its revision is the one shown. */
export function ComposeSite({ store, project, ed, view, path, ro, catalog, onConverted, onRevision, onExtracted }: {
  store: string; project: string; ed: Editor; view: DefView; path: string | null; ro: boolean; catalog: unknown;
  onConverted: (r: ConvertResult) => void; onRevision: (r: CommitResult, text: string) => void; onExtracted: (r: ExtractResult) => void;
}) {
  const n = path ? nodeAt(ed.def, path) : undefined;
  const leaf = n?.kind === "agent" && typeof n.handler === "string" && n.handler.startsWith("agent.");
  // a binding is a change of a frozen revision: the site exists, as it is, in the revision shown
  const frozen = path && ed.saved && view.revision && !ed.edited ? nodeAt(ed.saved, path) : undefined;
  const site = frozen?.kind === "workflowAgent" ? `nodes.${path}.workflow` : frozen?.kind === "agent" && typeof frozen.handler === "string" && frozen.handler.startsWith("agent.") ? `nodes.${path}.handler` : null;
  const marked = ed.marks.filter((m) => !m.startsWith("data:"));
  const prepare = async (): Promise<Unsaved> => {
    // after the editor's own saves (a layout save moves the generation); no stored draft yet: save one first
    let token = await ed.settle();
    if (!token) {
      if (!(await ed.saveDraft())) throw new Error("the draft could not be saved");
      token = await ed.settle();
      if (!token) throw new Error("the draft could not be saved");
    }
    const [draft, generation] = token.split(":");
    return { draft, generation: Number(generation), body: asBody(ed.def), layout: ed.layout };
  };
  const converted = (r: ConvertResult) => {
    // the caller's draft now holds the call: it is one step of the history (Undo restores the exact prior node)
    const def = structuredClone(ed.def);
    const at = nodeAt(def, r.site);
    if (at) { for (const k of Object.keys(at)) delete (at as unknown as Record<string, unknown>)[k]; Object.assign(at, structuredClone(r.node)); }
    ed.absorb(def, `${r.draft}:${r.generation}`);
    onConverted(r);
  };
  if (ro || (!leaf && !site && !marked.length)) return null;
  return (
    <div className="agentsys-form" data-testid="cmp-site" data-node={path ?? ""}>
      <h4>Compose</h4>
      {leaf && path && <ConvertLeaf key={`${ed.stamp}|${path}`} store={store} site={path} prepare={prepare} onConverted={converted} />}
      {site && view.revision && <SiteBinding key={`${view.revision}|${site}`} store={store} project={project} revision={view.revision} site={site} refresh={catalog} onRevision={onRevision} />}
      {marked.length > 0 && ed.token && !ed.dirty && <ExtractNodes store={store} draft={ed.token.split(":")[0]} prepare={prepare} nodes={marked} onExtracted={onExtracted} />}
      {marked.length > 0 && (!ed.token || ed.dirty) && <div className="as-row small">
        <span className="muted">An extraction changes the stored draft.</span>
        <button className="btn small" disabled={ed.busy} onClick={() => void ed.saveDraft()} data-testid="cmp-extract-save">Save the draft to extract {marked.join(", ")}</button>
      </div>}
    </div>
  );
}

/** The project's transfer, folded under the component list. */
export function ProjectPanel({ store, project, onImported }: { store: string; project: string; onImported: (project: string) => void }) {
  return (
    <details className="as-transfer" data-testid="cmp-project">
      <summary className="small muted">Export / import project</summary>
      <ProjectTransfer key={`${store}|${project}`} store={store} project={project} onImported={onImported} />
    </details>
  );
}
