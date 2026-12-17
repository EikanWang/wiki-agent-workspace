"""The native graph format (schema 3 and its schema-4 composition extension) and its validation.

    {"schemaVersion": 3 | 4, "id", "revision", "registry": "<native release>", "entry": "<node>",
     "returns": ["completed", "partial"…],                       (schema 4 only: a non-empty unique subset)
     "data": {"<id>": {"type": "<release type>", "input"?: "<run input name>", "required"?: false | "literal"?: <value>}},
     "nodes": {"<id>": node}}

Every object is closed. Nodes bind data with `in` {port: data id} and `out` {port: data id}; schema-2 path maps
(`inputs` / `outputs`) cannot be used. A data record has exactly one producer: its `input`, its `literal`, one output
port, a Loop's iteration binding, a Loop slot's `current` or a Loop result (`out`). A run input is required unless its
record says `"required": false`: an optional input may be omitted (it is then absent, never a default or a null), only
optional ports may read it, and a call of the workflow keeps it optional (`call_contract`).

    task      {kind, handler, in, out, next}
    agent     {kind, handler, role, skill, in, out, next}
    end       {kind, handler, in, out}
    decision  {kind, op: eq|ne|lt|lte|gt|gte, in: {left, right}, out: {value}, next: {done}}
    branch    {kind, in: {selector}, out: {selected}, next: {"true", "false"} | {<every enum label>}}
    merge     {kind, branch, cases: {<case>: {<port>: data id}}, out: {<port>: data id}, next: {done}}
              (control only: empty case maps and out {completion})
    fork      {kind, arms: [{id, node}], out: {openedArms}, join}
    join      {kind, fork, in: {<name>: data id}, out: {completedArms}, next: {done}}
    loop      {kind, entry, maxIterations, iteration: <body data id>,
               slots: {<slot>: {initial: <outer data id>, current: <body data id>,
                                feedback: {<repeat destination>: <body data id>}}},
               data, nodes, publish: {<exit>: {<result port>: <body data id>}},
               out: {<result port> | reason: <outer data id>}, next: {<exit>: "<outer node id>"}}

A route is one of {"node": id}, {"repeat": id} (a Loop body: start the next iteration at that body node) or
{"exit": reason} (a Loop body: leave the Loop). This first native profile supports one top-level Loop followed by End
(schema 3 and 4), or a schema-4 top-level body that ends at End and routes with {"node"} only; any other nesting is
refused at its location.

    wait           {kind, handler, in, out, next}   a registered wait handler: its event, correlation and timeout
    workflowAgent  {kind, workflow: {id, revision}, in, out, next}   (schema 4) a call of a child workflow: `in` binds
                   its public inputs, `out` maps each public output (the child End's out ports) to a new data id of
                   this scope and `next` names exactly the child's returns. The reference resolves within this host;
                   an active ancestor (a cycle) and a call deeper than the depth limit (the root counts as 1) are
                   refused with the full reference path.

Besides the shape, validation checks that every required input is available on every path that reaches its consumer
(per outcome, per Branch case at a Merge, per Fork arm at a Join, and across Loop boundaries: a repeat starts a fresh
iteration that sees only the iteration number, the slot values and the outer inputs and constants), that derived
values keep the most restrictive visibility of what they were computed from, and that an input port that needs a
grant is fed by the output that issues it.

Each diagnostic has a `path`, a `code`, a `message` and, where it applies, the `node`, `port`, `edge` and a `repair`.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterator

from ..definition import WF_ID_RE, Problems
from . import inline
from .registry import NativeHandler, NativeRegistry, Port
from .types import RESTRICTED, resolve, restricted_paths, type_label
from .types import check as check_value

SCHEMA_VERSIONS = (3, 4)
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
RETURNS = ("completed", "partial")
TOP_KEYS = {3: {"schemaVersion", "id", "revision", "registry", "entry", "data", "nodes"},
            4: {"schemaVersion", "id", "revision", "registry", "entry", "data", "nodes", "returns", "agents", "agentsMd"}}
OPTIONAL_TOP = {"agents", "agentsMd"}  # schema 4: the Agents placed in the workflow and their shared AGENTS.md (inline.py)
DATA_KEYS = {"type", "input", "literal", "required"}
NODE_KEYS = {
    "task": {"kind", "handler", "in", "out", "next"},
    "agent": {"kind", "handler", "role", "skill", "in", "out", "next"},
    "end": {"kind", "handler", "in", "out"},
    "decision": {"kind", "op", "in", "out", "next"},
    "branch": {"kind", "in", "out", "next"},
    "merge": {"kind", "branch", "cases", "out", "next"},
    "fork": {"kind", "arms", "out", "join"},
    "join": {"kind", "fork", "in", "out", "next"},
    "loop": {"kind", "entry", "maxIterations", "iteration", "slots", "data", "nodes", "publish", "out", "next"},
    "wait": {"kind", "handler", "in", "out", "next"},
    "workflowAgent": {"kind", "workflow", "in", "out", "next"},
}
SLOT_KEYS = {"initial", "current", "feedback"}
HANDLED = ("task", "agent", "end")
CONTROL = ("decision", "branch", "merge", "fork", "join", "loop")
LATER: tuple[str, ...] = ()
MAX_DEPTH = 8  # the call depth limit of the test host (the root counts as 1)
OPS = ("eq", "ne", "lt", "lte", "gt", "gte")
NUMERIC = ("positiveInteger", "integer", "finiteNumber")
BUDGET = "budget_exhausted"
REASON = "reason"
COMPLETION = "completion"


def is_native(d: Any) -> bool:
    return isinstance(d, dict) and type(d.get("schemaVersion")) is int and d["schemaVersion"] in SCHEMA_VERSIONS


def native_releases(regs: dict[str, Any]) -> dict[str, NativeRegistry]:
    return {k: v for k, v in regs.items() if getattr(v, "native", False)}


def _is_id(x: Any) -> bool:
    return isinstance(x, str) and ID_RE.fullmatch(x) is not None


def _map(x: Any) -> dict[str, Any]:
    return x if isinstance(x, dict) else {}


class P(Problems):
    def e(self, path: str, code: str, message: str, node: str | None = None, port: str | None = None,
          edge: dict[str, str] | None = None, repair: str | None = None, **extra: Any) -> None:
        self.err(path, message, node, edge, port)
        self.errors[-1]["code"] = code
        if repair:
            self.errors[-1]["repair"] = repair
        self.errors[-1].update(extra)

    def w(self, path: str, code: str, message: str, node: str | None = None) -> None:
        self.warn(path, message, node)
        self.warnings[-1]["code"] = code


def _closed(p: P, obj: dict[str, Any], allowed: set[str], required: set[str], path: str, node: str | None = None) -> None:
    for k in obj:
        if k not in allowed:
            p.e(f"{path}.{k}" if path else k, "unknown_field", f"unknown field {k!r} (the format is closed)", node,
                repair=f"remove {k!r}")
    for k in sorted(required - set(obj)):
        p.e(f"{path}.{k}" if path else k, "missing_field", f"{k!r} is required", node, repair=f"add {k!r}")


@dataclass
class Sig:
    """What the graph analysis needs of one node."""

    kind: str
    path: str  # its diagnostic path (nodes.tune.nodes.measure)
    ins: list[tuple[str, str, bool, str]] = field(default_factory=list)  # (port, data id, required, diagnostic path)
    gen: dict[str, set[str]] = field(default_factory=dict)  # outcome → the data ids it produces
    routes: list[tuple[str, str, str]] = field(default_factory=list)  # (outcome, node | repeat | exit | arm, target)
    cases: list[str] = field(default_factory=list)  # branch: its case labels
    arms: list[str] = field(default_factory=list)  # fork and join: the arm ids in declaration order
    ref: str | None = None  # merge: its branch; join: its fork; fork: its join
    sel: dict[str, dict[str, str]] = field(default_factory=dict)  # merge: case → {port: data id}
    handler: Any = None


def validate(d: Any, regs: dict[str, Any], resolve: Any = None, stack: tuple[str, ...] = ()) -> Problems:
    """The problems of `d`. `resolve(id, revision)` returns a stored definition (or None): what a `workflowAgent`
    calls; `stack` is the chain of active callers (their `id@revision`), outermost first."""
    p = P()
    if not isinstance(d, dict):
        p.e("", "not_an_object", "a workflow definition is a JSON object")
        return p
    sv = d.get("schemaVersion")
    if type(sv) is not int or sv not in SCHEMA_VERSIONS:
        p.e("schemaVersion", "bad_schema", "a native graph has schemaVersion 3 or 4 (a whole number)")
        return p
    _closed(p, d, TOP_KEYS[sv], TOP_KEYS[sv] - OPTIONAL_TOP, "")
    if "id" in d and not (isinstance(d["id"], str) and WF_ID_RE.fullmatch(d["id"])):
        p.e("id", "bad_id", "id: lower-case letters, digits, - and _ (at most 64)")
    if "revision" in d and not (type(d["revision"]) is int and d["revision"] >= 1):
        p.e("revision", "bad_revision", "revision is a whole number from 1")
    rels = native_releases(regs)
    reg = rels.get(d.get("registry")) if isinstance(d.get("registry"), str) else None
    if "registry" in d and reg is None:
        p.e("registry", "registry_unavailable", f"native registry release {d.get('registry')!r} is not available on this "
                                                f"host (approved: {', '.join(sorted(rels)) or 'none'})",
            repair="pick an approved native release")
    if sv == 4 and "returns" in d:
        r = d["returns"]
        if (not isinstance(r, list) or not r or any(not isinstance(x, str) or x not in RETURNS for x in r)
                or len(set(r)) != len(r)):
            p.e("returns", "bad_returns", "returns is a non-empty list of distinct statuses from completed and partial")
    if "entry" in d and not isinstance(d["entry"], str):
        p.e("entry", "bad_entry", "entry is the id of the node the run starts at", repair="name a top-level node")
    data, nodes = d.get("data"), d.get("nodes")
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
    if sv == 4 and "agentsMd" in d:  # the workflow's shared AGENTS.md files
        for x in inline.file_problems(d["agentsMd"], "agentsMd"):
            p.e(x.pop("path"), x.pop("code"), x.pop("message"), repair=x.pop("repair", None))
    if sv == 4 and "agents" in d:  # Agents placed in this workflow: checked, then composed with the release
        for x in inline.problems(d["agents"], reg, regs, inline.shared_of(d)):
            x = dict(x)
            p.e(x.pop("path"), x.pop("code"), x.pop("message"), repair=x.pop("repair", None), **x)
        reg = inline.compose(reg, inline.agents_of(d), regs, inline.shared_of(d))
    v = _V(d, data, nodes, reg, p, sv)
    v.resolve, v.stack = resolve, stack
    v.max_depth = int(getattr(resolve, "max_depth", MAX_DEPTH) or MAX_DEPTH)
    v.run()
    return p


def interface_of(d: dict[str, Any]) -> tuple[dict[str, str], dict[str, str], list[str]] | None:
    """A schema-4 definition's public interface: input name → type, output port → type (the End's out) and its
    returns; None without exactly one End."""
    nodes = _map(d.get("nodes"))
    ends = [n for n in nodes.values() if isinstance(n, dict) and n.get("kind") == "end"]
    if len(ends) != 1:
        return None
    recs = all_data(d)
    ins = {r["input"]: r.get("type") for r in _map(d.get("data")).values() if isinstance(r, dict) and isinstance(r.get("input"), str)}
    outs = {port: recs.get(did, {}).get("type") for port, did in _map(ends[0].get("out")).items() if isinstance(did, str)}
    return ins, outs, [x for x in d.get("returns") or [] if isinstance(x, str)]


def optional_inputs(d: dict[str, Any]) -> set[str]:
    """The run inputs of `d` that may be omitted (their record says `"required": false`)."""
    return {r["input"] for r in _map(d.get("data")).values()
            if isinstance(r, dict) and isinstance(r.get("input"), str) and r.get("required") is False}


def call_contract(d: dict[str, Any], reg: NativeRegistry) -> NativeHandler | None:
    """The typed contract of a call of `d`: its public inputs (required unless the child's input record says
    `"required": false`), its public outputs (written together for every declared return) and one outcome per return.
    A composite node loads no Skill and has no handler of its own."""
    face = interface_of(d)
    if face is None:
        return None
    ins, outs, returns = face
    if any(not isinstance(t, str) or t not in reg.types for t in (*ins.values(), *outs.values())):
        return None
    optional = optional_inputs(d)
    ident = f"{d.get('id')}@{d.get('revision')}"
    return NativeHandler(f"workflow:{ident}", "workflowAgent", f"Workflow {ident}", "a child workflow invocation",
                         inputs={k: Port(t, k not in optional) for k, t in ins.items()},
                         outputs={k: Port(t) for k, t in outs.items()},
                         outcomes={r: tuple(outs) for r in returns}, run=lambda *a: None, identity=f"workflow:{ident}")


class _V:
    """One validation pass over a native definition."""

    def __init__(self, d: dict[str, Any], data: dict[str, Any], nodes: dict[str, Any], reg: NativeRegistry, p: P, sv: int):
        self.d, self.data, self.nodes, self.reg, self.p, self.sv = d, data, nodes, reg, p, sv
        self.recs: dict[str, dict[str, Any]] = {}  # data id → its record (outer and body: the ids are disjoint)
        self.home: dict[str, str] = {}  # data id → "" (outer) or the Loop that declares it
        self.dpath: dict[str, str] = {}  # data id → its diagnostic path
        self.source: dict[str, str] = {}  # data id → its one producer, as text
        self.prod: dict[str, tuple[str, str, str]] = {}  # data id → (scope prefix, node id, port) of a node output
        self.issued: dict[str, str] = {}  # data id → the grant its producing port issues
        self.readers: dict[str, list[str]] = {}  # data id → "node path.port" of each reader
        self.plain: list[tuple[str, str, str, str, Any]] = []  # (diagnostic path, node, port, data id, handler): its reads
        self.selectors: list[tuple[str, str, str]] = []  # (diagnostic path, node, data id): Branch selectors
        self.arm_of: dict[tuple[str, str], tuple[str, str]] = {}  # (scope prefix, node id) → (fork, arm)
        self.resolve: Any = None  # (workflow id, revision) → definition | None
        self.stack: tuple[str, ...] = ()
        self.max_depth = MAX_DEPTH
        self.node_ids = {k for k in nodes if isinstance(k, str)}
        for n in nodes.values():
            if isinstance(n, dict) and isinstance(n.get("nodes"), dict):
                self.node_ids |= {k for k in n["nodes"] if isinstance(k, str)}

    # ---------------------------------------------------------------- the pass
    def run(self) -> None:
        p, d = self.p, self.d
        inputs: dict[str, str] = {}
        self.declare(self.data, "", "data", inputs)
        for nid, n in self.nodes.items():
            if isinstance(n, dict) and n.get("kind") == "loop" and isinstance(n.get("data"), dict):
                self.declare(n["data"], nid, f"nodes.{nid}.data", inputs)
        sigs = self.scope(self.nodes, "nodes", "", None)
        self.shape(sigs)
        entry = d.get("entry")
        if isinstance(entry, str) and entry not in self.nodes:
            p.e("entry", "dangling_route", f"entry {entry!r} is not a node", repair="name a top-level node")
        elif isinstance(entry, str):
            reach = self.graph(sigs, entry, self.constants(), "", "nodes", None)
            ends = [nid for nid, s in sigs.items() if s.kind == "end" and nid in reach]
            if reach and len(ends) != 1:
                p.e("nodes", "end_count", f"exactly one End must be reachable from the entry ({len(ends)} found)",
                    repair="route every path to one End")
            if self.sv == 4 and isinstance(d.get("returns"), list) and len(ends) == 1 and not p.errors:
                h, returns = sigs[ends[0]].handler, d["returns"]
                extra = [s for s in h.statuses if s not in returns]
                missing = [s for s in returns if s not in h.statuses]
                if extra:
                    p.e("returns", "undeclared_return", f"the End handler {h.name} may return {', '.join(extra)}, which "
                                                        f"returns does not declare", ends[0])
                if missing:
                    p.e("returns", "unproducible_return", f"returns declares {', '.join(missing)}, which {h.name} cannot "
                                                          f"return", ends[0])
        for did, rec in self.recs.items():
            if did not in self.source:
                p.e(self.dpath[did], "no_producer", f"{did} has no input, literal or producing output port",
                    repair="bind it to an output port, give it an input name or a literal, or remove it")
            elif ("input" in rec or "literal" in rec) and did not in self.readers:
                p.w(self.dpath[did], "unused_data", f"nothing reads {did} ({self.source[did]})")
        self.authority()

    def constants(self) -> set[str]:
        """The outer data every activation may read: run inputs and literals (an optional run input may be absent)."""
        return {did for did, r in self.recs.items() if self.home[did] == "" and ("input" in r or "literal" in r)
                and r.get("required") is not False}

    # ---------------------------------------------------------------- data records
    def declare(self, data: dict[str, Any], home: str, path: str, inputs: dict[str, str]) -> None:
        p, reg = self.p, self.reg
        for did, rec in data.items():
            dp = f"{path}.{did}"
            if not _is_id(did):
                p.e(dp, "bad_id", f"data id {did!r}: a letter, then letters, digits and _")
            if did in self.node_ids:
                p.e(dp, "id_clash", f"{did!r} is both a data id and a node id (they must be disjoint)", did,
                    repair="rename the data record")
            if did in self.dpath:
                p.e(dp, "id_clash", f"{did!r} is also declared at {self.dpath[did]} (outer and body data ids are disjoint)",
                    repair="rename one of them")
                continue
            self.dpath[did], self.home[did] = dp, home
            self.recs[did] = rec if isinstance(rec, dict) else {}
            if not isinstance(rec, dict):
                p.e(dp, "bad_data", "a data record is an object {type, input?, literal?}")
                self.source[did] = "an invalid record"
                continue
            _closed(p, rec, DATA_KEYS, {"type"}, dp)
            t = rec.get("type")
            if "type" in rec and not isinstance(t, str):
                p.e(f"{dp}.type", "bad_type", "type is the name of a type of the release",
                    repair=f"use one of: {', '.join(sorted(reg.types))}")
            elif isinstance(t, str) and t not in reg.types:
                p.e(f"{dp}.type", "unknown_type", f"{t!r} is not a type of {reg.release}",
                    repair=f"use one of: {', '.join(sorted(reg.types))}")
            if "input" in rec and "literal" in rec:
                p.e(dp, "two_producers", f"{did} has both an input and a literal", repair="keep one source")
            if home and ("input" in rec or "literal" in rec):
                p.e(dp, "scope_violation", f"{did} is body data of the Loop {home}: run inputs and literals are declared on "
                                           f"the outer data map (a body reads them directly)",
                    repair="move the record to the outer data map")
            if "required" in rec and not ("input" in rec and isinstance(rec["required"], bool)):
                p.e(f"{dp}.required", "bad_data", "required (true or false) applies to a run input only",
                    repair="remove required, or give the record an input name")
            if "input" in rec:
                name = rec["input"]
                if not _is_id(name):
                    p.e(f"{dp}.input", "bad_id", "an input name is a letter, then letters, digits and _")
                elif name in inputs:
                    p.e(f"{dp}.input", "duplicate_input", f"the run input {name!r} is already bound to {inputs[name]}",
                        repair="give each data record its own input name")
                else:
                    inputs[name] = did
                self.source[did] = f"the run input {name}" if isinstance(name, str) else "a run input"
            elif "literal" in rec:
                if isinstance(t, str) and t in reg.types:
                    for x in check_value(rec["literal"], {"ref": t}, reg.types, f"{dp}.literal"):
                        p.e(x["path"], x["code"], x["message"])
                self.source[did] = "its literal"

    def tname(self, did: str) -> str | None:
        t = self.recs.get(did, {}).get("type")
        return t if isinstance(t, str) and t in self.reg.types else None

    def rtype(self, did: str) -> dict[str, Any] | None:
        t = self.tname(did)
        try:
            return resolve({"ref": t}, self.reg.types) if t else None
        except KeyError:
            return None

    def label(self, t: str | None) -> str:
        try:
            return f"{t} ({type_label(resolve({'ref': t}, self.reg.types))})" if t else "an unknown type"
        except KeyError:
            return str(t)

    def mismatch(self, pp: str, what: str, want: str | None, did: str, nid: str, port: str | None) -> None:
        """`did` does not have the type `want`: a unit mismatch when only the unit differs."""
        have = self.tname(did)
        if want is None or have is None:
            return  # an unknown type is reported where it is declared
        a, b = resolve({"ref": want}, self.reg.types), resolve({"ref": have}, self.reg.types)
        if a.get("kind") == b.get("kind") == "scalar" and a.get("base") == b.get("base") and a.get("unit") != b.get("unit"):
            self.p.e(pp, "unit_mismatch", f"{what} is {self.label(want)}, {did} is {self.label(have)}: the units differ and "
                                          f"nothing converts them implicitly", nid, port,
                     repair=f"bind a {want} value, or convert {did} with a registered task")
        else:
            self.p.e(pp, "type_mismatch", f"{what} is {self.label(want)}, {did} is {self.label(have)}", nid, port,
                     repair=f"bind a {want} value")

    def bind(self, did: Any, home: str, pp: str, nid: str, port: str | None, write: bool = False) -> bool:
        """Whether a node of the scope `home` may bind `did` (diagnosed when not)."""
        if not isinstance(did, str) or did not in self.recs:
            where = f"nodes.{home}.data" if home else "data"
            self.p.e(pp, "dangling_data", f"{did!r} is not a data id of this graph", nid, port,
                     repair=f"declare it under {where}, or bind an existing data id")
            return False
        h, rec = self.home[did], self.recs[did]
        if h == home or (not write and home and h == "" and ("input" in rec or "literal" in rec)):
            return True
        if write:
            msg, fix = (f"{did} belongs to {'the Loop ' + h if h else 'the outer graph'}: a node writes the data of its own "
                        f"scope"), "bind an id of this scope (a Loop exports through publish and out)"
        elif home:
            msg, fix = (f"{did} is outer data that is neither a run input nor a literal: a Loop body reads it through a "
                        f"slot"), f"add a slot of {home} with initial {did}"
        else:
            msg, fix = f"{did} is body data of the Loop {h}: only its declared results leave it", f"publish it from {h}"
        self.p.e(pp, "scope_violation", msg, nid, port, repair=fix)
        return False

    def produce(self, did: str, who: str, pp: str, nid: str, port: str | None = None) -> bool:
        if did in self.source:
            self.p.e(pp, "two_producers", f"{did} is already produced by {self.source[did]}: a data node has one producer",
                     nid, port, repair="give this output its own data id, or join alternative writers with a Merge")
            return False
        self.source[did] = who
        return True

    def read(self, did: str, who: str) -> None:
        self.readers.setdefault(did, []).append(who)

    # ---------------------------------------------------------------- one scope
    def scope(self, nodes: dict[str, Any], path: str, prefix: str, loop: str | None) -> dict[str, Sig]:
        p = self.p
        sigs: dict[str, Sig] = {}
        for nid, n in nodes.items():
            np, me = f"{path}.{nid}", f"{prefix}{nid}"
            if not _is_id(nid):
                p.e(np, "bad_id", f"node id {nid!r}: a letter, then letters, digits and _", me)
            if not isinstance(n, dict):
                p.e(np, "bad_node", "a node is an object", me)
                continue
            kind = n.get("kind")
            if isinstance(kind, str) and kind in LATER:
                p.e(f"{np}.kind", "unsupported_capability", f"{kind!r} nodes are not supported by this host build (it runs "
                                                            f"task, agent, decision, branch, merge, fork, join, loop and "
                                                            f"end): the draft stays editable", me)
                continue
            if not isinstance(kind, str) or kind not in NODE_KEYS:
                p.e(f"{np}.kind", "unknown_kind", f"unknown node kind {kind!r}", me,
                    repair=f"use one of: {', '.join(NODE_KEYS)}")
                continue
            for k in ("inputs", "outputs"):
                if k in n:
                    p.e(f"{np}.{k}", "mixed_maps", f"schema-2 path maps ({k}) cannot be used in a native graph", me,
                        repair="bind data with in / out")
            _closed(p, {k: v for k, v in n.items() if k not in ("inputs", "outputs")}, NODE_KEYS[kind], NODE_KEYS[kind], np, me)
            if loop is not None and kind in ("loop", "end"):
                p.e(f"{np}.kind", "unsupported_nesting", f"{'a Loop inside the Loop ' + loop if kind == 'loop' else 'End'} "
                                                         f"({me}): this profile runs one top-level Loop followed by End",
                    me, repair="move it to the top level")
                continue
            s = getattr(self, f"_{kind}")(nid, n, np, prefix, loop or "", nodes)
            if s is not None:
                sigs[nid] = s
        return sigs

    def shape(self, sigs: dict[str, Sig]) -> None:
        """The profile: one top-level Loop followed by End, or (schema 4) a top-level body without a Loop."""
        loops = [nid for nid, s in sigs.items() if s.kind == "loop"]
        if not loops and self.sv == 3:
            self.p.e("nodes", "unsupported_nesting", "schema 3 runs one top-level Loop followed by End: this graph has no "
                                                     "Loop", repair="group the body into a Loop, or use schemaVersion 4")
        if not loops:
            return
        for nid, n in self.nodes.items():
            kind = n.get("kind") if isinstance(n, dict) else None
            if nid != loops[0] and kind != "end":
                self.p.e(f"nodes.{nid}", "unsupported_nesting",
                         f"{nid} ({kind}) stands beside the Loop {loops[0]}: this profile runs one top-level Loop followed "
                         f"by End", nid, repair=f"move {nid} into the body of {loops[0]}")
        if self.d.get("entry") in self.nodes and self.d.get("entry") != loops[0]:
            self.p.e("entry", "unsupported_nesting", f"the run enters at the Loop {loops[0]} in this profile",
                     repair=f"set entry to {loops[0]}")

    def routes(self, n: dict[str, Any], np: str, me: str, nid: str, outcomes: list[str], what: str, nodes: dict[str, Any],
               loop: str, sig: Sig, missing: str = "missing_route") -> None:
        """`next`: exactly one destination per outcome."""
        p = self.p
        nx = n.get("next")
        if not isinstance(nx, dict):
            if "next" in n:
                p.e(f"{np}.next", "bad_routes", "next maps each outcome to one destination", me)
            return
        for oc in outcomes:
            if oc not in nx:
                p.e(f"{np}.next", missing, f"the {what} {oc!r} has no route", me, edge={"from": me, "outcome": oc},
                    repair=f"add next.{oc}")
        for oc, r in nx.items():
            rp, edge = f"{np}.next.{oc}", {"from": me, "outcome": str(oc)}
            if oc not in outcomes:
                p.e(rp, {"outcome": "unknown_outcome", "case": "unknown_case"}.get(what, f"unknown_{what}"),
                    f"{me} has no {what} {oc!r} ({', '.join(outcomes) or 'none'})", me, edge=edge, repair=f"remove next.{oc}")
                continue
            if (not isinstance(r, dict) or len(r) != 1 or next(iter(r)) not in ("node", "repeat", "exit")
                    or not isinstance(next(iter(r.values())), str)):
                p.e(rp, "bad_route", 'a destination is exactly one of {"node": id}, {"repeat": id} or {"exit": reason}',
                    me, edge=edge)
                continue
            (k, v), = r.items()
            if k != "node" and not loop:
                p.e(rp, "bad_route", f"a top-level body has no local {k} (repeat and exit belong to a Loop)", me, edge=edge,
                    repair='route with {"node": id}')
            elif k != "exit" and v not in nodes:
                p.e(rp, "dangling_route", f"no node {v!r} in this {'Loop body' if loop else 'graph'}", me,
                    edge=dict(edge, to=v), repair="route to an existing node of the same scope")
            else:
                sig.routes.append((oc, k, v))

    def out(self, n: dict[str, Any], np: str, me: str, nid: str, prefix: str, home: str, port: str,
            ok: Any, what: str) -> str | None:
        """The data id the control node's one output `port` produces (None: not bound, diagnosed)."""
        m = n.get("out")
        if not isinstance(m, dict) or set(m) != {port}:
            if "out" in n:
                self.p.e(f"{np}.out", "bad_map", f"out binds exactly the port {port!r} ({what})", me, port,
                         repair=f"bind out.{port} to a data id")
            return None
        did, pp = m[port], f"{np}.out.{port}"
        if not self.bind(did, home, pp, me, port, write=True):
            return None
        t = self.rtype(did)
        if t is not None and not ok(t):
            self.p.e(pp, "type_mismatch", f"{me}.{port} is {what}; {did} is {self.label(self.tname(did))}", me, port,
                     repair=f"bind a data record whose type is {what}")
        if not self.produce(did, f"{me}.{port}", pp, me, port):
            return None
        self.prod[did] = (prefix, nid, port)
        return did

    # ---------------------------------------------------------------- handler nodes
    def _handled(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, reg, me, kind = self.p, self.reg, f"{prefix}{nid}", n["kind"]
        hn = n.get("handler")
        h = reg.handlers.get(hn) if isinstance(hn, str) else None
        if h is None:
            p.e(f"{np}.handler", "unknown_handler", f"no handler {hn!r} in {reg.release}", me,
                repair=f"use one of: {', '.join(sorted(k for k, x in reg.handlers.items() if x.kind == kind)) or 'none'}")
            return None
        if h.kind != kind:
            p.e(f"{np}.handler", "wrong_kind", f"{h.name} is a {h.kind} handler, not a {kind} one", me,
                repair=f"set kind to {h.kind}")
            return None
        if kind == "agent":
            assert h.role is not None
            if n.get("role") != h.role.id:
                p.e(f"{np}.role", "bad_binding", f"{reg.release} binds {h.name} to the role {h.role.id}", me,
                    repair=f"set role to {h.role.id}")
            if n.get("skill") != h.role.skill:
                p.e(f"{np}.skill", "bad_binding", f"{reg.release} binds {h.role.id} to the Skill {h.role.skill}", me,
                    repair=f"set skill to {h.role.skill}")
        return self._ports(nid, n, np, prefix, home, nodes, h)

    def _ports(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any],
               h: NativeHandler) -> Sig:
        """A handled node's (or a call's) port bindings and routes against its typed contract `h`."""
        p, me, kind = self.p, f"{prefix}{nid}", n["kind"]
        call = kind == "workflowAgent"
        sig = Sig(kind, np, handler=h)
        m_in = n.get("in")
        if not isinstance(m_in, dict):
            if "in" in n:
                p.e(f"{np}.in", "bad_map", "in maps input ports to data ids", me)
            m_in = {}
        for port, did in m_in.items():
            pp = f"{np}.in.{port}"
            spec = h.inputs.get(port)
            if spec is None:
                p.e(pp, "unknown_port", f"{h.name} has no {'public input' if call else 'input port'} {port!r} (ports: "
                                        f"{', '.join(h.inputs) or 'none'})", me, port, repair=f"remove in.{port}")
                continue
            if not self.bind(did, home, pp, me, port):
                continue
            if self.tname(did) != spec.type:
                self.mismatch(pp, f"{h.name}.{port}", spec.type, did, me, port)
            sig.ins.append((port, did, spec.required, pp))
            self.read(did, f"{me}.{port}")
            self.plain.append((pp, me, port, did, h))
        for port, spec in h.inputs.items():
            if spec.required and port not in m_in:
                p.e(f"{np}.in", "missing_input" if call else "missing_port",
                    f"the required input {'of ' + h.name + ' ' if call else 'port '}{port!r} ({spec.type}) is not bound", me,
                    port, repair=f"bind in.{port} to a {spec.type} value")
        m_out = n.get("out")
        if not isinstance(m_out, dict):
            if "out" in n:
                p.e(f"{np}.out", "bad_map", "out maps output ports to data ids", me)
            m_out = {}
        if not m_out and "out" in n:
            p.e(f"{np}.out", "no_output", "every node exposes at least one typed output", me)
        bound: dict[str, str] = {}
        seen: dict[str, str] = {}
        for port, did in m_out.items():
            pp = f"{np}.out.{port}"
            spec = h.outputs.get(port)
            if spec is None:
                p.e(pp, "unknown_port", f"{h.name} has no {'public output' if call else 'output port'} {port!r} (ports: "
                                        f"{', '.join(h.outputs) or 'none'}"
                                        + ("; internal values of a child never cross its boundary)" if call else ")"),
                    me, port, repair=f"remove out.{port}")
                continue
            if not self.bind(did, home, pp, me, port, write=True):
                continue
            if did in seen:
                p.e(pp, "duplicate_output", f"{did} is already bound to the port {seen[did]}: each output port has its own "
                                            f"data node", me, port, repair="bind a distinct data id")
                continue
            seen[did] = port
            if self.tname(did) != spec.type:
                self.mismatch(pp, f"{h.name}.{port}", spec.type, did, me, port)
            if self.produce(did, f"{me}.{port}", pp, me, port):
                bound[port] = did
                self.prod[did] = (prefix, nid, port)
                if spec.grant:
                    self.issued[did] = spec.grant
        for port, spec in h.outputs.items():
            if spec.required and port not in m_out and "out" in n:
                p.e(f"{np}.out", "missing_port", f"the output port {port!r} ({spec.type}) is not bound", me, port,
                    repair=f"bind out.{port} to a {spec.type} data record")
        sig.gen = {oc: {bound[x] for x in ports if x in bound} for oc, ports in h.outcomes.items()}
        if kind != "end":
            self.routes(n, np, me, nid, list(h.outcomes), "return" if call else "outcome", nodes, home, sig)
        return sig

    _task = _agent = _end = _wait = _handled

    # ---------------------------------------------------------------- composition (schema 4)
    def _workflowAgent(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str,
                       nodes: dict[str, Any]) -> Sig | None:
        """A call of a child workflow: the exact reference resolves (within this host) to a schema-4 definition of the
        same release that is neither an active ancestor nor deeper than the call depth limit; its public inputs and
        outputs are then bound like the ports of a handler, and `next` names exactly its declared returns."""
        p, me = self.p, f"{prefix}{nid}"
        ref = n.get("workflow")
        if self.sv != 4:
            p.e(f"{np}.kind", "unsupported_capability", "a workflowAgent needs schemaVersion 4 (composition)", me,
                repair="set schemaVersion to 4 and declare returns")
            return None
        if not (isinstance(ref, dict) and set(ref) == {"id", "revision"} and isinstance(ref.get("id"), str)
                and WF_ID_RE.fullmatch(ref["id"]) and type(ref.get("revision")) is int and ref["revision"] >= 1):
            if "workflow" in n:
                p.e(f"{np}.workflow", "bad_reference", "workflow is exactly {id, revision}: a stable workflow id and a "
                                                       "positive revision (no floating names)", me,
                    repair='name the child as {"id": "<workflow>", "revision": <n>}')
            return None
        ident = f"{ref['id']}@{ref['revision']}"
        chain = [*self.stack, f"{self.d.get('id')}@{self.d.get('revision')}"]
        if ref["id"] in [x.rsplit("@", 1)[0] for x in chain]:
            path = " → ".join([*chain, ident])
            p.e(f"{np}.workflow", "workflow_cycle", f"{me} calls {ident}, an active ancestor of this call: {path}", me,
                repair="call a different workflow (a Loop provides bounded repetition)", cycle=[*chain, ident])
            return None
        if len(chain) + 1 > self.max_depth:
            path = " → ".join([*chain, ident])
            p.e(f"{np}.workflow", "depth_exceeded", f"calling {ident} at {me} makes the call depth {len(chain) + 1}, "
                                                   f"above the limit {self.max_depth} (the root counts as 1): {path}", me,
                repair="flatten a level of the composition", chain=[*chain, ident])
            return None
        child = self.resolve(ref["id"], ref["revision"]) if self.resolve is not None else None
        if not isinstance(child, dict):
            p.e(f"{np}.workflow", "unknown_workflow", f"{ident} is not a workflow revision this host resolves", me,
                repair="save the child first, or pick an existing revision")
            return None
        if child.get("schemaVersion") != 4:
            p.e(f"{np}.workflow", "not_callable", f"{ident} is schema {child.get('schemaVersion')}: a callable definition is "
                                                  f"schema 4 (an earlier one needs a validated native conversion)", me)
            return None
        if child.get("registry") != self.reg.release:
            p.e(f"{np}.workflow", "registry_mismatch", f"{ident} runs on {child.get('registry')}, this graph on "
                                                       f"{self.reg.release}", me, repair="call a child of the same release")
            return None
        sub = validate(child, {self.reg.release: self.reg}, self.resolve, tuple(chain))
        for e in sub.errors[:1]:
            code = e.get("code") if e.get("code") in ("workflow_cycle", "depth_exceeded") else "child_invalid"
            p.e(f"{np}.workflow", code, f"{ident}: {e.get('path')}: {e.get('message')}", me,
                **{k: e[k] for k in ("cycle", "chain") if k in e})
        if sub.errors:
            return None
        h = call_contract(child, self.reg)
        if h is None:
            p.e(f"{np}.workflow", "child_invalid", f"{ident} has no single End with typed outputs", me)
            return None
        return self._ports(nid, n, np, prefix, home, nodes, h)

    # ---------------------------------------------------------------- control nodes (no handler, no Skill, no authority)
    def ins(self, n: dict[str, Any], np: str, me: str, home: str, ports: tuple[str, ...], sig: Sig) -> dict[str, str]:
        """A control node's fixed input ports, each bound to readable data."""
        m = n.get("in")
        if not isinstance(m, dict):
            if "in" in n:
                self.p.e(f"{np}.in", "bad_map", "in maps input ports to data ids", me)
            return {}
        got: dict[str, str] = {}
        for port, did in m.items():
            pp = f"{np}.in.{port}"
            if port not in ports:
                self.p.e(pp, "unknown_port", f"a {n['kind']} reads {' and '.join(ports)}", me, port, repair=f"remove in.{port}")
            elif self.bind(did, home, pp, me, port):
                got[port] = did
                sig.ins.append((port, did, True, pp))
                self.read(did, f"{me}.{port}")
        for port in ports:
            if port not in m:
                self.p.e(f"{np}.in", "missing_port", f"the input port {port!r} is not bound", me, port,
                         repair=f"bind in.{port}")
        return got

    def _decision(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, me = self.p, f"{prefix}{nid}"
        sig = Sig("decision", np)
        op = n.get("op")
        if "op" in n and (not isinstance(op, str) or op not in OPS):
            p.e(f"{np}.op", "bad_op", f"op is one of {', '.join(OPS)} (a closed comparison, never a script)", me,
                repair="pick one of the six comparisons")
            op = None
        got = self.ins(n, np, me, home, ("left", "right"), sig)
        if len(got) == 2 and op:
            a, b = self.rtype(got["left"]), self.rtype(got["right"])
            pp = f"{np}.in.right"
            if a is not None and b is not None:
                ka, kb = a.get("kind"), b.get("kind")
                if ka not in ("scalar", "enum") or kb not in ("scalar", "enum"):
                    p.e(pp, "not_comparable", f"{me} compares scalar values; {got['left']} is "
                                              f"{self.label(self.tname(got['left']))} and {got['right']} is "
                                              f"{self.label(self.tname(got['right']))}", me, "right",
                        repair="compare scalar fields (project a field out of a record first)")
                elif ka == kb == "scalar" and a.get("base") == b.get("base") and a.get("unit") != b.get("unit"):
                    p.e(pp, "unit_mismatch", f"{me} compares {got['left']} ({self.label(self.tname(got['left']))}) with "
                                             f"{got['right']} ({self.label(self.tname(got['right']))}): the units differ "
                                             f"and nothing converts them implicitly", me, "right",
                        repair=f"compare with a {self.tname(got['left'])} value")
                elif (ka != kb or (ka == "scalar" and a.get("base") != b.get("base"))
                      or (ka == "enum" and self.tname(got["left"]) != self.tname(got["right"]))):
                    p.e(pp, "type_mismatch", f"{me} compares {got['left']} ({self.label(self.tname(got['left']))}) with "
                                             f"{got['right']} ({self.label(self.tname(got['right']))}): the types must "
                                             f"match (no implicit conversion)", me, "right",
                        repair=f"compare with a {self.tname(got['left'])} value")
                elif op in ("lt", "lte", "gt", "gte") and (ka != "scalar" or a.get("base") not in NUMERIC):
                    p.e(f"{np}.op", "not_ordered", f"{op} orders numbers; {got['left']} is "
                                                   f"{self.label(self.tname(got['left']))}", me,
                        repair="use eq or ne, or compare numeric values")
        did = self.out(n, np, me, nid, prefix, home, "value",
                       lambda t: t.get("kind") == "scalar" and t.get("base") == "boolean", "a Boolean")
        sig.gen = {"done": {did} if did else set()}
        self.routes(n, np, me, nid, ["done"], "outcome", nodes, home, sig)
        return sig

    def _branch(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, me = self.p, f"{prefix}{nid}"
        sig = Sig("branch", np)
        got = self.ins(n, np, me, home, ("selector",), sig)
        t = self.rtype(got["selector"]) if got else None
        if t is not None and t.get("kind") == "scalar" and t.get("base") == "boolean":
            sig.cases = ["true", "false"]
        elif t is not None and t.get("kind") == "enum":
            sig.cases = list(t["values"])
        elif t is not None:
            p.e(f"{np}.in.selector", "bad_selector", f"a Branch reads a Boolean or a declared enum; {got['selector']} is "
                                                     f"{self.label(self.tname(got['selector']))}", me, "selector",
                repair="select on a Boolean (a Decision's value) or an enum")
        if got:
            self.selectors.append((f"{np}.in.selector", me, got["selector"]))
        cases = sig.cases
        did = self.out(n, np, me, nid, prefix, home, "selected",
                       lambda x: (x.get("kind") == "scalar" and x.get("base") == "string")
                       or (x.get("kind") == "enum" and set(cases) <= set(x["values"])), "a case label (a string)")
        if sig.cases:
            sig.gen = {c: {did} if did else set() for c in sig.cases}
            self.routes(n, np, me, nid, sig.cases, "case", nodes, home, sig, missing="missing_case")
        return sig

    def _merge(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, me = self.p, f"{prefix}{nid}"
        sig = Sig("merge", np)
        b = n.get("branch")
        bn = nodes.get(b) if isinstance(b, str) else None
        if "branch" in n and not (isinstance(bn, dict) and bn.get("kind") == "branch"):
            p.e(f"{np}.branch", "bad_branch", f"{b!r} is not a Branch of this scope", me, repair="name the matching Branch")
            bn = None
        sig.ref = b if bn is not None else None
        want = [c for c in _map(bn.get("next")) if isinstance(c, str)] if bn is not None else []
        cases, m_out = n.get("cases"), n.get("out")
        if not isinstance(cases, dict):
            if "cases" in n:
                p.e(f"{np}.cases", "bad_map", "cases maps each case of the Branch to {result port: data id}", me)
            cases = {}
        if not isinstance(m_out, dict) or not m_out:
            if "out" in n:
                p.e(f"{np}.out", "no_output", "a Merge exposes its result ports (a control-only Merge: completion)", me,
                    repair="bind out.completion to a Completion data record")
            m_out = {}
        for c in want:
            if c not in cases:
                p.e(f"{np}.cases", "missing_case", f"the case {c!r} of {b} has no bindings", me,
                    repair=f"add cases.{c} (an empty map when the Merge only joins control)")
        control = all(isinstance(m, dict) and not m for m in cases.values())
        ports = [x for x in m_out if not (control and x == COMPLETION)]
        made: set[str] = set()
        for port, did in m_out.items():
            pp = f"{np}.out.{port}"
            if not self.bind(did, home, pp, me, port, write=True):
                continue
            if control and port == COMPLETION and self.tname(did) != "Completion":
                self.mismatch(pp, f"{me}.completion", "Completion", did, me, port)
            if self.produce(did, f"{me}.{port}", pp, me, port):
                made.add(did)
                self.prod[did] = (prefix, nid, port)
        for c, m in cases.items():
            cp = f"{np}.cases.{c}"
            if bn is not None and c not in want:
                p.e(cp, "unknown_case", f"{b} has no case {c!r} ({', '.join(want)})", me, repair=f"remove cases.{c}")
                continue
            if not isinstance(m, dict):
                p.e(cp, "bad_map", "a case maps each result port to that arm's data id", me)
                continue
            for port in ports:
                if port not in m:
                    p.e(cp, "missing_port", f"the case {c!r} gives no value for the result port {port!r} (names agree "
                                            f"across cases)", me, port, repair=f"bind cases.{c}.{port}")
            sig.sel[c] = {}
            for port, did in m.items():
                pp = f"{cp}.{port}"
                if port not in m_out:
                    p.e(pp, "unknown_port", f"{me} has no result port {port!r} ({', '.join(m_out) or 'none'})", me, port,
                        repair=f"add out.{port}, or remove the binding")
                elif self.bind(did, home, pp, me, port):
                    if isinstance(m_out[port], str) and self.tname(did) != self.tname(m_out[port]):
                        self.mismatch(pp, f"{me}.{port}", self.tname(m_out[port]), did, me, port)
                    sig.sel[c][port] = did
                    self.read(did, f"{me}.cases.{c}.{port}")
        sig.gen = {"done": made}
        self.routes(n, np, me, nid, ["done"], "outcome", nodes, home, sig)
        return sig

    def _fork(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, me = self.p, f"{prefix}{nid}"
        sig = Sig("fork", np)
        j = n.get("join")
        jn = nodes.get(j) if isinstance(j, str) else None
        if "join" in n and not (isinstance(jn, dict) and jn.get("kind") == "join" and jn.get("fork") == nid):
            p.e(f"{np}.join", "bad_pair", f"{j!r} is not the Join of this scope that names {nid} as its fork", me,
                repair="pair the Fork with one Join (join / fork name each other)")
        else:
            sig.ref = j if jn is not None else None
        did = self.out(n, np, me, nid, prefix, home, "openedArms", _arm_list, "an ArmList")
        arms = n.get("arms")
        if not isinstance(arms, list) or not arms:
            if "arms" in n:
                p.e(f"{np}.arms", "bad_arms", "arms is a non-empty ordered list of {id, node}", me)
            arms = []
        for i, a in enumerate(arms):
            ap = f"{np}.arms.{i}"
            if not isinstance(a, dict) or set(a) != {"id", "node"} or not _is_id(a["id"]) or not isinstance(a["node"], str):
                p.e(ap, "bad_arms", "an arm is {id, node}", me)
            elif a["id"] in sig.arms:
                p.e(f"{ap}.id", "duplicate_arm", f"the arm id {a['id']!r} is used twice", me, repair="give each arm its own id")
            elif a["node"] not in nodes:
                p.e(f"{ap}.node", "dangling_route", f"no node {a['node']!r} in this scope", me,
                    edge={"from": me, "outcome": a["id"], "to": a["node"]})
            else:
                sig.arms.append(a["id"])
                sig.routes.append((a["id"], "arm", a["node"]))
                sig.gen[a["id"]] = {did} if did else set()
        return sig

    def _join(self, nid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p, me = self.p, f"{prefix}{nid}"
        sig = Sig("join", np)
        f = n.get("fork")
        fn = nodes.get(f) if isinstance(f, str) else None
        if "fork" in n and not (isinstance(fn, dict) and fn.get("kind") == "fork" and fn.get("join") == nid):
            p.e(f"{np}.fork", "bad_pair", f"{f!r} is not the Fork of this scope that names {nid} as its join", me,
                repair="pair the Join with one Fork (join / fork name each other)")
        elif fn is not None:
            sig.ref = f
            sig.arms = [a["id"] for a in fn.get("arms") or [] if isinstance(a, dict) and _is_id(a.get("id"))]
        m = n.get("in")
        if not isinstance(m, dict):
            if "in" in n:
                p.e(f"{np}.in", "bad_map", "in names the values the Join waits for", me)
            m = {}
        for port, did in m.items():
            pp = f"{np}.in.{port}"
            if not _is_id(port):
                p.e(pp, "bad_id", "an input name is a letter, then letters, digits and _", me, port)
            elif self.bind(did, home, pp, me, port):
                sig.ins.append((port, did, True, pp))
                self.read(did, f"{me}.{port}")
        did = self.out(n, np, me, nid, prefix, home, "completedArms", _arm_list, "an ArmList")
        sig.gen = {"done": {did} if did else set()}
        self.routes(n, np, me, nid, ["done"], "outcome", nodes, home, sig)
        return sig

    # ---------------------------------------------------------------- the Loop
    def _loop(self, lid: str, n: dict[str, Any], np: str, prefix: str, home: str, nodes: dict[str, Any]) -> Sig | None:
        p = self.p
        sig = Sig("loop", np)
        body = n.get("nodes")
        if not isinstance(body, dict) or not body:
            if "nodes" in n:
                p.e(f"{np}.nodes", "bad_nodes", "a Loop body is a non-empty map of node id → node", lid)
            return None
        if "data" in n and not isinstance(n["data"], dict):
            p.e(f"{np}.data", "bad_data", "the body data is a map of data id → data record", lid)
        mi = n.get("maxIterations")
        if "maxIterations" in n and not (type(mi) is int and mi >= 1):
            p.e(f"{np}.maxIterations", "bad_limit", "maxIterations is a whole number from 1 (a Loop budget is never null)",
                lid, repair="set a positive iteration limit")
        sigs = self.scope(body, f"{np}.nodes", f"{lid}/", lid)
        base = self.constants()
        it = n.get("iteration")
        if "iteration" in n and self.bind(it, lid, f"{np}.iteration", lid, "iteration", write=True):
            t = self.rtype(it)
            if t is not None and not (t.get("kind") == "scalar" and t.get("base") in ("positiveInteger", "integer")):
                p.e(f"{np}.iteration", "type_mismatch", f"the iteration number is a positive integer; {it} is "
                                                        f"{self.label(self.tname(it))}", lid, "iteration",
                    repair="bind a data record of a positive integer type")
            if self.produce(it, f"{lid}.iteration", f"{np}.iteration", lid, "iteration"):
                base.add(it)
        slots = n.get("slots")
        if not isinstance(slots, dict):
            if "slots" in n:
                p.e(f"{np}.slots", "bad_map", "slots maps each slot to {initial, current, feedback}", lid)
            slots = {}
        feedback: dict[str, dict[str, str]] = {}  # slot → {repeat destination: body data id}
        for name, s in slots.items():
            sp = f"{np}.slots.{name}"
            if not _is_id(name):
                p.e(sp, "bad_id", "a slot name is a letter, then letters, digits and _", lid)
            if not isinstance(s, dict):
                p.e(sp, "bad_slot", "a slot is {initial, current, feedback}", lid)
                continue
            _closed(p, s, SLOT_KEYS, SLOT_KEYS, sp, lid)
            ini, cur = s.get("initial"), s.get("current")
            ok_i = "initial" in s and self.bind(ini, "", f"{sp}.initial", lid, name)
            if ok_i:
                sig.ins.append((f"slots.{name}", ini, True, f"{sp}.initial"))
                self.read(ini, f"{lid}.slots.{name}.initial")
            ok_c = "current" in s and self.bind(cur, lid, f"{sp}.current", lid, name, write=True)
            if ok_c:
                if ok_i and self.tname(ini) != self.tname(cur):
                    self.mismatch(f"{sp}.current", f"the slot {name} (initial {ini})", self.tname(ini), cur, lid, name)
                if self.produce(cur, f"{lid}.slots.{name}", f"{sp}.current", lid, name):
                    base.add(cur)
            fb = s.get("feedback")
            if not isinstance(fb, dict):
                if "feedback" in s:
                    p.e(f"{sp}.feedback", "bad_map", "feedback maps each repeat destination to a body data id", lid)
                continue
            feedback[name] = {}
            for dest, src in fb.items():
                fp = f"{sp}.feedback.{dest}"
                if dest not in body:
                    p.e(fp, "dangling_route", f"feedback is keyed by a repeat destination; the body has no node {dest!r}", lid,
                        repair="key it by the node a repeat route names")
                elif self.bind(src, lid, fp, lid, name):
                    if ok_c and self.tname(src) != self.tname(cur):
                        self.mismatch(fp, f"the slot {name}", self.tname(cur), src, lid, name)
                    feedback[name][dest] = src
                    self.read(src, f"{lid}.slots.{name}.feedback.{dest}")
        repeats = sorted({t for s in sigs.values() for _, k, t in s.routes if k == "repeat"})
        exits = sorted({t for s in sigs.values() for _, k, t in s.routes if k == "exit"})
        for dest in repeats:
            for name, s in slots.items():
                if isinstance(s, dict) and isinstance(s.get("feedback"), dict) and dest not in s["feedback"]:
                    p.e(f"{np}.slots.{name}.feedback", "missing_feedback",
                        f"a route repeats at {dest}, and the slot {name} has no feedback for it: no prior output is carried "
                        f"implicitly", lid, name, edge={"from": lid, "outcome": "repeat", "to": f"{lid}/{dest}"},
                        repair=f"add feedback.{dest}: the body data that becomes {s.get('current')} in the next iteration "
                               f"({s.get('current')} itself carries the value unchanged)")
        pub, m_out, nx = n.get("publish"), n.get("out"), n.get("next")
        for key, v, what in (("publish", pub, "publish maps each exit to {result port: body data id}"),
                             ("out", m_out, "out maps each result port (and reason) to an outer data id"),
                             ("next", nx, "next maps each exit to an outer node id")):
            if key in n and not isinstance(v, dict):
                p.e(f"{np}.{key}", "bad_map", what, lid)
        pub, m_out, nx = _map(pub), _map(m_out), _map(nx)
        if not m_out and "out" in n:
            p.e(f"{np}.out", "no_output", "a Loop exposes at least one result (or the host's reason)", lid,
                repair="bind out.reason to an outer data record")
        reasons = sorted({r for r in (*pub, *nx, *exits, *([BUDGET] if repeats else [])) if isinstance(r, str)})
        outs: set[str] = set()
        for port, did in m_out.items():
            pp = f"{np}.out.{port}"
            if not self.bind(did, "", pp, lid, port, write=True):
                continue
            t = self.rtype(did)
            if port == REASON and t is not None and not (
                    (t.get("kind") == "scalar" and t.get("base") == "string")
                    or (t.get("kind") == "enum" and set(reasons) <= set(t["values"]))):
                p.e(pp, "type_mismatch", f"reason is the name of the exit taken ({', '.join(reasons)}); {did} is "
                                         f"{self.label(self.tname(did))}", lid, port,
                    repair="bind a string or an enum that lists every exit")
            if self.produce(did, f"{lid}.{port}", pp, lid, port):
                outs.add(did)
                self.prod[did] = ("", lid, port)
        ports = [x for x in m_out if x != REASON]
        for r in reasons:
            edge = {"from": lid, "outcome": r}
            if r not in pub and "publish" in n:
                p.e(f"{np}.publish", "missing_publication", f"the exit {r!r} has no publication (every exit, "
                                                            f"{BUDGET} included, publishes every result)", lid, edge=edge,
                    repair=f"add publish.{r} with {', '.join(ports) or 'an empty map'}")
            if r not in nx and "next" in n:
                p.e(f"{np}.next", "missing_route", f"the exit {r!r} has no outer destination", lid, edge=edge,
                    repair=f"add next.{r}: the outer node that runs after it")
        published: dict[str, dict[str, str]] = {}
        for r, m in pub.items():
            rp = f"{np}.publish.{r}"
            if not isinstance(m, dict):
                p.e(rp, "bad_map", "a publication maps each result port to a body data id", lid)
                continue
            published[r] = {}
            for port in ports:
                if port not in m:
                    p.e(rp, "incomplete_publication", f"the exit {r!r} does not publish the result {port!r}", lid, port,
                        repair=f"add publish.{r}.{port}")
            for port, src in m.items():
                pp = f"{rp}.{port}"
                if port == REASON or port not in m_out:
                    p.e(pp, "unknown_port", "reason is supplied by the host" if port == REASON else
                        f"{lid} has no result port {port!r} ({', '.join(ports) or 'none'})", lid, port,
                        repair=f"remove publish.{r}.{port}" if port == REASON else f"add out.{port}")
                elif self.bind(src, lid, pp, lid, port):
                    if isinstance(m_out[port], str) and self.tname(src) != self.tname(m_out[port]):
                        self.mismatch(pp, f"{lid}.{port}", self.tname(m_out[port]), src, lid, port)
                    published[r][port] = src
                    self.read(src, f"{lid}.publish.{r}.{port}")
        for r, tgt in nx.items():
            if not isinstance(tgt, str) or tgt not in nodes or tgt == lid:
                p.e(f"{np}.next.{r}", "dangling_route", f"next.{r} names the outer node that runs after the exit; there is "
                                                        f"no outer node {tgt!r}", lid, edge={"from": lid, "outcome": str(r)},
                    repair="name a top-level node (the End)")
            else:
                sig.routes.append((r, "node", tgt))
                sig.gen[r] = set(outs)
        entry = n.get("entry")
        if "entry" in n and (not isinstance(entry, str) or entry not in body):
            p.e(f"{np}.entry", "dangling_route", f"the Loop entry {entry!r} is not a node of its body", lid,
                repair="name a body node")
        elif "entry" in n:
            self.graph(sigs, entry, base, lid, f"{np}.nodes", {"feedback": feedback, "publish": published, "path": np})
        return sig

    # ---------------------------------------------------------------- control and data together
    def graph(self, sigs: dict[str, Sig], entry: str, base: set[str], lid: str, path: str,
              loop: dict[str, Any] | None) -> set[str]:
        """Check one scope's control graph with its data dependencies; the reachable nodes."""
        p, prefix = self.p, f"{lid}/" if lid else ""
        edges = {nid: [t for _, k, t in s.routes if k in ("node", "arm") and t in sigs] for nid, s in sigs.items()}
        cyc = _cycle(edges)
        if cyc:
            p.e(f"{path}.{cyc[0]}", "cycle", "the routes form a control cycle: " + " → ".join(cyc), f"{prefix}{cyc[0]}",
                edge={"from": f"{prefix}{cyc[0]}", "to": f"{prefix}{cyc[1]}"},
                repair='a control arrow cannot return to an earlier node: route back with {"repeat": id} inside a Loop')
            return set()
        if entry not in sigs:
            return set()
        self.forks(sigs, prefix)
        avail = self.flow(sigs, entry, base, prefix)
        ctx = (sigs, entry, edges, prefix)
        for nid, s in sigs.items():
            a = avail[nid]
            if a is None:
                p.e(s.path, "unreachable", f"{prefix}{nid} cannot be reached from the entry", f"{prefix}{nid}",
                    repair="route to it, or remove it")
                continue
            for port, did, required, pp in s.ins:
                if required and did not in a:
                    self.unsatisfied(pp, nid, port, did, ctx)
            if s.kind == "merge" and s.ref in sigs:
                if self.flow(sigs, entry, base, prefix, pick=(s.ref, None))[nid] is not None:
                    p.e(f"{s.path}.branch", "merge_mismatch", f"{prefix}{nid} can be reached without passing its Branch "
                                                              f"{s.ref}", f"{prefix}{nid}",
                        repair=f"route to it only from the cases of {s.ref}")
                    continue
                for case, m in s.sel.items():
                    av = self.flow(sigs, entry, base, prefix, pick=(s.ref, case))[nid]
                    for port, did in m.items():
                        if av is not None and did not in av:
                            self.unsatisfied(f"{s.path}.cases.{case}.{port}", nid, port, did, ctx,
                                             f"when {s.ref} selects {case!r}")
            for oc, k, tgt in s.routes:
                if loop is None or k not in ("repeat", "exit"):
                    continue
                at = a | s.gen.get(oc, set())
                via = f"when {prefix}{nid} ({oc}) {'repeats at ' + tgt if k == 'repeat' else 'exits with ' + tgt}"
                if k == "repeat":
                    for slot, fb in loop["feedback"].items():
                        if tgt in fb and fb[tgt] not in at:
                            self.unsatisfied(f"{loop['path']}.slots.{slot}.feedback.{tgt}", nid, slot, fb[tgt], ctx, via)
                for port, did in loop["publish"].get(BUDGET if k == "repeat" else tgt, {}).items():
                    if did not in at:
                        self.unsatisfied(f"{loop['path']}.publish.{BUDGET if k == 'repeat' else tgt}.{port}", nid, port, did,
                                         ctx, via + (" beyond the iteration limit" if k == "repeat" else ""))
        return {nid for nid in sigs if avail[nid] is not None}

    def forks(self, sigs: dict[str, Sig], prefix: str) -> None:
        """Each Fork's arms: the nodes of every arm, which may neither cross another region nor repeat or exit."""
        p = self.p
        for fid, s in sigs.items():
            if s.kind != "fork" or s.ref is None:
                continue
            for arm, _, start in s.routes:
                seen: set[str] = set()
                todo, arrives = [start], False
                while todo:
                    x = todo.pop()
                    if x == s.ref:
                        arrives = True
                        continue
                    if x in seen or x not in sigs:
                        continue
                    seen.add(x)
                    sx, me = sigs[x], f"{prefix}{x}"
                    if sx.kind in ("fork", "join", "end"):
                        p.e(sx.path, "unsupported_nesting" if sx.kind == "fork" else "fork_crossing",
                            f"{me} ({sx.kind}) lies inside the arm {arm} of {fid}: an arm runs to the Join {s.ref}", me,
                            repair=f"route the arm to {s.ref} first")
                        continue
                    if self.arm_of.get((prefix, x), (fid, arm)) != (fid, arm):
                        p.e(sx.path, "fork_crossing", f"{me} is reached from two arms ({self.arm_of[(prefix, x)][1]} and "
                                                      f"{arm}): arms own their nodes and outputs", me,
                            repair=f"place the common step after the Join {s.ref}")
                        continue
                    self.arm_of[(prefix, x)] = (fid, arm)
                    for oc, k, t in sx.routes:
                        if k in ("repeat", "exit"):
                            p.e(f"{sx.path}.next.{oc}", "fork_crossing", f"{me} would {k} inside the unfinished fork {fid}",
                                me, edge={"from": me, "outcome": oc}, repair=f"place the {k} after the Join {s.ref}")
                        else:
                            todo.append(t)
                if not arrives:
                    p.e(s.path, "fork_crossing", f"the arm {arm} of {fid} never arrives at the Join {s.ref} (exactly one "
                                                 f"arrival per arm)", f"{prefix}{fid}", repair=f"route the arm to {s.ref}")
        for nid, s in sigs.items():
            for oc, k, t in s.routes:
                if k == "node" and t in sigs and sigs[t].kind == "join" and self.arm_of.get((prefix, nid), ("",))[0] != sigs[t].ref:
                    p.e(f"{s.path}.next.{oc}", "fork_crossing", f"{prefix}{nid} routes to the Join {t} from outside the arms "
                                                                f"of its Fork", f"{prefix}{nid}",
                        edge={"from": f"{prefix}{nid}", "outcome": oc, "to": f"{prefix}{t}"},
                        repair="only the arms of the matching Fork arrive at a Join")

    def flow(self, sigs: dict[str, Sig], entry: str, base: set[str], prefix: str,
             pick: tuple[str, str | None] | None = None) -> dict[str, set[str] | None]:
        """For each node, the data that is committed on every path that reaches it (None: unreachable). `pick`
        restricts one Branch to one case (None: to none)."""
        avail: dict[str, set[str] | None] = {nid: None for nid in sigs}
        avail[entry] = set(base)
        arrivals: dict[tuple[str, str], set[str]] = {}
        todo = [entry]
        while todo:
            nid = todo.pop()
            s, a = sigs[nid], avail[nid]
            assert a is not None
            for oc, k, tgt in s.routes:
                if k == "exit" or tgt not in sigs or (pick is not None and nid == pick[0] and oc != pick[1]):
                    continue
                new = set(base) if k == "repeat" else a | s.gen.get(oc, set())
                arm = self.arm_of.get((prefix, nid))
                if sigs[tgt].kind == "join" and arm is not None and arm[0] == sigs[tgt].ref:
                    got = arrivals.get((tgt, arm[1]))
                    arrivals[(tgt, arm[1])] = new if got is None else got & new
                    if not all((tgt, x) in arrivals for x in sigs[tgt].arms):
                        continue
                    nxt = set().union(*(arrivals[(tgt, x)] for x in sigs[tgt].arms))
                else:
                    cur = avail[tgt]
                    nxt = new if cur is None else cur & new
                if nxt != avail[tgt]:
                    avail[tgt] = nxt
                    todo.append(tgt)
        return avail

    def unsatisfied(self, pp: str, nid: str, port: str, did: str, ctx: Any, when: str = "") -> None:
        sigs, entry, edges, prefix = ctx
        me, who = f"{prefix}{nid}", self.source.get(did, "nothing")
        if self.recs.get(did, {}).get("required") is False and "input" in self.recs[did]:
            self.p.e(pp, "optional_input", f"{me}.{port} needs {did}, but {who} is optional and may be absent", me, port,
                     data=did, producer=who,
                     repair="bind it to an optional port, or make the run input required")
            return
        prod = self.prod.get(did)
        own = prod is not None and prod[0] == prefix and prod[1] in sigs
        if own and not when and (prod[1] == nid or nid in _reach(prod[1], self._needs(sigs, prefix))):
            # the producer itself needs (directly or through other nodes) what this node produces
            self.p.e(pp, "data_cycle", f"{me}.{port} needs {did}, and {who} in turn needs a value that depends on {me}: a "
                                       f"data cycle", me, port, data=did, producer=who,
                     repair="feed the value back through a Loop slot (feedback), or break the dependency")
            return
        trail = _witness(sigs, entry, did, nid)
        self.p.e(pp, "unsatisfied_dependency",
                 f"{me}.{port} needs {did} ({who}), which is not committed on every path that reaches it"
                 + (f" {when}" if when else "") + (f": {trail} arrives without it" if trail and not when else ""),
                 me, port, data=did, producer=who,
                 repair="route through its producer first, bind a value every path produces, or join the alternatives "
                        "with a Merge")

    def _needs(self, sigs: dict[str, Sig], prefix: str) -> dict[str, list[str]]:
        """Node → the nodes of its scope whose outputs it reads (the data dependencies, whatever the routes say)."""
        out: dict[str, list[str]] = {}
        for nid, s in sigs.items():
            dids = [did for _, did, _, _ in s.ins] + [did for m in s.sel.values() for did in m.values()]
            out[nid] = [pr[1] for pr in (self.prod.get(did) for did in dids) if pr is not None and pr[0] == prefix and pr[1] in sigs]
        return out

    # ---------------------------------------------------------------- visibility and grants
    def authority(self) -> None:
        p, reg = self.p, self.reg
        vis = visibility(self.d, reg)
        for pp, me, port, did, h in self.plain:
            t = self.tname(did)
            hidden = reg.restricted(t) if t else []
            if (hidden or vis.get(did) == RESTRICTED) and not h.trusted:
                what = (f"restricted fields ({', '.join(x or 'the whole value' for x in hidden)})" if hidden
                        else "a value derived from restricted data")
                p.e(pp, "restricted_transfer", f"{did} has {what}; {h.name} is not authorized to read it", me, port,
                    repair="pass it through a trusted projection task that exposes only public fields")
            grant = h.inputs[port].grant
            if grant and self.issued.get(did) != grant:
                p.e(pp, "missing_grant", f"{h.name}.{port} acts only on a value that carries the grant {grant!r}; {did} comes "
                                         f"from {self.source.get(did, 'nothing')}, which issues "
                                         f"{self.issued.get(did) or 'no grant'} (a value alone has no authority)", me, port,
                    repair=f"bind the output of a handler that issues {grant}")
        for pp, me, did in self.selectors:
            if vis.get(did) == RESTRICTED:
                p.e(pp, "restricted_disclosure", f"{me} would select its route on {did}, which is restricted or derived "
                                                 f"from restricted data: the chosen path would disclose it", me, "selector",
                    repair="select on a public value (declassify through a trusted projection task)")
        for path, n, _ in walk(self.d):
            h = reg.handlers.get(n.get("handler")) if isinstance(n.get("handler"), str) else None
            target = h.config.get("target") if h is not None else None
            if not target or h.kind != n.get("kind"):
                continue
            for port, did in _map(n.get("out")).items():
                other = [r for r in self.readers.get(did, []) if r != target] if isinstance(did, str) else []
                if other or (isinstance(did, str) and target not in self.readers.get(did, [])):
                    p.e(f"{_dpath(path)}.out.{port}", "projection_target",
                        f"{h.name} is the registered projection for {target}; here {did} feeds "
                        f"{', '.join(other) or 'nothing'}", path, port,
                        repair=f"bind it to {target} only (another consumer needs its own registered projection)")


def _arm_list(t: dict[str, Any]) -> bool:
    return t.get("kind") == "list" and _map(t.get("item")).get("kind") == "scalar" and t["item"].get("base") == "string"


def _dpath(path: str) -> str:
    """The diagnostic path of the node path `tune/measure` (nodes.tune.nodes.measure)."""
    return "nodes." + ".nodes.".join(path.split("/"))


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


def _reach(start: str, edges: dict[str, list[str]]) -> set[str]:
    """The nodes reachable from `start` (itself excluded unless it lies on a cycle)."""
    seen: set[str] = set()
    todo = list(edges.get(start, []))
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(edges.get(n, []))
    return seen


def _witness(sigs: dict[str, Sig], entry: str, did: str, target: str) -> str:
    """A path that reaches `target` without `did` being produced on it (from the entry or a repeat destination)."""
    starts = [entry] + sorted({t for s in sigs.values() for _, k, t in s.routes if k == "repeat" and t in sigs})
    prev: dict[str, tuple[str, str] | None] = {s: None for s in starts}
    todo = deque(starts)
    while todo:
        n = todo.popleft()
        if n == target:
            break
        for oc, k, t in sigs[n].routes:
            if k in ("node", "arm") and t in sigs and t not in prev and did not in sigs[n].gen.get(oc, ()):
                prev[t] = (n, oc)
                todo.append(t)
    if target not in prev:
        return ""
    out, cur = [target], target
    while prev[cur] is not None:
        n, oc = prev[cur]  # type: ignore[misc]
        out.append(f"{n} ({oc})")
        cur = n
    return " → ".join(reversed(out))


# --------------------------------------------------------------------------- reading a definition
def walk(d: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Every node as (node path, node, the nodes of its scope): top-level nodes, then each Loop's body (`tune/measure`)."""
    top = _map(d.get("nodes"))
    for nid, n in top.items():
        if isinstance(n, dict) and isinstance(nid, str):
            yield nid, n, top
            if n.get("kind") == "loop":
                body = _map(n.get("nodes"))
                for cid, c in body.items():
                    if isinstance(c, dict) and isinstance(cid, str):
                        yield f"{nid}/{cid}", c, body


def all_nodes(d: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {path: n for path, n, _ in walk(d)}


def node_at(d: dict[str, Any], path: str) -> dict[str, Any] | None:
    return all_nodes(d).get(path)


def all_data(d: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every data record by id: the outer map and each Loop's body map (their ids are disjoint)."""
    out = {k: v for k, v in _map(d.get("data")).items() if isinstance(v, dict)}
    for n in _map(d.get("nodes")).values():
        if isinstance(n, dict) and n.get("kind") == "loop":
            out |= {k: v for k, v in _map(n.get("data")).items() if isinstance(v, dict)}
    return out


def data_home(d: dict[str, Any]) -> dict[str, str]:
    """Data id → the Loop that declares it ("" for outer data)."""
    out = {k: "" for k in _map(d.get("data"))}
    for nid, n in _map(d.get("nodes")).items():
        if isinstance(n, dict) and n.get("kind") == "loop":
            out |= {k: nid for k in _map(n.get("data"))}
    return out


def inputs_of(d: dict[str, Any]) -> dict[str, str]:
    """The public input ports: run input name → data id."""
    return {r["input"]: did for did, r in _map(d.get("data")).items() if isinstance(r, dict) and isinstance(r.get("input"), str)}


def producers_of(d: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Data id → (node path, port) of what produces it: an output port, a Loop's `iteration`, a slot
    (`slots.<name>`) or a Loop result."""
    out: dict[str, tuple[str, str]] = {}
    for path, n, _ in walk(d):
        for port, did in _map(n.get("out")).items():
            if isinstance(did, str):
                out[did] = (path, port)
        if n.get("kind") == "loop":
            if isinstance(n.get("iteration"), str):
                out[n["iteration"]] = (path, "iteration")
            for name, s in _map(n.get("slots")).items():
                if isinstance(s, dict) and isinstance(s.get("current"), str):
                    out[s["current"]] = (path, f"slots.{name}")
    return out


def consumers_of(d: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """Data id → every (node path, port) that reads it, a Merge's case bindings (`cases.<case>.<port>`) and a Loop's
    slot sources and publications included."""
    out: dict[str, list[tuple[str, str]]] = {}

    def add(did: Any, path: str, port: str) -> None:
        if isinstance(did, str):
            out.setdefault(did, []).append((path, port))

    for path, n, _ in walk(d):
        for port, did in _map(n.get("in")).items():
            add(did, path, port)
        for case, m in _map(n.get("cases")).items():
            for port, did in _map(m).items():
                add(did, path, f"cases.{case}.{port}")
        if n.get("kind") == "loop":
            for name, s in _map(n.get("slots")).items():
                add(_map(s).get("initial"), path, f"slots.{name}.initial")
                for dest, did in _map(_map(s).get("feedback")).items():
                    add(did, path, f"slots.{name}.feedback.{dest}")
            for r, m in _map(n.get("publish")).items():
                for port, did in _map(m).items():
                    add(did, path, f"publish.{r}.{port}")
    return out


def visibility(d: dict[str, Any], reg: NativeRegistry) -> dict[str, str]:
    """Each data id's visibility: `reviewer` when its type is restricted as a whole or when a control node derived it
    from such data (a Decision's value, a Branch's selected case, a Merge result, a slot or a Loop result keep the
    most restrictive visibility of their sources); `public` otherwise."""
    recs = all_data(d)
    vis: dict[str, str] = {}
    for did, rec in recs.items():
        t = rec.get("type")
        whole = not isinstance(t, str) or t not in reg.types or "" in restricted_paths({"ref": t}, reg.types)
        vis[did] = RESTRICTED if whole else "public"
    flows: list[tuple[list[Any], Any]] = []
    for _, n, scope in walk(d):
        k, i, o = n.get("kind"), _map(n.get("in")), _map(n.get("out"))
        if k == "decision":
            flows.append(([i.get("left"), i.get("right")], o.get("value")))
        elif k == "branch":
            flows.append(([i.get("selector")], o.get("selected")))
        elif k == "merge":
            b = scope.get(n.get("branch")) if isinstance(n.get("branch"), str) else None
            sel = _map(_map(b).get("in")).get("selector")
            for port, tgt in o.items():
                flows.append(([_map(m).get(port) for m in _map(n.get("cases")).values()] + [sel], tgt))
        elif k == "loop":
            for s in _map(n.get("slots")).values():
                flows.append(([_map(s).get("initial"), *_map(_map(s).get("feedback")).values()], _map(s).get("current")))
            for port, tgt in o.items():
                flows.append(([_map(m).get(port) for m in _map(n.get("publish")).values()], tgt))
    changed = True
    while changed:
        changed = False
        for srcs, tgt in flows:
            if isinstance(tgt, str) and vis.get(tgt) == "public" and any(
                    isinstance(x, str) and vis.get(x) == RESTRICTED for x in srcs):
                vis[tgt] = RESTRICTED
                changed = True
    return vis
