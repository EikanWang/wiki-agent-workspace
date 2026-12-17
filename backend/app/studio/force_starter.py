"""The one-click Task Force starter of a project: an engineering team (a manager, three engineer slots, one of them
on a reviewed workflow, and QA) made of ordinary frozen Studio components, added to the project's Task Force
library, ready to launch.

It makes three Studio Roles (manager, engineer, QA), four project Agents and four frozen workflows, each workflow
taking one Text input `task` and returning a Text End (what `force_catalog` accepts as a template workflow):

- `Engineering manager`: the manager Agent;
- `Engineer`: one engineer Agent;
- `Engineer with review`: the engineer, then a reviewer Agent over the task and the engineer's draft (pinned by the
  third engineer slot's override template);
- `QA check`: the QA Agent.

Without `liveModel` every Agent pins the project's shared local Model (`quickagent.shared_model`, the deterministic
expression provider). The workers bind the Skill `quickagent` generates for them (a deterministic report over their
brief). The manager binds a Skill of its own whose output expression reads the phase line that starts every
manager brief (`TASK FORCE PHASE: <phase>`, `force_manager.prompt`; a brief without one fails the call): a canned
plan (three parallel engineering tasks, one per engineer slot, then QA depending on all three), no-op updates and a
summary that says it is a simulation and asserts nothing about the work. With `liveModel`
{provider, model} every Agent is a `quickagent` Agent on that live Model (refused unless the host calls it), so the
manager plans, the workers work and the manager summarizes for real.

The templates and the force are added to the existing library (`force_catalog.save`, generation checked) under ids
and names not in use yet; component names are free names too. One write transaction (the caller's) with its
receipt (`service.receipt`): a failure leaves nothing behind and a replayed request id makes nothing again.
"""

from __future__ import annotations

import json
from typing import Any

import yaml

from . import quickagent as qa, release, service
from .service import bad, rejected

PORT = "task"
IFACE = {"inputs": {PORT: "Text"}, "outputs": {"result": "Text"}, "outcomes": {"done": ["result"]}}
REVIEW_IFACE = {"inputs": {PORT: "Text", "draft": "Text"}, "outputs": {"result": "Text"}, "outcomes": {"done": ["result"]}}
NOTE = "forcestarter"
PHASES = ("plan", "update", "summary")


def phase_line(phase: str) -> str:
    """The first line of a manager brief of `phase` (`force_manager.prompt`)."""
    return f"TASK FORCE PHASE: {phase}\n"


ENGINEERS, QA = "engineers", "qa"

PLAN = {"tasks": [
    {"id": "implement", "title": "Implement the change the objective asks for and explain the design in a short report",
     "pool": ENGINEERS, "worker": f"{ENGINEERS}:1", "dependsOn": [],
     "criteria": "The report names every file or component changed and why."},
    {"id": "tests", "title": "Write automated tests that cover the objective, including one failure case",
     "pool": ENGINEERS, "worker": f"{ENGINEERS}:2", "dependsOn": [],
     "criteria": "Each test states what it checks and the expected result."},
    {"id": "docs", "title": "Update the user documentation for the change and review it for accuracy",
     "pool": ENGINEERS, "worker": f"{ENGINEERS}:3", "dependsOn": [],
     "criteria": "The documentation says what changed for the user and how to use it."},
    {"id": "verify", "title": "Verify the implementation, tests and documentation against their acceptance criteria",
     "pool": QA, "worker": f"{QA}:1", "dependsOn": ["implement", "tests", "docs"],
     "criteria": "A verdict per task (pass or fail) with the reason."},
]}
UPDATE = {"tasks": [], "actions": []}
SUMMARY = ("Simulated summary: this local manager generated a canned summary without evaluating task results, so it "
           "cannot say what was done, whether anything works or what is left open. Read each task's result on its card "
           "(and its run) instead. For a summary of the actual work, give the manager a live model.")

ROLES = {"manager": "Engineering manager", "engineer": "Software engineer", "qa": "QA engineer"}

MANAGER_TEXT = (
    "You lead a small engineering team: an Engineers pool of three slots (engineers:1, engineers:2, engineers:3; the "
    "third works on a reviewed workflow) and a QA pool (qa:1). When you plan, split the objective into independent "
    "engineering tasks, one per engineer so they work in parallel, then one QA task that depends on all of them and "
    "checks each result against its acceptance criteria. Example plan: " + json.dumps(PLAN, separators=(",", ":"))
    + "\nWhen you update, retry or revise a failed task with a note saying what to change. When you summarize, say "
    "what the team delivered, what QA found and what is left to do.")
