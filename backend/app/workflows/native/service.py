"""The Data editor's server side for native workflows: what the routes call (routes.py stays thin).

* run data: every data version of a run with its lineage, as an observer principal may see it;
* the artifact resolver at use (bytes only for a principal the artifact's readers include);
* the Mapping preview (the very projection function dispatch runs) and Commit binding (a new workflow revision bound
  to the registered release whose projection is the selection);
* versioned inputs and examples (wf_values), the simulation copy and the correction;
* the schema-draft compatibility preview;
* run comparison by stable ID (the changed projection and the first differing value).

Observer principals are SIMULATED in this single-user host: `author` reads public fields, `reviewer` also reads
reviewer fields. The Analyst role is not an observer: it only ever receives its projected input.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import func, select

from ...db import iso, new_id
from ...models import WfData, WfInvocation, WfRun, WfTransition, WfValue
from ..isolation import Denied
from .grammar import consumers_of, inputs_of, producers_of
from .registry import NativeRegistry
from .runtime import bind_artifacts, projection_for, sha
from .types import check, field_of, redact, resolve, restricted_paths, type_label, unredact

VIEWERS = ("author", "reviewer")
ORIGINS = ("example", "input", "simulation", "correction")


class ServiceError(Exception):
    def __init__(self, code: str, message: str, problems: list[dict[str, Any]] | None = None, status: int = 400):
        super().__init__(message)
        self.code = code
        self.problems = problems or []
        self.status = status


def viewer_of(name: str | None) -> str:
    v = name or "author"
    if v not in VIEWERS:
        raise ServiceError("BAD_VIEWER", f"unknown observer principal {v!r} (simulated principals: {', '.join(VIEWERS)})")
    return v


def visibilities(reg: NativeRegistry, viewer: str) -> tuple[str, ...]:
    return tuple(reg.principals.get(viewer, ("public",)))


def seen(reg: NativeRegistry, value: Any, type_name: str, viewer: str) -> Any:
    return value if "reviewer" in visibilities(reg, viewer) else redact(value, {"ref": type_name}, reg.types, "author")


# --------------------------------------------------------------------------- run data and lineage
def _loads(v: str | None) -> Any:
    return json.loads(v) if v else None


def run_data(eng: Any, rid: str, viewer: str) -> dict[str, Any]:
    with eng.db.read() as s:
        run = s.get(WfRun, rid)
        if run is None:
            raise ServiceError("NO_RUN", "no such run", status=404)
        d = json.loads(run.definition_json)
        if d.get("schemaVersion") not in (3, 4):
            raise ServiceError("NOT_NATIVE", "the run is not a native (schema 3 / 4) run")
        rows = list(s.scalars(select(WfData).where(WfData.run_id == rid).order_by(WfData.seq)))
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
        invs = list(s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid).order_by(WfInvocation.created_at)))
    reg: NativeRegistry = eng.reg(d)
    used: dict[str, list[dict[str, Any]]] = {}
    for t in trs:
        dec = _loads(t.decision_json) or {}
        for port, b in (dec.get("inputs") or {}).items():
            if isinstance(b, dict) and "version" in b:
                used.setdefault(b["version"], []).append({"node": t.node, "port": port, "opId": t.op_id})
    state = (_loads(run.state_json) or {}).get("data") or {}
    out = []
    for r in rows:
        v = json.loads(r.value_json)
        out.append({"id": r.id, "seq": r.seq, "data": r.data_id, "type": r.type_name, "typeLabel": type_label(reg.types.get(r.type_name)),
                    "sha256": r.sha256, "source": r.source, "origin": r.origin, "valueRef": r.value_ref,
                    "producer": {"node": r.node, "port": r.port, "opId": r.op_id} if r.source == "output" else
                    {"input": r.port} if r.source == "input" else {"literal": True},
                    "consumers": used.get(r.id, []), "current": state.get(r.data_id) == r.id,
                    "restricted": restricted_paths({"ref": r.type_name}, reg.types),
                    "value": seen(reg, v, r.type_name, viewer), "created": iso(r.created_at)})
    resolved = json.loads(run.resolved_json)
    return {"run": rid, "viewer": viewer, "simulatedPrincipal": True, "visibilities": list(visibilities(reg, viewer)),
            "identity": resolved.get("_identity"), "release": resolved.get("_release"), "bindings": resolved.get("_bindings"),
            "packages": resolved.get("_packages"), "graph": {"data": d["data"], "producers": {k: ".".join(v) for k, v in producers_of(d).items()},
                                                             "consumers": {k: [".".join(x) for x in v] for k, v in consumers_of(d).items()}},
            "versions": out,
            "invocations": [{"id": i.id, "node": i.node, "role": i.role, "skill": i.skill_ref, "outcome": i.outcome,
                             "input": _loads(i.input_json), "inputSha256": i.input_sha256, "loader": _loads(i.loader_json)}
                            for i in invs]}


def redact_run_inputs(eng: Any, d: dict[str, Any], inputs: dict[str, Any], viewer: str) -> dict[str, Any]:
    reg: NativeRegistry = eng.reg(d)
    ports = inputs_of(d)
    return {k: seen(reg, v, d["data"][ports[k]]["type"], viewer) if k in ports else v for k, v in (inputs or {}).items()}


def read_artifact(eng: Any, rid: str, ref: str, version: int, viewer: str) -> dict[str, Any]:
    """The bytes of an artifact a run's data references: checked against the run's own data (a reference it never
    bound is not resolvable through it) and against the principal at use."""
    with eng.db.read() as s:
        run = s.get(WfRun, rid)
        if run is None:
            raise ServiceError("NO_RUN", "no such run", status=404)
        rows = list(s.scalars(select(WfData).where(WfData.run_id == rid)))
    d = json.loads(run.definition_json)
    reg: NativeRegistry = eng.reg(d)
    bound = [a for r in rows for a in _artifacts(json.loads(r.value_json), {"ref": r.type_name}, reg)]
    hit = next((a for a in bound if a.get("ref") == ref and a.get("version") == version), None)
    if hit is None:
        raise ServiceError("NO_ARTIFACT", f"the run binds no artifact {ref}@{version}", status=404)
    try:
        data = reg.artifacts.read(ref, version, visibilities(reg, viewer))
        meta = reg.artifacts.metadata(ref, version, visibilities(reg, viewer))
    except Denied as exc:
        raise ServiceError("ACCESS_DENIED", f"{viewer} may not read {ref}@{version}: {exc}", status=403)
    if hit.get("sha256") not in (None, meta["sha256"]):
        raise ServiceError("DIGEST_MISMATCH", f"{ref}@{version} no longer has the bound digest {hit['sha256']}", status=409)
    return {"ref": ref, "version": version, "sha256": meta["sha256"], "size": meta["size"], "mediaType": meta["mediaType"],
            "text": data.decode("utf-8", errors="replace"), "viewer": viewer}


def _artifacts(v: Any, t: Any, reg: NativeRegistry) -> list[dict[str, Any]]:
    try:
        r = resolve(t, reg.types)
    except KeyError:
        return []
    k = r.get("kind")
    if k == "artifact" and isinstance(v, dict):
        return [v]
    out: list[dict[str, Any]] = []
    if k == "record" and isinstance(v, dict):
        for f in r.get("fields") or []:
            if f["id"] in v:
                out += _artifacts(v[f["id"]], f["type"], reg)
    elif k in ("collection", "list") and isinstance(v, list):
        for x in v:
            out += _artifacts(x, r["item"], reg)
    return out


# --------------------------------------------------------------------------- Mapping: preview and commit binding
def _consumer(reg: NativeRegistry, d: dict[str, Any], consumer: str) -> tuple[str, Any]:
    proj = projection_for(reg, d, consumer)
    if proj is None:
        raise ServiceError("NO_PROJECTION", f"no registered projection serves {consumer} in {reg.release}")
    return proj


def mapping(eng: Any, d: dict[str, Any]) -> dict[str, Any]:
    """Each consumer's selection (independent per consumer) and what its source offers."""
    reg: NativeRegistry = eng.reg(d)
    out = []
    for nid, n in d["nodes"].items():
        for port, did in (n.get("in") or {}).items():
            consumer = f"{nid}.{port}"
            proj = projection_for(reg, d, consumer)
            if proj is None:
                continue
            pn, h = proj
            src_did = (d["nodes"][pn].get("in") or {}).get("source")
            src_t = d["data"][src_did]["type"] if src_did else None
            src = resolve({"ref": src_t}, reg.types) if src_t else {}
            fields = [{"id": f["id"], "type": type_label(f["type"]), "visibility": f.get("visibility", "public"),
                       "required": f.get("required", False), "included": f["id"] in h.config["include"]}
                      for f in src.get("fields") or []]
            out.append({"consumer": consumer, "data": did, "type": d["data"][did]["type"], "projection": pn,
                        "handler": h.name, "source": src_did, "sourceType": src_t, "fields": fields, **copy.deepcopy(h.config)})
    return {"release": reg.release, "family": reg.family, "consumers": out}


