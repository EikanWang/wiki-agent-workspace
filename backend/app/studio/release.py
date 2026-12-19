"""Realising stored component revisions as a WAW native registry release.

WAW releases are written in Python (`native/composition.py`, `profile.py`); the library derives new ones from them
(`library.SkillLibrary.derive` / `derive_type`). A Studio project defines its components as data, so this module
builds the same `NativeRegistry` from data instead: the installed typed capability descriptors (`capability`), the
project's type, Agent, Skill and Model revisions and the Skill packages materialised from the store's blobs.

One release realises the whole closure of a workflow revision (its children run on the same release, as the native
grammar requires). Its name is content-addressed (`studio-<sha12>@1`): the same closure is the same release, so a
restart rebuilds exactly the registry a run pinned, and any change to the closure is a new release.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..errors import ApiError
from ..skill_packages import identity as tree_identity
from ..workflows.native import grammar
from ..workflows.native.registry import NativeHandler, NativeRegistry, NativeResult, NativeRole, Port
from ..workflows.native.types import BUILTIN, BASES, check as check_value, resolve as resolve_type
from ..workflows.registry import EventSpec
from . import agentsmd, impls, modelspec

FAMILY = "studio"
ADAPTER = "studio-local"  # the model adapter of every Studio profile: the store's local deterministic providers
TYPE_NAME = re.compile(r"[A-Z][A-Za-z0-9]{0,63}")
KINDS = ("scalar", "enum", "record", "collection", "list", "map", "document", "artifact")


SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")  # an opaque credential reference the host resolves at use


def canonical(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest_of(v: Any) -> str:
    return hashlib.sha256(canonical(v).encode()).hexdigest()


class RealiseError(Exception):
    """The closure cannot be realised; `problems` are diagnostics ({path, code, message})."""

    def __init__(self, problems: list[dict[str, Any]]):
        super().__init__("; ".join(f"{p['path']}: {p['message']}" for p in problems[:3]))
        self.problems = problems


# --------------------------------------------------------------------------- the type format
def type_refs(t: Any, out: set[str] | None = None) -> set[str]:
    """The named types a type definition refers to."""
    out = set() if out is None else out
    if isinstance(t, dict):
        if isinstance(t.get("ref"), str):
            out.add(t["ref"])
        for k in ("item", "value", "type"):
            if k in t:
                type_refs(t[k], out)
        for f in t.get("fields") or []:
            if isinstance(f, dict):
                type_refs(f.get("type"), out)
    return out


def type_problems(t: Any, known: dict[str, Any], path: str = "type") -> list[dict[str, Any]]:
    """The problems of a type definition in the native compiled format (`workflows/native/types.py`)."""
    out: list[dict[str, Any]] = []

    def e(p: str, code: str, msg: str) -> None:
        out.append({"path": p, "code": code, "message": msg, "severity": "error"})

    def walk(x: Any, p: str) -> None:
        if not isinstance(x, dict):
            e(p, "invalid_type", "a type is an object")
            return
        if "ref" in x:
            if set(x) - {"ref", "visibility"} or not isinstance(x["ref"], str):
                e(p, "invalid_type", "a reference is {ref: <type name>}")
            elif x["ref"] not in known:
                e(p, "unknown_type", f"{x['ref']} is not a type of this project or the catalog")
            return
        k = x.get("kind")
        if k not in KINDS:
            e(f"{p}.kind", "invalid_type", f"kind is one of {', '.join(KINDS)}")
            return
        if x.get("visibility", "public") not in ("public", "reviewer"):
            e(f"{p}.visibility", "invalid_type", "visibility is public or reviewer")
        if not isinstance(x.get("nullable", False), bool):
            e(f"{p}.nullable", "invalid_type", "nullable is true (an explicit null is a value) or false")
        if k == "scalar":
            if x.get("base") not in BASES:
                e(f"{p}.base", "invalid_type", f"base is one of {', '.join(BASES)}")
        elif k == "enum":
            vals = x.get("values")
            if not isinstance(vals, list) or not vals or len(set(map(str, vals))) != len(vals) \
                    or not all(isinstance(v, str) and v for v in vals):
                e(f"{p}.values", "invalid_type", "values is a non-empty list of distinct labels")
        elif k == "record":
            fields = x.get("fields")
            if not isinstance(fields, list):
                e(f"{p}.fields", "invalid_type", "fields is a list of {id, type, required, nullable, visibility}")
                return
            seen: set[str] = set()
            for i, f in enumerate(fields):
                fp = f"{p}.fields[{i}]"
                if not isinstance(f, dict) or not isinstance(f.get("id"), str) or not grammar.ID_RE.fullmatch(f["id"]):
                    e(fp, "invalid_field", "a field has an id of letters, digits and _")
                    continue
                if f["id"] in seen:
                    e(fp, "duplicate_field", f"{f['id']} appears twice")
                seen.add(f["id"])
                for flag in ("required", "nullable"):
                    if not isinstance(f.get(flag), bool):
                        e(f"{fp}.{flag}", "invalid_field", f"{flag} is true or false")
                if f.get("visibility", "public") not in ("public", "reviewer"):
                    e(f"{fp}.visibility", "invalid_field", "visibility is public or reviewer")
                walk(f.get("type"), f"{fp}.type")
        elif k in ("collection", "list"):
            walk(x.get("item"), f"{p}.item")
            if k == "collection" and not isinstance(x.get("key"), str):
                e(f"{p}.key", "invalid_type", "a collection names its key field")
        elif k == "map":
            walk(x.get("value"), f"{p}.value")
        elif k == "document" and not isinstance(x.get("mediaType"), str):
            e(f"{p}.mediaType", "invalid_type", "a document names its media type")

    walk(t, path)
    return out


# --------------------------------------------------------------------------- the closure of a revision
class Closure:
    """Everything one workflow (or Agent) revision reaches: revisions by kind, the type revisions pinned by name and
    the capability descriptors its nodes name. Built from the immutable revisions and their `dependency` pins."""

    def __init__(self) -> None:
        self.workflows: dict[str, dict[str, Any]] = {}  # rev_id → {"body", "def_id", "number"}
        self.agents: dict[str, dict[str, Any]] = {}
        self.skills: dict[str, dict[str, Any]] = {}
        self.models: dict[str, dict[str, Any]] = {}
        self.types: dict[str, tuple[str, Any]] = {}  # type name → (rev_id, type)
        self.caps: dict[str, dict[str, Any]] = {}  # capability ref → descriptor
        self.tools: dict[str, dict[str, Any]] = {}  # tool rev_id → {"body", "name"}
        self.policies: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, dict[str, Any]] = {}  # Source rev_id → {"body", "name", "number"} (pinned ones)
        self.agentsmd: dict[str, dict[str, Any]] = {}  # AGENTS.md rev_id → {"body", "name", "number"}
        self.core_types: dict[str, Any] = {}
        self.problems: list[dict[str, Any]] = []

    def identity(self) -> dict[str, Any]:
        extra = {k: {r: digest_of(v["body"]) for r, v in getattr(self, k).items()}
                 for k in ("tools", "policies", "sources", "agentsmd") if getattr(self, k)}
        order = {r: v["agentsMd"] for r, v in self.agents.items() if v.get("agentsMd")}
        if order:  # (absent when no Agent is given AGENTS.md files: the release names of before stay the same)
            extra["agentsMdOrder"] = order
        return {**extra, "workflows": {k: digest_of(v["body"]) for k, v in self.workflows.items()},
                "agents": {k: digest_of(v["body"]) for k, v in self.agents.items()},
                "skills": {k: tree_identity(v["body"])["digest"] for k, v in self.skills.items()},
                "models": {k: digest_of(v["body"]) for k, v in self.models.items()},
                "types": {n: [r, digest_of(t)] for n, (r, t) in self.types.items()},
                "caps": {k: digest_of(v) for k, v in self.caps.items()},
                "coreTypes": digest_of(self.core_types)}

    @property
    def release(self) -> str:
        return f"{FAMILY}-{digest_of(self.identity())[:12]}@1"


def _rev(db: Any, rev_id: str) -> Any:
    return db.execute("SELECT r.*, d.kind, d.name FROM revision r JOIN definition d USING(def_id) WHERE rev_id=?",
                      (rev_id,)).fetchone()


def _pins(db: Any, rev_id: str) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in db.execute("SELECT site, dep_rev FROM dependency WHERE rev_id=? ORDER BY site", (rev_id,))]


DOCUMENT_FORMATS = {"HTML": "text/html", "XML": "application/xml", "JSON": "application/json"}
DOCUMENT_ENDS = {f"core.document-{name.lower()}-end@1": (name, media)
                 for name, media in {**DOCUMENT_FORMATS, "Markdown": "text/markdown"}.items()}
# the Ends of a workflow that answers in one text (a Task Force worker, a discussion's workflow): the Text End, the
# Text Loop End (its status follows the Loop's exit reason) and the document Ends
TEXT_ENDS = {"core.text-end@1", "core.text-loop-end@1", *DOCUMENT_ENDS}


def core_types(db: Any, used: set[str] | None = None, upto: int | None = None) -> dict[str, Any]:
    """The catalog types (with the document presets `used` reaches); `upto`: those installed by that seq."""
    types = {r[0]: json.loads(r[1])["type"] for r in db.execute(
        "SELECT ref, descriptor FROM capability WHERE kind='type'" + ("" if upto is None else " AND installed_seq<=?")
        + " ORDER BY ref", () if upto is None else (upto,))}
    # Offer document presets even in already initialized stores. Never reuse a name that an older
    # project owns: core names are store-wide and take precedence when pinning project types.
    if used is not None and used.isdisjoint(DOCUMENT_FORMATS):
        return types
    owned = {r[0] for r in db.execute("SELECT DISTINCT name FROM definition WHERE kind='type'")}
    for name, media in DOCUMENT_FORMATS.items():
        if name not in owned and (used is None or name in used):
            types.setdefault(name, {"kind": "document", "mediaType": media})
    return types


def descriptors(db: Any) -> dict[str, dict[str, Any]]:
    caps = {r[0]: json.loads(r[1]) for r in
            db.execute("SELECT ref, descriptor FROM capability WHERE kind!='type' ORDER BY ref")}
    types = core_types(db)
    for ref, (name, media) in DOCUMENT_ENDS.items():
        if types.get(name) == {"kind": "document", "mediaType": media}:
            caps[ref] = {"ref": ref, "kind": "end", "impl": "core.documentEnd", "effect": "none",
                         "label": f"{name} End", "description": f"Returns Text as a {name} document.",
                         "inputs": {"text": "Text"}, "outputs": {"text": name}, "mediaType": media,
                         "outcomes": {"end": ["text"]}, "statuses": ["completed"]}
    return caps


def handler_refs(body: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(node path, node) of every node of a workflow body, the Loop body included."""
    out: list[tuple[str, dict[str, Any]]] = []

    def walk(nodes: Any, prefix: str) -> None:
        for nid, n in (nodes or {}).items() if isinstance(nodes, dict) else ():
            if not isinstance(n, dict):
                continue
            out.append((f"{prefix}{nid}", n))
            if n.get("kind") == "loop":
                walk(n.get("nodes"), f"{prefix}{nid}/")
    walk(body.get("nodes"), "")
    return out


