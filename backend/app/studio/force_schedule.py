"""Task force scheduler: the state machine of one mission (a plain dict, see the Task Forces contract).

The caller holds the Studio write lock and persists the mission after every transition: `create` builds a mission,
`finish` records the outcome of one attempt, `action` applies a user (or manager) request and `advance` reacts to the
current state. `advance` is idempotent; it only creates attempts with `status: running` and no run id, which the
runtime then launches and drives independently, and it never waits for sibling workers.

Scheduling: a worker attempt starts for a `ready` task (every dependency accepted) on an idle worker slot
`<pool>:<n>` (n in 1..max; a task may pin one exact slot) while both the pool's and the force's concurrency allow it.
A waiting attempt keeps its slot busy. A failed worker attempt marks its task failed and asks the manager for an update
at once (`needsUpdate`), unless the force fails fast; independent tasks keep running either way. The manager runs one
attempt at a time: `plan` (no tasks yet), `update` (after failures, a user message or a replan request) and `summary`
(every task accepted or cancelled); its turns are bounded. While paused, results are recorded but nothing new starts
and no manager reply is applied until the mission resumes.

Team workflows (`force_flow`, a force of orchestration `workflow` or `hybrid`): the tasks are the stage plan of the
first batch (workflow mode materializes it at launch) and never change; every completed attempt passes its stage gate
(`force_stage`) or fails it. A failed attempt is retried automatically up to its stage's `retries`, then waits for the
user; a gate's `REWORK:` line returns the work to its rework stage and runs the stages on the way again. The manager
plans (hybrid) and summarizes only; it gets no update turns, so nothing it writes can pass a gate or skip a stage.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from ..errors import ApiError
from . import force_stage, service

ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
WORKER = re.compile(r"([A-Za-z0-9_-]{1,64}):([1-9][0-9]{0,2})")  # canonical ASCII `pool:n`, no leading zero
ACTIVE = ("running", "waiting")
OUTCOMES = ("completed", "failed", "cancelled", "waiting", "running")
DONE = ("accepted", "cancelled")
TERMINAL = ("completed", "cancelled", "failed")
ACTIONS = ("pause", "resume", "cancel", "retry", "revise", "accept", "cancelTask", "add", "message", "replan",
           "summarize")
TITLE_LIMIT = CRITERIA_LIMIT = 4000
NOTE_LIMIT = 8000
OUTPUT_LIMIT = 200_000
ERROR_LIMIT = 4000
EVENT_LIMIT = 500
NOTES_LIMIT = 100
SUMMARY_TURNS = 16  # a failed summary waits for the user's Summarize; this bounds those retries
PLANNING_ONLY = ("add", "message", "replan")  # in a team workflow, only before its plan exists
FLOW_REFUSED = ("cancelTask",)


def _manager():
    from . import force_manager
    return force_manager


def _flow():
    from . import force_flow
    return force_flow


def structured(m: dict) -> bool:
    """Whether the mission runs a team workflow (fixed stage tasks with gates) rather than a manager's free plan."""
    return force_stage.structured(_force(m))


def _done(m: dict) -> tuple[str, ...]:
    """The task states a summary waits for: in a team workflow every stage task must be accepted."""
    return ("accepted",) if structured(m) else DONE


# ====================================================================== small helpers
def _force(m: dict) -> dict:
    return m["snapshot"]["force"]


def _pools(m: dict) -> dict[str, dict]:
    return {p["id"]: p for p in _force(m).get("pools") or []}


def manager_turns(force: dict) -> int:
    """The most plan + update turns of the manager in one mission."""
    return min(64, 8 + int(force.get("maxTasks") or 1))


def _clip(text: Any, limit: int) -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit - 30] + "\n[... output truncated ...]"


def _event(m: dict, message: str) -> None:
    m.setdefault("events", []).append({"at": service.now(), "message": message})


def _trim(m: dict) -> None:
    if len(m.get("events") or []) > EVENT_LIMIT:
        m["events"] = m["events"][-EVENT_LIMIT:]
    if len(m.get("notes") or []) > NOTES_LIMIT:
        m["notes"] = m["notes"][-NOTES_LIMIT:]


def _latest(task: dict) -> dict | None:
    return task["attempts"][-1] if task.get("attempts") else None


def _active_manager(m: dict) -> dict | None:
    a = m["manager"][-1] if m.get("manager") else None
    return a if a and a["status"] in ACTIVE else None


def _active_workers(m: dict) -> list[dict]:
    return [a for t in m["tasks"] if (a := _latest(t)) and a["status"] in ACTIVE]


def _stop(a: dict | None) -> None:
    if a and a["status"] in ACTIVE:
        a["status"] = "cancelled"
        a["ended"] = service.now()


def _shown(value: Any) -> str:
    """`value` for an error message, bounded."""
    return _clip(repr(value), 80)


def _slot(m: dict, worker: Any, location: str) -> tuple[dict, int]:
    """The pool and 1-based index of the canonical worker id `worker` (`pool:1`), or a user error."""
    match = WORKER.fullmatch(worker) if isinstance(worker, str) else None
    pool = _pools(m).get(match[1]) if match else None
    if pool is None or int(match[2]) > int(pool["max"]):
        raise service.bad(f"{_shown(worker)} is not a worker of this task force (use pool:number, for example "
                          f"`{next(iter(_pools(m)), 'pool')}:1`).", location=location)
    return pool, int(match[2])


