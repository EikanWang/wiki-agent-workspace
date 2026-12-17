/* The component library (backend/app/workflows/library.py, docs/WORKFLOWS.md "The component library"): find and
   inspect what this host can put into a workflow, publish a checked Skill package draft as the next revision of its
   Skill, make a model profile revision from its adapter's option contract, and adopt a Skill or model revision at
   explicitly selected Agent sites of one caller (preview on the head, then commit). */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../api";
import { boundSkillId, openSkillPackage } from "./SkillPackageEditor";
import { Splitter, usePane } from "./Split";
import "./Library.css";
import { isMachineId, TechDetails } from "./studio/TechDetails";
import { addAgentsMd, agentsMdChanged, importHostFile, type LibAgentsMdRev, nameFromPath } from "./agentsMdLibrary";

interface Item {
  kind: string; id: string; title: string; description?: string; status: string; types: string[]; release?: string;
  revisions?: (string | number)[]; callers?: number; draft?: boolean; [key: string]: unknown;
}
export interface Caller { workflow: string; revision: number; head: boolean; nodePath: string[]; registry: string; handler: string; role: string; skill: string; digest: string | null; model?: string; [key: string]: unknown }
interface Diag { severity: string; code: string; path?: string; message: string; repair?: string }
interface Revision {
  ref: string; revision: number; digest: string | null; package: string | null; files?: { path: string; bytes: number; executable: boolean }[];
  permits: { release: string; handler: string; role: string }[]; native: boolean; source: string; publishedAt: string | null;
  origin: { workflow?: string; revision?: number; skillRef?: string } | null; archived: boolean; available: boolean; status: string;
  callers: Caller[]; historical: Caller[]; diagnostics: Diag[];
}
interface Site { nodePath: string[]; handler: string; role: string; selected: boolean; from: { skill: string; digest: string | null; model?: string }; to: { skill: string; digest: string | null; model?: string };
  requires?: Record<string, unknown>; provides?: Record<string, unknown>; missing?: string[]; compatible?: boolean; contract: Record<string, { from: unknown; to: unknown; changed: boolean }> }
interface Preview {
  workflow: string; head: number; sites: string[]; skill?: string; model?: string; from: { registry: string }; to: { registry: string } | null;
  affected: Site[]; otherSites: Site[]; diff: { path: string; from: string; to: string }[]; diagnostics: Diag[]; unchanged: boolean; runnable: boolean; token: string;
}
interface Receipt { id: string; requestId: string; workflow: string; fromRevision: number; toRevision: number; skill?: string; model?: string; replayed: boolean; committedAt: string }
interface Setting { type: "boolean" | "integer" | "list" | "choice" | "string"; default: unknown; doc: string; capability?: boolean; fixed?: boolean; min?: number; max?: number; of?: string[]; maxLength?: number }
interface Adapter { title: string; doc: string; scripted?: boolean; live?: boolean; connection?: string; settings: Record<string, Setting> }
/** The report of one isolated check of a model profile revision (`POST /library/models/{name}/check`). */
interface Check {
  id: string; profile: string; mode: "scripted" | "live"; at: string; requested: Record<string, unknown> | null; observed: Record<string, unknown> | null;
  reproducible: boolean; limitation: string | null; durationMs?: number; validation: { ok: boolean; problems: string[] }; error: { code: string; message: string } | null;
}
interface ModelRev {
  ref: string; revision: number; adapter: string; settings: Record<string, unknown>; capabilities: Record<string, unknown>; scripted: boolean;
  source: string; createdAt: string | null; permits: { release: string; handler: string; role: string }[]; callers: Caller[]; historical: Caller[]; status: string;
}
interface Problem { path: string; code: string; message: string }
interface DraftSummary { id: string; name: string; snapshot: string; savedAt: string; origin: { kind: string; skillRef?: string; workflow?: string; revision?: number; nodePath?: string[] } }
interface DraftCheck { snapshot: string; check: { snapshot: string; ok: boolean } | null }
interface Published { skill: string; revision: number; digest: string; created: boolean; release: { release: string; created: boolean } | null; message?: string; replayed?: boolean }