def data_types(body: dict[str, Any]) -> set[str]:
    out: set[str] = set()

    def walk(data: Any, nodes: Any) -> None:
        for rec in (data or {}).values() if isinstance(data, dict) else ():
            if isinstance(rec, dict) and isinstance(rec.get("type"), str):
                out.add(rec["type"])
        for n in (nodes or {}).values() if isinstance(nodes, dict) else ():
            if isinstance(n, dict) and n.get("kind") == "loop":
                walk(n.get("data"), n.get("nodes"))
    walk(body.get("data"), body.get("nodes"))
    return out


def interface_types(iface: dict[str, Any]) -> set[str]:
    names = set()
    for direction in ("inputs", "outputs"):
        spec = iface.get(direction)
        for t in spec.values() if isinstance(spec, dict) else ():
            name = t.get("type") if isinstance(t, dict) else t
            if isinstance(name, str):
                names.add(name)
    return names


def collect(db: Any, kind: str, body: dict[str, Any], pins: list[tuple[str, str]], key: str = "draft",
            known: tuple[str, ...] = ()) -> Closure:
    """The closure of one component body (a draft or a revision) with the pins it holds. `known`: the releases this
    revision was realised as before; a pack installed since then adds catalog types (and so would rename the
    release), so the catalog as one of them saw it is taken when it reproduces that release."""
    cl = Closure()
    used: set[str] = set()
    caps = descriptors(db)
    seen: set[str] = set()

    def type_pin(name: str, rid: str, site: str) -> None:
        row = _rev(db, rid)
        if row is None or row["kind"] != "type":
            cl.problems.append({"path": site, "code": "unknown_pin", "message": f"{rid} is not a type revision"})
            return
        t = json.loads(row["body"])["type"]
        used.update(type_refs(t))
        have = cl.types.get(name)
        if have is not None and have[0] != rid:
            cl.problems.append({"path": site, "code": "type_pin_conflict",
                                "message": f"{name} is pinned at two revisions in one closure ({have[0]}, {rid})",
                                "repair": "re-save the older component so both pin the same type revision"})
            return
        if have is None:
            cl.types[name] = (rid, t)
            for site2, dep in _pins(db, rid):
                if site2.startswith("type:"):
                    type_pin(site2[5:], dep, f"{site}→{site2}")

    def source_pin(rid: str) -> None:
        row = _rev(db, rid)
        if row is not None and row["kind"] == "source":
            cl.sources[rid] = {"body": json.loads(row["body"]), "name": row["name"], "number": row["number"]}

    def visit(k: str, rid: str, b: dict[str, Any], ps: list[tuple[str, str]], number: int | None = None,
              def_id: str | None = None, name: str | None = None) -> None:
        if rid in seen:
            return
        seen.add(rid)
        if k == "workflow":
            used.update(data_types(b))
            cl.workflows[rid] = {"body": b, "def_id": def_id, "number": number}
            for path, n in handler_refs(b):
                h = n.get("handler")
                if n.get("kind") in ("task", "end", "wait") and isinstance(h, str):
                    if h in caps and caps[h]["kind"] in ("task", "end", "wait"):
                        cl.caps[h] = caps[h]
                        if h in DOCUMENT_ENDS:
                            used.add(DOCUMENT_ENDS[h][0])
        elif k == "agent":
            used.update(interface_types(b.get("interface") or {}))
            cl.agents[rid] = {"body": b, "def_id": def_id, "number": number, "name": name}
            if agentsmd.order(ps):
                cl.agents[rid]["agentsMd"] = agentsmd.order(ps)
        for site, dep in ps:
            if site.startswith("type:"):
                type_pin(site[5:], dep, site)
                continue
            row = _rev(db, dep)
            if row is None:
                cl.problems.append({"path": site, "code": "unknown_pin", "message": f"{dep} is not a revision"})
                continue
            db_body = json.loads(row["body"])
            if row["kind"] == "skill":
                cl.skills[dep] = {"body": db_body}
            elif row["kind"] == "model":
                cl.models[dep] = {"body": db_body}
                prov = db_body.get("provider")
                if prov in caps:
                    cl.caps[prov] = caps[prov]
            elif row["kind"] == "tool":
                cl.tools[dep] = {"body": db_body, "name": row["name"]}
                cap = db_body.get("capability")
                if cap in caps and caps[cap]["kind"] == "tool":
                    cl.caps[cap] = caps[cap]
                for _, src in _pins(db, dep):  # the Sources the Tool revision pins
                    source_pin(src)
            elif row["kind"] == "source":
                source_pin(dep)
            elif row["kind"] == "policy":
                cl.policies[dep] = {"body": db_body}
            elif row["kind"] == "agentsmd":
                cl.agentsmd[dep] = {"body": db_body, "name": row["name"], "number": row["number"]}
            elif row["kind"] in ("workflow", "agent"):
                visit(row["kind"], dep, db_body, _pins(db, dep), row["number"], row["def_id"], row["name"])

    visit(kind, key, body, pins)
    # The core type digest identifies a release. Unrelated workflows must keep their pre-preset
    # release IDs so that historical runs still reopen. The palette offers every available type.
    cl.core_types = core_types(db, None if key == "palette" else used)
    if known and cl.release not in known:
        current = cl.core_types
        for (seq,) in db.execute("SELECT DISTINCT installed_seq FROM capability WHERE kind='type' "
                                 "ORDER BY installed_seq DESC").fetchall():
            cl.core_types = core_types(db, used, seq)
            if cl.release in known:
                break
        else:
            cl.core_types = current
    return cl


