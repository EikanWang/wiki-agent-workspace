"""Validate & Improve adapter of a Studio task force (`{"kind": "task-force", "store", "project", "forceId"}`).

The definition is `{"force": <the force>, "templates": [<the templates it uses>]}` as the project catalog holds
them. Task forces are the local owner's only. A case (`{"objective": "…", "tasks"?: [...]}`) is evaluated on the
manager's plan for that objective: on a private copy of the store (`improve_targets_studio.Scratch`) the candidate is
saved into the copy's catalog, a mission is made from it exactly as a launch makes one (lessons included), and only
the manager's planning attempt runs (its template's workflow, with its prompt). Its reply is applied to the mission
as a plan; no worker is ever launched and nothing is stored in the user's store. With `tasks` the hand-made plan is
checked against the force instead (no manager call). Workflow-driven cases expand the candidate's own stages
without calling its manager. Apply saves the force (and its changed templates) into the
project catalog with the catalog generation checked.
"""

from __future__ import annotations

import asyncio
import copy
import re
import time
from typing import Any

from . import improve_targets as it
from . import improve_targets_studio as st
from .errors import ApiError
from .studio import force_catalog, force_insights, force_manager, force_resource_context, force_runner
from .studio import force_schedule, machine, runs, service

PLAN_NOTE = "Task force cases are evaluated on the manager's plan; workers are never launched."
WORKSPACE_NOTE = ("Workspace: none. This is a Validate & Improve check of your plan only: no worker will run it, so "
                  "answer with the plan.")


def normalise(ref: dict[str, Any]) -> dict[str, Any]:
    out = {"kind": "task-force"}
    for k in ("store", "project", "forceId"):
        v = ref.get(k)
        if not (isinstance(v, str) and v and len(v) <= 128):
            raise it.bad_ref(f"a task-force ref names its {k}")
        out[k] = v
    return out


def require(db, actor: str, project: str, access: str) -> None:
    if actor != service.OWNER:
        raise service.forbidden("Task forces are available to the local owner.")
    st.require(db, actor, project, access)


def _role_resources(templates: list[dict[str, Any]], by_role: dict[str, Any]) -> dict[str, Any]:
    """The project's default resources of each Role the templates use (what a launch pins with them)."""
    roles = sorted({t.get("role") for t in templates if isinstance(t.get("role"), str)})
    return {r: copy.deepcopy(by_role.get(r)) for r in roles}


def _parts(stored: dict[str, Any], force_id: str) -> dict[str, Any] | None:
    """The definition: the force (with its catalog version), the templates it uses and their Roles' default
    resources, the same content the catalog versions a force by (`force_catalog.save`)."""
    force = next((f for f in stored["forces"] if f.get("id") == force_id), None)
    if force is None:
        return None
    by_id = {t["id"]: t for t in stored["templates"]}
    templates = [by_id[t] for t in force_catalog._used(force) if t in by_id]
    return {"force": force, "templates": templates,
            "roleResources": _role_resources(templates, stored.get("roleResources") or {})}


def current_of(db, ref: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, int, dict[str, Any]]:
    """`current.digest` is the digest of the definition `snapshot` returns (the engine digests that same body);
    `current.version` is the force's catalog version, which moves only when that content does (a save of another
    force, or of a template this force does not use, keeps both)."""
    generation, stored = force_catalog._stored(db, ref["project"])
    parts = _parts(stored, ref["forceId"])
    if parts is None:
        return ({"version": None, "digest": None, "label": "deleted", "draftPending": False}, None, generation, stored)
    v = parts["force"].get("version", 0)
    return ({"version": f"v{v}", "digest": it.digest(parts), "label": f"version {v}",
             "draftPending": False}, parts, generation, stored)