def preview(eng: Any, d: dict[str, Any], consumer: str, value: Any, selection: list[str] | None = None,
            include: list[str] | None = None) -> dict[str, Any]:
    """The projected value `consumer` would receive from `value`: computed by the release's projection function, the
    one dispatch runs (a selection is the projection config with other requiredIds / include)."""
    reg: NativeRegistry = eng.reg(d)
    _, h = _consumer(reg, d, consumer)
    cfg = dict(h.config)
    if selection is not None:
        cfg["requiredIds"] = list(selection)
    if include is not None:
        cfg["include"] = list(include)
    if h.preview is None:
        raise ServiceError("NO_PREVIEW", f"{h.name} has no preview")
    projected, diags = h.preview(reg, value, cfg)
    rows = (projected or {}).get("counters") or []
    return {"consumer": consumer, "release": reg.release, "config": cfg, "value": projected, "diagnostics": diags,
            "fieldCount": len(projected or {}), "itemCount": len(rows), "units": sorted({r.get("unit") for r in rows}),
            "ok": not diags}


def commit_binding(eng: Any, d: dict[str, Any], consumer: str, selection: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A new definition whose consumer binding is `selection`: bound to the registered release of the same family whose
    manifest equals the current one except that projection's requiredIds. (This host does not mint releases.)"""
    reg: NativeRegistry = eng.reg(d)
    _, h = _consumer(reg, d, consumer)
    if list(selection) == list(h.config["requiredIds"]):
        raise ServiceError("UNCHANGED", f"{consumer} already selects {', '.join(selection)} in {reg.release}")
    want = _strip(reg.manifest(), h.name)
    for name, other in sorted(eng.releases.items()):
        if not getattr(other, "native", False) or other.family != reg.family or name == reg.release:
            continue
        oh = other.handlers.get(h.name)
        if oh is None or list(oh.config.get("requiredIds") or []) != list(selection):
            continue
        if _strip(other.manifest(), h.name) == want:
            nd = copy.deepcopy(d)
            nd["registry"] = name
            change = {"consumer": consumer, "from": {"release": reg.release, "digest": reg.digest,
                                                     "requiredIds": list(h.config["requiredIds"])},
                      "to": {"release": name, "digest": other.digest, "requiredIds": list(selection)}}
            return nd, change
    raise ServiceError("NO_RELEASE", f"no registered {reg.family} release projects {consumer} with requiredIds "
                                     f"{selection}: this host binds reviewed releases only",
                       [{"path": f"bindings.{consumer}", "code": "no_release",
                         "message": f"registered: {', '.join(k for k, r in eng.releases.items() if getattr(r, 'family', None) == reg.family)}"}])


def _strip(m: dict[str, Any], handler: str) -> dict[str, Any]:
    m = copy.deepcopy(m)
    m.pop("release", None)
    m["handlers"][handler]["config"].pop("requiredIds", None)
    return m


# --------------------------------------------------------------------------- versioned inputs and examples
def _value_json(r: WfValue, reg: NativeRegistry | None, viewer: str) -> dict[str, Any]:
    v = json.loads(r.value_json)
    return {"id": r.id, "name": r.name, "version": r.version, "type": r.type_name, "sha256": r.sha256, "origin": r.origin,
            "base": r.base_id, "sourceRun": r.source_run, "sourceData": r.source_data, "reason": r.reason,
            "created": iso(r.created_at), "value": seen(reg, v, r.type_name, viewer) if reg else v,
            "liveEligible": r.origin not in ("simulation",)}


def list_values(eng: Any, d: dict[str, Any], viewer: str) -> dict[str, Any]:
    reg: NativeRegistry = eng.reg(d)
    with eng.db.read() as s:
        rows = list(s.scalars(select(WfValue).where(WfValue.wf_id == d["id"]).order_by(WfValue.name, WfValue.version)))
    ports = inputs_of(d)
    return {"workflow": d["id"], "viewer": viewer, "inputs": [{"name": k, "data": v, "type": d["data"][v]["type"],
                                                               "restricted": reg.restricted(d["data"][v]["type"])}
                                                              for k, v in ports.items()],
            "values": [_value_json(r, reg, viewer) for r in rows]}


def get_value(eng: Any, vid: str) -> WfValue:
    with eng.db.read() as s:
        r = s.get(WfValue, vid)
        if r is None:
            raise ServiceError("NO_VALUE", f"no stored value {vid}", status=404)
        return r


def save_value(eng: Any, d: dict[str, Any], name: str, value: Any, *, origin: str, viewer: str, base: str | None = None,
               reason: str | None = None, source_run: str | None = None, source_data: str | None = None) -> dict[str, Any]:
    """A new immutable version of the run input `name`. An author's edit keeps every reviewer field of its base as it
    was (they cannot see it, so they cannot change it). Validated first: nothing partial is stored."""
    reg: NativeRegistry = eng.reg(d)
    ports = inputs_of(d)
    if name not in ports:
        raise ServiceError("UNKNOWN_INPUT", f"{name!r} is not an input of {d['id']} (inputs: {', '.join(ports)})")
    if origin not in ORIGINS:
        raise ServiceError("BAD_ORIGIN", f"origin is one of {', '.join(ORIGINS)}")
    t = d["data"][ports[name]]["type"]
    base_row = None
    if base:
        base_row = get_value(eng, base)
        if base_row.wf_id != d["id"] or base_row.name != name:
            raise ServiceError("BAD_BASE", f"{base} is not a version of {d['id']}.{name}")
    src_row = None
    if source_data:
        with eng.db.read() as s:
            src_row = s.get(WfData, source_data)
        if src_row is None or (source_run and src_row.run_id != source_run) or src_row.type_name != t:
            raise ServiceError("BAD_SOURCE", f"{source_data} is not a {t} data version of run {source_run}")
        source_run = src_row.run_id
    if origin in ("simulation", "correction") and src_row is None and base_row is None:
        raise ServiceError("NO_SOURCE", f"a {origin} names the observed value it derives from")
    if origin == "correction" and not (reason or "").strip():
        raise ServiceError("NO_REASON", "a correction needs a reason")
    if "reviewer" not in visibilities(reg, viewer):
        prior = json.loads(base_row.value_json) if base_row else json.loads(src_row.value_json) if src_row else None
        value = unredact(value, prior, {"ref": t}, reg.types)
        hidden = [p for p in restricted_paths({"ref": t}, reg.types)
                  if _get(value, p) is not None and _get(value, p) != _get(prior, p)]
        if hidden:
            raise ServiceError("ACCESS_DENIED", f"{viewer} may not set the reviewer field(s) {', '.join(hidden)}", status=403)
    problems = check(value, {"ref": t}, reg.types, name)
    if not problems:
        value, problems = bind_artifacts(reg, value, {"ref": t}, name)
    if problems:
        raise ServiceError("INVALID_VALUE", f"{problems[0]['path']}: {problems[0]['message']}", problems)
    with eng.db.write() as s:
        ver = (s.scalar(select(func.max(WfValue.version)).where(WfValue.wf_id == d["id"], WfValue.name == name)) or 0) + 1
        row = WfValue(id=new_id(), wf_id=d["id"], name=name, version=ver, type_name=t, sha256=sha(value),
                      value_json=json.dumps(value, ensure_ascii=False), origin=origin, base_id=base, source_run=source_run,
                      source_data=source_data, reason=reason)
        s.add(row)
        s.flush()
        out = _value_json(row, reg, viewer)
    return out


def _get(v: Any, path: str) -> Any:
    for k in path.split("."):
        if not isinstance(v, dict):
            return None
        v = v.get(k)
    return v


def inputs_from_values(eng: Any, d: dict[str, Any], values: dict[str, str]) -> tuple[dict[str, Any], dict[str, str], str | None]:
    """The run inputs of the selected stored versions, their ids, and the origin a run started from them has
    (`simulation` when any of them is a simulation copy)."""
    ports = inputs_of(d)
    out: dict[str, Any] = {}
    origin = None
    for name, vid in values.items():
        r = get_value(eng, vid)
        if r.wf_id != d["id"] or r.name != name or name not in ports:
            raise ServiceError("BAD_VALUE", f"{vid} is not a stored version of {d['id']}.{name}")
        out[name] = json.loads(r.value_json)
        if r.origin == "simulation":
            origin = "simulation"
    return out, dict(values), origin


# --------------------------------------------------------------------------- schema draft: compatibility preview
def type_draft(eng: Any, d: dict[str, Any], type_name: str, draft: dict[str, Any]) -> dict[str, Any]:
    """The changes of a draft record type against the release's, each classified, and the ports a breaking change
    affects. A compatible draft still needs a new reviewed release to be adopted; an incompatible one blocks
    adoption for every consumer it names (prior callers stay pinned to their release)."""
    reg: NativeRegistry = eng.reg(d)
    if type_name not in reg.types:
        raise ServiceError("UNKNOWN_TYPE", f"{type_name!r} is not a type of {reg.release}")
    old = resolve({"ref": type_name}, reg.types)
    if old.get("kind") != "record" or not isinstance(draft, dict) or draft.get("kind") != "record":
        raise ServiceError("NOT_RECORD", "the schema-draft preview compares record types")
    changes: list[dict[str, Any]] = []
    of = {f["id"]: f for f in old["fields"]}
    nf = {f["id"]: f for f in draft.get("fields") or [] if isinstance(f, dict) and isinstance(f.get("id"), str)}
    for fid, f in nf.items():
        if fid not in of:
            ok = not f.get("required")
            changes.append({"field": fid, "change": "added", "compatible": ok,
                            "message": "an optional field: existing producers need not supply it" if ok
                            else "a new required field: every existing producer would be invalid"})
    for fid, f in of.items():
        g = nf.get(fid)
        if g is None:
            changes.append({"field": fid, "change": "removed", "compatible": not f.get("required"),
                            "message": "a removed field: a consumer selecting it loses it"})
            continue
        for key, what in (("type", "type"), ("required", "required status"), ("nullable", "nullable flag"),
                          ("visibility", "visibility")):
            a, b = f.get(key), g.get(key, f.get(key) if key != "type" else None)
            if key == "type":
                a = {k: v for k, v in (a or {}).items() if k != "unit"}
                b = {k: v for k, v in (b or {}).items() if k != "unit"}
            if a != b:
                ok = key == "required" and not g.get("required")
                changes.append({"field": fid, "change": key, "compatible": ok, "from": a, "to": b,
                                "message": f"the {what} of {fid} changes"})
        ua, ub = (f.get("type") or {}).get("unit"), (g.get("type") or {}).get("unit")
        if ua != ub:
            changes.append({"field": fid, "change": "unit", "compatible": False, "from": ua, "to": ub,
                            "message": f"the unit of {fid} changes from {ua} to {ub}: values are not comparable"})
    breaking = [c for c in changes if not c["compatible"]]
    affected: list[dict[str, Any]] = []
    if breaking:
        names = {type_name} | {n for n, t in reg.types.items() if t.get("kind") == "record" and n != type_name
                               and any(field_of(t, c["field"]) == of.get(c["field"]) for c in breaking if c["field"] in of)}
        for nid, n in d["nodes"].items():
            for side in ("in", "out"):
                for port, did in (n.get(side) or {}).items():
                    if d["data"][did]["type"] in names:
                        affected.append({"node": nid, "port": port, "side": side, "data": did, "type": d["data"][did]["type"],
                                         "path": f"nodes.{nid}.{side}.{port}"})
    examples = []
    with eng.db.read() as s:
        for r in s.scalars(select(WfValue).where(WfValue.wf_id == d["id"], WfValue.type_name == type_name)):
            bad = check(json.loads(r.value_json), {"kind": "record", "fields": draft.get("fields") or []}, reg.types)
            examples.append({"id": r.id, "name": r.name, "version": r.version, "valid": not bad, "problems": bad[:5]})
    return {"type": type_name, "release": reg.release, "changes": changes, "compatible": not breaking,
            "adoptable": False, "affected": affected, "examples": examples,
            "adoption": ("blocked: " + "; ".join(c["message"] for c in breaking)) if breaking else
                        "compatible: adopting it needs a new reviewed registry release (this host does not mint releases); "
                        "prior callers stay pinned to " + reg.release}


# --------------------------------------------------------------------------- History: compare by stable ID
def diff(a: Any, b: Any, t: Any, types: dict[str, Any], path: str = "") -> list[dict[str, Any]]:
    """Added, removed and changed values between two values of one type; collection rows are matched by key."""
    try:
        r = resolve(t, types) if t is not None else {}
    except KeyError:
        r = {}
    k = r.get("kind")
    if a == b:
        return []
    if k == "record" and isinstance(a, dict) and isinstance(b, dict):
        out: list[dict[str, Any]] = []
        order = [f["id"] for f in r.get("fields") or []]
        for key in order + [x for x in {**a, **b} if x not in order]:
            f = field_of(r, key)
            p = f"{path}.{key}" if path else key
            if key not in a and key in b:
                out.append({"path": p, "change": "added", "b": b[key]})
            elif key in a and key not in b:
                out.append({"path": p, "change": "removed", "a": a[key]})
            elif key in a:
                out += diff(a[key], b[key], f["type"] if f else None, types, p)
        return out
    if k is None and isinstance(a, dict) and isinstance(b, dict):  # untyped (a binding's config): key by key
        out = []
        for key in list(a) + [x for x in b if x not in a]:
            p = f"{path}.{key}" if path else key
            if key not in b:
                out.append({"path": p, "change": "removed", "a": a[key]})
            elif key not in a:
                out.append({"path": p, "change": "added", "b": b[key]})
            else:
                out += diff(a[key], b[key], None, types, p)
        return out
    if k == "collection" and isinstance(a, list) and isinstance(b, list):
        key = r["key"]
        ka = {x.get(key): x for x in a if isinstance(x, dict)}
        kb = {x.get(key): x for x in b if isinstance(x, dict)}
        out = []
        for kv in list(ka) + [x for x in kb if x not in ka]:
            p = f"{path}[{key}={kv}]"
            if kv not in kb:
                out.append({"path": p, "change": "removed", "a": ka[kv]})
            elif kv not in ka:
                out.append({"path": p, "change": "added", "b": kb[kv]})
            else:
                out += diff(ka[kv], kb[kv], r["item"], types, p)
        if not out and [x.get(key) for x in a] != [x.get(key) for x in b]:
            out.append({"path": path, "change": "order", "a": [x.get(key) for x in a], "b": [x.get(key) for x in b]})
        return out
    return [{"path": path, "change": "changed", "a": a, "b": b}]


def compare_runs(eng: Any, a: str, b: str, viewer: str) -> dict[str, Any]:
    da, db_ = run_data(eng, a, viewer), run_data(eng, b, viewer)
    with eng.db.read() as s:
        ra, rb = s.get(WfRun, a), s.get(WfRun, b)
        assert ra is not None and rb is not None
    reg_a: NativeRegistry = eng.reg(json.loads(ra.definition_json))
    pins = []
    for key in ("product", "schemaVersion", "workflow", "revision", "registry"):
        x, y = (da["identity"] or {}).get(key), (db_["identity"] or {}).get(key)
        if x != y:
            pins.append({"pin": key, "a": x, "b": y})
    if (da["release"] or {}).get("digest") != (db_["release"] or {}).get("digest"):
        pins.append({"pin": "registryDigest", "a": da["release"]["digest"], "b": db_["release"]["digest"]})
    bindings = []
    for c in sorted(set(da["bindings"] or {}) | set(db_["bindings"] or {})):
        x, y = (da["bindings"] or {}).get(c), (db_["bindings"] or {}).get(c)
        if x != y:
            bindings.append({"consumer": c, "a": x, "b": y,
                             "changes": diff((x or {}).get("projection"), (y or {}).get("projection"), None, {}, "projection")})
    cur_a = {v["data"]: v for v in da["versions"] if v["current"]}
    cur_b = {v["data"]: v for v in db_["versions"] if v["current"]}
    order = [v["data"] for v in sorted(cur_a.values(), key=lambda v: v["seq"])]
    order += [k for k in cur_b if k not in order]
    data = []
    first = None
    for did in order:
        x, y = cur_a.get(did), cur_b.get(did)
        if x and y and x["sha256"] == y["sha256"]:
            data.append({"data": did, "same": True, "sha256": x["sha256"]})
            continue
        ch = diff(x["value"] if x else None, y["value"] if y else None, {"ref": (x or y)["type"]}, reg_a.types) if x and y else \
            [{"path": "", "change": "added" if y else "removed"}]
        e = {"data": did, "same": False, "a": x and {"version": x["id"], "sha256": x["sha256"], "producer": x["producer"]},
             "b": y and {"version": y["id"], "sha256": y["sha256"], "producer": y["producer"]}, "changes": ch}
        data.append(e)
        valued = [c for c in ch if c["change"] != "order"]  # rows match by stable id: an order is not a value
        if first is None and valued:
            first = {"data": did, **valued[0]}
    inv = lambda d_: {i["node"]: i for i in d_["invocations"]}  # noqa: E731
    ia, ib = inv(da), inv(db_)
    agent = [{"node": n, "same": (ia.get(n) or {}).get("inputSha256") == (ib.get(n) or {}).get("inputSha256"),
              "a": (ia.get(n) or {}).get("input"), "b": (ib.get(n) or {}).get("input")} for n in sorted(set(ia) | set(ib))]
    return {"a": a, "b": b, "viewer": viewer, "pins": pins, "bindings": bindings, "data": data, "firstDifference": first,
            "agentInputs": agent}
