/* The catalog of an Agent Studio project (backend/app/studio/catalogview.py): WAW's component library (Library.tsx)
   on the project's library routes, and the exact pins of one run — each resolved as frozen (the same revision and
   digest, archived or not), or an explicit missing pin when its bytes are gone, with nothing substituted. */
import { useEffect, useState } from "react";
import LibraryView, { type Caller, type LibraryFeatures } from "../Library";
import { sget, storePath, studioHeaders } from "../agentStudioApi";
import { cap, Diags, errText, short, TechDetails } from "./common";
import type { Diag } from "../agentStudioApi";

/** Studio has no simulated viewer (the principal is the token's), no package drafts here (the Skill editor holds
    them), no forks and no per-workflow visibility of the host library. */
const FEATURES: LibraryFeatures = { viewer: false, drafts: false, fork: false, visibility: false };

export function StudioLibrary({ store, project, onOpen, onChanged }: { store: string; project: string; onOpen: (definition: string, kind: string) => void; onChanged: () => void }) {
  return (
    <div data-testid="as-library">
      <LibraryView apiBase={`/studio${storePath(store)}/projects/${cap(project)}/components`} headers={studioHeaders} features={FEATURES}
        onOpenWorkflow={(id) => onOpen(id, "workflow")} onChanged={onChanged}
        onOpenCaller={(c: Caller) => onOpen(String(c.definition), String(c.kind))} />
    </div>
  );
}

interface Pin { kind: string; revision: string; definition: string; name: string; number: number; digest: string; archived: boolean; available: boolean; resolution: string; diagnostics?: Diag[] }
interface Pins { run: string; release: string; pins: Pin[]; sourceAccess: string; diagnostics: Diag[] }

export function RunPins({ store, run, version }: { store: string; run: string; version?: unknown }) {
  const [p, setP] = useState<Pins | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    sget<Pins>(`${storePath(store)}/runs/${cap(run)}/pins`).then((x) => { if (live) { setP(x); setErr(null); } }).catch((e) => live && setErr(errText(e)));
    return () => { live = false; };
  }, [store, run, version]);
  if (err) return <div className="small error-text" data-testid="as-run-pins-error">{err}</div>;
  if (!p) return null;
  return (
    <details className="small" data-testid="as-run-pins" data-access={p.sourceAccess}>
      <summary>pins ({p.pins.length}) · {p.sourceAccess === "available" ? "every pinned revision resolves exactly" : "a pinned revision is unavailable: nothing is substituted"}</summary>
      <table className="as-table"><tbody>
        {p.pins.map((x) => (
          <tr key={x.revision} data-testid="as-run-pin" data-kind={x.kind} data-revision={x.revision} data-resolution={x.resolution} data-archived={x.archived ? "true" : "false"}>
            <td>{x.kind}</td><td>{x.name} · r{x.number}</td><td><TechDetails rows={[["Revision id", x.revision], ["Digest", x.digest], ["Short digest", short(x.digest.replace(/^sha256:/, ""))]]} /></td>
            <td>{x.resolution === "exact" ? "exact" : "missing pin"}{x.archived ? " · archived" : ""}</td>
          </tr>
        ))}
      </tbody></table>
      <Diags list={p.diagnostics} test="as-run-pins-diags" />
    </details>
  );
}