const KIND_TITLES: Record<string, string> = { skill: "Skills", agent: "Agents", workflow: "Workflows", type: "Data types", example: "Examples", model: "Models", tool: "Tools", stencil: "Stencils", agentsmd: "AGENTS.md files" };
const VIEWERS = ["author", "reviewer"];
const short = (s: string | null | undefined) => (s ? s.replace(/^sha256:/, "").slice(0, 12) : "—");
const errText = (e: unknown) => { const a = e as ApiError; return a?.code ? `${a.code}: ${a.message}` : String((e as Error)?.message ?? e); };
const skillName = (ref: string | undefined) => (ref ?? "").replace(/@\d+$/, "");
const showValue = (v: unknown) => (Array.isArray(v) ? v.join(", ") : typeof v === "boolean" ? (v ? "yes" : "no") : String(v));
const requestId = () => `adopt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

/** What this library offers besides finding and inspecting (default: everything this host's library has). */
export interface LibraryFeatures { viewer?: boolean; drafts?: boolean; fork?: boolean; visibility?: boolean }
/** Where the library reads (default: this host's `/library` routes). Another product serving the same routes (Agent
    Studio, on one project of a store) names its prefix, the headers each request carries and what it offers. */
interface LibConn { get: <T>(path: string) => Promise<T>; post: <T>(path: string, body?: unknown) => Promise<T>; features: Required<LibraryFeatures>; onOpenCaller?: (c: Caller) => void }
const ALL: Required<LibraryFeatures> = { viewer: true, drafts: true, fork: true, visibility: true };
const connect = (base: string, headers?: () => Record<string, string>, features?: LibraryFeatures, onOpenCaller?: (c: Caller) => void): LibConn => ({
  get: <T,>(path: string) => api<T>("GET", base + path, undefined, { headers: headers?.() }),
  post: <T,>(path: string, body?: unknown) => api<T>("POST", base + path, body ?? {}, { headers: headers?.() }),
  features: { viewer: features?.viewer ?? ALL.viewer, drafts: features?.drafts ?? ALL.drafts, fork: features?.fork ?? ALL.fork,
    visibility: features?.visibility ?? ALL.visibility }, onOpenCaller,
});
const LibCtx = createContext<LibConn>(connect(""));
const useLib = () => useContext(LibCtx);

function Diags({ list }: { list: Diag[] }) {
  if (!list.length) return null;
  return (
    <ul className="lib-diags" data-testid="lib-diags">
      {list.map((d, i) => (
        <li key={i} className={`lib-diag ${d.severity}`} data-code={d.code}>
          <code>{d.code}</code>{d.path ? <span className="muted"> {d.path}</span> : null} <span>{d.message}</span>
          {d.repair ? <div className="muted">Repair: {d.repair}</div> : null}
        </li>
      ))}
    </ul>
  );
}

function Callers({ list, empty }: { list: Caller[]; empty: string }) {
  const { onOpenCaller, features } = useLib();
  if (!list.length) return <span className="muted">{empty}</span>;
  return (
    <ul className="lib-callers">
      {list.map((c) => (
        <li key={`${c.workflow}@${c.revision}/${c.nodePath.join("/")}`} data-testid="lib-caller" data-workflow={c.workflow}>
          <code>{c.workflow}</code> revision {c.revision} · <code>{c.nodePath.join("/")}</code> <span className="muted">({c.registry})</span>{" "}
          {onOpenCaller && <button className="btn small" onClick={() => onOpenCaller(c)} data-testid="lib-open-caller" title="Open this caller">Open caller</button>}
          {features.drafts && <button className="btn small" onClick={() => openSkillPackage(boundSkillId({ host: "local", workflow: c.workflow, revision: c.revision, nodePath: c.nodePath, returnTo: `wf:${c.workflow}` }))}
            title="Open the Skill this Agent node binds, read-only">Open bound Skill</button>}
        </li>
      ))}
    </ul>
  );
}

/** Adopt one Skill or model profile revision at selected Agent sites of one caller: preview on the head, then commit. */
function Adopt({ target, kind = "skill", sites, viewer, onDone }: { target: { ref: string }; kind?: "skill" | "model"; sites: Caller[]; viewer: string; onDone: () => void }) {
  const { post } = useLib();
  const workflows = useMemo(() => [...new Set(sites.map((s) => s.workflow))].sort(), [sites]);
  const [wf, setWf] = useState(workflows[0] ?? "");
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [pv, setPv] = useState<Preview | null>(null);
  const [rid, setRid] = useState("");
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mine = sites.filter((s) => s.workflow === wf);
  const chosen = mine.filter((s) => picked[s.nodePath.join("/")]).map((s) => s.nodePath);
  const q = `?as=${viewer}`;
  const reset = () => { setPv(null); setReceipt(null); setErr(null); };
  const preview = async () => {
    setBusy(true); reset();
    try {
      setPv(await post<Preview>(`/library/workflows/${encodeURIComponent(wf)}/adoptions/preview${q}`, { sites: chosen, [kind]: target.ref }));
      setRid(requestId()); // one id per reviewed preview: committing it again returns the same receipt
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const commit = async () => {
    if (!pv) return;
    setBusy(true); setErr(null);
    try {
      setReceipt(await post<Receipt>(`/library/workflows/${encodeURIComponent(wf)}/adoptions${q}`, { sites: chosen, [kind]: target.ref, revision: pv.head, token: pv.token, requestId: rid }));
      onDone();
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  // A compatible profile that no release binds to this role yet: approving it mints the release, then the preview is made again.
  const approvable = kind === "model" && !!pv && pv.diagnostics.length > 0 && pv.diagnostics.every((d) => d.code === "no_release");
  const approve = async () => {
    if (!pv) return;
    setBusy(true); setErr(null);
    try {
      await post("/library/models/approve", { ref: target.ref, release: pv.from.registry, handler: pv.affected[0].handler });
      onDone();
      await preview();
    } catch (e) { setErr(errText(e)); setBusy(false); }
  };
  if (!workflows.length) return <p className="muted" data-testid="lib-adopt-none">No caller binds another revision of this {kind === "skill" ? "Skill" : "model profile"}.</p>;
  return (
    <div className="lib-adopt" data-testid="lib-adopt">
      <div className="lib-row">
        <label>Caller <select value={wf} onChange={(e) => { setWf(e.target.value); setPicked({}); reset(); }} data-testid="lib-adopt-workflow">
          {workflows.map((w) => <option key={w} value={w}>{w}</option>)}
        </select></label>
      </div>
      <fieldset className="lib-sites">
        <legend>Agent sites of the head revision (nothing is selected for you)</legend>
        {mine.map((s) => {
          const k = s.nodePath.join("/");
          return (
            <label key={k} className="lib-site">
              <input type="checkbox" checked={!!picked[k]} onChange={(e) => { setPicked({ ...picked, [k]: e.target.checked }); reset(); }} data-testid="lib-adopt-site" data-site={k} />
              <code>{k}</code> <span className="muted">binds {kind === "model" ? s.model : `${s.skill} (${short(s.digest)})`} as {s.role}</span>
            </label>
          );
        })}
      </fieldset>
      <div className="lib-row">
        <button className="btn small" disabled={busy || !chosen.length} onClick={() => void preview()} data-testid="lib-adopt-preview">Preview adoption of {target.ref}</button>
      </div>
      {err ? <div className="lib-error" role="alert" data-testid="lib-adopt-error">{err}</div> : null}
      {pv ? (
        <div className="lib-preview" data-testid="lib-preview" data-runnable={pv.runnable}>
          <div>Reviewed on <code>{pv.workflow}</code> revision {pv.head}. {pv.unchanged ? "This changes nothing." : pv.to ? `Release ${pv.from.registry} → ${pv.to.registry}.` : ""}</div>
          <table className="lib-table" data-testid="lib-preview-diff">
            <thead><tr><th>JSON path</th><th>from</th><th>to</th></tr></thead>
            <tbody>{pv.diff.map((d) => <tr key={d.path}><td><code>{d.path}</code></td><td>{d.from}</td><td>{d.to}</td></tr>)}</tbody>
          </table>
          {[...pv.affected, ...pv.otherSites].map((s) => (
            <div key={s.nodePath.join("/")} className="lib-site-result" data-testid="lib-preview-site" data-selected={s.selected}>
              {kind === "model" ? (
                <>
                  <div data-testid="lib-preview-compat" data-compatible={!!s.compatible}><code>{s.nodePath.join("/")}</code> {s.selected ? "" : <b>(not selected) </b>}{s.from.model} → {s.to.model}{" "}
                    <span className={`lib-badge ${s.compatible ? "revision" : "archived"}`}>{s.compatible ? "compatible" : "incompatible"}</span></div>
                  <div className="muted">{s.handler} requires {Object.entries(s.requires ?? {}).filter(([, v]) => v && !(Array.isArray(v) && !v.length)).map(([k, v]) => (v === true ? k : `${k}: ${showValue(v)}`)).join(", ")}
                    {" · "}{s.to.model} provides {Object.entries(s.provides ?? {}).map(([k, v]) => `${k}: ${showValue(v)}`).join(", ")}
                    {s.missing?.length ? <b> · missing {s.missing.join(", ")}</b> : null}</div>
                </>
              ) : <div><code>{s.nodePath.join("/")}</code> {s.selected ? "" : <b>(not selected) </b>}{s.from.skill} <code>{short(s.from.digest)}</code> → {s.to.skill} <code>{short(s.to.digest)}</code></div>}
              {Object.keys(s.contract).length ? <div className="muted">Contract: {Object.entries(s.contract).map(([k, v]) => `${k} ${v.changed ? "CHANGED" : "unchanged"}`).join(" · ")}</div> : null}
            </div>
          ))}
          <Diags list={pv.diagnostics} />
          <div className="lib-row">
            <button className="btn primary small" disabled={busy || !pv.runnable || !!receipt} onClick={() => void commit()} data-testid="lib-adopt-commit"
              title={pv.runnable ? "Store a new revision of this caller with the reviewed difference" : "The preview has problems: nothing can be committed"}>Commit adoption</button>
            {approvable ? <button className="btn small" disabled={busy} onClick={() => void approve()} data-testid="lib-approve-model"
              title="Mint the immutable release that binds this role to the profile. No workflow changes until an adoption is committed.">Approve {target.ref} for {pv.from.registry} / {pv.affected[0].handler}</button> : null}
          </div>
        </div>
      ) : null}
      {receipt ? (
        <div className="lib-receipt" data-testid="lib-receipt" data-revision={receipt.toRevision}>
          <code>{receipt.workflow}</code> revision {receipt.fromRevision} → <b>{receipt.toRevision}</b> binds {receipt.skill ?? receipt.model}. Receipt <code>{receipt.id.slice(0, 8)}</code>, request <code>{receipt.requestId}</code>.
        </div>
      ) : null}
    </div>
  );
}

function SkillDetail({ name, viewer, version, onChanged }: { name: string; viewer: string; version: number; onChanged: () => void }) {
  const { get, post, features } = useLib();
  const [revs, setRevs] = useState<Revision[] | null>(null);
  const [drafts, setDrafts] = useState<DraftSummary[]>([]);
  const [adopt, setAdopt] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [r, d] = await Promise.all([
        get<{ revisions: Revision[] }>(`/library/skills/${encodeURIComponent(name)}?as=${viewer}`),
        features.drafts ? get<{ drafts: DraftSummary[] }>(`/skill-packages/drafts?as=${viewer}`) : Promise.resolve({ drafts: [] as DraftSummary[] }),
      ]);
      setRevs(r.revisions);
      setDrafts(d.drafts.filter((x) => x.origin?.kind === "bound" && skillName(x.origin.skillRef) === name));
      setErr(null);
    } catch (e) { setErr(errText(e)); }
  }, [name, viewer, get, features.drafts]);
  useEffect(() => { void load(); }, [load, version]);
  const done = () => { void load(); onChanged(); };
  const publish = async (d: DraftSummary) => {
    setMsg(null); setErr(null);
    try {
      const full = await get<DraftCheck>(`/skill-packages/drafts/${d.id}`);
      if (!full.check || full.check.snapshot !== full.snapshot || !full.check.ok) {
        setErr("Check the saved version of this draft first (open the draft, Save, then Check): only a checked snapshot without errors is published.");
        return;
      }
      // one request id per snapshot: publishing it again (e.g. after a lost reply) returns the same receipt
      const r = await post<Published>("/library/skills/publish", { draft: d.id, snapshot: full.snapshot, requestId: `publish-${d.id.slice(0, 8)}-${full.snapshot.slice(0, 16)}` });
      setMsg(r.replayed ? `Nothing new: this snapshot was already published as ${r.skill} (${short(r.digest)}).`
        : r.created ? `Published ${r.skill} (${short(r.digest)})${r.release ? `; ${r.release.release} permits it` : ""}. No workflow changed: adopt it where you want it.`
        : `Nothing new: ${r.message ?? `these bytes are ${r.skill}`}.`);
      done();
    } catch (e) { setErr(errText(e)); }
  };
  const archive = async (r: Revision) => {
    setMsg(null); setErr(null);
    try { await post("/library/skills/archive", { ref: r.ref, archived: !r.archived }); done(); } catch (e) { setErr(errText(e)); }
  };
  if (!revs) return err ? <div className="lib-error" role="alert">{err}</div> : <div className="muted">Loading…</div>;
  return (
    <div data-testid="lib-skill" data-skill={name}>
      {err ? <div className="lib-error" role="alert" data-testid="lib-error">{err}</div> : null}
      {msg ? <div className="lib-note" role="status" data-testid="lib-message">{msg}</div> : null}
      {revs.map((r) => (
        <section key={r.ref} className="lib-rev" data-testid="lib-revision" data-ref={r.ref} data-status={r.status}>
          <h4>{isMachineId(r.ref) ? `Revision ${r.revision}` : r.ref} <span className={`lib-badge ${r.status}`}>{r.status}</span> <span className="muted">{r.source === "published" ? "published on this host" : "shipped with its release"}</span></h4>
          <table className="lib-kv"><tbody>
            <tr><th>Package</th><td>{r.package && !isMachineId(r.package) && `${r.package} · `}{r.files ? r.files.map((f) => f.path).join(", ") : "one text"}
              <TechDetails rows={[["Revision ID", r.ref], ["Package", r.package], ["Digest", r.digest]]} /></td></tr>
            <tr><th>Permitted by</th><td>{r.permits.map((p) => `${p.release} (${p.handler} as ${p.role})`).join("; ")}</td></tr>
            {r.origin ? <tr><th>Made from</th><td>{r.origin.skillRef} as bound in {r.origin.workflow} revision {r.origin.revision}</td></tr> : null}
            <tr><th>Callers</th><td><Callers list={r.callers} empty="No head revision you may see binds it." /></td></tr>
            <tr><th>Historical</th><td><Callers list={r.historical} empty="No older revision binds it." /></td></tr>
          </tbody></table>
          <Diags list={r.diagnostics} />
          <div className="lib-row">
            {r.native ? <button className="btn small" disabled={r.archived} onClick={() => setAdopt(adopt === r.ref ? null : r.ref)} aria-expanded={adopt === r.ref} data-testid="lib-adopt-open"
              title={r.archived ? "An archived revision is not offered for new use" : "Bind this revision at selected Agent sites of one caller"}>Adopt at a caller…</button> : null}
            <button className="btn small" onClick={() => void archive(r)} data-testid="lib-archive">{r.archived ? "Restore" : "Archive"}</button>
          </div>
          {adopt === r.ref ? <Adopt target={r} viewer={viewer} onDone={done}
            sites={revs.filter((o) => o.ref !== r.ref).flatMap((o) => o.callers)} /> : null}
        </section>
      ))}
      {features.drafts && <section className="lib-rev" data-testid="lib-drafts">
        <h4>Drafts forked from this Skill</h4>
        {drafts.length ? drafts.map((d) => (
          <div key={d.id} className="lib-row" data-testid="lib-draft" data-draft={d.id}>
            <span>{d.name} <span className="muted">from {d.origin.skillRef} in {d.origin.workflow} revision {d.origin.revision}</span></span>
            <button className="btn small" onClick={() => openSkillPackage(`skp:${d.id}`)}>Open draft</button>
            <button className="btn small primary" onClick={() => void publish(d)} data-testid="lib-publish"
              title="Store the checked snapshot as the next revision of this Skill. No workflow changes.">Publish revision</button>
          </div>
        )) : <p className="muted">None. Open a bound Skill from a caller above and choose Create draft to revise it.</p>}
      </section>}
    </div>
  );
}

/** One isolated check: what was asked for and what answered, kept apart from every run. */
function CheckReport({ c }: { c: Check }) {
  const ident = (o: Record<string, unknown> | null) => (o ? [o.provider, o.model].filter((x) => x).join(" / ") || "—" : "—");
  return (
    <div className={`lib-check ${c.validation.ok ? "ok" : "bad"}`} data-testid="lib-check" data-mode={c.mode} data-ok={c.validation.ok}>
      <strong>{c.validation.ok ? "Check passed" : "Check failed"}</strong>{" "}
      <span className={`lib-badge ${c.mode === "live" ? "revision" : "unused"}`}>{c.mode === "live" ? "live call" : "scripted · synthetic"}</span>{" "}
      <span className="muted">{c.at}{c.durationMs != null ? ` · ${c.durationMs} ms` : ""}</span>
      <div>Requested: <code>{ident(c.requested)}</code> · observed: <code data-testid="lib-check-observed">{ident(c.observed)}</code>
        {c.observed && c.observed.reported === false ? <span className="muted"> (not reported by the provider)</span> : null}</div>
      {c.error ? <div className="lib-error" role="alert">{c.error.code}: {c.error.message}</div> : null}
      {c.validation.problems.map((p) => <div key={p} className="lib-error">{p}</div>)}
      {c.limitation ? <div className="muted">{c.reproducible ? "Reproducible" : "Not reproducible"}: {c.limitation}</div> : null}
    </div>
  );
}

/** One model profile: its revisions (adapter, pinned settings, capabilities, bindings, callers), a new revision
    rendered from the adapter's option contract, and adoption of a revision at a caller. */
function ModelDetail({ name, viewer, version, onChanged }: { name: string; viewer: string; version: number; onChanged: () => void }) {
  const { get, post } = useLib();
  const [revs, setRevs] = useState<ModelRev[] | null>(null);
  const [adapters, setAdapters] = useState<Record<string, Adapter>>({});
  const [adopt, setAdopt] = useState<string | null>(null);
  const [form, setForm] = useState<Record<string, unknown> | null>(null);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [formAdapter, setFormAdapter] = useState<string | null>(null);
  const [formName, setFormName] = useState<string | null>(null);
  const [checks, setChecks] = useState<Check[]>([]);
  const [checking, setChecking] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const r = await get<{ revisions: ModelRev[]; adapters: Record<string, Adapter> }>(`/library/models/${encodeURIComponent(name)}?as=${viewer}`);
      setRevs(r.revisions); setAdapters(r.adapters); setErr(null);
      setChecks((await get<{ checks: Check[] }>(`/library/models/${encodeURIComponent(name)}/checks`)).checks);
    } catch (e) { setErr(errText(e)); }
  }, [name, viewer, get]);
  const check = async (ref: string) => {
    setChecking(ref); setErr(null);
    try {
      const r = await post<Check>(`/library/models/${encodeURIComponent(name)}/check?as=${viewer}`, { ref });
      setChecks((c) => [...c, r]);
    } catch (e) { setErr(errText(e)); } finally { setChecking(null); }
  };
  useEffect(() => { void load(); }, [load, version]);
  const done = () => { void load(); onChanged(); };
  if (!revs) return err ? <div className="lib-error" role="alert">{err}</div> : <div className="muted">Loading…</div>;
  const last = revs[revs.length - 1];
  const adapterName = formAdapter ?? last.adapter;
  const adapter = adapters[adapterName];
  const defaults = (a: string) => Object.fromEntries(Object.entries(adapters[a]?.settings ?? {}).map(([k, v]) => [k, v.default]));
  const save = async () => {
    if (!form) return;
    setMsg(null); setErr(null); setProblems([]);
    try {
      const r = await post<{ ref: string; created: boolean; message?: string }>("/library/models", { name: formName || name, adapter: adapterName, settings: form });
      setMsg(r.created ? `Created ${r.ref}. It binds nothing yet: adopt it at a caller.` : `Nothing new: ${r.message ?? `these settings are ${r.ref}`}.`);
      setForm(null); setFormAdapter(null); setFormName(null);
      done();
    } catch (e) {
      const list = ((e as ApiError).details?.problems as Problem[] | undefined) ?? [];
      setProblems(list);
      if (!list.length) setErr(errText(e));
    }
  };
  const problem = (k: string) => problems.find((p) => p.path === `settings.${k}`);
  return (
    <div data-testid="lib-model" data-model={name}>
      {err ? <div className="lib-error" role="alert" data-testid="lib-error">{err}</div> : null}
      {msg ? <div className="lib-note" role="status" data-testid="lib-message">{msg}</div> : null}
      {revs.map((r) => (
        <section key={r.ref} className="lib-rev" data-testid="lib-revision" data-ref={r.ref} data-status={r.status}>
          <h4>{r.ref} <span className={`lib-badge ${r.status}`}>{r.status}</span>{r.scripted ? <span className="lib-badge unused" title="Only the model reply is scripted">scripted · offline</span>
            : adapters[r.adapter]?.live ? <span className="lib-badge revision" title="A live run of a caller calls this profile; a fixture run still answers from its scripted model">live · {String(r.settings.provider ?? "")}{r.settings.model ? ` / ${String(r.settings.model)}` : ""}</span> : null}{" "}
            <span className="muted">{r.source === "created" ? "made on this host" : "shipped with its release"}</span></h4>
          <table className="lib-kv"><tbody>
            <tr><th>Adapter</th><td><code>{r.adapter}</code> · {adapters[r.adapter]?.title ?? "not registered on this host"}</td></tr>
            <tr><th>Capabilities</th><td data-testid="lib-model-capabilities">{Object.entries(r.capabilities).map(([k, v]) => `${k}: ${showValue(v)}`).join(" · ")}</td></tr>
            <tr><th>Pinned settings</th><td>{Object.entries(r.settings).filter(([k]) => !(k in r.capabilities)).map(([k, v]) => `${k}: ${showValue(v)}`).join(" · ")}</td></tr>
            <tr><th>Connection</th><td className="muted">{adapters[r.adapter]?.live ? `${adapters[r.adapter]?.connection ?? "the host's own login"} (no secret is stored in the profile)` : "none: a scripted profile needs no credential"}</td></tr>
            <tr><th>Bound by</th><td>{r.permits.length ? r.permits.map((p) => `${p.release} (${p.handler} as ${p.role})`).join("; ") : <span className="muted">no release binds it to a role</span>}</td></tr>
            <tr><th>Callers</th><td><Callers list={r.callers} empty="No head revision you may see uses it." /></td></tr>
            <tr><th>Historical</th><td><Callers list={r.historical} empty="No older revision uses it." /></td></tr>
          </tbody></table>
          <div className="lib-row">
            <button className="btn small" onClick={() => setAdopt(adopt === r.ref ? null : r.ref)} aria-expanded={adopt === r.ref} data-testid="lib-adopt-open"
              title="Bind the role of selected Agent sites of one caller to this revision">Adopt at a caller…</button>
            <button className="btn small" onClick={() => void check(r.ref)} disabled={checking !== null} data-testid="lib-model-check"
              title={r.scripted ? "Answer a small fixed input offline, outside every workflow" : "Call this profile once with a small fixed input, outside every workflow (this spends the provider account's credits)"}>
              {checking === r.ref ? "Checking…" : r.scripted ? "Check (offline)" : "Check (live call)"}</button>
          </div>
          {checks.filter((c) => c.profile === r.ref).slice(-3).reverse().map((c) => <CheckReport key={c.id} c={c} />)}
          {adopt === r.ref ? <Adopt target={r} kind="model" viewer={viewer} onDone={done}
            sites={revs.filter((o) => o.ref !== r.ref).flatMap((o) => o.callers)} /> : null}
        </section>
      ))}
      <section className="lib-rev" data-testid="lib-model-new">
        <h4>New revision</h4>
        {!adapter ? <p className="muted">The adapter {last.adapter} is not registered on this host.</p> : !form ? (
          <div className="lib-row">
            <button className="btn small" onClick={() => { setForm({ ...last.settings }); setFormAdapter(null); setProblems([]); setMsg(null); }} data-testid="lib-model-new-open">New revision from {last.ref}…</button>
          </div>
        ) : (
          <form className="lib-model-form" onSubmit={(e) => { e.preventDefault(); void save(); }} data-testid="lib-model-form">
            <label className="lib-setting" title="Another name makes revision 1 of a new profile">Profile <input type="text" value={formName ?? name} maxLength={64}
              data-testid="lib-model-name" onChange={(e) => setFormName(e.target.value)} /></label>
            <label className="lib-setting">Adapter <select value={adapterName} data-testid="lib-model-adapter" onChange={(e) => {
              setFormAdapter(e.target.value); setForm(e.target.value === last.adapter ? { ...last.settings } : defaults(e.target.value)); setProblems([]);
            }}>{Object.entries(adapters).map(([k, a]) => <option key={k} value={k}>{a.title}</option>)}</select></label>
            <p className="muted">{adapter.title}. {adapter.doc} A revision is immutable once it is made.</p>
            {Object.entries(adapter.settings).map(([k, s]) => {
              const p = problem(k);
              const v = form[k];
              return (
                <div key={k} className="lib-setting" data-testid="lib-setting" data-setting={k} data-invalid={!!p}>
                  {s.type === "boolean" ? (
                    <label><input type="checkbox" checked={v === true} disabled={s.fixed} onChange={(e) => setForm({ ...form, [k]: e.target.checked })} aria-invalid={!!p} /> {k}</label>
                  ) : s.type === "integer" ? (
                    <label>{k} <input type="number" value={typeof v === "number" ? v : ""} onChange={(e) => setForm({ ...form, [k]: e.target.value === "" ? null : Number(e.target.value) })} aria-invalid={!!p} /></label>
                  ) : s.type === "choice" ? (
                    <label>{k} <select value={String(v ?? "")} onChange={(e) => setForm({ ...form, [k]: e.target.value })} aria-invalid={!!p}>
                      {(s.of ?? []).map((o) => <option key={o} value={o}>{o}</option>)}</select></label>
                  ) : s.type === "string" ? (
                    <label>{k} <input type="text" value={String(v ?? "")} maxLength={s.maxLength} placeholder="the provider's default" onChange={(e) => setForm({ ...form, [k]: e.target.value })} aria-invalid={!!p} /></label>
                  ) : (
                    <fieldset><legend>{k}</legend>{(s.of ?? []).map((o) => {
                      const list = Array.isArray(v) ? (v as string[]) : [];
                      return <label key={o}><input type="checkbox" checked={list.includes(o)} onChange={(e) => setForm({ ...form, [k]: e.target.checked ? [...list, o] : list.filter((x) => x !== o) })} /> {o}</label>;
                    })}</fieldset>
                  )}
                  <span className="muted"> {s.doc}{s.capability ? " (a capability a leaf may require)" : ""}{s.fixed ? " (fixed by this adapter)" : ""}</span>
                  {p ? <div className="lib-error" role="alert" data-testid="lib-setting-error">{p.message}</div> : null}
                </div>
              );
            })}
            <div className="lib-row">
              <button className="btn small primary" type="submit" data-testid="lib-model-save">Create revision</button>
              <button className="btn small" type="button" onClick={() => { setForm(null); setFormAdapter(null); setFormName(null); setProblems([]); }}>Cancel</button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}

function Fields({ item }: { item: Item }) {
  const rows = Object.entries(item).filter(([k, v]) => !["kind", "id", "title", "description", "types", "status"].includes(k) && v != null && v !== "" && !(Array.isArray(v) && !v.length)
    && !(item.kind === "workflow" && k === "origin"));
  const show = (v: unknown) => (Array.isArray(v) ? v.join(", ") : typeof v === "object" ? Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}: ${Array.isArray(x) ? x.join(" | ") : String(x)}`).join(", ") || "—" : String(v));
  return (
    <table className="lib-kv" data-testid="lib-fields"><tbody>
      {!isMachineId(item.id) && <tr><th>Identity</th><td><code>{item.id}</code> · {item.status}</td></tr>}
      {item.types.length ? <tr><th>Types</th><td>{item.types.join(", ")}</td></tr> : null}
      {rows.map(([k, v]) => <tr key={k}><th>{k}</th><td>{isMachineId(show(v)) ? <TechDetails rows={[[k, v]]} /> : show(v)}</td></tr>)}
    </tbody></table>
  );
}

