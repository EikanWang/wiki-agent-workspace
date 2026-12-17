"""Agents placed directly in a workflow (the Agent stencil): a schema-4 definition's top-level `agents` map.

    "agents": {"<agentId>": {"title", "role", "instructions", "model": {"adapter", "settings", "from"?}, "skill"?,
                             "tools": [tool…], "access"?: {"sources": [collection…]},
                             "inputs": {port: {type, required?}}, "outputs": {port: {type}},
                             "outcomes": {outcome: [output ports]},
                             "agentsMd"?: {"inherit"?, "files": [{"ref"?, "title"?, "text"}], "isolate"?}}}
    "agentsMd": [{"ref"?, "title"?, "text"}]   (optional: the workflow's shared AGENTS.md files)

A node places one with `kind: "agent"`, `handler: "agent:<agentId>"`, `role: "agent.<agentId>"` and the Skill the
Agent binds. Nothing is minted or frozen first: the definition's own revision is the Agent's revision. A run composes
its registry release with these Agents (`compose`): the same release name, the base's types, packages, handlers and
model, plus one Agent handler per entry, with its role, model profile (recorded under `model.profiles`) and Skill
package. The composition is deterministic, so its digest is pinned by the run like any release and every step checks
it again: a changed base release, Skill package or Agent spec stops the run (`registry_changed`), never another
revision.

What an Agent may do is opted into, never more than the host offers. By default it is offered no tool. It may opt into
the host's read-only source tools (`TOOLS`: `sources.search`, `sources.read`), which the host runs for it through a
gateway (the model's own session still runs in an empty scratch folder, see the opencode limitation in
WORKFLOWS.md), on the source collections it names
under `access.sources` only. A collection must be one the host configures (`[workflows.sources]`, checked before a
live run and again at every call), and the host policy may revoke a tool or the whole role. Its outputs issue no grant, its ports use the release's types, its Skill is a reviewed package one of the
host's releases registers by an immutable reference (default: the shipped `workflow.agent@1`), and its model is a
profile of a registered adapter with every option checked (`profile_settings`, fixed options cannot be widened).

AGENTS.md files: an Agent with `agentsMd` is given, in order, the workflow's shared files (top-level `agentsMd`, when
it `inherit`s them) and then its own, each the text of a library AGENTS.md revision (`ref`, copied into the
definition, so the definition's revision pins it) or one written in place. Its model calls then turn off the agent
CLI's own AGENTS.md discovery where the CLI allows it (`isolate`, default true). Without `agentsMd` an Agent is given
none and is not isolated, as before."""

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
AGENT_KEYS = {"title", "role", "instructions", "model", "skill", "tools", "access", "inputs", "outputs", "outcomes",
              "agentsMd"}
AGENTS_MD_KEYS = {"inherit", "files", "isolate"}
AGENTS_MD_FILE_KEYS = {"ref", "title", "text"}
# The tools an Agent placed in a workflow may opt into: the host's read-only source tools, run by the host through a
# gateway on the collections in `access.sources`. Nothing else is offered: a tool that writes, runs a command, reaches
# the network or another agent would need an approval the native leaf boundary cannot ask for.
TOOLS = ("sources.search", "sources.read")
NOT_OFFERED = {"fs.read": "reading the host's files", "fs.write": "writing files", "shell": "running commands",
               "web": "the network", "roles.invoke": "calling another agent", "publish.answer": "publishing"}
ACCESS_KEYS = {"sources"}
COLLECTION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
REQUIRED = {"title", "instructions", "model", "outputs", "outcomes"}
MODEL_KEYS = {"adapter", "settings", "from"}
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
OUTCOME_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}@[1-9][0-9]{0,5}")
MAX_AGENTS = 32
MAX_INSTRUCTIONS = 20000
RESERVED_OUTCOMES = ("end", "timeout")

_default = PackageStore()
_default.register(DEFAULT_SKILL, PACKAGES / "workflow-agent")
_cache: dict[tuple[NativeRegistry, str, str, tuple[int, ...]], NativeRegistry] = {}


