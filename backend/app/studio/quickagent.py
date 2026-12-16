"""＋ New Agent in a project's Designer: a project-native Agent component made, frozen and ready to place in one
request, and the inspector's Apply, which freezes the next revision of an Agent from the fields an author changed.

A new Agent pins the project's shared local Model (`Local test model`, the deterministic expression provider; made
once and reused by every later Agent) and a Skill of its own, generated from its typed ports: one output expression
per output port, over its required inputs (`parameters`). While an Agent still binds that generated Skill, Apply
regenerates it from the ports it is given, so an author edits ports, outcomes and instructions in the inspector and
never writes a Skill by hand; binding another Skill revision of the project keeps that one as it is.

Each request is one store transaction with its receipt (`service.receipt`): a failure leaves nothing behind, and a
retried request id is answered once. Apply names the revision it edits (`baseRevision`); an Agent frozen since by
someone else is a `stale_revision` conflict, never an overwrite.
"""

from __future__ import annotations

import json
import re
from typing import Any

import yaml

from . import release, service
from .service import bad, conflict, definition, loads, rejected

MODEL_NAME = "Local test model"
MODEL_BODY = {"provider": "provider.expr@1", "settings": {}}
DEFAULT_IFACE = {"inputs": {}, "outputs": {"result": "Text"}, "outcomes": {"done": ["result"]}}
DEFAULT_INSTRUCTIONS = "Describe what this Agent does with its inputs."
GENERATED = "generated"
FIELDS = ("instructions", "interface", "model", "skill", "role", "policy")


def skill_root(def_id: str) -> str:
    """The package name of the Skill generated for the Agent `def_id` (it identifies that Skill)."""
    return "agent-" + re.sub(r"[^a-z0-9]+", "-", def_id.lower()).strip("-")


def _free_name(db, project: str, kind: str, base: str) -> str:
    taken = {r[0] for r in db.execute("SELECT name FROM definition WHERE project_id=? AND kind=?", (project, kind))}
    if base not in taken:
        return base
    n = 2
    while f"{base} {n}" in taken:
        n += 1
    return f"{base} {n}"


def _publish(db, actor: str, d, content: dict[str, Any]) -> dict[str, Any]:
    diags = service.validate_component(db, d["project_id"], d["kind"], content, actor, d["def_id"])
    errs = service.errors_of(diags)
    if errs:
        raise rejected(f"the {d['kind']} {d['name']} has errors", "invalid",
                       [dict(e, path=f"{d['kind']}:{e.get('path', '')}" if d["kind"] != "agent" else e.get("path", ""))
                        for e in errs])
    return service.publish_revision(db, actor, d, content, {}, "")


def _new_definition(db, actor: str, project: str, kind: str, name: str):
    def_id = kind[:2] + "_" + service.new_id()[:14]
    db.execute("INSERT INTO definition(def_id,project_id,kind,name,created_by,created_seq) VALUES(?,?,?,?,?,?)",
               (def_id, project, kind, name, actor, service.tick(db)))
    return definition(db, def_id)


def _latest(db, def_id: str):
    return db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1", (def_id,)).fetchone()


def shared_model(db, actor: str, project: str) -> str:
    """The project's shared local Model: its latest revision when the project has one (archived or not, whatever an
    author changed in it since), else revision 1 of a new one."""
    row = db.execute("SELECT def_id FROM definition WHERE project_id=? AND kind='model' AND name=?",
                     (project, MODEL_NAME)).fetchone()
    if row is not None:
        rev = _latest(db, row[0])
        if rev is not None:
            return rev["rev_id"]
        d = definition(db, row[0])
    else:
        d = _new_definition(db, actor, project, "model", MODEL_NAME)
    return _publish(db, actor, d, dict(MODEL_BODY))["revision"]


def _types(db, project: str) -> dict[str, Any]:
    types = release.known_types(db)
    for row in db.execute("SELECT d.name, r.body FROM revision r JOIN definition d USING(def_id) WHERE d.project_id=? "
                          "AND d.kind='type' AND r.number=(SELECT max(number) FROM revision WHERE def_id=d.def_id)",
                          (project,)):
        types.setdefault(row[0], json.loads(row[1])["type"])
    return types


def _type_name(spec: Any) -> str | None:
    return spec if isinstance(spec, str) else spec.get("type") if isinstance(spec, dict) else None