function WorkflowAccess({ id, onChanged }: { id: string; onChanged: () => void }) {
  const { get, post } = useLib();
  const [vis, setVis] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let on = true;
    get<{ restricted: Record<string, string> }>("/library/visibility?as=reviewer").then((r) => { if (on) setVis(r.restricted[id] ?? "public"); }).catch((e) => { if (on) setErr(errText(e)); });
    return () => { on = false; };
  }, [id, get]);
  const change = async (v: string) => {
    try { await post("/library/visibility", { workflow: id, visibility: v }); setVis(v); setErr(null); onChanged(); } catch (e) { setErr(errText(e)); }
  };
  return (
    <div className="lib-row">
      <label>Visible to <select value={vis ?? "public"} disabled={vis == null} onChange={(e) => void change(e.target.value)} data-testid="lib-visibility">
        <option value="public">every principal</option>
        <option value="reviewer">principals that read reviewer material</option>
      </select></label>
      {err ? <span className="lib-error" role="alert">{err}</span> : null}
    </div>
  );
}

/** Write an AGENTS.md revision: revision 1 of a new file (`name` null: the author names it; a name taken is refused)
    or the next revision of `name` after `base`. The text may be read from a Markdown file of this server. */
function AgentsMdWriter({ name, base, start, onSaved, onCancel }: { name: string | null; base?: number; start?: LibAgentsMdRev; onSaved: (r: LibAgentsMdRev) => void; onCancel: () => void }) {
  const [newName, setNewName] = useState("");
  const [text, setText] = useState(start?.text ?? "");
  const [description, setDescription] = useState(start?.description ?? "");
  const [origin, setOrigin] = useState<{ path: string; sha256: string } | undefined>(undefined);
  const [path, setPath] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const read = async () => {
    setErr(null);
    try { const r = await importHostFile(path.trim()); setText(r.text); setOrigin(r.origin); if (name === null && !newName) setNewName(nameFromPath(r.origin.path)); } catch (e) { setErr(errText(e)); }
  };
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      onSaved(await addAgentsMd({ name: name ?? newName.trim(), text, description, ...(origin ? { origin } : {}), ...(name === null ? { create: true } : { base }) }));
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  return (
    <form className="lib-model-form" onSubmit={(e) => { e.preventDefault(); void save(); }} data-testid="lib-agentsmd-form">
      {name === null ? <label className="lib-setting">Name <input value={newName} onChange={(e) => setNewName(e.target.value)} maxLength={63} spellCheck={false} placeholder="team-rules" data-testid="lib-agentsmd-name" /></label>
        : <p className="muted">Revision {(base ?? 0) + 1} of <code>{name}</code>. A revision is immutable once it is made; workflows keep the text they copied until their author adds the new one.</p>}
      <label className="lib-setting">Description <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} data-testid="lib-agentsmd-description" /></label>
      <label className="lib-setting">Markdown <textarea rows={10} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} data-testid="lib-agentsmd-text" /></label>
      <div className="lib-row">
        <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/path/to/AGENTS.md on this host" size={32} aria-label="AGENTS.md path on this host" data-testid="lib-agentsmd-path" />
        <button type="button" className="btn small" disabled={!path.trim()} onClick={() => void read()} data-testid="lib-agentsmd-read">Read file</button>
        {origin && <span className="muted" data-testid="lib-agentsmd-origin">from <code>{origin.path}</code></span>}
      </div>
      <div className="lib-row">
        <button className="btn small primary" type="submit" disabled={busy || !text.trim() || (name === null && !newName.trim())} data-testid="lib-agentsmd-save">{name === null ? "Create file" : "Add revision"}</button>
        <button className="btn small" type="button" onClick={onCancel}>Cancel</button>
        {err ? <span className="lib-error" role="alert" data-testid="lib-agentsmd-error">{err}</span> : null}
      </div>
    </form>
  );
}

