/* The Agent Studio API (/api/v1/studio, backend/app/studio/routes.py) and the canvas source of a Studio project
   (canvasApi.ts): the native canvas edits a Studio workflow draft, validates it against the project's palette, freezes
   it as an immutable revision and replays the Rounds of its runs through the same component as the Workflows view. */
import { api, ApiError } from "../api";
import type { CanvasApi, ExposeAdded } from "./canvasApi";
import type { NativeDef, NLayout, NRegistry, Problem } from "./DataEditor";
import type { DraftInfo, Replay, WDef } from "./NativeCanvas";

export const KINDS = ["workflow", "agent", "skill", "model", "type", "tool", "policy", "role", "source", "agentsmd"] as const;
export type Kind = (typeof KINDS)[number];

export interface StoreStatus { name: string; exists: boolean; default: boolean; ready: boolean; schema?: number; store?: string; catalogSha256?: string; problem?: string }
export interface Project { project: string; name: string; origin: string; capabilities: string[] }
export interface RevRef { revision: string; number: number; digest: string; note?: string }
/** `category`: the Library category the definition is filed under in its project (null or absent: none). */
export interface Item { definition: string; kind: Kind; name: string; archived: boolean; category?: string | null; revisions: RevRef[] }
export interface Diag { path: string; code: string; message: string; severity?: string; repair?: string; line?: number; node?: string; port?: string; edge?: { from?: string; outcome?: string; to?: string } }
export interface Draft { draft: string; definition: string; project: string; kind: Kind; name: string; generation: number; baseRevision: string | null; body: Record<string, unknown>; layout: NLayout | null; private: boolean; owner: string; discarded: boolean }
export interface DefView { definition: string; project: string; kind: Kind; name: string; archived: boolean; revisions: RevRef[]; revision: string | null; number: number | null; body: Record<string, unknown> | null; layout: NLayout | null; draft: Draft | null }
/** What a model adapter declares (a provider's `declared`, server `studio/modelspec.py`): its model identifiers (the
    first is the default), modalities, structured output, tool support, limits (maxima) and connection use. */
export interface ModelCaps {
  models: string[]; modalities: { input: string[]; output: string[] }; structuredOutput: boolean; toolSupport: boolean;
  limits: { outputTokens?: number; timeMs?: number }; connection: "none" | "optional" | "required"; legacy: boolean;
}
/** `declared` and `options` (the modality vocabulary and the connection references this host authorizes): providers
    only. */
export interface Capability {
  ref: string; pack: string; kind: string; digest: string; descriptor: Record<string, unknown>; declared?: ModelCaps;
  options?: { modalities: string[]; connections: string[] };
}
export interface Wait { wait: string; run: string; node: string; op: string; handler: string | null; callPath: string | null; round: number | null; prompt?: unknown; grant: string; reply: string; event?: string; label?: string }
export interface Gate { gate: string; run: string; rule: string; site: string; phase: string; round: number | null; seq: number; modes?: Record<string, boolean>; outRefused?: string | null }
export interface RunView {
  run: string; project: string; revision: string; release: string; mode: string; origin: string; budget: { limit: number; used: number };
  inputs: Record<string, unknown>; state: string; status: string; exitReason?: string | null; error?: string | null; node?: string | null; loop?: string | null; round?: number | null;
  outputs?: { status?: string; outputs?: Record<string, unknown> } | null; invocations?: { run: string; parent: string | null; depth: number; callPath: string | null; status: string; exitReason: string | null; node: string | null; round: number | null; workflow: string }[];
  gate?: Gate | null; waits?: Wait[];
  /** The machine the run runs on (frozen at launch), null: this server. */
  machine?: RunMachine | null;
}
export interface RunMachine { name: string; envScript: string; workDir: string; timeoutSeconds: number }
export interface MachineCall { call: string; node: string; label: string; machine: string; command: string; cwd: string; rc: number | null; stdout: string; stderr: string; error: string | null; startedAt: number; endedAt: number | null }
export interface RunRowS { run: string; revision: string; mode: string; origin: string; status: string }
export interface Event { cursor: number; run: string; callPath: string | null; seq: number; kind: string; loop: string | null; round: number | null; node: string | null; handler: string | null; attempt: number | null; op: string | null; outcome: string | null; note: string | null }
export interface Verdict { run: string; rule: string; site: string; seq: number; verdict: string; operands: Record<string, unknown> }
export interface Boundary { boundary: string; loop: string; round: number; seq: number; digest: string; charged: number }
export interface ForkPreview { run: string; boundary: string; loop: string; round: number; slots: Record<string, unknown>; overrides: Record<string, unknown>; reused: { rounds: number[]; activations: number }; budget: { limit: number; inherited: number }; token: string }
export interface Rule { id: string; kind: "break" | "assert"; site: string; call?: string; round?: number; expr?: string }

