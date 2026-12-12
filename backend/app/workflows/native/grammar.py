"""The native graph format (schema 3 and its schema-4 composition extension) and its validation.

    {"schemaVersion": 4, "id", "revision", "registry": "<native release>", "entry": "<node>",
     "returns": ["completed", "partial"…],                       (schema 4 only: a non-empty unique subset)
     "data": {"<id>": {"type": "<release type>", "input"?: "<run input name>" | "literal"?: <value>}},
     "nodes": {"<id>": node}}

Every object is closed. Nodes bind data with `in` {port: data id} and `out` {port: data id}; schema-2 path maps
(`inputs` / `outputs`) cannot be used. `task` {kind, handler, in, out, next}, `agent` {kind, handler, role, skill, in,
out, next} and `end` {kind, handler, in, out}. A schema-4 top-level body is straight-line or branching and ends at
End: its routes are {"node": id} (no local repeat or exit).

This host build runs the task / agent / end profile. The other native stencils (decision, branch, merge, fork, join,
loop, wait, workflowAgent) are recognised and refused with an `unsupported_capability` diagnostic at their path, so
a draft that uses them stays editable and names the missing capability.

Each diagnostic has a `path`, a `code`, a `message` and, where it applies, the `node`, `port` or `edge`.
"""

from __future__ import annotations

import re
from typing import Any

from ..definition import WF_ID_RE, Problems
from .registry import NativeRegistry
from .types import check as check_value
from .types import type_label

SCHEMA_VERSIONS = (3, 4)
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
RETURNS = ("completed", "partial")
TOP_KEYS = {3: {"schemaVersion", "id", "revision", "registry", "entry", "data", "nodes"},
            4: {"schemaVersion", "id", "revision", "registry", "entry", "data", "nodes", "returns"}}
DATA_KEYS = {"type", "input", "literal"}
NODE_KEYS = {
    "task": {"kind", "handler", "in", "out", "next"},
    "agent": {"kind", "handler", "role", "skill", "in", "out", "next"},
    "end": {"kind", "handler", "in", "out"},
}
LATER = ("decision", "branch", "merge", "fork", "join", "loop", "wait", "workflowAgent")


def is_native(d: Any) -> bool:
    return isinstance(d, dict) and d.get("schemaVersion") in SCHEMA_VERSIONS


def native_releases(regs: dict[str, Any]) -> dict[str, NativeRegistry]:
    return {k: v for k, v in regs.items() if getattr(v, "native", False)}


class P(Problems):
    def e(self, path: str, code: str, message: str, node: str | None = None, port: str | None = None,
          edge: dict[str, str] | None = None) -> None:
        self.err(path, message, node, edge, port)
        self.errors[-1]["code"] = code


def _closed(p: P, obj: dict[str, Any], allowed: set[str], required: set[str], path: str, node: str | None = None) -> None:
    for k in obj:
        if k not in allowed:
            p.e(f"{path}.{k}" if path else k, "unknown_field", f"unknown field {k!r} (the format is closed)", node)
    for k in sorted(required - set(obj)):
        p.e(f"{path}.{k}" if path else k, "missing_field", f"{k!r} is required", node)


