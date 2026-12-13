"""The workflow definition format (schemaVersion 2; schema 1 is imported through the compatibility manifest) and its
validation.

    {"schemaVersion": 2, "id": "...", "revision": 4, "registry": "reference@4", "entry": "<top-level node>",
     "nodes": {"<id>": node, ...}}

`registry` names an immutable registry release (registry.default_releases); every handler resolves within it, and an
optional `registryDigest` must equal the release's manifest digest. Nodes (closed: an unknown key is an error):

* `agent`: `handler`, `role`, `skill` (the manifest's binding: the handler's role and one of its Skill revisions),
  `next` {outcome: route}, optional `inputs` {port: "input.<field>" | "state.<field>"} and `outputs` {port:
  "state.<field>"}. An explicit map replaces that side's defaults and must supply every required port.
* `task`: the same without `role` / `skill`. `wait`: plus `config` {`event`, `correlateBy`, `timeoutSeconds`}.
* `loop`: `entry`, `maxIterations`, `carry` [state fields], `nodes` {…} (its scoped subgraph), `next` {exit reason:
  top-level node}. Loops do not nest (the body runs sequentially).
* `end`: `handler` (the result handler: it seals the output for the exit reason and renders it).

A route is exactly one of {"node": id} (a forward edge in the same scope), {"repeat": id} (the next iteration of the
enclosing loop) or {"exit": reason}. Validation refuses duplicate keys, unknown fields, unknown releases, handlers or
targets, a role or Skill the manifest does not bind, invalid port maps (type, readers, write ownership, missing
required ports), outcomes without a route, unreachable nodes, unbounded loops, invalid carry names, a repeat into a
node whose required state the loop does not carry, forward-edge cycles, an exit whose reason the result contract
does not grant on that route (an `approved` edge cannot manufacture a full release) and a route into a privileged
step that does not carry its grant. Each error names the offending field (`path`), node and, for routes, the edge.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Iterator

from .registry import CURRENT_RELEASE, LEGACY_RELEASE, Handler, Registry, _norm

SCHEMA_VERSION = 2
SCHEMA_VERSIONS = (1, 2)
# The host-approved compatibility manifest: the registry release a schema-1 definition resolves against (once, at
# import). Its handlers, role and Skill bindings and port defaults come from that release's manifest.
COMPAT_MANIFEST = {"schema1": LEGACY_RELEASE}
WF_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
REASON_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
PATH_RE = re.compile(r"^(input|state)\.[A-Za-z][A-Za-z0-9_]*$")
MAX_ITERATIONS = 50
MAX_TIMEOUT = 30 * 86400
TOP_KEYS = {"schemaVersion", "id", "revision", "entry", "nodes", "title", "description", "registry", "registryDigest"}
NODE_KEYS = {
    "agent": {"kind", "handler", "role", "skill", "next", "inputs", "outputs"},
    "task": {"kind", "handler", "next", "inputs", "outputs"},
    "wait": {"kind", "handler", "next", "inputs", "outputs", "config"},
    "loop": {"kind", "entry", "maxIterations", "carry", "nodes", "next"},
    "end": {"kind", "handler"},
}
OPTIONAL_KEYS = {"inputs", "outputs", "carry"}
V1_NODE_KEYS = {k: v - {"role", "skill", "outputs"} for k, v in NODE_KEYS.items()}
BUDGET_EXHAUSTED = "budget_exhausted"
_DUP = "\x00duplicates"


class Problems:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    def err(self, path: str, message: str, node: str | None = None, edge: dict[str, str] | None = None,
            port: str | None = None) -> None:
        self.errors.append({"path": path, "message": message, **({"node": node} if node else {}),
                            **({"edge": edge} if edge else {}), **({"port": port} if port else {})})

    def warn(self, path: str, message: str, node: str | None = None) -> None:
        self.warnings.append({"path": path, "message": message, **({"node": node} if node else {})})


Releases = dict[str, Registry]


def _releases(regs: Registry | Releases) -> Releases:
    return {regs.release: regs} if isinstance(regs, Registry) else regs


# --------------------------------------------------------------------------- parsing (duplicate keys)
def parse(text: str | bytes) -> tuple[Any, Problems]:
    """JSON text as a definition; a key given twice in one object is an error at its path."""
    p = Problems()

    def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        dups: list[str] = []
        for k, v in pairs:
            if k in out:
                dups.append(k)
            out[k] = v
        if dups:
            out[_DUP] = dups
        return out

    try:
        d = json.loads(text, object_pairs_hook=hook)
    except ValueError as exc:
        p.err("", f"not valid JSON: {exc}")
        return None, p

    native = isinstance(d, dict) and d.get("schemaVersion") in (3, 4)

    def walk(v: Any, path: str) -> None:
        if isinstance(v, dict):
            for k in v.pop(_DUP, []):
                at = f"{path}.{k}" if path else k
                node = _node_of(at)
                case = path.rsplit(".", 1)[-1] in ("next", "cases")
                p.err(at, f"duplicate key {k!r}", node.replace(".", "/") if node and native else node)
                p.errors[-1] |= {"code": "duplicate_case" if case else "duplicate_key",
                                 "repair": f"keep one route for the case {k!r}" if case else f"keep one {k!r} entry"}
            for k, x in v.items():
                walk(x, f"{path}.{k}" if path else k)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}.{i}")

    walk(d, "")
    return d, p


def _node_of(path: str) -> str | None:
    parts = path.split(".")
    if len(parts) >= 4 and parts[0] == "nodes" and parts[2] == "nodes":
        return f"{parts[1]}.{parts[3]}"
    return parts[1] if len(parts) >= 2 and parts[0] == "nodes" else None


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


def _reach(entry: str, edges: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    todo = [entry]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(edges.get(n, []))
    return seen


# --------------------------------------------------------------------------- schema 1 → 2 (once, at import)
def upgrade(d: dict[str, Any], regs: Registry | Releases) -> tuple[dict[str, Any], Problems]:
    """A schema-1 definition resolved against the compatibility manifest: the release, each agent node's role and Skill
    binding and the full port maps. An ambiguous or missing binding is an error naming the node and the binding."""
    p = Problems()
    out = copy.deepcopy(d)
    release = COMPAT_MANIFEST["schema1"]
    reg = _releases(regs).get(release)
    if reg is None:
        p.err("schemaVersion", f"schema 1 resolves against {release}, which this host does not provide")
        return out, p
    out["schemaVersion"] = SCHEMA_VERSION
    out["registry"] = release

    def fix(path: str, full: str, n: Any) -> None:
        if not isinstance(n, dict):
            return
        for k in n:
            if k in ("role", "skill", "outputs"):
                p.err(f"{path}.{k}", f"unknown field {k!r} in schema 1", full)
        h = reg.handlers.get(n.get("handler")) if isinstance(n.get("handler"), str) else None
        if n.get("kind") in ("agent", "task", "wait") and h is None:
            p.err(f"{path}.handler", f"no binding for handler {n.get('handler')!r} in the compatibility manifest ({release})", full)
            return
        if h is None:
            return
        if n.get("kind") == "agent":
            if h.role is None:
                p.err(f"{path}.role", f"{h.name} has no role binding in {release}", full)
                return
            n["role"], n["skill"] = h.role.id, h.role.skill_ref
        if isinstance(n.get("inputs"), dict):
            m = {}
            for port, src in h.inputs.items():
                if src.startswith("view."):
                    continue
                v = n["inputs"].get(port)
                if isinstance(v, str) and v in reg.fields:
                    m[port] = _norm(v, reg.fields)
                elif v is None:
                    m[port] = src
                else:
                    m[port] = v
            for port in n["inputs"]:
                if port not in m:
                    m[port] = n["inputs"][port]
            n["inputs"] = m

    for nid, n in (out.get("nodes") or {}).items() if isinstance(out.get("nodes"), dict) else ():
        fix(f"nodes.{nid}", nid, n)
        if isinstance(n, dict) and n.get("kind") == "loop" and isinstance(n.get("nodes"), dict):
            for cid, c in n["nodes"].items():
                fix(f"nodes.{nid}.nodes.{cid}", f"{nid}.{cid}", c)
    return out, p


def prepare(d: Any, regs: Registry | Releases, resolve: Any = None) -> tuple[Any, Problems]:
    """The schema-2 form of `d` (schema 1 resolved once through the compatibility manifest) and its problems. A
    native graph (schema 3 / 4) is validated by `native.grammar` and stays as it is (`resolve(id, revision)`: the
    stored definitions its calls name)."""
    if isinstance(d, dict) and d.get("schemaVersion") in (3, 4):
        from .native import grammar

        return d, grammar.validate(d, _releases(regs), resolve)
    if isinstance(d, dict) and d.get("schemaVersion") == 1:
        d2, p1 = upgrade(d, regs)
        if d2.get("schemaVersion") == 1:
            return d2, p1
        p = validate(d2, regs)
        p.errors = p1.errors + p.errors
        return d2, p
    return d, validate(d, regs)


# --------------------------------------------------------------------------- validation
def validate(d: Any, regs: Registry | Releases, resolve: Any = None) -> Problems:
    regs = _releases(regs)
    if isinstance(d, dict) and d.get("schemaVersion") in (1, 3, 4):
        return prepare(d, regs, resolve)[1]
    p = Problems()
    if not isinstance(d, dict):
        p.err("", "a workflow definition is a JSON object")
        return p
    _keys(p, d, TOP_KEYS, {"schemaVersion", "id", "revision", "entry", "nodes", "registry"}, "")
    if "schemaVersion" in d and d["schemaVersion"] not in SCHEMA_VERSIONS:
        p.err("schemaVersion", f"schemaVersion must be {SCHEMA_VERSION} (or 1, imported through the compatibility manifest)")
    if "id" in d and not (isinstance(d["id"], str) and WF_ID_RE.fullmatch(d["id"])):
        p.err("id", "id: lower-case letters, digits, - and _ (at most 64)")
    if "revision" in d and not (isinstance(d["revision"], int) and not isinstance(d["revision"], bool) and d["revision"] >= 1):
        p.err("revision", "revision is a whole number from 1")
    for k in ("title", "description"):
        if k in d and not isinstance(d[k], str):
            p.err(k, f"{k} is text")
    reg = regs.get(d.get("registry")) if isinstance(d.get("registry"), str) else None
    if "registry" in d and reg is None:
        p.err("registry", f"registry release {d.get('registry')!r} is not available on this host "
                          f"(approved: {', '.join(sorted(k for k, r in regs.items() if not getattr(r, 'native', False)))})")
    if getattr(reg, "native", False):
        p.err("registry", f"{reg.release} is a native release: its graphs use schemaVersion 3 or 4 (typed data nodes)")
        reg = None
    if reg is not None and "registryDigest" in d and d["registryDigest"] != reg.digest:
        p.err("registryDigest", f"digest mismatch: {reg.release} is {reg.digest}, the definition names {d['registryDigest']}")
    nodes = d.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        if "nodes" in d:
            p.err("nodes", "nodes is a non-empty map of node id → node")
        return p
    if reg is None:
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
    if isinstance(entry, str) and entry in nodes:
        reach = _reach(entry, top_edges)
        for nid in nodes:
            if nid not in reach:
                p.err(f"nodes.{nid}", f"{nid} cannot be reached from the entry", nid)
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


def port_map(h: Handler, n: dict[str, Any]) -> dict[str, str]:
    """The node's input ports → typed paths (the explicit map, else the manifest defaults; runtime views always)."""
    views = {p: s for p, s in h.inputs.items() if s.startswith("view.")}
    m = n.get("inputs")
    if isinstance(m, dict):
        return {**views, **{k: v for k, v in m.items() if isinstance(v, str)}}
    return dict(h.inputs)


