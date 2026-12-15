"""Same-store transfer of a workflow revision: export its native schema-4 graph with the exact revisions it pins,
preview the staged import into a project (nothing is written), then import it as a draft of a new or an existing
definition, or refuse the whole import.

An import is checked as a unit before anything is written: the bundle must be intact (its digest), every pinned
revision must exist in this store with the exported bytes, belong to the target project and be readable by the
importing principal, the graph must validate (a call cycle back into the target definition is refused with its path)
and the name must be free. One problem refuses the import with every diagnostic; no definition or draft is created.
"""

from __future__ import annotations

from typing import Any

from . import release, service
from .release import digest_of
from .service import bad, rejected

FORMAT = "studio.workflow-export@1"
SIGNED = ("format", "name", "body", "layout", "dependencies")


def export_workflow(db, actor: str, rev_id: str) -> dict[str, Any]:
    """The bundle of one workflow revision (read capability on its project)."""
    r = service.revision_row(db, actor, rev_id)
    if r["kind"] != "workflow":
        raise bad("only a workflow revision is exported", location="revision")
    deps = []
    for site, dep in release._pins(db, rev_id):
        d = release._rev(db, dep)
        deps.append({"site": site, "revision": dep, "kind": d["kind"], "name": d["name"], "number": d["number"],
                     "digest": d["digest"]})
    out = {"format": FORMAT, "name": r["name"], "body": service.loads(r["body"]),
           "layout": service.loads(r["layout"]), "dependencies": deps,
           "source": {"revision": rev_id, "number": r["number"], "digest": r["digest"]}}
    out["digest"] = digest_of({k: out[k] for k in SIGNED})
    return out


def preview_import(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """The staged import of `body.bundle` into `body.project` (as a new definition named `body.name` or the
    bundle's name, or as a draft of `body.into`): every diagnostic and the plan. Writes nothing."""
    project = body.get("project")
    service.require_cap(db, actor, project, "edit")
    b = body.get("bundle")
    if not isinstance(b, dict) or b.get("format") != FORMAT or not isinstance(b.get("body"), dict):
        raise bad(f"bundle is a {FORMAT} export", location="bundle")
    out: list[dict[str, Any]] = []
    deps = b.get("dependencies") if isinstance(b.get("dependencies"), list) else []
    if b.get("digest") != digest_of({k: b.get(k) for k in SIGNED}):
        out.append(service.diag("bundle.digest", "bundle_changed", "the bundle does not match its digest",
                                "export the revision again"))
    for i, d in enumerate(deps):
        where, label = f"bundle.dependencies[{i}]", f"{d.get('name')} r{d.get('number')} ({d.get('site')})"
        row = release._rev(db, d.get("revision")) if isinstance(d.get("revision"), str) else None
        if row is None:
            out.append(service.diag(where, "missing_pin", f"{label} is not a revision of this store"))
        elif "read" not in service.caps(db, actor, row["project_id"]):
            out.append(service.diag(where, "unauthorized_dependency", f"{label} is not readable by {actor}"))
        elif row["project_id"] != project:
            out.append(service.diag(where, "foreign_dependency", f"{label} belongs to another project",
                                    "import into the project that holds the pinned revisions"))
        elif row["digest"] != d.get("digest"):
            out.append(service.diag(where, "dependency_changed", f"{label} has other bytes than the exported one"))
    into = body.get("into")
    if into is not None:
        dfn = db.execute("SELECT * FROM definition WHERE def_id=? AND project_id=? AND kind='workflow'",
                         (into, project)).fetchone() if isinstance(into, str) else None
        if dfn is None:
            out.append(service.diag("into", "missing_definition", "into is a workflow definition of this project"))
            into = None
        name = dfn["name"] if dfn is not None else None
    else:
        name = body.get("name") or b.get("name")
        if not (isinstance(name, str) and service.NAME.fullmatch(name)):
            out.append(service.diag("name", "invalid_name", "name must be 1-80 letters, digits, spaces or ._-"))
        elif db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='workflow' AND name=?",
                        (project, name)).fetchone():
            out.append(service.diag("name", "name_taken", f"a workflow named {name} exists", "choose another name"))
    if not any(x["code"] in ("missing_pin", "unauthorized_dependency", "foreign_dependency") for x in out):
        out += [x for x in service.validate_component(db, project, "workflow", b["body"], actor, def_id=into)
                if x.get("severity", "error") == "error"]
    return {"valid": not out, "diagnostics": out,
            "plan": {"project": project, "name": name, "into": into, "digest": b.get("digest"),
                     "dependencies": [{k: d.get(k) for k in ("site", "kind", "name", "number")} for d in deps]}}


def import_workflow(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Import the bundle as a draft (one request id, one import), or refuse it whole with `import_rejected`."""
    def make():
        p = preview_import(db, actor, body)
        if not p["valid"]:
            first = p["diagnostics"][0]
            raise rejected("the import has errors", "import_rejected", p["diagnostics"], location=first["path"])
        b = body["bundle"]
        spec = {"project": body["project"], "body": b["body"], "layout": b.get("layout") or {}}
        spec |= {"definition": p["plan"]["into"]} if p["plan"]["into"] else {"kind": "workflow", "name": p["plan"]["name"]}
        return {"draft": service.create_draft(db, actor, spec), "plan": p["plan"]}
    return service.receipt(db, actor, "import:" + str(body.get("project")), body.get("requestId"),
                           service.strip_key(body), make)