def _manager_machine(db, parts: dict[str, Any], role_resources: dict[str, Any]) -> str | None:
    """The machine the manager's planning run would use (its template's machine resource, else its workflow's
    assignment), None: this server."""
    tpl = next((t for t in parts["templates"] if t["id"] == parts["force"].get("manager")), None)
    if tpl is None:
        return None
    named = force_resource_context.machine_of(force_resource_context._effective({"roleResources": role_resources},
                                                                                tpl))
    if named:
        return named
    wf = tpl.get("workflow")
    row = db.execute("SELECT wm.machine FROM workflow_machine wm JOIN revision r ON r.def_id=wm.def_id "
                     "WHERE r.rev_id=?", (wf,)).fetchone() if isinstance(wf, str) else None
    return row[0] if row else None


def _execution(db, actor: str, ref: dict[str, Any], parts: dict[str, Any] | None,
               stored: dict[str, Any]) -> dict[str, Any]:
    """Cases are executable with the edit and run permissions. When the manager's workflow runs on a machine (its
    runs have external effects there), only cases that give their own tasks run (no manager call); a case that asks
    the manager to plan is refused (`planByManager: false`, with a note)."""
    out = {"available": False, "kind": "force-plan", "reason": None, "notes": [PLAN_NOTE, st.COPY_NOTE],
           "planByManager": False, "managerMachine": None}
    have = service.caps(db, actor, ref["project"])
    on = _manager_machine(db, parts, stored.get("roleResources") or {}) if parts is not None else None
    if parts is None:
        out["reason"] = "the task force was deleted"
    elif not {"edit", "run"} <= have:
        out["reason"] = "you need the edit and run permissions of this project to run its cases"
    else:
        out["available"] = True
        fixed = parts["force"].get("orchestration") == "workflow"
        out["planByManager"] = not on and not fixed
        out["managerMachine"] = on
        if fixed:
            out["workflowPlan"] = True
            out["notes"][0] = "Cases expand the saved stages into tasks. No manager or worker runs."
        elif on:
            out["notes"].append(MACHINE_NOTE.format(on))
    return out


MACHINE_NOTE = ("The manager's workflow runs on the machine {}, where its runs have external effects: only cases that "
                "give their own tasks run (they are checked against the force, with no manager call). A case that "
                "asks the manager to plan is refused.")


# ====================================================================== snapshot / validate / apply
def snapshot(ctx: Any, ref: dict[str, Any], token: str | None, access: str) -> dict[str, Any]:
    h, actor = st.host_actor(ctx, ref, token)

    def get(db):
        require(db, actor, ref["project"], access)
        cur, parts, _, stored = current_of(db, ref)
        return {"title": parts["force"].get("name") if parts else ref["forceId"], "exists": parts is not None,
                "current": cur, "execution": _execution(db, actor, ref, parts, stored),
                "definition": copy.deepcopy(parts)}
    return h.session.read(get)