def out_map(h: Handler, n: dict[str, Any]) -> dict[str, str]:
    m = n.get("outputs")
    return {k: v for k, v in m.items() if isinstance(v, str)} if isinstance(m, dict) else dict(h.outputs)


def _ports(p: Problems, reg: Registry, h: Handler, n: dict[str, Any], path: str, full: str) -> None:
    if "inputs" in n and not isinstance(n["inputs"], dict):
        p.err(f"{path}.inputs", "inputs is a map of port → typed path", full)
    if isinstance(n.get("inputs"), dict):
        for k, v in n["inputs"].items():
            src = h.inputs.get(k)
            where = f"{path}.inputs.{k}"
            if src is None:
                p.err(where, f"{h.name} has no input port {k!r}", full, port=k)
            elif src.startswith("view."):
                p.err(where, f"input {k!r} is computed by the runtime ({src[5:]}) and cannot be mapped", full, port=k)
            elif not isinstance(v, str) or not PATH_RE.match(v):
                p.err(where, f"{v!r}: a typed path such as input.question or state.draft (dot-separated identifiers)", full, port=k)
            elif reg.path_field(v) is None:
                p.err(where, f"unknown field path {v!r}", full, port=k)
            else:
                f = reg.path_field(v)
                assert f is not None
                if f.type_name != reg.input_type(src):
                    p.err(where, f"{v} is {f.type_name}, port {k} needs {reg.input_type(src)}", full, port=k)
                elif f.readers is not None and h.name not in f.readers:
                    p.err(where, f"{h.name} ({h.identity}) may not read {v}", full, port=k)
        for k, src in h.inputs.items():
            if not src.startswith("view.") and k not in h.optional and k not in n["inputs"]:
                p.err(f"{path}.inputs.{k}", f"required input port {k!r} of {h.name} is missing from the explicit map", full, port=k)
    if "outputs" in n and not isinstance(n["outputs"], dict):
        p.err(f"{path}.outputs", "outputs is a map of port → state path", full)
    if isinstance(n.get("outputs"), dict):
        for k, v in n["outputs"].items():
            dflt = h.outputs.get(k)
            where = f"{path}.outputs.{k}"
            if dflt is None:
                p.err(where, f"{h.name} has no output port {k!r}", full, port=k)
            elif not isinstance(v, str) or not v.startswith("state.") or not PATH_RE.match(v) or reg.path_field(v) is None:
                p.err(where, f"{v!r}: a writable state path such as state.draft", full, port=k)
            else:
                f = reg.path_field(v)
                assert f is not None
                if f.type_name != reg.fields[dflt[6:]].type_name:
                    p.err(where, f"{v} is {f.type_name}, port {k} writes {reg.fields[dflt[6:]].type_name}", full, port=k)
                elif f.writers is not None and h.name not in f.writers:
                    p.err(where, f"{h.name} does not own {v} (written by {', '.join(f.writers) or 'the engine'})", full, port=k)
        for k in h.outputs:
            if k not in n["outputs"]:
                p.err(f"{path}.outputs.{k}", f"output port {k!r} of {h.name} is missing from the explicit map", full, port=k)