def handler_of(agent_id: str) -> str:
    return HANDLER_PREFIX + agent_id


def role_of(agent_id: str) -> str:
    return ROLE_PREFIX + agent_id


def model_ref(agent_id: str) -> str:
    return f"{MODEL_PREFIX}{agent_id}@inline"


def shared_of(d: Any) -> list[Any]:
    """The workflow's shared AGENTS.md files (top-level `agentsMd`)."""
    a = d.get("agentsMd") if isinstance(d, dict) else None
    return a if isinstance(a, list) else []


def agents_md_of(spec: Any, shared: list[Any] = ()) -> list[tuple[str, str]]:
    """The AGENTS.md files an Agent spec is given, in order ((label, text) each): the shared ones when it inherits
    them, then its own."""
    am = spec.get("agentsMd") if isinstance(spec, dict) else None
    if not isinstance(am, dict):
        return []
    own = am.get("files") if isinstance(am.get("files"), list) else []
    mine = _refs(own)
    # a shared library revision the Agent also lists itself, with the same copied text, is given once, where the
    # Agent lists it (copies that differ are both kept, and conflicting_agents_md refuses them)
    common = [f for f in (shared if isinstance(shared, list) else []) if not (
        _ref(f) in mine and f.get("text") == mine[_ref(f)])] if am.get("inherit") else []
    out = []
    for i, f in enumerate([*common, *own]):
        if isinstance(f, dict) and isinstance(f.get("text"), str):
            title = f.get("title") if isinstance(f.get("title"), str) else None
            out.append((title or _ref(f) or f"AGENTS.md {i + 1}", f["text"]))
    return out


def _ref(f: Any) -> str | None:
    """The library ref of a file, or None (written in place, or a ref of the wrong type: bad_ref says so)."""
    return f["ref"] if isinstance(f, dict) and isinstance(f.get("ref"), str) and f["ref"] else None


def _refs(files: list[Any]) -> dict[str, Any]:
    return {r: f.get("text") for f in files if (r := _ref(f)) is not None}


def preview(spec: Any, shared: list[Any] = ()) -> dict[str, Any]:
    """What an Agent spec is given, exactly as its calls are (runtime.build_request's files_section): the files in
    order (label, bytes, sha256), the system message part they make and their problems."""
    from ... import instructions

    files = agents_md_of(spec, list(shared))
    am = spec.get("agentsMd") if isinstance(spec, dict) else None
    probs = [*file_problems(list(shared), "shared"), *given_problems(spec, shared, "agentsMd"),
             *(file_problems(am.get("files", []), "agentsMd.files") if isinstance(am, dict) else [])]
    return {"files": [{"label": lb, "bytes": len(t.encode()), "sha256": hashlib.sha256(t.encode()).hexdigest()}
                      for lb, t in files],
            "bytes": sum(len(t.encode()) for _, t in files), "isolate": isolates(spec),
            "prompt": instructions.files_section(files) if files else "", "problems": probs,
            "limits": {"files": instructions.MAX_FILES, "file": instructions.MAX_FILE, "total": instructions.MAX_TOTAL}}


def given_problems(spec: Any, shared: list[Any], where: str) -> list[dict[str, Any]]:
    """The limits of every file an Agent is given together: its own and the shared ones it inherits."""
    from ... import instructions

    given = agents_md_of(spec, list(shared))
    total = sum(len(t.encode()) for _, t in given)
    out = []
    am = spec.get("agentsMd") if isinstance(spec, dict) else None
    if isinstance(am, dict) and am.get("inherit") and isinstance(am.get("files"), list):
        mine = _refs(am["files"])
        for ref, text in _refs(list(shared) if isinstance(shared, (list, tuple)) else []).items():
            if ref in mine and mine[ref] != text:
                out.append({"path": where, "code": "conflicting_agents_md", "repair": "copy the library revision again "
                            "into both lists, or remove one of them",
                            "message": f"{ref} is in the workflow's shared files and in this Agent's own with different "
                                       f"copied text: an Agent is given a library revision once, with one text"})
    if total > instructions.MAX_TOTAL:
        out.append({"path": where, "code": "agents_md_too_large", "message": f"the AGENTS.md files of an Agent have at "
                    f"most {instructions.MAX_TOTAL // 1024} KB together"})
    if len(given) > instructions.MAX_FILES:
        out.append({"path": where, "code": "too_many_agents_md", "repair": "inherit fewer, or list fewer",
                    "message": f"an Agent is given at most {instructions.MAX_FILES} AGENTS.md files, the workflow's "
                               f"shared ones it inherits included ({len(given)} given)"})
    return out