# --------------------------------------------------------------------------- realisation
def realised_id(rev_id: str, release: str) -> str:
    return "s-" + hashlib.sha256(f"{rev_id}|{release}".encode()).hexdigest()[:16]


def agent_handler_name(rev_id: str) -> str:
    return f"agent.{rev_id}"


def skill_ref(rev_id: str) -> str:
    return f"skill.{rev_id}"


def model_ref(rev_id: str) -> str:
    return f"model.{rev_id}"


def materialise(packages: Path, rev_id: str, tree: dict[str, Any], read: Any) -> Path:
    """The read-only package directory of one Skill revision (`<store>.packages/<rev>/<root>/`), written once and
    verified against the revision's package identity (waw-package@1) by the host loader on every load."""
    root = packages / rev_id / tree["root"]
    if not root.is_dir():
        tmp = packages / f".{rev_id}.tmp" / tree["root"]
        if tmp.parent.exists():
            import shutil
            shutil.rmtree(tmp.parent)
        for path, e in tree["entries"].items():
            f = tmp / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(read(e["sha256"]))
            f.chmod(0o755 if e.get("executable") else 0o644)
        (packages / rev_id).mkdir(parents=True, exist_ok=True)
        tmp.rename(root)
        tmp.parent.rmdir()
    return root