def _node(p: Problems, reg: Registry, scope: dict[str, Any], loop: tuple[str, dict[str, Any]] | None, nid: str, n: Any,
          path: str, seen: dict[str, str], edges: dict[str, list[str]]) -> None:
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
    _keys(p, n, NODE_KEYS[kind], NODE_KEYS[kind] - OPTIONAL_KEYS, path, full)
    if kind == "loop":
        _loop(p, reg, nid, n, path, seen, edges, loop, scope)
        return
    h = reg.handlers.get(n.get("handler")) if isinstance(n.get("handler"), str) else None
    if "handler" in n and h is None:
        p.err(f"{path}.handler", f"unknown handler {n.get('handler')!r} in {reg.release}", full)
        return
    if h is None:
        return
    if h.kind != kind:
        p.err(f"{path}.handler", f"{h.name} is a {h.kind} handler, not a {kind} one", full)
        return
    if kind == "end":
        return
    if kind == "agent":
        assert h.role is not None
        if "role" in n and n["role"] != h.role.id:
            p.err(f"{path}.role", f"role {n['role']!r} is not authorized for {h.name} in {reg.release} (binding: {h.role.id})", full)
        if "skill" in n and n["skill"] not in h.role.skills:
            p.err(f"{path}.skill", f"Skill {n['skill']!r} is not bound to role {h.role.id} in {reg.release} "
                                   f"({', '.join(h.role.skills)})", full)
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
    _ports(p, reg, h, n, path, full)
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