def slot_template(pool: dict, n: int) -> str:
    return (pool.get("overrides") or {}).get(str(n)) or pool["template"]


def task_target(pool: dict, value: Any, location: str) -> str | None:
    """A plan can choose a pool's target by id only. Record even an implicit single choice."""
    ids = [item["id"] for item in pool.get("targets", [])]
    if value in (None, "") and len(ids) <= 1:
        return ids[0] if ids else None
    if not isinstance(value, str) or value not in ids:
        hint = f"choose one of {', '.join(ids)}" if ids else "this pool has no repository targets"
        raise service.bad(f"{location}: {hint}.", code="invalid_target", location=location)
    return value


def _text(value: Any, location: str, limit: int, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        what = f"1 to {limit:,}" if required else f"at most {limit:,}"
        raise service.bad(f"{location} must be text of {what} characters.", location=location)
    return value.strip()


def _task(m: dict, body: dict) -> dict:
    tid = body.get("task")
    task = next((t for t in m["tasks"] if t["id"] == tid), None) if isinstance(tid, str) else None
    if task is None:
        raise service.bad(f"There is no task {_shown(tid)} in this mission.", code="unknown_task", location="task")
    return task


# ====================================================================== create / tasks
def create(mid: str, project: str, objective: str, snapshot: dict, tasks: list | None = None) -> dict:
    """A new mission: planned by the manager when `tasks` is absent or empty, otherwise the given task graph."""
    force = snapshot.get("force") if isinstance(snapshot, dict) else None
    if not isinstance(force, dict) or not force.get("pools"):
        raise service.bad("The task force snapshot has no pools.")
    if tasks is not None and not isinstance(tasks, list):
        raise service.bad("tasks must be a list.", location="tasks")
    t = service.now()
    workflow = force_stage.structured(force) and force.get("orchestration") == "workflow"
    m: dict[str, Any] = {
        "id": mid, "project": project, "objective": _text(objective, "objective", 16000), "snapshot": snapshot,
        "status": "running" if tasks or workflow else "planning", "created": t, "updated": t, "tasks": [],
        "manager": [], "events": [], "notes": [], "needsUpdate": False, "needsPlan": not (tasks or workflow),
    }
    if workflow and not tasks:
        add_tasks(m, _flow().plan(copy.deepcopy(force)))
        _event(m, f"Mission launched with the force's team workflow of {len(m['tasks'])} stage(s)")
    elif tasks:
        add_tasks(m, tasks)
        _event(m, f"Mission launched with a hand-made plan of {len(tasks)} task(s)")
    else:
        _event(m, "Mission launched; the manager is planning")
    advance(m)
    return m


def add_tasks(m: dict, specs: Any) -> None:
    """Validate task specs against the mission (ids, pools, workers, dependencies, no cycles, limits), then append."""
    if m["status"] in TERMINAL:
        raise service.bad(f"The mission is {m['status']}; no task can be added.", code="mission_closed")
    if not isinstance(specs, list) or not specs:
        raise service.bad("Give at least one task.", location="tasks")
    force = _force(m)
    flow = force_stage.stages(force)
    if flow:
        if m["tasks"]:
            raise service.bad("The tasks of a team workflow mission are its stage plan, fixed when it is planned; "
                              "no task can be added later.", code="structured_mission", location="tasks")
        specs = _flow().plan(copy.deepcopy(force), specs)  # the complete stage plan with its injected dependencies
    pools = _pools(m)
    existing = {t["id"]: t for t in m["tasks"]}
    if len(existing) + len(specs) > int(force["maxTasks"]):
        raise service.bad(f"A mission of this force has at most {force['maxTasks']} tasks "
                          f"({len(existing)} already exist).", code="too_many_tasks", location="tasks")
    new: list[dict] = []
    for i, s in enumerate(specs):
        loc = f"tasks[{i}]"
        if not isinstance(s, dict):
            raise service.bad(f"{loc} must be a task object.", location=loc)
        tid = s.get("id")
        if not isinstance(tid, str) or not ID.fullmatch(tid):
            raise service.bad(f"{loc}.id must be 1 to 64 letters, digits, '-' or '_'.", location=f"{loc}.id")
        if tid in existing or any(n["id"] == tid for n in new):
            raise service.bad(f"Task id {tid!r} is used twice.", code="duplicate_task", location=f"{loc}.id")
        title = _text(s.get("title"), f"{loc}.title", TITLE_LIMIT)
        criteria = _text(s.get("criteria"), f"{loc}.criteria", CRITERIA_LIMIT, required=False)
        pool = pools.get(s["pool"]) if isinstance(s.get("pool"), str) else None
        if pool is None:
            raise service.bad(f"Task {tid}: {_shown(s.get('pool'))} is not a pool of this force.",
                              location=f"{loc}.pool")
        task: dict[str, Any] = {"id": tid, "title": title, "pool": pool["id"], "dependsOn": [],
                                "criteria": criteria, "status": "blocked", "attempts": [], "revision": 0}
        if flow:
            stage = flow.get(s.get("stage")) if isinstance(s.get("stage"), str) else None
            if stage is None or stage["pool"] != pool["id"]:
                raise service.bad(f"Task {tid}: {_shown(s.get('stage'))} is not a stage of pool {pool['id']}.",
                                  code="unknown_stage", location=f"{loc}.stage")
            task["stage"] = stage["id"]
        target = task_target(pool, s.get("target"), f"{loc}.target")
        if target:
            task["target"] = target
        if s.get("worker") not in (None, ""):
            wpool, _ = _slot(m, s["worker"], f"{loc}.worker")
            if wpool is not pool:
                raise service.bad(f"Task {tid}: worker {s['worker']} is not in pool {pool['id']}.",
                                  location=f"{loc}.worker")
            task["worker"] = s["worker"]
        deps = s.get("dependsOn", [])
        if (not isinstance(deps, list) or len(deps) > int(force["maxTasks"])
                or not all(isinstance(d, str) and ID.fullmatch(d) for d in deps)):
            raise service.bad(f"Task {tid}: dependsOn must be a list of task ids.", location=f"{loc}.dependsOn")
        task["dependsOn"] = list(dict.fromkeys(deps))
        new.append(task)
    batch = {t["id"]: t for t in new}
    for i, t in enumerate(new):
        for d in t["dependsOn"]:
            loc = f"tasks[{i}].dependsOn"
            if d == t["id"]:
                raise service.bad(f"Task {d} cannot depend on itself.", location=loc)
            if d in existing:
                if existing[d]["status"] == "cancelled":
                    raise service.bad(f"Task {t['id']} depends on the cancelled task {d}.", location=loc)
            elif d not in batch:
                raise service.bad(f"Task {t['id']} depends on the unknown task {_shown(d)}.", location=loc)
    cycle = _cycle(batch)
    if cycle:
        raise service.bad("The tasks depend on each other in a cycle: " + " → ".join(cycle) + ".",
                          code="cycle", location="tasks")
    m["tasks"].extend(new)
    m["needsPlan"] = False
    if m.get("halted") in ("plan", "summary"):
        m.pop("halted")
    _stop_manager_phase(m, ("plan", "summary"))  # a hand-added plan replaces the running plan; new work reopens
    _refresh(m)


def _cycle(batch: dict[str, dict]) -> list[str]:
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(n: str) -> list[str]:
        state[n] = 1
        path.append(n)
        for d in batch[n]["dependsOn"]:
            if d not in batch:
                continue
            if state.get(d) == 1:
                return path[path.index(d):] + [d]
            if not state.get(d):
                found = visit(d)
                if found:
                    return found
        path.pop()
        state[n] = 2
        return []

    for n in batch:
        if not state.get(n):
            found = visit(n)
            if found:
                return found
    return []


def _stop_manager_phase(m: dict, phases: tuple[str, ...]) -> None:
    """Stop a running manager turn of `phases`, or discard its reply that is not applied yet (paused mission)."""
    a = _active_manager(m)
    if a and a.get("phase") in phases:
        _stop(a)
        _event(m, f"Stopped the manager's {a['phase']} turn")
    pending = _pending(m)
    if pending and pending.get("phase") in phases:
        _supersede(m, pending)


def _pending(m: dict) -> dict | None:
    a = m["manager"][-1] if m.get("manager") else None
    return a if a and m.get("pendingManager") == a["id"] and a["status"] == "completed" else None


def _supersede(m: dict, a: dict) -> None:
    m.pop("pendingManager", None)
    a["status"] = "superseded"
    _event(m, f"Discarded the manager's {a.get('phase')} reply: the mission changed after it was written")


# Older workflows return free text. Only route clear failure statements to the owner for review.
_NEGATIVE_REPORT = re.compile(
    r"(?:^|[.!?。！？]\s*)(?:"
    r"(?:the\s+)?(?:tests?|build|verification|checks?)\s+(?:failed|did not pass)\b"
    r"|(?:I|we)\s+(?:could not|couldn't|cannot|can't|failed to)\s+(?:complete|implement|fix|verify|run)\b"
    r"|(?:fail(?:ed)?|blocked)(?:[.:\s]|$)|(?:测试|验证|构建)(?:失败|未通过)|未能完成)"
    r"|\b[1-9]\d*\s+(?:tests?\s+)?failed\b",
    re.IGNORECASE | re.MULTILINE,
)


def _needs_review(output: str) -> bool:
    """Do not equate a completed workflow with a successful task."""
    verdicts = [line for line in map(str.strip, output.casefold().splitlines()) if line.startswith("task verdict:")]
    if verdicts and verdicts != ["task verdict: pass"]:
        return True  # includes malformed or contradictory verdicts
    return bool(_NEGATIVE_REPORT.search(output.strip()))


# ====================================================================== finish
def finish(m: dict, attempt_id: str, status: str, output: str = "", error: str = "") -> None:
    """Record the workflow status of one attempt; events of an unknown, replaced or finished attempt are ignored."""
    if status not in OUTCOMES:
        raise service.bad(f"Unknown attempt status {status!r}.")
    task, a = None, None
    if m.get("manager") and m["manager"][-1]["id"] == attempt_id:
        a = m["manager"][-1]
    else:
        task = next((t for t in m["tasks"] if t["attempts"] and t["attempts"][-1]["id"] == attempt_id), None)
        a = _latest(task) if task else None
    if a is None or a["status"] not in ACTIVE:
        return
    who = f"Task {task['id']} ({a['worker']})" if task else f"Manager {a.get('phase')} turn"
    if status in ACTIVE:
        if a["status"] != status:
            a["status"] = status
            if task:
                task["status"] = status
            _event(m, f"{who} is waiting for an answer in its run" if status == "waiting" else f"{who} continues")
        _settle(m)
        return
    a["status"] = status
    a["ended"] = service.now()
    if output:
        a["output"] = _clip(output, OUTPUT_LIMIT)
    if error:
        a["error"] = _clip(error, ERROR_LIMIT)
    if task is None:
        if status == "completed":
            m["pendingManager"] = a["id"]
        else:
            _manager_failed(m, a, a.get("error") or f"The manager's run was {status}.")
    elif status == "completed" and structured(m):
        _gate(m, task, a, who, output or "")  # the full result: a clipped copy is stored
    elif status == "completed":
        if _needs_review(output or ""):
            a["reviewRequired"] = True
        review = _force(m).get("review") or a.get("reviewRequired")
        task["status"] = "submitted" if review else "accepted"
        _event(m, f"{who} submitted a result for review" if review else f"{who} completed")
    else:
        task["status"] = "failed"
        if status == "cancelled":
            a.setdefault("error", "The run was cancelled outside the mission.")
            _event(m, f"{who} was cancelled outside the mission; retry or cancel the task")
        else:
            _event(m, f"{who} failed: {_clip(a.get('error') or 'no error message', 300)}")
            if structured(m):
                _auto_retry(m, task, a)
            elif not _force(m).get("failFast"):
                m["needsUpdate"] = True
    _settle(m)


# ====================================================================== team workflow gates
def _gate(m: dict, task: dict, a: dict, who: str, output: str) -> None:
    """Judge a completed stage attempt: accept or submit it, fail it (then retry it automatically if the stage allows),
    or return the work to the stage's rework stage."""
    force = _force(m)
    stage = force_stage.stage_of(force, task)
    verdict = force_stage.check(stage, output)
    if verdict["status"] == "rework":
        why = _rework(m, task, a, verdict["reason"])
        if not why:
            return
        a["gate"] = {**verdict, "status": "failed", "message": why}
        _fail_gate(m, task, a, f"Rework was requested ({verdict['reason']}) but cannot run: {why}.")
        _event(m, f"{who} asked for rework, which cannot run ({_clip(why, 200)}); decide on the task yourself")
        return
    a["gate"] = verdict
    if verdict["status"] == "failed":
        _fail_gate(m, task, a, verdict["message"])
        _event(m, f"{who} did not pass the gate of stage {stage.get('id')}: {_clip(verdict['message'], 300)}")
        _auto_retry(m, task, a)
        return
    if _needs_review(output):
        a["reviewRequired"] = True
    review = force.get("review") or stage.get("approval") or a.get("reviewRequired")
    task["status"] = "submitted" if review else "accepted"
    if review:
        why = " (the stage requires your approval)" if stage.get("approval") and not force.get("review") else ""
        _event(m, f"{who} passed the gate of stage {stage.get('id')} and awaits your review{why}")
    else:
        _event(m, f"{who} passed the gate of stage {stage.get('id')} and was accepted")


def _fail_gate(m: dict, task: dict, a: dict, message: str) -> None:
    a["status"] = "failed"  # its run completed; the result is kept for the trace but it did not pass
    a["error"] = _clip(message, ERROR_LIMIT)
    task["status"] = "failed"


def _auto_retry(m: dict, task: dict, a: dict) -> None:
    """Run a failed stage attempt again while its stage's automatic retries and the force's attempts last; then the
    task waits for the user (or ends a fail-fast mission)."""
    limit = int(force_stage.stage_of(_force(m), task).get("retries") or 0)
    used = sum(1 for x in task["attempts"] if x.get("autoRetry"))
    if used < limit and len(task["attempts"]) < int(_force(m)["maxAttempts"]):
        a["autoRetry"] = True
        task["status"] = "blocked"
        _revised(task)
        _refresh(m)
        _event(m, f"Task {task['id']} will be retried automatically (retry {used + 1} of {limit})")
        return
    _event(m, f"Task {task['id']} needs your decision"
              + (f" after {used} automatic retr{'y' if used == 1 else 'ies'}" if limit else "")
              + ": retry or revise it, or cancel the mission")


def _rework(m: dict, gate: dict, a: dict, reason: str) -> str:
    """Return the work of the gate task to its rework stage: every task from there through the gate runs again in
    order. '' when done, else why it cannot run (the caller fails the gate)."""
    chain, why = force_stage.rework_chain(_force(m), m["tasks"], gate)
    if why:
        return why
    limit = int(_force(m)["maxAttempts"])
    spent = [t["id"] for t in chain if len(t["attempts"]) >= limit]
    if spent:
        return f"{', '.join(spent)} already used all {limit} attempts"
    start = chain[0]
    for t in chain:
        if t is not gate:
            latest = _latest(t)
            if latest:
                latest["reworkedBy"] = a["id"]
        t["status"] = "blocked"
        _revised(t)
    start["feedback"] = _clip(f"Stage {gate.get('stage')} (task {gate['id']}) returned this work for rework: "
                              f"{reason}\n\nIts result:\n{_clip(a.get('output') or '', 4000)}", NOTE_LIMIT)
    a["gate"] = {"status": "rework", "reason": reason, "stage": start.get("stage"), "tasks": [t["id"] for t in chain]}
    _refresh(m)
    _event(m, f"Task {gate['id']} returned the work to stage {start.get('stage')}: {_clip(reason, 200)}; "
              + ", ".join(t["id"] for t in chain) + " run again")
    return ""


def _manager_failed(m: dict, a: dict, message: str) -> None:
    phase = a.get("phase")
    if phase in ("plan", "update", "summary"):
        m["halted"] = phase  # the user decides before the mission goes on to a summary
    m["error"] = _clip(message, ERROR_LIMIT)
    what = {"plan": "planning", "update": "update", "summary": "summary"}.get(phase, "turn")
    hint = {"plan": " Replan, or add tasks by hand.", "summary": " Use Summarize to try again.",
            "update": " Decide on the tasks yourself, send the manager a message, or use Summarize when "
                      "every task is accepted or cancelled."}.get(phase, "")
    _event(m, f"Manager {what} failed: {_clip(message, 300)}.{hint}")


# ====================================================================== advance
def advance(m: dict) -> None:
    """React to the mission state: apply a manager reply, fail fast, start manager / worker attempts, summarize."""
    if m["status"] in TERMINAL or m["status"] == "paused":
        return
    _apply_pending(m)
    if m["status"] in TERMINAL:
        _trim(m)
        return
    force = _force(m)
    if force.get("failFast"):
        failed = next((t for t in m["tasks"] if t["status"] == "failed"), None)
        if failed:
            _fail_fast(m, failed)
            _trim(m)
            return
    _refresh(m)
    _staff(m)  # before a manager turn, so its prompt and `reviewed` board show the attempts just started
    _manager_turn(m)
    _summary_turn(m)
    _settle(m)
    _trim(m)


def _apply_pending(m: dict) -> None:
    aid = m.pop("pendingManager", None)
    a = m["manager"][-1] if m.get("manager") else None
    if not aid or a is None or a["id"] != aid or a["status"] != "completed":
        return
    phase = a.get("phase")
    if ((phase == "plan" and (not m.get("needsPlan") or m["tasks"]))
            or (phase == "update" and structured(m))
            or (phase == "summary" and (m.get("needsUpdate") or m.get("halted")
                                        or any(t["status"] not in _done(m) for t in m["tasks"])))):
        _supersede(m, a)
        return
    work = copy.deepcopy(m)
    try:
        _manager().apply(work, phase, a.get("output") or "")
    except Exception as e:  # a bad reply (or a manager bug) must not wedge the mission
        message = e.message if isinstance(e, ApiError) else f"The manager's reply could not be applied ({e})."
        a["status"] = "rejected"
        a["error"] = _clip(message, ERROR_LIMIT)
        _manager_failed(m, a, message)
        return
    m.clear()
    m.update(work)
    m.pop("error", None)
    if m.get("halted") == "update":
        m.pop("halted")
    if phase == "plan":
        m["needsPlan"] = False
        m.pop("halted", None)
    if phase == "summary":
        m["status"] = "completed"
        m.pop("halted", None)
        _event(m, "Mission completed")
    elif m["status"] not in TERMINAL:
        m["status"] = "running"


def _fail_fast(m: dict, failed: dict) -> None:
    for t in m["tasks"]:
        _stop(_latest(t))
        if t["status"] not in ("accepted", "failed", "cancelled"):
            t["status"] = "cancelled"
    _stop(_active_manager(m))
    m["needsUpdate"] = False
    m.pop("pendingManager", None)
    err = (_latest(failed) or {}).get("error") or "no error message"
    m["status"] = "failed"
    m["error"] = _clip(f"Task {failed['id']} failed and the force fails fast: {err}", ERROR_LIMIT)
    _event(m, f"Mission failed: task {failed['id']} failed and the force fails fast; other work was stopped")


def _refresh(m: dict) -> None:
    status = {t["id"]: t["status"] for t in m["tasks"]}
    for t in m["tasks"]:
        if t["status"] in ("blocked", "ready"):
            t["status"] = "ready" if all(status.get(d) == "accepted" for d in t["dependsOn"]) else "blocked"


def _start_manager(m: dict, phase: str) -> None:
    try:
        prompt = _manager().prompt(m, phase)
    except Exception as e:
        message = e.message if isinstance(e, ApiError) else f"The manager prompt could not be built ({e})."
        _manager_failed(m, {"phase": phase}, message)
        return
    a = {"id": service.new_id(), "worker": "manager", "template": _force(m)["manager"], "status": "running",
         "started": service.now(), "phase": phase, "prompt": prompt}
    if phase == "update":  # the board the manager saw, so its reply can be checked against later changes
        a["reviewed"] = {t["id"]: [t["status"], (_latest(t) or {}).get("id"), t.get("revision", 0)]
                         for t in m["tasks"]}
    m["manager"].append(a)
    _event(m, {"plan": "Manager is planning the tasks", "update": "Manager is reviewing the mission",
               "summary": "Manager is writing the final summary"}[phase])


def _manager_turn(m: dict) -> None:
    if _active_manager(m) or m.get("pendingManager"):
        return
    phase = None
    if m.get("needsPlan"):
        if m["tasks"]:
            m["needsPlan"] = False
        elif m.get("halted") != "plan":
            phase = "plan"
    if phase is None and m.get("needsUpdate") and not m.get("needsPlan"):
        if structured(m):  # the stage plan is fixed: the user decides on failures, never the manager
            m["needsUpdate"] = False
            return
        phase = "update"
    if phase is None:
        return
    m["needsUpdate"] = False
    limit = manager_turns(_force(m))
    if sum(1 for a in m["manager"] if a.get("phase") in ("plan", "update")) >= limit:
        if phase == "plan":
            m["halted"] = "plan"
        m["error"] = f"The manager used all {limit} planning and update turns of this mission."
        _event(m, m["error"] + " Handle the outstanding tasks yourself.")
        return
    _start_manager(m, phase)


def _staff(m: dict) -> None:
    force = _force(m)
    pools = _pools(m)
    active = _active_workers(m)
    busy = {a["worker"] for a in active}
    per_pool: dict[str, int] = {}
    for w in busy:
        per_pool[w.rpartition(":")[0]] = per_pool.get(w.rpartition(":")[0], 0) + 1
    total = len(active)
    for t in m["tasks"]:
        if total >= int(force["concurrency"]):
            return
        if t["status"] != "ready":
            continue
        pool = pools[t["pool"]]
        if per_pool.get(pool["id"], 0) >= int(pool["concurrency"]):
            continue
        if len(t["attempts"]) >= int(force["maxAttempts"]):
            t["status"] = "failed"
            _event(m, f"Task {t['id']} used all {force['maxAttempts']} attempts")
            continue
        worker = _pick(pool, t, busy)
        if worker is None:
            continue
        n = int(worker.rpartition(":")[2])
        a: dict[str, Any] = {"id": service.new_id(), "worker": worker, "template": slot_template(pool, n),
                             "status": "running", "started": service.now(), "phase": "work"}
        if t.get("feedback"):
            a["feedback"] = t["feedback"]
        t["attempts"].append(a)
        t["status"] = "running"
        busy.add(worker)
        per_pool[pool["id"]] = per_pool.get(pool["id"], 0) + 1
        total += 1
        n_try = len(t["attempts"])
        _event(m, f"Task {t['id']} assigned to {worker}" + (f" (attempt {n_try})" if n_try > 1 else ""))


def _pick(pool: dict, task: dict, busy: set[str]) -> str | None:
    """The pinned worker, else the previous worker of the task, else the lowest idle slot of the pool."""
    if task.get("worker"):
        return None if task["worker"] in busy else task["worker"]
    prev = _latest(task)
    if prev and prev["worker"].rpartition(":")[0] == pool["id"] and prev["worker"] not in busy:
        return prev["worker"]
    for n in range(1, int(pool["max"]) + 1):
        w = f"{pool['id']}:{n}"
        if w not in busy:
            return w
    return None


def _summary_turn(m: dict) -> None:
    if (m.get("needsPlan") or m.get("needsUpdate") or m.get("halted") or m.get("pendingManager")
            or _active_manager(m) or any(t["status"] not in _done(m) for t in m["tasks"])):
        return
    if sum(1 for a in m["manager"] if a.get("phase") == "summary") >= SUMMARY_TURNS:
        m["halted"] = "summary"
        m["error"] = f"The manager already tried {SUMMARY_TURNS} summaries; cancel the mission."
        _event(m, m["error"])
        return
    _start_manager(m, "summary")


def _settle(m: dict) -> None:
    """Derive the visible mission status from its state (paused and finished missions keep theirs)."""
    if m["status"] in TERMINAL or m["status"] == "paused":
        return
    mgr = _active_manager(m)
    pending = _pending(m)
    handling = m.get("needsUpdate") or any(a and a.get("phase") == "update" for a in (mgr, pending))
    workers = _active_workers(m)
    if (mgr and mgr["status"] == "waiting") or any(a["status"] == "waiting" for a in workers):
        status = "attention"
    elif mgr and mgr.get("phase") == "summary":
        status = "summarizing"
    elif m.get("needsPlan") and not m["tasks"]:
        status = "attention" if m.get("halted") == "plan" else "planning"
    elif m.get("halted"):
        status = "attention"
    elif any(t["status"] == "failed" for t in m["tasks"]) and not handling:
        status = "attention"
    elif (not workers and not mgr and not pending and not handling
          and not any(t["status"] == "ready" for t in m["tasks"])
          and any(t["status"] not in DONE for t in m["tasks"])):
        status = "attention"  # stalled: submissions to review, or tasks blocked by a cancelled dependency
    else:
        status = "running"
    m["status"] = status


# ====================================================================== actions
def action(m: dict, body: Any) -> None:
    """Apply one user or manager request; invalid requests raise a user error and leave the mission unchanged."""
    if not isinstance(body, dict):
        raise service.bad("An action must be an object.")
    kind = body.get("action")
    if kind not in ACTIONS:
        raise service.bad(f"Unknown action {kind!r}; use one of " + ", ".join(ACTIONS) + ".",
                          code="bad_action", location="action")
    note = body.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > NOTE_LIMIT):
        raise service.bad(f"note must be text of at most {NOTE_LIMIT:,} characters.", location="note")
    if body.get("worker") is not None and not isinstance(body["worker"], str):
        raise service.bad("worker must be a worker id or '' for any worker.", location="worker")
    status = m["status"]
    if status in TERMINAL:
        if kind == "cancel" and status == "cancelled":
            return
        raise service.bad(f"The mission is {status}; it cannot change any more.", code="mission_closed")
    if structured(m) and (kind in FLOW_REFUSED or (kind in PLANNING_ONLY and m["tasks"])):
        raise service.bad(f"A team workflow mission runs every stage of its fixed plan, so {kind} is not "
                          "available; retry, revise or approve its tasks, or cancel the mission.",
                          code="structured_mission", location="action")
    if structured(m) and kind in ("message", "replan") and (_active_manager(m) or _pending(m)):
        # the plan turn in progress already has its prompt, and a team workflow gets no later update turn
        raise service.bad(f"The manager is planning this team workflow, so {kind} cannot reach it; wait for its "
                          "plan, or add a plan by hand.", code="planning_in_progress", location="action")
    if "expectedAttempt" in body:
        _expect(m, body)
    _HANDLERS[kind](m, body)
    _settle(m)
    _trim(m)