def _ports(spec: dict[str, Any]) -> dict[str, Port]:
    return {p: Port(t) if isinstance(t, str) else Port(t["type"], bool(t.get("required", True)), t.get("grant"))
            for p, t in (spec or {}).items()}


def capability_handler(desc: dict[str, Any]) -> NativeHandler:
    impls.load()
    factory = impls.IMPLS[desc["impl"]]
    kind = desc["kind"]
    h = NativeHandler(desc["ref"], kind, desc.get("label") or desc["ref"], desc.get("description") or "",
                      inputs=_ports(desc.get("inputs")), outputs=_ports(desc.get("outputs")),
                      outcomes={k: tuple(v) for k, v in (desc.get("outcomes") or {}).items()},
                      run=lambda *a: None, identity=f"capability:{desc['ref']}",
                      statuses=tuple(desc.get("statuses") or ()), trusted=bool(desc.get("trusted")))
    made = factory(desc)
    if kind == "wait":
        h.resolve = made
        h.config = {"event": desc["event"], "correlateBy": dict(desc.get("correlateBy") or {}),
                    "timeoutSeconds": int(desc.get("timeoutSeconds") or 86400),
                    "reply": desc["reply"], "grant": desc["grant"],
                    **{k: desc[k] for k in ("purpose", "deadlineBy", "questionFrom") if desc.get(k)}}
    else:
        h.run = made
    return h


