"""Native registry releases (schema 3 / 4 graphs): the typed handler contracts a native graph resolves against.

A release is immutable: its types (`types.py`), its handlers (typed input and output ports, outcomes with the output
set each one produces, End statuses), each Agent leaf's role, Skill package and model binding, the projections it
authorizes and its observer principals. Its manifest digest identifies it; a run pins that digest and the package
identity of every bound Skill.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .packages import PackageStore
from .types import resolve, restricted_paths, type_label

NATIVE_FORMAT = "native@1"

# The option contract of each model adapter a native release may bind. A model profile is one adapter with every
# option pinned. The three capability options are what a leaf's requirements are compared with; a connection is a
# host-managed reference name, never a secret value.
MODEL_ADAPTERS: dict[str, dict[str, Any]] = {
    "scripted": {
        "title": "Scripted model (offline)", "scripted": True,
        "doc": "Replies from the fixture world of the run. Only the model reply is scripted; it needs no credential.",
        "settings": {
            "structuredOutput": {"type": "boolean", "default": True, "capability": True,
                                 "doc": "The reply is one JSON object checked against the leaf's outcomes and outputs."},
            "toolCalls": {"type": "boolean", "default": False, "capability": True,
                          "doc": "The model may be offered tools."},
            "inputModalities": {"type": "list", "of": ["text", "image"], "default": ["text"], "capability": True,
                                "doc": "What the model accepts as input."},
            "maxOutputTokens": {"type": "integer", "min": 1, "max": 65536, "default": 4096, "doc": "Output limit."},
            "timeoutSeconds": {"type": "integer", "min": 1, "max": 600, "default": 60, "doc": "Time limit of one call."},
        },
    },
    "agent-cli": {
        "title": "Host agent CLI (live)", "live": True,
        "doc": "Each call is a fresh read-only session of one of this host's agent CLIs, in an empty scratch folder. "
               "The connection is the CLI's own login on this host: no secret is stored in the profile.",
        "connection": "the provider CLI's own login on this host",
        "settings": {
            "provider": {"type": "choice", "of": ["opencode", "codex", "antigravity"], "default": "opencode",
                         "doc": "The agent CLI that answers (it must be enabled and available on this host)."},
            "model": {"type": "string", "default": "", "maxLength": 200, "pattern": r"[A-Za-z0-9][A-Za-z0-9._:/@+-]*|",
                      "patternDoc": "a provider model identifier such as anthropic/claude-sonnet-4, or empty",
                      "doc": "The provider's model identifier; empty: the provider's configured default. The "
                             "identifier the provider reports is recorded with every call."},
            "structuredOutput": {"type": "boolean", "default": True, "capability": True,
                                 "doc": "The reply is one JSON object checked against the leaf's outcomes and outputs."},
            "toolCalls": {"type": "boolean", "default": False, "capability": True, "fixed": True,
                          "doc": "Not offered: this adapter gives a native leaf no tool."},
            "inputModalities": {"type": "list", "of": ["text"], "default": ["text"], "capability": True,
                                "doc": "What the model accepts as input (text only through a CLI prompt)."},
            "maxOutputChars": {"type": "integer", "min": 100, "max": 200000, "default": 20000,
                               "doc": "Output limit: a longer answer is refused as invalid output."},
            "timeoutSeconds": {"type": "integer", "min": 10, "max": 3600, "default": 300,
                               "doc": "Time limit of one call."},
        },
    },
}
CAPABILITIES = tuple(k for k, v in MODEL_ADAPTERS["scripted"]["settings"].items() if v.get("capability"))


def profile_settings(adapter: str, settings: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The complete settings of a profile (the adapter's defaults where none is given) and its field-level problems."""
    contract = MODEL_ADAPTERS.get(adapter)
    if contract is None:
        return {}, [{"path": "adapter", "code": "unknown_adapter",
                     "message": f"this host registers no model adapter {adapter!r} (registered: {', '.join(MODEL_ADAPTERS)})"}]
    out = {k: copy.deepcopy(v["default"]) for k, v in contract["settings"].items()}
    problems: list[dict[str, Any]] = []
    for k, v in (settings or {}).items():
        spec = contract["settings"].get(k)
        path = f"settings.{k}"
        if spec is None:
            problems.append({"path": path, "code": "unsupported_setting",
                             "message": f"the {adapter} adapter has no setting {k!r} (it has: {', '.join(contract['settings'])})"})
        elif spec.get("fixed") and v != spec["default"]:
            problems.append({"path": path, "code": "unsupported_setting",
                             "message": f"the {adapter} adapter supports only {k} = {json.dumps(spec['default'])}"})
        elif spec["type"] == "boolean" and not isinstance(v, bool):
            problems.append({"path": path, "code": "bad_setting", "message": f"{k} is true or false"})
        elif spec["type"] == "integer" and (isinstance(v, bool) or not isinstance(v, int) or not spec["min"] <= v <= spec["max"]):
            problems.append({"path": path, "code": "bad_setting",
                             "message": f"{k} is a whole number from {spec['min']} to {spec['max']}"})
        elif spec["type"] == "list" and (not isinstance(v, list) or not v or len(set(map(str, v))) != len(v)
                                         or any(x not in spec["of"] for x in v)):
            problems.append({"path": path, "code": "bad_setting",
                             "message": f"{k} is a non-empty list of distinct values out of {', '.join(spec['of'])}"})
        elif spec["type"] == "choice" and v not in spec["of"]:
            problems.append({"path": path, "code": "bad_setting", "message": f"{k} is one of {', '.join(spec['of'])}"})
        elif spec["type"] == "string" and (not isinstance(v, str) or len(v) > spec["maxLength"]
                                           or not re.fullmatch(spec["pattern"], v)):
            problems.append({"path": path, "code": "bad_setting", "message": f"{k}: {spec['patternDoc']}"})
        else:
            out[k] = copy.deepcopy(v)
    return out, problems


