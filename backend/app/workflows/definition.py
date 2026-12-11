"""The workflow definition format (schemaVersion 1) and its validation.

    {"schemaVersion": 1, "id": "...", "revision": 1, "entry": "<top-level node>", "nodes": {"<id>": node, ...}}

Nodes (closed: an unknown key is an error):

* `agent` / `task`: `handler`, `next` {outcome: transition}, optional `inputs` {parameter: field} (narrows the
  registry's default mapping to another field of the same type).
* `wait`: the same plus `config` {`event`, `correlateBy` [fields], `timeoutSeconds`}.
* `loop`: `entry`, `maxIterations`, `carry` [fields], `nodes` {…} (its scoped subgraph), `next` {exit reason: top-level
  node}. Loops do not nest (the body runs sequentially).
* `end`: `handler` (a result handler that assembles the terminal output for the exit reason).

A transition is exactly one of {"node": id} (a forward edge in the same scope), {"repeat": id} (the next iteration of
the enclosing loop, at that node) or {"exit": reason} (leave the loop through its `next`). Outside a loop only
{"node"} is allowed. Validation refuses unknown handlers, a handler of another kind, invalid mappings, outcomes
without a route (or routes for outcomes the handler does not have), unknown targets, loops without a bound, and
cycles of forward edges; each error names the offending field (`path`) and, for routes, the edge.
"""

from __future__ import annotations

import re
from typing import Any

from .fields import FIELDS
from .registry import Registry

SCHEMA_VERSION = 1
WF_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
REASON_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_ITERATIONS = 50
MAX_TIMEOUT = 30 * 86400
TOP_KEYS = {"schemaVersion", "id", "revision", "entry", "nodes", "title", "description"}
NODE_KEYS = {
    "agent": {"kind", "handler", "next", "inputs"},
    "task": {"kind", "handler", "next", "inputs"},
    "wait": {"kind", "handler", "next", "inputs", "config"},
    "loop": {"kind", "entry", "maxIterations", "carry", "nodes", "next"},
    "end": {"kind", "handler"},
}
BUDGET_EXHAUSTED = "budget_exhausted"


class Problems:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    def err(self, path: str, message: str, node: str | None = None, edge: dict[str, str] | None = None) -> None:
        self.errors.append({"path": path, "message": message, **({"node": node} if node else {}), **({"edge": edge} if edge else {})})

    def warn(self, path: str, message: str, node: str | None = None) -> None:
        self.warnings.append({"path": path, "message": message, **({"node": node} if node else {})})


def _keys(p: Problems, obj: dict[str, Any], allowed: set[str], required: set[str], path: str, node: str | None = None) -> None:
    for k in obj:
        if k not in allowed:
            p.err(f"{path}.{k}" if path else k, f"unknown field {k!r}", node)
    for k in sorted(required - set(obj)):
        p.err(f"{path}.{k}" if path else k, f"{k!r} is required", node)


