"""Agent Studio data: the versions of a project's typed run inputs, author attachments (artifacts a value may name),
the preview of a projection site, the impact of a type revision on the components that pin the type and its
adoption by one workflow, exposing one keyed row of a collection to another consumer, and the static check of the
projection sites of a workflow body. Routes under /api/v1/studio (included by `routes.py`).

    values       every frozen version of a run input port of the project (`input_version`), numbered per port.
    attachment   an author-registered artifact (`local_artifact` kind `attachment`, run id `project:<id>`): a value
                 names it by {ref, version: 1}; the release's resolver knows it by its digest. Previews show its
                 metadata only, never its bytes.
    preview      a projection site (a descriptor with `siteOutputs` and `selection`, effect none) dispatched on chosen
                 values: its output or the diagnostics it refuses with. Nothing runs and nothing is stored.
    impact       for a project type: the head of every workflow and Agent pinning it, the revision each pins, the ports
                 that read data of the type, and the change from that pin to the target revision field by field
                 (compatible or not). Nothing changes: each caller keeps its pin.
    adopt        one workflow head re-pinned at the type's latest revision as a new revision (same body). An
                 incompatible change (a unit, a base, a removed or newly required field…) is refused at each port
                 that reads data of the type; the workflow's other pins and every other caller stay as they are.
    expose       one keyed row of a public collection field wired to a free input port through a visible row
                 projection task (a descriptor with `"expose": "row"`): a literal selection, the task and one typed
                 data record, inserted before the consumer. Access is checked first (a restricted field or row field
                 is refused); the collection stays one data node on one port.
"""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request

from ..deps import AppContext, require_auth, require_auth_mutating
from ..workflows.native import grammar
from ..workflows.native.registry import Rejected
from ..workflows.native.types import field_of
from . import access, release, service
from .release import canonical
from .service import bad, conflict, diag, errors_of, forbidden, loads, missing, rejected, strip_key

ATTACHMENT = "attachment"
ATTACHMENT_LIMIT = 256 * 1024