def _expect(m: dict, body: dict) -> None:
    """Refuse a decision made on an attempt that is no longer the task's latest one (a stale page)."""
    expected = body["expectedAttempt"]
    if expected is not None and not isinstance(expected, str):
        raise service.bad("expectedAttempt must be an attempt id.", location="expectedAttempt")
    t = _task(m, body)
    current = (_latest(t) or {}).get("id")
    if current != expected:
        raise service.conflict(f"Task {t['id']} has a newer attempt than the one you reviewed; reload and decide "
                               "again.", code="stale_attempt", task=t["id"], latest=current)


def _pause(m: dict, body: dict) -> None:
    if m["status"] != "paused":
        m["status"] = "paused"
        _event(m, "Mission paused; running attempts finish, nothing new starts")


def _resume(m: dict, body: dict) -> None:
    if m["status"] == "paused":
        m["status"] = "running"
        _event(m, "Mission resumed")


def _cancel(m: dict, body: dict) -> None:
    for t in m["tasks"]:
        _stop(_latest(t))
        if t["status"] not in ("accepted", "failed", "cancelled"):
            t["status"] = "cancelled"
    _stop(_active_manager(m))
    m["needsUpdate"] = False
    m.pop("pendingManager", None)
    m["status"] = "cancelled"
    _event(m, "Mission cancelled" + (f": {body['note'].strip()}" if (body.get("note") or "").strip() else ""))