def validate(d: Any, regs: dict[str, Any]) -> Problems:
    p = P()
    if not isinstance(d, dict):
        p.e("", "not_an_object", "a workflow definition is a JSON object")
        return p
    sv = d.get("schemaVersion")
    if sv not in SCHEMA_VERSIONS:
        p.e("schemaVersion", "bad_schema", "a native graph has schemaVersion 3 or 4")
        return p
    _closed(p, d, TOP_KEYS[sv], TOP_KEYS[sv], "")
    if "id" in d and not (isinstance(d["id"], str) and WF_ID_RE.match(d["id"])):
        p.e("id", "bad_id", "id: lower-case letters, digits, - and _ (at most 64)")
    if "revision" in d and not (isinstance(d["revision"], int) and not isinstance(d["revision"], bool) and d["revision"] >= 1):
        p.e("revision", "bad_revision", "revision is a whole number from 1")
    rels = native_releases(regs)
    reg = rels.get(d.get("registry")) if isinstance(d.get("registry"), str) else None
    if "registry" in d and reg is None:
        p.e("registry", "registry_unavailable", f"native registry release {d.get('registry')!r} is not available on this "
                                                f"host (approved: {', '.join(sorted(rels)) or 'none'})")
    returns = d.get("returns")
    if sv == 4 and "returns" in d:
        if (not isinstance(returns, list) or not returns or len(set(map(str, returns))) != len(returns)
                or any(r not in RETURNS for r in returns)):
            p.e("returns", "bad_returns", "returns is a non-empty list of distinct statuses from completed and partial")
            returns = None
    data = d.get("data")
    nodes = d.get("nodes")
    if not isinstance(data, dict) or not data:
        if "data" in d:
            p.e("data", "bad_data", "data is a non-empty map of data id → data record")
        data = {}
    if not isinstance(nodes, dict) or not nodes:
        if "nodes" in d:
            p.e("nodes", "bad_nodes", "nodes is a non-empty map of node id → node")
        return p
    if reg is None:
        return p

    # ---- data records
    inputs: dict[str, str] = {}
    for did, rec in data.items():
        path = f"data.{did}"
        if not ID_RE.match(did):
            p.e(path, "bad_id", f"data id {did!r}: a letter, then letters, digits and _")
        if did in nodes:
            p.e(path, "id_clash", f"{did!r} is both a data id and a node id (they must be disjoint)", did)
        if not isinstance(rec, dict):
            p.e(path, "bad_data", "a data record is an object {type, input?, literal?}")
            continue
        _closed(p, rec, DATA_KEYS, {"type"}, path)
        t = rec.get("type")
        if isinstance(t, str) and t not in reg.types:
            p.e(f"{path}.type", "unknown_type", f"{t!r} is not a type of {reg.release} (known: {', '.join(sorted(reg.types))})")
        if "input" in rec and "literal" in rec:
            p.e(path, "two_producers", f"{did} has both an input and a literal: give one source")
        if "input" in rec:
            name = rec["input"]
            if not (isinstance(name, str) and ID_RE.match(name)):
                p.e(f"{path}.input", "bad_id", "an input name is a letter, then letters, digits and _")
            elif name in inputs:
                p.e(f"{path}.input", "duplicate_input", f"the run input {name!r} is already bound to {inputs[name]}")
            else:
                inputs[name] = did
        if "literal" in rec and isinstance(t, str) and t in reg.types:
            for x in check_value(rec["literal"], {"ref": t}, reg.types, f"{path}.literal"):
                p.e(x["path"], x["code"], x["message"])

    # ---- nodes
    producers: dict[str, tuple[str, str]] = {}
    consumers: list[tuple[str, str, str]] = []  # (node, port, data id)
    edges: dict[str, list[str]] = {}
    ends: list[str] = []
    for nid, n in nodes.items():
        path = f"nodes.{nid}"
        edges[nid] = []
        if not ID_RE.match(nid):
            p.e(path, "bad_id", f"node id {nid!r}: a letter, then letters, digits and _", nid)
        if not isinstance(n, dict):
            p.e(path, "bad_node", "a node is an object", nid)
            continue
        kind = n.get("kind")
        if kind in LATER:
            p.e(f"{path}.kind", "unsupported_capability",
                f"{kind!r} nodes are not supported by this host build yet (it runs task, agent and end): the draft stays "
                f"editable", nid)
            continue
        if kind not in NODE_KEYS:
            p.e(f"{path}.kind", "unknown_kind", f"unknown node kind {kind!r}", nid)
            continue
        if "inputs" in n or "outputs" in n:
            p.e(f"{path}.{'inputs' if 'inputs' in n else 'outputs'}", "mixed_maps",
                "schema-2 path maps (inputs / outputs) cannot be used in a native graph: bind data with in / out", nid)
        _closed(p, n, NODE_KEYS[kind] | {"inputs", "outputs"}, NODE_KEYS[kind], path, nid)
        hn = n.get("handler")
        h = reg.handlers.get(hn) if isinstance(hn, str) else None
        if h is None:
            p.e(f"{path}.handler", "unknown_handler", f"no handler {hn!r} in {reg.release}", nid)
            continue
        if h.kind != kind:
            p.e(f"{path}.handler", "wrong_kind", f"{h.name} is a {h.kind} handler, not a {kind} one", nid)
            continue
        if kind == "agent":
            assert h.role is not None
            if n.get("role") != h.role.id:
                p.e(f"{path}.role", "bad_binding", f"{reg.release} binds {h.name} to the role {h.role.id}", nid)
            if n.get("skill") != h.role.skill:
                p.e(f"{path}.skill", "bad_binding", f"{reg.release} binds {h.role.id} to the Skill {h.role.skill}", nid)
        if kind == "end":
            ends.append(nid)
        # in
        m_in = n.get("in")
        if not isinstance(m_in, dict):
            if "in" in n:
                p.e(f"{path}.in", "bad_map", "in maps input ports to data ids", nid)
            m_in = {}
        for port, did in m_in.items():
            pp = f"{path}.in.{port}"
            spec = h.inputs.get(port)
            if spec is None:
                p.e(pp, "unknown_port", f"{h.name} has no input port {port!r} (ports: {', '.join(h.inputs) or 'none'})", nid, port)
                continue
            if not isinstance(did, str) or did not in data:
                p.e(pp, "dangling_data", f"{did!r} is not a data id of this graph", nid, port)
                continue
            rec = data[did] if isinstance(data[did], dict) else {}
            t = rec.get("type")
            if isinstance(t, str) and t in reg.types and reg.restricted(t) and not h.trusted:
                p.e(pp, "restricted_transfer", f"{did} has restricted fields ({', '.join(reg.restricted(t))}); only a "
                                               f"trusted projection task may read it", nid, port)
            if t != spec.type:
                p.e(pp, "type_mismatch", f"{h.name}.{port} takes {spec.type} ({type_label(reg.types.get(spec.type))}), "
                                         f"{did} is {t}", nid, port)
            consumers.append((nid, port, did))
        for port, spec in h.inputs.items():
            if spec.required and port not in m_in:
                p.e(f"{path}.in", "missing_port", f"the required input port {port!r} ({spec.type}) is not bound", nid, port)
        # out
        m_out = n.get("out")
        if not isinstance(m_out, dict):
            if "out" in n:
                p.e(f"{path}.out", "bad_map", "out maps output ports to data ids", nid)
            m_out = {}
        if not m_out and "out" in n:
            p.e(f"{path}.out", "no_output", "every node exposes at least one typed output", nid)
        seen_out: dict[str, str] = {}
        for port, did in m_out.items():
            pp = f"{path}.out.{port}"
            spec = h.outputs.get(port)
            if spec is None:
                p.e(pp, "unknown_port", f"{h.name} has no output port {port!r} (ports: {', '.join(h.outputs) or 'none'})", nid, port)
                continue
            if not isinstance(did, str) or did not in data:
                p.e(pp, "dangling_data", f"{did!r} is not a data id of this graph", nid, port)
                continue
            if did in seen_out:
                p.e(pp, "duplicate_output", f"{did} is already bound to the port {seen_out[did]}", nid, port)
            seen_out[did] = port
            rec = data[did] if isinstance(data[did], dict) else {}
            if rec.get("type") != spec.type:
                p.e(pp, "type_mismatch", f"{h.name}.{port} produces {spec.type}, {did} is {rec.get('type')}", nid, port)
            if "input" in rec or "literal" in rec:
                p.e(pp, "two_producers", f"{did} already has a boundary source ({'input' if 'input' in rec else 'literal'})",
                    nid, port)
            elif did in producers:
                a, b = producers[did]
                p.e(pp, "two_producers", f"{did} is already produced by {a}.{b}: a data node has one producer", nid, port)
            else:
                producers[did] = (nid, port)
        for port, spec in h.outputs.items():
            if spec.required and port not in m_out and "out" in n:
                p.e(f"{path}.out", "missing_port", f"the output port {port!r} ({spec.type}) is not bound", nid, port)
        # next
        if kind != "end":
            nx = n.get("next")
            if not isinstance(nx, dict):
                if "next" in n:
                    p.e(f"{path}.next", "bad_routes", "next maps each outcome to one destination", nid)
                continue
            for oc in h.outcomes:
                if oc not in nx:
                    p.e(f"{path}.next", "missing_route", f"the outcome {oc!r} has no route", nid, edge={"from": nid, "outcome": oc})
            for oc, r in nx.items():
                rp = f"{path}.next.{oc}"
                edge = {"from": nid, "outcome": oc}
                if oc not in h.outcomes:
                    p.e(rp, "unknown_outcome", f"{h.name} has no outcome {oc!r} ({', '.join(h.outcomes)})", nid, edge=edge)
                    continue
                if not isinstance(r, dict) or len(r) != 1 or next(iter(r)) not in ("node", "repeat", "exit"):
                    p.e(rp, "bad_route", 'a destination is exactly one of {"node": id}, {"repeat": id} or {"exit": reason}',
                        nid, edge=edge)
                    continue
                (k, v), = r.items()
                if k != "node":
                    p.e(rp, "bad_route", f"a top-level body has no local {k} (repeat and exit belong to a Loop)", nid, edge=edge)
                elif v not in nodes:
                    p.e(rp, "dangling_route", f"no node {v!r}", nid, edge=dict(edge, to=str(v)))
                else:
                    edges[nid].append(v)

    # ---- data without a source
    for did, rec in data.items():
        if isinstance(rec, dict) and "input" not in rec and "literal" not in rec and did not in producers:
            p.e(f"data.{did}", "no_producer", f"{did} has no input, literal or producing output port")

    # ---- graph
    entry = d.get("entry")
    if entry is not None and entry not in nodes:
        p.e("entry", "dangling_route", f"entry {entry!r} is not a node")
        return p
    if sv == 3:
        p.e("schemaVersion", "unsupported_capability",
            "schema 3 runs one top-level Loop followed by End, which this host build does not support yet; a straight-line "
            "body is schema 4")
    cyc = _cycle(edges)
    if cyc:
        p.e(f"nodes.{cyc[0]}", "cycle", "routes form a cycle: " + " → ".join(cyc) + " (use a Loop)", cyc[0],
            edge={"from": cyc[0], "to": cyc[1]})
        return p
    if not isinstance(entry, str):
        return p
    reach = _reach(entry, edges)
    for nid in nodes:
        if nid not in reach:
            p.e(f"nodes.{nid}", "unreachable", f"{nid} cannot be reached from the entry", nid)
    reach_ends = [e for e in ends if e in reach]
    if len(reach_ends) != 1:
        p.e("nodes", "end_count", f"exactly one End must be reachable from the entry ({len(reach_ends)} found)")
    if sv == 4 and isinstance(returns, list) and reach_ends:
        n = nodes[reach_ends[0]]
        h = reg.handlers.get(n.get("handler"))
        if h is not None:
            extra = [s for s in h.statuses if s not in returns]
            missing = [s for s in returns if s not in h.statuses]
            if extra:
                p.e("returns", "undeclared_return", f"the End handler {h.name} may return {', '.join(extra)}, which returns "
                                                    f"does not declare", reach_ends[0])
            if missing:
                p.e("returns", "unproducible_return", f"returns declares {', '.join(missing)}, which {h.name} cannot return",
                    reach_ends[0])
    dom = _dominators(entry, edges, reach)
    for nid, port, did in consumers:
        if did not in producers or nid not in dom:
            continue
        pn, pport = producers[did]
        if pn == nid:
            p.e(f"nodes.{nid}.in.{port}", "cycle", f"{nid} consumes its own output {did}", nid, port)
        elif pn not in dom[nid]:
            p.e(f"nodes.{nid}.in.{port}", "unsatisfied_dependency",
                f"on a path from the entry {nid} runs before {pn}.{pport} produces {did}", nid, port)
    return p