def _resolve(t: Any, types: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    while isinstance(t, dict) and "ref" in t and depth < 16:
        t, depth = types.get(t["ref"]), depth + 1
    if isinstance(t, str):
        return _resolve({"ref": t}, types, depth + 1) if depth < 16 else {}
    return t if isinstance(t, dict) else {}


def _string(x: str) -> str:
    return json.dumps(x)


def _value(t: Any, types: dict[str, Any], text: str, depth: int = 0) -> Any:
    """A deterministic output expression of type `t` (a record is a mapping of its fields' expressions)."""
    t = _resolve(t, types)
    k, base = t.get("kind"), t.get("base")
    if depth > 8:
        return "null"
    if k == "scalar":
        return {"string": text, "integer": "0", "positiveInteger": "1", "finiteNumber": "0",
                "boolean": "true"}.get(base, text if base and "string" in str(base).lower() else "null")
    if k == "enum":
        vals = t.get("values") or []
        return _string(vals[0]) if vals else "null"
    if k == "record":
        fields = [f for f in t.get("fields") or [] if isinstance(f, dict) and f.get("required")]
        return {f["id"]: _value(f.get("type"), types, text, depth + 1) for f in fields} or "{}"
    if k in ("list", "collection"):
        return "[]"
    if k == "map":
        return "{}"
    return "null"


def skill_text(def_id: str, name: str, instructions: str, iface: dict[str, Any], types: dict[str, Any]) -> str:
    """The SKILL.md of the Skill generated for an Agent: each output a deterministic expression over the required
    text inputs ("<Agent> <port>: <input> | <input>"), the outcome `done` when the Agent declares it."""
    ins = iface.get("inputs") if isinstance(iface.get("inputs"), dict) else {}
    outs = iface.get("outputs") if isinstance(iface.get("outputs"), dict) else {}
    ocs = iface.get("outcomes") if isinstance(iface.get("outcomes"), dict) else {}
    required = [p for p, s in ins.items() if not (isinstance(s, dict) and s.get("required") is False)]
    texts = [p for p in required if _resolve(_type_name(ins[p]), types).get("kind") == "scalar"]
    outputs = {}
    for port, spec in outs.items():
        parts = [_string(f"{name} {port}: ")]
        for i, p in enumerate(texts):
            parts += ([_string(" | ")] if i else []) + [f"port({_string(p)})"]
        text = f"concat({', '.join(parts)})"
        outputs[str(port)] = _value(_type_name(spec), types, text)
    meta: dict[str, Any] = {"name": skill_root(def_id),
                            "description": f"Generated for the Agent {name}: deterministic local answers from its typed "
                                           "ports. Apply in the Agent's inspector regenerates it.",
                            "metadata": {"generated-for": def_id}, "parameters": required,
                            "outputs": outputs or {"result": _string(f"{name}")}}
    if ocs and "done" not in ocs:
        meta["outcome"] = next(iter(ocs))
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
    return f"---\n{front}---\n# {name}\n\n{instructions.strip() or DEFAULT_INSTRUCTIONS}\n"


def generated_skill(db, project: str, def_id: str):
    """The definition row of the Skill generated for the Agent `def_id`, or None."""
    root = skill_root(def_id)
    for row in db.execute("SELECT d.def_id FROM definition d WHERE d.project_id=? AND d.kind='skill'", (project,)):
        rev = _latest(db, row[0])
        if rev is not None and loads(rev["body"]).get("root") == root:
            return definition(db, row[0])
    return None


def _write_skill(db, actor: str, project: str, def_id: str, name: str, body: dict[str, Any]) -> str:
    """Freeze the generated Skill of the Agent `def_id` for `body` (identical content: the same revision)."""
    d = generated_skill(db, project, def_id)
    if d is None:
        d = _new_definition(db, actor, project, "skill", _free_name(db, project, "skill", f"{name} skill"))
    elif not d["name"].startswith(f"{name} skill"):  # the Agent was renamed: its Skill follows when the name is free
        want = _free_name(db, project, "skill", f"{name} skill")
        db.execute("UPDATE definition SET name=? WHERE def_id=?", (want, d["def_id"]))
        d = definition(db, d["def_id"])
    text = skill_text(def_id, name, str(body.get("instructions") or ""), body.get("interface") or {}, _types(db, project))
    tree = service._normalise(db, "skill", {"root": skill_root(def_id), "files": {"SKILL.md": {"text": text}}})
    return _publish(db, actor, d, tree)["revision"]


def is_generated(db, project: str, def_id: str, skill_rev: Any) -> bool:
    row = service._project_rev(db, project, skill_rev, "skill")
    return row is not None and loads(row["body"]).get("root") == skill_root(def_id)


def _view(db, d, rev: dict[str, Any], created: list[dict[str, Any]]) -> dict[str, Any]:
    body = loads(release._rev(db, rev["revision"])["body"])
    return {"definition": d["def_id"], "name": definition(db, d["def_id"])["name"], "revision": rev["revision"],
            "number": rev["number"], "created": rev.get("created", False), "handler": release.agent_handler_name(rev["revision"]),
            "body": body, "generatedSkill": is_generated(db, d["project_id"], d["def_id"], body.get("skill")),
            "made": created}


def create_agent(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """＋ New Agent: a new Agent definition frozen at revision 1 (name: `name`, else the next free `Agent`, `Agent 2`
    …), with one Text output `result` written by `done`, the shared local Model and a generated Skill of its own."""
    service.require_cap(db, actor, project, "edit")
    name = body.get("name")
    if name is not None and not (isinstance(name, str) and service.NAME.fullmatch(name.strip())):
        raise bad("name must be 1-80 letters, digits, spaces or ._-", location="name")

    def make():
        made: list[dict[str, Any]] = []
        had_model = db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='model' AND name=?",
                               (project, MODEL_NAME)).fetchone()
        model = shared_model(db, actor, project)
        if not had_model:
            made.append({"kind": "model", "name": MODEL_NAME, "revision": model})
        want = name.strip() if isinstance(name, str) else "Agent"
        if isinstance(name, str) and db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='agent' AND name=?",
                                                (project, want)).fetchone():
            raise conflict(f"an agent named {want} exists", "name_taken")
        d = _new_definition(db, actor, project, "agent", _free_name(db, project, "agent", want))
        content = {"interface": json.loads(json.dumps(DEFAULT_IFACE)), "instructions": DEFAULT_INSTRUCTIONS,
                   "model": model, "skill": None, "tools": [], "policy": None}
        content["skill"] = _write_skill(db, actor, project, d["def_id"], d["name"], content)
        made.append({"kind": "skill", "name": f"{d['name']} skill", "revision": content["skill"]})
        rev = _publish(db, actor, d, content)
        return _view(db, d, rev, made)
    return service.receipt(db, actor, "agent.new:" + str(project), body.get("requestId"), service.strip_key(body), make)