def _revised(t: dict) -> None:
    """Count a decision on `t` (retry, revise, accept, cancel), so a manager reply written before it is detected."""
    t["revision"] = t.get("revision", 0) + 1


def _attempts_left(m: dict, t: dict) -> None:
    limit = int(_force(m)["maxAttempts"])
    if len(t["attempts"]) >= limit:
        hint = ("its stage plan is fixed, so cancel the mission if the stage cannot be done" if structured(m)
                else "add a new task instead")
        raise service.bad(f"Task {t['id']} already used all {limit} attempts; {hint}.",
                          code="attempts_exhausted", location="task")


def _assign(m: dict, t: dict, body: dict) -> None:
    worker = body.get("worker")
    if worker is None:
        return
    if structured(m):
        if worker == (t.get("worker") or ""):
            return  # unchanged
        if t.get("worker"):
            raise service.bad(f"Task {t['id']} always runs on {t['worker']}; its worker cannot change.",
                              code="pinned_worker", location="worker")
        pool, _ = _slot(m, worker, "worker")
        if pool["id"] != t["pool"]:
            raise service.bad(f"Task {t['id']} belongs to its stage's pool {t['pool']}; choose a worker of that pool.",
                              code="stage_pool", location="worker")
        t["worker"] = worker
        return
    if worker == "":
        t.pop("worker", None)
        return
    pool, _ = _slot(m, worker, "worker")
    if pool["id"] != t["pool"] and (t.get("target") or pool.get("targets")):
        raise service.bad("A retry cannot change the task's repository. Choose a worker in the same pool "
                          "or add a new task.", location="worker")
    t["pool"] = pool["id"]
    t["worker"] = worker