def _cycle(edges: dict[str, list[str]]) -> list[str] | None:
    """A cycle of `edges` (as the list of its nodes), or None."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        stack.append(n)
        for m in edges.get(n, []):
            if state.get(m) == 1:
                return stack[stack.index(m):] + [m]
            if m not in state:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        state[n] = 2
        return None

    for n in list(edges):
        if n not in state:
            found = visit(n)
            if found:
                return found
    return None


def validate(d: Any, reg: Registry) -> Problems:
    p = Problems()
    if not isinstance(d, dict):
        p.err("", "a workflow definition is a JSON object")
        return p
    _keys(p, d, TOP_KEYS, {"schemaVersion", "id", "revision", "entry", "nodes"}, "")
    if "schemaVersion" in d and d["schemaVersion"] != SCHEMA_VERSION:
        p.err("schemaVersion", f"schemaVersion must be {SCHEMA_VERSION}")
    if "id" in d and not (isinstance(d["id"], str) and WF_ID_RE.match(d["id"])):
        p.err("id", "id: lower-case letters, digits, - and _ (at most 64)")
    if "revision" in d and not (isinstance(d["revision"], int) and not isinstance(d["revision"], bool) and d["revision"] >= 1):
        p.err("revision", "revision is a whole number from 1")
    for k in ("title", "description"):
        if k in d and not isinstance(d[k], str):
            p.err(k, f"{k} is text")
    nodes = d.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        if "nodes" in d:
            p.err("nodes", "nodes is a non-empty map of node id → node")
        return p
    seen: dict[str, str] = {}
    top_edges: dict[str, list[str]] = {}
    for nid, n in nodes.items():
        _node(p, reg, nodes, None, nid, n, f"nodes.{nid}", seen, top_edges)
    entry = d.get("entry")
    if entry is not None and entry not in nodes:
        p.err("entry", f"entry {entry!r} is not a top-level node")
    cyc = _cycle(top_edges)
    if cyc:
        p.err(f"nodes.{cyc[0]}", "forward edges form a cycle: " + " → ".join(cyc) + " (use a loop and a repeat edge)",
              cyc[0], {"from": cyc[0], "to": cyc[1]})
    # reachability and the end
    if isinstance(entry, str) and entry in nodes:
        reach, todo = set(), [entry]
        while todo:
            n = todo.pop()
            if n in reach:
                continue
            reach.add(n)
            todo.extend(top_edges.get(n, []))
        for nid in nodes:
            if nid not in reach:
                p.warn(f"nodes.{nid}", f"{nid} cannot be reached from the entry", nid)
        if not any(isinstance(nodes[n], dict) and nodes[n].get("kind") == "end" for n in reach):
            p.err("nodes", "no end node can be reached from the entry")
    return p


def _route(p: Problems, path: str, node: str, outcome: str, t: Any, loop: tuple[str, dict[str, Any]] | None,
           scope: dict[str, Any], edges: dict[str, list[str]], nid: str) -> None:
    edge = {"from": node, "outcome": outcome}
    if not isinstance(t, dict) or len(t) != 1 or next(iter(t)) not in ("node", "repeat", "exit"):
        p.err(path, 'a route is exactly one of {"node": id}, {"repeat": id} or {"exit": reason}', node, edge)
        return
    (k, v), = t.items()
    if not isinstance(v, str):
        p.err(path, f"{k} must name a {'reason' if k == 'exit' else 'node'}", node, edge)
        return
    if loop is None and k != "node":
        p.err(path, f"{k!r} is only allowed inside a loop", node, edge)
        return
    if k == "node":
        if v not in scope:
            p.err(path, f"unknown node {v!r}" + (f" in loop {loop[0]}" if loop else ""), node, edge | {"to": v})
        else:
            edges.setdefault(nid, []).append(v)
    elif k == "repeat":
        if v not in scope:
            p.err(path, f"unknown repeat destination {v!r} in loop {loop[0]}", node, edge | {"to": v})  # type: ignore[index]
    else:
        lnext = loop[1].get("next") if loop else None  # type: ignore[index]
        if not REASON_RE.match(v):
            p.err(path, f"exit reason {v!r}: lower-case letters, digits and _", node, edge)
        elif v == BUDGET_EXHAUSTED:
            p.err(path, f"{BUDGET_EXHAUSTED} is taken by the loop itself when the budget runs out", node, edge)
        elif not isinstance(lnext, dict) or v not in lnext:
            p.err(path, f"exit {v!r} has no destination in loop {loop[0]}'s next", node, edge | {"exit": v})  # type: ignore[index]


def _node(p: Problems, reg: Registry, scope: dict[str, Any], loop: tuple[str, dict[str, Any]] | None, nid: str, n: Any,
          path: str, seen: dict[str, str], edges: dict[str, list[str]], top: dict[str, Any] | None = None) -> None:
    full = f"{loop[0]}.{nid}" if loop else nid
    if not NODE_ID_RE.match(nid):
        p.err(path, f"node id {nid!r}: a lower-case letter, then letters, digits and _ (at most 40)", full)
    if nid in seen:
        p.err(path, f"node id {nid!r} is used twice (also {seen[nid]})", full)
    seen[nid] = path
    if not isinstance(n, dict):
        p.err(path, "a node is an object", full)
        return
    kind = n.get("kind")
    if kind not in NODE_KEYS:
        p.err(f"{path}.kind", f"kind must be one of {', '.join(NODE_KEYS)}", full)
        return
    _keys(p, n, NODE_KEYS[kind], NODE_KEYS[kind] - {"inputs", "carry"}, path, full)
    if kind == "loop":
        _loop(p, reg, nid, n, path, seen, edges, loop, scope)
        return
    h = reg.handlers.get(n.get("handler")) if isinstance(n.get("handler"), str) else None
    if "handler" in n and h is None:
        p.err(f"{path}.handler", f"unknown handler {n.get('handler')!r}", full)
        return
    if h is None:
        return
    if h.kind != kind:
        p.err(f"{path}.handler", f"{h.name} is a {h.kind} handler, not a {kind} one", full)
        return
    if kind == "end":
        return
    nxt = n.get("next")
    if not isinstance(nxt, dict):
        if "next" in n:
            p.err(f"{path}.next", "next is a map of outcome → route", full)
        return
    for o in nxt:
        if o not in h.outcomes:
            p.err(f"{path}.next.{o}", f"{o!r} is not an outcome of {h.name} ({', '.join(h.outcomes)})", full, {"from": full, "outcome": o})
    for o in h.outcomes:
        if o not in nxt:
            p.err(f"{path}.next.{o}", f"outcome {o!r} of {h.name} has no route", full, {"from": full, "outcome": o})
        else:
            _route(p, f"{path}.next.{o}", full, o, nxt[o], loop, scope, edges, nid)
    for k, v in (n.get("inputs") or {}).items() if isinstance(n.get("inputs"), dict) else ():
        src = h.inputs.get(k)
        if src is None:
            p.err(f"{path}.inputs.{k}", f"{h.name} has no input {k!r}", full)
        elif src.startswith("view:"):
            p.err(f"{path}.inputs.{k}", f"input {k!r} is computed by the runtime ({src[5:]}) and cannot be mapped", full)
        elif not isinstance(v, str) or v not in FIELDS:
            p.err(f"{path}.inputs.{k}", f"unknown field {v!r}", full)
        elif FIELDS[v].type_name != FIELDS[src].type_name:
            p.err(f"{path}.inputs.{k}", f"{v} is {FIELDS[v].type_name}, {k} needs {FIELDS[src].type_name}", full)
    if "inputs" in n and not isinstance(n["inputs"], dict):
        p.err(f"{path}.inputs", "inputs is a map of input → field", full)
    if kind == "wait":
        c = n.get("config")
        if not isinstance(c, dict):
            if "config" in n:
                p.err(f"{path}.config", "config is an object", full)
            return
        _keys(p, c, {"event", "correlateBy", "timeoutSeconds"}, {"event", "correlateBy", "timeoutSeconds"}, f"{path}.config", full)
        ev = h.event
        assert ev is not None
        if "event" in c and c["event"] != ev.type:
            p.err(f"{path}.config.event", f"{h.name} waits for {ev.type!r}", full)
        cb = c.get("correlateBy")
        if "correlateBy" in c and (not isinstance(cb, list) or not cb or any(x not in ev.correlation for x in cb)):
            p.err(f"{path}.config.correlateBy", f"correlateBy: a non-empty list of {', '.join(ev.correlation)}", full)
        t = c.get("timeoutSeconds")
        if "timeoutSeconds" in c and not (isinstance(t, int) and not isinstance(t, bool) and 1 <= t <= MAX_TIMEOUT):
            p.err(f"{path}.config.timeoutSeconds", f"timeoutSeconds: 1 to {MAX_TIMEOUT}", full)


def _loop(p: Problems, reg: Registry, lid: str, n: dict[str, Any], path: str, seen: dict[str, str],
          top_edges: dict[str, list[str]], outer: tuple[str, dict[str, Any]] | None, top: dict[str, Any]) -> None:
    if outer is not None:
        p.err(path, f"a loop inside a loop ({outer[0]}) is not supported", lid)
        return
    mi = n.get("maxIterations")
    if not (isinstance(mi, int) and not isinstance(mi, bool) and 1 <= mi <= MAX_ITERATIONS):
        p.err(f"{path}.maxIterations", f"maxIterations bounds the loop: 1 to {MAX_ITERATIONS}", lid)
    inner = n.get("nodes")
    if not isinstance(inner, dict) or not inner:
        p.err(f"{path}.nodes", "a loop has a non-empty map of nodes", lid)
        return
    edges: dict[str, list[str]] = {}
    for cid, c in inner.items():
        _node(p, reg, inner, (lid, n), cid, c, f"{path}.nodes.{cid}", seen, edges)
    if n.get("entry") not in inner:
        p.err(f"{path}.entry", f"entry {n.get('entry')!r} is not a node of loop {lid}", lid)
    writes = {w for c in inner.values() if isinstance(c, dict) and isinstance(c.get("handler"), str)
              and c["handler"] in reg.handlers for w in reg.handlers[c["handler"]].writes}
    carry = n.get("carry", [])
    if not isinstance(carry, list):
        p.err(f"{path}.carry", "carry is a list of fields", lid)
        carry = []
    for i, f in enumerate(carry):
        if f not in FIELDS:
            p.err(f"{path}.carry.{i}", f"unknown field {f!r}", lid)
        elif FIELDS[f].input:
            p.err(f"{path}.carry.{i}", f"{f} is a run input (always kept)", lid)
        elif f not in writes:
            p.err(f"{path}.carry.{i}", f"no node of loop {lid} writes {f}", lid)
    repeats = any(isinstance(c, dict) and isinstance(c.get("next"), dict)
                  and any(isinstance(t, dict) and "repeat" in t for t in c["next"].values()) for c in inner.values())
    nxt = n.get("next")
    if not isinstance(nxt, dict):
        p.err(f"{path}.next", "next is a map of exit reason → top-level node", lid)
        return
    for reason, target in nxt.items():
        if not REASON_RE.match(reason):
            p.err(f"{path}.next.{reason}", f"exit reason {reason!r}: lower-case letters, digits and _", lid)
        if not isinstance(target, str) or target not in top:
            p.err(f"{path}.next.{reason}", f"exit {reason!r} goes to unknown top-level node {target!r}", lid,
                  {"from": lid, "exit": reason, "to": str(target)})
            continue
        if target == lid:
            p.err(f"{path}.next.{reason}", f"exit {reason!r} goes back into the loop (use a repeat edge)", lid,
                  {"from": lid, "exit": reason, "to": target})
        top_edges.setdefault(lid, []).append(target)
        t = top[target]
        h = reg.handlers.get(t.get("handler")) if isinstance(t, dict) and t.get("kind") == "end" else None
        if h is not None and reason not in h.statuses:
            p.err(f"{path}.next.{reason}", f"{h.name} has no terminal status for exit {reason!r}", lid,
                  {"from": lid, "exit": reason, "to": target})
    if repeats and BUDGET_EXHAUSTED not in nxt:
        p.err(f"{path}.next.{BUDGET_EXHAUSTED}", f"loop {lid} repeats, so it needs a destination for {BUDGET_EXHAUSTED}", lid,
              {"from": lid, "exit": BUDGET_EXHAUSTED})
    used = {t["exit"] for c in inner.values() if isinstance(c, dict) and isinstance(c.get("next"), dict)
            for t in c["next"].values() if isinstance(t, dict) and "exit" in t}
    for reason in nxt:
        if reason != BUDGET_EXHAUSTED and reason not in used:
            p.warn(f"{path}.next.{reason}", f"no node of loop {lid} exits with {reason!r}", lid)
    cyc = _cycle(edges)
    if cyc:
        p.err(f"{path}.nodes.{cyc[0]}", "forward edges form a cycle: " + " → ".join(cyc) + " (use a repeat edge)",
              f"{lid}.{cyc[0]}", {"from": f"{lid}.{cyc[0]}", "to": cyc[1]})


def handlers_used(d: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for n in d.get("nodes", {}).values():
        if n.get("kind") == "loop":
            out |= {c["handler"] for c in n.get("nodes", {}).values() if "handler" in c}
        elif "handler" in n:
            out.add(n["handler"])
    return out


def find_node(d: dict[str, Any], loop: str | None, nid: str) -> dict[str, Any]:
    return d["nodes"][loop]["nodes"][nid] if loop else d["nodes"][nid]
