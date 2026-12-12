"""Native registry releases (schema 3 / 4 graphs): the typed handler contracts a native graph resolves against.

A release is immutable: its types (`types.py`), its handlers (typed input and output ports, outcomes with the output
set each one produces, End statuses), each Agent leaf's role, Skill package and model binding, the projections it
authorizes and its observer principals. Its manifest digest identifies it; a run pins that digest and the package
identity of every bound Skill.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .packages import PackageStore
from .types import resolve, restricted_paths, type_label

NATIVE_FORMAT = "native@1"


class Rejected(Exception):
    """A handler refuses its inputs before any model dispatch: `diagnostics` name each offending path."""

    def __init__(self, code: str, message: str, diagnostics: list[dict[str, Any]]):
        super().__init__(message)
        self.code = code
        self.diagnostics = diagnostics


@dataclass(frozen=True)
class Port:
    type: str  # a named type of the release
    required: bool = True


@dataclass(frozen=True)
class NativeRole:
    id: str
    title: str
    instructions: str
    skill: str  # the one Skill reference the leaf binds (a reviewed package)
    model: str  # the model binding (fixture: scripted@1)
    grants: tuple[str, ...] = ()


@dataclass
class NativeResult:
    outcome: str
    outputs: dict[str, Any] = field(default_factory=dict)
    status: str | None = None  # End handlers: the run status
    note: str = ""
    decision: dict[str, Any] = field(default_factory=dict)


@dataclass
class NativeHandler:
    name: str
    kind: str  # task | agent | end
    title: str
    doc: str
    inputs: dict[str, Port]
    outputs: dict[str, Port]
    outcomes: dict[str, tuple[str, ...]]  # outcome → the output ports it produces (End: {"end": …})
    run: Callable  # task / end: (ctx, values) -> NativeResult; agent: (ctx, values, reply) -> NativeResult
    identity: str = ""
    role: NativeRole | None = None
    statuses: tuple[str, ...] = ()  # End: the run statuses it may return
    config: dict[str, Any] = field(default_factory=dict)  # registry-owned configuration (e.g. a projection)
    trusted: bool = False  # may read restricted fields of its inputs (a registered projection task)
    check: Callable | None = None  # agent: (ctx, values, reply data) -> list of problems
    preview: Callable | None = None  # projection tasks: (registry, value, config) -> (projected, diagnostics)


class NativeRegistry:
    native = True

    def __init__(self, release: str, types: dict[str, Any], *, mode: str = "fixture", model: dict[str, Any] | None = None,
                 principals: dict[str, tuple[str, ...]] | None = None, family: str | None = None):
        self.release = release
        self.family = family or release.split("@")[0]
        self.types = types
        self.mode = mode
        self.model = model or {}
        # observer principal → the visibilities it may read (the Analyst role reads public data only)
        self.principals = principals or {"author": ("public",), "reviewer": ("public", "reviewer")}
        self.handlers: dict[str, NativeHandler] = {}
        self.packages = PackageStore()
        # the host's artifact resolver (registered references with their digests; host data, not part of the contract)
        self.artifacts: Any = None
        self.events: dict[str, Any] = {}  # (schema-2 engine compatibility: native releases declare no events)
        self.metadata: dict[str, Any] = {}  # where the release was translated from (file, sha256)

    def add(self, h: NativeHandler) -> NativeHandler:
        assert h.name not in self.handlers, h.name
        for p in (*h.inputs.values(), *h.outputs.values()):
            resolve({"ref": p.type}, self.types)
        for oc, ports in h.outcomes.items():
            assert set(ports) <= set(h.outputs), (h.name, oc)
        if h.kind == "agent":
            assert h.role is not None, h.name
            self.packages.get(h.role.skill)
            h.identity = h.role.id
        elif h.kind == "end":
            assert h.statuses, h.name
        if not h.identity:
            h.identity = f"runtime:{h.name}"
        self.handlers[h.name] = h
        return h

    def type_of(self, name: str) -> Any:
        return self.types[name]

    def restricted(self, type_name: str) -> list[str]:
        return restricted_paths({"ref": type_name}, self.types)

    def manifest(self) -> dict[str, Any]:
        hs: dict[str, Any] = {}
        for h in sorted(self.handlers.values(), key=lambda h: h.name):
            e: dict[str, Any] = {"kind": h.kind, "identity": h.identity,
                                 "inputs": {p: {"type": v.type, "required": v.required} for p, v in h.inputs.items()},
                                 "outputs": {p: {"type": v.type, "required": v.required} for p, v in h.outputs.items()},
                                 "outcomes": {k: list(v) for k, v in h.outcomes.items()}, "statuses": list(h.statuses),
                                 "trusted": h.trusted, "config": h.config}
            if h.role:
                pkg = self.packages.get(h.role.skill)
                e["role"] = {"id": h.role.id, "model": h.role.model, "grants": list(h.role.grants), "skill": h.role.skill,
                             "package": {"root": pkg.name, "digest": pkg.digest},
                             "instructionsSha256": hashlib.sha256(h.role.instructions.encode()).hexdigest()}
            hs[h.name] = e
        return {"release": self.release, "format": NATIVE_FORMAT, "mode": self.mode, "model": self.model,
                "types": self.types, "handlers": hs, "principals": {k: list(v) for k, v in self.principals.items()}}

    @property
    def digest(self) -> str:
        m = json.dumps(self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(m.encode()).hexdigest()

    def describe(self) -> dict[str, Any]:
        hs = []
        for h in self.handlers.values():
            d: dict[str, Any] = {
                "name": h.name, "kind": h.kind, "title": h.title, "doc": h.doc, "identity": h.identity,
                "inputs": [{"name": p, "type": v.type, "label": type_label({"ref": v.type}), "required": v.required}
                           for p, v in h.inputs.items()],
                "outputs": [{"name": p, "type": v.type, "required": v.required} for p, v in h.outputs.items()],
                "outcomes": list(h.outcomes), "statuses": list(h.statuses), "trusted": h.trusted, "config": h.config,
                # (the schema-2 editor's fields)
                "writes": [], "external": [], "grants": {}, "requires": [],
            }
            if h.role:
                pkg = self.packages.get(h.role.skill)
                d["role"] = {"id": h.role.id, "title": h.role.title, "skill": h.role.skill, "skills": [h.role.skill],
                             "model": h.role.model, "grants": list(h.role.grants), "tools": [], "resources": [],
                             "package": {"root": pkg.name, "digest": pkg.digest}}
            hs.append(d)
        return {"release": self.release, "native": True, "family": self.family, "digest": self.digest, "handlers": hs,
                "types": self.types, "principals": {k: list(v) for k, v in self.principals.items()},
                "metadata": self.metadata, "fields": [], "views": []}
