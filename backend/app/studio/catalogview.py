"""Agent Studio catalog views: the project's components as the shared component library reads them (Library.tsx with
`apiBase` on a project), the exact pins of a run and whether their bytes are still on this store. Routes under
/api/v1/studio (included by `routes.py`): the library's under `/stores/{name}/projects/{project}/components` (the
library's own paths below it; `.../projects/{project}/library` is the composition search), the pins under
`/stores/{name}/runs/{rid}/pins`.

    library      every definition the actor may see ({kinds, items}, the library's item shape): kind, name, status
                 (draft, revision, unused, archived), its revisions and, for a Skill, how many visible callers pin one.
    skill        the revisions of one Skill: package root, files, digest, archived, available (every file's bytes are
                 in the store), status, the head and historical callers (Agent revisions that pin it, at their site)
                 and the diagnostics of a revision whose bytes are gone. A caller hidden from the actor is absent:
                 no name, no count.
    archive      archive or restore the definition of a revision: it is no longer offered for new use; every pin to
                 it (and every run that pinned it) keeps resolving to the same revision.
    run pins     the exact revisions a run's release pinned (from its immutable closure), each resolved as frozen: the
                 same revision and digest, archived or not. A pin whose bytes are unavailable is reported as
                 `missing_pin` with its revision and digest; nothing is substituted (not another revision, not the
                 head), and a new launch that reaches it is refused with the same diagnostic.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request

from ..deps import AppContext, require_auth, require_auth_mutating
from ..skill_packages import identity as tree_identity
from . import access, release, service
from .service import diag, loads, missing, rejected

KINDS = ["workflow", "agent", "skill", "model", "type", "tool", "policy", "role", "source", "agentsmd"]
CLOSURE_KINDS = ("workflows", "agents", "skills", "models", "tools", "policies", "sources")


# ====================================================================== availability
def skill_available(db, body: Any) -> bool:
    """Whether every file of a Skill package tree is in the store's blobs (its bytes can be materialised)."""
    entries = (body or {}).get("entries") if isinstance(body, dict) else None
    if not isinstance(entries, dict):
        return False
    return all(db.execute("SELECT 1 FROM blob WHERE digest=?", (e.get("sha256"),)).fetchone() for e in entries.values())


def _missing_diag(path: str, row: Any, dg: str) -> dict[str, Any]:
    return dict(diag(path, "missing_pin", f"{row['name']} r{row['number']} ({dg[:19]}…) is pinned, but its bytes are "
                     "no longer in this store: nothing is substituted",
                     "restore the bytes (import the project or the revision again)"),
                revision=row["rev_id"], digest=dg)


def unavailable(db, rev_id: str) -> list[dict[str, Any]]:
    """The `missing_pin` diagnostics of the Skill revisions a revision reaches whose bytes are gone."""
    row = release._rev(db, rev_id)
    cl = release.collect(db, row["kind"], loads(row["body"]), release._pins(db, rev_id), rev_id)
    out = []
    for rid, s in sorted(cl.skills.items()):
        if not skill_available(db, s["body"]):
            out.append(_missing_diag(f"skills.{rid}", release._rev(db, rid), tree_identity(s["body"])["digest"]))
    return out


def check_launch(db, rev_id: str) -> None:
    """Refuse a new run that would reach a pinned Skill whose bytes are gone (no fallback to another revision)."""
    probs = unavailable(db, rev_id)
    if probs:
        raise rejected(probs[0]["message"], "missing_pin", probs, location=probs[0]["path"])


# ====================================================================== the library's view of a project
def _callers(db, actor: str, project: str, rev_id: str) -> list[dict[str, Any]]:
    """The visible revisions that pin `rev_id` directly, as the library lists callers."""
    gone = access.hidden(db, actor, project)
    out = []
    for r in db.execute("SELECT d.site, r.rev_id, r.def_id, r.number, df.name, df.kind, "
                        "(SELECT max(number) FROM revision WHERE def_id=r.def_id) AS head FROM dependency d "
                        "JOIN revision r ON r.rev_id=d.rev_id JOIN definition df ON df.def_id=r.def_id "
                        "WHERE d.dep_rev=? AND r.project_id=? ORDER BY r.created_seq", (rev_id, project)):
        if r["def_id"] in gone:
            continue  # a caller the actor may not see leaves no trace: no name, no count
        out.append({"workflow": r["name"], "revision": r["number"], "head": r["number"] == r["head"],
                    "nodePath": [r["site"]], "registry": "studio@1", "handler": f"{r['kind']}.{r['rev_id']}",
                    "role": r["kind"], "skill": rev_id, "digest": None, "definition": r["def_id"],
                    "kind": r["kind"], "rev": r["rev_id"]})
    return out


def library(db, actor: str, project: str, q: str | None = None, kind: str | None = None, status: str | None = None,
            archived: bool = False) -> dict[str, Any]:
    items = []
    for it in service.catalog(db, actor, project, kind or None, q or None, include_archived=archived):
        callers = [c for r in it["revisions"] for c in _callers(db, actor, project, r["revision"])]
        st = ("archived" if it["archived"] else "draft" if not it["revisions"]
              else "revision" if callers or it["kind"] == "workflow" else "unused")
        if status and st != status:
            continue
        items.append({"kind": it["kind"], "id": it["definition"], "title": it["name"], "status": st, "types": [],
                      "revisions": [r["number"] for r in it["revisions"]], "callers": len(callers)})
    present = {i["kind"] for i in items}
    return {"kinds": [k for k in KINDS if k in present or k == kind], "items": items}