const TOKEN_KEY = "waw.studio.token";
/** The Studio principal token this browser tab acts with (none: the signed-in user, the store's owner). */
export const studioToken = () => sessionStorage.getItem(TOKEN_KEY) || "";
export const setStudioToken = (t: string) => (t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY));
const cap = encodeURIComponent;
const hdr = () => (studioToken() ? { "X-Studio-Token": studioToken() } : undefined);
/** The headers of a Studio request (for a component that makes its own calls, such as the Skill package editor). */
export const studioHeaders = (): Record<string, string> => hdr() ?? {};
export const sget = <T,>(path: string) => api<T>("GET", `/studio${path}`, undefined, { headers: hdr() });
export const spost = <T,>(path: string, body?: unknown) => api<T>("POST", `/studio${path}`, body ?? {}, { headers: hdr() });
export const sput = <T,>(path: string, body?: unknown) => api<T>("PUT", `/studio${path}`, body ?? {}, { headers: hdr() });
export const sdel = <T,>(path: string) => api<T>("DELETE", `/studio${path}`, undefined, { headers: hdr() });
export const storePath = (store: string) => `/stores/${cap(store)}`;
/** A store as the UI names it: a workspace. The built-in store `default` is the user's Personal workspace; a store
    that was named `personal` before that is told apart from it. */
