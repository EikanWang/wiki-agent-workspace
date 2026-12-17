/* Task Force resources: what a worker can use besides its role and workflow (a machine, documentation, a knowledge
   base, hardware, anything else). A frozen role revision has defaults; a worker template and each pool slot inherit
   them, remove some and add their own. By default a resource is a reference only (its name, description and
   reference are told to the worker; nothing is fetched). Two explicit bindings do more: a machine resource naming a
   registered machine runs the worker's workflow there, and a documentation or knowledge resource naming a project
   source and one relative file includes that file's text when the attempt starts. */
import { useState } from "react";
import { documentationLabel } from "../../resourceLabels";
import { ID_RULE, choiceLabel, newId, type Choice, type Pool, type Template, type Workspace } from "./forceApi";
import "./ForceResources.css";

export type ResourceKind = "machine" | "docs" | "knowledge" | "hardware" | "other";
export interface Resource {
  id: string; kind: ResourceKind; name: string; description?: string;
  /** a name, link or location told to the worker; never fetched */
  reference?: string;
  /** a registered machine (kind "machine" only): the worker's workflow runs there */
  machine?: string;
  /** a frozen project source revision and one relative file in it (kinds "docs" and "knowledge"; both or neither) */
  source?: string; path?: string;
}
/** What a template or a slot changes in what it inherits: the inherited ids removed, then `add` appended. */
export interface ResourceOverride { add?: Resource[]; remove?: string[] }
/** A frozen role revision → its default resources. */
export type RoleResources = Record<string, Resource[]>;

export const RESOURCE_KINDS: ResourceKind[] = ["machine", "docs", "knowledge", "hardware", "other"];
export const RESOURCE_LIMITS = { name: 120, description: 2000, reference: 512, path: 512, perWorker: 16, files: 4, fileChars: 4000 } as const;
export const kindLabel = (k: ResourceKind): string =>
  k === "machine" ? "Machine" : k === "docs" ? documentationLabel : k === "knowledge" ? "Knowledge base" : k === "hardware" ? "Hardware" : "Other";
const fileKind = (k: ResourceKind) => k === "docs" || k === "knowledge";

export function applyOverride(base: Resource[], o: ResourceOverride | undefined): Resource[] {
  if (!o) return base;
  const gone = new Set(o.remove ?? []);
  return [...base.filter((r) => !gone.has(r.id)), ...(o.add ?? [])];
}
/** The resources a worker has: its role revision's defaults, changed by `template`'s override, then by `pool`'s
    override of `slot` (1-based). `template` is the slot's own template (the pool's, or the slot's override). */
export function effectiveResources(roles: RoleResources, template: Template, pool?: Pool, slot?: number): Resource[] {
  const own = applyOverride(roles[template.role] ?? [], template.resources);
  return pool && slot ? applyOverride(own, pool.slotResources?.[String(slot)]) : own;
}

/** A resource as it is saved: text trimmed, empty optional fields left out. */
export function normalizeResource(r: Resource): Resource {
  const out: Resource = { id: r.id, kind: r.kind, name: r.name.trim() };
  const opt = (k: "description" | "reference" | "machine" | "source" | "path") => { const v = (r[k] ?? "").trim(); if (v) out[k] = v; };
  opt("description"); opt("reference"); opt("machine"); opt("source"); opt("path");
  return out;
}
export function normalizeOverride(o: ResourceOverride | undefined): ResourceOverride | undefined {
  const add = (o?.add ?? []).map(normalizeResource), remove = [...new Set(o?.remove ?? [])];
  return add.length || remove.length ? { ...(add.length ? { add } : {}), ...(remove.length ? { remove } : {}) } : undefined;
}
export function normalizeRoleResources(rr: RoleResources | undefined): RoleResources {
  return Object.fromEntries(Object.entries(rr ?? {}).filter(([, l]) => l.length).map(([k, l]) => [k, l.map(normalizeResource)]));
}

