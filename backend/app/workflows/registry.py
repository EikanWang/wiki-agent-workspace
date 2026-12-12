"""The node registry: every handler a workflow may use, with its typed contract.

A handler declares its node kind, the fields it reads (a state / input field, or a runtime view such as "the approved
evidence"), the fields it may write, its outcomes and who runs it: an agent handler is bound to a role (instructions,
a versioned Skill, a tool allowlist and the resources it may reach); a task, wait or end handler runs as the runtime
under its own execution identity. A canvas instance can use only what is registered here (definition.py checks it),
and the executor accepts a result only if its outcome is declared and its updates are declared, typed fields.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from .fields import FIELDS, FieldSpec, adapter

NodeKind = Literal["agent", "task", "wait", "end"]
SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@dataclass
class Result:
    """What a handler returns: an outcome of its handler and the state updates it makes."""

    outcome: str
    updates: dict[str, Any] = field(default_factory=dict)
    note: str = ""  # one line for the decision log
    decision: dict[str, Any] = field(default_factory=dict)  # what the decision used (evidence revisions, commits, numbers)
    artifacts: list[dict[str, Any]] = field(default_factory=list)  # external artifacts made: {"kind", "ref", "url"}
    output: Any = None  # an end handler's terminal output
    # engine-owned records committed with the result (deadlines, slot reservations, promotions…): {namespace: {key:
    # value}}, merged into the run's ledger; handlers read them back through `HandlerContext.ledger`
    ledger: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class Role:
    id: str
    title: str
    instructions: str
    skill: str
    skill_revision: int
    tools: tuple[str, ...]
    # resource classes the role's tools may reach: "sources:run" (the run's source collections), "perf:artifacts"
    resources: tuple[str, ...] = ()
    other_skills: tuple[str, ...] = ()  # further Skill revisions a node may bind this role to ("name@rev")

    @property
    def skill_ref(self) -> str:
        return f"{self.skill}@{self.skill_revision}"

    @property
    def skills(self) -> tuple[str, ...]:
        return (self.skill_ref, *self.other_skills)


@dataclass
class EventSpec:
    type: str
    correlation: tuple[str, ...]  # payload fields a wait may correlate by
    dedupe: tuple[str, ...]  # payload fields that identify one event (deliveries of the same content are one event)
    # an event no wait consumes but that names a run (payload "runId"): (run state, payload) -> (note, decision) for
    # the decision log; it never changes the run's state (e.g. a late asynchronous review result is historical only)
    acknowledge: Callable | None = None


@dataclass
class View:
    """A runtime-computed input (e.g. the approved evidence with its verified scope)."""

    name: str
    type_name: str
    doc: str
    fn: Callable[[dict[str, Any]], Any]
    reads: tuple[str, ...] = ()  # the state fields it is computed from


@dataclass
class Handler:
    name: str
    kind: NodeKind
    title: str
    doc: str
    inputs: dict[str, str]  # port → typed path: "input.<field>", "state.<field>" or "view.<name>" (v1: field, "view:x")
    writes: tuple[str, ...] = ()  # the state fields it may write (its output ports' defaults)
    outcomes: tuple[str, ...] = ()
    identity: str = ""  # the role id (agent) or the execution identity of the runtime step
    role: Role | None = None
    output: type[BaseModel] | None = None  # agent: the reply's data model
    run: Callable | None = None  # task / end: async (hc) -> Result; agent: (hc, reply) -> Result (applies the reply)
    check: Callable | None = None  # agent: (hc, reply) -> list of problems (the reply is retried with them)
    precheck: Callable | None = None  # agent: (hc) -> Result | None (decided without invoking the model)
    event: EventSpec | None = None  # wait
    correlate: Callable | None = None  # wait: (hc) -> {field: value} of the expected resource / operation
    resolve: Callable | None = None  # wait: async (hc, payload) -> Result
    statuses: dict[str, str] = field(default_factory=dict)  # end: exit reason → run status
    external: tuple[str, ...] = ()  # the external side effects it makes (once per logical operation)
    optional: tuple[str, ...] = ()  # input ports an explicit map may leave out
    outputs: dict[str, str] = field(default_factory=dict)  # output port → "state.<field>" (default: one per write)
    grants: dict[str, tuple[str, ...]] = field(default_factory=dict)  # outcome → the grants that route carries
    requires: tuple[str, ...] = ()  # grants every route into a node of this handler must carry
    # end: exit reason → the grant its route must carry (an `approved` edge cannot manufacture a full release)
    privileged: dict[str, str] = field(default_factory=dict)
    seal: Callable | None = None  # end: (hc, reason) -> sealed output, taken inside the exiting transition
    deadline_key: Callable | None = None  # wait: (hc) -> key of the absolute deadline kept across re-entries
    project: Callable | None = None  # agent: (hc, port values) -> the role-specific view it is given


class SkillStore:
    """Versioned Skills: `skills/<name>@<revision>.md` shipped with the app (tests may put others)."""

    def __init__(self, root: Path = SKILLS_DIR):
        self.root = root
        self._extra: dict[str, str] = {}

    def put(self, ref: str, text: str) -> None:
        self._extra[ref] = text

    def text(self, ref: str) -> str:
        if ref in self._extra:
            return self._extra[ref]
        p = self.root / f"{ref}.md"
        if not p.is_file():
            raise KeyError(ref)
        return p.read_text("utf-8")

    def sha(self, ref: str) -> str:
        return hashlib.sha256(self.text(ref).encode()).hexdigest()


def _norm(src: str, fields: dict[str, FieldSpec]) -> str:
    """A v1 input source (a field name, "view:<name>") as a typed path."""
    if src.startswith(("input.", "state.", "view.")):
        return src
    if src.startswith("view:"):
        return "view." + src[5:]
    return ("input." if fields[src].input else "state.") + src


class Registry:
    """One immutable registry release (`reference@4`): handlers, fields, views, events and Skills."""

    def __init__(self, release: str = "reference@1", fields: dict[str, FieldSpec] | None = None,
                 init_state: bool = False) -> None:
        self.release = release
        self.fields: dict[str, FieldSpec] = FIELDS if fields is None else fields
        self.init_state = init_state  # a loop iteration starts with every state field at its `init` (v1: empty)
        self.handlers: dict[str, Handler] = {}
        self.views: dict[str, View] = {}
        self.events: dict[str, EventSpec] = {}
        self.skills = SkillStore()

    def path_field(self, path: str) -> FieldSpec | None:
        kind, _, name = path.partition(".")
        f = self.fields.get(name)
        if kind in ("input", "state") and f is not None and f.input == (kind == "input"):
            return f
        return None

    def add(self, h: Handler) -> Handler:
        assert h.name not in self.handlers, h.name
        h.inputs = {p: _norm(src, self.fields) for p, src in h.inputs.items()}
        for p, src in h.inputs.items():
            if src.startswith("view."):
                assert src[5:] in self.views, (h.name, src)
            else:
                assert self.path_field(src) is not None, (h.name, p, src)
        assert all(w in self.fields and not self.fields[w].input for w in h.writes), h.name
        if not h.outputs:
            h.outputs = {w: f"state.{w}" for w in h.writes}
        if h.kind == "agent":
            assert h.role and h.output and h.run, h.name
            h.identity = h.role.id
        elif h.kind == "wait":
            assert h.event and h.correlate and h.resolve and "timeout" in h.outcomes, h.name
            self.events[h.event.type] = h.event
        elif h.kind == "end":
            assert h.statuses and h.run, h.name
        else:
            assert h.run, h.name
        if not h.identity:
            h.identity = f"runtime:{h.name}"
        self.handlers[h.name] = h
        return h

    def event(self, e: EventSpec) -> EventSpec:
        self.events[e.type] = e
        return e

    def view(self, v: View) -> View:
        self.views[v.name] = v
        return v

    def input_type(self, src: str) -> str:
        src = _norm(src, self.fields)
        if src.startswith("view."):
            return self.views[src[5:]].type_name
        f = self.path_field(src)
        assert f is not None, src
        return f.type_name

    def path_reads(self, src: str) -> tuple[str, ...]:
        """The state fields a typed path depends on."""
        if src.startswith("view."):
            return self.views[src[5:]].reads
        return (src[6:],) if src.startswith("state.") else ()

    def resolved(self, names: set[str]) -> dict[str, Any]:
        """What a run pins for the handlers it uses: identity, role, Skill revision and its content hash."""
        out: dict[str, Any] = {}
        for n in sorted(names):
            h = self.handlers[n]
            e: dict[str, Any] = {"kind": h.kind, "identity": h.identity, "outcomes": list(h.outcomes), "writes": list(h.writes)}
            if h.role:
                e |= {"role": h.role.id, "skill": h.role.skill_ref, "skill_sha256": self.skills.sha(h.role.skill_ref),
                      "tools": list(h.role.tools)}
            out[n] = e
        return out

    def manifest(self) -> dict[str, Any]:
        """The release manifest: content digests, role policies, Skill versions, port schemas, outcomes and default
        bindings. Its digest identifies the release; a run pins it and a definition may name it."""
        hs: dict[str, Any] = {}
        for h in sorted(self.handlers.values(), key=lambda h: h.name):
            e: dict[str, Any] = {"kind": h.kind, "identity": h.identity, "inputs": dict(h.inputs), "optional": list(h.optional),
                                 "outputs": dict(h.outputs), "outcomes": list(h.outcomes), "grants": {k: list(v) for k, v in h.grants.items()},
                                 "requires": list(h.requires), "statuses": dict(h.statuses), "privileged": dict(h.privileged),
                                 "external": list(h.external)}
            if h.role:
                e["role"] = {"id": h.role.id, "tools": list(h.role.tools), "resources": list(h.role.resources),
                             "instructionsSha256": hashlib.sha256(h.role.instructions.encode()).hexdigest(),
                             "skills": {ref: self.skills.sha(ref) for ref in h.role.skills}, "defaultSkill": h.role.skill_ref}
            if h.event:
                e["event"] = {"type": h.event.type, "correlation": list(h.event.correlation)}
            hs[h.name] = e
        fs = {}
        for f in self.fields.values():
            try:
                schema = adapter(f.name, self.fields).json_schema()
            except Exception:  # pragma: no cover - a type without a JSON schema
                schema = {"type": f.type_name}
            fs[f.name] = {"type": f.type_name, "input": f.input, "schema": schema, "init": f.init,
                          "readers": list(f.readers) if f.readers is not None else None,
                          "writers": list(f.writers) if f.writers is not None else None}
        return {"release": self.release, "handlers": hs, "fields": fs,
                "views": {v.name: {"type": v.type_name, "reads": list(v.reads)} for v in self.views.values()}}

    @property
    def digest(self) -> str:
        m = json.dumps(self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        return "sha256:" + hashlib.sha256(m.encode()).hexdigest()

    def describe(self) -> dict[str, Any]:
        """The registry as the editor shows it."""
        hs = []
        for h in self.handlers.values():
            d: dict[str, Any] = {
                "name": h.name, "kind": h.kind, "title": h.title, "doc": h.doc, "identity": h.identity,
                "inputs": [{"name": p, "source": s, "type": self.input_type(s), "required": p not in h.optional}
                           for p, s in h.inputs.items()],
                "writes": [{"name": w, "type": self.fields[w].type_name} for w in h.writes],
                "outputs": [{"name": p, "target": t, "type": self.fields[t[6:]].type_name} for p, t in h.outputs.items()],
                "outcomes": list(h.outcomes), "external": list(h.external),
                "grants": {k: list(v) for k, v in h.grants.items()}, "requires": list(h.requires),
            }
            if h.role:
                d["role"] = {"id": h.role.id, "title": h.role.title, "skill": h.role.skill_ref, "skills": list(h.role.skills),
                             "tools": list(h.role.tools), "resources": list(h.role.resources)}
            if h.event:
                d["event"] = {"type": h.event.type, "correlation": list(h.event.correlation)}
            if h.statuses:
                d["statuses"] = dict(h.statuses)
            hs.append(d)
        return {"release": self.release, "digest": self.digest, "handlers": hs,
                "fields": [{"name": f.name, "type": f.type_name, "doc": f.doc, "input": f.input} for f in self.fields.values()],
                "views": [{"name": v.name, "type": v.type_name, "doc": v.doc} for v in self.views.values()]}


_DEFAULT: Registry | None = None
_RELEASES: dict[str, Registry] | None = None
LEGACY_RELEASE = "reference@1"
CURRENT_RELEASE = "reference@4"


def default_registry() -> Registry:
    """The legacy release `reference@1` (the schema-1 templates)."""
    global _DEFAULT
    if _DEFAULT is None:
        from . import perf, wiki

        r = Registry(LEGACY_RELEASE)
        wiki.register(r)
        perf.register(r)
        _DEFAULT = r
    return _DEFAULT


def default_releases() -> dict[str, Any]:
    """The host-approved registry releases shipped with the app (immutable: a new contract is a new release)."""
    global _RELEASES
    if _RELEASES is None:
        from . import perf4, wiki4
        from .fields4 import build

        r4 = Registry(CURRENT_RELEASE, build(wiki4.FIELDS, perf4.FIELDS), init_state=True)
        wiki4.register(r4)
        perf4.register(r4)
        from .native import catalogue

        _RELEASES = {LEGACY_RELEASE: default_registry(), CURRENT_RELEASE: r4, **catalogue.releases()}
    return _RELEASES