def isolates(spec: Any) -> bool:
    am = spec.get("agentsMd") if isinstance(spec, dict) else None
    return isinstance(am, dict) and am.get("isolate", True) is not False


def file_problems(files: Any, path: str) -> list[dict[str, Any]]:
    """The problems of a list of AGENTS.md files ({ref?, title?, text} each)."""
    from ... import instructions

    out: list[dict[str, Any]] = []

    def e(p: str, code: str, message: str, repair: str | None = None) -> None:
        out.append({"path": p, "code": code, "message": message, **({"repair": repair} if repair else {})})

    if not isinstance(files, list):
        e(path, "bad_agents_md", "the AGENTS.md files are a list of {ref?, title?, text}")
        return out
    if len(files) > instructions.MAX_FILES:
        e(path, "too_many_agents_md", f"at most {instructions.MAX_FILES} AGENTS.md files")
    refs = [f.get("ref") for f in files if isinstance(f, dict) and f.get("ref")]
    if len(set(map(str, refs))) != len(refs):
        e(path, "duplicate_agents_md", "each AGENTS.md revision is listed once", "remove the second one")
    for i, f in enumerate(files):
        fp = f"{path}.{i}"
        if not isinstance(f, dict):
            e(fp, "bad_agents_md", "an AGENTS.md file is {ref?, title?, text}")
            continue
        for k in f:
            if k not in AGENTS_MD_FILE_KEYS:
                e(f"{fp}.{k}", "unknown_field", f"unknown field {k!r} (the format is closed)", f"remove {k!r}")
        t = f.get("text")
        if not isinstance(t, str) or not t.strip():
            e(f"{fp}.text", "empty_agents_md", "an AGENTS.md file has text (Markdown)")
        elif len(t.encode()) > instructions.MAX_FILE:
            e(f"{fp}.text", "agents_md_too_large", f"an AGENTS.md file has at most {instructions.MAX_FILE // 1024} KB")
        if "ref" in f and not (isinstance(f["ref"], str) and REF_RE.fullmatch(f["ref"])):
            e(f"{fp}.ref", "bad_ref", "ref names the library AGENTS.md revision it was copied from (name@revision)")
        if "title" in f and not (isinstance(f["title"], str) and 0 < len(f["title"]) <= 80):
            e(f"{fp}.title", "bad_title", "the title is 1 to 80 characters")
    return out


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
def problems(agents: Any, base: NativeRegistry, releases: dict[str, Any], shared: list[Any] = ()) -> list[dict[str, Any]]:
    """Every problem of a definition's `agents` map against the release it composes with (empty: valid). Each has a
    path under `agents.`, a code, a message and, where one exists, a repair. `shared`: the workflow's shared AGENTS.md
    files (an Agent that inherits them is given them too)."""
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
        out += [dict(x, agent=aid) for x in given_problems(spec, shared, f"{ap}.agentsMd")]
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
            if not isinstance(ad, str) or ad not in MODEL_ADAPTERS:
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
    # tools and access: opted into, each one checked; nothing here can widen what the host offers
    tools = spec.get("tools", [])
    good: list[str] = []
    if not isinstance(tools, list):
        e(f"{ap}.tools", "bad_tools", "tools is a list")
    else:
        if len(set(map(str, tools))) != len(tools):
            e(f"{ap}.tools", "bad_tools", "tools lists each tool once")
        for i, t in enumerate(tools):
            if t in TOOLS:
                good.append(t)
                continue
            what = NOT_OFFERED.get(t) if isinstance(t, str) else None
            e(f"{ap}.tools.{i}", "tool_unavailable",
              f"{t!r} is not offered to an Agent placed in a workflow"
              + (f" ({what} needs an approval the workflow leaf cannot ask for)" if what else "")
              + f": it may use only the host's read-only source tools ({', '.join(TOOLS)})", f"remove {t!r}")
    acc = spec.get("access", {})
    cols: list[Any] = []
    if not isinstance(acc, dict):
        e(f"{ap}.access", "bad_access", "access is {sources: [collection…]}")
    else:
        for k in acc:
            if k not in ACCESS_KEYS:
                e(f"{ap}.access.{k}", "unknown_field", f"unknown access {k!r} (an Agent may be given only sources)",
                  f"remove {k!r}")
        cols = acc.get("sources", [])
        if not isinstance(cols, list) or len(set(map(str, cols))) != len(cols):
            e(f"{ap}.access.sources", "bad_access", "access.sources lists distinct source collection names")
            cols = []
        for i, c in enumerate(cols):
            if not isinstance(c, str) or not COLLECTION_RE.fullmatch(c):
                e(f"{ap}.access.sources.{i}", "bad_access", "a source collection name is letters, digits, . _ or -")
    if good and not cols:
        e(f"{ap}.access.sources", "missing_access", f"{', '.join(good)} needs at least one source collection to read",
          "name the collections under access.sources, or remove the tools")
    if cols and isinstance(tools, list) and not good:
        e(f"{ap}.access.sources", "unused_access", "source collections are read only through a source tool",
          "add sources.search or sources.read, or remove access.sources")
    # the AGENTS.md files it is given
    am = spec.get("agentsMd")
    if "agentsMd" in spec:
        if not isinstance(am, dict):
            e(f"{ap}.agentsMd", "bad_agents_md", "agentsMd is {inherit?, files, isolate?}")
        else:
            for k in am:
                if k not in AGENTS_MD_KEYS:
                    e(f"{ap}.agentsMd.{k}", "unknown_field", f"unknown field {k!r} (the format is closed)", f"remove {k!r}")
            for k in ("inherit", "isolate"):
                if k in am and not isinstance(am[k], bool):
                    e(f"{ap}.agentsMd.{k}", "bad_agents_md", f"{k} is true or false")
            out += file_problems(am.get("files", []), f"{ap}.agentsMd.files")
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
            if not isinstance(ps["type"], str) or ps["type"] not in base.types:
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
                    if not isinstance(x, str) or x not in outs:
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


