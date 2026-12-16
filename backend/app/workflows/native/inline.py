"""Agents placed directly in a workflow (the Agent stencil): a schema-4 definition's top-level `agents` map.

    "agents": {"<agentId>": {"title", "role", "instructions", "model": {"adapter", "settings", "from"?}, "skill"?,
                             "tools": [], "inputs": {port: {type, required?}}, "outputs": {port: {type}},
                             "outcomes": {outcome: [output ports]}}}

A node places one with `kind: "agent"`, `handler: "agent:<agentId>"`, `role: "agent.<agentId>"` and the Skill the
Agent binds. Nothing is minted or frozen first: the definition's own revision is the Agent's revision. A run composes
its registry release with these Agents (`compose`): the same release name, the base's types, packages, handlers and
model, plus one Agent handler per entry, with its role, model profile (recorded under `model.profiles`) and Skill
package. The composition is deterministic, so its digest is pinned by the run like any release and every step checks
it again: a changed base release, Skill package or Agent spec stops the run (`registry_changed`), never another
revision.

What an Agent may do is what the release's own Agent leaves may do, never more: it is offered no tool (`tools` must be
empty), its outputs issue no grant, its ports use the release's types, its Skill is a reviewed package one of the
host's releases registers by an immutable reference (default: the shipped `workflow.agent@1`), and its model is a
profile of a registered adapter with every option checked (`profile_settings`, fixed options cannot be widened)."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .packages import PackageError, PackageStore
from .registry import MODEL_ADAPTERS, NativeHandler, NativeRegistry, NativeResult, NativeRole, Port, profile_settings
from .types import check

PACKAGES = Path(__file__).resolve().parent / "inline" / "packages"
DEFAULT_SKILL = "workflow.agent@1"
HANDLER_PREFIX = "agent:"
ROLE_PREFIX = "agent."
MODEL_PREFIX = "agent."
AGENT_KEYS = {"title", "role", "instructions", "model", "skill", "tools", "inputs", "outputs", "outcomes"}
REQUIRED = {"title", "instructions", "model", "outputs", "outcomes"}
MODEL_KEYS = {"adapter", "settings", "from"}
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
OUTCOME_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}@[1-9][0-9]{0,5}")
MAX_AGENTS = 32
MAX_INSTRUCTIONS = 20000
RESERVED_OUTCOMES = ("end", "timeout")

_default = PackageStore()
_default.register(DEFAULT_SKILL, PACKAGES / "workflow-agent")
_cache: dict[tuple[str, str, str], NativeRegistry] = {}


def handler_of(agent_id: str) -> str:
    return HANDLER_PREFIX + agent_id


def role_of(agent_id: str) -> str:
    return ROLE_PREFIX + agent_id


def model_ref(agent_id: str) -> str:
    return f"{MODEL_PREFIX}{agent_id}@inline"


def agents_of(d: Any) -> dict[str, Any]:
    a = d.get("agents") if isinstance(d, dict) else None
    return a if isinstance(a, dict) else {}


def sha(x: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                                      .encode()).hexdigest()


def default_spec(agent_id: str, title: str = "Agent") -> dict[str, Any]:
    """The spec `+ New Agent` starts from: a live host-CLI profile with its defaults and the default Skill, no ports
    (the canvas adds one output of a text type of the release, written by `done`)."""
    return {"title": title, "role": "", "instructions": "Describe what this Agent does with its input.",
            "model": {"adapter": "agent-cli", "settings": profile_settings("agent-cli", None)[0]},
            "skill": DEFAULT_SKILL, "tools": [], "inputs": {}, "outputs": {}, "outcomes": {"done": []}}


# --------------------------------------------------------------------------- the packages an Agent may bind
def skill_package(ref: str, base: NativeRegistry, releases: dict[str, Any]):
    """The reviewed package `ref` names: the shipped default, the base release's own, else the first native release
    (by name) that registers it. None: no release on this host registers it."""
    if ref == DEFAULT_SKILL:
        return _default.get(ref)
    if ref in base.packages.packages:
        return base.packages.packages[ref]
    for name in sorted(releases):
        r = releases[name]
        if getattr(r, "native", False) and ref in r.packages.packages:
            return r.packages.packages[ref]
    return None


def skills(releases: dict[str, Any]) -> list[dict[str, Any]]:
    """Every reviewed package an Agent may bind on this host (ref, package root and digest, where it comes from)."""
    out = {DEFAULT_SKILL: {"ref": DEFAULT_SKILL, "package": "workflow-agent", "digest": _default.get(DEFAULT_SKILL).digest,
                           "release": None, "default": True}}
    for name in sorted(releases):
        r = releases[name]
        if not getattr(r, "native", False):
            continue
        for ref, pkg in sorted(r.packages.packages.items()):
            out.setdefault(ref, {"ref": ref, "package": pkg.name, "digest": pkg.digest, "release": name, "default": False})
    return list(out.values())


# --------------------------------------------------------------------------- validation
def problems(agents: Any, base: NativeRegistry, releases: dict[str, Any]) -> list[dict[str, Any]]:
    """Every problem of a definition's `agents` map against the release it composes with (empty: valid). Each has a
    path under `agents.`, a code, a message and, where one exists, a repair."""
    out: list[dict[str, Any]] = []

    def e(path: str, code: str, message: str, repair: str | None = None, agent: str | None = None) -> None:
        out.append({"path": path, "code": code, "message": message, **({"repair": repair} if repair else {}),
                    **({"agent": agent} if agent else {})})

    if not isinstance(agents, dict):
        e("agents", "bad_agents", "agents is a map of Agent id → Agent")
        return out
    if len(agents) > MAX_AGENTS:
        e("agents", "too_many_agents", f"at most {MAX_AGENTS} Agents in one workflow")
    for aid, spec in agents.items():
        ap = f"agents.{aid}"
        if not isinstance(aid, str) or not ID_RE.fullmatch(aid):
            e(ap, "bad_id", "an Agent id starts with a letter, then letters, digits or _ (at most 64)")
            continue
        out += [dict(x, agent=aid) for x in spec_problems(spec, ap, base, releases)]
    return out


def spec_problems(spec: Any, ap: str, base: NativeRegistry, releases: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def e(path: str, code: str, message: str, repair: str | None = None) -> None:
        out.append({"path": path, "code": code, "message": message, **({"repair": repair} if repair else {})})

    if not isinstance(spec, dict):
        e(ap, "bad_agent", "an Agent is an object (title, instructions, model, outputs, outcomes…)")
        return out
    for k in spec:
        if k not in AGENT_KEYS:
            e(f"{ap}.{k}", "unknown_field", f"unknown field {k!r} (the format is closed)", f"remove {k!r}")
    for k in sorted(REQUIRED - set(spec)):
        e(f"{ap}.{k}", "missing_field", f"{k!r} is required", f"add {k!r}")
    t = spec.get("title")
    if "title" in spec and (not isinstance(t, str) or not t.strip() or len(t) > 80):
        e(f"{ap}.title", "bad_title", "the name is 1 to 80 characters")
    r = spec.get("role", "")
    if not isinstance(r, str) or len(r) > 200:
        e(f"{ap}.role", "bad_role", "the role is a text of at most 200 characters")
    ins = spec.get("instructions")
    if "instructions" in spec and (not isinstance(ins, str) or not ins.strip() or len(ins) > MAX_INSTRUCTIONS):
        e(f"{ap}.instructions", "bad_instructions", f"the instructions are 1 to {MAX_INSTRUCTIONS} characters")
    # the model profile
    m = spec.get("model")
    if "model" in spec:
        if not isinstance(m, dict):
            e(f"{ap}.model", "bad_model", "model is {adapter, settings}")
        else:
            for k in m:
                if k not in MODEL_KEYS:
                    e(f"{ap}.model.{k}", "unknown_field", f"unknown field {k!r} (the format is closed)", f"remove {k!r}")
            ad = m.get("adapter")
            if ad not in MODEL_ADAPTERS:
                e(f"{ap}.model.adapter", "unknown_adapter",
                  f"this host registers no model adapter {ad!r} (registered: {', '.join(MODEL_ADAPTERS)})")
            elif "settings" in m and not isinstance(m["settings"], dict):
                e(f"{ap}.model.settings", "bad_setting", "settings is a map of option → value")
            else:
                for p in profile_settings(ad, m.get("settings"))[1]:
                    e(f"{ap}.model.{p['path']}", p["code"], p["message"])
            if "from" in m and not (isinstance(m["from"], str) and REF_RE.fullmatch(m["from"])):
                e(f"{ap}.model.from", "bad_ref", "from names the library profile it was copied from (name@revision)")
    # the Skill
    sk = spec.get("skill", DEFAULT_SKILL)
    if not isinstance(sk, str) or not REF_RE.fullmatch(sk):
        e(f"{ap}.skill", "bad_ref", "skill is an immutable Skill reference (name@revision)")
    elif skill_package(sk, base, releases) is None:
        e(f"{ap}.skill", "skill_unavailable", f"no reviewed package is registered as {sk} on this host",
          f"bind a reviewed Skill (or remove skill: {DEFAULT_SKILL})")
    # tools: what the native leaf boundary offers (none): the list documents the request, it can never widen it
    tools = spec.get("tools", [])
    if not isinstance(tools, list):
        e(f"{ap}.tools", "bad_tools", "tools is a list")
    elif tools:
        e(f"{ap}.tools", "tool_unavailable", "an Agent leaf on this host is offered no tool (the model runs in a "
                                             "read-only session in an empty scratch folder)", "remove every tool")
    # ports
    for side in ("inputs", "outputs"):
        ports = spec.get(side, {})
        if not isinstance(ports, dict):
            e(f"{ap}.{side}", "bad_ports", f"{side} maps port names to {{type}}")
            continue
        for port, ps in ports.items():
            pp = f"{ap}.{side}.{port}"
            if not isinstance(port, str) or not ID_RE.fullmatch(port):
                e(pp, "bad_port", "a port name starts with a letter, then letters, digits or _")
                continue
            if not isinstance(ps, dict) or set(ps) - {"type", "required"} or "type" not in ps:
                e(pp, "bad_port", "a port is {type, required?}")
                continue
            if ps["type"] not in base.types:
                e(f"{pp}.type", "unknown_type", f"{base.release} has no type {ps['type']!r}",
                  f"use one of: {', '.join(sorted(base.types))}")
            if "required" in ps and not isinstance(ps["required"], bool):
                e(f"{pp}.required", "bad_port", "required is true or false")
            if side == "outputs" and "required" in ps:
                e(f"{pp}.required", "bad_port", "an output port is written by the outcomes that list it")
    oc = spec.get("outcomes")
    outs = spec.get("outputs") if isinstance(spec.get("outputs"), dict) else {}
    if "outcomes" in spec:
        if not isinstance(oc, dict) or not oc:
            e(f"{ap}.outcomes", "bad_outcomes", "outcomes is a non-empty map of outcome → the output ports it writes")
        else:
            used: set[str] = set()
            for name, ports in oc.items():
                op = f"{ap}.outcomes.{name}"
                if not isinstance(name, str) or not OUTCOME_RE.fullmatch(name) or name in RESERVED_OUTCOMES:
                    e(op, "bad_outcome", "an outcome is lower-case letters, digits and _ (not end or timeout)")
                    continue
                if not isinstance(ports, list) or len(set(map(str, ports))) != len(ports):
                    e(op, "bad_outcome", "an outcome lists distinct output ports")
                    continue
                for x in ports:
                    if x not in outs:
                        e(op, "unknown_port", f"{x!r} is not an output of this Agent", f"declare outputs.{x}")
                used |= {x for x in ports if isinstance(x, str)}
            for x in outs:
                if x not in used:
                    e(f"{ap}.outputs.{x}", "unused_output", f"no outcome writes {x!r}", "list it under an outcome")
    return out


# --------------------------------------------------------------------------- the handlers
def _check(ctx: Any, values: dict[str, Any], data: Any) -> list[str]:
    h = ctx.handler
    ports = h.outcomes.get(ctx.reply_outcome or "", ())
    if not isinstance(data, dict) or set(data) != set(ports):
        return [f"the data of outcome {ctx.reply_outcome} is one object with exactly {list(ports) or 'no fields'}"]
    out: list[str] = []
    for p in ports:
        out += [f"{d['path']}: {d['message']}" for d in check(data[p], {"ref": h.outputs[p].type}, ctx.registry.types, p)]
    return out


def _run(ctx: Any, values: dict[str, Any], data: dict[str, Any]) -> NativeResult:
    oc = ctx.reply_outcome
    ports = ctx.handler.outcomes[oc]
    return NativeResult(oc, {p: copy.deepcopy(data[p]) for p in ports}, note=f"{ctx.handler.title}: {oc}")


def handler(agent_id: str, spec: dict[str, Any], pkg_ref: str) -> NativeHandler:
    title = spec["title"].strip()
    role_text = (spec.get("role") or "").strip()
    instr = (f"You are {role_text}.\n\n" if role_text else "") + spec["instructions"]
    return NativeHandler(
        handler_of(agent_id), "agent", title, role_text or "An Agent placed in this workflow",
        inputs={p: Port(v["type"], bool(v.get("required", True))) for p, v in (spec.get("inputs") or {}).items()},
        outputs={p: Port(v["type"]) for p, v in spec["outputs"].items()},
        outcomes={k: tuple(v) for k, v in spec["outcomes"].items()}, run=_run, check=_check,
        config={"inline": {"agent": agent_id, "specSha256": sha(spec)}},
        role=NativeRole(role_of(agent_id), title, instr, pkg_ref, model_ref(agent_id)))


# --------------------------------------------------------------------------- the composition
def compose(base: NativeRegistry, agents: dict[str, Any], releases: dict[str, Any]) -> NativeRegistry:
    """`base` with the valid Agents of `agents` added (an invalid one is left out: validation names its problems).
    Deterministic: the same base, Agents and packages give the same release (cached) and the same digest."""
    if not agents:
        return base
    key = (base.release, base.digest, sha(agents))
    hit = _cache.get(key)
    if hit is not None:
        return hit
    bad = {x.get("agent") for x in problems(agents, base, releases)}
    reg = NativeRegistry(base.release, base.types, mode=base.mode, model=copy.deepcopy(base.model),
                         principals=dict(base.principals), family=base.family)
    reg.base = base.base
    reg.artifacts = base.artifacts
    reg.events = base.events
    reg.packages.packages.update(base.packages.packages)
    reg.handlers.update(base.handlers)
    added = []
    for aid in sorted(agents):
        spec = agents[aid]
        if aid in bad or handler_of(aid) in reg.handlers:
            continue
        ref = spec.get("skill") or DEFAULT_SKILL
        pkg = skill_package(ref, base, releases)
        assert pkg is not None
        reg.packages.packages[ref] = pkg
        m = spec["model"]
        reg.model.setdefault("profiles", {})[model_ref(aid)] = {
            "adapter": m["adapter"], "settings": profile_settings(m["adapter"], m.get("settings"))[0],
            **({"from": m["from"]} if m.get("from") else {})}
        try:
            reg.add(handler(aid, spec, ref))
        except (AssertionError, KeyError, PackageError):
            continue
        added.append(aid)
    reg.metadata = {**base.metadata, "derivedFrom": base.release, "baseDigest": base.digest,
                    "inlineAgents": added, "agentsSha256": sha(agents)}
    if len(_cache) > 256:
        _cache.clear()
    _cache[key] = reg
    return reg


def release_for(releases: dict[str, Any], d: Any) -> Any:
    """The release a definition runs on (None: not on this host): its registry release, composed with the Agents it
    places when it is a native one."""
    reg = releases.get(d.get("registry") or "") if isinstance(d, dict) else None
    if reg is not None and getattr(reg, "native", False) and agents_of(d):
        return compose(reg, agents_of(d), releases)
    return reg


def is_placed(n: Any) -> bool:
    return isinstance(n, dict) and str(n.get("handler") or "").startswith(HANDLER_PREFIX)


def describe(agents: dict[str, Any], reg: NativeRegistry) -> list[dict[str, Any]]:
    """The composed Agent handlers as the registry describes them (what the canvas merges into its palette)."""
    names = {handler_of(a) for a in agents}
    return [h for h in reg.describe()["handlers"] if h["name"] in names]
