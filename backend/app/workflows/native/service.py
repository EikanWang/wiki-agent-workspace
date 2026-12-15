"""The Data editor's server side for native workflows: what the routes call (routes.py stays thin).

* run data: every data version of a run with its lineage, as an observer principal may see it;
* the artifact resolver at use (bytes only for a principal the artifact's readers include);
* the Mapping preview (the very projection function dispatch runs) and Commit binding (a new workflow revision bound
  to the registered release whose projection is the selection);
* exposing one row of a collection to another consumer (a registered projection task materialized in the graph);
* versioned inputs and examples (wf_values), the simulation copy and the correction;
* the schema-draft compatibility preview;
* run comparison by stable ID (the changed projection and the first differing value).

Observer principals are SIMULATED in this single-user host: `author` reads public fields, `reviewer` also reads
reviewer fields. An Agent role is not an observer: it only ever receives its bound input ports.

What a principal may not see is withheld everywhere the same way: the value is replaced by a placeholder, its digest
is the digest of what is shown, and a diagnostic about it is dropped. Nothing answers differently depending on the
hidden content (no equality, existence or validity oracle).
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from sqlalchemy import func, select

from ...db import iso, new_id
from ...models import WfData, WfInvocation, WfRun, WfTransition, WfValue
from ..isolation import Denied
from .grammar import all_data, all_nodes, consumers_of, data_home, inputs_of, producers_of, validate, visibility, walk
from .registry import NativeHandler, NativeRegistry
from .runtime import bind_artifacts, projection_for, sha
from .types import (RESTRICTED, check, field_of, get_path, is_placeholder, placeholder, redact, resolve, restricted_paths,
                    type_label, under, unredact)

VIEWERS = ("author", "reviewer")
ORIGINS = ("example", "input", "simulation", "correction")


class ServiceError(Exception):
    def __init__(self, code: str, message: str, problems: list[dict[str, Any]] | None = None, status: int = 400):
        super().__init__(message)
        self.code = code
        self.problems = problems or []
        self.status = status


def viewer_of(name: str | None, reg: NativeRegistry | None = None) -> str:
    """The observer principal a request is read as: one the release declares (default: author)."""
    v = name or "author"
    known = tuple(reg.principals) if reg is not None else VIEWERS
    if v not in known:
        raise ServiceError("BAD_VIEWER", f"unknown observer principal {v!r} (simulated principals: {', '.join(known)})")
    return v


def visibilities(reg: NativeRegistry, viewer: str) -> tuple[str, ...]:
    return tuple(reg.principals.get(viewer, ("public",)))


def full(reg: NativeRegistry, viewer: str) -> bool:
    """Whether `viewer` reads restricted data."""
    return RESTRICTED in visibilities(reg, viewer)


def seen(reg: NativeRegistry, value: Any, type_name: str, viewer: str, whole: bool = False) -> Any:
    """`value` as `viewer` may see it (`whole`: the data node itself is restricted, e.g. derived from restricted data)."""
    if full(reg, viewer):
        return value
    return placeholder() if whole else redact(value, {"ref": type_name}, reg.types, "author")


def _digest(reg: NativeRegistry, value: Any, type_name: str, viewer: str, stored: str, whole: bool = False) -> tuple[str, bool]:
    """The digest a principal is told (and whether the value was reduced for them): the stored one only when they see
    the whole value — the digest of hidden content would confirm a guess."""
    if full(reg, viewer):
        return stored, False
    shown = seen(reg, value, type_name, viewer, whole)
    return (stored, False) if shown == value else (sha(shown), True)


def _loads(v: str | None) -> Any:
    return json.loads(v) if v else None


def run_viewer(eng: Any, rid: str, name: str | None) -> str:
    """The observer principal `name` for the native run `rid` (one its release declares)."""
    with eng.db.read() as s:
        _, d = _native_run(s, rid)
    return viewer_of(name, eng.reg(d))


def _native_run(s: Any, rid: str) -> tuple[WfRun, dict[str, Any]]:
    run = s.get(WfRun, rid)
    if run is None:
        raise ServiceError("NO_RUN", "no such run", status=404)
    d = json.loads(run.definition_json)
    if d.get("schemaVersion") not in (3, 4):
        raise ServiceError("NOT_NATIVE", "the run is not a native (schema 3 / 4) run")
    return run, d


# --------------------------------------------------------------------------- run data and lineage
def _path(t: WfTransition) -> str:
    return f"{t.loop_node}/{t.node}" if t.loop_node else t.node


def _uses(trs: list[WfTransition]) -> dict[str, list[dict[str, Any]]]:
    """Data version id → what read it, from the committed transitions: a node's bound input ports, a Loop's slot
    sources (on entry and on each repeat) and its published results. (The start transition lists the run inputs it
    stored; storing is not reading.)"""
    used: dict[str, list[dict[str, Any]]] = {}

    def add(b: Any, node: str, port: str, t: WfTransition) -> None:
        if isinstance(b, dict) and "version" in b:
            used.setdefault(b["version"], []).append({"node": node, "port": port, "opId": t.op_id, "iteration": t.iteration})

    for t in trs:
        dec = _loads(t.decision_json) or {}
        if t.kind in ("node", "end"):
            for port, b in (dec.get("inputs") or {}).items():
                add(b, _path(t), port, t)
        elif t.kind in ("enter", "repeat"):
            for name, b in (dec.get("slots") or {}).items():
                add((b or {}).get("from"), t.loop_node or "", f"slots.{name}.initial" if t.kind == "enter"
                    else f"slots.{name}.feedback.{t.node}", t)
        elif t.kind == "exit":
            for port, b in (dec.get("results") or {}).items():
                add((b or {}).get("from"), t.loop_node or "", f"publish.{dec.get('reason')}.{port}", t)
    return used


def _derived(trs: list[WfTransition]) -> dict[str, dict[str, Any]]:
    """Data version id → the version it was copied from: a Loop slot's value of a round (its initial source, then the
    feedback of the repeat that began the round) and a result a Loop published on exit."""
    out: dict[str, dict[str, Any]] = {}
    for t in trs:
        dec = _loads(t.decision_json) or {}
        for b in [*(dec.get("slots") or {}).values(), *(dec.get("results") or {}).values()]:
            if isinstance(b, dict) and "version" in b and isinstance(b.get("from"), dict):
                out[b["version"]] = {k: b["from"][k] for k in ("data", "version") if k in b["from"]}
    return out


def _producer(r: WfData, derived: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if r.source == "input":
        return {"input": r.port}
    if r.source == "literal":
        return {"literal": True}
    return {"node": r.node, "port": r.port, "opId": r.op_id, "source": r.source,
            **({"from": derived[r.id]} if r.id in derived else {})}


def run_data(eng: Any, rid: str, viewer: str) -> dict[str, Any]:
    with eng.db.read() as s:
        run, d = _native_run(s, rid)
        rows = list(s.scalars(select(WfData).where(WfData.run_id == rid).order_by(WfData.seq)))
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
        invs = list(s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid).order_by(WfInvocation.created_at)))
    reg: NativeRegistry = eng.reg(d)
    vis = visibility(d, reg)
    used, derived = _uses(trs), _derived(trs)
    last = {r.data_id: r.id for r in rows}  # the newest version of each data node (the run's final value of it)
    out = []
    for r in rows:
        v = json.loads(r.value_json)
        whole = vis.get(r.data_id) == RESTRICTED
        digest, reduced = _digest(reg, v, r.type_name, viewer, r.sha256, whole)
        out.append({"id": r.id, "seq": r.seq, "data": r.data_id, "scope": r.scope or None, "iteration": r.iteration,
                    "type": r.type_name, "typeLabel": type_label(reg.types.get(r.type_name)), "sha256": digest,
                    "reduced": reduced, "source": r.source, "origin": r.origin, "valueRef": r.value_ref,
                    "producer": _producer(r, derived), "consumers": used.get(r.id, []), "current": last[r.data_id] == r.id,
                    "visibility": vis.get(r.data_id, RESTRICTED),
                    "restricted": [""] if whole else restricted_paths({"ref": r.type_name}, reg.types),
                    "value": seen(reg, v, r.type_name, viewer, whole), "created": iso(r.created_at)})
    resolved = json.loads(run.resolved_json)
    return {"run": rid, "viewer": viewer, "simulatedPrincipal": True, "visibilities": list(visibilities(reg, viewer)),
            "status": run.status, "exitReason": run.exit_reason,
            "identity": resolved.get("_identity"), "release": resolved.get("_release"), "bindings": resolved.get("_bindings"),
            "packages": resolved.get("_packages"),
            "graph": {"data": all_data(d), "producers": {k: ".".join(v) for k, v in producers_of(d).items()},
                      "consumers": {k: [".".join(x) for x in v] for k, v in consumers_of(d).items()}},
            "versions": out,
            "invocations": [{"id": i.id, "node": i.node, "iteration": i.iteration, "role": i.role, "skill": i.skill_ref,
                             "outcome": i.outcome, "input": _loads(i.input_json), "inputSha256": i.input_sha256,
                             "loader": _loads(i.loader_json)} for i in invs]}


TERMINAL = ("completed", "partial", "blocked", "failed")


def replay(eng: Any, rid: str, viewer: str, iteration: int | None = None, loop: str | None = None) -> dict[str, Any]:
    """One iteration of a run as it was committed: what ran, the route each node took, and for every input port the
    version that was read — or why there is none. Nothing newer than the iteration is ever substituted.

    A node is `ran`, `failed`, `skipped` (the iteration finished without it: an inactive path), `pending` (the run is
    still active and may reach it), `unreached` (the run stopped before it) or `later` (an outer node that ran after
    this iteration; the iteration that left the Loop is shown with what followed its exit). An input is `read`,
    `available` (committed, its consumer did not run), `skipped` (its producer is on an inactive path), `pending` (its
    producer has not run) or `absent` (nothing is bound or produced)."""
    with eng.db.read() as s:
        run, d = _native_run(s, rid)
        rows = list(s.scalars(select(WfData).where(WfData.run_id == rid).order_by(WfData.seq)))
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
    reg: NativeRegistry = eng.reg(d)
    vis, nodes, home, producers = visibility(d, reg), all_nodes(d), data_home(d), producers_of(d)
    loops = [p for p, n in nodes.items() if n.get("kind") == "loop"]
    lid = loop if loop is not None else (loops[0] if loops else None)
    if lid is not None and lid not in loops:
        raise ServiceError("NO_LOOP", f"the run's graph has no Loop {lid!r}", status=404)
    rounds = sorted({t.iteration for t in trs if lid and t.loop_node == lid and t.iteration > 0})
    it = iteration if iteration is not None else (rounds[-1] if rounds else 0)
    if it not in rounds and (it or rounds):
        raise ServiceError("NO_ITERATION", f"the run has no iteration {it}" + (f" of {lid}" if lid else "")
                           + (f" (it ran {', '.join(map(str, rounds))})" if rounds else ""), status=404)
    mine = [t for t in trs if it and t.loop_node == lid and t.iteration == it]
    ending = next((t for t in trs if it and t.loop_node == lid and (t.kind == "repeat" and t.iteration == it + 1
                                                                    or t.kind == "exit" and t.iteration == it)), None)
    # the iteration that left the Loop is shown with what followed the exit; an earlier one ends at its repeat
    last_seq = trs[-1].seq if trs else 0
    cut = last_seq if not it or (ending is not None and ending.kind == "exit") else max(
        [t.seq for t in mine] + ([ending.seq] if ending else []))
    active = run.status not in TERMINAL
    first_of: dict[str, int] = {}
    for t in trs:
        if t.op_id:
            first_of.setdefault(t.op_id, t.seq)
    by_id = {r.id: r for r in rows}
    derived = _derived(trs)

    def at(did: str) -> WfData | None:
        """The version of `did` this iteration sees: its own round's body value, or an outer value committed by then."""
        scope = home.get(did, "")
        got = [r for r in rows if r.data_id == did and (
            (r.scope == scope and r.iteration == it) if scope else (first_of.get(r.op_id or "", 1) <= cut))]
        return got[-1] if got and (not scope or scope == lid) else None

    def shown(r: WfData) -> dict[str, Any]:
        return {"data": r.data_id, "version": r.id, "iteration": r.iteration, "producer": _producer(r, derived),
                "value": seen(reg, json.loads(r.value_json), r.type_name, viewer, vis.get(r.data_id) == RESTRICTED)}

    state: dict[str, dict[str, Any]] = {}
    for path, n in nodes.items():
        inside = bool(lid) and path.startswith(f"{lid}/")
        local = path.rsplit("/", 1)[-1]
        pool = mine if inside else [t for t in trs if t.loop_node is None]
        done = [t for t in pool if t.node == local and t.kind in ("node", "end", "return")]
        failed = [t for t in pool if t.node == local and t.kind == "fail"]
        e: dict[str, Any] = {"kind": n.get("kind"), "outcome": None, "opId": None, "decision": None}
        if path == lid:
            entered = [t for t in trs if t.loop_node == lid and t.kind == "enter"]
            e["state"] = "ran" if entered and entered[0].seq <= cut else "pending" if active else "unreached"
            if ending is not None and ending.kind == "exit":
                e["outcome"] = ending.outcome
        elif done and (inside or done[-1].seq <= cut):
            t = done[-1]
            dec = _loads(t.decision_json) or {}
            if t.kind == "return":  # a call: its inputs were bound when it started, its outputs when it returned
                call = next((c for c in pool if c.kind == "call" and c.op_id == t.op_id), None)
                cd = _loads(call.decision_json) or {} if call is not None else {}
                dec = {**dec, "inputs": cd.get("inputs") or {},
                       "call": {"run": dec.get("child"), "workflow": cd.get("workflow"), "sha256": cd.get("sha256")}}
            e |= {"state": "ran", "outcome": t.outcome, "opId": t.op_id, "decision": dec}
        elif failed and (inside or failed[-1].seq <= cut):
            e |= {"state": "failed", "opId": failed[-1].op_id}
        elif done or failed:
            e["state"] = "later"
        elif inside and ending is not None or not inside and run.status in ("completed", "partial"):
            e["state"] = "skipped"
        else:
            e["state"] = "pending" if active else "unreached"
        state[path] = e

    def missing(did: str | None) -> dict[str, Any]:
        """Why an input has no version in this iteration."""
        if did is None:
            return {"data": None, "state": "absent"}
        r = at(did)
        if r is not None:
            return {**shown(r), "state": "available"}
        prod = producers.get(did)
        how = state.get(prod[0], {}).get("state") if prod else None
        # a node that ran without committing this port: its outcome's output set leaves it out (a Loop that is still
        # repeating has not published yet)
        gone = how is None or (how == "ran" and prod is not None and prod[0] != lid)
        return {"data": did, "state": "skipped" if how == "skipped" else "absent" if gone else "pending",
                **({"producer": ".".join(prod)} if prod else {})}

    out_nodes: dict[str, Any] = {}
    for path, n in nodes.items():
        e = state[path]
        dec = e.pop("decision") or {}
        ports: dict[str, str | None] = dict(n.get("in") or {})
        for case, m in (n.get("cases") or {}).items():
            ports |= {f"cases.{case}.{port}": did for port, did in m.items()}
        ins: dict[str, Any] = {}
        for port, did in ports.items():
            if e["state"] != "ran":
                ins[port] = missing(did)
                continue
            case, _, name = port.removeprefix("cases.").partition(".") if port.startswith("cases.") else ("", "", port)
            b = (dec.get("inputs") or {}).get(name) if not case or case == dec.get("case") else None
            if case and case != dec.get("case"):
                ins[port] = {"data": did, "state": "skipped", "case": dec.get("case")}  # the case that was not selected
            elif isinstance(b, dict) and b.get("version") in by_id:
                ins[port] = {**shown(by_id[b["version"]]), "state": "read"}
            else:
                ins[port] = {"data": did, "state": "absent"}
        outs = {port: shown(by_id[b["version"]]) for port, b in (dec.get("outputs") or {}).items()
                if isinstance(b, dict) and b.get("version") in by_id}
        out_nodes[path] = {**e, "inputs": ins, "outputs": outs,
                           **({"case": dec["case"]} if "case" in dec else {}), **({"arm": dec["arm"]} if "arm" in dec else {}),
                           **({"call": dec["call"]} if "call" in dec else {})}
    routes = []
    for t in trs:
        other_round = bool(it) and t.loop_node == lid and t.iteration != it and t is not ending
        if t.kind not in ("node", "repeat", "exit", "enter") or t.seq > cut or other_round:
            continue
        routes.append({"seq": t.seq, "kind": t.kind, "from": _path(t) if t.kind in ("node", "exit") else t.loop_node,
                       "outcome": t.outcome, "route": _loads(t.route_json), "iteration": t.iteration, "ends": t is ending})
    data = {}
    for did in all_data(d):
        r = at(did)
        data[did] = {**shown(r), "state": "committed"} if r is not None else missing(did) | {"data": did}
    start = next((t for t in trs if it and t.loop_node == lid and t.iteration == it and t.kind in ("enter", "repeat")), None)
    return {"run": rid, "viewer": viewer, "status": run.status, "exitReason": run.exit_reason, "revision": d["revision"],
            "loop": lid, "iteration": it, "iterations": rounds,
            "round": {"start": {"kind": start.kind, "at": start.node} if start else None,
                      "end": ({"kind": ending.kind, "reason": ending.outcome, "repeat": ending.node if ending.kind == "repeat" else None,
                               **{k: v for k, v in (_loads(ending.decision_json) or {}).items() if k in ("deniedRepeat", "limit")}}
                              if ending else None),
                      "complete": ending is not None} if it else None,
            "nodes": out_nodes, "routes": routes, "data": data}