def site_ports(cl: Closure) -> dict[str, dict[str, tuple[str, str, dict[str, str]]]]:
    """The site-typed capability nodes of every workflow of a closure: {rev_id: {node path: (realised handler name,
    descriptor ref, {port: type})}}. A descriptor with `"ports": "site"` (a projection End) has no fixed ports: each
    node gets the ports it binds, typed by the data it reads (any type of the release, its unit included), and an
    output port of the same name and type per input. The realised name carries the digest of that typing, so two sites
    with the same ports share one handler. A descriptor with `"siteOutputs": true` (a typed projection) types its
    outputs by the data the node writes instead: {port: type} then holds the inputs and `out:<port>` the outputs."""
    out: dict[str, dict[str, tuple[str, str, dict[str, str]]]] = {}
    for rid, w in cl.workflows.items():
        sites: dict[str, tuple[str, str, dict[str, str]]] = {}

        def typed(binds: Any, data: dict[str, Any]) -> dict[str, Any]:
            return {p: rec.get("type") if isinstance(rec := data.get(did) if isinstance(did, str) else None, dict)
                    else None for p, did in binds.items()}

        def walk(nodes: Any, data: dict[str, Any], prefix: str) -> None:
            for nid, n in (nodes or {}).items() if isinstance(nodes, dict) else ():
                if not isinstance(n, dict):
                    continue
                h, ins = n.get("handler"), n.get("in")
                desc = cl.caps.get(h) if isinstance(h, str) else None
                if desc is not None and desc.get("ports") == "site" and isinstance(ins, dict) and ins:
                    ports = typed(ins, data)
                    if desc.get("siteOutputs"):
                        outs = n.get("out") if isinstance(n.get("out"), dict) else {}
                        ports |= {f"out:{p}": t for p, t in typed(outs, data).items()} if outs else {"out:": None}
                    if all(isinstance(t, str) for t in ports.values()):
                        sites[f"{prefix}{nid}"] = (f"{h}#{digest_of(ports)[:12]}", h, ports)
                if n.get("kind") == "loop":
                    inner = n.get("data") if isinstance(n.get("data"), dict) else {}
                    walk(n.get("nodes"), {**data, **inner}, f"{prefix}{nid}/")
        top = w["body"].get("data")
        walk(w["body"].get("nodes"), dict(top) if isinstance(top, dict) else {}, "")
        if sites:
            out[rid] = sites
    return out