def _reopen(m: dict, t: dict, body: dict, verb: str) -> None:
    _attempts_left(m, t)
    _assign(m, t, body)
    note = (body.get("note") or "").strip()
    if note:
        t["feedback"] = note
    t["status"] = "blocked"
    _revised(t)
    if m.get("halted") == "summary":
        m.pop("halted")
    _stop_manager_phase(m, ("summary",))
    _refresh(m)
    _event(m, f"Task {t['id']} {verb}" + (f" on {t['worker']}" if t.get("worker") else "")
           + (f": {_clip(note, 200)}" if note else ""))


def _retry(m: dict, body: dict) -> None:
    t = _task(m, body)
    if t["status"] in ("blocked", "ready", "running", "waiting"):
        return  # already pending: nothing to retry
    if t["status"] not in ("failed", "cancelled"):
        raise service.bad(f"Task {t['id']} is {t['status']}; only a failed or cancelled task can be retried "
                          "(use revise to ask for changes).", code="bad_state", location="task")
    _reopen(m, t, body, "will be retried")


def _revise(m: dict, body: dict) -> None:
    t = _task(m, body)
    if not (body.get("note") or "").strip():
        raise service.bad("Say what the worker should change.", location="note")
    if t["status"] not in ("submitted", "accepted", "failed"):
        raise service.bad(f"Task {t['id']} is {t['status']}; only a submitted, accepted or failed task can be "
                          "revised.", code="bad_state", location="task")
    if structured(m):  # a later round after a rework may follow earlier attempts: only current use counts
        used = [d["id"] for d in m["tasks"] if t["id"] in d["dependsOn"] and d["status"] not in ("blocked", "ready")]
        if used:
            raise service.bad(f"Task {t['id']} was already used by " + ", ".join(used)
                              + "; decide on those tasks first.", code="bad_state", location="task")
    elif t["status"] == "accepted":
        used = [d["id"] for d in m["tasks"] if t["id"] in d["dependsOn"] and d["attempts"]]
        if used:
            raise service.bad(f"Task {t['id']} was already used by " + ", ".join(used)
                              + "; add a new task for the change instead.", code="bad_state", location="task")
    revised = _latest(t)
    _reopen(m, t, body, "sent back for revision")
    revised["revisionNote"] = body["note"].strip()


