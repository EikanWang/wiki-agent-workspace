/* Where the native canvas (NativeCanvas.tsx, Composition.tsx) reads and stores what it edits. The Workflows view uses
   the workflow engine's own routes (/workflows/…, the default); another host of the same canvas (Agent Studio)
   provides its own source through `CanvasApiContext`. A source with `library: false` has none of the component
   library's actions (implementations, extraction, exposing a row, forks of a child), which are routes of /library. */
import { createContext } from "react";
import { ApiError, del, get, post, put } from "../api";
import type { NativeDef, NLayout, NRegistry, Problem } from "./DataEditor";
import type { DraftInfo, Replay, WDef } from "./NativeCanvas";

export interface ChildRef { id: string; revision: number }
export interface CanvasApi {
  /** "" for the workflow engine; any other source names itself (the registries it serves carry it as `source`, and
      the children its calls name are cached under it). */
  key: string;
  library: boolean;
  validate: (definition: WDef & { revision: number }, id: string) => Promise<{ valid: boolean; errors: Problem[]; warnings: Problem[] }>;
  saveDraft: (id: string, body: { definition: WDef; layout: NLayout; baseRevision: number; token: string | null }) => Promise<DraftInfo>;
  saveLayout: (id: string, layout: NLayout) => Promise<unknown>;
  /** The stored draft as it is now, when it is still the one `token` named (null: none, or another one): a save
      refused with DRAFT_CONFLICT reads it to tell a save elsewhere that changed nothing of this copy's graph and
      layout from one that did (absent: every DRAFT_CONFLICT stands). */
  draft?: (id: string, token: string | null) => Promise<DraftInfo | null>;
  /** `token`: the stored draft this copy was last saved as (a source that checks it refuses a draft saved since with
      DRAFT_CONFLICT; the workflow engine checks `baseRevision` only). `onDraft`: told the draft it stored first, as
      soon as it is stored (a source that freezes a stored draft; the freeze after it may still fail). */
  publish: (id: string, body: { definition: WDef; layout: NLayout; baseRevision: number; token?: string | null; onDraft?: (r: DraftInfo) => void }) => Promise<{ definition: NativeDef; created: boolean }>;
  discardDraft: (id: string) => Promise<unknown>;
  runDefinition: (run: string) => Promise<{ definition: WDef }>;
  replay: (run: string, q: { iteration: number | null; loop: string | null; viewer: string }) => Promise<Replay>;
  child: (ref: ChildRef) => Promise<{ definition: NativeDef | null; layout: NLayout | null }>;
  /** `pins`: handlers the open graph uses that the release may not offer by default (a Studio graph's older Agent
   *  revisions), so their nodes show their own ports. */
  registry: (release: string, pins?: string[]) => Promise<NRegistry>;
  runData: (run: string, viewer: string) => Promise<{ versions: { id: string; value?: unknown }[] }>;
  invocations: (run: string, viewer: string) => Promise<{ root: string; tree: unknown }>;
  /** A source without the library's routes may still expose one keyed row of a collection to another consumer (a
      new revision of `id` with a visible projection task); absent: the library's `/workflows/{id}/expose`. */
  expose?: (id: string, body: { source: string; field: string; row: string; consumer: string; revision: number; dryRun: boolean }) => Promise<{ definition: { revision: number }; added: ExposeAdded }>;
  /** Opens the Skill a saved Agent node binds (Open bound Skill) where this source keeps its Skills. Absent: a source
      with the library opens the workflow engine's own bound Skill (SkillPackageEditor's bound view); one without it
      offers no Open bound Skill. */
  openSkill?: (ref: BoundSite) => void;
  /** ＋ New Agent of a host that keeps its Agents as its own components (an Agent Studio project): it creates and
      freezes a new Agent, and answers the handler to place and the registry that has it. Absent: ＋ New Agent places
      an Agent in the workflow's own `agents` map (a library source) or is off. */
  newAgent?: () => Promise<{ handler: string; name: string; registry: NRegistry }>;
  /** Open child of a host that shows each pinned child revision in its own place (an Agent Studio Designer tab):
      `sites` is the call path from the open graph down (one call, or a path of the call hierarchy). Absent: the
      child opens read-only in the canvas's own view (`view.open` of the layout). */
  openChild?: (sites: string[]) => void;
  /** How a host with its own design bar shows the canvas; absent: the Workflows view's own banner, tools and words. */
  host?: CanvasHost;
  /** Readable names of what a host identifies by machine ids (an Agent Studio workflow `wo_…`, a handler
      `agent.rv_…`); absent or undefined: the canvas shows the id itself, which is then the name. */
  names?: CanvasNames;
}
export interface CanvasNames {
  workflow?: (id: string) => string | undefined;
  handler?: (name: string) => string | undefined;
}
export interface CanvasHost {
  /** The host's bar saves, freezes and discards: no draft banner (only a read-only or stale notice) and no
      "never published" status while the graph has no revision. */
  ownBar?: boolean;
  /** The host's bar has Undo and Redo: the canvas toolbar has none (Ctrl+Z still works on the canvas). */
  ownUndo?: boolean;
  /** In a replayed run the edit-only tools (Undo, Redo, Group into Loop, Extract, Delete) are hidden, not disabled. */
  hideEditTools?: boolean;
  /** Fit the graph in view when it opens without a stored viewport and when a placed node lands outside the view. */
  keepInView?: boolean;
  /** The host's words for a stored revision (default: publish / published / unpublished / saved). */
  words?: Partial<CanvasWords>;
}
export interface CanvasWords { publish: string; published: string; unpublished: string; saved: string }
export const CANVAS_WORDS: CanvasWords = { publish: "publish", published: "published", unpublished: "unpublished", saved: "saved" };
export const wordsOf = (api: CanvasApi): CanvasWords => ({ ...CANVAS_WORDS, ...api.host?.words });
/** An Agent node of a saved revision: `nodePath` is the node's path on the canvas (a Loop's body under its id). */
export interface BoundSite { workflow: string; revision: number; nodePath: string[] }
export interface ExposeAdded { node: string; handler: string; literal: string; data: string; consumer: string; row: string }