def redact_run(eng: Any, out: dict[str, Any], viewer: str) -> dict[str, Any]:
    """A run's JSON (GET /workflows/runs/{id}) as `viewer` may see it: its inputs and returned outputs by their types,
    and without the engine's private recovery record of an accepted model reply."""
    d = out["definition"]
    reg: NativeRegistry = eng.reg(d)
    recs, ports, vis = all_data(d), inputs_of(d), visibility(d, reg)

    def show(did: str | None, v: Any) -> Any:
        if did is None or did not in recs:
            return v if full(reg, viewer) else placeholder()
        return seen(reg, v, recs[did]["type"], viewer, vis.get(did) == RESTRICTED)

    out["inputs"] = {k: show(ports.get(k), v) for k, v in (out.get("inputs") or {}).items()}
    res = out.get("output")
    if isinstance(res, dict) and isinstance(res.get("outputs"), dict):
        end = next((n for n in d["nodes"].values() if n.get("kind") == "end"), {})
        res["outputs"] = {p: show((end.get("out") or {}).get(p), v) for p, v in res["outputs"].items()}
    for o in out.get("operations") or []:
        if isinstance(o.get("external"), dict):
            o["external"].pop("reply", None)
    out["viewer"] = viewer
    return out


def redact_traces(eng: Any, d: dict[str, Any], traces: list[dict[str, Any]], viewer: str) -> list[dict[str, Any]]:
    """The model traces of a native run for `viewer`: a reply whose output ports hold restricted data is reduced by the
    port types (the requests hold only what the Agent was given, and the protected instructions by digest)."""
    reg: NativeRegistry = eng.reg(d)
    if full(reg, viewer):
        return traces
    nodes = all_nodes(d)
    for t in traces:
        h = reg.handlers.get((nodes.get(t.get("node") or "") or {}).get("handler", ""))
        for r in t.get("replies") or []:
            if not isinstance(r, dict) or not isinstance(r.get("data"), dict):
                continue
            r["data"] = {p: (redact(v, {"ref": h.outputs[p].type}, reg.types, "author") if h is not None and p in h.outputs
                             else placeholder()) for p, v in r["data"].items()}
    return traces