export interface ResIssue { path: string; message: string }
const relative = (p: string) => !p.startsWith("/") && !p.startsWith("~") && !p.includes("\\") && !p.split("/").some((s) => s === "..") && !/^[A-Za-z]:/.test(p);

/** Problems of the resources one place defines (`path`: `roleResources.<rev>`, `templates.<id>.resources`, …). */
export function resourceIssues(list: Resource[], path: string, sources: Choice[] | undefined): ResIssue[] {
  const out: ResIssue[] = [];
  const ids = new Set<string>();
  for (const r of list) {
    const p = `${path}.${r.id}`;
    const add = (field: string, message: string) => out.push({ path: `${p}.${field}`, message });
    if (!ID_RULE.test(r.id)) add("id", "The id may use letters, digits, - and _ (1–64).");
    else if (ids.has(r.id)) add("id", "Another resource here has this id.");
    ids.add(r.id);
    if (!RESOURCE_KINDS.includes(r.kind)) add("kind", "Choose a kind.");
    const name = r.name.trim();
    if (!name) add("name", "Give it a name.");
    else if (name.length > RESOURCE_LIMITS.name) add("name", `At most ${RESOURCE_LIMITS.name} characters.`);
    if ((r.description ?? "").length > RESOURCE_LIMITS.description) add("description", `At most ${RESOURCE_LIMITS.description} characters.`);
    if ((r.reference ?? "").length > RESOURCE_LIMITS.reference) add("reference", `At most ${RESOURCE_LIMITS.reference} characters.`);
    if (r.machine?.trim() && r.kind !== "machine") add("machine", "Only a machine resource names a machine.");
    const source = r.source?.trim() ?? "", file = r.path?.trim() ?? "";
    if ((source || file) && !fileKind(r.kind)) add("source", `Only a ${documentationLabel.toLowerCase()} or knowledge base resource includes a file.`);
    else if (source && !file) add("path", "Name the file in the source to include.");
    else if (file && !source) add("source", "Choose the project source the file is in.");
    else if (source && sources && !sources.some((s) => s.revision === source)) add("source", "This source revision is not in the project any more.");
    if (file.length > RESOURCE_LIMITS.path) add("path", `At most ${RESOURCE_LIMITS.path} characters.`);
    else if (file && !relative(file)) add("path", "A path relative to the source's root (no leading /, ~ or ..).");
  }
  return out;
}
/** Problems of one worker's effective list (`path`: where it is shown). */
export function effectiveIssues(list: Resource[], path: string, workspace: Workspace | undefined): ResIssue[] {
  const out: ResIssue[] = [];
  const add = (message: string) => out.push({ path, message });
  if (list.length > RESOURCE_LIMITS.perWorker) add(`At most ${RESOURCE_LIMITS.perWorker} resources per worker (now ${list.length}).`);
  const seen = new Set<string>(), twice = new Set<string>();
  for (const r of list) { if (seen.has(r.id)) twice.add(r.id); seen.add(r.id); }
  if (twice.size) add(`Two resources have the same id: ${[...twice].join(", ")}. Remove the inherited one or delete the added one.`);
  const files = list.filter((r) => r.source?.trim() && r.path?.trim()).length;
  if (files > RESOURCE_LIMITS.files) add(`At most ${RESOURCE_LIMITS.files} included files per worker (now ${files}).`);
  const machines = list.filter((r) => r.kind === "machine" && r.machine?.trim());
  if (machines.length > 1) add(`At most one machine per worker (now ${machines.map((r) => r.machine).join(", ")}).`);
  if (machines.length && workspace && workspace !== "scratch") add("A worker that runs on a machine needs the Scratch workspace.");
  return out;
}