# ====================================================================== helpers
def _types(db, project: str, kind: str, body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """The types a component body sees (the catalog's and the project's pinned revisions) and its type pins."""
    ps, _ = service.pins(db, project, kind, body)
    types = release.known_types(db)
    pinned = {site[5:]: rid for site, rid in ps if site.startswith("type:")}
    for rid in pinned.values():
        for site, dep in release._pins(db, rid):
            if site.startswith("type:"):
                types[site[5:]] = loads(release._rev(db, dep)["body"])["type"]
    for name, rid in pinned.items():
        types[name] = loads(release._rev(db, rid)["body"])["type"]
    return types, pinned


def _resolve(t: Any, types: dict[str, Any]) -> dict[str, Any]:
    seen: set[str] = set()
    while isinstance(t, dict) and "ref" in t:
        if t["ref"] in seen or t["ref"] not in types:
            return {}
        seen.add(t["ref"])
        t = types[t["ref"]]
    return t if isinstance(t, dict) else {}


def _rev_ref(db, rid: str | None) -> dict[str, Any] | None:
    row = release._rev(db, rid) if rid else None
    return {"revision": row["rev_id"], "number": row["number"]} if row else None


def _head(db, def_id: str):
    return db.execute("SELECT r.*, d.kind, d.name FROM revision r JOIN definition d USING(def_id) WHERE r.def_id=? "
                      "ORDER BY r.number DESC LIMIT 1", (def_id,)).fetchone()


def _workflow(db, actor: str, project: str, rid: Any):
    """A visible workflow revision of this project, with its definition's kind and name."""
    service.revision_row(db, actor, rid)
    row = db.execute("SELECT r.*, d.kind, d.name FROM revision r JOIN definition d USING(def_id) WHERE r.rev_id=?",
                     (rid,)).fetchone()
    if row["project_id"] != project or row["kind"] != "workflow":
        raise rejected("select a workflow revision of this project", "invalid_revision", location="revision")
    return row


def _scope_data(body: dict[str, Any], path: str) -> dict[str, Any]:
    out = dict(body.get("data") or {})
    holder = body
    for p in path.split("/")[:-1]:
        holder = (holder.get("nodes") or {}).get(p) or {}
        out |= holder.get("data") or {}
    return out


def _reads(body: dict[str, Any], did: str) -> list[dict[str, str]]:
    """Every input port bound to the data record `did` ({node, port}), and the Loop slots it seeds."""
    out = []
    for path, n in grammar.all_nodes(body).items():
        for port, ref in (n.get("in") or {}).items():
            if ref == did:
                out.append({"node": path, "port": port})
        for s, slot in (n.get("slots") or {}).items():
            if isinstance(slot, dict) and slot.get("initial") == did:
                out.append({"node": path, "port": f"slots.{s}"})
    return out


# ====================================================================== value versions and attachments
def values(db, actor: str, project: str, port: str | None = None) -> dict[str, Any]:
    service.require_cap(db, actor, project, "read")
    q = "SELECT * FROM input_version WHERE project_id=?" + (" AND port=?" if port else "") + " ORDER BY created_seq"
    rows = db.execute(q, (project, port) if port else (project,)).fetchall()
    count: dict[str, int] = {}
    out = []
    for r in rows:
        count[r["port"]] = count.get(r["port"], 0) + 1
        prov = loads(r["provenance"]) or {}
        out.append({"inputVersion": r["ver_id"], "port": r["port"], "number": count[r["port"]], "type": r["type"],
                    "typeRevision": _rev_ref(db, prov.get("typeRevision")), "value": loads(r["value"]),
                    "digest": r["digest"], "origin": r["origin"], "baseVersion": r["base_ver"]})
    return {"project": project, "values": out}


def attach(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Register an author attachment once (by its content digest) and return the reference a value names."""
    service.require_cap(db, actor, project, "edit")
    text, media = body.get("text"), body.get("mediaType", "text/plain")
    if not isinstance(text, str) or not isinstance(media, str) or not media:
        raise bad("an attachment is {text, mediaType}", location="text")
    raw = canonical({"mediaType": media, "text": text})
    if len(raw.encode()) > ATTACHMENT_LIMIT:
        raise bad("attachment too large", location="text")
    sha = hashlib.sha256(raw.encode()).hexdigest()
    run_id = f"project:{project}"
    row = db.execute("SELECT artifact_id FROM local_artifact WHERE run_id=? AND kind=? AND intent_key=?",
                     (run_id, ATTACHMENT, sha)).fetchone()
    ref = row[0] if row else "at_" + service.new_id()[:16]
    if row is None:
        db.execute("INSERT INTO local_artifact(artifact_id,run_id,op_id,kind,intent_key,body,state,seq) "
                   "VALUES(?,?,?,?,?,?,?,?)", (ref, run_id, "author", ATTACHMENT, sha, raw, "sealed", service.tick(db)))
    return {"ref": ref, "version": 1, "sha256": sha, "size": len(raw.encode()), "mediaType": media, "created": row is None}


def attachment(db, actor: str, project: str, ref: str) -> dict[str, Any]:
    """The metadata of an attachment of this project (never its bytes)."""
    service.require_cap(db, actor, project, "read")
    row = db.execute("SELECT body FROM local_artifact WHERE artifact_id=? AND run_id=? AND kind=?",
                     (ref, f"project:{project}", ATTACHMENT)).fetchone()
    if row is None:
        raise missing("attachment not found")
    raw = row[0].encode()
    return {"ref": ref, "version": 1, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw),
            "mediaType": json.loads(row[0]).get("mediaType")}


# ====================================================================== projection sites
def _projection(desc: dict[str, Any] | None) -> bool:
    return bool(desc) and desc.get("ports") == "site" and bool(desc.get("siteOutputs")) and bool(desc.get("selection"))


def _site_types(n: dict[str, Any], data: dict[str, Any], sel_type: str) -> tuple[str | None, str | None, str | None]:
    """(source port, source type, output type) of a projection node."""
    ins = {p: (data.get(d) or {}).get("type") for p, d in (n.get("in") or {}).items() if isinstance(d, str)}
    src = next((p for p, t in ins.items() if t != sel_type), None)
    out = next(iter((n.get("out") or {}).values()), None)
    return src, ins.get(src) if src else None, (data.get(out) or {}).get("type") if isinstance(out, str) else None


def narrowing(src: Any, tgt: Any, types: dict[str, Any], path: str, depth: int = 0) -> list[str]:
    """Why a value of `tgt` cannot be copied out of a value of `src` (empty: it can): every target field exists in the
    source with the same kind, base, unit, key and media type, and no restricted source field is copied."""
    s, t = _resolve(src, types), _resolve(tgt, types)
    if depth > 8:
        return []
    if s.get("kind") != t.get("kind"):
        return [f"{path or 'the value'} is a {s.get('kind')} in the source and a {t.get('kind')} in the view"]
    k = t.get("kind")
    if k == "scalar":
        out = []
        if s.get("base") != t.get("base"):
            out.append(f"{path} is {s.get('base')} in the source and {t.get('base')} in the view")
        if s.get("unit") != t.get("unit"):
            out.append(f"{path} is in {s.get('unit') or 'no unit'} in the source and in {t.get('unit') or 'no unit'} "
                       "in the view: units never convert")
        return out
    if k == "record":
        out = []
        for f in t.get("fields") or []:
            sf = field_of(s, f["id"])
            p = f"{path}.{f['id']}" if path else f["id"]
            if sf is None:
                out.append(f"{p} is not a field of the source")
            elif sf.get("visibility", "public") != "public":
                out.append(f"{p} is restricted ({sf['visibility']}) in the source")
            else:
                out += narrowing(sf["type"], f["type"], types, p, depth + 1)
        return out
    if k in ("collection", "list"):
        out = [] if s.get("key") == t.get("key") else [f"{path} is keyed by {s.get('key')} in the source and by "
                                                       f"{t.get('key')} in the view"]
        return out + narrowing(s.get("item"), t.get("item"), types, f"{path}[]", depth + 1)
    if k == "map":
        return narrowing(s.get("value"), t.get("value"), types, f"{path}{{}}", depth + 1)
    if k == "document" and s.get("mediaType") != t.get("mediaType"):
        return [f"{path} is {s.get('mediaType')} in the source and {t.get('mediaType')} in the view"]
    if k == "enum" and not set(s.get("values") or []) <= set(t.get("values") or []):
        return [f"{path}: the source allows {', '.join(sorted(set(s.get('values') or []) - set(t.get('values') or [])))}"
                " the view does not"]
    return []


def site_problems(db, project: str, body: dict[str, Any], types: dict[str, Any]) -> list[dict[str, Any]]:
    """The static problems of the projection sites of a workflow body, each at the port it concerns: the view must be
    a narrowing of the source (`narrowing`) and the selection literal may only include fields of the view."""
    descs = release.descriptors(db)
    out = []
    for path, n in grammar.all_nodes(body).items():
        desc = descs.get(n.get("handler")) if isinstance(n.get("handler"), str) else None
        if not _projection(desc) or desc.get("expose") == "row":
            continue
        data = _scope_data(body, path)
        src_p, src_t, out_t = _site_types(n, data, desc["selection"])
        if not (src_p and src_t and out_t) or src_t not in types or out_t not in types:
            continue
        for why in narrowing({"ref": src_t}, {"ref": out_t}, types, ""):
            out.append(dict(diag(f"nodes.{path}.in.{src_p}", "incompatible_projection", f"{src_t} → {out_t}: {why}",
                                 "adopt a compatible type revision, or change the view"), node=path, port=src_p))
        sel_d = next((d for p, d in (n.get("in") or {}).items() if p != src_p), None)
        lit = (data.get(sel_d) or {}).get("literal") if isinstance(sel_d, str) else None
        view = _resolve({"ref": out_t}, types)
        if isinstance(lit, dict) and view.get("kind") == "record":
            ids = {f["id"] for f in view.get("fields") or []}
            for fid in lit.get("include") or []:
                if fid not in ids:
                    out.append(dict(diag(f"data.{sel_d}.literal.include", "not_in_view",
                                         f"{fid} is not a field of {out_t}"), node=path))
    return out


def preview(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one projection site on chosen values: `revision` (a workflow revision) or `body` (a draft body),
    `node` (its path), and per data record of the site either `values` {data id: value} or, for a run input,
    `inputs` {port: input version}. A literal is taken from the body. Nothing runs and nothing is stored."""
    if isinstance(body.get("revision"), str):
        row = _workflow(db, actor, project, body["revision"])
        content = loads(row["body"])
    elif isinstance(body.get("body"), dict):
        service.require_cap(db, actor, project, "edit")
        content = body["body"]
    else:
        raise bad("name a workflow revision or send a body", location="revision")
    path = body.get("node")
    n = grammar.all_nodes(content).get(path) if isinstance(path, str) else None
    desc = release.descriptors(db).get(n.get("handler")) if n and isinstance(n.get("handler"), str) else None
    if not _projection(desc) or desc.get("effect") != "none":
        raise rejected(f"{path!r} is not a projection site", "not_previewable",
                       [diag("node", "not_previewable", "select a node whose capability is a projection")])
    data = _scope_data(content, path)
    given, inputs = body.get("values") or {}, body.get("inputs") or {}
    vals: dict[str, Any] = {}
    for port, did in (n.get("in") or {}).items():
        rec = data.get(did) or {}
        if did in given:
            vals[port] = given[did]
        elif "literal" in rec:
            vals[port] = copy.deepcopy(rec["literal"])
        elif isinstance(rec.get("input"), str) and isinstance(inputs.get(rec["input"]), str):
            iv = service.input_version(db, actor, inputs[rec["input"]])
            if iv["project"] != project:
                raise missing("input version not found")
            vals[port] = iv["value"]
        else:
            raise bad(f"give a value for {did} (the data at {path}.{port})", location=f"values.{did}")
    cl, reg, _, probs = service.realise(db, project, "workflow", content)
    site = (release.site_ports(cl).get("draft") or {}).get(path)
    if reg is None or site is None or site[0] not in reg.handlers:
        raise rejected("the site cannot be realised", "unrealisable", probs or [diag("node", "unrealisable", "bind its ports")])
    h = reg.handlers[site[0]]
    try:
        res = h.run(SimpleNamespace(handler=h, registry=reg, node=path), vals)
    except Rejected as e:
        return {"node": path, "ok": False, "output": None, "diagnostics": e.diagnostics, "message": str(e)}
    return {"node": path, "ok": True, "output": res.outputs, "note": res.note, "diagnostics": []}


# ====================================================================== type impact and adoption
def changes(old: Any, new: Any, told: dict[str, Any], tnew: dict[str, Any], path: str = "", depth: int = 0
            ) -> list[dict[str, Any]]:
    """The difference between two revisions of a type, field by field. A change is compatible when every value and
    every reader of the old revision stays valid: an optional field or an enum value added. A removed or newly
    required field, another kind, base, unit, key, media type or visibility is not (units never convert)."""
    a, b = _resolve(old, told), _resolve(new, tnew)
    at = path or "(the type)"

    def c(change: str, ok: bool, message: str, **kw: Any) -> dict[str, Any]:
        return {"path": at, "change": change, "compatible": ok, "message": message, **kw}
    if depth > 8:
        return []
    if a.get("kind") != b.get("kind"):
        return [c("kind", False, f"{at}: {a.get('kind')} → {b.get('kind')}", **{"from": a.get("kind"), "to": b.get("kind")})]
    k, out = a.get("kind"), []
    if k == "scalar":
        if a.get("base") != b.get("base"):
            out.append(c("base", False, f"{at}: {a.get('base')} → {b.get('base')}", **{"from": a.get("base"), "to": b.get("base")}))
        if a.get("unit") != b.get("unit"):
            out.append(c("unit", False, f"{at}: unit {a.get('unit') or 'none'} → {b.get('unit') or 'none'} (units never "
                                        "convert)", **{"from": a.get("unit"), "to": b.get("unit")}))
    elif k == "enum":
        gone, added = set(a.get("values") or []) - set(b.get("values") or []), set(b.get("values") or []) - set(a.get("values") or [])
        if gone:
            out.append(c("values_removed", False, f"{at}: {', '.join(sorted(gone))} removed"))
        if added:
            out.append(c("values_added", True, f"{at}: {', '.join(sorted(added))} added"))
    elif k == "record":
        fa = {f["id"]: f for f in a.get("fields") or []}
        fb = {f["id"]: f for f in b.get("fields") or []}
        for fid, f in fa.items():
            p = f"{path}.{fid}" if path else fid
            if fid not in fb:
                out.append({"path": p, "change": "field_removed", "compatible": False, "message": f"{p} removed"})
                continue
            g = fb[fid]
            if bool(g.get("required")) and not f.get("required"):
                out.append({"path": p, "change": "required", "compatible": False, "message": f"{p} is now required"})
            if bool(f.get("nullable")) and not g.get("nullable"):
                out.append({"path": p, "change": "nullable", "compatible": False, "message": f"{p} is no longer nullable"})
            if f.get("visibility", "public") != g.get("visibility", "public"):
                out.append({"path": p, "change": "visibility", "compatible": False,
                            "message": f"{p}: visibility {f.get('visibility', 'public')} → {g.get('visibility', 'public')}"})
            out += changes(f["type"], g["type"], told, tnew, p, depth + 1)
        for fid, g in fb.items():
            if fid not in fa:
                p = f"{path}.{fid}" if path else fid
                req = bool(g.get("required"))
                out.append({"path": p, "change": "field_added", "compatible": not req,
                            "message": f"{p} added ({'required' if req else 'optional'})"})
    elif k in ("collection", "list"):
        if a.get("key") != b.get("key"):
            out.append(c("key", False, f"{at}: key {a.get('key')} → {b.get('key')}"))
        out += changes(a.get("item"), b.get("item"), told, tnew, f"{path}[]", depth + 1)
    elif k == "map":
        out += changes(a.get("value"), b.get("value"), told, tnew, f"{path}{{}}", depth + 1)
    elif k == "document" and a.get("mediaType") != b.get("mediaType"):
        out.append(c("media_type", False, f"{at}: {a.get('mediaType')} → {b.get('mediaType')}"))
    return out


def _type_def(db, actor: str, project: str, name: str):
    service.require_cap(db, actor, project, "read")
    d = db.execute("SELECT * FROM definition WHERE project_id=? AND kind='type' AND name=?", (project, name)).fetchone()
    if d is None or d["def_id"] in access.hidden(db, actor, project):
        raise missing(f"{name} is not a type of this project")
    return d


def _type_maps(db, rid: str) -> dict[str, Any]:
    types = release.known_types(db)
    for site, dep in release._pins(db, rid):
        if site.startswith("type:"):
            types[site[5:]] = loads(release._rev(db, dep)["body"])["type"]
    return types


def _diff(db, name: str, a: str, b: str) -> list[dict[str, Any]]:
    if a == b:
        return []
    ta, tb = _type_maps(db, a), _type_maps(db, b)
    ta[name], tb[name] = loads(release._rev(db, a)["body"])["type"], loads(release._rev(db, b)["body"])["type"]
    return changes({"ref": name}, {"ref": name}, ta, tb)


def revision_types(db, rev_id: str) -> dict[str, Any]:
    """The types a frozen component revision reads: the catalog's, every type revision it pins and their own pins."""
    types = release.known_types(db)
    pinned = {site[5:]: rid for site, rid in release._pins(db, rev_id) if site.startswith("type:")}
    for rid in pinned.values():
        for site, dep in release._pins(db, rid):
            if site.startswith("type:"):
                types[site[5:]] = loads(release._rev(db, dep)["body"])["type"]
    for name, rid in pinned.items():
        types[name] = loads(release._rev(db, rid)["body"])["type"]
    return types


def input_types(db, iv: Any) -> dict[str, Any] | None:
    """The types an input version was frozen under (None: a catalog type, never revised). `typePins` names every
    type revision its check read; a version frozen before it was recorded has its `typeRevision` and that
    revision's own pins."""
    prov = loads(iv["provenance"]) or {}
    rid = prov.get("typeRevision")
    if not isinstance(rid, str) or release._rev(db, rid) is None:
        return None
    if isinstance(prov.get("typePins"), dict):
        types = release.known_types(db)
        for name, dep in prov["typePins"].items():
            row = release._rev(db, dep) if isinstance(dep, str) else None
            if row is not None:
                types[name] = loads(row["body"])["type"]
        return types
    types = _type_maps(db, rid)
    types[iv["type"]] = loads(release._rev(db, rid)["body"])["type"]
    return types


def input_problems(db, rev_id: str, port: str, iv: Any) -> list[dict[str, Any]]:
    """Why a frozen input version cannot be bound to the run input `port` of the workflow revision `rev_id` whose
    type has the same name: a unit that differs between the revision the value was frozen under and the one the
    workflow pins (units never convert), or a value that does not satisfy the pinned contract. Empty: it fits."""
    from ..workflows.native.types import check as check_value

    given = input_types(db, iv)
    if given is None:
        return []
    name, pinned = iv["type"], revision_types(db, rev_id)
    if name not in pinned:
        return []
    ch = changes({"ref": name}, {"ref": name}, given, pinned)
    units = [c for c in ch if c["change"] == "unit"]
    if units:
        return [diag(f"inputs.{port}", "incompatible_unit",
                     f"the run input {port} is a {name} in {c.get('from') or 'no unit'} at {c['path']}, the workflow "
                     f"reads it in {c.get('to') or 'no unit'}: units never convert",
                     "freeze the value again under the type revision the workflow pins, or adopt the new revision")
                | {"port": port, "field": c["path"], "inputUnit": c.get("from"), "workflowUnit": c.get("to")}
                for c in units]
    if not ch:
        return []
    return [dict(p, path=f"inputs.{p.get('path') or port}", severity="error", port=port) for p in check_value(loads(iv["value"]), {"ref": name}, pinned, port)]


def _ports_of(kind: str, body: dict[str, Any], name: str) -> tuple[list[dict[str, str]], list[str]]:
    """The ports that read data of the type `name` ({node, port, data}) and the run input ports of that type."""
    ports, inputs = [], []
    if kind == "workflow":
        for did, rec in grammar.all_data(body).items():
            if rec.get("type") != name:
                continue
            if isinstance(rec.get("input"), str):
                inputs.append(rec["input"])
            ports += [dict(r, data=did) for r in _reads(body, did)]
    elif kind == "agent":
        for side in ("inputs", "outputs"):
            for p, t in ((body.get("interface") or {}).get(side) or {}).items():
                if (t if isinstance(t, str) else (t or {}).get("type")) == name:
                    ports.append({"node": "", "port": p, "data": side})
    return ports, inputs


def impact(db, actor: str, project: str, name: str, target: str | None = None) -> dict[str, Any]:
    d = _type_def(db, actor, project, name)
    latest = _head(db, d["def_id"])
    if latest is None:
        raise rejected(f"{name} has no frozen revision", "no_revision")
    tgt = release._rev(db, target) if target else latest
    if tgt is None or tgt["def_id"] != d["def_id"]:
        raise rejected(f"select a revision of {name}", "invalid_target", location="target")
    gone = access.hidden(db, actor, project)
    sites = []
    for row in db.execute("SELECT DISTINCT r.def_id FROM dependency x JOIN revision r ON r.rev_id=x.rev_id JOIN "
                          "definition df ON df.def_id=r.def_id WHERE x.site=? AND r.project_id=? AND df.kind IN "
                          "('workflow','agent') ORDER BY df.name", (f"type:{name}", project)):
        if row[0] in gone:
            continue  # a caller the actor may not see leaves no trace
        head = _head(db, row[0])
        pin = dict(release._pins(db, head["rev_id"])).get(f"type:{name}")
        if pin is None:
            continue
        body = loads(head["body"])
        ports, inputs = _ports_of(head["kind"], body, name)
        ch = _diff(db, name, pin, tgt["rev_id"])
        sites.append({"definition": head["def_id"], "name": head["name"], "kind": head["kind"],
                      "revision": head["rev_id"], "number": head["number"], "pinned": _rev_ref(db, pin),
                      "current": pin == tgt["rev_id"], "ports": ports, "inputs": inputs, "changes": ch,
                      "compatible": all(x["compatible"] for x in ch)})
    return {"type": name, "definition": d["def_id"], "latest": _rev_ref(db, latest["rev_id"]),
            "target": _rev_ref(db, tgt["rev_id"]), "sites": sites}


def adopt(db, actor: str, project: str, name: str, body: dict[str, Any]) -> dict[str, Any]:
    """Re-pin the workflow head `revision` at the latest revision of the type `name`: a new revision with the same
    body. Refused at each port reading the type when the change is incompatible, and when the result does not
    validate; nothing else is re-pinned (another type that moved since keeps the caller as it is: refused)."""
    d = _type_def(db, actor, project, name)
    head = _workflow(db, actor, project, body.get("revision"))

    def make():
        latest = _head(db, head["def_id"])
        if latest["rev_id"] != head["rev_id"]:
            raise conflict(f"{head['name']} is at revision {latest['number']}, not {head['number']}", "stale_head",
                           head={"revision": latest["rev_id"], "number": latest["number"]})
        tgt = _head(db, d["def_id"])
        old = dict(release._pins(db, head["rev_id"]))
        pin = old.get(f"type:{name}")
        if pin is None:
            raise rejected(f"{head['name']} r{head['number']} does not pin {name}", "unknown_site", location="type")
        if pin == tgt["rev_id"]:
            raise rejected(f"{head['name']} r{head['number']} already pins {name} r{tgt['number']}", "unchanged",
                           [diag(f"type:{name}", "unchanged", "nothing to adopt")])
        content = loads(head["body"])
        ch = _diff(db, name, pin, tgt["rev_id"])
        bad_ch = [c for c in ch if not c["compatible"]]
        frm, to = release._rev(db, pin)["number"], tgt["number"]
        if bad_ch:
            ports, inputs = _ports_of("workflow", content, name)
            why = "; ".join(c["message"] for c in bad_ch)
            diags = [dict(diag(f"nodes.{p['node']}.in.{p['port']}", "incompatible_type",
                               f"{p['node']}.{p['port']} reads {name} ({p['data']}): r{frm} → r{to} is incompatible — {why}",
                               f"keep r{frm}, or change the reader first"), node=p["node"], port=p["port"])
                     for p in ports]
            diags += [diag(f"inputs.{i}", "incompatible_type", f"the run input {i} is a {name}: r{frm} → r{to} is "
                                                                f"incompatible — {why}") for i in inputs]
            raise rejected(f"adopting {name} r{to} in {head['name']} is incompatible: {why}", "incompatible_type",
                           diags, location=diags[0]["path"] if diags else None)
        ps, _ = service.pins(db, project, "workflow", content)
        moved = [s for s, r in ps if s != f"type:{name}" and old.get(s) != r]
        if moved:
            raise rejected(f"{', '.join(moved)} moved too: adopt one type at a time", "other_pins_moved",
                           [diag(s, "other_pins_moved", f"{s} has a newer revision") for s in moved])
        errs = errors_of(service.validate_component(db, project, "workflow", content, actor, head["def_id"]))
        if errs:
            raise rejected(f"{head['name']} does not validate with {name} r{to}", "binding_invalid", errs)
        access.require_adopt(db, actor, project)
        pub = service.publish_revision(db, actor, service.definition(db, head["def_id"]), content,
                                       loads(head["layout"]), f"adopt {name} r{to}")
        return {"type": name, "from": _rev_ref(db, pin), "to": _rev_ref(db, tgt["rev_id"]), "changes": ch,
                "previous": {"revision": head["rev_id"], "number": head["number"]}, **pub}
    return service.receipt(db, actor, f"adopt-type:{head['def_id']}", body.get("requestId"), strip_key(body), make)


# ====================================================================== expose one row
def _fresh(base: str, taken: set[str]) -> str:
    base = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in base)[:48] or "x"
    if not base[0].isalpha():
        base = "r_" + base
    name, i = base, 2
    while name in taken:
        name, i = f"{base}_{i}", i + 1
    taken.add(name)
    return name


def _port_type(db, descs: dict[str, Any], n: dict[str, Any], port: str) -> str | None:
    h = n.get("handler")
    if n.get("kind") == "agent" and isinstance(h, str) and h.startswith("agent."):
        row = release._rev(db, h[6:])
        t = ((loads(row["body"]).get("interface") or {}).get("inputs") or {}).get(port) if row else None
    else:
        t = ((descs.get(h) or {}).get("inputs") or {}).get(port) if isinstance(h, str) else None
    return t if isinstance(t, str) else (t or {}).get("type") if isinstance(t, dict) else None


def expose(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    head = _workflow(db, actor, project, body.get("revision"))
    service.require_cap(db, actor, project, "edit")
    source, field, row_id, consumer = body.get("source"), body.get("field"), body.get("row"), body.get("consumer")
    if not all(isinstance(x, str) and x for x in (source, field, row_id, consumer)):
        raise bad("name the source data, its collection field, the row and the consumer (node.port)", location="source")
    content = loads(head["body"])
    types, _ = _types(db, project, "workflow", content)
    recs = grammar.all_data(content)
    if source not in recs:
        raise rejected(f"{source} is not a data record of {head['name']}", "no_data", location="source")
    src_t = recs[source].get("type")
    rt = _resolve({"ref": src_t}, types)
    f = field_of(rt, field) if rt.get("kind") == "record" else None
    if f is None:
        raise rejected(f"{field} is not a field of {src_t}", "no_field", location="field")
    ft = _resolve(f["type"], types)
    item = _resolve(ft.get("item"), types)
    restricted = [x["id"] for x in item.get("fields") or [] if x.get("visibility", "public") != "public"]
    if f.get("visibility", "public") != "public" or restricted:
        raise forbidden(f"{source}.{field} holds restricted data: only a public field whose rows hold no restricted "
                        "data can be exposed", "restricted_transfer")
    if ft.get("kind") != "collection" or not isinstance((ft.get("item") or {}).get("ref"), str):
        raise rejected(f"{source}.{field} is not a keyed collection of a named row type", "not_exposable", location="field")
    row_t, key = ft["item"]["ref"], ft.get("key") or "id"
    node_path, _, port = consumer.rpartition(".")
    nodes = grammar.all_nodes(content)
    cn = nodes.get(node_path)
    descs = release.descriptors(db)
    want = _port_type(db, descs, cn, port) if cn else None
    if cn is None or want is None:
        raise rejected(f"{consumer} is not an input port of a node of {head['name']}", "no_consumer", location="consumer")
    if isinstance((cn.get("in") or {}).get(port), str):
        raise rejected(f"{consumer} is already bound", "bound_port", location="consumer")
    if want != row_t:
        raise rejected(f"{consumer} takes {want}; a row of {source}.{field} is {row_t}", "type_mismatch",
                       [dict(diag(f"nodes.{node_path}.in.{port}", "type_mismatch",
                                  f"expected {want}, the projection produces {row_t}"), node=node_path, port=port)])
    pick = next((ref for ref, dsc in sorted(descs.items()) if dsc.get("kind") == "task" and dsc.get("expose") == "row"
                 and _projection(dsc) and dsc.get("selection") in types), None)
    if pick is None:
        raise rejected("no installed capability exposes a row (install a pack with a row projection)", "no_projection")
    sel_t = descs[pick]["selection"]
    nd = copy.deepcopy(content)
    lid, _, nid = node_path.rpartition("/")
    scope = nd["nodes"][lid]["nodes"] if lid else nd["nodes"]
    taken = set(recs) | set(nodes) | {p.rpartition("/")[2] for p in nodes}
    lit, res, pn = _fresh(f"{row_id}_pick", taken), _fresh(f"{row_id}_{field}", taken), _fresh(f"pick_{row_id}", taken)
    nd.setdefault("data", {})[lit] = {"type": sel_t, "literal": {"field": field, "key": key, "id": row_id}}
    (nd["nodes"][lid].setdefault("data", {}) if lid else nd["data"])[res] = {"type": row_t}
    scope[pn] = {"kind": "task", "handler": pick, "in": {"source": source, "pick": lit}, "out": {"row": res},
                 "next": {oc: {"node": nid} for oc in descs[pick].get("outcomes") or {"done": []}}}
    scope[nid].setdefault("in", {})[port] = res
    for other_id, other in scope.items():  # what arrived at the consumer now arrives at the projection first
        if other_id == pn or not isinstance(other, dict):
            continue
        for oc, r in (other.get("next") or {}).items():
            if isinstance(r, dict) and r.get("node") == nid:
                other["next"][oc] = {"node": pn}
            elif isinstance(r, dict) and r.get("repeat") == nid:
                other["next"][oc] = {"repeat": pn}
        for arm in other.get("arms") or []:
            if isinstance(arm, dict) and arm.get("node") == nid:
                arm["node"] = pn
    owner = nd["nodes"][lid] if lid else nd
    if owner.get("entry") == nid:
        owner["entry"] = pn
    if lid:
        for s in (owner.get("slots") or {}).values():
            fb = (s or {}).get("feedback") or {}
            if nid in fb:
                fb[pn] = fb.pop(nid)
    errs = errors_of(service.validate_component(db, project, "workflow", nd, actor, head["def_id"]))
    if errs:
        raise rejected(f"exposing {source}.{field}[{row_id}] to {consumer}: {errs[0]['message']}", "invalid_expose", errs)
    added = {"node": f"{lid}/{pn}" if lid else pn, "handler": pick, "literal": lit, "data": res, "consumer": consumer,
             "row": row_id, "type": row_t}
    if body.get("dryRun"):
        return {"added": added, "body": nd}

    def make():
        latest = _head(db, head["def_id"])
        if latest["rev_id"] != head["rev_id"]:
            raise conflict(f"{head['name']} is at revision {latest['number']}, not {head['number']}", "stale_head")
        pub = service.publish_revision(db, actor, service.definition(db, head["def_id"]), nd, loads(head["layout"]),
                                       f"expose {source}.{field}[{row_id}] to {consumer}")
        return {"added": added, "body": nd, **pub}
    return service.receipt(db, actor, f"expose:{head['def_id']}", body.get("requestId"), strip_key(body), make)


# ====================================================================== routes
router = APIRouter()
P = "/stores/{name}/projects/{project}"


def _ctx(ctx: AppContext, name: str, request: Request):
    from .routes import _actor, _host
    h = _host(ctx, name)
    return h, _actor(request, h)


@router.get(P + "/data/values")
def list_values(name: str, project: str, request: Request, port: str | None = Query(None),
                ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(values, actor, project, port)


@router.post(P + "/data/attachments", status_code=201)
def add_attachment(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    return h.session.write(attach, actor, project, body)


@router.get(P + "/data/attachments/{ref}")
def get_attachment(name: str, project: str, ref: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(attachment, actor, project, ref)


@router.post(P + "/data/preview")
def preview_site(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(preview, actor, project, body)


@router.get(P + "/data/types/{type_name}/impact")
def type_impact(name: str, project: str, type_name: str, request: Request, target: str | None = Query(None),
                ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(impact, actor, project, type_name, target)


@router.post(P + "/data/types/{type_name}/adopt", status_code=201)
def adopt_type(name: str, project: str, type_name: str, request: Request,
               body: dict[str, Any] = Body(default_factory=dict), ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    return h.session.write(adopt, actor, project, type_name, body)


@router.post(P + "/data/expose")
def expose_row(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    call = h.session.read if body.get("dryRun") else h.session.write
    return call(expose, actor, project, body)