const cap = encodeURIComponent;
const qs = (q: Record<string, string | number | null | undefined>) => {
  const s = Object.entries(q).filter(([, v]) => v != null && v !== "").map(([k, v]) => `${k}=${cap(String(v))}`).join("&");
  return s ? `?${s}` : "";
};

export const workflowsCanvasApi: CanvasApi = {
  key: "",
  library: true,
  validate: (definition) => post("/workflows/validate", { definition }),
  saveDraft: (id, body) => put(`/workflows/${cap(id)}/draft`, body),
  saveLayout: (id, layout) => put(`/workflows/${cap(id)}/layout`, { layout }),
  draft: (id) => get<DraftInfo>(`/workflows/${cap(id)}/draft`).catch((e) => {
    if (e instanceof ApiError && e.code === "NO_DRAFT") return null;
    throw e;
  }),
  publish: (id, { token: _token, onDraft: _onDraft, ...body }) => { void _token; void _onDraft; return put(`/workflows/${cap(id)}`, body); },
  discardDraft: (id) => del(`/workflows/${cap(id)}/draft`),
  runDefinition: (run) => get(`/workflows/runs/${run}`),
  replay: (run, q) => get(`/workflows/runs/${run}/replay${qs({ iteration: q.iteration, loop: q.loop, as: q.viewer })}`),
  child: (r) => get(`/workflows/${cap(r.id)}?revision=${r.revision}`),
  registry: (release) => get(`/workflows/registry?release=${cap(release)}`),
  runData: (run, viewer) => get(`/workflows/runs/${cap(run)}/data?as=${cap(viewer)}`),
  invocations: (run, viewer) => get(`/workflows/runs/${cap(run)}/invocations?as=${cap(viewer)}`),
};

export const CanvasApiContext = createContext<CanvasApi>(workflowsCanvasApi);
