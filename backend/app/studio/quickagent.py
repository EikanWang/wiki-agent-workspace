"""＋ New Agent in a project's Designer: a project-native Agent component made, frozen and ready to place in one
request, and the inspector's Apply, which freezes the next revision of an Agent from the fields an author changed.

A new Agent pins the project's shared local Model (`Local test model`, the deterministic expression provider; made
once and reused by every later Agent) and a Skill of its own, generated from its typed ports: one output expression
per output port, over its required inputs (`parameters`). While an Agent still binds that generated Skill, Apply
regenerates it from the ports it is given, so an author edits ports, outcomes and instructions in the inspector and
never writes a Skill by hand; binding another Skill revision of the project keeps that one as it is.

Apply with `liveModel` {provider, model[, variant]} binds a live Model instead (`provider.host-cli@1`, one of this
host's agent CLIs, at an optional reasoning level; refused unless the host allows live models and enables that
provider). The generated Skill of a live Agent is prose: its typed ports and outcomes, for the model to answer, with
no expression.

What this module made is marked on the revision (`note`): it reuses a Model, and regenerates a Skill, only when the
latest revision is still its own, unarchived, with no unsaved draft. A Model an author changed (or one that merely
has the name) is never adopted, and a generated Skill an author changed, or is editing, is never overwritten.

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
FIELDS = ("instructions", "interface", "model", "skill", "role", "policy", "agentsMd", "workspace")
MODEL_NOTE = "quickagent:model"  # the revision notes of what this module freezes
LIVE_NOTE = "quickagent:live-model"


def skill_note(def_id: str) -> str:
    return f"quickagent:skill:{def_id}"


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


def _publish(db, actor: str, d, content: dict[str, Any], note: str = "") -> dict[str, Any]:
    # the inherited AGENTS.md files of now, validated as they are published (not those of the revision applied over)
    content = service.with_inherited(db, d["project_id"], d["kind"], content)
    diags = service.validate_component(db, d["project_id"], d["kind"], content, actor, d["def_id"])
    errs = service.errors_of(diags)
    if errs:
        raise rejected(f"the {d['kind']} {d['name']} has errors", "invalid",
                       [dict(e, path=f"{d['kind']}:{e.get('path', '')}" if d["kind"] != "agent" else e.get("path", ""))
                        for e in errs])
    return service.publish_revision(db, actor, d, content, {}, note)


def _new_definition(db, actor: str, project: str, kind: str, name: str):
    def_id = kind[:2] + "_" + service.new_id()[:14]
    db.execute("INSERT INTO definition(def_id,project_id,kind,name,created_by,created_seq) VALUES(?,?,?,?,?,?)",
               (def_id, project, kind, name, actor, service.tick(db)))
    return definition(db, def_id)


def _latest(db, def_id: str):
    return db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1", (def_id,)).fetchone()


def open_draft(db, def_id: str):
    """An unsaved draft of `def_id` (one whose content is not its latest revision's), or None."""
    latest = _latest(db, def_id)
    for row in db.execute("SELECT * FROM draft WHERE def_id=? AND discarded=0 ORDER BY updated_seq DESC", (def_id,)):
        if latest is None or loads(row["body"]) != loads(latest["body"]):
            return row
    return None


def _own(db, project: str, kind: str, note: str, body: dict[str, Any] | None = None):
    """The latest revision of a definition this module made with `note` (and, given, exactly `body`) that is still
    its own: the latest revision, unarchived, with no unsaved draft. None when there is none."""
    for d in db.execute("SELECT * FROM definition WHERE project_id=? AND kind=? AND archived=0 ORDER BY created_seq",
                        (project, kind)):
        rev = _latest(db, d["def_id"])
        if rev is None or rev["note"] != note or (body is not None and loads(rev["body"]) != body):
            continue
        if open_draft(db, d["def_id"]) is None:
            return rev
    return None


def _made_model(db, actor: str, project: str, name: str, body: dict[str, Any], note: str) -> tuple[str, bool]:
    rev = _own(db, project, "model", note, body)
    if rev is not None:
        return rev["rev_id"], False
    d = _new_definition(db, actor, project, "model", _free_name(db, project, "model", name))
    return _publish(db, actor, d, body, note)["revision"], True


def shared_model(db, actor: str, project: str) -> tuple[str, bool]:
    """The project's shared local Model (revision, made now): the latest revision of the one this module made, while
    it is unchanged, unarchived and has no unsaved draft; else revision 1 of a new one under a free name."""
    return _made_model(db, actor, project, MODEL_NAME, json.loads(json.dumps(MODEL_BODY)), MODEL_NOTE)


def live_model(db, actor: str, project: str, spec: Any) -> tuple[str, bool]:
    """The live Model {provider, model[, variant]} the author chose (revision, made now): the same one this module
    made before, else a new one. `variant`, a reasoning level, is kept in the Model's `model` setting as `#level`
    (`hostcli.split_model`), in place of one typed there. Refused unless this host calls that provider live now."""
    from .impls import hostcli

    if not (isinstance(spec, dict) and set(spec) <= {"provider", "model", "variant", "timeoutSeconds"}):
        raise bad("liveModel is {provider, model[, variant, timeoutSeconds]}", location="liveModel")
    model, level = spec.get("model") or "", spec.get("variant") or None
    if level is not None:
        if not (isinstance(level, str) and hostcli.LEVEL.fullmatch(level)):
            why = f"variant, the reasoning level, is {hostcli.LEVEL_DOC}"
            raise rejected(f"the live Model is not valid: {why}", "invalid",
                           [service.diag("liveModel.variant", "invalid_setting", why)])
        if isinstance(model, str):
            model = hostcli.join_model(hostcli.split_model(model)[0], level)
    st: dict[str, Any] = {"provider": spec.get("provider"), "model": model}
    if spec.get("timeoutSeconds") is not None:
        st["timeoutSeconds"] = spec["timeoutSeconds"]
    probs = service._host_cli_problems(st)
    errs = [p for p in probs if p.get("severity") == "error"]
    if errs:
        raise rejected(f"the live Model is not valid: {errs[0]['message']}", "invalid",
                       [dict(e, path=f"liveModel.{e['path'].removeprefix('settings.')}") for e in errs])
    live = hostcli.problems(st, "liveModel")
    if live:
        raise conflict(live[0]["message"], live[0]["code"], diagnostics=live)
    base, level = hostcli.split_model(st["model"])
    label = re.sub(r"[^A-Za-z0-9 _.-]+", "-", f"{st['provider']} {base or 'default'}" + (f" {level}" if level else ""))[:70]
    return _made_model(db, actor, project, f"Live {label}", {"provider": hostcli.REF, "settings": st}, LIVE_NOTE)


def is_live_model(db, project: str, model_rev: Any) -> bool:
    from .impls import hostcli

    row = service._project_rev(db, project, model_rev, "model")
    return row is not None and loads(row["body"]).get("provider") == hostcli.REF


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


def _ports(x: Any) -> list[str]:
    return [p for p in x if isinstance(p, str)] if isinstance(x, list) else []


def _live_text(def_id: str, name: str, ins: dict[str, Any], outs: dict[str, Any], ocs: dict[str, Any]) -> str:
    meta = {"name": skill_root(def_id),
            "description": f"Generated for the Agent {name} (a live Model): how it answers with its typed ports. Apply "
                           "in the Agent's inspector regenerates it.",
            "metadata": {"generated-for": def_id}}
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
    line = (lambda p, spec: f"- `{p}`: {_type_name(spec) or '?'}"
            + (" (optional)" if isinstance(spec, dict) and spec.get("required") is False else ""))
    parts = [f"# {name}", "",
             "Answer the task in your role instructions from the input data below only: the workflow gives you no tool, "
             "and nothing outside that data is evidence.",
             "", "## Inputs", ""] + ([line(p, s) for p, s in ins.items()] or ["(none)"])
    parts += ["", "## Outputs", ""] + ([line(p, s) for p, s in outs.items()] or ["(none)"])
    parts += ["", "## Outcomes", "", "Choose the one outcome that holds; give exactly the outputs it lists.", ""]
    parts += [f"- `{oc}`: {', '.join(f'`{x}`' for x in _ports(ports)) or 'no output'}" for oc, ports in ocs.items()]
    return f"---\n{front}---\n" + "\n".join(parts) + "\n"


def skill_text(def_id: str, name: str, instructions: str, iface: dict[str, Any], types: dict[str, Any],
               live: bool = False) -> str:
    """The SKILL.md of the Skill generated for an Agent: each output a deterministic expression over the required
    text inputs ("<Agent> <port>: <input> | <input>"), the outcome `done` when the Agent declares it. For a live
    Model (`live`), prose naming the typed ports and outcomes (the instructions are the role's own)."""
    iface = iface if isinstance(iface, dict) else {}
    ins = iface.get("inputs") if isinstance(iface.get("inputs"), dict) else {}
    outs = iface.get("outputs") if isinstance(iface.get("outputs"), dict) else {}
    ocs = iface.get("outcomes") if isinstance(iface.get("outcomes"), dict) else {}
    if live:
        return _live_text(def_id, name, ins, outs, ocs)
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
    """The definition row of the Skill generated for the Agent `def_id` (unarchived), or None. Refused when an author
    changed it since (its latest revision is not this module's) or is editing it (an unsaved draft): Apply never
    overwrites their work; binding that Skill revision keeps it."""
    root, note = skill_root(def_id), skill_note(def_id)
    for row in db.execute("SELECT * FROM definition d WHERE d.project_id=? AND d.kind='skill' AND archived=0 "
                          "ORDER BY created_seq", (project,)):
        rev = _latest(db, row["def_id"])
        if rev is None or loads(rev["body"]).get("root") != root:
            continue
        if rev["note"] != note:
            raise conflict(f"the Skill {row['name']} was changed by hand since it was generated (r{rev['number']}): "
                           "Apply does not overwrite it. Bind that Skill revision to keep it", "skill_modified",
                           skill=row["def_id"], revision=rev["rev_id"])
        if open_draft(db, row["def_id"]) is not None:
            raise conflict(f"the Skill {row['name']} has an unsaved draft: freeze or discard it before Apply "
                           "regenerates the Skill", "skill_draft", skill=row["def_id"])
        return definition(db, row["def_id"])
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
    text = skill_text(def_id, name, str(body.get("instructions") or ""), body.get("interface") or {}, _types(db, project),
                      live=is_live_model(db, project, body.get("model")))
    tree = service._normalise(db, "skill", {"root": skill_root(def_id), "files": {"SKILL.md": {"text": text}}})
    return _publish(db, actor, d, tree, skill_note(def_id))["revision"]


def is_generated(db, project: str, def_id: str, skill_rev: Any) -> bool:
    """Whether `skill_rev` is a revision this module generated for the Agent `def_id`."""
    row = service._project_rev(db, project, skill_rev, "skill")
    return row is not None and loads(row["body"]).get("root") == skill_root(def_id) and row["note"] == skill_note(def_id)


def _view(db, d, rev: dict[str, Any], created: list[dict[str, Any]]) -> dict[str, Any]:
    body = loads(release._rev(db, rev["revision"])["body"])
    return {"definition": d["def_id"], "name": definition(db, d["def_id"])["name"], "revision": rev["revision"],
            "number": rev["number"], "created": rev.get("created", False), "handler": release.agent_handler_name(rev["revision"]),
            "body": body, "generatedSkill": is_generated(db, d["project_id"], d["def_id"], body.get("skill")),
            "made": created}


def create_agent(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """＋ New Agent: a new Agent definition frozen at revision 1 (name: `name`, else the next free `Agent`, `Agent 2`
    …), with one Text output `result` written by `done`, the shared local Model and a generated Skill of its own.
    Given, `interface`, `instructions`, `workspace` and `liveModel` (`live_model`) are its first revision's instead
    (the Designer's discussion creates designed Agents this way)."""
    service.require_cap(db, actor, project, "edit")
    name = body.get("name")
    if name is not None and not (isinstance(name, str) and service.NAME.fullmatch(name.strip())):
        raise bad("name must be 1-80 letters, digits, spaces or ._-", location="name")

    def make():
        made: list[dict[str, Any]] = []
        want = name.strip() if isinstance(name, str) else "Agent"
        content = {"interface": json.loads(json.dumps(body.get("interface", DEFAULT_IFACE))),
                   "instructions": body.get("instructions", DEFAULT_INSTRUCTIONS),
                   "model": None, "skill": None, "tools": [], "policy": None}
        if body.get("workspace") is not None:
            content["workspace"] = body["workspace"]
        _check_fields(db, project, want, content, {})
        if content.get("workspace") == "read":
            content.pop("workspace")
        if body.get("liveModel") is not None:
            model, new = live_model(db, actor, project, body["liveModel"])
        else:
            model, new = shared_model(db, actor, project)
        if new:
            made.append({"kind": "model", "name": _rev_name(db, model), "revision": model})
        if isinstance(name, str) and db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='agent' AND name=?",
                                                (project, want)).fetchone():
            raise conflict(f"an agent named {want} exists", "name_taken")
        d = _new_definition(db, actor, project, "agent", _free_name(db, project, "agent", want))
        content["model"] = model
        content["skill"] = _write_skill(db, actor, project, d["def_id"], d["name"], content)
        made.append({"kind": "skill", "name": f"{d['name']} skill", "revision": content["skill"]})
        rev = _publish(db, actor, d, content)
        return _view(db, d, rev, made)
    return service.receipt(db, actor, "agent.new:" + str(project), body.get("requestId"), service.strip_key(body), make)


def _check_fields(db, project: str, name: str, content: dict[str, Any], body: dict[str, Any]) -> None:
    """Refuse an Apply whose fields are incomplete or of the wrong shape, each at its field (422 `invalid`), before
    anything is made: no Model, Skill or revision is created from them."""
    errs = service.errors_of(service.interface_problems(content.get("interface"), _types(db, project)))
    if content.get("instructions") is not None and not isinstance(content["instructions"], str):
        errs.append(service.diag("instructions", "invalid_instructions", "instructions are text"))
    if "name" in body and not (isinstance(body["name"], str) and service.NAME.fullmatch(body["name"].strip())):
        errs.append(service.diag("name", "invalid_name", "name must be 1-80 letters, digits, spaces or ._-"))
    for k in ("model", "skill"):
        if content.get(k) is not None and not isinstance(content[k], str):
            errs.append(service.diag(k, f"invalid_{k}", f"{k} is a revision id"))
    from . import agentsmd
    errs += service.errors_of(agentsmd.choice_problems(content.get("agentsMd")))
    if content.get("workspace", "read") not in ("read", "write"):
        errs.append(service.diag("workspace", "invalid_workspace", "workspace is read or write"))
    if errs:
        raise rejected(f"the agent {name} has errors", "invalid", errs)


def _rev_name(db, rev_id: str) -> str:
    return db.execute("SELECT d.name FROM revision r JOIN definition d USING(def_id) WHERE r.rev_id=?",
                      (rev_id,)).fetchone()[0]


def apply_agent(db, actor: str, def_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The inspector's Apply: the Agent's latest revision with the given fields (name, instructions, interface,
    model, skill — a revision, or `generated` — role, policy) frozen as its next revision. Fields not given keep their
    value (tools, sources, secrets …). `liveModel` (`live_model`) binds a live Model instead of `model`.
    Refused while the Agent has an unsaved draft (`agent_draft`): Apply never freezes past an author's edits."""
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
        dr = open_draft(db, def_id)
        if dr is not None:
            raise conflict(f"{d['name']} has an unsaved draft (Definitions): freeze or discard it before applying "
                           "here", "agent_draft", draft=dr["draft_id"])
        content = loads(latest["body"]) if latest is not None else service.empty_body("agent")
        was_generated = latest is None or is_generated(db, project, def_id, content.get("skill"))
        for k in FIELDS:
            if k in body:
                content[k] = body[k]
        if content.get("role") is None:
            content.pop("role", None)
        if content.get("agentsMd") is None:
            content.pop("agentsMd", None)
        if content.get("workspace") in (None, "read"):  # read is the default: no key, the same body as before
            content.pop("workspace", None)
        _check_fields(db, project, d["name"], content, body)
        made: list[dict[str, Any]] = []
        if body.get("liveModel") is not None:
            content["model"], new = live_model(db, actor, project, body["liveModel"])
            if new:
                made.append({"kind": "model", "name": _rev_name(db, content["model"]), "revision": content["model"]})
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
        if content.get("model") is None:
            content["model"], new = shared_model(db, actor, project)
            if new:
                made.append({"kind": "model", "name": _rev_name(db, content["model"]), "revision": content["model"]})
        if content.get("skill") == GENERATED or ("skill" not in body and was_generated):
            content["skill"] = _write_skill(db, actor, project, def_id, name, content)
        rev = _publish(db, actor, definition(db, def_id), content)
        return _view(db, d, rev, made)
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
    m = service._project_rev(db, d["project_id"], body.get("model"), "model")
    mb = loads(m["body"]) if m is not None else {}
    from .impls import hostcli
    dr = open_draft(db, def_id)
    return {"definition": def_id, "project": d["project_id"], "name": d["name"], "revision": row["rev_id"],
            "number": row["number"], "body": body,
            "latest": {"revision": latest["rev_id"], "number": latest["number"]},
            "generatedSkill": is_generated(db, d["project_id"], def_id, body.get("skill")),
            "liveModel": dict(mb.get("settings") or {}) if mb.get("provider") == hostcli.REF else None,
            "draft": dr["draft_id"] if dr is not None else None}