def _merged(ref: dict[str, Any], stored: dict[str, Any], definition: Any) -> dict[str, Any]:
    """The library with the force and its templates replaced by the definition's (ApiError when it does not fit).
    A candidate changes only this force and the templates it uses: a template it does not use, a template given
    twice, one without a valid id or one another force shares is refused, and so is any change of the Roles'
    default resources (they are the project's, shared by every force)."""
    if not isinstance(definition, dict) or not isinstance(definition.get("force"), dict):
        raise service.bad("a task force definition is {force, templates}", location="force")
    unknown = sorted(set(definition) - {"force", "templates", "roleResources"})
    if unknown:
        raise service.bad(f"a task force definition has no {unknown[0]}", location=unknown[0])
    force = dict(definition["force"])
    if force.get("id") not in (None, ref["forceId"]):
        raise service.bad(f"the force's id must stay {ref['forceId']}", location="force.id")
    force["id"] = ref["forceId"]
    old = next((f for f in stored["forces"] if f.get("id") == ref["forceId"]), None)
    force["version"] = old.get("version", 0) if old else 0
    try:
        used = set(force_catalog._used(force))
    except (KeyError, TypeError, AttributeError):
        raise service.bad("the force names its manager template and its pools, each with a template",
                          location="force") from None
    templates = definition.get("templates")
    templates = [] if templates is None else templates
    if not isinstance(templates, list):
        raise service.bad("templates is a list of template objects", location="templates")
    mine: dict[str, dict[str, Any]] = {}
    for i, t in enumerate(templates):
        tid = t.get("id") if isinstance(t, dict) else None
        if not (isinstance(tid, str) and force_catalog.ID.fullmatch(tid)):
            raise service.bad(f"templates[{i}] is a template object with an id", location=f"templates[{i}]")
        if tid in mine:
            raise service.rejected(f"the template {tid} is given twice", "duplicate_template",
                                   location=f"templates[{i}].id")
        if tid not in used:
            raise service.rejected(f"the force does not use the template {tid}: a candidate changes only the "
                                   "templates its force uses", "unrelated_template", location=f"templates[{i}].id")
        mine[tid] = t
    by_role = stored.get("roleResources") or {}
    given = definition.get("roleResources")
    if given is not None:
        if not isinstance(given, dict) or any(given[r] != by_role.get(r) for r in given):
            raise service.rejected("the Roles' default resources are the project's: change them in the task force "
                                   "catalog, not in a candidate", "role_resources_read_only", location="roleResources")
    others = [f for f in stored["forces"] if f.get("id") != ref["forceId"]]
    before = {t["id"]: t for t in stored["templates"]}
    for tid, t in mine.items():
        users = [f.get("name") or f.get("id") for f in others if tid in force_catalog._used(f)]
        if tid in before and before[tid] != t and users:
            raise service.rejected(f"the template {tid} is also used by {', '.join(users)}: change it there, or give "
                                   "this force a template of its own", "shared_template", location=f"templates.{tid}")
    lib = [mine.get(t["id"], t) for t in stored["templates"]] + [t for tid, t in mine.items() if tid not in before]
    forces = [force if f.get("id") == ref["forceId"] else f for f in stored["forces"]]
    if old is None:
        forces.append(force)
    return {"templates": lib, "forces": forces, "roleResources": stored["roleResources"]}


class _Rollback(Exception):
    def __init__(self, result: Any):
        self.result = result


def validate(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any) -> list[dict[str, Any]]:
    h, actor = st.host_actor(ctx, ref, token)

    def check(db):
        require(db, actor, ref["project"], "read")
        generation, stored = force_catalog._stored(db, ref["project"])
        try:
            body = _merged(ref, stored, definition)
            force_catalog.save(db, actor, ref["project"], dict(body, generation=generation))
        except ApiError as exc:
            raise _Rollback([it.from_error(exc)])
        raise _Rollback([])
    try:
        h.session.write(check)
    except _Rollback as r:
        return r.result
    return []  # pragma: no cover


def apply(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any, base: dict[str, Any],
          overwrite_draft: bool, note: str | None) -> dict[str, Any]:
    h, actor = st.host_actor(ctx, ref, token)

    def write(db):
        require(db, actor, ref["project"], "apply")
        cur, parts, generation, stored = current_of(db, ref)
        if parts is None:
            raise ApiError(404, "target_missing", "the task force was deleted")
        it.check_base(cur, base, overwrite_draft)  # the generation read here is the one saved: no other is compared
        try:
            body = _merged(ref, stored, definition)
            force_catalog.save(db, actor, ref["project"], dict(body, generation=generation))
        except ApiError as exc:
            if exc.code == "stale_generation":
                raise it.stale(current_of(db, ref)[0]) from None
            raise ApiError(400, "invalid_definition", exc.message,
                           {"diagnostics": [it.from_error(exc)]}, location=exc.location) from None
        return current_of(db, ref)[0]
    return h.session.write(write)