def site_handler(desc: dict[str, Any], name: str, ports: dict[str, str]) -> NativeHandler:
    """The handler of one site typing of a site-typed descriptor: each output is the input of the same name, or (a
    typed projection, `siteOutputs`) the outputs the site's `out:<port>` entries type."""
    ins = {p: t for p, t in ports.items() if not p.startswith("out:")}
    outs = {p[4:]: t for p, t in ports.items() if p.startswith("out:")} if desc.get("siteOutputs") else dict(ins)
    return capability_handler(dict(desc, ref=name, inputs=ins, outputs=outs,
                                   outcomes={k: list(outs) for k in desc.get("outcomes") or {}}))


def site_name(name: str) -> str:
    """The descriptor ref of a realised handler name (a site-typed handler drops its typing digest)."""
    return re.sub(r"#[0-9a-f]{12}\b", "", name)


def _agent_check(types: dict[str, Any], outputs: dict[str, Port], outcomes: dict[str, tuple[str, ...]]):
    def check(ctx: Any, values: dict[str, Any], data: Any) -> list[str]:
        if not isinstance(data, dict):
            return ["the data is one object of the outcome's output ports"]
        want = set(outcomes.get(ctx.reply_outcome or "", ()))
        if ctx.reply_outcome is not None and set(data) != want:
            return [f"the outcome {ctx.reply_outcome} writes exactly {', '.join(sorted(want)) or 'nothing'}"]
        bad: list[str] = []
        for port, v in data.items():
            if port not in outputs:
                bad.append(f"{port} is not an output port")
                continue
            bad += [f"{d['path']}: {d['message']}" for d in check_value(v, {"ref": outputs[port].type}, types, port)]
        return bad
    return check


def agent_handler(rev_id: str, name: str, body: dict[str, Any], types: dict[str, Any],
                  agents_md: tuple[tuple[str, str], ...] = ()) -> NativeHandler:
    """`agents_md`: the AGENTS.md files the Agent is given, in order ((label, text) each)."""
    iface = body.get("interface") or {}
    outputs = _ports(iface.get("outputs"))
    outcomes = {k: tuple(v) for k, v in (iface.get("outcomes") or {}).items()}

    def run(ctx: Any, values: dict[str, Any], reply: dict[str, Any]) -> NativeResult:
        return NativeResult(ctx.reply_outcome or next(iter(outcomes)), dict(reply))

    h = NativeHandler(agent_handler_name(rev_id), "agent", name, body.get("description") or "",
                      inputs=_ports(iface.get("inputs")), outputs=outputs, outcomes=outcomes, run=run,
                      role=NativeRole(agent_handler_name(rev_id), name, body.get("instructions") or "",
                                      skill_ref(body["skill"]), model_ref(body["model"]), agents_md=agents_md,
                                      isolate=agentsmd.isolates(body), writes=body.get("workspace") == "write"))
    h.check = _agent_check(types, outputs, outcomes)
    # the wrapper reads the accepted outcome from the context (`NativeContext.reply_outcome`)
    return h