def _handler(reg: Registry, n: Any) -> Handler | None:
    return reg.handlers.get(n.get("handler")) if isinstance(n, dict) and isinstance(n.get("handler"), str) else None


def _loop(p: Problems, reg: Registry, lid: str, n: dict[str, Any], path: str, seen: dict[str, str],
          top_edges: dict[str, list[str]], outer: tuple[str, dict[str, Any]] | None, top: dict[str, Any]) -> None:
    if outer is not None:
        p.err(path, f"a loop inside a loop ({outer[0]}) is not supported", lid)
        return
    mi = n.get("maxIterations")
    if not (isinstance(mi, int) and not isinstance(mi, bool) and 1 <= mi <= MAX_ITERATIONS):
        p.err(f"{path}.maxIterations", f"maxIterations bounds the loop: a whole number from 1 to {MAX_ITERATIONS} (got {mi!r})", lid)
    inner = n.get("nodes")
    if not isinstance(inner, dict) or not inner:
        p.err(f"{path}.nodes", "a loop has a non-empty map of nodes", lid)
        return
    edges: dict[str, list[str]] = {}
    for cid, c in inner.items():
        _node(p, reg, inner, (lid, n), cid, c, f"{path}.nodes.{cid}", seen, edges)
    entry = n.get("entry")
    if entry not in inner:
        p.err(f"{path}.entry", f"entry {entry!r} is not a node of loop {lid}", lid)
    writes = {t[6:] for c in inner.values() if (h := _handler(reg, c)) is not None for t in out_map(h, c).values()
              if isinstance(t, str) and t.startswith("state.")}
    carry = n.get("carry", [])
    if not isinstance(carry, list):
        p.err(f"{path}.carry", "carry is a list of state fields", lid)
        carry = []
    for i, f in enumerate(carry):
        if not isinstance(f, str) or f not in reg.fields:
            p.err(f"{path}.carry.{i}", f"unknown field {f!r}", lid)
        elif reg.fields[f].input:
            p.err(f"{path}.carry.{i}", f"{f} is a run input (always kept)", lid)
        elif f in carry[:i]:
            p.err(f"{path}.carry.{i}", f"{f} is carried twice", lid)
        elif f not in writes:
            p.err(f"{path}.carry.{i}", f"no node of loop {lid} writes {f}", lid)
    nxt = n.get("next")
    if not isinstance(nxt, dict):
        p.err(f"{path}.next", "next is a map of exit reason → top-level node", lid)
        return
    # routes: repeats, reachability, carry availability, grants and terminal bindings
    repeats: list[tuple[str, str, str]] = []  # (from, outcome, to)
    incoming: dict[str, list[tuple[str, str, str]]] = {}  # node → [(from, outcome, kind)]
    all_edges: dict[str, list[str]] = {}
    exits: list[tuple[str, str, str]] = []  # (from, outcome, reason)
    for cid, c in inner.items():
        if not isinstance(c, dict) or not isinstance(c.get("next"), dict):
            continue
        for o, t in c["next"].items():
            if not isinstance(t, dict) or len(t) != 1:
                continue
            (k, v), = t.items()
            if k in ("node", "repeat") and v in inner:
                all_edges.setdefault(cid, []).append(v)
                incoming.setdefault(v, []).append((cid, o, k))
                if k == "repeat":
                    repeats.append((cid, o, v))
            elif k == "exit" and isinstance(v, str):
                exits.append((cid, o, v))
    if entry in inner:
        reach = _reach(entry, all_edges)
        for cid in inner:
            if cid not in reach:
                p.err(f"{path}.nodes.{cid}", f"{lid}.{cid} cannot be reached from the loop entry {entry}", f"{lid}.{cid}")
    if reg.init_state:
        for frm, o, to in repeats:
            h = _handler(reg, inner[to])
            if h is None:
                continue
            need = sorted({f for port, src in port_map(h, inner[to]).items() if port not in h.optional
                           for f in reg.path_reads(src)} - set(carry))
            if need:
                p.err(f"{path}.carry", f"the repeat {frm} → {to} needs {', '.join(need)} carried into the next iteration",
                      lid, {"from": f"{lid}.{frm}", "outcome": o, "to": f"{lid}.{to}"})
    for cid, c in inner.items():
        h = _handler(reg, c)
        if h is None or not h.requires:
            continue
        if cid == entry:
            p.err(f"{path}.entry", f"{lid}.{cid} ({h.name}) needs {', '.join(h.requires)}, which no route into the loop carries", f"{lid}.{cid}")
        for frm, o, k in incoming.get(cid, []):
            hf = _handler(reg, inner[frm])
            granted = set(hf.grants.get(o, ())) if hf else set()
            missing = [g for g in h.requires if g not in granted]
            if missing:
                p.err(f"{path}.nodes.{frm}.next.{o}", f"{lid}.{cid} ({h.name}) needs the grant {', '.join(missing)}, "
                      f"which outcome {o!r} of {lid}.{frm} does not carry", f"{lid}.{frm}",
                      {"from": f"{lid}.{frm}", "outcome": o, "to": f"{lid}.{cid}"})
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
        he = reg.handlers.get(t.get("handler")) if isinstance(t, dict) and t.get("kind") == "end" else None
        if he is not None and reason not in he.statuses:
            p.err(f"{path}.next.{reason}", f"{he.name} has no terminal status for exit {reason!r}", lid,
                  {"from": lid, "exit": reason, "to": target})
    for frm, o, reason in exits:
        target = nxt.get(reason)
        t = top.get(target) if isinstance(target, str) else None
        he = reg.handlers.get(t.get("handler")) if isinstance(t, dict) and t.get("kind") == "end" else None
        grant = he.privileged.get(reason) if he else None
        hf = _handler(reg, inner.get(frm))
        if grant and hf is not None and grant not in hf.grants.get(o, ()):
            p.err(f"{path}.nodes.{frm}.next.{o}", f"exit {reason!r} needs the result contract's grant {grant!r}, which "
                  f"outcome {o!r} of {hf.name} does not carry", f"{lid}.{frm}",
                  {"from": f"{lid}.{frm}", "outcome": o, "exit": reason})
    if repeats and BUDGET_EXHAUSTED not in nxt:
        p.err(f"{path}.next.{BUDGET_EXHAUSTED}", f"loop {lid} repeats, so it needs a destination for {BUDGET_EXHAUSTED}", lid,
              {"from": lid, "exit": BUDGET_EXHAUSTED})
    used = {r for _, _, r in exits}
    for reason in nxt:
        if reason != BUDGET_EXHAUSTED and reason not in used:
            p.warn(f"{path}.next.{reason}", f"no node of loop {lid} exits with {reason!r}", lid)
    cyc = _cycle(edges)
    if cyc:
        p.err(f"{path}.nodes.{cyc[0]}", "forward edges form a cycle: " + " → ".join(cyc) + " (use a repeat edge)",
              f"{lid}.{cyc[0]}", {"from": f"{lid}.{cyc[0]}", "to": cyc[1]})


# --------------------------------------------------------------------------- helpers
def handlers_used(d: dict[str, Any]) -> set[str]:
    return {n["handler"] for _, _, n in iter_nodes(d) if "handler" in n}


def iter_nodes(d: dict[str, Any]) -> Iterator[tuple[str, str | None, dict[str, Any]]]:
    """(node path, loop id, node) of every node: "review_loop", "review_loop.research", "result"."""
    for nid, n in (d.get("nodes") or {}).items():
        yield nid, None, n
        if n.get("kind") == "loop":
            for cid, c in (n.get("nodes") or {}).items():
                yield f"{nid}.{cid}", nid, c


def find_node(d: dict[str, Any], loop: str | None, nid: str) -> dict[str, Any]:
    return d["nodes"][loop]["nodes"][nid] if loop else d["nodes"][nid]


def release_of(d: dict[str, Any]) -> str:
    return d.get("registry") or (COMPAT_MANIFEST["schema1"] if d.get("schemaVersion") == 1 else CURRENT_RELEASE)