/** A library AGENTS.md file: each revision's Markdown, digest and origin, the workflows that give it, and a new revision. */
function AgentsMdDetail({ name, viewer, version, onChanged }: { name: string; viewer: string; version: number; onChanged: () => void }) {
  const { get } = useLib();
  const [revs, setRevs] = useState<LibAgentsMdRev[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [writing, setWriting] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(async () => {
    try { setRevs((await get<{ revisions: LibAgentsMdRev[] }>(`/library/agents-md/${encodeURIComponent(name)}?as=${viewer}`)).revisions); setErr(null); } catch (e) { setErr(errText(e)); }
  }, [name, viewer, get]);
  useEffect(() => { void load(); }, [load, version]);
  if (!revs) return err ? <div className="lib-error" role="alert">{err}</div> : <div className="muted">Loading…</div>;
  const last = revs[revs.length - 1];
  const uses = (list: LibAgentsMdRev["callers"], empty: string) => (list?.length
    ? <ul className="lib-callers">{list.map((u, i) => <li key={i} data-testid="lib-agentsmd-user" data-workflow={u.workflow}><code>{u.workflow}</code> revision {u.revision} · {u.where}</li>)}</ul>
    : <span className="muted">{empty}</span>);
  return (
    <div data-testid="lib-agentsmd" data-name={name}>
      {msg ? <div className="lib-note" role="status" data-testid="lib-message">{msg}</div> : null}
      {[...revs].reverse().map((r) => (
        <section key={r.ref} className="lib-rev" data-testid="lib-revision" data-ref={r.ref}>
          <h4>{r.ref} {r === last ? <span className="lib-badge revision">latest</span> : null}</h4>
          <table className="lib-kv"><tbody>
            {r.description ? <tr><th>Description</th><td>{r.description}</td></tr> : null}
            <tr><th>Digest</th><td><code title={r.sha256}>{short(r.sha256)}</code> · {new TextEncoder().encode(r.text).length} bytes</td></tr>
            {r.origin ? <tr><th>Imported from</th><td><code>{r.origin.path}</code></td></tr> : null}
            <tr><th>Given by</th><td>{uses(r.callers, "No head revision you may see gives it.")}</td></tr>
            <tr><th>Historical</th><td>{uses(r.historical, "No older revision gives it.")}</td></tr>
          </tbody></table>
          <details><summary className="small">Markdown</summary><pre className="small" data-testid="lib-agentsmd-show">{r.text}</pre></details>
        </section>
      ))}
      <section className="lib-rev" data-testid="lib-agentsmd-new">
        <h4>New revision</h4>
        {writing ? <AgentsMdWriter name={name} base={last.revision} start={last} onCancel={() => setWriting(false)}
          onSaved={(r) => { setWriting(false); setMsg(r.created === false ? `Nothing new: the same text as ${r.ref}.` : `Added ${r.ref}. Workflows keep the text they copied until you add it to them.`); void load(); onChanged(); }} />
          : <button className="btn small" onClick={() => { setWriting(true); setMsg(null); }} data-testid="lib-agentsmd-revise">New revision from {last.ref}…</button>}
      </section>
    </div>
  );
}

/** Fork a saved workflow into a draft under a new definition id (its origin is kept). */
function ForkWorkflow({ id, viewer, onForked }: { id: string; viewer: string; onForked: (id: string) => void }) {
  const { post } = useLib();
  const [name, setName] = useState(`${id}-fork`.slice(0, 64));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fork = async () => {
    setBusy(true); setErr(null);
    try {
      const r = await post<{ workflow: string }>(`/library/workflows/${encodeURIComponent(id)}/fork?as=${viewer}`, { id: name.trim() });
      onForked(r.workflow);
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  return (
    <form className="lib-row" onSubmit={(e) => { e.preventDefault(); void fork(); }} data-testid="lib-fork">
      <label>Fork as <input value={name} onChange={(e) => setName(e.target.value)} maxLength={64} spellCheck={false} aria-label="The id of the new workflow" data-testid="lib-fork-id" /></label>
      <button className="btn small" type="submit" disabled={busy || !name.trim()} data-testid="lib-fork-go"
        title="Copy the head revision into an unpublished draft under this new id. This workflow, its revisions and its runs do not change.">Fork into a draft</button>
      {err ? <span className="lib-error" role="alert" data-testid="lib-fork-error">{err}</span> : null}
    </form>
  );
}

/** `apiBase` / `headers` / `features` / `onOpenCaller` (default: this host's library): another product's library
    routes, the headers its requests carry, what it offers and what opening a caller does. */
export default function LibraryView({ onOpenWorkflow, onChanged, apiBase = "", headers, features, onOpenCaller }: {
  onOpenWorkflow: (id: string) => void; onChanged: () => void; apiBase?: string; headers?: () => Record<string, string>; features?: LibraryFeatures; onOpenCaller?: (c: Caller) => void;
}) {
  const { viewer: fv, drafts: fd, fork: ff, visibility: fvis } = features ?? {};
  const conn = useMemo(() => connect(apiBase, headers, { viewer: fv, drafts: fd, fork: ff, visibility: fvis }, onOpenCaller), [apiBase, headers, fv, fd, ff, fvis, onOpenCaller]);
  const { get } = conn;
  const [viewer, setViewer] = useState("author");
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [archived, setArchived] = useState(false);
  const [items, setItems] = useState<Item[] | null>(null);
  const [kinds, setKinds] = useState<string[]>([]);
  const [sel, setSel] = useState<{ kind: string; id: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const list = usePane("studio.library.list", 300, 200, 560);
  const load = useCallback(async () => {
    const p = new URLSearchParams({ as: viewer });
    if (q.trim()) p.set("q", q.trim());
    if (kind) p.set("kind", kind);
    if (status) p.set("status", status);
    if (archived) p.set("archived", "true");
    try {
      const r = await get<{ kinds: string[]; items: Item[] }>(`/library?${p}`);
      setItems(r.items); setKinds(r.kinds); setErr(null);
    } catch (e) { setErr(errText(e)); }
  }, [viewer, q, kind, status, archived, get]);
  useEffect(() => { const t = window.setTimeout(() => void load(), 150); return () => window.clearTimeout(t); }, [load, version]);
  const changed = () => { setVersion((v) => v + 1); onChanged(); };
  const hostLib = !apiBase;  // this host's own library: its AGENTS.md files are written here
  const [newMd, setNewMd] = useState(false);
  const current = items?.find((i) => sel && i.kind === sel.kind && i.id === sel.id) ?? null;
  const groups = useMemo(() => {
    const by: Record<string, Item[]> = {};
    for (const it of items ?? []) (by[it.kind] ??= []).push(it);
    return by;
  }, [items]);
  return (
    <LibCtx.Provider value={conn}>
    <div className="lib" data-testid="lib">
      <div className="lib-head">
        <h3>Component library</h3>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search names, descriptions and types" aria-label="Search the library" data-testid="lib-search" />
        <label>Kind <select value={kind} onChange={(e) => setKind(e.target.value)} data-testid="lib-kind">
          <option value="">all</option>
          {kinds.map((k) => <option key={k} value={k}>{KIND_TITLES[k] ?? k}</option>)}
        </select></label>
        <label>Status <select value={status} onChange={(e) => setStatus(e.target.value)} data-testid="lib-status">
          <option value="">any</option>
          {["draft", "revision", "historical", "unused", "archived"].map((s) => <option key={s} value={s}>{s}</option>)}
        </select></label>
        <label><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} data-testid="lib-archived" /> archived</label>
        {hostLib && <button className="btn small" onClick={() => { setNewMd(true); setSel(null); }} data-testid="lib-agentsmd-create"
          title="Revision 1 of a new AGENTS.md file a workflow's Agents can be given">＋ AGENTS.md file</button>}
        {conn.features.viewer && <label title="A simulated observer principal: what it may not see is absent">View as <select value={viewer} onChange={(e) => { setViewer(e.target.value); setSel(null); }} data-testid="lib-viewer">
          {VIEWERS.map((v) => <option key={v} value={v}>{v}</option>)}
        </select></label>}
      </div>
      {err ? <div className="lib-error" role="alert" data-testid="lib-load-error">{err}</div> : null}
      <div className="lib-body" style={{ "--lib-list": `${list.size}px` } as React.CSSProperties}>
        {!list.folded && <nav className="lib-list" aria-label="Components" data-testid="lib-list">
          {items && !items.length ? <p className="muted">Nothing matches.</p> : null}
          {Object.entries(groups).map(([k, list]) => (
            <div key={k} className="lib-group" data-testid="lib-group" data-kind={k}>
              <h4>{KIND_TITLES[k] ?? k} <span className="muted">{list.length}</span></h4>
              {list.map((it) => (
                <button key={it.id} className={current === it ? "lib-item active" : "lib-item"} onClick={() => { setSel({ kind: it.kind, id: it.id }); setNewMd(false); }}
                  data-testid="lib-item" data-kind={it.kind} data-id={it.id} aria-current={current === it}>
                  <span className="lib-item-title">{it.title}</span>
                  <span className={`lib-badge ${it.status}`}>{it.status}</span>
                  {it.kind === "skill" ? <span className="muted" data-testid="lib-item-callers"> {it.callers} caller{it.callers === 1 ? "" : "s"}</span> : null}
                  {it.description ? <span className="lib-item-doc muted">{it.description}</span> : null}
                </button>
              ))}
            </div>
          ))}
        </nav>}
        <Splitter dir="x" side="before" pane={list} label="component list" testId="lib-splitter" keyboard />
        <div className="lib-detail" data-testid="lib-detail">
          {newMd && !current ? <section className="lib-rev" data-testid="lib-agentsmd-new-file"><h4>New AGENTS.md file</h4>
            <AgentsMdWriter name={null} onCancel={() => setNewMd(false)} onSaved={(r) => { setNewMd(false); changed(); setSel({ kind: "agentsmd", id: r.name }); }} /></section>
          : !current ? <p className="muted">Pick a component to inspect it.</p> : (
            <>
              <header className="lib-detail-head" data-testid="lib-detail-head">
                <h3>{current.title}</h3>
                <span className="lib-badge kind">{KIND_TITLES[current.kind] ?? current.kind}</span>
                <span className={`lib-badge ${current.status}`}>{current.status}</span>
                {isMachineId(current.id) ? <TechDetails key={current.id} rows={[["Component ID", current.id]]} />
                  : <code className="muted small lib-detail-id">{current.id}</code>}
                {current.kind === "workflow" && <button className="btn small primary lib-detail-open" onClick={() => onOpenWorkflow(current.id)} data-testid="lib-open-workflow">Open workflow</button>}
                {current.description ? <p className="muted">{current.description}</p> : null}
              </header>
              {current.kind === "skill" ? <SkillDetail key={`${current.id}/${viewer}`} name={current.id} viewer={viewer} version={version} onChanged={changed} />
                : current.kind === "agentsmd" && hostLib ? <AgentsMdDetail key={`${current.id}/${viewer}`} name={current.id} viewer={viewer} version={version} onChanged={() => { agentsMdChanged(); changed(); }} />
                : current.kind === "model" && current.adapter ? <ModelDetail key={`${current.id}/${viewer}`} name={current.id} viewer={viewer} version={version} onChanged={changed} />
                  : <section className="lib-section" aria-label="Properties"><h4>Properties</h4><Fields item={current} /></section>}
              {current.kind === "workflow" ? (
                <>
                  {current.origin ? (() => {
                    const o = current.origin as { workflow: string; revision: number; definition: string };
                    return <section className="lib-section" aria-label="Provenance"><h4>Provenance</h4>
                      <p data-testid="lib-origin">Forked from <code>{o.workflow}</code> revision {o.revision} <span className="muted">(content <code title={o.definition}>{short(o.definition)}</code>)</span></p></section>;
                  })() : null}
                  {(conn.features.fork && current.revisions?.length) || conn.features.visibility ? (
                    <section className="lib-section" aria-label="Sharing"><h4>Fork and visibility</h4>
                      {conn.features.fork && current.revisions?.length ? <ForkWorkflow key={`fork/${current.id}`} id={current.id} viewer={viewer} onForked={(id) => { changed(); onOpenWorkflow(id); }} /> : null}
                      {conn.features.visibility && <WorkflowAccess key={current.id} id={current.id} onChanged={changed} />}
                    </section>) : null}
                </>
              ) : null}
            </>
          )}
        </div>
      </div>
    </div>
    </LibCtx.Provider>
  );
}