/** Every resource id the draft uses anywhere (new ids avoid them all, so nothing inherited ever collides). */
export function takenResourceIds(roles: RoleResources, templates: Template[], pools: Pool[]): string[] {
  return [
    ...Object.values(roles).flat(), ...templates.flatMap((t) => t.resources?.add ?? []),
    ...pools.flatMap((p) => Object.values(p.slotResources ?? {}).flatMap((o) => o.add ?? [])),
  ].map((r) => r.id).concat(templates.flatMap(t => t.resources?.remove ?? []),
    pools.flatMap(p => Object.values(p.slotResources ?? {}).flatMap(o => o.remove ?? [])));
}

function Err({ list, path }: { list: ResIssue[]; path: string }) {
  const mine = list.filter((i) => i.path === path);
  if (!mine.length) return null;
  return <span className="small error-text tf-err" role="alert" data-testid="tf-error" data-path={path}>{mine.map((i) => i.message).join(" ")}</span>;
}

const WARNING = `A resource is a reference by default: the worker is told its name, description and reference, and nothing is fetched or opened. Two bindings do more. A file from a project source is read when the attempt starts; its text (up to ${RESOURCE_LIMITS.fileChars} characters) is sent to the model and kept in the run's inputs. A machine runs the worker's workflow on that machine instead of the workflow's machine assignment (Scratch workspace only). Never put passwords, tokens or other secrets here.`;

