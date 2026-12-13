"""Agent implementations (requirements V7, modules/05-Agents.md): switch a call site between a Skill leaf and a
pinned callable workflow, adopt another child revision at one site, and extract a subgraph as a child workflow.

Each change is a preview on the current head of the caller, then a commit that verifies the head and the reviewed
preview again and stores a new caller revision (and, for an extraction, the child's revision 1) with its receipt, in
one transaction. Nothing changes any other caller, any stored revision or any run: a run keeps the closure it pinned.

    switch / adopt   POST /library/workflows/{id}/implementation/preview, …/implementation
                     The site becomes `{"kind": "workflowAgent", "workflow": {id, revision}, in, out, next}`. Input
                     and output bindings are kept where the port id and type fit the child's public contract; `next`
                     keeps only routes whose key is a declared return. A leaf outcome (`done`) never stands in for the
                     child's returns (`completed`, `partial`): the preview requires an explicit route repair. The
                     preview shows the child hierarchy, the version difference against the site's current child, and
                     the transitive grants and dependencies before and after. Incompatible work can be kept as the
                     caller's draft (with its diagnostics) instead of a revision.
    extract          POST /library/workflows/{id}/extract/preview, …/extract
                     Top-level nodes with one entry and one exit become a child workflow ending at a registered,
                     untrusted End that passes its values through; the caller calls it in their place. A selection that
                     cuts a Fork–Join (or a Branch–Merge) is refused with the missing boundary nodes.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import new_id
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import bad_request, conflict, not_found
from ..models import WfAdoption, WfDefinition, WfDraft
from . import library
from .definition import WF_ID_RE
from .native import dependencies as deps
from .native.grammar import ID_RE, all_data, all_nodes, call_contract, interface_of, validate

router = APIRouter()
REPLACEABLE = ("task", "agent", "workflowAgent")


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _diag(code: str, message: str, path: str = "", repair: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"severity": "error", "code": code, "path": path, "message": message, **({"repair": repair} if repair else {}),
            **extra}


def _npath(key: str) -> str:
    return "nodes." + ".nodes.".join(key.split("/"))


def _resolver(eng: Any, extra: dict[tuple[str, int], dict[str, Any]] | None = None) -> Any:
    def res(wf_id: str, revision: int) -> dict[str, Any] | None:
        return (extra or {}).get((wf_id, revision)) or eng.resolver(wf_id, revision)
    res.max_depth = eng.resolver.max_depth  # type: ignore[attr-defined]
    return res


# --------------------------------------------------------------------------- what a definition reaches
def hierarchy(resolve: Any, d: dict[str, Any], seen: tuple[str, ...] = ()) -> dict[str, Any]:
    """The call tree of `d`: each call site with the exact child revision it names (and that child's own calls)."""
    me = f"{d.get('id')}@{d.get('revision')}"
    out: dict[str, Any] = {"workflow": d.get("id"), "revision": d.get("revision"), "calls": []}
    for key, n in all_nodes(d).items():
        if n.get("kind") != "workflowAgent" or not isinstance(n.get("workflow"), dict):
            continue
        ref = n["workflow"]
        ident = f"{ref.get('id')}@{ref.get('revision')}"
        child = resolve(ref.get("id"), ref.get("revision")) if ident not in seen and ident != me else None
        out["calls"].append({"site": key, **(hierarchy(resolve, child, (*seen, me)) if isinstance(child, dict) else
                                             {"workflow": ref.get("id"), "revision": ref.get("revision"), "calls": [],
                                              "available": False})})
    return out


def _closure(resolve: Any, d: dict[str, Any]) -> list[dict[str, Any]]:
    return [d, *deps.reachable(resolve, d)]


def grants(eng: Any, resolve: Any, d: dict[str, Any]) -> list[str]:
    """Every grant an Agent leaf in `d` or anything it calls holds, as `role: grant` (sorted, once each)."""
    out: set[str] = set()
    for x in _closure(resolve, d):
        reg = eng.releases.get(x.get("registry") or "")
        for n in all_nodes(x).values():
            h = reg.handlers.get(n.get("handler") or "") if reg is not None else None
            if h is not None and h.role is not None:
                out |= {f"{h.role.id}: {g}" for g in h.role.grants} or {f"{h.role.id}: (none)"}
    return sorted(out)


def _idents(resolve: Any, d: dict[str, Any]) -> list[str]:
    return [f"{x['id']}@{x['revision']}" for x in deps.reachable(resolve, d)]


def _face(eng: Any, reg: Any, n: dict[str, Any], resolve: Any) -> dict[str, Any]:
    """The public contract the node offers its caller now: a Skill leaf's handler, or a child's interface."""
    if n.get("kind") == "workflowAgent":
        ref = n.get("workflow") or {}
        child = resolve(ref.get("id"), ref.get("revision"))
        face = interface_of(child) if isinstance(child, dict) else None
        ins, outs, rets = face or ({}, {}, [])
        return {"implementation": "workflow", "workflow": dict(ref), "inputs": ins, "outputs": outs, "outcomes": rets}
    h = reg.handlers.get(n.get("handler") or "") if reg is not None else None
    if h is None:
        return {"implementation": "skill" if n.get("kind") == "agent" else "handler", "handler": n.get("handler"),
                "inputs": {}, "outputs": {}, "outcomes": []}
    return {"implementation": "skill" if h.role else "handler", "handler": h.name,
            **({"role": h.role.id, "skill": h.role.skill} if h.role else {}),
            "inputs": {p: v.type for p, v in h.inputs.items()}, "outputs": {p: v.type for p, v in h.outputs.items()},
            "outcomes": list(h.outcomes)}


def _node_changes(a: dict[str, Any] | None, b: dict[str, Any] | None) -> list[dict[str, str]]:
    na, nb = all_nodes(a or {}), all_nodes(b or {})
    out = [{"node": k, "change": "removed"} for k in na if k not in nb]
    out += [{"node": k, "change": "added"} for k in nb if k not in na]
    out += [{"node": k, "change": "changed"} for k in na if k in nb and na[k] != nb[k]]
    return sorted(out, key=lambda x: x["node"])


# --------------------------------------------------------------------------- switch / adopt at one site
def preview_call(eng: Any, d: dict[str, Any], site: list[str], ref: dict[str, Any],
                 repair: dict[str, Any] | None = None) -> dict[str, Any]:
    """What binding the node at `site` of the head `d` to the child `ref` would change. Nothing is stored."""
    key = "/".join(site)
    n = all_nodes(d).get(key)
    if n is None:
        raise bad_request(f"{d['id']} revision {d['revision']} has no node {key}", "NO_NODE", nodePath=site)
    if n.get("kind") not in REPLACEABLE:
        raise bad_request(f"{key} is a {n.get('kind')} node: only a Task, an Agent or a workflow Agent node has an "
                          f"implementation to switch", "NOT_REPLACEABLE", nodePath=site)
    if d.get("schemaVersion") != 4:
        raise bad_request("a call of a child workflow is a schema 4 node: migrate the graph first", "NOT_SCHEMA_4")
    if not isinstance(ref.get("id"), str) or not isinstance(ref.get("revision"), int):
        raise bad_request("name the child workflow by its id and exact revision", "BAD_WORKFLOW")
    repair = repair or {}
    reg = eng.releases.get(d.get("registry") or "")
    resolve = _resolver(eng)
    before = _face(eng, reg, n, resolve)
    diags: list[dict[str, Any]] = []
    child = resolve(ref["id"], ref["revision"])
    contract = call_contract(child, reg) if isinstance(child, dict) and reg is not None else None
    if not isinstance(child, dict):
        diags.append(_diag("dependency_unavailable", f"{ref['id']}@{ref['revision']} is not stored on this host",
                           _npath(key) + ".workflow", repair="import the project that contains it first"))
    elif contract is None:
        diags.append(_diag("not_callable", f"{ref['id']}@{ref['revision']} has no callable interface under "
                                           f"{d.get('registry')} (exactly one End, types of this release)",
                           _npath(key) + ".workflow"))
    recs = all_data(d)
    new: dict[str, Any] = {"kind": "workflowAgent", "workflow": {"id": ref["id"], "revision": ref["revision"]}}
    kept: dict[str, list[str]] = {"in": [], "out": [], "next": []}
    if contract is not None:
        ins, outs = {}, {}
        for p, port in contract.inputs.items():
            if p in (repair.get("in") or {}):
                ins[p] = repair["in"][p]
            elif (n.get("in") or {}).get(p) and (recs.get(n["in"][p]) or {}).get("type") == port.type:
                ins[p] = n["in"][p]
                kept["in"].append(p)
        for p, port in contract.outputs.items():
            if p in (repair.get("out") or {}):
                outs[p] = repair["out"][p]
            elif (n.get("out") or {}).get(p) and (recs.get(n["out"][p]) or {}).get("type") == port.type:
                outs[p] = n["out"][p]
                kept["out"].append(p)
        returns = list(contract.outcomes)
        if isinstance(repair.get("next"), dict):
            nxt = dict(repair["next"])
        else:
            nxt = {k: v for k, v in (n.get("next") or {}).items() if k in returns}
            kept["next"] = list(nxt)
            lost = [k for k in (n.get("next") or {}) if k not in returns]
            if lost or set(nxt) != set(returns):
                diags.append(_diag(
                    "route_repair", f"the outcome{'s' if len(lost) > 1 else ''} {', '.join(lost) or '(none)'} of "
                                    f"{before.get('handler') or before.get('workflow', {}).get('id')} cannot stand in for "
                                    f"the returns {', '.join(returns)} of {ref['id']}@{ref['revision']}: route each return "
                                    f"explicitly", _npath(key) + ".next",
                    repair=f"name a destination for each of {', '.join(returns)} in `next`", lost=lost,
                    returns=returns))
        new |= {"in": ins, "out": outs, "next": nxt}
        removed = [did for did in (n.get("out") or {}).values() if did not in outs.values()]
    else:
        removed = []
    nd = copy.deepcopy(d)
    parts = key.split("/")
    holder = nd["nodes"] if len(parts) == 1 else nd["nodes"][parts[0]]["nodes"]
    holder[parts[-1]] = new
    for did in repair.get("data") or {}:  # data records the repair declares (new destinations of the child's outputs)
        rec = repair["data"][did]
        (nd["data"] if len(parts) == 1 else nd["nodes"][parts[0]]["data"])[did] = rec
    if contract is not None:
        p = validate(nd, eng.releases, resolve)
        seen = {(x["path"], x.get("code")) for x in diags}
        diags += [{"severity": "error", **e} for e in p.errors if (e["path"], e.get("code")) not in seen]
    old_child = None
    if n.get("kind") == "workflowAgent":
        o = n.get("workflow") or {}
        old_child = resolve(o.get("id"), o.get("revision"))
    after = {"implementation": "workflow", "workflow": dict(new["workflow"]),
             **({"inputs": {p: v.type for p, v in contract.inputs.items()},
                 "outputs": {p: v.type for p, v in contract.outputs.items()}, "outcomes": list(contract.outcomes)}
                if contract else {"inputs": {}, "outputs": {}, "outcomes": []})}
    versions = None
    if isinstance(old_child, dict) and isinstance(child, dict):
        versions = {"from": {"id": old_child["id"], "revision": old_child["revision"]},
                    "to": {"id": child["id"], "revision": child["revision"]},
                    "nodes": _node_changes(old_child, child),
                    "dependencies": {"from": _idents(resolve, old_child), "to": _idents(resolve, child)},
                    "grants": {"from": grants(eng, resolve, old_child), "to": grants(eng, resolve, child)},
                    "interface": {k: {"from": before[k], "to": after[k], "changed": before[k] != after[k]}
                                  for k in ("inputs", "outputs", "outcomes")}}
    other_sites = [k for k, m in all_nodes(d).items() if k != key and m.get("kind") == "workflowAgent"
                   and (m.get("workflow") or {}).get("id") == ref["id"]]
    body = {"workflow": d["id"], "head": d["revision"], "definition": _sha(d), "site": site, "node": new,
            "data": repair.get("data") or {}}
    unchanged = n == new
    return {**body, "before": before, "after": after, "kept": kept, "orphaned": removed,
            "hierarchy": hierarchy(resolve, child) if isinstance(child, dict) else None, "versions": versions,
            "grants": {"from": grants(eng, resolve, {**d, "nodes": {"x": n}}) if n.get("kind") != "task" else [],
                       "to": grants(eng, resolve, child) if isinstance(child, dict) else []},
            "otherSites": other_sites, "diagnostics": diags, "unchanged": unchanged,
            "runnable": not diags and not unchanged, "token": _sha(body), "candidate": nd}


# --------------------------------------------------------------------------- extract a subgraph as an Agent
def _targets(n: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for r in (n.get("next") or {}).values() if isinstance(n.get("next"), dict) else ():
        if isinstance(r, str):
            out.append(r)
        elif isinstance(r, dict) and isinstance(r.get("node"), str):
            out.append(r["node"])
    if n.get("kind") == "fork":
        out += [a["node"] for a in n.get("arms") or [] if isinstance(a, dict) and isinstance(a.get("node"), str)]
    return out


def _retarget(n: dict[str, Any], old: str, new: str) -> None:
    for k, r in list((n.get("next") or {}).items()) if isinstance(n.get("next"), dict) else ():
        if r == old:
            n["next"][k] = new
        elif isinstance(r, dict) and r.get("node") == old:
            n["next"][k] = {**r, "node": new}
    if n.get("kind") == "fork":
        for a in n.get("arms") or []:
            if isinstance(a, dict) and a.get("node") == old:
                a["node"] = new


def _strs(v: Any) -> set[str]:
    if isinstance(v, str):
        return {v}
    if isinstance(v, dict):
        return set().union(*(_strs(x) for x in v.values())) if v else set()
    return set()


def _reads(n: dict[str, Any]) -> set[str]:
    r = _strs(n.get("in") or {})
    if n.get("kind") == "merge":
        r |= _strs(n.get("cases") or {})
    if n.get("kind") == "loop":
        r |= {s.get("initial") for s in (n.get("slots") or {}).values() if isinstance(s, dict) and s.get("initial")}
        for c in (n.get("nodes") or {}).values():
            if isinstance(c, dict):
                r |= _reads(c)
    return r


def _writes(n: dict[str, Any]) -> set[str]:
    return _strs(n.get("out") or {})


def _arm_closure(nodes: dict[str, Any], fork: dict[str, Any]) -> set[str]:
    join = fork.get("join")
    todo = [a.get("node") for a in fork.get("arms") or [] if isinstance(a, dict)]
    seen: set[str] = set()
    while todo:
        x = todo.pop()
        if not isinstance(x, str) or x in seen or x == join or x not in nodes:
            continue
        seen.add(x)
        todo += _targets(nodes[x])
    return seen | ({join} if isinstance(join, str) else set())


def _end_handler(reg: Any, types: list[str]) -> tuple[Any, list[int]] | None:
    """An untrusted registered End returning `completed` whose ports pass `types` through (input i and output i of
    the same type), with the order of the exported values it takes."""
    for h in sorted(reg.handlers.values(), key=lambda x: x.name):
        if h.kind != "end" or h.trusted or "completed" not in h.statuses or len(h.inputs) != len(types) \
                or len(h.outputs) != len(types):
            continue
        ins, outs = [p.type for p in h.inputs.values()], [p.type for p in h.outputs.values()]
        if ins != outs:
            continue
        for perm in itertools.permutations(range(len(types))):
            if [types[i] for i in perm] == ins:
                return h, list(perm)
    return None


def _fresh(base: str, taken: set[str]) -> str:
    x, i = base, 2
    while x in taken:
        x, i = f"{base}{i}", i + 1
    return x


def preview_extract(eng: Any, d: dict[str, Any], selected: list[str], child_id: str, node_id: str | None = None,
                    title: str | None = None) -> dict[str, Any]:
    """What extracting the top-level nodes `selected` of the head `d` as the child `child_id`@1 would produce."""
    if d.get("schemaVersion") != 4:
        raise bad_request("extraction produces a schema 4 call: migrate the graph first", "NOT_SCHEMA_4")
    if not WF_ID_RE.fullmatch(child_id or ""):
        raise bad_request("the child id: lower-case letters, digits, - and _ (at most 64)", "BAD_ID")
    nodes = d.get("nodes") or {}
    sel = sorted(set(selected))
    diags: list[dict[str, Any]] = []
    if not sel:
        raise bad_request("select at least one node", "NO_SELECTION")
    for k in sel:
        if "/" in k:
            diags.append(_diag("nested_scope", f"{k} is inside a Loop body: this host extracts top-level nodes only "
                                               f"(select the whole Loop)", _npath(k)))
        elif k not in nodes:
            raise bad_request(f"{d['id']} revision {d['revision']} has no top-level node {k}", "NO_NODE")
        elif nodes[k].get("kind") == "end":
            diags.append(_diag("end_selected", f"{k} is the End of {d['id']}: the caller keeps its End", _npath(k)))
    S = {k for k in sel if k in nodes}
    for fid, f in nodes.items():  # a Fork and its Join, and every node of their arms, move together or not at all
        if not isinstance(f, dict):
            continue
        if f.get("kind") == "fork":
            inner = _arm_closure(nodes, f)
            group = inner | {fid}
        elif f.get("kind") == "merge" and isinstance(f.get("branch"), str):
            group = {fid, f["branch"]}
        else:
            continue
        if S & group and not group <= S:
            missing = sorted(group - S)
            diags.append(_diag("incomplete_boundary", f"the selection cuts the {f['kind'].title()} {fid}: "
                                                      f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} "
                                                      f"outside it", _npath(sorted(S & group)[0]),
                               repair=f"select {', '.join(missing)} too, or none of {', '.join(sorted(group))}",
                               missing=missing, boundary=fid))
    # control: one entry, one exit
    entries = ({d.get("entry")} & S) | {t for k, n in nodes.items() if k not in S and isinstance(n, dict)
                                          for t in _targets(n) if t in S}
    exits = sorted({t for k in S for t in _targets(nodes[k]) if t not in S})
    if len(entries) != 1:
        diags.append(_diag("entries", f"the selection is entered at {', '.join(sorted(entries)) or 'no node'}: an Agent "
                                      f"has exactly one entry", "nodes", entries=sorted(entries)))
    if len(exits) != 1:
        diags.append(_diag("exits", f"the selection leaves to {', '.join(exits) or 'no node'}: an extracted Agent "
                                    f"returns `completed` to exactly one destination", "nodes", exits=exits))
    rest = {k: n for k, n in nodes.items() if k not in S}
    data = d.get("data") or {}
    reads_in = set().union(*(_reads(nodes[k]) for k in S)) if S else set()
    writes_in = set().union(*(_writes(nodes[k]) for k in S)) if S else set()
    reads_out = set().union(*(_reads(n) for n in rest.values() if isinstance(n, dict))) if rest else set()
    inputs = sorted(x for x in reads_in - writes_in if x in data)
    exported = [x for k in sel if k in S for x in sorted(_writes(nodes[k])) if x in reads_out and x in data]
    reg = eng.releases.get(d.get("registry") or "")
    end = _end_handler(reg, [data[x]["type"] for x in exported]) if reg is not None and exported else None
    if not exported:
        diags.append(_diag("no_outputs", "nothing the selection writes is read after it: an Agent returns at least one "
                                         "value", "nodes"))
    elif end is None:
        diags.append(_diag("no_return_handler", f"{d.get('registry')} registers no untrusted End that returns "
                                                f"{', '.join(data[x]['type'] for x in exported)} unchanged",
                           "nodes", repair="extract a part that returns values a registered End passes through"))
    child = cand = None
    if not diags and end is not None:
        h, order = end
        take = [exported[i] for i in order]
        ret = _fresh("return", S)
        cdata: dict[str, Any] = {}
        for x in inputs:
            rec = data[x]
            cdata[x] = copy.deepcopy(rec) if "literal" in rec else {"type": rec["type"], "input": x}
        for x in sorted(writes_in):
            if x in data:
                cdata[x] = {"type": data[x]["type"]}
        outs = {}
        for (op, _), x in zip(h.outputs.items(), take):
            pub = _fresh(f"{x}Out", set(cdata) | set(all_data(d)))
            cdata[pub] = {"type": data[x]["type"]}
            outs[op] = pub
        cnodes = copy.deepcopy({k: nodes[k] for k in sel})
        for n in cnodes.values():
            _retarget(n, exits[0], ret)
        cnodes[ret] = {"kind": "end", "handler": h.name, "in": dict(zip(h.inputs, take)), "out": outs}
        child = {"schemaVersion": 4, "id": child_id, "revision": 1, **({"title": title} if title else {}),
                 "registry": d["registry"], "entry": next(iter(entries)), "returns": ["completed"], "data": cdata,
                 "nodes": cnodes}
        call_id = node_id or _fresh(re.sub(r"[^A-Za-z0-9_]", "_", child_id) + "Agent", set(rest))
        if not ID_RE.fullmatch(call_id) or call_id in rest:
            raise bad_request(f"{call_id!r} is not a free node id of {d['id']}", "BAD_NODE_ID")
        cand = copy.deepcopy(d)
        cand["nodes"] = {k: copy.deepcopy(n) for k, n in nodes.items() if k not in S}
        entry = next(iter(entries))
        for n in cand["nodes"].values():
            _retarget(n, entry, call_id)
        if cand["entry"] == entry:
            cand["entry"] = call_id
        cand["nodes"][call_id] = {"kind": "workflowAgent", "workflow": {"id": child_id, "revision": 1},
                                  "in": {x: x for x in inputs if "literal" not in data[x]},
                                  "out": {op: x for op, x in zip(h.outputs, take)},
                                  "next": {"completed": {"node": exits[0]}}}
        still = reads_out | set().union(*(_writes(n) for n in rest.values() if isinstance(n, dict))) | set(exported) | \
            {x for x in inputs if "literal" not in data[x]}
        cand["data"] = {k: v for k, v in data.items() if k in still or "input" in v}
        resolve = _resolver(eng, {(child_id, 1): child})
        pc = validate(child, eng.releases, resolve)
        diags += [{"severity": "error", **e, "path": f"child.{e['path']}"} for e in pc.errors]
        pp = validate(cand, eng.releases, resolve)
        diags += [{"severity": "error", **e} for e in pp.errors]
    if eng.resolver(child_id, 1) is not None:
        diags.append(_diag("id_taken", f"{child_id} is a stored workflow: an extraction creates a new one", "id",
                           repair="choose another child id"))
    moved = []
    if reg is not None:
        for k in sel:
            for path, n in (all_nodes({"nodes": {k: nodes[k]}}).items() if k in nodes else ()):
                h2 = reg.handlers.get(n.get("handler") or "")
                if h2 is not None and h2.role is not None:
                    moved.append({"node": path, "role": h2.role.id, "skill": h2.role.skill, "grants": list(h2.role.grants)})
    body = {"workflow": d["id"], "head": d["revision"], "definition": _sha(d), "nodes": sel, "child": child,
            "caller": cand}
    return {"workflow": d["id"], "head": d["revision"], "nodes": sel,
            "boundary": {"entry": sorted(entries), "exit": exits, "inputs": inputs, "outputs": exported},
            "interface": ({"inputs": {x: data[x]["type"] for x in inputs if "literal" not in data[x]},
                           "outputs": {op: data[x]["type"] for op, x in zip(end[0].outputs, [exported[i] for i in end[1]])},
                           "returns": ["completed"]} if end else None),
            "grants": moved, "child": child, "diagnostics": diags, "runnable": not diags, "token": _sha(body),
            "candidate": cand if not diags else None}


# --------------------------------------------------------------------------- commit
def _commit(ctx: AppContext, eng: Any, wf_id: str, kind: str, payload_in: dict[str, Any], base_revision: int, token: str,
            request_id: str | None, make: Any, as_draft: bool = False) -> dict[str, Any]:
    from .routes import _draft_json, _latest

    rid = request_id or new_id()
    payload = _sha({"workflow": wf_id, "kind": kind, **payload_in, "token": token, "baseRevision": base_revision,
                    "asDraft": as_draft})
    with ctx.db.write() as s:
        prior = s.scalar(select(WfAdoption).where(WfAdoption.request_id == rid))
        if prior is not None:
            if prior.payload_sha256 != payload:
                raise conflict("REQUEST_CONFLICT", f"the request id {rid} was used for another change; nothing changed")
            return {**json.loads(prior.receipt_json), "replayed": True}
        last = _latest(s, wf_id)
        if last is None:
            raise not_found(f"no workflow {wf_id!r}", "NO_WORKFLOW")
        pv = make(json.loads(last.definition_json))
        if last.revision != base_revision or pv["token"] != token:
            raise conflict("STALE_PREVIEW", f"{wf_id} is at revision {last.revision}; this change was reviewed on "
                                            f"revision {base_revision}. Preview it again on the current head.",
                           head=last.revision, base=base_revision)
        if as_draft:
            if pv.get("candidate") is None:
                raise conflict("NOT_ADOPTABLE", "there is no candidate graph to keep", problems=pv["diagnostics"])
            if s.get(WfDraft, wf_id) is not None:
                raise conflict("DRAFT_CONFLICT", f"{wf_id} has an unpublished draft: publish or discard it first")
            row = WfDraft(wf_id=wf_id, definition_json=json.dumps({k: v for k, v in pv["candidate"].items()
                                                                     if k != "revision"}),
                          layout_json=None, base_revision=last.revision, token=new_id())
            s.add(row)
            s.flush()
            return {"draft": _draft_json(ctx, row), "diagnostics": pv["diagnostics"], "replayed": False}
        if not pv["runnable"]:
            raise conflict("NOT_ADOPTABLE", "the change cannot be committed: "
                           + ("; ".join(x["message"] for x in pv["diagnostics"][:3]) or "it changes nothing"),
                           problems=pv["diagnostics"])
        nd = dict(pv["candidate"], revision=last.revision + 1)
        created = []
        if kind == "extract":
            c = pv["child"]
            if s.scalar(select(WfDefinition.id).where(WfDefinition.wf_id == c["id"])) is not None:
                raise conflict("ID_TAKEN", f"{c['id']} was stored meanwhile; nothing changed")
            s.add(WfDefinition(id=new_id(), wf_id=c["id"], revision=1, title=c.get("title"), definition_json=json.dumps(c),
                               source="extract"))
            created.append(f"{c['id']}@1")
        receipt = {"id": new_id(), "requestId": rid, "workflow": wf_id, "kind": kind, "fromRevision": last.revision,
                   "toRevision": nd["revision"], **payload_in, "created": created, "payloadSha256": payload,
                   "committedAt": library._now()}
        s.add(WfDefinition(id=new_id(), wf_id=wf_id, revision=nd["revision"], title=nd.get("title"),
                           definition_json=json.dumps(nd), source=kind))
        s.add(WfAdoption(id=receipt["id"], request_id=rid, wf_id=wf_id, from_revision=last.revision,
                         to_revision=nd["revision"], payload_sha256=payload, receipt_json=json.dumps(receipt)))
    return {**receipt, "replayed": False}


# --------------------------------------------------------------------------- the API
def _engine(ctx: AppContext) -> Any:
    from .routes import engine

    return engine(ctx)


def _head(ctx: AppContext, wf_id: str, revision: int | None) -> dict[str, Any]:
    from .routes import load_definition

    d = load_definition(ctx, wf_id)
    if revision is not None and revision != d["revision"]:
        raise conflict("STALE_PREVIEW", f"{wf_id} is at revision {d['revision']}, not {revision}", head=d["revision"],
                       base=revision)
    return d


class Ref(BaseModel):
    id: str = Field(..., max_length=64)
    revision: int


class Repair(BaseModel):
    in_: dict[str, str] | None = Field(None, alias="in")
    out: dict[str, str] | None = None
    next: dict[str, Any] | None = None
    data: dict[str, dict[str, Any]] | None = None

    def plain(self) -> dict[str, Any]:
        return {k: v for k, v in {"in": self.in_, "out": self.out, "next": self.next, "data": self.data}.items()
                if v is not None}


class CallIn(BaseModel):
    site: list[str] = Field(..., min_length=1, max_length=4)
    workflow: Ref
    repair: Repair | None = None
    revision: int | None = None


class CallCommitIn(CallIn):
    revision: int
    token: str = Field(..., max_length=64)
    requestId: str | None = Field(None, min_length=8, max_length=64, pattern="^[A-Za-z0-9._:-]+$")
    asDraft: bool = False


@router.post("/library/workflows/{wf_id}/implementation/preview", dependencies=[Depends(library.scope)])
def preview_implementation(wf_id: str, body: CallIn, ctx: AppContext = Depends(require_auth)):
    """Preview binding a site to a pinned child workflow (or another revision of its child)."""
    d = _head(ctx, wf_id, body.revision)
    library.guard(ctx, None, body.workflow.id)
    pv = preview_call(_engine(ctx), d, body.site, body.workflow.model_dump(), body.repair.plain() if body.repair else None)
    pv.pop("candidate")
    return pv


@router.post("/library/workflows/{wf_id}/implementation", status_code=201, dependencies=[Depends(library.scope)])
def commit_implementation(wf_id: str, body: CallCommitIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Commit it: a new caller revision with its receipt, or (`asDraft`) the caller's draft with its diagnostics."""
    eng = _engine(ctx)
    ref = body.workflow.model_dump()
    rep = body.repair.plain() if body.repair else None
    return _commit(ctx, eng, wf_id, "workflow", {"site": body.site, "workflow": ref, "repair": rep or {}}, body.revision,
                   body.token, body.requestId, lambda d: preview_call(eng, d, body.site, ref, rep), body.asDraft)


class ExtractIn(BaseModel):
    nodes: list[str] = Field(..., min_length=1, max_length=100)
    id: str = Field(..., max_length=64)
    node: str | None = Field(None, max_length=64)
    title: str | None = Field(None, max_length=200)
    revision: int | None = None


class ExtractCommitIn(ExtractIn):
    revision: int
    token: str = Field(..., max_length=64)
    requestId: str | None = Field(None, min_length=8, max_length=64, pattern="^[A-Za-z0-9._:-]+$")


@router.post("/library/workflows/{wf_id}/extract/preview", dependencies=[Depends(library.scope)])
def preview_extraction(wf_id: str, body: ExtractIn, ctx: AppContext = Depends(require_auth)):
    """Preview extracting top-level nodes as a child workflow called in their place."""
    d = _head(ctx, wf_id, body.revision)
    pv = preview_extract(_engine(ctx), d, body.nodes, body.id, body.node, body.title)
    pv.pop("candidate")
    return pv


@router.post("/library/workflows/{wf_id}/extract", status_code=201, dependencies=[Depends(library.scope)])
def commit_extraction(wf_id: str, body: ExtractCommitIn, ctx: AppContext = Depends(require_auth_mutating)):
    eng = _engine(ctx)
    return _commit(ctx, eng, wf_id, "extract", {"nodes": sorted(set(body.nodes)), "child": body.id,
                                                 "node": body.node}, body.revision, body.token, body.requestId,
                   lambda d: preview_extract(eng, d, body.nodes, body.id, body.node, body.title))