def agent_grants(cl: Closure, body: dict[str, Any]) -> dict[str, Any]:
    """What an Agent may do at dispatch: its pinned Tool revisions (each with the installed capability descriptor and
    the granted scope) and its policy's grants. Nothing else is reachable from a provider call."""
    tools = []
    own = [r for r in body.get("sources") or [] if isinstance(r, str)]
    for rid in body.get("tools") or []:
        t = cl.tools.get(rid)
        if t is None:
            continue
        desc = cl.caps.get(t["body"].get("capability") or "")
        if desc is not None:
            entry = {"tool": rid, "name": t["name"], "scope": t["body"].get("scope", "read"),
                     "permit": copy.deepcopy(t["body"].get("permit") or {}), "descriptor": copy.deepcopy(desc)}
            # a source operation also sees the Source revisions its Tool and its Agent pin (`sources.visible`)
            pinned = [r for r in dict.fromkeys([*(t["body"].get("sources") or []), *own]) if r in cl.sources]
            if desc.get("sources") and pinned:
                entry["sources"] = [{"source": r, "name": cl.sources[r]["name"], "number": cl.sources[r]["number"],
                                     "body": copy.deepcopy(cl.sources[r]["body"])} for r in pinned]
            tools.append(entry)
    pol = cl.policies.get(body.get("policy") or "")
    secrets = sorted({x for x in body.get("secrets") or [] if isinstance(x, str) and SECRET_NAME.fullmatch(x)})
    # a Policy with no `allow` inherits the host ceiling (None); an explicit list (also empty) restricts
    allow = None if pol is None or pol["body"].get("allow") is None else list(pol["body"]["allow"])
    required = list(body.get("requiredTools") or [])
    # a Policy with `rules` restricts each tool call (`access.call_denial`); a required rule's Tool is required
    rules = pol["body"].get("rules") if pol is not None else None
    extra: dict[str, Any] = {}
    if isinstance(rules, list):
        extra = {"rules": copy.deepcopy(rules), "role": body.get("role")}
        pinned = {t["tool"] for t in tools}
        required += [r["tool"] for r in rules if isinstance(r, dict) and r.get("required") and r.get("tool") in pinned
                     and r.get("role") in (None, body.get("role")) and r["tool"] not in required]
    return {"tools": tools, "allow": allow, "required": required, **extra,
            **({"secrets": secrets} if secrets else {})}