export interface ResourceEditorProps {
  scope: "role" | "template" | "slot"; slot?: number;
  title: React.ReactNode; note?: React.ReactNode;
  /** the resources this place defines (a role's defaults, or an override's additions) */
  own: Resource[]; setOwn: (l: Resource[]) => void;
  /** what it inherits (template and slot scopes) and the inherited ids it removes */
  inherited?: Resource[]; removed?: string[]; setRemoved?: (l: string[]) => void;
  effective: Resource[];
  issues: ResIssue[]; path: string; effectivePath: string;
  machines: string[]; sources: Choice[] | undefined;
  taken: () => Iterable<string>;
  disabled?: boolean;
}
export function ResourceEditor({ scope, slot, title, note, own, setOwn, inherited, removed = [], setRemoved, effective, issues, path, effectivePath, machines, sources, taken, disabled }: ResourceEditorProps) {
  const [open, setOpen] = useState<string | null>(null);
  const upd = (id: string, patch: Partial<Resource>) => setOwn(own.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  const setKind = (r: Resource, kind: ResourceKind) => {
    const { machine: _m, source: _s, path: _p, ...rest } = r;
    setOwn(own.map((x) => (x.id === r.id ? { ...rest, kind, ...(kind === "machine" && r.machine ? { machine: r.machine } : {}), ...(fileKind(kind) && r.source ? { source: r.source, path: r.path ?? "" } : {}) } : x)));
  };
  const add = () => {
    const id = newId("res", "", taken());
    setOwn([...own, { id, kind: "other", name: "New resource" }]); setOpen(id);
  };
  const gone = new Set(removed);
  const stale = removed.filter((id) => !(inherited ?? []).some((r) => r.id === id));
  const full = effective.length >= RESOURCE_LIMITS.perWorker;
  return (
    <section className="tf-res" data-testid="tf-res" data-scope={scope} {...(slot ? { "data-slot": String(slot) } : {})} aria-label={typeof title === "string" ? title : undefined}>
      <div className="tf-row"><strong className="grow small">{title}</strong>
        <button type="button" className="btn small" onClick={add} disabled={disabled || full} title={full ? `At most ${RESOURCE_LIMITS.perWorker} per worker` : undefined} data-testid="tf-res-add">+ Resource</button>
      </div>
      {note}
      {(own.length > 0 || !!inherited?.length) && <p className="small warn tf-res-warning" data-testid="tf-res-warning">{WARNING}</p>}
      {inherited && inherited.length > 0 && (
        <ul className="tf-res-list" aria-label="Inherited resources">
          {inherited.map((r) => {
            const off = gone.has(r.id);
            return (
              <li key={r.id} className={`tf-res-row inherited${off ? " removed" : ""}`} data-testid="tf-res-row" data-id={r.id} data-inherited="1" data-removed={off ? "1" : "0"}>
                <span className="tf-res-kind">{kindLabel(r.kind)}</span>
                <span className="tf-res-name">{r.name}</span>
                <Binding r={r} sources={sources} />
                <span className="small muted">inherited</span>
                <span className="spacer" />
                {off
                  ? <button type="button" className="btn small" disabled={disabled} onClick={() => setRemoved?.(removed.filter((x) => x !== r.id))} data-testid="tf-res-restore">Restore</button>
                  : <button type="button" className="btn small" disabled={disabled} onClick={() => setRemoved?.([...removed, r.id])} data-testid="tf-res-remove">Remove here</button>}
              </li>
            );
          })}
        </ul>
      )}
      {stale.length > 0 && (
        <div className="small muted" data-testid="tf-res-stale-remove">Removes resources it no longer inherits: {stale.join(", ")} (they would be removed again if inherited later).
          <button type="button" className="btn small" disabled={disabled} onClick={() => setRemoved?.(removed.filter((x) => !stale.includes(x)))} data-testid="tf-res-stale-forget">Forget</button>
        </div>
      )}
      {own.length > 0 && (
        <ul className="tf-res-list" aria-label="Resources defined here">
          {own.map((r) => {
            const p = `${path}.${r.id}`;
            const bad = issues.some((i) => i.path.startsWith(`${p}.`));
            const expanded = open === r.id || bad;
            const unknown = r.kind === "machine" && !!r.machine && !machines.includes(r.machine);
            return (
              <li key={r.id} className={`tf-res-row own${bad ? " bad" : ""}`} data-testid="tf-res-row" data-id={r.id} data-inherited="0" data-removed="0">
                <div className="tf-row">
                  <label className="tf-field"><span>Kind</span>
                    <select value={r.kind} disabled={disabled} onChange={(e) => setKind(r, e.target.value as ResourceKind)} data-testid="tf-res-kind">
                      {RESOURCE_KINDS.map((k) => <option key={k} value={k}>{kindLabel(k)}</option>)}
                    </select>
                  </label>
                  <label className="tf-field grow"><span>Name</span>
                    <input value={r.name} maxLength={RESOURCE_LIMITS.name} disabled={disabled} onChange={(e) => upd(r.id, { name: e.target.value })} data-testid="tf-res-name" />
                    <Err list={issues} path={`${p}.name`} />
                  </label>
                  <button type="button" className="btn small" onClick={() => setOpen(expanded && open === r.id ? null : r.id)} aria-expanded={expanded} data-testid="tf-res-details">Details</button>
                  <button type="button" className="btn small danger" disabled={disabled} onClick={() => setOwn(own.filter((x) => x.id !== r.id))} aria-label={`Delete resource ${r.name}`} data-testid="tf-res-delete">✕</button>
                </div>
                <Err list={issues} path={`${p}.id`} /><Err list={issues} path={`${p}.kind`} />
                {!expanded && <Binding r={r} sources={sources} />}
                {expanded && (
                  <div className="tf-res-detail">
                    <span className="small muted mono">id {r.id}</span>
                    <label className="tf-field"><span>Description <span className="muted small">({(r.description ?? "").length}/{RESOURCE_LIMITS.description})</span></span>
                      <textarea rows={2} value={r.description ?? ""} disabled={disabled} onChange={(e) => upd(r.id, { description: e.target.value })} data-testid="tf-res-description" placeholder="What it is and when to use it." />
                      <Err list={issues} path={`${p}.description`} />
                    </label>
                    <label className="tf-field"><span>Reference (told to the worker, never fetched)</span>
                      <input value={r.reference ?? ""} maxLength={RESOURCE_LIMITS.reference} disabled={disabled} onChange={(e) => upd(r.id, { reference: e.target.value })} data-testid="tf-res-reference" placeholder="A name, link or location" />
                      <Err list={issues} path={`${p}.reference`} />
                    </label>
                    {r.kind === "machine" && (
                      <label className="tf-field"><span>Run the worker on</span>
                        <select value={r.machine ?? ""} disabled={disabled} onChange={(e) => upd(r.id, { machine: e.target.value || undefined })} data-testid="tf-res-machine">
                          <option value="">nothing: a reference only</option>
                          {unknown && <option value={r.machine}>{r.machine} (not registered)</option>}
                          {machines.map((m) => <option key={m} value={m}>{m}</option>)}
                        </select>
                        {!machines.length && <span className="small muted">No machines yet (add one in Machines).</span>}
                        {unknown && <span className="small warn" data-testid="tf-res-machine-unknown">This machine is not registered here; an attempt fails until it is.</span>}
                        {r.machine && <span className="small muted">Runs in a scratch folder. The workflow's environment script, work directory and timeout apply only if it is assigned to this same machine.</span>}
                        <Err list={issues} path={`${p}.machine`} />
                      </label>
                    )}
                    {fileKind(r.kind) && (
                      <div className="tf-row">
                        <label className="tf-field"><span>Include a file from</span>
                          <select value={r.source ?? ""} disabled={disabled} onChange={(e) => upd(r.id, e.target.value ? { source: e.target.value, path: r.path ?? "" } : { source: undefined, path: undefined })} data-testid="tf-res-source">
                            <option value="">no file: a reference only</option>
                            {r.source && !(sources ?? []).some((s) => s.revision === r.source) && <option value={r.source}>a source not in this project</option>}
                            {(sources ?? []).map((s) => <option key={s.revision} value={s.revision}>{choiceLabel(s)}</option>)}
                          </select>
                          {!sources?.length && <span className="small muted">This project has no frozen sources.</span>}
                          <Err list={issues} path={`${p}.source`} />
                        </label>
                        {r.source !== undefined && (
                          <label className="tf-field grow"><span>File (relative to the source)</span>
                            <input value={r.path ?? ""} maxLength={RESOURCE_LIMITS.path} disabled={disabled} onChange={(e) => upd(r.id, { path: e.target.value })} placeholder="guide/setup.md" data-testid="tf-res-path" />
                            <span className="small muted">Its text (first {RESOURCE_LIMITS.fileChars} characters) is sent to the model with each attempt and kept in the run's inputs.</span>
                            <Err list={issues} path={`${p}.path`} />
                          </label>
                        )}
                      </div>
                    )}
                    {r.kind === "machine" ? null : !fileKind(r.kind) && <Err list={issues} path={`${p}.source`} />}
                    {r.kind !== "machine" && <Err list={issues} path={`${p}.machine`} />}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <div className="small tf-res-effective" data-testid="tf-res-effective" data-count={effective.length}>
        <span className="muted">{scope === "role" ? "Role defaults" : "This worker gets"} {effective.length}/{RESOURCE_LIMITS.perWorker}:</span>{" "}
        {effective.length ? effective.map((r, i) => <span key={`${r.id}-${i}`} className="tf-res-chip" data-testid="tf-res-effective-item" data-id={r.id} title={r.description}>{r.name || r.id}</span>) : <span className="muted">none</span>}
      </div>
      <Err list={issues} path={effectivePath} />
    </section>
  );
}

function Binding({ r, sources }: { r: Resource; sources: Choice[] | undefined }) {
  const parts: string[] = [];
  if (r.kind === "machine" && r.machine) parts.push(`runs on ${r.machine}`);
  if (r.source && r.path) {
    const s = sources?.find((x) => x.revision === r.source);
    parts.push(`includes ${s ? choiceLabel(s) : "a source"}: ${r.path}`);
  }
  if (!parts.length) parts.push(r.reference ? `reference: ${r.reference}` : "reference only");
  return <span className="small muted tf-res-binding">{parts.join(" · ")}</span>;
}