ENGINEER_TEXT = ("You are a software engineer of the team. Do exactly the task of your brief, meet its acceptance "
                 "criteria, use the results of the tasks it depends on, and answer with a concise report of what you "
                 "did and how it meets the criteria.")
REVIEWED_TEXT = ENGINEER_TEXT + " A reviewer checks your draft before it is submitted."
REVIEWER_TEXT = ("You review an engineer's draft against the task's acceptance criteria. Answer with the final "
                 "report: the draft, corrected where it misses a criterion, and a line saying what you changed.")
QA_TEXT = ("You are the QA engineer of the team. Check each result your brief gives you against its acceptance "
           "criteria and answer with a verdict per task (pass or fail) and the reason.")


def _s(x: str) -> str:
    return json.dumps(x)


def manager_skill_text(def_id: str, name: str) -> str:
    """The canned manager Skill: the plan, an update or the summary, by the phase line the brief starts with (only
    there: the same text later in the brief, an objective quoting it say, changes nothing)."""
    def starts(phase: str) -> str:
        return f"startsWith(port({_s(PORT)}), {_s(phase_line(phase))})"
    expr = (f"{starts('summary')} ? {_s(SUMMARY)} : "
            f"({starts('update')} ? {_s(json.dumps(UPDATE))} : {_s(json.dumps(PLAN))})")
    meta = {"name": qa.skill_root(def_id),
            "description": f"Canned answers of the starter manager {name}: a task plan, no-op updates and a simulated "
                           "summary, by the phase line of its brief (deterministic, local).",
            "metadata": {"generated-for": def_id}, "parameters": [PORT],
            "requires": {"phase_line": " || ".join(starts(p) for p in PHASES)}, "outputs": {"result": expr}}
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
    return f"---\n{front}---\n# {name}\n\n{MANAGER_TEXT}\n"


def _freeze(db, actor: str, project: str, kind: str, name: str, content: dict[str, Any],
            layout: dict[str, Any] | None = None) -> dict[str, Any]:
    """A new definition under a free name, frozen at revision 1 (validated first, like any freeze)."""
    d = qa._new_definition(db, actor, project, kind, qa._free_name(db, project, kind, name))
    errs = service.errors_of(service.validate_component(db, project, kind, content, actor, d["def_id"]))
    if errs:
        raise rejected(f"the starter {kind} {d['name']} has errors", "invalid", errs)
    rev = service.publish_revision(db, actor, d, content, layout or {}, NOTE)
    return {"definition": d["def_id"], "name": d["name"], "revision": rev["revision"]}


def _canned_manager(db, actor: str, project: str, name: str) -> dict[str, Any]:
    model, _ = qa.shared_model(db, actor, project)
    d = qa._new_definition(db, actor, project, "agent", qa._free_name(db, project, "agent", name))
    text = manager_skill_text(d["def_id"], d["name"])
    tree = service._normalise(db, "skill", {"root": qa.skill_root(d["def_id"]), "files": {"SKILL.md": {"text": text}}})
    skill = _freeze(db, actor, project, "skill", f"{d['name']} skill", tree)
    content = {"interface": json.loads(json.dumps(IFACE)), "instructions": MANAGER_TEXT, "model": model,
               "skill": skill["revision"], "tools": [], "policy": None}
    rev = qa._publish(db, actor, d, content, NOTE)
    return {"definition": d["def_id"], "revision": rev["revision"], "handler": release.agent_handler_name(rev["revision"])}


def _agent(db, actor: str, project: str, name: str, iface: dict[str, Any], text: str, live: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": qa._free_name(db, project, "agent", name), "interface": json.loads(json.dumps(iface)),
                            "instructions": text}
    if live is not None:
        body["liveModel"] = live
    return qa.create_agent(db, actor, project, body)


