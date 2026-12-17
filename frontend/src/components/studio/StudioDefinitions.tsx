/* The project's definitions in the Library's component list (AgentStudio.tsx `Components`): grouped by kind or by
   category, narrowed to one category (or the uncategorized ones), and filed under a category, moved to another or
   cleared in place (PUT …/definitions/{id}/category). A category is organisation only: it changes no draft or revision. */
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { type Item, KINDS, type Kind, sput, storePath } from "../agentStudioApi";
import { usePersistentState } from "../../persist";
import { cap, errText, type Msg } from "./common";

export const KIND_LABEL: Record<Kind, string> = { workflow: "Workflows", agent: "Agents", skill: "Skills", model: "Models", type: "Types", tool: "Tools", policy: "Policies", role: "Roles", source: "Sources", agentsmd: "AGENTS.md files" };
const KIND_NAME: Record<Kind, string> = { workflow: "workflow", agent: "Agent", skill: "Skill", model: "model", type: "type", tool: "tool", policy: "policy", role: "role", source: "source", agentsmd: "AGENTS.md" };
type Group = "kind" | "category";
/** "all", "none" (uncategorized) or `c:<category>` */
type Filter = string;
const catOf = (i: Item) => i.category || null;

// category writes in flight, by store and definition. They live outside any component so that folding the list, or
// any other remount, cannot reopen a definition to a second write that the first one, answered later, would overwrite.
const writing = new Set<string>();
const watchers = new Set<() => void>();
let writingNow: ReadonlySet<string> = new Set();
const writeKey = (store: string, def: string) => `${store}\u0000${def}`;
function markWriting(key: string, on: boolean) {
  if (on) writing.add(key); else writing.delete(key);
  writingNow = new Set(writing);
  watchers.forEach((w) => w());
}
const watchWriting = (w: () => void) => { watchers.add(w); return () => { watchers.delete(w); }; };

// A write answered after its list was unmounted (the project left and opened again: a new StudioProject) reloads
// the catalog of whichever view of that project is mounted now, not the one that sent it.
const written = new Map<string, Set<() => void>>();
const projectKey = (store: string, project: string) => `${store}\u0000${project}`;
function announceWritten(store: string, project: string) { written.get(projectKey(store, project))?.forEach((r) => r()); }
/** reload this project's catalog whenever a category of it is written, whoever sent the write */
export function useCategoryWrites(store: string, project: string, reload: () => void) {
  useEffect(() => {
    const key = projectKey(store, project);
    const set = written.get(key) ?? new Set();
    written.set(key, set);
    set.add(reload);
    return () => { set.delete(reload); if (!set.size) written.delete(key); };
  }, [store, project, reload]);
}