def missing_capabilities(requires: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    """What a leaf requires of its model that a profile with these settings does not provide."""
    out = [k for k in ("structuredOutput", "toolCalls") if requires.get(k) and not settings.get(k)]
    out += [f"inputModalities: {m}" for m in requires.get("inputModalities", []) if m not in settings.get("inputModalities", [])]
    return out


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
    # an output port: the grant its value carries; an input port: the grant the bound value must carry (it then
    # accepts only the output of a handler that issues it — a plain value has no authority)
    grant: str | None = None


@dataclass(frozen=True)
class NativeRole:
    id: str
    title: str
    instructions: str
    skill: str  # the one Skill reference the leaf binds (a reviewed package)
    model: str  # the model binding (fixture: scripted@1)
    grants: tuple[str, ...] = ()
    # the AGENTS.md files the Agent is given, in order ((label, text) each; label: "name r<revision>"), and whether
    # the agent CLI's own AGENTS.md discovery is turned off for its calls
    agents_md: tuple[tuple[str, str], ...] = ()
    isolate: bool = False
    # the Agent may edit files of a Task Force attempt's workspace (its CLI turns there are not started read-only)
    writes: bool = False


@dataclass
class NativeResult:
    outcome: str
    outputs: dict[str, Any] = field(default_factory=dict)
    status: str | None = None  # End handlers: the run status
    note: str = ""
    decision: dict[str, Any] = field(default_factory=dict)
    units: dict[str, str | None] = field(default_factory=dict)  # port → the unit a reported measurement was taken in


@dataclass
class NativeHandler:
    name: str
    kind: str  # task | agent | end | wait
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
    # wait: (ctx, values, event payload) -> NativeResult, or None when the adapter does not confirm the event; its
    # config names the event, correlateBy {payload field: input port} and timeoutSeconds (outcome `timeout`)
    resolve: Callable | None = None


class NativeRegistry:
    native = True

    def __init__(self, release: str, types: dict[str, Any], *, mode: str = "fixture", model: dict[str, Any] | None = None,
                 principals: dict[str, tuple[str, ...]] | None = None, family: str | None = None):
        self.release = release
        self.family = family or release.split("@")[0]
        self.base: str | None = None  # a release the host derived (library.py): the shipped release it started from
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
        elif h.kind == "wait":
            assert h.resolve is not None and h.config.get("event") in self.events and h.outcomes.get("timeout") == (), h.name
            assert set(h.config.get("correlateBy") or {}).issubset(self.events[h.config["event"]].correlation), h.name
        if not h.identity:
            h.identity = f"runtime:{h.name}"
        self.handlers[h.name] = h
        return h

    def restricted(self, type_name: str) -> list[str]:
        return restricted_paths({"ref": type_name}, self.types)

    def model_profile(self, ref: str) -> dict[str, Any]:
        """The model profile a role of this release binds: one this release records (`model.profiles`), else a shipped
        scripted profile, which is the adapter with its default settings."""
        p = (self.model.get("profiles") or {}).get(ref)
        if p is not None:
            return {"ref": ref, **copy.deepcopy(p)}
        return {"ref": ref, "adapter": "scripted", "settings": profile_settings("scripted", None)[0]}

    def model_requirements(self, handler: str) -> dict[str, Any]:
        """What an Agent leaf of this release needs from its model: a typed reply always, tool calls when the release
        offers the leaf any tool."""
        assert self.handlers[handler].role is not None, handler
        return {"structuredOutput": True, "toolCalls": bool(self.model.get("externalTools")), "inputModalities": ["text"]}

    @staticmethod
    def _port(v: Port) -> dict[str, Any]:
        return {"type": v.type, "required": v.required, **({"grant": v.grant} if v.grant else {})}

    def manifest(self) -> dict[str, Any]:
        """Everything that decides what a run of this release does (a copy: the release is immutable)."""
        hs: dict[str, Any] = {}
        for h in sorted(self.handlers.values(), key=lambda h: h.name):
            e: dict[str, Any] = {"kind": h.kind, "identity": h.identity,
                                 "inputs": {p: self._port(v) for p, v in h.inputs.items()},
                                 "outputs": {p: self._port(v) for p, v in h.outputs.items()},
                                 "outcomes": {k: list(v) for k, v in h.outcomes.items()}, "statuses": list(h.statuses),
                                 "trusted": h.trusted, "config": copy.deepcopy(h.config)}
            if h.role:
                pkg = self.packages.get(h.role.skill)
                e["role"] = {"id": h.role.id, "title": h.role.title, "model": h.role.model, "grants": list(h.role.grants),
                             "skill": h.role.skill, "package": {"root": pkg.name, "digest": pkg.digest},
                             "instructionsSha256": hashlib.sha256(h.role.instructions.encode()).hexdigest()}
                if h.role.agents_md or h.role.isolate:
                    e["role"]["agentsMd"] = {"files": [{"name": n, "sha256": hashlib.sha256(t.encode()).hexdigest()}
                                                       for n, t in h.role.agents_md], "isolate": h.role.isolate}
                if h.role.writes:
                    e["role"]["workspace"] = "write"
            hs[h.name] = e
        return {"release": self.release, "format": NATIVE_FORMAT, "mode": self.mode, "model": copy.deepcopy(self.model),
                "types": copy.deepcopy(self.types), "handlers": hs,
                "principals": {k: list(v) for k, v in self.principals.items()},
                "artifacts": self.artifacts.manifest() if self.artifacts is not None else {}}

    @property
    def digest(self) -> str:
        m = json.dumps(self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(m.encode()).hexdigest()

    def describe(self) -> dict[str, Any]:
        hs = []
        for h in self.handlers.values():
            d: dict[str, Any] = {
                "name": h.name, "kind": h.kind, "title": h.title, "doc": h.doc, "identity": h.identity,
                "inputs": [{"name": p, "type": v.type, "label": type_label({"ref": v.type}), "required": v.required,
                            **({"grant": v.grant} if v.grant else {})} for p, v in h.inputs.items()],
                "outputs": [{"name": p, "type": v.type, "required": v.required, **({"grant": v.grant} if v.grant else {})}
                            for p, v in h.outputs.items()],
                "outcomes": list(h.outcomes), "outputSets": {k: list(v) for k, v in h.outcomes.items()},
                "statuses": list(h.statuses), "trusted": h.trusted, "config": copy.deepcopy(h.config),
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
                "types": copy.deepcopy(self.types), "principals": {k: list(v) for k, v in self.principals.items()},
                "metadata": dict(self.metadata), "fields": [], "views": []}
