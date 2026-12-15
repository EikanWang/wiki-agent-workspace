/* The Agent Studio composition API (backend/app/studio/compose_routes.py): convert an Agent leaf of a draft into a
   child workflow, extract a part of a graph, preview / commit / roll back the binding of one dependency site of a
   revision, the site's history, the library with compatibility for a site, a body's effective authority, and project
   export and import. Every write carries a request id: a retry with the same id is answered once. */
import { type Diag, type Item, type RevRef, requestId, sget, spost, storePath } from "../agentStudioApi";

const cap = encodeURIComponent;

export interface ChildRef { definition: string; name: string; revision: string; number: number; draft: string }
export interface ConvertResult {
  child: ChildRef; draft: string; generation: number; site: string; node: Record<string, unknown>; firstNode: string; outcomes: Record<string, string>;
  ports: Record<string, string>; presence: Record<string, "bound" | "literal" | "absent">;
  before: Record<string, unknown>; replayed?: boolean;
}
export interface ExtractResult {
  nodes: string[]; callNode: string; boundary: { entry: string[]; exit: string[]; inputs: string[]; outputs: string[] };
  /** null when the selection has no callable interface (no installed End returns its outputs). */
  interface: { inputs: Record<string, string>; outputs: Record<string, string>; returns: string[] } | null;
  diagnostics: Diag[]; before: Authority[]; after?: Authority[]; child?: ChildRef | Record<string, unknown>; generation?: number;
}
export interface Authority { agent: string; allow: string[] | null; tools: string[]; sites: string[] }
export interface Binding { definition: string; name: string; revision: string; number: number }
export interface BindingPreview {
  site: string; head: { revision: string; number: number }; from: Binding | null; to: Binding; token: string; runnable: boolean;
  diagnostics: Diag[]; node?: { from: unknown; to: unknown }; kept?: { in: string[]; out: string[]; next: string[] };
  choices?: Record<string, string[]>; otherSites?: { site: string; revision: number }[];
  versions?: unknown; dependencies?: { from: string[]; to: string[] }; authority?: { from: Authority[]; to: Authority[] };
}
export interface CommitResult {
  site: string; from: Binding | null; to: Binding | null; by: string; previous: { revision: string; number: number };
  activated: boolean; revision?: string; number?: number; created?: boolean; draft?: string; diagnostics: Diag[];
  restored?: { from: number }; replayed?: boolean;
}
export interface HistoryRow { revision: string; number: number; binding: Binding | null }
export interface LibraryRev extends RevRef { compatible?: boolean; problems?: string[] }
export interface LibraryItem extends Omit<Item, "revisions"> { revisions: LibraryRev[] }

export function compositionApi(store: string) {
  const base = storePath(store);
  return {
    convert: (draft: string, generation: number, site: string, unsaved?: { body: Record<string, unknown>; layout: unknown }, name?: string) =>
      spost<ConvertResult>(`${base}/drafts/${cap(draft)}/convert`, { generation, site, name, ...(unsaved ?? {}), requestId: requestId("convert") }),
    extractPreview: (draft: string, nodes: string[]) => spost<ExtractResult>(`${base}/drafts/${cap(draft)}/extract`, { nodes, preview: true }),
    extract: (draft: string, generation: number, nodes: string[], name?: string) =>
      spost<ExtractResult>(`${base}/drafts/${cap(draft)}/extract`, { generation, nodes, name, requestId: requestId("extract") }),
    preview: (revision: string, site: string, target: string, repair?: Record<string, unknown>) =>
      spost<BindingPreview>(`${base}/revisions/${cap(revision)}/binding/preview`, { site, target, repair }),
    /** `key` is reused when the reply of an earlier attempt was lost: the retry returns that attempt's receipt. */
    commit: (p: BindingPreview, key: string, opts: { repair?: Record<string, unknown>; asDraft?: boolean } = {}) =>
      spost<CommitResult>(`${base}/revisions/${cap(p.head.revision)}/binding`, { site: p.site, target: p.to.revision, token: p.token, ...opts, requestId: key }),
    rollback: (revision: string, site: string) =>
      spost<CommitResult>(`${base}/revisions/${cap(revision)}/binding/rollback`, { site, requestId: requestId("rollback") }),
    history: (revision: string, site: string) =>
      sget<{ history: HistoryRow[] }>(`${base}/revisions/${cap(revision)}/binding/history?site=${cap(site)}`).then((r) => r.history),
    library: (project: string, q: { q?: string; kind?: string; revision?: string; site?: string }) => {
      const qs = Object.entries(q).filter(([, v]) => v).map(([k, v]) => `${k}=${cap(v!)}`).join("&");
      return sget<{ items: LibraryItem[] }>(`${base}/projects/${cap(project)}/library${qs ? `?${qs}` : ""}`).then((r) => r.items);
    },
    authority: (project: string, body: Record<string, unknown>) =>
      spost<{ authority: Authority[] }>(`${base}/projects/${cap(project)}/authority`, { body }).then((r) => r.authority),
    exportProject: (project: string) => sget<Record<string, unknown>>(`${base}/projects/${cap(project)}/export`),
    importProject: (document: unknown, name: string) =>
      spost<{ project: string; definitions: Record<string, string>; revisions: Record<string, string> }>(`${base}/imports`, { document, name, requestId: requestId("import") }),
  };
}
export type CompositionApi = ReturnType<typeof compositionApi>;
export const newKey = () => requestId("adopt");
