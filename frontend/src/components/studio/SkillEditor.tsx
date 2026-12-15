/* A Skill component in Agent Studio: WAW's Skill package editor (SkillPackageEditor.tsx), embedded on the store's
   package drafts of this project (backend/app/studio/editors.py). Opening the Skill opens (or makes) the package
   draft of its Studio draft: the origin is the revision the draft started from, so the package tree, exact bytes,
   origin diff, diagnostics, check, export and safe import are the editor's own. Adopt writes exactly the checked
   snapshot into the Studio draft, which is then frozen like any other component. */
import { useCallback, useEffect, useState } from "react";
import SkillPackageEditor, { SkillPackagesList } from "../SkillPackageEditor";
import { type DefView, type Draft, type Item, requestId, sget, spost, storePath, studioHeaders } from "../agentStudioApi";
import { cap, errText, type Msg, Status } from "./common";

interface PackageView { id: string; name: string; token: string; snapshot: string; files: number; changed: boolean; origin: { kind: string; studioDraft?: string; label?: string }; check: { snapshot: string; ok: boolean } | null }

/** `pinned`: `view` is a revision opened as a placed Agent's pin. While an open draft of the Skill starts from another
    revision, the package shown is that revision's own (no Studio draft is made or changed, Adopt is off). */
export function SkillEditor({ store, project, item, view, onAdopted, pinned = false }: { store: string; project: string; item: Item; view: DefView; onAdopted: (text: string) => Promise<void>; pinned?: boolean }) {
  const path = `${storePath(store)}/projects/${cap(project)}/skill-packages`;
  const apiBase = `/studio${path}`;
  const [draft, setDraft] = useState<Draft | null>(view.draft);
  const [pkg, setPkg] = useState<string | null>(null);
  const [pv, setPv] = useState<PackageView | null>(null);
  const [tick, setTick] = useState(0);
  const [msg, setMsg] = useState<Msg>(null);
  const asRevision = pinned && !!view.revision && !!view.draft && view.draft.baseRevision !== view.revision;
  useEffect(() => {
    let live = true;
    (async () => {
      if (asRevision) {
        const p = await spost<{ id: string }>(`${path}/drafts`, { kind: "revision", revision: view.revision });
        if (live) { setDraft(null); setPkg(p.id); }
        return;
      }
      // the Studio draft the package edits (a frozen Skill gets one from its revision, as any editor would)
      const d = view.draft ?? await spost<Draft>(`${storePath(store)}/drafts`, { project, definition: item.definition, body: view.body ?? {}, baseRevision: view.revision ?? undefined, requestId: requestId("draft") });
      const p = await spost<{ id: string }>(`${path}/drafts`, { kind: "studio", draft: d.draft });
      if (live) { setDraft(d); setPkg(p.id); }
    })().catch((e) => live && setMsg({ text: `The package could not be opened — ${errText(e)}`, error: true }));
    return () => { live = false; };
  }, [store, project, item.definition, view.draft?.draft, view.revision, asRevision]);
  useEffect(() => { if (view.draft && !asRevision) setDraft(view.draft); }, [view.draft, asRevision]);
  useEffect(() => {
    if (!pkg) { setPv(null); return; }
    let live = true;
    sget<PackageView>(`${path}/drafts/${cap(pkg)}`).then((r) => { if (live) setPv(r); }).catch(() => live && setPv(null));
    return () => { live = false; };
  }, [path, pkg, tick]);
  const changed = useCallback(() => setTick((t) => t + 1), []);
  const mine = pv?.origin.studioDraft === draft?.draft;
  const checked = !!pv?.check && pv.check.snapshot === pv.snapshot;
  const adopt = async () => {
    if (!pv || !draft) return;
    setMsg(null);
    try {
      const cur = await sget<DefView>(`${storePath(store)}/definitions/${cap(item.definition)}`);
      const d = cur.draft ?? draft;
      const r = await spost<{ draft: Draft; files: number; identity: string }>(`${path}/drafts/${cap(pv.id)}/adopt`, { snapshot: pv.snapshot, draft: d.draft, generation: d.generation });
      setDraft(r.draft);
      await onAdopted(`package snapshot adopted: ${r.files} files, identity ${r.identity.slice(0, 12)} (draft generation ${r.draft.generation})`);
    } catch (e) { setMsg({ text: errText(e), error: true }); }
  };
  return (
    <div className="as-form as-skill" data-testid="as-skill" data-package={pkg ?? ""} data-origin={asRevision ? "revision" : "draft"}>
      <div className="as-row small" data-testid="as-skill-adopt-bar" data-checked={checked ? "true" : "false"} data-ok={checked && pv?.check?.ok ? "true" : "false"}>
        <span>Studio draft {draft ? `generation ${draft.generation}` : "—"} · package {pv ? `${pv.name}, ${pv.files} files, snapshot ${pv.snapshot.slice(0, 12)}` : "…"}{pv && !mine ? " (another package draft)" : ""}</span>
        <button type="button" className="btn small primary" disabled={!checked || !pv?.check?.ok || !draft} onClick={() => void adopt()} data-testid="as-skill-adopt"
          title={!checked ? "Check the saved package first: only a checked snapshot is adopted" : !pv?.check?.ok ? "The check failed" : "Write exactly this snapshot into the Studio draft"}>Adopt checked snapshot</button>
        <Status msg={msg} test="as-skill-msg" />
      </div>
      {pkg && <SkillPackageEditor key={pkg} target={pkg} apiBase={apiBase} headers={studioHeaders} onOpen={setPkg} onReturn={() => undefined} onChanged={changed} onClosed={() => setPkg(null)} />}
      <details className="small" data-testid="as-skill-packages"><summary>Package drafts of this project (new, import, fork)</summary>
        <SkillPackagesList apiBase={apiBase} headers={studioHeaders} active={pkg} onOpen={setPkg} onDeleted={(id) => { if (id === pkg) setPkg(null); }} version={tick} />
      </details>
    </div>
  );
}