def handler(agent_id: str, spec: dict[str, Any], pkg_ref: str, shared: list[Any] = ()) -> NativeHandler:
    title = spec["title"].strip()
    role_text = (spec.get("role") or "").strip()
    instr = (f"You are {role_text}.\n\n" if role_text else "") + spec["instructions"]
    files = tuple(agents_md_of(spec, list(shared)))
    given = {"agentsMdSha256": sha(files)} if isinstance(spec.get("agentsMd"), dict) else {}
    return NativeHandler(
        handler_of(agent_id), "agent", title, role_text or "An Agent placed in this workflow",
        inputs={p: Port(v["type"], bool(v.get("required", True))) for p, v in (spec.get("inputs") or {}).items()},
        outputs={p: Port(v["type"]) for p, v in spec["outputs"].items()},
        outcomes={k: tuple(v) for k, v in spec["outcomes"].items()}, run=_run, check=_check,
        config={"inline": {"agent": agent_id, "specSha256": sha(spec), **given, **access_of(spec)}},
        role=NativeRole(role_of(agent_id), title, instr, pkg_ref, model_ref(agent_id), agents_md=files,
                        isolate=isolates(spec)))


# --------------------------------------------------------------------------- the composition
def compose(base: NativeRegistry, agents: dict[str, Any], releases: dict[str, Any],
            shared: list[Any] = ()) -> NativeRegistry:
    """`base` with the valid Agents of `agents` added (an invalid one is left out: validation names its problems).
    Deterministic: the same base, Agents, shared AGENTS.md files and packages give the same release (cached) and the
    same digest."""
    shared = list(shared) if not file_problems(list(shared), "agentsMd") else []
    if not agents:
        return base
    # An Agent may bind a Skill from another release. Its availability and package root are not
    # captured by the base manifest. Keep cached handlers local to the host and those packages.
    refs = sorted({ref for spec in agents.values() if isinstance(spec, dict)
                   and isinstance(ref := spec.get("skill", DEFAULT_SKILL), str)})
    packages = {ref: skill_package(ref, base, releases) for ref in refs}
    key = (base, base.digest, sha(agents), sha(shared), tuple(map(id, packages.values())))
    hit = _cache.get(key)
    if hit is not None:
        return hit
    bad = {x.get("agent") for x in problems(agents, base, releases, shared)}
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
        if not ID_RE.fullmatch(aid) or aid in bad or handler_of(aid) in reg.handlers:
            continue
        ref = spec.get("skill") or DEFAULT_SKILL
        pkg = packages[ref]
        assert pkg is not None
        reg.packages.packages[ref] = pkg
        m = spec["model"]
        reg.model.setdefault("profiles", {})[model_ref(aid)] = {
            "adapter": m["adapter"], "settings": profile_settings(m["adapter"], m.get("settings"))[0],
            **({"from": m["from"]} if m.get("from") else {})}
        try:
            reg.add(handler(aid, spec, ref, shared))
        except (AssertionError, KeyError, PackageError):
            continue
        added.append(aid)
    reg.metadata = {**base.metadata, "derivedFrom": base.release, "baseDigest": base.digest,
                    "inlineAgents": added, "agentsSha256": sha(agents), **({"agentsMdSha256": sha(shared)} if shared else {})}
    if len(_cache) > 256:
        _cache.clear()
    _cache[key] = reg
    return reg


