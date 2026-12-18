"""Task force team workflows: a force's `orchestration` and `stages`, and the structured plans they allow.

`orchestration` is `manager` (the default, when absent: the manager plans freely, legacy behaviour), `workflow` (one
task per stage, materialized on launch without a manager turn) or `hybrid` (the manager or the user plans one or more
tasks per stage). A stage {id, title, pool, dependsOn, criteria, target?, worker?, input?, output?, evidence?,
approval?, retries, rework?} is a mandatory step: its dependencies are all-of, stages without any start in parallel.

`rework` names an ancestor stage a failed gate returns work to. Every stage between the two is invalidated and run
again, so the segment from the rework stage through the gate must be a chain (each pair ordered, nothing parallel)
whose stages, the gate apart, have no dependents outside it: a rework never touches work that may already run.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .service import bad

MODES = ("manager", "workflow", "hybrid")
STRUCTURED = ("workflow", "hybrid")
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
WORKER = re.compile(r"([A-Za-z0-9_-]{1,64}):([1-9][0-9]{0,2})")
MAX_STAGES, TITLE_LIMIT, CRITERIA_LIMIT, ARTIFACT_LIMIT = 32, 4000, 4000, 1000
ARTIFACTS = ("input", "output", "evidence")
STAGE_KEYS = {"id", "title", "pool", "dependsOn", "criteria", "target", "worker", *ARTIFACTS, "approval", "retries",
              "rework"}
SPEC_KEYS = {"id", "title", "pool", "dependsOn", "criteria", "target", "worker", "stage"}


def structured(force: Any) -> bool:
    """Whether `force` runs a team workflow (`workflow` or `hybrid`) rather than a freely planning manager."""
    return isinstance(force, dict) and force.get("orchestration") in STRUCTURED and bool(force.get("stages"))


# ====================================================================== helpers
def _text(v: Any, where: str, limit: int, required: bool = True) -> str:
    if v is None and not required:
        return ""
    if not isinstance(v, str) or len(v) > limit or (required and not v.strip()):
        what = f"1 to {limit}" if required else f"up to {limit}"
        raise bad(f"{where} is text of {what} characters", location=where)
    return v.strip()


def _id(v: Any, where: str) -> str:
    if not (isinstance(v, str) and ID.fullmatch(v)):
        raise bad(f"{where} is 1-64 letters, digits, '-' or '_'", "invalid_id", location=where)
    return v


def _ids(v: Any, where: str, limit: int) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > limit or not all(isinstance(d, str) and ID.fullmatch(d) for d in v):
        raise bad(f"{where} is a list of ids", location=where)
    return list(dict.fromkeys(v))


def _cycle(graph: dict[str, list[str]]) -> list[str]:
    """A cycle of `graph` (node -> dependencies, iterative depth-first search), or []."""
    state: dict[str, int] = {}
    for root in graph:
        if state.get(root):
            continue
        path, stack = [root], [iter(graph[root])]
        state[root] = 1
        while stack:
            nxt = next((d for d in stack[-1] if d in graph and state.get(d) != 2), None)
            if nxt is None:
                state[path.pop()] = 2
                stack.pop()
            elif state.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            else:
                state[nxt] = 1
                path.append(nxt)
                stack.append(iter(graph[nxt]))
    return []


def _ancestors(graph: dict[str, list[str]], node: str) -> set[str]:
    seen: set[str] = set()
    todo = list(graph[node])
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(graph[n])
    return seen


def segment(stages: list[dict], gate: str) -> list[str]:
    """The stage ids a failed `gate` invalidates through its `rework` stage, in run order (rework stage first)."""
    graph = {s["id"]: s["dependsOn"] for s in stages}
    by_id = {s["id"]: s for s in stages}
    start = by_id[gate].get("rework")
    if not start:
        return []
    between = [s["id"] for s in stages if s["id"] in _ancestors(graph, gate) and start in _ancestors(graph, s["id"])]
    chain = [start, *between, gate]
    rank = {sid: len(_ancestors(graph, sid)) for sid in chain}
    return sorted(chain, key=lambda sid: rank[sid])


# ====================================================================== force validation
def validate(force: dict, at: str) -> None:
    """Normalize the raw `orchestration` and `stages` of `force`, whose pools and limits are already normalized, in
    place. A manager force keeps neither key (as a legacy force). Raises service.bad."""
    mode = force.pop("orchestration", "manager")  # absent only: an explicit null is refused, not taken for manager
    raw = force.pop("stages", None)
    if not isinstance(mode, str) or mode not in MODES:
        raise bad(f"{at}.orchestration is one of {', '.join(MODES)}", "invalid_orchestration",
                  location=f"{at}.orchestration")
    if mode == "manager":
        return
    most = min(MAX_STAGES, int(force["maxTasks"]))
    if not isinstance(raw, list) or not 1 <= len(raw) <= most:
        raise bad(f"{at}.stages is a list of 1 to {most} stages (at most {MAX_STAGES} and the force's task limit)",
                  "invalid_stages", location=f"{at}.stages")
    pools = {p["id"]: p for p in force["pools"]}
    stages = [_stage(s, f"{at}.stages.{i}", mode, pools, int(force["maxAttempts"]), len(raw))
              for i, s in enumerate(raw)]
    index = {s["id"]: i for i, s in enumerate(stages)}
    if len(index) != len(stages):
        raise bad("stage ids are unique within a force", "duplicate_id", location=f"{at}.stages")
    for i, s in enumerate(stages):
        for d in s["dependsOn"]:
            if d == s["id"]:
                raise bad(f"stage {d} cannot depend on itself", "cycle", location=f"{at}.stages.{i}.dependsOn")
            if d not in index:
                raise bad(f"stage {s['id']} depends on the unknown stage {d}", "unknown_stage",
                          location=f"{at}.stages.{i}.dependsOn")
    graph = {s["id"]: s["dependsOn"] for s in stages}
    cycle = _cycle(graph)
    if cycle:
        raise bad("the stages depend on each other in a cycle: " + " → ".join(cycle), "cycle",
                  location=f"{at}.stages")
    for i, s in enumerate(stages):
        if s.get("rework") is not None:
            _check_rework(stages, graph, s, f"{at}.stages.{i}.rework")
    force["orchestration"] = mode
    force["stages"] = stages


def _stage(s: Any, at: str, mode: str, pools: dict[str, dict], attempts: int, count: int) -> dict[str, Any]:
    if not isinstance(s, dict):
        raise bad(f"{at} is an object", location=at)
    extra = sorted(set(s) - STAGE_KEYS)
    if extra:
        raise bad(f"{at} has no field {', '.join(map(str, extra))}", location=at)
    out: dict[str, Any] = {"id": _id(s.get("id"), f"{at}.id"),
                           "title": _text(s.get("title"), f"{at}.title", TITLE_LIMIT)}
    pool = pools.get(s.get("pool")) if isinstance(s.get("pool"), str) else None
    if pool is None:
        raise bad(f"{at}.pool is a pool of this force", "unknown_pool", location=f"{at}.pool")
    out["pool"] = pool["id"]
    out["dependsOn"] = _ids(s.get("dependsOn"), f"{at}.dependsOn", count)
    out["criteria"] = _text(s.get("criteria"), f"{at}.criteria", CRITERIA_LIMIT, required=False)
    ids = [t["id"] for t in pool.get("targets") or []]
    target = s.get("target")
    if target in (None, ""):
        if len(ids) == 1:
            out["target"] = ids[0]
        elif len(ids) > 1 and mode == "workflow":
            raise bad(f"{at}.target is required: pool {pool['id']} has several repository targets "
                      f"({', '.join(ids)})", "invalid_target", location=f"{at}.target")
    elif isinstance(target, str) and target in ids:
        out["target"] = target
    else:
        hint = f"one of {', '.join(ids)}" if ids else f"omitted: pool {pool['id']} has no repository targets"
        raise bad(f"{at}.target is {hint}", "invalid_target", location=f"{at}.target")
    worker = s.get("worker")
    if worker not in (None, ""):
        match = WORKER.fullmatch(worker) if isinstance(worker, str) else None
        if not match or match[1] != pool["id"] or int(match[2]) > int(pool["max"]):
            raise bad(f"{at}.worker is a worker of pool {pool['id']} ({pool['id']}:1..{pool['id']}:{pool['max']})",
                      "invalid_worker", location=f"{at}.worker")
        out["worker"] = worker
    for k in ARTIFACTS:
        text = _text(s.get(k), f"{at}.{k}", ARTIFACT_LIMIT, required=False)
        if text:
            out[k] = text
    approval = s.get("approval", False)
    if not isinstance(approval, bool):
        raise bad(f"{at}.approval is true or false", location=f"{at}.approval")
    if approval:
        out["approval"] = True
    retries = s.get("retries", 0)
    if type(retries) is not int or not 0 <= retries <= attempts - 1:
        raise bad(f"{at}.retries is a whole number 0..{attempts - 1} (fewer than the force's attempts)",
                  "invalid_retries", location=f"{at}.retries")
    out["retries"] = retries
    if s.get("rework") not in (None, ""):
        out["rework"] = _id(s["rework"], f"{at}.rework")
    return out


def _check_rework(stages: list[dict], graph: dict[str, list[str]], gate: dict, where: str) -> None:
    start = gate["rework"]
    if start not in graph or start not in _ancestors(graph, gate["id"]):
        raise bad(f"stage {gate['id']} can return work only to a stage it depends on, directly or not",
                  "rework_not_ancestor", location=where)
    chain = segment(stages, gate["id"])
    inside = set(chain)
    for a, b in zip(chain, chain[1:]):
        if a not in _ancestors(graph, b):
            raise bad(f"stage {gate['id']} returns work to {start}, but {a} and {b} run in parallel between them; "
                      "a rework covers a linear sequence of stages only", "rework_unsafe", location=where)
    for s in stages:
        if s["id"] in inside:
            continue
        leaked = [d for d in s["dependsOn"] if d in inside and d != gate["id"]]
        if leaked:
            raise bad(f"stage {gate['id']} returns work to {start}, but stage {s['id']} also depends on "
                      f"{', '.join(leaked)} and may already run; a rework covers a linear sequence of stages only",
                      "rework_unsafe", location=where)


# ====================================================================== plans
def plan(force: dict, specs: list | None = None) -> list[dict]:
    """The normalized task specs of a structured mission: in workflow mode one task per stage (`specs`, when given,
    must be exactly that plan); in hybrid mode `specs`, a complete plan with 1+ tasks per stage, each task getting
    a dependency on every task of each stage its stage directly depends on. Idempotent. Raises service.bad."""
    if not structured(force):
        return copy.deepcopy(list(specs or []))
    if specs is not None and not isinstance(specs, list):
        raise bad("tasks must be a list.", location="tasks")
    stages = force["stages"]
    if force["orchestration"] == "workflow":
        expected = [_materialized(s) for s in stages]
        if specs:
            _same(expected, specs)
        return expected
    if not specs:
        raise bad("A hybrid team workflow needs a plan with tasks for every stage (or the manager plans it).",
                  "plan_required", location="tasks")
    return _hybrid(force, specs)


def _materialized(s: dict) -> dict[str, Any]:
    out = {"id": s["id"], "title": s["title"], "pool": s["pool"], "dependsOn": list(s["dependsOn"]),
           "criteria": s["criteria"], "stage": s["id"]}
    for k in ("target", "worker"):
        if s.get(k):
            out[k] = s[k]
    return out


def _same(expected: list[dict], specs: list) -> None:
    by_id = {e["id"]: e for e in expected}
    seen: set[str] = set()
    for i, s in enumerate(specs):
        loc = f"tasks[{i}]"
        if not isinstance(s, dict):
            raise bad(f"{loc} must be a task object.", location=loc)
        e = by_id.get(s.get("id")) if isinstance(s.get("id"), str) else None
        if e is None or e["id"] in seen:
            raise bad(f"{loc}: a workflow mission runs exactly one task per stage, with the stage's id "
                      f"({', '.join(by_id)}); its plan cannot be changed.", "plan_override", location=f"{loc}.id")
        seen.add(e["id"])

        if not all(isinstance(k, str) for k in s) or set(s) - SPEC_KEYS:
            raise bad(f"Task {e['id']} has only the fields of a task.", "plan_override", location=loc)

        def given(key: str, default: Any) -> Any:  # only an absent (missing or null) value takes the stage's
            v = s.get(key)
            if v is None:
                return default
            if not (isinstance(v, str) and (WORKER if key == "worker" else ID).fullmatch(v)):
                raise bad(f"Task {e['id']}: {key} is an id of the force.", "plan_override", location=f"{loc}.{key}")
            return v

        got = {"id": e["id"], "stage": given("stage", e["id"]), "pool": given("pool", e["pool"]),
               "title": _text(s.get("title"), f"{loc}.title", TITLE_LIMIT),
               "criteria": _text(s.get("criteria"), f"{loc}.criteria", CRITERIA_LIMIT, required=False),
               "dependsOn": sorted(_ids(s.get("dependsOn"), f"{loc}.dependsOn", len(expected))),
               "target": given("target", e.get("target")), "worker": given("worker", e.get("worker"))}
        want = {**{k: e.get(k) for k in got}, "dependsOn": sorted(e["dependsOn"])}
        if got != want:
            raise bad(f"Task {e['id']} differs from its stage; a workflow mission runs the stages as the force "
                      "defines them.", "plan_override", location=loc)
    if seen != set(by_id):
        raise bad("A workflow mission runs every stage; missing: " + ", ".join(i for i in by_id if i not in seen),
                  "plan_override", location="tasks")


def _hybrid(force: dict, specs: list) -> list[dict]:
    stages = {s["id"]: s for s in force["stages"]}
    graph = {sid: s["dependsOn"] for sid, s in stages.items()}
    upstream = {sid: _ancestors(graph, sid) for sid in stages}
    pools = {p["id"]: p for p in force["pools"]}
    if len(specs) > int(force["maxTasks"]):
        raise bad(f"A mission of this force has at most {force['maxTasks']} tasks.", "too_many_tasks",
                  location="tasks")
    out: list[dict] = []
    for i, s in enumerate(specs):
        loc = f"tasks[{i}]"
        if not isinstance(s, dict):
            raise bad(f"{loc} must be a task object.", location=loc)
        extra = sorted(map(str, set(s) - SPEC_KEYS))
        if extra:
            raise bad(f"{loc} has no field {', '.join(extra)}.", location=loc)
        tid = s.get("id")
        if not isinstance(tid, str) or not ID.fullmatch(tid):
            raise bad(f"{loc}.id must be 1 to 64 letters, digits, '-' or '_'.", "invalid_id", location=f"{loc}.id")
        if any(t["id"] == tid for t in out):
            raise bad(f"Task id {tid!r} is used twice.", "duplicate_task", location=f"{loc}.id")
        stage = stages.get(s.get("stage")) if isinstance(s.get("stage"), str) else None
        if stage is None:
            raise bad(f"Task {tid}: stage must be one of {', '.join(stages)}.", "unknown_stage",
                      location=f"{loc}.stage")
        pool = pools[stage["pool"]]
        if s.get("pool") not in (None, "", pool["id"]):
            raise bad(f"Task {tid}: stage {stage['id']} runs in pool {pool['id']}.", "stage_pool",
                      location=f"{loc}.pool")
        task: dict[str, Any] = {"id": tid, "title": _text(s.get("title"), f"{loc}.title", TITLE_LIMIT),
                                "pool": pool["id"],
                                "dependsOn": _ids(s.get("dependsOn"), f"{loc}.dependsOn", int(force["maxTasks"])),
                                "criteria": _text(s.get("criteria"), f"{loc}.criteria", CRITERIA_LIMIT,
                                                  required=False) or stage["criteria"],
                                "stage": stage["id"]}
        target = _fixed(s, stage, "target", loc, tid)
        if target is None:
            ids = [t["id"] for t in pool.get("targets") or []]
            given = s.get("target")
            if given in (None, "") and len(ids) <= 1:
                target = ids[0] if ids else None
            elif isinstance(given, str) and given in ids:
                target = given
            else:
                hint = f"choose one of {', '.join(ids)}" if ids else "this pool has no repository targets"
                raise bad(f"{loc}.target: {hint}.", "invalid_target", location=f"{loc}.target")
        if target:
            task["target"] = target
        worker = _fixed(s, stage, "worker", loc, tid)
        if worker is None and s.get("worker") not in (None, ""):
            match = WORKER.fullmatch(s["worker"]) if isinstance(s["worker"], str) else None
            if not match or match[1] != pool["id"] or int(match[2]) > int(pool["max"]):
                raise bad(f"Task {tid}: worker {s['worker']!r} is not in pool {pool['id']}.", "invalid_worker",
                          location=f"{loc}.worker")
            worker = s["worker"]
        if worker:
            task["worker"] = worker
        out.append(task)
    by_id = {t["id"]: t for t in out}
    members: dict[str, list[str]] = {sid: [] for sid in stages}
    for t in out:
        members[t["stage"]].append(t["id"])
    empty = [sid for sid, ids in members.items() if not ids]
    if empty:
        raise bad("Every stage needs at least one task; none for " + ", ".join(empty) + ".", "stage_unplanned",
                  location="tasks")
    for i, t in enumerate(out):
        loc = f"tasks[{i}].dependsOn"
        for d in t["dependsOn"]:
            if d == t["id"]:
                raise bad(f"Task {d} cannot depend on itself.", "cycle", location=loc)
            if d not in by_id:
                raise bad(f"Task {t['id']} depends on the unknown task {d!r}.", "unknown_task", location=loc)
            if by_id[d]["stage"] != t["stage"] and by_id[d]["stage"] not in upstream[t["stage"]]:
                raise bad(f"Task {t['id']} (stage {t['stage']}) can depend only on tasks of its own stage or of "
                          f"stages before it, not on {d} (stage {by_id[d]['stage']}).", "stage_order", location=loc)
        injected = [d for p in stages[t["stage"]]["dependsOn"] for d in members[p]]
        t["dependsOn"] = list(dict.fromkeys([*t["dependsOn"], *injected]))
    cycle = _cycle({t["id"]: t["dependsOn"] for t in out})
    if cycle:
        raise bad("The tasks depend on each other in a cycle: " + " → ".join(cycle) + ".", "cycle",
                  location="tasks")
    for gate in force["stages"]:
        for sid in segment(force["stages"], gate["id"]):
            if len(members[sid]) != 1:
                raise bad(f"Stage {gate['id']} returns work to {gate['rework']}, so stage {sid} on the way needs "
                          f"exactly one task (it has {len(members[sid])}).", "rework_segment", location="tasks")
    return out


def _fixed(s: dict, stage: dict, key: str, loc: str, tid: str) -> str | None:
    """The stage's fixed `key` (target or worker) a task takes, rejecting a different one; None when not fixed."""
    want = stage.get(key)
    if not want:
        return None
    if s.get(key) not in (None, "", want):
        raise bad(f"Task {tid}: stage {stage['id']} always uses {key} {want}.", f"stage_{key}",
                  location=f"{loc}.{key}")
    return want