def apply_agent(db, actor: str, def_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The inspector's Apply: the Agent's latest revision with the given fields (name, instructions, interface,
    model, skill — a revision, or `generated` — role, policy) frozen as its next revision. Fields not given keep their
    value (tools, sources, secrets …)."""
    d = definition(db, def_id)
    if d is None or d["kind"] != "agent":
        raise service.missing("agent not found")
    project = d["project_id"]
    service.require_cap(db, actor, project, "edit")
    from . import access
    access.require_visible(db, actor, project, def_id)

    def make():
        latest = _latest(db, def_id)
        if latest is not None and body.get("baseRevision") != latest["rev_id"]:
            raise conflict(f"{d['name']} is at revision {latest['number']} now: reload it before applying", "stale_revision",
                           revision=latest["rev_id"], number=latest["number"])
        content = loads(latest["body"]) if latest is not None else service.empty_body("agent")
        was_generated = latest is None or is_generated(db, project, def_id, content.get("skill"))
        for k in FIELDS:
            if k in body:
                content[k] = body[k]
        if content.get("role") is None:
            content.pop("role", None)
        name = d["name"]
        if "name" in body and body["name"] != name:
            want = body["name"].strip() if isinstance(body["name"], str) else None
            if not (want and service.NAME.fullmatch(want)):
                raise bad("name must be 1-80 letters, digits, spaces or ._-", location="name")
            if want != name:
                if db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='agent' AND name=? AND def_id<>?",
                              (project, want, def_id)).fetchone():
                    raise conflict(f"an agent named {want} exists", "name_taken")
                db.execute("UPDATE definition SET name=? WHERE def_id=?", (want, def_id))
                name = want
        if content.get("skill") == GENERATED or ("skill" not in body and was_generated):
            content["skill"] = _write_skill(db, actor, project, def_id, name, content)
        if content.get("model") is None:
            content["model"] = shared_model(db, actor, project)
        rev = _publish(db, actor, definition(db, def_id), content)
        return _view(db, d, rev, [])
    return service.receipt(db, actor, "agent.apply:" + def_id, body.get("requestId"), service.strip_key(body), make)


def agent_view(db, actor: str, def_id: str, rev_id: str | None = None) -> dict[str, Any]:
    """An Agent revision as the inspector edits it: the latest one (or `rev_id`), whether it binds its generated
    Skill, and the latest revision of the definition."""
    d = definition(db, def_id)
    if d is None or d["kind"] != "agent":
        raise service.missing("agent not found")
    service.require_cap(db, actor, d["project_id"], "read")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)
    latest = _latest(db, def_id)
    row = release._rev(db, rev_id) if rev_id else latest
    if row is None or row["def_id"] != def_id:
        raise service.missing("revision not found")
    body = loads(row["body"])
    return {"definition": def_id, "name": d["name"], "revision": row["rev_id"], "number": row["number"], "body": body,
            "latest": {"revision": latest["rev_id"], "number": latest["number"]},
            "generatedSkill": is_generated(db, d["project_id"], def_id, body.get("skill"))}