export function DefinitionList({ store, project, items, sel, onSel, onMsg }: {
  store: string; project: string; items: Item[]; sel: string | null; onSel: (id: string, kind: Kind) => void; onMsg: (m: Msg) => void;
}) {
  const [stored, setGroup] = usePersistentState<Group>("studio.definitions.group", "kind");
  const group: Group = stored === "category" ? "category" : "kind";
  const [filter, setFilter] = useState<Filter>("all");
  // the open category form; `n` tells it from a later form, so a save answered after a switch closes only its own
  const [filing, setFiling] = useState<{ id: string; n: number } | null>(null);
  const opened = useRef(0);
  const toggle = (id: string) => setFiling(filing?.id === id ? null : { id, n: ++opened.current });
  const pending = useSyncExternalStore(watchWriting, () => writingNow);
  /** form `n` of `i` is done: it closes only if it is still the open one; a save always reloads the project (as it
   * is mounted now: `useCategoryWrites`) and says so */
  const done = (i: Item, n: number) => (saved?: string | null) => {
    setFiling((f) => f?.n === n ? null : f);
    if (saved === undefined) return;
    announceWritten(store, project);
    onMsg({ text: saved ? `${i.name} filed under ${saved}` : `${i.name} has no category now` });
  };
  /** one write per definition at a time, across remounts of this list (folding it, switching away and back) */
  const save = (i: Item, n: number) => async (category: string | null) => {
    const key = writeKey(store, i.definition);
    if (writing.has(key)) return;
    markWriting(key, true);
    try {
      const r = await sput<{ category: string | null }>(`${storePath(store)}/definitions/${cap(i.definition)}/category`, { category });
      done(i, n)(r.category);
    } catch (e) { onMsg({ text: errText(e), error: true }); }
    finally { markWriting(key, false); }
  };
  const counts = new Map<string, number>();
  for (const i of items) { const c = catOf(i); if (c) counts.set(c, (counts.get(c) ?? 0) + 1); }
  const categories = [...counts.keys()].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
  const unfiled = items.filter((i) => !catOf(i)).length;
  // a category that no longer has a definition (all moved or cleared) shows everything again
  const shown: Filter = filter === "none" ? (unfiled ? "none" : "all") : filter.startsWith("c:") && !counts.has(filter.slice(2)) ? "all" : filter;
  // and forgets it: a category made again later with that name is not filtered by surprise
  useEffect(() => { if (shown !== filter) setFilter(shown); }, [shown, filter]);
  const visible = items.filter((i) => shown === "all" || (shown === "none" ? !catOf(i) : catOf(i) === shown.slice(2)));
  const rank = (k: Kind) => KINDS.indexOf(k);
  const groups: { key: string; label: string; list: Item[]; unfiled?: boolean }[] = group === "kind"
    ? KINDS.map((k) => ({ key: `k:${k}`, label: KIND_LABEL[k], list: visible.filter((i) => i.kind === k) }))
    : [...categories.map((c) => ({ key: `c:${c}`, label: c, list: visible.filter((i) => catOf(i) === c) })),
      { key: "none", label: "Uncategorized", list: visible.filter((i) => !catOf(i)), unfiled: true }]
      .map((g) => ({ ...g, list: [...g.list].sort((a, b) => rank(a.kind) - rank(b.kind)) }));
  return <>
    <div className="as-def-head">
      <strong className="small">Project definitions</strong>
      {items.length > 0 && <div className="as-def-tools">
        <select aria-label="Group definitions" value={group} onChange={(e) => setGroup(e.target.value as Group)} data-testid="as-def-group">
          <option value="kind">By kind</option>
          <option value="category">By category</option>
        </select>
        <select aria-label="Show category" value={shown} onChange={(e) => setFilter(e.target.value)} data-testid="as-def-filter">
          {/* the built-in choices apart from the project's categories, which may use the same words */}
          <optgroup label="Show" data-testid="as-def-filter-builtin">
            <option value="all">All categories</option>
            {categories.length > 0 && unfiled > 0 && <option value="none">Uncategorized ({unfiled})</option>}
          </optgroup>
          {categories.length > 0 && <optgroup label="Categories" data-testid="as-def-filter-categories">
            {categories.map((c) => <option key={c} value={`c:${c}`}>{c} ({counts.get(c)})</option>)}
          </optgroup>}
        </select>
      </div>}
    </div>
    {groups.map((g) => g.list.length > 0 && (
      <div key={g.key} className="as-kind" data-kind={g.key.startsWith("k:") ? g.key.slice(2) : undefined}
        data-category={group === "category" ? (g.unfiled ? "" : g.label) : undefined} data-unfiled={g.unfiled ? "true" : undefined} data-testid="as-def-group-list">
        {g.unfiled ? <div className="small muted as-def-unfiled" title="Definitions without a category">— {g.label} —</div>
          : <div className="small muted">{g.label}</div>}
        <ul className="as-list">
          {g.list.map((i) => <li key={i.definition}>
            <div className="as-item-row">
              <button className={sel === i.definition ? "active" : ""} onClick={() => onSel(i.definition, i.kind)} data-testid="as-item" data-kind={i.kind}
                data-name={i.name} data-category={catOf(i) ?? ""}>
                {i.name} <span className="muted small">{i.revisions.length ? `r${i.revisions[i.revisions.length - 1].number}` : "draft"}</span>
                {group === "kind" ? catOf(i) && <span className="as-cat-tag small" title="Category">{catOf(i)}</span>
                  : <span className="muted small"> · {KIND_NAME[i.kind]}</span>}
              </button>
              <button className="as-cat-edit small" aria-expanded={filing?.id === i.definition} aria-label={`Category of ${i.name}`}
                title={catOf(i) ? `Category: ${catOf(i)}. Change or clear it` : "File under a category"} data-testid="as-item-category"
                onClick={() => toggle(i.definition)}>#</button>
            </div>
            {filing?.id === i.definition && <CategoryForm key={filing.n} item={i} categories={categories}
              busy={pending.has(writeKey(store, i.definition))} onSave={save(i, filing.n)} onDone={done(i, filing.n)} />}
          </li>)}
        </ul>
      </div>
    ))}
    {items.length > 0 && !visible.length && <span className="small muted">No definitions in this category.</span>}
  </>;
}

/** File one definition under a category: a new name, or one of the project's (offered as you type). */
function CategoryForm({ item, categories, busy, onSave, onDone }: {
  item: Item; categories: string[];
  /** a write of this definition is in flight (from this form or an earlier one) */
  busy: boolean;
  onSave: (category: string | null) => void;
  /** closed without a change */
  onDone: () => void;
}) {
  const [text, setText] = useState(item.category ?? "");
  // opened while an earlier write of this definition was pending: it shows the old value, so it closes when that ends
  const stale = useRef(busy);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (stale.current && !busy) onDone(); }, [busy]);
  const list = `as-cat-${item.definition}`;
  const save = (category: string | null) => { if (!busy) onSave(category); };
  const trimmed = text.trim();
  return <form className="as-cat-form" data-testid="as-category-form" aria-label={`Category of ${item.name}`}
    onSubmit={(e) => { e.preventDefault(); if (trimmed && trimmed !== item.category) void save(trimmed); else onDone(); }}
    onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onDone(); } }}>
    <input autoFocus value={text} maxLength={64} list={list} disabled={busy} onChange={(e) => setText(e.target.value)} placeholder="Category"
      aria-label="Category name" data-testid="as-category-input" />
    <datalist id={list}>{categories.map((c) => <option key={c} value={c} />)}</datalist>
    <div className="as-row">
      <button className="btn small primary" disabled={busy || !trimmed} data-testid="as-category-save">{item.category ? "Move" : "File"}</button>
      {item.category && <button type="button" className="btn small" disabled={busy} onClick={() => void save(null)} data-testid="as-category-clear">Clear</button>}
      <button type="button" className="btn small" disabled={busy} onClick={() => onDone()}>Cancel</button>
    </div>
  </form>;
}