def _accept(m: dict, body: dict) -> None:
    t = _task(m, body)
    if t["status"] == "accepted":
        return
    if t["status"] != "submitted":
        raise service.bad(f"Task {t['id']} is {t['status']}; only a submitted result can be accepted.",
                          code="bad_state", location="task")
    t["status"] = "accepted"
    _revised(t)
    _refresh(m)
    _event(m, f"Task {t['id']} accepted")


def _cancel_task(m: dict, body: dict) -> None:
    t = _task(m, body)
    if t["status"] == "cancelled":
        return
    if t["status"] == "accepted":
        raise service.bad(f"Task {t['id']} is already accepted.", code="bad_state", location="task")
    _stop(_latest(t))
    t["status"] = "cancelled"
    _revised(t)
    waiting = [d["id"] for d in m["tasks"] if t["id"] in d["dependsOn"] and d["status"] == "blocked"]
    _event(m, f"Task {t['id']} cancelled" + (f"; {', '.join(waiting)} can no longer start" if waiting else ""))


def _add(m: dict, body: dict) -> None:
    tasks = body.get("tasks")
    add_tasks(m, tasks)
    _event(m, f"Added {len(tasks)} task(s) by hand")


def _remember(m: dict, body: dict, required: bool) -> str:
    note = (body.get("note") or "").strip()
    if required and not note:
        raise service.bad("Write the message for the manager.", location="note")
    if note:
        m.setdefault("notes", []).append(note)
    return note