# ====================================================================== import a mission
def import_run(ctx: Any, ref: dict[str, Any], token: str | None, run_id: str) -> dict[str, Any]:
    h, actor = st.host_actor(ctx, ref, token)

    def get(db):
        require(db, actor, ref["project"], "edit")
        try:
            return force_catalog_mission(db, ref, run_id)
        except ApiError as exc:
            if exc.status == 404:
                raise ApiError(404, "run_not_found", "no mission of this task force has that id",
                               location="fromRun") from None
            raise
    m = h.session.read(get)
    if ((m.get("snapshot") or {}).get("force") or {}).get("id") != ref["forceId"]:
        raise ApiError(404, "run_not_found", "no mission of this task force has that id", location="fromRun")
    plan = _plan(m, observed=True)
    observed = {"status": m.get("status"), "error": m.get("error"), "tasks": plan,
                "result": (m.get("result") or "")[:4000] or None,
                "label": f"version {m['snapshot']['force'].get('version')}"}
    objective = m.get("objective") or ""
    title = "Mission: " + ((objective.strip().splitlines() or [run_id])[0])[:80]
    case: dict[str, Any] = {"objective": objective}
    notes = ""
    launch = launched_with(m)
    if m['snapshot']['force'].get('orchestration') == 'workflow':
        observed['plan'] = {'source': 'workflow', 'tasks': len(plan)}
        notes = "The recorded tasks came from the team workflow. Each candidate expands its own stages for this objective."
    elif launch["handMade"]:  # the user's plan: the case checks the mission's latest task graph against the force
        case["tasks"] = [{k: v for k, v in {"id": t.get("id"), "title": t.get("title"), "pool": t.get("pool"),
                                            "worker": t.get("worker"), "target": t.get("target"), "stage": t.get("stage"),
                                            "dependsOn": t.get("dependsOn") or [],
                                            "criteria": t.get("criteria") or ""}.items() if v is not None}
                         for t in m["tasks"]]
        activity = plan_activity(m, launch["tasks"])
        observed["plan"] = {"source": "latest", "launchedTasks": launch["tasks"], "tasks": len(m["tasks"]),
                            "activity": activity}
        notes = (f"Imported from a mission launched with a hand-made plan. The case's tasks are the mission's latest "
                 f"task graph at import ({len(m['tasks'])} task(s)), not necessarily the plan it was launched with. "
                 + (f"Recorded since launch: {'; '.join(activity)}." if activity
                    else "No activity on its tasks is recorded since launch.")
                 + " The case checks this plan against the force, with no manager call.")
    return it.case_draft(title, case, run_id, observed, notes)


LAUNCH = re.compile(r"Mission launched with a hand-made plan of (\d+) task")


def launched_with(m: dict[str, Any]) -> dict[str, Any]:
    """How the mission was launched: `handMade` (the user gave its tasks) and how many (None: no longer known). The
    launch event says it while the mission keeps it; else the manager never planned it (`hand_made`)."""
    first = ((m.get("events") or [{}])[0].get("message") or "")
    if first.startswith("Mission launched"):
        got = LAUNCH.match(first)
        return {"handMade": got is not None, "tasks": int(got.group(1)) if got else None}
    return {"handMade": hand_made(m), "tasks": None}


def plan_activity(m: dict[str, Any], launched: int | None) -> list[str]:
    """What the mission records about its task graph since launch, stated as recorded: a decision or a manager
    turn is listed as activity, not as a change of the plan (an acceptance is a decision too; a manager turn may
    leave the plan as it was)."""
    tasks = m.get("tasks") or []
    out = []
    if launched is not None and len(tasks) > launched:
        added = [t.get("id") for t in tasks[launched:]]
        out.append(f"{len(added)} task(s) added after launch ({', '.join(map(str, added[:10]))})")
    elif launched is None:
        out.append("the number of tasks it was launched with is no longer recorded")
    pinned = [t.get("id") for t in tasks if t.get("worker")]
    if pinned:
        out.append(f"task(s) pinned to a worker: {', '.join(map(str, pinned[:10]))}")
    cancelled = [t.get("id") for t in tasks if t.get("status") == "cancelled"]
    if cancelled:
        out.append(f"task(s) cancelled: {', '.join(map(str, cancelled[:10]))}")
    decided = [f"{t.get('id')} ({t['revision']})" for t in tasks if t.get("revision")]
    if decided:
        out.append("decisions recorded (retry, revise, accept or cancel) on " + ", ".join(decided[:10]))
    turns = [a for a in m.get("manager") or [] if a.get("phase") in ("update", "plan")]
    if turns:
        out.append(f"{len(turns)} manager planning or review turn(s) recorded")
    return out


