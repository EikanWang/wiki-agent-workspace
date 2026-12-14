"""The derived data view of a schema-2 definition (requirements V7, contracts/Native.md §C, acceptance CAN-12).

A V4 definition keeps its executable form: nodes, `next` routes and optional port maps resolved by its registry
release. The canvas draws its data as a derived, read-only view computed here from that release:

    data node      one per run input or state field a node reads or writes (its id is the field name)
    producers      one version per writing node port (`<node path>.<port>`): where several handlers update one state
                   field, each keeps its own producer-port version; a run input is produced by `input`
    readers        each reading node port with the resolved read: the producer versions that may reach it along the
                   control routes (`next`, a repeat, a Loop's entry and exits), plus `input` or `init`

Nothing here is stored or executed. Only the canvas state of a data node (folded, position) is saved, and only in
the layout (`layout.data`), so moving or folding never changes the definition, its revision or a run.
"""

from __future__ import annotations

from typing import Any

from .definition import out_map, port_map
from .registry import CURRENT_RELEASE, Registry, _norm, default_releases


def registry_of(d: dict[str, Any], releases: dict[str, Registry] | None = None) -> Registry | None:
    rels = releases if releases is not None else default_releases()
    return rels.get(str(d.get("registry") or CURRENT_RELEASE))


def _nodes(d: dict[str, Any]) -> list[tuple[str, dict[str, Any], str | None]]:
    """(path, node, its loop) for every node of a schema-2 graph."""
    out: list[tuple[str, dict[str, Any], str | None]] = []
    for k, n in (d.get("nodes") or {}).items():
        if not isinstance(n, dict):
            continue
        out.append((k, n, None))
        for c, m in (n.get("nodes") or {}).items() if isinstance(n.get("nodes"), dict) else ():
            if isinstance(m, dict):
                out.append((f"{k}.{c}", m, k))
    return out


def _target(t: Any) -> dict[str, Any]:
    return {"node": t} if isinstance(t, str) else t if isinstance(t, dict) else {}


def _routes(d: dict[str, Any]) -> dict[str, set[str]]:
    """The control successors of each node path."""
    top = d.get("nodes") or {}
    succ: dict[str, set[str]] = {}
    for path, n, loop in _nodes(d):
        s = succ.setdefault(path, set())
        if n.get("kind") == "loop":
            if n.get("entry"):
                s.add(f"{path}.{n['entry']}")
            for t in (n.get("next") or {}).values():
                if _target(t).get("node") in top:
                    s.add(_target(t)["node"])
            continue
        for t in (n.get("next") or {}).values():
            t = _target(t)
            if loop is None:
                if t.get("node") in top:
                    s.add(t["node"])
            elif t.get("node") or t.get("repeat"):
                s.add(f"{loop}.{t.get('node') or t.get('repeat')}")
            elif t.get("exit") is not None:
                s.add(loop)  # the Loop's exit routes lead on
    return succ


def _reach(succ: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    todo = list(succ.get(start, ()))
    while todo:
        x = todo.pop()
        if x not in seen:
            seen.add(x)
            todo.extend(succ.get(x, ()))
    return seen


def derive(d: dict[str, Any], reg: Registry) -> list[dict[str, Any]]:
    """The derived data nodes of a schema-2 definition, in field order of first use."""
    recs: dict[str, dict[str, Any]] = {}

    def rec(name: str) -> dict[str, Any] | None:
        f = reg.fields.get(name)
        if f is None:
            return None
        if name not in recs:
            recs[name] = {"id": name, "type": f.type_name, "input": f.input, "derived": True,
                          "readers": [], "producers": [{"version": "input", "node": None, "port": None}] if f.input else [],
                          "visibility": list(f.readers) if f.readers is not None else None}
        return recs[name]

    nodes = [(p, n, reg.handlers.get(str(n.get("handler") or ""))) for p, n, _ in _nodes(d)]
    for path, n, h in nodes:
        if h is None:
            continue
        for port, src in port_map(h, n).items():
            try:
                src = _norm(src, reg.fields)
            except KeyError:
                continue
            via = src if src.startswith("view.") else None
            names = reg.views[src[5:]].reads if via and src[5:] in reg.views else (src.split(".")[1],) if not via else ()
            for name in names:
                r = rec(name)
                if r is not None:
                    r["readers"].append({"node": path, "port": port, **({"via": via} if via else {})})
        for port, tgt in out_map(h, n).items():
            if tgt.startswith("state.") and (r := rec(tgt.split(".")[1])) is not None:
                r["producers"].append({"version": f"{path}.{port}", "node": path, "port": port})
    succ = _routes(d)
    reach = {p: _reach(succ, p) for p, _, _ in nodes}
    for r in recs.values():
        for rd in r["readers"]:
            reads = [p["version"] for p in r["producers"] if p["node"] is None or rd["node"] in reach.get(p["node"], ())]
            if not r["input"] and reg.init_state and "." in rd["node"]:  # each Loop iteration starts at `init`
                reads.insert(0, "init")
            rd["reads"] = reads
    return list(recs.values())


def ids(d: dict[str, Any]) -> set[str]:
    """The data ids a schema-2 layout may hold canvas state for."""
    reg = registry_of(d)
    return {r["id"] for r in derive(d, reg)} if reg is not None else set()