def site_limits(cl: Closure, release: str) -> dict[str, dict[str, dict[str, Any]]]:
    """The call-site tool limits of every workflow of a closure, by realised id and node path: a node's `limits`
    {tools?: [tool actions], maxToolCalls?: n} (an Agent leaf, or a call whose descendants inherit it). The host
    intersects every limit on the call path at dispatch (`host.Toolbox`): a limit narrows, never widens."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for rid, w in cl.workflows.items():
        sites = {path: copy.deepcopy(n["limits"]) for path, n in handler_refs(w["body"])
                 if n.get("kind") in ("agent", "workflowAgent") and isinstance(n.get("limits"), dict)}
        if sites:
            out[realised_id(rid, release)] = sites
    return out


def realised_definition(cl: Closure, rev_id: str, release: str) -> dict[str, Any]:
    """A workflow revision as the engine stores and runs it: its own content-addressed id at revision 1, the release,
    and every call rewritten to the realised id of the exact child revision it pinned."""
    w = cl.workflows[rev_id]
    by_ref = {(v["def_id"], v["number"]): k for k, v in cl.workflows.items()}
    d = copy.deepcopy(w["body"])
    sites = site_ports(cl).get(rev_id, {})
    for path, n in handler_refs(d):
        if path in sites:
            n["handler"] = sites[path][0]
        n.pop("limits", None)  # call-site limits are release metadata (`site_limits`), not graph keys
        h = n.get("handler")
        if n.get("kind") == "agent" and isinstance(h, str) and h.startswith("agent."):
            a = cl.agents.get(h[6:])
            n.pop("role", None)
            n.pop("skill", None)
            if a is not None:
                n["role"], n["skill"] = h, skill_ref(a["body"].get("skill") or "")
        if n.get("kind") == "workflowAgent" and isinstance(n.get("workflow"), dict):
            ref = n["workflow"]
            child = by_ref.get((ref.get("id"), ref.get("revision")))
            if child is not None:
                n["workflow"] = {"id": realised_id(child, release), "revision": 1}
    return {"schemaVersion": 4, "id": realised_id(rev_id, release), "revision": 1, "registry": release,
            **{k: v for k, v in d.items() if k not in ("schemaVersion", "id", "revision", "registry")}}


class LocalArtifacts:
    """The artifact resolver of a Studio release (`NativeRegistry.artifacts`): a reference is known when it names an
    immutable record of the store's `local_artifact` table (sealed by a capability of a run of this store) and the
    digest matches its bytes. The resolver is part of the release; the records are not (they are run data)."""

    def __init__(self, store: Path):
        self.store = Path(store)

    def manifest(self) -> dict[str, Any]:
        return {"resolver": "studio-local-artifact@1"}

    def known(self, ref: Any, version: Any) -> dict[str, Any] | None:
        from .store import connection

        if version != 1 or not isinstance(ref, str) or not self.store.exists():
            return None
        with connection(self.store) as db:
            row = db.execute("SELECT body FROM local_artifact WHERE artifact_id=? AND kind!='tool_call'",
                             (ref,)).fetchone()
        if row is None:
            return None
        raw = row[0].encode()
        return {"ref": ref, "version": 1, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}


def build(cl: Closure, packages: Path, read: Any, history: bool = False) -> NativeRegistry:
    """The registry release of a closure; `packages` is the store's package root, where each Skill revision is
    materialised once (revisions are immutable, so validation and every run load the same bytes). `history`: the
    release only reads the runs it already made, so a Skill whose bytes are gone is left out (no new run reaches it:
    `catalogview.check_launch`)."""
    release = cl.release
    types = {**copy.deepcopy(BUILTIN), **copy.deepcopy(cl.core_types),
             **{n: copy.deepcopy(t) for n, (_, t) in cl.types.items()}}
    profiles: dict[str, Any] = {}
    for rid, m in sorted(cl.models.items()):
        body = m["body"]
        profiles[model_ref(rid)] = {"adapter": ADAPTER, "provider": body.get("provider"),
                                    "settings": copy.deepcopy(body.get("settings") or {}),
                                    "spec": modelspec.spec(cl.caps.get(body.get("provider") or ""), body)}
    reg = NativeRegistry(release, types, mode="fixture", family=FAMILY,
                         model={"id": f"{ADAPTER}@1", "externalTools": [], "profiles": profiles})
    reg.artifacts = LocalArtifacts(packages.with_name(packages.name.removesuffix(".packages")))
    reg.metadata = {"closure": digest_of(cl.identity()),
                    "providers": {ref: copy.deepcopy(d) for ref, d in sorted(cl.caps.items()) if d["kind"] == "provider"},
                    "agents": {agent_handler_name(rid): agent_grants(cl, a["body"]) for rid, a in sorted(cl.agents.items())},
                    "limits": site_limits(cl, release)}
    gone: set[str] = set()
    for rid, s in sorted(cl.skills.items()):
        try:
            reg.packages.register(skill_ref(rid), materialise(packages, rid, s["body"], read))
        except ApiError:
            if not history:
                raise
            gone.add(rid)
            reg.metadata["unavailable"] = sorted(gone)
    for ref, desc in sorted(cl.caps.items()):
        if desc["kind"] == "wait":
            reg.events.setdefault(desc["event"], EventSpec(desc["event"], tuple(desc.get("eventCorrelation") or ()),
                                                           tuple(desc.get("dedupe") or ())))
    for ref, desc in sorted(cl.caps.items()):
        if desc["kind"] in ("task", "end", "wait"):
            reg.add(capability_handler(desc))
    typed = {name: (ref, ports) for sites in site_ports(cl).values() for name, ref, ports in sites.values()}
    for name, (ref, ports) in sorted(typed.items()):
        if all(t in types for t in ports.values()):
            reg.add(site_handler(cl.caps[ref], name, ports))
    for rid, a in sorted(cl.agents.items()):
        if a["body"].get("skill") in cl.skills and a["body"].get("skill") not in gone and a["body"].get("model") in cl.models:
            files = tuple((f"{m['name']} r{m['number']}", str(m["body"].get("text") or ""))
                          for r in a.get("agentsMd") or () if (m := cl.agentsmd.get(r)) is not None)
            reg.add(agent_handler(rid, a.get("name") or rid, a["body"], types, files))
    return reg


def known_types(db: Any, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {**BUILTIN, **core_types(db), **(extra or {})}


def type_known(name: str, types: dict[str, Any]) -> bool:
    try:
        resolve_type({"ref": name}, types)
        return True
    except KeyError:
        return False