def hand_made(m: dict[str, Any]) -> bool:
    """A mission whose tasks were all given by the user: the manager never planned it."""
    return bool(m.get("tasks")) and not any(a.get("phase") == "plan" for a in m.get("manager") or [])


def force_catalog_mission(db, ref: dict[str, Any], mid: str) -> dict[str, Any]:
    from .studio import force_runtime

    return force_runtime._load(db, ref["project"], mid)


# ====================================================================== execute: the manager's plan
def check_case_input(case_input: Any) -> None:
    if not isinstance(case_input, dict):
        raise ApiError(400, "invalid_case_input", "a task force case input is {\"objective\": \"…\"}",
                       location="input")
    o = case_input.get("objective")
    if not (isinstance(o, str) and o.strip() and len(o) <= 16000):
        raise ApiError(400, "invalid_case_input", "objective is 1 to 16,000 characters", location="input.objective")
    if case_input.get("tasks") is not None and not isinstance(case_input["tasks"], list):
        raise ApiError(400, "invalid_case_input", "tasks is a list of task objects", location="input.tasks")


def _plan(m: dict[str, Any], *, observed: bool = False) -> list[dict[str, Any]]:
    keys = ("id", "title", "pool", "worker", "dependsOn", "criteria") + (("status",) if observed else ())
    return [{**{k: t.get(k) for k in keys}, **{k: t[k] for k in ("target", "stage") if t.get(k)}}
            for t in m.get("tasks") or []]


def _mission(sh: Any, actor: str, ref: dict[str, Any], definition: Any, case: dict[str, Any]) -> dict[str, Any]:
    """In the scratch store: the candidate saved into the catalog and a mission made from it (not stored)."""
    def write(db):
        generation, stored = force_catalog._stored(db, ref["project"])
        body = _merged(ref, stored, definition)
        saved = force_catalog.save(db, actor, ref["project"], dict(body, generation=generation))
        snap = force_catalog.snapshot(db, actor, ref["project"], ref["forceId"], saved["generation"])
        m = force_schedule.create("vi-" + service.new_id()[:12], ref["project"], case["objective"].strip(), snap,
                                  case.get("tasks") or None)
        lessons = force_insights.context(db, actor, ref["project"])
        if lessons:
            m.setdefault("notes", []).extend(lessons)
            if m["manager"]:
                m["manager"][0]["prompt"] = force_manager.prompt(m, "plan")
        return m
    return sh.session.write(write)


def _launch_manager(ctx: Any, sh: Any, actor: str, m: dict[str, Any], attempt: dict[str, Any]) -> str:
    tpl = force_runner._template(m, attempt["template"])
    project, revision = m["project"], tpl["workflow"]
    resources = force_resource_context.for_attempt(m, None, attempt)
    named = force_resource_context.machine_of(resources)
    on = sh.session.read(machine.for_launch, ctx, revision, {} if named is None else {"machine": named})
    if on is not None:
        raise ApiError(400, "effects_not_isolated", f"the manager's workflow runs on the machine {on['name']}")
    prompt = attempt.get("prompt") or ""
    extra = force_resource_context.context(sh, project, resources)
    if extra:
        prompt = f"{prompt}\n\n{extra}"
    ports = sh.session.read(force_catalog.ports, actor, project, revision)
    if not ports:
        raise ApiError(400, "workflow_inputs", "the manager's workflow takes no Text task input")
    values = ({ports[0]: prompt, "evidence": WORKSPACE_NOTE} if "evidence" in ports[1:]
              else {ports[0]: f"{prompt}\n\n{WORKSPACE_NOTE}"})

    def freeze(db):
        return {port: service.freeze_input(db, actor, {"project": project, "port": port, "type": "Text",
                                                       "value": value})["inputVersion"]
                for port, value in values.items()}
    inputs = sh.session.write(freeze)
    budget = min(int(m["snapshot"]["force"].get("budget") or service.DEFAULT_BUDGET), service.MAX_BUDGET)
    return runs.launch(sh, actor, {"project": project, "revision": revision, "inputs": inputs,
                                   "budget": budget})["run"]