def read_artifact(eng: Any, rid: str, ref: str, version: int, viewer: str) -> dict[str, Any]:
    """The bytes of an artifact a run's data references: checked against the principal at use and against the run's
    own data (a reference it never bound is not resolvable through it). A principal who may not read artifacts gets
    the same refusal whatever they ask for."""
    with eng.db.read() as s:
        run, d = _native_run(s, rid)
        rows = list(s.scalars(select(WfData).where(WfData.run_id == rid)))
    reg: NativeRegistry = eng.reg(d)
    denied = ServiceError("ACCESS_DENIED", f"{viewer} may not read artifacts of this run", status=403)
    if reg.artifacts is None:
        if not full(reg, viewer):
            raise denied
        raise ServiceError("NO_ARTIFACT", f"the run binds no artifact {ref}@{version}", status=404)
    try:
        meta = reg.artifacts.metadata(ref, version, visibilities(reg, viewer))
        data = reg.artifacts.read(ref, version, visibilities(reg, viewer))
    except Denied:
        raise denied
    except KeyError:
        meta = data = None
    bound = [a for r in rows for a in _artifacts(json.loads(r.value_json), {"ref": r.type_name}, reg)]
    hit = next((a for a in bound if a.get("ref") == ref and a.get("version") == version), None)
    if hit is None or meta is None or data is None:
        raise ServiceError("NO_ARTIFACT", f"the run binds no artifact {ref}@{version}", status=404)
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
    elif k == "map" and isinstance(v, dict):
        for x in v.values():
            out += _artifacts(x, r["value"], reg)
    return out


# --------------------------------------------------------------------------- Mapping: preview and commit binding
def _consumer(reg: NativeRegistry, d: dict[str, Any], consumer: str) -> tuple[str, NativeHandler]:
    proj = projection_for(reg, d, consumer)
    if proj is None:
        raise ServiceError("NO_PROJECTION", f"no registered projection serves {consumer} in {reg.release}")
    return proj


def _source(reg: NativeRegistry, d: dict[str, Any], pn: str, h: NativeHandler) -> tuple[str | None, str | None, str | None]:
    """The projection node's source: (data id, type name, run input name when the source is a run input)."""
    n = all_nodes(d)[pn]
    port = next(iter(h.inputs), None)
    did = (n.get("in") or {}).get(port) if port else None
    rec = all_data(d).get(did) if did else None
    return did, rec["type"] if rec else None, rec.get("input") if rec else None