def _ask_manager(m: dict) -> None:
    """Request an update turn; while planning it waits for the plan (a plan not started yet sees the notes and
    clears the request)."""
    m.pop("halted", None)
    _stop_manager_phase(m, ("summary",))
    m["needsUpdate"] = True


def _message(m: dict, body: dict) -> None:
    note = _remember(m, body, True)
    _ask_manager(m)
    _event(m, f"Message to the manager: {_clip(note, 200)}")


def _replan(m: dict, body: dict) -> None:
    note = _remember(m, body, False)
    _ask_manager(m)
    _event(m, "Replanning requested" + (f": {_clip(note, 200)}" if note else ""))


def _summarize(m: dict, body: dict) -> None:
    if m.get("needsPlan"):
        raise service.bad("There is no plan to summarize yet.", code="bad_state")
    open_ = [t["id"] for t in m["tasks"] if t["status"] not in _done(m)]
    if open_:
        what = ("Every stage task must be accepted first" if structured(m)
                else "Accept or cancel the outstanding tasks first")
        raise service.bad(f"{what}: " + ", ".join(open_) + ".", code="bad_state")
    mgr = _active_manager(m)
    if mgr and mgr.get("phase") == "summary":
        return
    m.pop("halted", None)
    m["needsUpdate"] = False
    _remember(m, body, False)
    _event(m, "Summary requested")


_HANDLERS = {"pause": _pause, "resume": _resume, "cancel": _cancel, "retry": _retry, "revise": _revise,
             "accept": _accept, "cancelTask": _cancel_task, "add": _add, "message": _message, "replan": _replan,
             "summarize": _summarize}
