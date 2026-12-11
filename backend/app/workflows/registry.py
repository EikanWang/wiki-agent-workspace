"""The node registry: every handler a workflow may use, with its typed contract.

A handler declares its node kind, the fields it reads (a state / input field, or a runtime view such as "the approved
evidence"), the fields it may write, its outcomes and who runs it: an agent handler is bound to a role (instructions,
a versioned Skill, a tool allowlist and the resources it may reach); a task, wait or end handler runs as the runtime
under its own execution identity. A canvas instance can use only what is registered here (definition.py checks it),
and the executor accepts a result only if its outcome is declared and its updates are declared, typed fields.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from .fields import FIELDS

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

    @property
    def skill_ref(self) -> str:
        return f"{self.skill}@{self.skill_revision}"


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


@dataclass
class Handler:
    name: str
    kind: NodeKind
    title: str
    doc: str
    inputs: dict[str, str]  # parameter → field name, or "view:<name>"
    writes: tuple[str, ...] = ()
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


class Registry:
    def __init__(self) -> None:
        self.handlers: dict[str, Handler] = {}
        self.views: dict[str, View] = {}
        self.events: dict[str, EventSpec] = {}
        self.skills = SkillStore()

    def add(self, h: Handler) -> Handler:
        assert h.name not in self.handlers, h.name
        for p, src in h.inputs.items():
            if src.startswith("view:"):
                assert src[5:] in self.views, (h.name, src)
            else:
                assert src in FIELDS, (h.name, p, src)
        assert all(w in FIELDS and not FIELDS[w].input for w in h.writes), h.name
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
        return self.views[src[5:]].type_name if src.startswith("view:") else FIELDS[src].type_name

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

    def describe(self) -> dict[str, Any]:
        """The registry as the editor shows it."""
        hs = []
        for h in self.handlers.values():
            d: dict[str, Any] = {
                "name": h.name, "kind": h.kind, "title": h.title, "doc": h.doc, "identity": h.identity,
                "inputs": [{"name": p, "source": s, "type": self.input_type(s)} for p, s in h.inputs.items()],
                "writes": [{"name": w, "type": FIELDS[w].type_name} for w in h.writes],
                "outcomes": list(h.outcomes), "external": list(h.external),
            }
            if h.role:
                d["role"] = {"id": h.role.id, "title": h.role.title, "skill": h.role.skill_ref, "tools": list(h.role.tools),
                             "resources": list(h.role.resources)}
            if h.event:
                d["event"] = {"type": h.event.type, "correlation": list(h.event.correlation)}
            if h.statuses:
                d["statuses"] = dict(h.statuses)
            hs.append(d)
        return {"handlers": hs,
                "fields": [{"name": f.name, "type": f.type_name, "doc": f.doc, "input": f.input} for f in FIELDS.values()],
                "views": [{"name": v.name, "type": v.type_name, "doc": v.doc} for v in self.views.values()]}


_DEFAULT: Registry | None = None


def default_registry() -> Registry:
    global _DEFAULT
    if _DEFAULT is None:
        from . import perf, wiki

        r = Registry()
        wiki.register(r)
        perf.register(r)
        _DEFAULT = r
    return _DEFAULT