export const workspaceLabel = (store: string) => (store === "default" ? "Personal" : store === "personal" ? "personal (separate workspace)" : store);
/** The server's store names (backend/app/studio/store.py STORE_NAME). */
export const WORKSPACE_NAME = /^[a-z0-9][a-z0-9_-]{0,47}$/;
export const WORKSPACE_NAME_RULE = "A workspace name uses lowercase letters, digits, - and _, starts with a letter or digit and has at most 48 characters.";
/** New workspaces may not take these: both would read as the Personal workspace. */
export const RESERVED_WORKSPACES = ["default", "personal"];
/** Why a new workspace cannot have this name (null: it can), given the workspaces already known. */
export function newWorkspaceProblem(name: string, known: string[]): string | null {
  if (RESERVED_WORKSPACES.includes(name.toLowerCase())) return `“${name}” is reserved for your Personal workspace. Choose another name.`;
  if (!WORKSPACE_NAME.test(name)) return WORKSPACE_NAME_RULE;
  if (known.includes(name)) return `A workspace named ${workspaceLabel(name)} already exists. Choose it in the workspace picker, or pick another name.`;
  return null;
}
let issued = 0;
/** A request id: a retried request with the same id is answered once. */
export const requestId = (tag: string) => `${tag}-${Date.now().toString(36)}-${(issued++).toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/** A Studio diagnostic as the canvas shows one. */
export const asProblem = (d: Diag): Problem => ({ path: d.path, message: d.message, code: d.code, repair: d.repair, node: d.node, port: d.port, edge: d.edge });
const split = (ds: Diag[]) => ({ errors: ds.filter((d) => (d.severity ?? "error") === "error").map(asProblem), warnings: ds.filter((d) => d.severity && d.severity !== "error").map(asProblem) });
/** A stored workflow body as the canvas edits it (the canvas names it; the store does not keep the name in the body). */
export const asDef = (v: { definition: string; name: string }, body: Record<string, unknown> | null, number?: number | null): NativeDef =>
  ({ ...(body ?? { schemaVersion: 4, registry: "studio@1", entry: "", returns: ["completed"], data: {}, nodes: {} }), id: v.definition, title: v.name, ...(number ? { revision: number } : {}) }) as unknown as NativeDef;
export const asBody = (d: WDef): Record<string, unknown> => {
  const { id: _id, revision: _rev, title: _title, ...rest } = d as WDef & { title?: string };
  void _id; void _rev; void _title;
  return rest;
};

const layoutKey = (store: string, revision: string) => `waw.studio.layout.${store}.${revision}`;
/** The layout a frozen revision is drawn with: the author's layout-only changes to it, else the one it was frozen with. */
export function revisionLayout(store: string, revision: string | null, frozen: NLayout | null): NLayout {
  if (revision) {
    try {
      const v = JSON.parse(localStorage.getItem(layoutKey(store, revision)) ?? "null");
      if (v && typeof v === "object") return v as NLayout;
    } catch { /* an unreadable copy is ignored */ }
  }
  return frozen ?? {};
}
function keepLayout(store: string, revision: string, layout: NLayout) {
  try { localStorage.setItem(layoutKey(store, revision), JSON.stringify(layout)); } catch { /* storage full: not kept */ }
}

/** The canvas source of one project of one store. A canvas draft token is `<draft id>:<generation>`. */
export function studioCanvasApi(store: string, project: string): CanvasApi {
  const base = storePath(store);
  const view = (id: string, revision?: number) => sget<DefView>(`${base}/definitions/${cap(id)}${revision ? `?revision=${revision}` : ""}`);
  const info = (v: DefView, d: Draft, valid?: boolean, errors?: Problem[]): DraftInfo =>
    ({ definition: asDef(v, d.body), layout: d.layout, baseRevision: v.revisions.find((r) => r.revision === d.baseRevision)?.number ?? null, token: `${d.draft}:${d.generation}`, valid, errors });
  const conflict = (message: string) => new ApiError(409, "DRAFT_CONFLICT", message);
  /** `token` null: a new draft (refused when a draft was saved elsewhere since this copy was read without one). */
  const save = async (id: string, def: WDef, layout: NLayout, token: string | null, baseNumber = 0) => {
    const v = await view(id);
    const baseRevision = v.revisions.find((r) => r.number === baseNumber)?.revision;
    // a draft saved elsewhere since this copy was opened (without one) is not overwritten
    if (!token && v.draft) throw conflict(`a draft of ${v.name} was saved elsewhere since it was opened`);
    const [did, gen] = token ? token.split(":") : [undefined, ""];
    try {
      const d = did
        ? await sput<Draft>(`${base}/drafts/${cap(did)}`, { generation: Number(gen), body: asBody(def), layout })
        : await spost<Draft>(`${base}/drafts`, { project, definition: id, body: asBody(def), layout, baseRevision, requestId: requestId("draft") });
      return { v, d };
    } catch (e) {
      // the canvas knows a draft changed elsewhere by the workflow engine's code
      if (e instanceof ApiError && (e.code === "stale_generation" || e.code === "draft_discarded")) throw new ApiError(e.status, "DRAFT_CONFLICT", e.message, e.details, e.location);
      throw e;
    }
  };
  return {
    key: `studio:${store}`,
    library: false,
    // the Designer's own bar saves, freezes (a frozen revision, not a published one) and has Undo / Redo
    host: { ownBar: true, ownUndo: true, hideEditTools: true, keepInView: true, words: { publish: "freeze", published: "frozen", unpublished: "unfrozen", saved: "frozen" } },
    validate: async (definition, id) => {
      const r = await spost<{ valid: boolean; diagnostics: Diag[] }>(`${base}/projects/${cap(project)}/check`, { kind: "workflow", body: asBody(definition), definition: id || undefined });
      return { valid: r.valid, ...split(r.diagnostics) };
    },
    saveDraft: async (id, b) => {
      const { v, d } = await save(id, b.definition, b.layout, b.token, b.baseRevision);
      const c = await spost<{ valid: boolean; diagnostics: Diag[] }>(`${base}/drafts/${cap(d.draft)}/validate`);
      return info(v, d, c.valid, split(c.diagnostics).errors);
    },
    // (the canvas stores the layout of a draft it edits with saveDraft, from its token)
    saveLayout: async (id, layout) => {
      const v = await view(id);
      // a draft saved elsewhere since this revision was opened: its layout is not replaced by this one
      if (v.draft) throw conflict(`a draft of ${v.name} was saved elsewhere since it was opened`);
      // a frozen revision is immutable: a layout-only change to it is the author's own view of it (this browser)
      if (v.revision) keepLayout(store, v.revision, layout);
    },
    draft: async (id, token) => {
      const v = await view(id);
      const d = v.draft;
      if (!d || (token && token.split(":")[0] !== d.draft)) return null;
      const c = await spost<{ valid: boolean; diagnostics: Diag[] }>(`${base}/drafts/${cap(d.draft)}/validate`);
      return info(v, d, c.valid, split(c.diagnostics).errors);
    },
    publish: async (id, b) => {
      // from the draft this copy was saved as (a draft saved elsewhere since, or one it never read, is not frozen over)
      const { v, d } = await save(id, b.definition, b.layout, b.token ?? null, b.baseRevision);
      b.onDraft?.(info(v, d));
      const r = await spost<{ revision: string; number: number; created: boolean }>(`${base}/drafts/${cap(d.draft)}/freeze`, { generation: d.generation, requestId: requestId("freeze") });
      // like a published workflow, a frozen one has no draft left (the revision is its content)
      await sdel(`${base}/drafts/${cap(d.draft)}`);
      return { definition: asDef(v, d.body, r.number), created: r.created };
    },
    discardDraft: async (id) => {
      const v = await view(id);
      if (v.draft) await sdel(`${base}/drafts/${cap(v.draft.draft)}`);
    },
    runDefinition: async (run) => {
      const r = await sget<RunView>(`${base}/runs/${cap(run)}`);
      const rev = await sget<{ definition: string; name: string; number: number; body: Record<string, unknown> }>(`${base}/revisions/${cap(r.revision)}`);
      return { definition: asDef(rev, rev.body, rev.number) as WDef };
    },
    replay: (run, q) => sget<Replay>(`${base}/runs/${cap(run)}/rounds${q.iteration != null || q.loop ? "?" : ""}${[q.iteration != null ? `round=${q.iteration}` : "", q.loop ? `loop=${cap(q.loop)}` : ""].filter(Boolean).join("&")}`),
    child: async (r) => {
      const v = await view(r.id, r.revision);
      return { definition: asDef(v, v.body, v.number), layout: revisionLayout(store, v.revision, v.layout) };
    },
    registry: (_release, pins) => {
      const revs = [...new Set((pins ?? []).filter((h) => h.startsWith("agent.")).map((h) => h.slice("agent.".length)))].sort();
      return sget<NRegistry>(`${base}/projects/${cap(project)}/palette${revs.length ? `?agents=${revs.map(encodeURIComponent).join(",")}` : ""}`);
    },
    runData: (run) => sget(`${base}/runs/${cap(run)}/data`),
    invocations: (run) => sget(`${base}/runs/${cap(run)}/invocations`),
    expose: async (id, b) => {
      const v = await view(id);
      const revision = v.revisions.find((r) => r.number === b.revision)?.revision;
      const r = await spost<{ added: ExposeAdded; number?: number }>(`${base}/projects/${cap(project)}/data/expose`, { ...b, revision, ...(b.dryRun ? {} : { requestId: requestId("expose") }) });
      return { definition: { revision: r.number ?? b.revision }, added: r.added };
    },
  };
}