def release_for(releases: dict[str, Any], d: Any) -> Any:
    """The release a definition runs on (None: not on this host): its registry release, composed with the Agents it
    places when it is a native one."""
    reg = releases.get(d.get("registry") or "") if isinstance(d, dict) else None
    if reg is not None and getattr(reg, "native", False) and agents_of(d):
        return compose(reg, agents_of(d), releases, shared_of(d))
    return reg


def access_of(spec: Any) -> dict[str, list[str]]:
    """What an Agent opted into ({} when nothing: a tool-less Agent's handler config stays as it was)."""
    tools = [t for t in (spec.get("tools") or []) if t in TOOLS] if isinstance(spec, dict) else []
    acc = spec.get("access") if isinstance(spec, dict) else None
    cols = [c for c in ((acc or {}).get("sources") or []) if isinstance(c, str)] if isinstance(acc, dict) else []
    return {"tools": tools, "sources": cols} if tools else {}


def tool_catalogue() -> list[dict[str, Any]]:
    """The tools an Agent may opt into, as the gateway describes them to the model, and the ones never offered."""
    from ..isolation import TOOLS as ALL

    return [{"name": t, "doc": ALL[t].doc, "params": ALL[t].params, "readOnly": True} for t in TOOLS]


def is_placed(n: Any) -> bool:
    return isinstance(n, dict) and str(n.get("handler") or "").startswith(HANDLER_PREFIX)


def describe(agents: dict[str, Any], reg: NativeRegistry) -> list[dict[str, Any]]:
    """The composed Agent handlers as the registry describes them (what the canvas adds to its palette)."""
    names = {handler_of(a) for a in agents}
    return [h for h in reg.describe()["handlers"] if h["name"] in names]