def _graph(steps: list[tuple[str, dict[str, Any], dict[str, str]]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A workflow of `steps` (node id, Agent, inputs: port -> data id) in sequence, each writing `<node>_result`, the
    last one's result returned by a Text End; with its layout."""
    data: dict[str, Any] = {PORT: {"type": "Text", "input": PORT}, "text": {"type": "Text"}}
    nodes: dict[str, Any] = {}
    for i, (nid, a, ins) in enumerate(steps):
        data[f"{nid.lower()}_result"] = {"type": "Text"}
        nxt = steps[i + 1][0] if i + 1 < len(steps) else "End"
        nodes[nid] = {"kind": "agent", "handler": a["handler"], "in": ins, "out": {"result": f"{nid.lower()}_result"},
                      "next": {"done": {"node": nxt}}}
    nodes["End"] = {"kind": "end", "handler": "core.text-end@1", "in": {"text": f"{steps[-1][0].lower()}_result"},
                    "out": {"text": "text"}}
    body = {"schemaVersion": 4, "registry": "studio@1", "entry": steps[0][0], "returns": ["completed"],
            "data": data, "nodes": nodes}
    layout = {"nodes": {nid: {"x": 280 * i, "y": 0} for i, nid in enumerate(nodes)}}
    return body, layout


def _workflow(db, actor: str, project: str, name: str, steps) -> str:
    body, layout = _graph(steps)
    return _freeze(db, actor, project, "workflow", name, body, layout)["revision"]


def _free(taken: set[str], base: str, sep: str) -> str:
    want, n = base, 2
    while want.casefold() in {t.casefold() for t in taken}:
        want, n = f"{base}{sep}{n}", n + 1
    taken.add(want)
    return want


def _check(body: Any) -> None:
    if not isinstance(body, dict):
        raise bad("the body is an object")
    extra = set(body) - {"requestId", "generation", "liveModel"}
    if extra:
        raise bad(f"unknown field {sorted(extra)[0]}", location=sorted(extra)[0])
    if type(body.get("generation")) is not int:
        raise bad("generation is the catalog generation the starter adds to", location="generation")


def create(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Make the starter engineering team in `project` and add its templates and force to the Task Force library
    (body {requestId, generation, liveModel?}). Returns the saved Catalog."""
    from . import force_catalog

    _check(body)
    service.require_cap(db, actor, project, "edit")
    live = body.get("liveModel")

    def make():
        cat = force_catalog.catalog(db, actor, project)
        if cat["generation"] != body["generation"]:  # before anything is made
            raise service.conflict("The task forces were changed elsewhere. Reload them and add the starter again.",
                                   "stale_generation", generation=cat["generation"])
        roles = {k: _freeze(db, actor, project, "role", title, {"title": title, "tools": []})["revision"]
                 for k, title in ROLES.items()}
        if live is None:
            mgr = _canned_manager(db, actor, project, "Engineering manager")
        else:
            mgr = _agent(db, actor, project, "Engineering manager", IFACE, MANAGER_TEXT, live)
        eng = _agent(db, actor, project, "Engineer", IFACE, ENGINEER_TEXT, live)
        rvw = _agent(db, actor, project, "Code reviewer", REVIEW_IFACE, REVIEWER_TEXT, live)
        qae = _agent(db, actor, project, "QA engineer", IFACE, QA_TEXT, live)
        wf = {
            "manager": _workflow(db, actor, project, "Engineering manager", [("Manager", mgr, {PORT: PORT})]),
            "engineer": _workflow(db, actor, project, "Engineer", [("Engineer", eng, {PORT: PORT})]),
            "reviewed": _workflow(db, actor, project, "Engineer with review",
                                  [("Engineer", eng, {PORT: PORT}),
                                   ("Reviewer", rvw, {PORT: PORT, "draft": "engineer_result"})]),
            "qa": _workflow(db, actor, project, "QA check", [("QA", qae, {PORT: PORT})]),
        }
        tids = {t["id"] for t in cat["templates"]}
        tnames = {t["name"] for t in cat["templates"]}

        def template(tid: str, name: str, role: str, workflow: str, text: str) -> dict[str, Any]:
            return {"id": _free(tids, tid, "-"), "name": _free(tnames, name, " "), "role": roles[role],
                    "workflow": wf[workflow], "instructions": text, "workspace": "scratch"}

        made = [template("manager", "Engineering manager", "manager", "manager", MANAGER_TEXT),
                template("engineer", "Engineer", "engineer", "engineer", ENGINEER_TEXT),
                template("engineer-reviewed", "Engineer (reviewed)", "engineer", "reviewed", REVIEWED_TEXT),
                template("qa", "QA engineer", "qa", "qa", QA_TEXT)]
        m, e, r, q = (t["id"] for t in made)
        force = {"id": _free({f["id"] for f in cat["forces"]}, "engineering-team", "-"),
                 "name": _free({f["name"] for f in cat["forces"]}, "Engineering team", " "), "version": 0,
                 "manager": m,
                 "pools": [{"id": ENGINEERS, "name": "Engineers", "template": e, "min": 0, "max": 3, "concurrency": 3,
                            "overrides": {"3": r}},
                           {"id": QA, "name": "QA", "template": q, "min": 0, "max": 1, "concurrency": 1}],
                 "concurrency": 4, "budget": 64, "maxTasks": 16, "maxAttempts": 2, "review": False,
                 "failFast": False}
        return force_catalog.save(db, actor, project, {
            "generation": cat["generation"], "templates": cat["templates"] + made,
            "forces": cat["forces"] + [force]})
    return service.receipt(db, actor, "force.starter:" + str(project), body.get("requestId"),
                           service.strip_key(body), make)