async def execute(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any,
                  case_input: Any) -> dict[str, Any]:
    t0 = time.monotonic()
    kind = "force-plan"
    check_case_input(case_input)
    h, actor = await asyncio.to_thread(st.host_actor, ctx, ref, token)

    def check(db):
        require(db, actor, ref["project"], "run")
        _, parts, _, stored = current_of(db, ref)
        try:  # the candidate's manager decides where a plan would run (an unfit candidate is refused below)
            parts = _parts(_merged(ref, stored, definition), ref["forceId"]) if parts is not None else None
        except ApiError:
            pass
        return _execution(db, actor, ref, parts, stored)
    ex = await asyncio.to_thread(h.session.read, check)
    if not ex["available"]:
        return it.case_result(kind, error=ex["reason"], seconds=time.monotonic() - t0)
    if not ex["planByManager"] and not ex.get("workflowPlan") and not case_input.get("tasks"):
        return it.case_result(kind, seconds=time.monotonic() - t0, exit="effects_not_isolated",
                              error=f"the manager's workflow runs on the machine {ex['managerMachine']}: this "
                                    "case asks the manager to plan, which would have external effects there. "
                                    "Give the case its own tasks to check them against the force.")
    s = await st.open_scratch(h)
    try:
        sh = s.host
        try:
            m = await asyncio.to_thread(_mission, sh, actor, ref, definition, case_input)
        except ApiError as exc:
            return it.case_result(kind, error=f"the plan could not be asked for: {exc.message}",
                                  seconds=time.monotonic() - t0)
        if m['snapshot']['force'].get('orchestration') == 'workflow':
            return it.case_result(kind, status="completed", seconds=time.monotonic() - t0,
                                  output={"tasks": _plan(m), "reply": None, "workflowPlan": True}, exit="planned")
        if case_input.get("tasks"):  # a hand-made plan: checked against the force, no manager call
            return it.case_result(kind, status="completed", seconds=time.monotonic() - t0,
                                  output={"tasks": _plan(m), "reply": None, "handMade": True}, exit="planned")
        attempt = next((a for a in m["manager"] if a.get("phase") == "plan" and a.get("status") == "running"), None)
        if attempt is None:
            return it.case_result(kind, status="failed", seconds=time.monotonic() - t0, exit="no_plan",
                                  error=m.get("error") or "the manager was not asked to plan")
        try:
            rid = await asyncio.to_thread(_launch_manager, ctx, sh, actor, m, attempt)
        except ApiError as exc:
            return it.case_result(kind, error=f"the manager could not be started: {exc.message}",
                                  seconds=time.monotonic() - t0)
        rested = await st.drive_bounded(sh, rid, it.CASE_SECONDS)
        r, calls, tokens, errors = await asyncio.to_thread(st.run_view, sh, actor, rid)
        if rested is None:
            return it.case_result(kind, scratchRun=rid, status=r.get("status"), seconds=time.monotonic() - t0,
                                  calls=calls, tokens=tokens, errors=errors,
                                  error=f"the manager did not answer within {int(it.CASE_SECONDS)} s")
        got = await asyncio.to_thread(force_runner.outcome, sh, rid)
        if got["status"] != "completed":
            why = got.get("error") or f"the manager's run is {got['status']}"
            return it.case_result(kind, scratchRun=rid, status="failed", seconds=time.monotonic() - t0,
                                  output={"tasks": [], "reply": None}, calls=calls, tokens=tokens,
                                  exit="manager_failed", errors=errors + [why])
        reply = got["output"]
        try:
            force_manager.apply(m, "plan", reply)
        except ApiError as exc:
            return it.case_result(kind, scratchRun=rid, status="failed", seconds=time.monotonic() - t0,
                                  output={"tasks": [], "reply": force_manager.clip(reply, 20000)},
                                  calls=calls, tokens=tokens, exit="invalid_plan", errors=errors + [exc.message])
        return it.case_result(kind, scratchRun=rid, status="completed", seconds=time.monotonic() - t0,
                              output={"tasks": _plan(m), "reply": force_manager.clip(reply, 20000)},
                              calls=calls, tokens=tokens, exit="planned", errors=errors)
    finally:
        await st.close_scratch(s)