def _cycle(edges: dict[str, list[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        stack.append(n)
        for m in edges.get(n, []):
            if state.get(m) == 1:
                return stack[stack.index(m):] + [m]
            if m not in state and (found := visit(m)):
                return found
        stack.pop()
        state[n] = 2
        return None

    for n in list(edges):
        if n not in state and (found := visit(n)):
            return found
    return None


def _reach(entry: str, edges: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    todo = [entry]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(edges.get(n, []))
    return seen


def _dominators(entry: str, edges: dict[str, list[str]], reach: set[str]) -> dict[str, set[str]]:
    """For each reachable node, the nodes on every path from the entry to it (itself included)."""
    preds: dict[str, set[str]] = {n: set() for n in reach}
    for a, bs in edges.items():
        if a in reach:
            for b in bs:
                preds[b].add(a)
    dom = {n: set(reach) for n in reach}
    dom[entry] = {entry}
    changed = True
    while changed:
        changed = False
        for n in reach:
            if n == entry:
                continue
            new = {n} | (set.intersection(*(dom[q] for q in preds[n])) if preds[n] else set())
            if new != dom[n]:
                dom[n], changed = new, True
    return dom


def inputs_of(d: dict[str, Any]) -> dict[str, str]:
    """The public input ports: run input name → data id."""
    return {r["input"]: did for did, r in (d.get("data") or {}).items() if isinstance(r, dict) and "input" in r}


def producers_of(d: dict[str, Any]) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for nid, n in (d.get("nodes") or {}).items():
        for port, did in (n.get("out") or {}).items():
            out[did] = (nid, port)
    return out


def consumers_of(d: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for nid, n in (d.get("nodes") or {}).items():
        for port, did in (n.get("in") or {}).items():
            out.setdefault(did, []).append((nid, port))
    return out