def _collections(reg: NativeRegistry, type_name: str | None, only: list[str] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """The keyed-collection fields of a record type (those in `only`, when given): (field id, resolved collection)."""
    try:
        t = resolve({"ref": type_name}, reg.types) if type_name else {}
    except KeyError:
        return []
    out = []
    for f in t.get("fields") or []:
        try:
            ft = resolve(f["type"], reg.types)
        except KeyError:
            continue
        if ft.get("kind") == "collection" and (only is None or f["id"] in only) and f.get("visibility", "public") == "public":
            out.append((f["id"], ft))
    return out


def _samples(eng: Any, d: dict[str, Any], name: str | None) -> list[Any]:
    """The values this host has of the run input `name`: its stored versions (newest first), then the fixtures."""
    from . import catalogue

    if not name:
        return []
    with eng.db.read() as s:
        rows = list(s.scalars(select(WfValue).where(WfValue.wf_id == d["id"], WfValue.name == name)
                              .order_by(WfValue.version.desc())))
    out = [json.loads(r.value_json) for r in rows]
    for fx in catalogue.for_workflow(d["id"]):
        v = catalogue.inputs_for(fx).get(name)
        if v is not None:
            out.append(v)
    return out


def mapping(eng: Any, d: dict[str, Any]) -> dict[str, Any]:
    """Each consumer's selection (independent per consumer) and what its source offers: the fields of the source type
    and, for the collection it selects rows of, the row ids this host has seen (`candidates`)."""
    reg: NativeRegistry = eng.reg(d)
    recs = all_data(d)
    out = []
    for path, n, _ in walk(d):
        for port, did in (n.get("in") or {}).items():
            consumer = f"{path}.{port}"
            proj = projection_for(reg, d, consumer)
            if proj is None:  # bound directly: there is no selection to edit
                out.append({"consumer": consumer, "data": did, "type": (recs.get(did) or {}).get("type"), "projection": None})
                continue
            pn, h = proj
            src_did, src_t, src_input = _source(reg, d, pn, h)
            try:
                src = resolve({"ref": src_t}, reg.types) if src_t else {}
            except KeyError:
                src = {}
            fields = [{"id": f["id"], "type": type_label(f["type"]), "visibility": f.get("visibility", "public"),
                       "required": f.get("required", False), "included": f["id"] in h.config["include"]}
                      for f in src.get("fields") or []]
            e: dict[str, Any] = {"consumer": consumer, "data": did, "type": recs[did]["type"], "projection": pn,
                                 "handler": h.name, "source": src_did, "sourceType": src_t, "sourceInput": src_input,
                                 "fields": fields, **copy.deepcopy(h.config)}
            cols = _collections(reg, src_t, h.config["include"])
            if cols:
                fid, ct = cols[0]
                cands = list(h.config["requiredIds"])
                item = resolve(ct["item"], reg.types)
                kf = field_of(item, ct["key"]) if item.get("kind") == "record" else None
                if kf is not None and kf.get("visibility", "public") == "public":
                    for v in _samples(eng, d, src_input):
                        for row in (v.get(fid) if isinstance(v, dict) else None) or []:
                            k = row.get(ct["key"]) if isinstance(row, dict) else None
                            if isinstance(k, str) and k not in cands:
                                cands.append(k)
                e |= {"collection": fid, "key": ct["key"], "candidates": cands}
            out.append(e)
    return {"release": reg.release, "family": reg.family, "consumers": out}


def preview_source(eng: Any, d: dict[str, Any], consumer: str, viewer: str, value: Any = None,
                   value_id: str | None = None) -> Any:
    """The source value a Mapping preview projects: the stored version `value_id` of the source input, a value typed in
    the editor (an author's holds no restricted field of its own: those come from `value_id` when given), or the
    newest value this host has of that input."""
    reg: NativeRegistry = eng.reg(d)
    pn, h = _consumer(reg, d, consumer)
    _, src_t, src_input = _source(reg, d, pn, h)
    base = None
    if value_id:
        r = get_value(eng, value_id)
        if r.wf_id != d["id"] or not src_input or r.name != src_input:
            raise ServiceError("BAD_VALUE", f"{value_id} is not a stored version of the source of {consumer}")
        base = json.loads(r.value_json)
    if value is not None:
        if full(reg, viewer) or src_t is None:
            return value
        _no_hidden_edit(reg, value, src_t, viewer)
        return unredact(value, base, {"ref": src_t}, reg.types)
    if base is not None:
        return base
    got = _samples(eng, d, src_input)
    if not got:
        raise ServiceError("NO_VALUE", f"there is no value of {src_input or 'the source'} to preview: save an input or an example")
    return got[0]


def preview(eng: Any, d: dict[str, Any], consumer: str, value: Any, selection: list[str] | None = None,
            include: list[str] | None = None, viewer: str = "author") -> dict[str, Any]:
    """The projected value `consumer` would receive from `value`: computed by the release's projection function, the
    one dispatch runs (a selection is the projection config with other requiredIds / include)."""
    reg: NativeRegistry = eng.reg(d)
    pn, h = _consumer(reg, d, consumer)
    cfg = copy.deepcopy(h.config)
    if selection is not None:
        cfg["requiredIds"] = list(selection)
    if include is not None:
        cfg["include"] = list(include)
    if h.preview is None:
        raise ServiceError("NO_PREVIEW", f"{h.name} has no preview")
    projected, diags = h.preview(reg, value, cfg)
    _, src_t, _ = _source(reg, d, pn, h)
    if not full(reg, viewer) and src_t:  # nothing about a field the viewer cannot see
        hidden = restricted_paths({"ref": src_t}, reg.types)
        diags = [x for x in diags if not under(x.get("path", ""), hidden) or x.get("code") == "not_projectable"]
    out_t = next(iter(h.outputs.values())).type
    rows = [r for fid, _ in _collections(reg, out_t) for r in ((projected or {}).get(fid) or []) if isinstance(r, dict)]
    return {"consumer": consumer, "release": reg.release, "config": cfg,
            "value": None if projected is None else seen(reg, projected, out_t, viewer), "diagnostics": diags,
            "fieldCount": len(projected or {}), "itemCount": len(rows),
            "units": sorted({r["unit"] for r in rows if isinstance(r.get("unit"), str)}), "ok": not diags}


def commit_binding(eng: Any, d: dict[str, Any], consumer: str, selection: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A new definition whose consumer binding is `selection`: bound to the registered release of the same family whose
    manifest equals the current one except that projection's requiredIds (this host does not mint releases). The
    change is marked `unchanged` when the consumer already selects exactly that."""
    reg: NativeRegistry = eng.reg(d)
    _, h = _consumer(reg, d, consumer)
    if list(selection) == list(h.config["requiredIds"]):
        cur = {"release": reg.release, "digest": reg.digest, "requiredIds": list(selection)}
        return d, {"consumer": consumer, "from": cur, "to": cur, "unchanged": True}
    want = _strip(reg.manifest(), h.name)
    blocked: list[dict[str, Any]] = []
    for name, other in sorted(eng.releases.items()):
        if not getattr(other, "native", False) or other.family != reg.family or name == reg.release:
            continue
        oh = other.handlers.get(h.name)
        if oh is None or list(oh.config.get("requiredIds") or []) != list(selection):
            continue
        if _strip(other.manifest(), h.name) != want:
            blocked += release_type_problems(reg, other, d)
            continue
        nd = copy.deepcopy(d)
        nd["registry"] = name
        change = {"consumer": consumer, "from": {"release": reg.release, "digest": reg.digest,
                                                 "requiredIds": list(h.config["requiredIds"])},
                  "to": {"release": name, "digest": other.digest, "requiredIds": list(selection)}}
        return nd, change
    if blocked:
        raise ServiceError("INCOMPATIBLE_RELEASE", f"the release that projects {consumer} with requiredIds {selection} "
                                                   f"changes a type this graph uses incompatibly: {blocked[0]['message']}",
                           blocked, status=409)
    raise ServiceError("NO_RELEASE", f"no registered {reg.family} release projects {consumer} with requiredIds "
                                     f"{selection}: this host binds reviewed releases only",
                       [{"path": f"bindings.{consumer}", "code": "no_release",
                         "message": f"registered: {', '.join(k for k, r in eng.releases.items() if getattr(r, 'family', None) == reg.family)}"}])


def _strip(m: dict[str, Any], handler: str) -> dict[str, Any]:
    m = copy.deepcopy(m)
    m.pop("release", None)
    m["handlers"][handler]["config"].pop("requiredIds", None)
    return m


# --------------------------------------------------------------------------- exposing one row to another consumer
def _fresh(base: str, taken: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    if not base or not base[0].isalpha():
        base = "x" + base
    base = base[:48]
    name, i = base, 2
    while name in taken:
        name, i = f"{base}_{i}", i + 1
    taken.add(name)
    return name


def expose(eng: Any, d: dict[str, Any], source: str, field: str, row: str, consumer: str) -> dict[str, Any]:
    """Wire one row of the collection `field` of the data node `source` to the input port `consumer` ("node.port").

    The graph gets a visible registered projection task (never a hidden step, never one port per row): a literal data
    record holding the row id, the task reading the source and that id, and a named, typed output bound to the
    consumer. The task runs immediately before the consumer. Access is checked first: only a public field whose rows
    hold no restricted data can be exposed, and the consumer port must have the projected type."""
    reg: NativeRegistry = eng.reg(d)
    recs = all_data(d)
    if source not in recs:
        raise ServiceError("NO_DATA", f"{source!r} is not a data node of {d['id']}")
    src_t = recs[source]["type"]
    try:
        rt = resolve({"ref": src_t}, reg.types)
    except KeyError:
        rt = {}
    f = field_of(rt, field) if rt.get("kind") == "record" else None
    if f is None:
        raise ServiceError("NO_FIELD", f"{field!r} is not a field of {src_t}")
    ft = resolve(f["type"], reg.types) if f.get("visibility", "public") == "public" else {}
    if f.get("visibility", "public") != "public" or (ft.get("kind") == "collection" and restricted_paths(ft["item"], reg.types)):
        raise ServiceError("ACCESS_DENIED", f"{source}.{field} is restricted: it cannot be exposed to another consumer",
                           [{"path": f"data.{source}.{field}", "code": "restricted_transfer",
                             "message": "only a public field whose rows hold no restricted data can be exposed"}], status=403)
    if ft.get("kind") != "collection":
        raise ServiceError("NOT_EXPOSABLE", f"{source}.{field} is not a keyed collection")
    node_path, _, port = consumer.rpartition(".")
    nodes = all_nodes(d)
    cn = nodes.get(node_path)
    ch = reg.handlers.get((cn or {}).get("handler", ""))
    if cn is None or ch is None or port not in ch.inputs:
        raise ServiceError("NO_CONSUMER", f"{consumer!r} is not an input port of a node of {d['id']}")
    pick = next((h for h in reg.handlers.values() if (h.config.get("expose") or {}).get("collection") == field
                 and h.inputs.get(h.config["expose"]["source"], None) is not None
                 and h.inputs[h.config["expose"]["source"]].type == src_t), None)
    if pick is None:
        raise ServiceError("NO_PROJECTION", f"{reg.release} registers no projection task that exposes a row of {src_t}.{field}")
    cfg = pick.config["expose"]
    out_port = next(iter(pick.outputs))
    if pick.outputs[out_port].type != ch.inputs[port].type:
        raise ServiceError("TYPE_MISMATCH", f"{consumer} takes {ch.inputs[port].type}; a row of {source}.{field} is "
                                            f"{pick.outputs[out_port].type}",
                           [{"path": f"nodes.{node_path}.in.{port}", "code": "type_mismatch",
                             "message": f"expected {ch.inputs[port].type}, the projection produces {pick.outputs[out_port].type}"}])
    nd = copy.deepcopy(d)
    lid, _, nid = node_path.rpartition("/")
    scope = nd["nodes"][lid]["nodes"] if lid else nd["nodes"]
    taken = set(recs) | set(nodes) | {p.rpartition("/")[2] for p in nodes}
    lit, res, pn = _fresh(f"{row}_id", taken), _fresh(f"{row}_{out_port}", taken), _fresh(f"pick_{row}", taken)
    nd["data"][lit] = {"type": pick.inputs[cfg["selector"]].type, "literal": row}
    (nd["nodes"][lid]["data"] if lid else nd["data"])[res] = {"type": pick.outputs[out_port].type}
    scope[pn] = {"kind": pick.kind, "handler": pick.name, "in": {cfg["source"]: source, cfg["selector"]: lit},
                 "out": {out_port: res}, "next": {oc: {"node": nid} for oc in pick.outcomes}}
    scope[nid].setdefault("in", {})[port] = res
    for other_id, other in scope.items():  # everything that arrived at the consumer now arrives at the projection first
        if other_id == pn:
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
            fb = s.get("feedback") or {}
            if nid in fb:
                fb[pn] = fb.pop(nid)
    p = validate(nd, eng.releases, eng.resolver)
    if p.errors:
        raise ServiceError("INVALID_EXPOSE", f"exposing {source}.{field}[{row}] to {consumer}: {p.errors[0]['message']}", p.errors)
    return {"definition": nd, "added": {"node": f"{lid}/{pn}" if lid else pn, "handler": pick.name, "literal": lit,
                                        "data": res, "consumer": consumer, "row": row}}


# --------------------------------------------------------------------------- versioned inputs and examples
def _value_json(r: WfValue, reg: NativeRegistry, viewer: str) -> dict[str, Any]:
    v = json.loads(r.value_json)
    digest, reduced = _digest(reg, v, r.type_name, viewer, r.sha256)
    return {"id": r.id, "name": r.name, "version": r.version, "type": r.type_name, "sha256": digest, "reduced": reduced,
            "origin": r.origin, "base": r.base_id, "sourceRun": r.source_run, "sourceData": r.source_data, "reason": r.reason,
            "created": iso(r.created_at), "value": seen(reg, v, r.type_name, viewer),
            "liveEligible": r.origin != "simulation"}


def list_values(eng: Any, d: dict[str, Any], viewer: str) -> dict[str, Any]:
    reg: NativeRegistry = eng.reg(d)
    with eng.db.read() as s:
        rows = list(s.scalars(select(WfValue).where(WfValue.wf_id == d["id"]).order_by(WfValue.name, WfValue.version)))
    ports = inputs_of(d)
    return {"workflow": d["id"], "revision": d["revision"], "viewer": viewer,
            "inputs": [{"name": k, "data": v, "type": d["data"][v]["type"], "restricted": reg.restricted(d["data"][v]["type"])}
                       for k, v in ports.items()],
            # a stored version of an input another revision had, or of another type, is kept but not offered here
            "values": [_value_json(r, reg, viewer) for r in rows if r.name in ports and r.type_name in reg.types]}


def get_value(eng: Any, vid: str) -> WfValue:
    with eng.db.read() as s:
        r = s.get(WfValue, vid)
        if r is None:
            raise ServiceError("NO_VALUE", f"no stored value {vid}", status=404)
        return r


def value_json(eng: Any, d: dict[str, Any], vid: str, viewer: str) -> dict[str, Any]:
    return _value_json(get_value(eng, vid), eng.reg(d), viewer)


def _no_hidden_edit(reg: NativeRegistry, value: Any, type_name: str, viewer: str) -> None:
    """An author's value may hold, at a restricted path, only the placeholder they were shown (or nothing). Anything
    else is refused whatever it is — also the very value the field has, so the answer says nothing about it."""
    hidden = [p for p in restricted_paths({"ref": type_name}, reg.types)
              if any(not is_placeholder(x) for x in get_path(value, p))]
    if hidden:
        raise ServiceError("ACCESS_DENIED", f"{viewer} may not set the restricted field(s) "
                                            f"{', '.join(p or 'the whole value' for p in hidden)}", status=403)


def save_value(eng: Any, d: dict[str, Any], name: str, value: Any, *, origin: str, viewer: str, base: str | None = None,
               reason: str | None = None, source_run: str | None = None, source_data: str | None = None,
               host: bool = False) -> dict[str, Any]:
    """A new immutable version of the run input `name`. An author's edit keeps every restricted field of what it
    derives from (its base version, else the observed data version) exactly as it was: they cannot see it, so they
    can neither change nor drop it. `host`: the value is the host's own shipped data (a fixture import), stored as it
    is. Validated first: nothing partial is stored."""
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
        if base_row.wf_id != d["id"] or base_row.name != name or base_row.type_name != t:
            raise ServiceError("BAD_BASE", f"{base} is not a version of {d['id']}.{name}")
    src_row = None
    simulated = base_row is not None and base_row.origin == "simulation"
    if source_data or source_run:
        with eng.db.read() as s:
            src_row = s.get(WfData, source_data) if source_data else None
            run_id = src_row.run_id if src_row is not None else source_run
            run = s.get(WfRun, run_id) if run_id else None
        if (src_row is None or run is None or run.wf_id != d["id"] or src_row.type_name != t
                or (source_run and src_row.run_id != source_run)):
            raise ServiceError("BAD_SOURCE", f"the source is not a {t} data version of a run of {d['id']} "
                                             f"(a copy or a correction names the observed data version: sourceData)")
        rd = json.loads(run.definition_json)
        if not full(reg, viewer) and visibility(rd, eng.reg(rd)).get(src_row.data_id) == RESTRICTED:
            raise ServiceError("ACCESS_DENIED", f"{viewer} may not copy {src_row.data_id}: it is restricted", status=403)
        source_run = src_row.run_id
        simulated = simulated or src_row.origin == "simulation"
    if origin in ("simulation", "correction") and src_row is None and base_row is None:
        raise ServiceError("NO_SOURCE", f"a {origin} names the observed value it derives from")
    if origin == "correction" and not (reason or "").strip():
        raise ServiceError("NO_REASON", "a correction needs a reason")
    if simulated and origin != "simulation":
        raise ServiceError("SIMULATION_SOURCE", "a value derived from a simulation copy stays a simulation (it never "
                                                "becomes an input, an example or a correction)")
    if not full(reg, viewer) and not host:
        _no_hidden_edit(reg, value, t, viewer)
        prior = json.loads(base_row.value_json) if base_row else json.loads(src_row.value_json) if src_row else None
        value = unredact(value, prior, {"ref": t}, reg.types)
    problems = check(value, {"ref": t}, reg.types, name)
    if not problems:
        value, problems = bind_artifacts(reg, value, {"ref": t}, name)
    if problems:
        if not full(reg, viewer):
            hidden = [f"{name}.{p}" if p else name for p in restricted_paths({"ref": t}, reg.types)]
            problems = [x for x in problems if not under(x["path"], hidden)] or [
                {"path": name, "code": "invalid_value", "message": "the value is not valid"}]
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


def delete_values(s: Any, wf_id: str) -> None:
    """The stored inputs and examples of a deleted workflow go with it (runs keep their own data versions)."""
    for r in s.scalars(select(WfValue).where(WfValue.wf_id == wf_id)):
        s.delete(r)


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
def _draft_type(draft: Any, reg: NativeRegistry) -> dict[str, Any]:
    """The draft as a record type, or INVALID_DRAFT naming what is wrong with it."""
    def bad(path: str, message: str) -> ServiceError:
        return ServiceError("INVALID_DRAFT", f"{path}: {message}", [{"path": path, "code": "invalid_draft", "message": message}])

    if not isinstance(draft, dict) or draft.get("kind") != "record":
        raise ServiceError("NOT_RECORD", "the schema-draft preview compares record types")
    fields = draft.get("fields")
    if not isinstance(fields, list):
        raise bad("fields", "a record type lists its fields")
    seen_ids: set[str] = set()
    for i, f in enumerate(fields):
        p = f"fields[{i}]"
        if not isinstance(f, dict) or not isinstance(f.get("id"), str) or not f["id"]:
            raise bad(p, "a field is an object with a string id")
        if f["id"] in seen_ids:
            raise bad(p, f"the field {f['id']!r} is declared twice")
        seen_ids.add(f["id"])
        if set(f) - {"id", "type", "required", "nullable", "visibility", "label"}:
            raise bad(p, f"unknown keys {sorted(set(f) - {'id', 'type', 'required', 'nullable', 'visibility', 'label'})}")
        for k in ("required", "nullable"):
            if k in f and not isinstance(f[k], bool):
                raise bad(f"{p}.{k}", "true or false")
        if f.get("visibility", "public") not in ("public", RESTRICTED):
            raise bad(f"{p}.visibility", f"public or {RESTRICTED}")
        _draft_field_type(f.get("type"), reg, f"{p}.type", bad)
    return {"kind": "record", "fields": fields}


def _draft_field_type(t: Any, reg: NativeRegistry, p: str, bad: Any, depth: int = 0) -> None:
    if not isinstance(t, dict) or depth > 8:
        raise bad(p, "a type is an object {kind, …} or {ref}")
    if "ref" in t:
        if not isinstance(t["ref"], str) or t["ref"] not in reg.types:
            raise bad(p, "ref names a type of the release")
        return
    k = t.get("kind")
    if k == "scalar":
        if t.get("base") not in ("positiveInteger", "integer", "finiteNumber", "string", "boolean"):
            raise bad(f"{p}.base", "one of positiveInteger, integer, finiteNumber, string, boolean")
        if "unit" in t and not isinstance(t["unit"], str):
            raise bad(f"{p}.unit", "a unit is a string")
    elif k == "enum":
        if not isinstance(t.get("values"), list) or not t["values"] or not all(isinstance(x, str) for x in t["values"]):
            raise bad(f"{p}.values", "a non-empty list of strings")
    elif k in ("collection", "list"):
        _draft_field_type(t.get("item"), reg, f"{p}.item", bad, depth + 1)
        if k == "collection" and not isinstance(t.get("key"), str):
            raise bad(f"{p}.key", "a collection names its key field")
    elif k == "map":
        _draft_field_type(t.get("value"), reg, f"{p}.value", bad, depth + 1)
    elif k == "record":
        if not isinstance(t.get("fields"), list):
            raise bad(f"{p}.fields", "a record type lists its fields")
        for i, f in enumerate(t["fields"]):
            if not isinstance(f, dict) or not isinstance(f.get("id"), str):
                raise bad(f"{p}.fields[{i}]", "a field is an object with a string id")
            _draft_field_type(f.get("type"), reg, f"{p}.fields[{i}].type", bad, depth + 1)
    elif k in ("document", "artifact"):
        pass
    else:
        raise bad(f"{p}.kind", "one of scalar, enum, record, collection, list, map, document, artifact")


def record_changes(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """The field changes from record type `old` to `new`, each classified as compatible or breaking."""
    changes: list[dict[str, Any]] = []
    of = {f["id"]: f for f in old["fields"]}
    nf = {f["id"]: f for f in new["fields"]}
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
    return changes


def affected_ports(reg: NativeRegistry, d: dict[str, Any], type_name: str, old: dict[str, Any],
                   breaking: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ports of `d` that carry `type_name`, or a record sharing a breaking field of it."""
    if not breaking:
        return []
    of = {f["id"]: f for f in old["fields"]}
    names = {type_name} | {n for n, t in reg.types.items() if t.get("kind") == "record" and n != type_name
                           and any(field_of(t, c["field"]) == of.get(c["field"]) for c in breaking if c["field"] in of)}
    recs = all_data(d)
    affected: list[dict[str, Any]] = []
    for path, n, _ in walk(d):
        for side in ("in", "out"):
            for port, did in (n.get(side) or {}).items():
                if recs.get(did, {}).get("type") in names:
                    dp = "nodes." + path.replace("/", ".nodes.")
                    affected.append({"node": path, "port": port, "side": side, "data": did, "type": recs[did]["type"],
                                     "path": f"{dp}.{side}.{port}"})
    return affected


def release_type_problems(old: NativeRegistry, new: NativeRegistry, d: dict[str, Any]) -> list[dict[str, Any]]:
    """Adopting release `new` for graph `d` (bound to `old`): one problem per port whose record type changes
    incompatibly between the two releases (a changed unit, type, a new required field …); empty when compatible."""
    out: list[dict[str, Any]] = []
    for name in sorted(old.types):
        a, b = old.types.get(name), new.types.get(name)
        if not isinstance(a, dict) or a.get("kind") != "record" or b == a:
            continue
        if not isinstance(b, dict) or b.get("kind") != "record":
            breaking = [{"field": "", "change": "removed", "compatible": False,
                         "message": f"{new.release} has no record type {name}"}]
        else:
            breaking = [c for c in record_changes(resolve({"ref": name}, old.types), resolve({"ref": name}, new.types))
                        if not c["compatible"]]
        why = "; ".join(c["message"] for c in breaking)
        for port in affected_ports(old, d, name, resolve({"ref": name}, old.types), breaking):
            out.append({"path": port["path"], "code": "incompatible_type",
                        "message": f"{name} in {new.release}: {why} ({old.release} stays pinned by prior callers)",
                        "type": name, "changes": breaking})
    return out


def type_draft(eng: Any, d: dict[str, Any], type_name: str, draft: Any, viewer: str = "author") -> dict[str, Any]:
    """The changes of a draft record type against the release's, each classified, and the ports a breaking change
    affects. A compatible draft still needs a new reviewed release to be adopted; an incompatible one blocks
    adoption for every consumer it names (prior callers stay pinned to their release). The saved examples are checked
    as `viewer` sees them: what is hidden from them is neither checked nor reported."""
    reg: NativeRegistry = eng.reg(d)
    if type_name not in reg.types:
        raise ServiceError("UNKNOWN_TYPE", f"{type_name!r} is not a type of {reg.release}")
    old = resolve({"ref": type_name}, reg.types)
    if old.get("kind") != "record":
        raise ServiceError("NOT_RECORD", "the schema-draft preview compares record types")
    new = _draft_type(draft, reg)
    changes = record_changes(old, new)
    breaking = [c for c in changes if not c["compatible"]]
    affected = affected_ports(reg, d, type_name, old, breaking)
    examples = []
    hidden = restricted_paths({"ref": type_name}, reg.types)
    with eng.db.read() as s:
        rows = list(s.scalars(select(WfValue).where(WfValue.wf_id == d["id"], WfValue.type_name == type_name)
                              .order_by(WfValue.name, WfValue.version)))
    for r in rows:
        bad = check(seen(reg, json.loads(r.value_json), type_name, viewer), new, reg.types)
        if not full(reg, viewer):
            bad = [x for x in bad if not under(x["path"], hidden)]
        examples.append({"id": r.id, "name": r.name, "version": r.version, "valid": not bad, "problems": bad[:5]})
    return {"type": type_name, "release": reg.release, "viewer": viewer, "changes": changes, "compatible": not breaking,
            "adoptable": False, "affected": affected, "examples": examples,
            "adoption": ("blocked: " + "; ".join(c["message"] for c in breaking)) if breaking else
                        "compatible: adopting it needs a new reviewed registry release (this host does not mint releases); "
                        "prior callers stay pinned to " + reg.release}


# --------------------------------------------------------------------------- History: compare by stable ID
def _same(a: Any, b: Any) -> bool:
    """Value equality that keeps null, false, zero and the empty values apart (and 76 equal to 76.0)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return False
    return a == b


def diff(a: Any, b: Any, t: Any, types: dict[str, Any], path: str = "") -> list[dict[str, Any]]:
    """Added, removed and changed values between two values of one type: record fields by name, collection rows by
    key, map entries by key and a document by its media type and text."""
    try:
        r = resolve(t, types) if t is not None else {}
    except KeyError:
        r = {}
    k = r.get("kind")
    if _same(a, b):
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
    if k in (None, "map", "document") and isinstance(a, dict) and isinstance(b, dict):
        # a map, a document ({mediaType, text}) and an untyped object (a binding's config): key by key
        vt = r.get("value") if k == "map" else None
        out = []
        for key in list(a) + [x for x in b if x not in a]:
            p = (f"{path}{{{key}}}" if k == "map" else f"{path}.{key}" if path else key)
            if key not in b:
                out.append({"path": p, "change": "removed", "a": a[key]})
            elif key not in a:
                out.append({"path": p, "change": "added", "b": b[key]})
            else:
                out += diff(a[key], b[key], vt, types, p)
        return out
    if k == "collection" and isinstance(a, list) and isinstance(b, list) and all(
            isinstance(x, dict) and isinstance(x.get(r["key"]), str) for x in a + b):
        key = r["key"]
        ka = {x[key]: x for x in a}
        kb = {x[key]: x for x in b}
        out = []
        for kv in list(ka) + [x for x in kb if x not in ka]:
            p = f"{path}[{key}={kv}]"
            if kv not in kb:
                out.append({"path": p, "change": "removed", "a": ka[kv]})
            elif kv not in ka:
                out.append({"path": p, "change": "added", "b": kb[kv]})
            else:
                out += diff(ka[kv], kb[kv], r["item"], types, p)
        if not out and [x[key] for x in a] != [x[key] for x in b]:
            out.append({"path": path, "change": "order", "a": [x[key] for x in a], "b": [x[key] for x in b]})
        return out
    return [{"path": path, "change": "changed", "a": a, "b": b}]


def type_changes(x: Any, y: Any, ta: dict[str, Any], tb: dict[str, Any], path: str = "") -> list[dict[str, Any]]:
    """How the type `y` (named in `tb`) differs from `x` (in `ta`), matched by stable id: a record field by its id
    (an added or removed field, a renamed label, a changed unit or kind), a collection item, a map value."""
    try:
        rx, ry = resolve(x, ta), resolve(y, tb)
    except KeyError:
        return [] if x == y else [{"path": path, "change": "type", "a": type_label(x), "b": type_label(y)}]
    if rx.get("kind") != ry.get("kind") or (rx.get("kind") == "scalar" and rx.get("base") != ry.get("base")):
        return [{"path": path, "change": "type", "a": type_label(x), "b": type_label(y)}]
    k, out = rx.get("kind"), []
    if k == "scalar" and rx.get("unit") != ry.get("unit"):
        out.append({"path": path, "change": "unit", "a": rx.get("unit"), "b": ry.get("unit")})
    elif k == "enum" and rx.get("values") != ry.get("values"):
        out.append({"path": path, "change": "values", "a": rx.get("values"), "b": ry.get("values")})
    elif k == "record":
        fa, fb = {f["id"]: f for f in rx.get("fields") or []}, {f["id"]: f for f in ry.get("fields") or []}
        for fid in [*fa, *(f for f in fb if f not in fa)]:
            fp = f"{path}.{fid}" if path else fid
            f, g = fa.get(fid), fb.get(fid)
            if f is None or g is None:
                out.append({"path": fp, "change": "added" if f is None else "removed"})
                continue
            if f.get("label") != g.get("label"):
                out.append({"path": fp, "change": "label", "a": f.get("label"), "b": g.get("label")})
            out += type_changes(f.get("type"), g.get("type"), ta, tb, fp)
    elif k in ("collection", "list"):
        out += type_changes(rx.get("item"), ry.get("item"), ta, tb, f"{path}[]")
    elif k == "map":
        out += type_changes(rx.get("value"), ry.get("value"), ta, tb, f"{path}{{}}")
    return out


def _activations(trs: list[Any]) -> dict[tuple[str, int, str], dict[str, Any]]:
    """(loop, round, node) → how that activation ended: its last outcome and route and its attempts."""
    out: dict[tuple[str, int, str], dict[str, Any]] = {}
    for t in trs:
        if not t.node or t.kind in ("start", "enter", "repeat", "exit"):
            continue
        e = out.setdefault((t.loop_node or "", t.iteration or 0, t.node), {"outcome": None, "route": None,
                                                                             "attempts": 0})
        e["attempts"] = max(e["attempts"], t.attempt or 0)
        if t.outcome is not None:
            e["outcome"], e["route"] = t.outcome, json.loads(t.route_json) if t.route_json else None
    return out


def _round_versions(d: dict[str, Any], sel: dict[str, Any] | None) -> dict[tuple[str, int, str], dict[str, Any]]:
    out: dict[tuple[str, int, str], dict[str, Any]] = {}
    for v in d["versions"]:
        if sel is not None and (v["scope"] != sel.get("loop") or v["iteration"] != sel.get("round")):
            continue
        out[("", 0, v["data"]) if sel is not None else (v["scope"] or "", v["iteration"] or 0, v["data"])] = v
    return out


def _value_changes(x: dict[str, Any], y: dict[str, Any], ta: dict[str, Any], tb: dict[str, Any]
                   ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(value changes, type changes) between two versions: values compare by the first run's type unless the units
    or kinds differ, which makes them incomparable (one change of that kind, never a silent conversion)."""
    tc = type_changes({"ref": x["type"]}, {"ref": y["type"]}, ta, tb) if (x["type"] != y["type"] or ta is not tb) \
        else []
    hard = [c for c in tc if c["change"] in ("type", "unit")]
    if any(c["path"] == "" for c in hard):
        return hard[:1], tc
    return [*diff(x["value"], y["value"], {"ref": x["type"]}, ta), *(c for c in hard)], tc


def compare_runs(eng: Any, a: str, b: str, viewer: str, rounds: tuple[dict[str, Any], dict[str, Any]] | None = None,
                 *, detail: bool = False) -> dict[str, Any]:
    """Two native runs by stable ID, as `viewer` sees them: two values are the same when what the viewer may see of
    them is (a difference only in hidden content is not reported, nor is a different spelling of one number).

    With `detail` (implied by `rounds`; the Workflows view's response has none of it), beyond the final values:
    the added or removed value, the type changes of a version (`typeChanges`), and every version by (Loop, Round, data id) (`rounds`; with `rounds=(selA, selB)`, one local
    Round `{loop, round}` of each, aligned by data id, `a` and `b` may then be one run), the activations by (Loop,
    Round, node) — work added to the definition apart from work the other run skipped, and a changed outcome or
    route — the type changes by field id (a renamed label keeps its identity; a changed unit is flagged and never
    compared as a value) and the changed input and output projections of the nodes both definitions share."""
    detail = detail or rounds is not None
    da, db_ = run_data(eng, a, viewer), run_data(eng, b, viewer)
    with eng.db.read() as s:
        ra, _ = _native_run(s, a)
        rb, _ = _native_run(s, b)
        ta = list(s.scalars(select(WfTransition).where(WfTransition.run_id == a).order_by(WfTransition.seq)))
        tb = list(s.scalars(select(WfTransition).where(WfTransition.run_id == b).order_by(WfTransition.seq)))
    def_a, def_b = json.loads(ra.definition_json), json.loads(rb.definition_json)
    reg_a: NativeRegistry = eng.reg(def_a)
    reg_b: NativeRegistry = eng.reg(def_b)
    pins = []
    for key in ("product", "schemaVersion", "workflow", "revision", "registry"):
        x, y = (da["identity"] or {}).get(key), (db_["identity"] or {}).get(key)
        if x != y:
            pins.append({"pin": key, "a": x, "b": y})
    if (da["release"] or {}).get("digest") != (db_["release"] or {}).get("digest"):
        pins.append({"pin": "registryDigest", "a": (da["release"] or {}).get("digest"), "b": (db_["release"] or {}).get("digest")})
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
        tc: list[dict[str, Any]] = []
        if x and y and detail:
            ch, tc = _value_changes(x, y, reg_a.types, reg_b.types)
        elif x and y:
            ch = diff(x["value"], y["value"], {"ref": x["type"]}, reg_a.types) if x["type"] == y["type"] else \
                [{"path": "", "change": "type", "a": x["type"], "b": y["type"]}]
        elif detail:
            ch = [{"path": "", "change": "added", "b": y["value"]} if y else {"path": "", "change": "removed", "a": x["value"]}]
        else:
            ch = [{"path": "", "change": "added" if y else "removed"}]
        if not ch:
            data.append({"data": did, "same": True, "sha256": x["sha256"] if x["sha256"] == y["sha256"] else None,
                         **({"typeChanges": tc} if tc else {})})
            continue
        e = {"data": did, "same": False, "a": x and {"version": x["id"], "sha256": x["sha256"], "producer": x["producer"]},
             "b": y and {"version": y["id"], "sha256": y["sha256"], "producer": y["producer"]}, "changes": ch,
             **({"typeChanges": tc} if tc else {})}
        data.append(e)
        valued = [c for c in ch if c["change"] != "order"]  # rows match by stable id: an order is not a value
        if first is None and valued:
            first = {"data": did, **valued[0]}
    def inv(d_: dict[str, Any]) -> dict[str, Any]:
        return {f"{i['node']}#{i['iteration']}" if i["iteration"] else i["node"]: i for i in d_["invocations"]}

    ia, ib = inv(da), inv(db_)
    agent = [{"node": n, "same": (ia.get(n) or {}).get("inputSha256") == (ib.get(n) or {}).get("inputSha256"),
              "a": (ia.get(n) or {}).get("input"), "b": (ib.get(n) or {}).get("input")} for n in sorted(set(ia) | set(ib))]
    out = {"a": a, "b": b, "viewer": viewer, "pins": pins, "bindings": bindings, "data": data, "firstDifference": first,
           "agentInputs": agent}
    if not detail:
        return out
    va, vb = _round_versions(da, rounds and rounds[0]), _round_versions(db_, rounds and rounds[1])
    per_round = []
    for key in [*va, *(k for k in vb if k not in va)]:
        x, y = va.get(key), vb.get(key)
        e = {"loop": key[0] or None, "round": key[1], "data": key[2]}
        if x and y:
            ch, tc = _value_changes(x, y, reg_a.types, reg_b.types)
            e |= {"same": not ch, "a": {"version": x["id"], "value": x["value"]},
                  "b": {"version": y["id"], "value": y["value"]}, "changes": ch}
        else:
            e |= {"same": False, "a": x and {"version": x["id"], "value": x["value"]},
                  "b": y and {"version": y["id"], "value": y["value"]},
                  "changes": [{"path": "", "change": "added", "b": y["value"]} if y else
                              {"path": "", "change": "removed", "a": x["value"]}]}
        per_round.append(e)
    nodes_a, nodes_b = all_nodes(def_a), all_nodes(def_b)
    acts_a, acts_b = _activations(ta), _activations(tb)
    if rounds:
        acts_a = {("", 0, k[2]): v for k, v in acts_a.items() if (k[0], k[1]) == (rounds[0].get("loop"), rounds[0].get("round"))}
        acts_b = {("", 0, k[2]): v for k, v in acts_b.items() if (k[0], k[1]) == (rounds[1].get("loop"), rounds[1].get("round"))}
    work = []
    for key in [*acts_a, *(k for k in acts_b if k not in acts_a)]:
        loop, rnd, node = key
        lp = (rounds[0].get("loop") if rounds else loop) or ""
        path = f"{lp}/{node}" if lp and node != lp else node
        x, y = acts_a.get(key), acts_b.get(key)
        e = {"node": path, "round": rnd, "a": x, "b": y}
        if path not in nodes_a:
            work.append(e | {"change": "added"})
        elif path not in nodes_b:
            work.append(e | {"change": "removed"})
        elif x is None or y is None:
            work.append(e | {"change": "skipped", "skippedIn": "a" if x is None else "b"})
        elif (x["outcome"], x["route"]) != (y["outcome"], y["route"]):
            work.append(e | {"change": "route"})
    types_ = []
    for name in sorted({v["type"] for v in da["versions"]} & {v["type"] for v in db_["versions"]}):
        tc = type_changes({"ref": name}, {"ref": name}, reg_a.types, reg_b.types)
        if tc:
            types_.append({"type": name, "changes": tc})
    projections = []
    for path in [p for p in nodes_a if p in nodes_b]:
        for side in ("in", "out"):
            x, y = nodes_a[path].get(side) or {}, nodes_b[path].get(side) or {}
            ch = [{"port": port, "change": "added" if port not in x else "removed" if port not in y else "changed",
                   "a": x.get(port), "b": y.get(port)} for port in [*x, *(q for q in y if q not in x)]
                  if x.get(port) != y.get(port)]
            if ch:
                projections.append({"node": path, "side": side, "changes": ch})
        for key in ("handler", "workflow"):
            x, y = nodes_a[path].get(key), nodes_b[path].get(key)
            if x != y:
                projections.append({"node": path, "side": key, "changes": [{"change": "changed", "a": x, "b": y}]})
    first_round = next(({k: e[k] for k in ("loop", "round", "data")} | c for e in per_round for c in e["changes"]
                        if e["a"] and c["change"] not in ("order", "added", "removed") or
                        e["a"] and e["b"] and c["change"] in ("added", "removed")), None)
    return out | {"rounds": per_round, "firstRoundDifference": first_round, "work": work, "types": types_,
                  "projections": projections,
                  "status": {"a": [da["status"], da["exitReason"]], "b": [db_["status"], db_["exitReason"]]}}


__all__ = ["ORIGINS", "VIEWERS", "ServiceError", "commit_binding", "compare_runs", "data_home", "delete_values", "diff",
           "expose", "full", "get_value", "inputs_from_values", "list_values", "mapping", "preview", "preview_source",
           "placeholder", "read_artifact", "redact_run", "redact_traces", "run_data", "run_viewer", "save_value", "seen", "type_changes",
           "type_draft", "value_json", "viewer_of", "visibilities"]