def skill(db, actor: str, project: str, def_id: str) -> dict[str, Any]:
    d = service.definition(db, def_id)
    service.require_cap(db, actor, project, "read")
    if d["project_id"] != project or d["kind"] != "skill" or def_id in access.hidden(db, actor, project):
        raise missing("Skill not found")
    rows = db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number", (def_id,)).fetchall()
    out = []
    for r in rows:
        body = loads(r["body"])
        ident = tree_identity(body)
        ok = skill_available(db, body)
        callers = _callers(db, actor, project, r["rev_id"])
        row = {"rev_id": r["rev_id"], "name": d["name"], "number": r["number"]}
        out.append({"ref": r["rev_id"], "revision": r["number"], "digest": ident["digest"], "package": body.get("root"),
                    "files": [{"path": e["path"], "bytes": e["bytes"], "executable": e["executable"]}
                              for e in ident["entries"]],
                    "permits": [], "native": False, "source": "published", "publishedAt": None, "origin": None,
                    "archived": bool(d["archived"]), "available": ok,
                    "status": "archived" if d["archived"] else "revision" if r is rows[-1] else "historical",
                    "callers": [c for c in callers if c["head"]], "historical": [c for c in callers if not c["head"]],
                    "diagnostics": [] if ok else [dict(_missing_diag(f"revisions.{r['number']}", row, ident["digest"]),
                                                       severity="error")]})
    return {"skill": def_id, "name": d["name"], "revisions": out}


def archive(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    row = service.revision_row(db, actor, body.get("ref"))
    if row["project_id"] != project:
        raise missing("revision not found")
    return service.archive(db, actor, row["def_id"], bool(body.get("archived", True)))


# ====================================================================== the pins of a run
def run_pins(db, actor: str, rid: str) -> dict[str, Any]:
    """Every revision the run's release pinned, resolved exactly (see the module docstring)."""
    meta = db.execute("SELECT * FROM run_meta WHERE run_id=?", (rid,)).fetchone()
    if meta is None:
        raise missing("run not found")
    project = meta["project_id"]
    service.require_cap(db, actor, project, "read")
    gone = access.hidden(db, actor, project)
    root = release._rev(db, meta["root_rev"])
    if root["def_id"] in gone:
        raise missing("run not found")
    cl = json.loads(db.execute("SELECT closure FROM release_build WHERE release=?", (meta["release"],)).fetchone()[0])
    pins: list[tuple[str, str, str]] = [(k[:-1] if k != "policies" else "policy", r, dg)
                                        for k in CLOSURE_KINDS for r, dg in sorted((cl.get(k) or {}).items())]
    pins += [("type", r, dg) for _, (r, dg) in sorted((cl.get("types") or {}).items())]
    out, problems = [], []
    for kind, r, dg in pins:
        row = db.execute("SELECT r.*, d.name, d.archived, d.kind FROM revision r JOIN definition d USING(def_id) "
                         "WHERE r.rev_id=?", (r,)).fetchone()
        if row is None or row["def_id"] in gone:
            continue  # a pin of a hidden definition leaves no trace
        body = loads(row["body"])
        ok = skill_available(db, body) if kind == "skill" else True
        current = tree_identity(body)["digest"] if kind == "skill" else None
        p = {"kind": kind, "revision": r, "definition": row["def_id"], "name": row["name"], "number": row["number"],
             "digest": dg, "archived": bool(row["archived"]), "available": ok,
             "resolution": "exact" if ok and (current is None or current == dg) else "missing_pin"}
        if not ok:
            d = _missing_diag(f"pins.{r}", row, dg)
            p["diagnostics"] = [d]
            problems.append(d)
        out.append(p)
    return {"run": rid, "release": meta["release"], "revision": meta["root_rev"], "pins": out,
            "sourceAccess": "available" if not problems else "unavailable", "diagnostics": problems}


# ====================================================================== routes
router = APIRouter()
P = "/stores/{name}/projects/{project}"


def _ctx(ctx: AppContext, name: str, request: Request):
    from .routes import _actor, _host
    h = _host(ctx, name)
    return h, _actor(request, h)


@router.get(P + "/components/library")
def get_library(name: str, project: str, request: Request, q: str | None = Query(None), kind: str | None = Query(None),
                status: str | None = Query(None), archived: bool = Query(False), ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(library, actor, project, q, kind, status, archived)


@router.get(P + "/components/library/skills/{definition}")
def get_skill(name: str, project: str, definition: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(skill, actor, project, definition)


@router.post(P + "/components/library/skills/archive")
def archive_skill(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                  ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    return h.session.write(archive, actor, project, body)


@router.get("/stores/{name}/runs/{rid}/pins")
def get_run_pins(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(run_pins, actor, rid)
