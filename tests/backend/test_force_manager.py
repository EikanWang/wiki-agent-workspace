"""Task force manager contract: manager / worker prompts and applying manager replies (plan, update, summary).

The scheduler is stubbed: `apply` must change the mission only through `force_schedule.add_tasks` / `action` and only
when the whole reply is valid."""
import json
import sys
import types
from pathlib import Path

import pytest

from backend.app import studio
from backend.app.errors import ApiError
from backend.app.studio import force_manager as fm


class Schedule(types.ModuleType):
    def __init__(self):
        super().__init__("backend.app.studio.force_schedule")
        self.calls = []
        self.fail_on = None

    def add_tasks(self, m, specs):
        self.calls.append(("add", [s["id"] for s in specs]))
        for s in specs:
            m["tasks"].append({**s, "status": "blocked" if s["dependsOn"] else "ready", "attempts": []})

    def action(self, m, body):
        self.calls.append(("action", body["action"], body["task"]))
        if self.fail_on == body["task"]:
            raise studio.service.bad("scheduler refused")
        task = next(t for t in m["tasks"] if t["id"] == body["task"])
        task["status"] = {"retry": "ready", "revise": "ready", "accept": "accepted",
                          "cancelTask": "cancelled"}[body["action"]]
        if body.get("note"):
            task["feedback"] = body["note"]


@pytest.fixture
def sched(monkeypatch):
    stub = Schedule()
    monkeypatch.setitem(sys.modules, stub.__name__, stub)
    monkeypatch.setattr(studio, "force_schedule", stub, raising=False)
    return stub


def mission(review=False, tasks=None, **force):
    templates = [
        {"id": "boss", "name": "Boss", "role": "r-lead", "workflow": "w1", "instructions": "Lead the team well.",
         "workspace": "scratch"},
        {"id": "res", "name": "Researcher", "role": "r-res", "workflow": "w1", "instructions": "Cite sources.",
         "workspace": "shared"},
        {"id": "wri", "name": "Writer", "role": "r-wri", "workflow": "w1", "instructions": "Write clearly.",
         "workspace": "worktree", "repo": "/tmp/repo"},
    ]
    f = {"id": "f1", "name": "Docs force", "version": 1, "manager": "boss", "concurrency": 4, "budget": 100,
         "maxTasks": 6, "maxAttempts": 2, "review": review, "failFast": False,
         "pools": [{"id": "analysts", "name": "Analysts", "template": "res", "min": 0, "max": 2, "concurrency": 2},
                   {"id": "writers", "name": "Writers", "template": "wri", "min": 0, "max": 3, "concurrency": 1,
                    "reportsTo": "analysts", "overrides": {"2": "res"}}]}
    f.update(force)
    return {"id": "m1", "project": "p", "objective": "Document the API", "status": "planning",
            "snapshot": {"force": f, "templates": templates,
                         "roleNames": {"r-lead": "Lead Editor", "r-res": "Research Analyst", "r-wri": "Tech Writer"}},
            "created": 1, "updated": 1, "tasks": tasks or [], "manager": [], "events": []}


def task(tid, status, deps=(), pool="analysts", attempts=None, **extra):
    return {"id": tid, "title": f"Do {tid}", "pool": pool, "dependsOn": list(deps), "criteria": f"{tid} done",
            "status": status, "attempts": attempts or [], **extra}


def problems(e):
    return [d["message"] for d in e.value.details["diagnostics"]]


# ====================================================================== prompts
def test_plan_prompt_has_role_objective_hierarchy_limits_and_example():
    m = mission()
    m["notes"] = ["Lesson: the API has two versions"]
    p = fm.prompt(m, "plan")
    assert "Lead Editor" in p and "Lead the team well." in p and "Document the API" in p
    assert "pool `analysts`" in p and "3 on-demand slot(s) `writers:1`..`writers:3`" in p
    assert '`writers:2` is template "Researcher" (role Research Analyst, workflow `w1`)' in p
    assert p.index("pool `analysts`") < p.index("pool `writers`")  # writers nested under analysts
    assert "at most 6" in p and "Lesson: the API has two versions" in p and "CONTEXT" in p
    assert json.dumps(fm.PLAN_EXAMPLE, indent=2) in p


def test_prompt_shows_previous_rejection():
    m = mission()
    m["manager"] = [{"id": "a1", "worker": "manager", "template": "boss", "status": "failed", "started": 1,
                     "phase": "plan", "error": "tasks[0].pool: 'x' is not a pool"}]
    assert "PREVIOUS REPLY WAS REJECTED" in fm.prompt(m, "plan")
    assert "PREVIOUS REPLY" not in fm.prompt(m, "update")


def test_update_prompt_lists_tasks_and_review_rules():
    out = {"id": "x", "worker": "analysts:1", "template": "res", "status": "completed", "started": 1,
           "output": "FACTS-OUTPUT"}
    bad = {"id": "y", "worker": "analysts:1", "template": "res", "status": "failed", "started": 1, "error": "BOOM"}
    m = mission(review=True, tasks=[task("a", "submitted", attempts=[out]), task("b", "failed", attempts=[bad])])
    p = fm.prompt(m, "update")
    assert "FACTS-OUTPUT" in p and "BOOM" in p and "`accept`" not in p and "you cannot accept" in p
    assert "accept" in fm.prompt(mission(review=False, tasks=m["tasks"]), "update").split("Allowed actions:")[1]
    s = fm.prompt(m, "summary")
    assert "plain text" in s and "FACTS-OUTPUT" in s


def test_prompt_is_bounded():
    big = {"id": "x", "worker": "analysts:1", "template": "res", "status": "completed", "started": 1,
           "output": "z" * 500_000}
    m = mission(tasks=[task(f"t{i}", "accepted", attempts=[big]) for i in range(5)])
    assert len(fm.prompt(m, "summary")) <= fm.PROMPT_LIMIT


def test_work_prompt_is_independent():
    dep = {"id": "d1", "worker": "analysts:1", "template": "res", "status": "completed", "started": 1,
           "output": "DEP-RESULT"}
    other = {"id": "o1", "worker": "analysts:2", "template": "res", "status": "completed", "started": 1,
             "output": "OTHER-RESULT"}
    old = {"id": "w0", "worker": "writers:1", "template": "wri", "status": "failed", "started": 1,
           "error": "OLD-ERROR"}
    cur = {"id": "w1", "worker": "writers:1", "template": "wri", "status": "running", "started": 2}
    m = mission(tasks=[task("gather", "accepted", attempts=[dep]), task("other", "accepted", attempts=[other]),
                       task("draft", "running", deps=["gather"], pool="writers", attempts=[old, cur],
                            feedback="Shorter please")])
    m["notes"] = ["Lesson: prefer tables"]
    p = fm.work_prompt(m, m["tasks"][2], cur)
    assert "Tech Writer" in p and "Write clearly." in p and "worker `writers:1`" in p
    assert "report to pool `analysts`" in p and "Do draft" in p and "draft done" in p
    assert "DEP-RESULT" in p and "OTHER-RESULT" not in p and "Lead the team" not in p
    assert "Acceptance criteria: gather done" in p and "other done" not in p
    for phase in ("update", "summary"):
        board = fm.prompt(m, phase)
        assert "Acceptance criteria: gather done" in board and "Acceptance criteria: other done" in board
    assert "OLD-ERROR" in p and "Shorter please" in p and "Git worktree" in p and "prefer tables" in p
    lead = fm.work_prompt(m, m["tasks"][0], dep)
    assert "report to the manager (Lead Editor)" in lead and "Pools reporting to you: `writers`" in lead


# ====================================================================== plan
def test_plan_is_parsed_leniently_and_applied(sched):
    m = mission()
    reply = ("Here is my plan:\n```json\n" + json.dumps({"tasks": [
        {"id": "gather", "title": "Find facts", "pool": "Analysts", "criteria": "five facts"},
        {"id": 2, "title": "Write", "pool": "writers", "worker": "3", "depends_on": "gather"},
        {"title": "Check", "pool": "writers", "worker": "writers:1", "dependsOn": ["2"]},
    ]}) + "\n```\nThanks")
    fm.apply(m, "plan", reply)
    assert sched.calls == [("add", ["gather", "2", "t3"])]
    ids = {t["id"]: t for t in m["tasks"]}
    assert ids["gather"]["pool"] == "analysts" and ids["2"]["worker"] == "writers:3"
    assert ids["2"]["dependsOn"] == ["gather"] and ids["t3"]["criteria"] == ""
    assert m["status"] == "running" and "planned 3" in m["events"][-1]["message"]


def test_plan_problems_are_all_reported_and_nothing_changes(sched):
    m = mission(maxTasks=4)
    reply = json.dumps({"tasks": [
        {"id": "a", "title": "", "pool": "nope"},
        {"id": "b:1", "title": "x", "pool": "analysts", "worker": "analysts:9"},
        {"id": "c", "title": "x", "pool": "analysts", "dependsOn": ["d", "zz"]},
        {"id": "d", "title": "x", "pool": "analysts", "dependsOn": ["c"]},
    ]})
    before = json.dumps(m, sort_keys=True)
    with pytest.raises(ApiError) as e:
        fm.apply(m, "plan", reply)
    text = e.value.message
    assert e.value.code == "bad_manager_reply"
    for want in ("title: is required", "'nope' is not a pool", "letters, digits",
                 "'analysts:9' is not a worker", "unknown task(s) zz", "cycle"):
        assert want in text, want
    assert len(problems(e)) >= 6 and json.dumps(m, sort_keys=True) == before and sched.calls == []


@pytest.mark.parametrize("reply, want", [
    ("", "empty"), ("I think we should start.", "no JSON object"), ('{"tasks": []}', "at least one task"),
    ('{"plan": 1}', "tasks: is required"), ('{"tasks": {}}', "must be a list"),
])
def test_malformed_plans(sched, reply, want):
    with pytest.raises(ApiError) as e:
        fm.apply(mission(), "plan", reply)
    assert want in e.value.message


# ====================================================================== update
def test_update_adds_and_acts_atomically(sched):
    done = {"id": "x", "worker": "analysts:1", "template": "res", "status": "completed", "started": 1, "output": "o"}
    fail = {"id": "y", "worker": "analysts:1", "template": "res", "status": "failed", "started": 1, "error": "e"}
    m = mission(tasks=[task("a", "submitted", attempts=[done]), task("b", "failed", attempts=[fail]),
                       task("c", "ready")])
    fm.apply(m, "update", json.dumps({
        "tasks": [{"id": "n", "title": "New", "pool": "writers", "dependsOn": ["a"]}],
        "actions": [{"action": "accept", "task": "a"},
                    {"action": "retry", "task": "b", "worker": "analysts:2", "note": "try harder", "extra": 1},
                    {"action": "cancelTask", "task": "c"}]}))
    assert sched.calls[0] == ("add", ["n"]) and len(sched.calls) == 4
    assert [t["status"] for t in m["tasks"]] == ["accepted", "ready", "cancelled", "blocked"]
    assert m["status"] == "running"


def test_update_failure_in_scheduler_leaves_mission_untouched(sched):
    m = mission(tasks=[task("a", "ready"), task("b", "ready")])
    sched.fail_on = "b"
    before = json.dumps(m, sort_keys=True)
    with pytest.raises(ApiError) as e:
        fm.apply(m, "update", json.dumps({"actions": [{"action": "cancelTask", "task": "a"},
                                                      {"action": "cancelTask", "task": "b"}]}))
    assert "scheduler refused" in e.value.message and json.dumps(m, sort_keys=True) == before


def test_update_rejects_disallowed_actions(sched):
    full = [{"id": str(i), "worker": "analysts:1", "template": "res", "status": "failed", "started": 1}
            for i in range(2)]
    m = mission(review=True, tasks=[task("a", "submitted"), task("b", "failed", attempts=full),
                                    task("c", "accepted"), task("d", "running")])
    with pytest.raises(ApiError) as e:
        fm.apply(m, "update", json.dumps({"actions": [
            {"action": "accept", "task": "a"}, {"action": "retry", "task": "b"},
            {"action": "pause"}, {"action": "cancelTask", "task": "c"}, {"action": "revise", "task": "d"},
            {"action": "retry", "task": "ghost"}, {"action": "retry", "task": "d", "worker": "writers:1"}]}))
    text = e.value.message
    for want in ("reviews every submission", "all 2 attempts", "'pause' is not allowed", "already accepted",
                 "can be revised", "'ghost' is not an existing task", "only one action per task"):
        assert want in text, want
    assert sched.calls == []


def test_noop_update_leaves_failed_tasks_for_the_user(sched):
    m = mission(tasks=[task("a", "failed"), task("b", "accepted")])
    fm.apply(m, "update", "```\n{\"tasks\": [], \"actions\": []}\n```")
    assert m["status"] == "attention" and "failed task(s) a" in m["events"][-1]["message"]
    m2 = mission(tasks=[task("b", "accepted")])
    fm.apply(m2, "update", "{}")
    assert m2["status"] == "running" and "no changes" in m2["events"][-1]["message"]


# ====================================================================== summary
def test_summary(sched):
    m = mission(tasks=[task("a", "accepted")])
    fm.apply(m, "summary", "  ## Done\nAll good.  ")
    assert m["result"] == "## Done\nAll good." and m["status"] == "completed"
    m = mission()
    fm.apply(m, "summary", '{"summary": "From JSON"}')
    assert m["result"] == "From JSON"
    with pytest.raises(ApiError) as e:
        fm.apply(mission(), "summary", "   ")
    assert "summary is empty" in e.value.message


def test_unknown_phase():
    with pytest.raises(ApiError):
        fm.prompt(mission(), "work")


# ====================================================================== hardening (bounds, budgets, phases)
def attempt(aid, worker="analysts:1", status="completed", **extra):
    return {"id": aid, "worker": worker, "template": "res", "status": status, "started": 1, **extra}


@pytest.mark.parametrize("phase", ["plan", "update", "summary"])
def test_manager_prompt_starts_with_the_phase_line_even_when_huge(phase):
    big = [task(f"t{i}", "accepted", attempts=[attempt(f"a{i}", output="z" * 100_000)]) for i in range(128)]
    m = mission(tasks=big, maxTasks=128)
    m["objective"] = "o" * 16_000
    m["notes"] = ["n" * 5000] * 20
    m["events"] = [{"at": 1, "message": "e" * 1000}] * 50
    for p in (fm.prompt(mission(), phase), fm.prompt(m, phase)):
        assert p.startswith(f"TASK FORCE PHASE: {phase}\n") and len(p) <= fm.PROMPT_LIMIT
        assert "YOUR JOB" in p


def test_worker_prompt_keeps_every_dependency_and_the_full_objective():
    deps = [task(f"d{i}", "accepted", attempts=[attempt(f"a{i}", output=f"R{i}:" + "r" * 800)])
            for i in range(127)]
    for d in deps:
        d["title"] = "T" * 300
    me = task("last", "running", deps=[d["id"] for d in deps], pool="writers",
              attempts=[attempt("cur", worker="writers:1", status="running")])
    m = mission(tasks=[*deps, me], maxTasks=128)
    m["objective"] = "O" * 15_999 + "!"
    p = fm.work_prompt(m, me, me["attempts"][0])
    assert len(p) <= fm.PROMPT_LIMIT and m["objective"] in p and "Reply with your complete result" in p
    assert all(f"`d{i}` [accepted]" in p and f"R{i}:" in p for i in range(127))


def test_summary_prompt_keeps_every_task():
    tasks = [task(f"s{i}", "accepted", attempts=[attempt(f"a{i}", output=f"OUT{i}:" + "x" * 5000)])
             for i in range(39)]
    for t in tasks:
        t["title"] = "T" * 300
    p = fm.prompt(mission(tasks=tasks, maxTasks=64), "summary")
    assert len(p) <= fm.PROMPT_LIMIT and "plain text" in p
    assert all(f"`s{i}` [accepted]" in p and f"OUT{i}:" in p for i in range(39))


def test_clip_is_strict():
    for n in (0, 1, 5, 50, 79, 200):
        assert len(fm.clip("a" * 1000, n)) <= n


@pytest.mark.parametrize("reply", [
    json.dumps({"tasks": [{"id": "a", "title": "x", "pool": "writers", "worker": "writers:\u00b2"}]}),
    json.dumps({"tasks": [{"id": "a", "title": "x", "pool": "writers", "worker": "\u0663"}]}),
    '{"tasks": ' + "[" * 50_000 + "]" * 50_000 + "}",
    "[" * 100_000,
    json.dumps({"tasks": [{"id": ["x"], "title": {"a": 1}, "pool": ["writers"], "dependsOn": [[1]]}]}),
    json.dumps({"tasks": [], "actions": [{"action": ["retry"]}]}),
])
def test_malformed_replies_are_rejected_without_changes(sched, reply):
    m = mission(tasks=[task("z", "failed")])
    before = json.dumps(m, sort_keys=True)
    for phase in ("plan", "update"):
        with pytest.raises(ApiError) as e:
            fm.apply(m, phase, reply)
        assert e.value.code == "bad_manager_reply"
    assert json.dumps(m, sort_keys=True) == before and sched.calls == []


def test_oversized_task_lists_fail_early(sched):
    reply = json.dumps({"tasks": [{"id": f"t{i}", "title": "x", "pool": "writers", "dependsOn": [f"t{i + 1}"]}
                                  for i in range(2000)]})
    with pytest.raises(ApiError) as e:
        fm.apply(mission(), "plan", reply)
    assert "exceed the limit of 6" in e.value.message and len(problems(e)) == 1
    chain = [{"id": f"t{i}", "title": "x", "pool": "writers", "dependsOn": [f"t{i + 1}"] if i < 127 else []}
             for i in range(128)]
    m = mission(maxTasks=128)
    fm.apply(m, "plan", json.dumps({"tasks": chain}))  # a deep valid chain needs no recursion
    assert len(m["tasks"]) == 128
    with pytest.raises(ApiError) as e:
        fm.apply(mission(tasks=[task("a", "failed")]), "update",
                 json.dumps({"actions": [{"action": "cancelTask", "task": "a"}] * 5000}))
    assert "at most 128 in one reply" in e.value.message and len(problems(e)) == 1


def test_retry_keeps_auto_worker_and_moves_across_pools(sched):
    m = mission(tasks=[task("a", "failed", pool="writers", worker="writers:1"), task("b", "failed"),
                       task("c", "failed")])
    seen = []
    sched.action = lambda m_, body: seen.append(body)
    fm.apply(m, "update", json.dumps({"actions": [
        {"action": "retry", "task": "a", "worker": ""}, {"action": "retry", "task": "b", "worker": "writers:3"},
        {"action": "retry", "task": "c", "worker": "2"}]}))
    assert seen == [{"action": "retry", "task": "a", "worker": ""},
                    {"action": "retry", "task": "b", "worker": "writers:3"},
                    {"action": "retry", "task": "c", "worker": "analysts:2"}]
    with pytest.raises(ApiError) as e:
        fm.apply(mission(tasks=[task("b", "failed")]), "update",
                 json.dumps({"actions": [{"action": "retry", "task": "b", "worker": "ghost:1"}]}))
    assert "is not a worker" in e.value.message


def test_update_rejects_actions_on_tasks_changed_since_the_prompt(sched):
    m = mission(tasks=[task("a", "failed", attempts=[attempt("a2", status="failed")]),
                       task("b", "failed", attempts=[attempt("b1", status="failed")]), task("c", "ready")])
    m["manager"] = [{"id": "u1", "worker": "manager", "template": "boss", "status": "completed", "started": 1,
                     "phase": "update", "reviewed": {"a": ["failed", "a1"], "b": ["failed", "b1"]}}]
    with pytest.raises(ApiError) as e:
        fm.apply(m, "update", json.dumps({"actions": [{"action": "cancelTask", "task": "a"},
                                                      {"action": "cancelTask", "task": "c"}]}))
    assert "changed since your prompt (it is now failed, with a newer attempt)" in e.value.message
    assert "added after your prompt" in e.value.message and sched.calls == []
    fm.apply(m, "update", json.dumps({"actions": [{"action": "retry", "task": "b"}]}))
    assert sched.calls == [("action", "retry", "b")]


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_correction_prompt_matches_the_phase(status):
    m = mission(tasks=[task("a", "accepted")])
    m["manager"] = [{"id": "x", "worker": "manager", "template": "boss", "status": status, "started": 1,
                     "phase": "summary", "error": "SUMMARY-ERR"},
                    {"id": "y", "worker": "manager", "template": "boss", "status": status, "started": 1,
                     "phase": "update", "error": "UPDATE-ERR"}]
    s, u = fm.prompt(m, "summary"), fm.prompt(m, "update")
    assert "SUMMARY-ERR" in s and "plain text" in s and "complete JSON" not in s
    assert "UPDATE-ERR" in u and "complete JSON" in u


def test_generic_wording():
    from test_studio_generality import scan
    assert scan(Path(fm.__file__)) == []


# ====================================================================== with the real scheduler
def test_plan_and_update_through_the_real_scheduler():
    from backend.app.studio import force_schedule as fs
    base = mission()
    m = fs.create("m1", "p", "Document the API", base["snapshot"])
    plan = m["manager"][-1]
    assert plan["prompt"].startswith("TASK FORCE PHASE: plan\n")
    fs.finish(m, plan["id"], "completed", output="```json\n" + json.dumps(fm.PLAN_EXAMPLE) + "\n```")
    fs.advance(m)
    assert [t["id"] for t in m["tasks"]] == ["gather", "draft"] and m["status"] == "running"
    worker = m["tasks"][0]["attempts"][-1]
    fs.finish(m, worker["id"], "failed", error="tool crashed")
    fs.advance(m)
    update = m["manager"][-1]
    assert update["phase"] == "update" and update["prompt"].startswith("TASK FORCE PHASE: update\n")
    fs.finish(m, update["id"], "completed", output=json.dumps(
        {"actions": [{"action": "retry", "task": "gather", "worker": ""}]}))
    fs.advance(m)
    assert m["tasks"][0]["status"] in ("ready", "running") and len(m["tasks"][0]["attempts"]) == 2
    # A malformed reply is rejected and the next prompt shows why.
    fs.finish(m, m["tasks"][0]["attempts"][-1]["id"], "failed", error="again")
    fs.advance(m)
    update = m["manager"][-1]
    fs.finish(m, update["id"], "completed", output='{"actions": [{"action": "retry", "task": "gather", '
                                                   '"worker": "analysts:\u00b2"}]}')
    fs.advance(m)
    assert m["manager"][-1]["status"] == "rejected" and "is not a worker" in m["manager"][-1]["error"]
    assert "YOUR PREVIOUS REPLY WAS REJECTED" in fm.prompt(m, "update")


def test_stale_update_detects_a_new_task_revision(sched):
    m = mission(tasks=[task("a", "ready", revision=2), task("b", "failed")])
    m["manager"] = [{"id": "u", "worker": "manager", "template": "boss", "status": "completed", "started": 1,
                     "phase": "update", "reviewed": {"a": ["ready", None, 1], "b": ["failed", None]}}]
    with pytest.raises(ApiError) as e:
        fm.apply(m, "update", json.dumps({"actions": [{"action": "cancelTask", "task": "a"}]}))
    assert "changed since your prompt (it is now ready)" in e.value.message
    fm.apply(m, "update", json.dumps({"actions": [{"action": "retry", "task": "b"}]}))  # legacy entry = revision 0
    m["manager"][-1]["reviewed"] = {"a": ["ready", None]}  # legacy entry, but the task is at revision 2
    with pytest.raises(ApiError):
        fm.apply(m, "update", json.dumps({"actions": [{"action": "cancelTask", "task": "a"}]}))
    m["manager"][-1]["reviewed"] = {"a": ["ready", None, 2]}
    fm.apply(m, "update", json.dumps({"actions": [{"action": "cancelTask", "task": "a"}]}))
    assert sched.calls == [("action", "retry", "b"), ("action", "cancelTask", "a")]


def test_worker_prompt_keeps_full_long_ids_when_everything_is_at_its_maximum():
    ids = [f"{i:03d}-" + "x" * 60 for i in range(127)]
    deps = [task(i, "accepted", attempts=[attempt(f"a{n}", output=f"R{n}:" + "r" * 800 + "TAIL")])
            for n, i in enumerate(ids)]
    for d in deps:
        d["title"] = "T" * 4000
    history = [attempt(f"h{n}", worker="writers:1", status="failed", error="E" * 5000, feedback="F" * 5000,
                       output="P" * 20_000) for n in range(4)]
    me = task("z" * 64, "running", deps=ids, pool="writers", feedback="B" * 4000,
              attempts=[*history, attempt("cur", worker="writers:1", status="running")])
    me["title"], me["criteria"] = "Q" * 4000, "C" * 4000
    m = mission(tasks=[*deps, me], maxTasks=128)
    m["objective"] = "O" * 16_000
    m["snapshot"]["templates"][2]["instructions"] = "I" * 8000
    m["notes"] = ["N" * 5000] * 20
    p = fm.work_prompt(m, me, me["attempts"][-1])
    assert len(p) <= fm.PROMPT_LIMIT and "Reply with your complete result" in p and "z" * 64 in p
    assert all(f"- `{i}` [accepted]" in p and f"R{n}:" in p for n, i in enumerate(ids))
    board = fm.prompt({**m, "tasks": [*deps, me]}, "update")
    assert len(board) <= fm.PROMPT_LIMIT and all(f"- `{i}` [accepted]" in board for i in ids)


def test_organization_tells_apart_templates_of_the_same_role():
    m = mission()
    tpl = m["snapshot"]["templates"]
    tpl.append({**tpl[2], "id": "wri2", "name": "Writer (reviewed)", "workflow": "w-reviewed",
                "instructions": "Have every page checked."})
    pool = m["snapshot"]["force"]["pools"][1]
    pool["min"], pool["overrides"] = 1, {"3": "wri2"}
    p = fm.prompt(m, "plan")
    assert 'default template "Writer" (role Tech Writer, workflow `w1`)' in p
    assert '`writers:3` is template "Writer (reviewed)" (role Tech Writer, workflow `w-reviewed`)' in p
    assert "`writers:3` focus: Have every page checked." in p and "focus: Write clearly." in p
    assert "1 standing + 2 on-demand slot(s)" in p and "lowest free slot" in p
    # Under a saturated task board the identities stay whole.
    m["snapshot"]["force"]["maxTasks"] = 128
    for x in tpl:
        x["instructions"] = "I" * 8000
    m["objective"] = "O" * 16_000
    m["notes"] = ["N" * 5000] * 20
    m["tasks"] = [task(f"t{i:03d}-" + "k" * 59, "accepted", attempts=[attempt(f"a{i}", output="x" * 20_000)])
                  for i in range(128)]
    for phase in ("update", "summary"):
        p = fm.prompt(m, phase)
        assert len(p) <= fm.PROMPT_LIMIT and p.startswith(f"TASK FORCE PHASE: {phase}\n")
        assert 'default template "Writer" (role Tech Writer, workflow `w1`)' in p
        assert '`writers:3` is template "Writer (reviewed)" (role Tech Writer, workflow `w-reviewed`)' in p
        assert 'default template "Researcher" (role Research Analyst, workflow `w1`)' in p
        assert "1 standing + 2 on-demand slot(s)" in p and all(f"- `{x['id']}` [accepted]" in p for x in m["tasks"])


def test_large_organizations_keep_every_pool_id():
    m = mission(maxTasks=128)
    tpl = m["snapshot"]["templates"]
    for t in tpl:
        t["instructions"] = "I" * 8000
    pools = [{"id": f"p{i:02d}-" + "y" * 58, "name": "N" * 100, "template": "res", "min": 0, "max": 1,
              "concurrency": 1, "reportsTo": f"p{i - 1:02d}-" + "y" * 58 if i % 6 else None} for i in range(64)]
    m["snapshot"]["force"]["pools"] = [{k: v for k, v in p.items() if v is not None} for p in pools]
    m["objective"] = "O" * 16_000
    m["notes"] = ["N" * 5000] * 20
    m["tasks"] = [task(f"t{i}", "accepted", pool=pools[0]["id"], attempts=[attempt(f"a{i}", output="x" * 9000)])
                  for i in range(128)]
    p = fm.prompt(m, "update")
    assert len(p) <= fm.PROMPT_LIMIT and all(f"- `{q['id']}` slots 1-1" in p for q in pools)  # compact keys
    assert all(f"\n{'  ' * (1 + i % 6)}- `{q['id']}`" in p for i, q in enumerate(pools))  # the hierarchy


def test_large_organizations_keep_every_pool_override_and_task_in_the_worst_case():
    m = mission(maxTasks=128)
    tpl, names = m["snapshot"]["templates"], m["snapshot"]["roleNames"]
    for t in tpl:
        t["instructions"] = "I" * 8000
    tpl[1]["instructions"] = "Cite sources " + "I" * 8000
    wfs = [f"wf{i:02d}-" + "w" * 36 for i in range(64)]
    for i, wf in enumerate(wfs):
        tpl.append({"id": f"o{i:02d}-" + "t" * 60, "name": f"Name{i:02d}" + "M" * 94, "role": f"role{i}",
                    "workflow": wf, "instructions": f"Focus{i:02d} " + "J" * 8000, "workspace": "scratch"})
        names[f"role{i}"] = f"Role{i:02d}" + "R" * 94
    pools = [{"id": f"p{i:02d}-" + "y" * 61, "name": "N" * 100, "template": "res", "min": 1, "max": 1,
              "concurrency": 1, "overrides": {"1": tpl[3 + i]["id"]},
              **({"reportsTo": f"p{i - 1:02d}-" + "y" * 61} if i % 6 else {})} for i in range(64)]
    m["snapshot"]["force"]["pools"] = pools
    m["objective"] = "O" * 16_000
    m["notes"] = ["N" * 5000] * 20
    m["events"] = [{"at": 1, "message": "E" * 1000}] * 50
    m["manager"] = [{"id": f"x{ph}", "worker": "manager", "template": "boss", "status": "rejected", "started": 1,
                     "phase": ph, "error": "X" * 5000} for ph in ("update", "summary")]
    m["tasks"] = [task(f"t{i:03d}-" + "k" * 59, "accepted", pool=pools[i % 64]["id"], worker=f"{pools[i % 64]['id']}:1",
                       attempts=[attempt(f"a{i}", output="x" * 20_000)]) for i in range(128)]
    for t in m["tasks"]:
        t["title"] = "T" * 4000
    keys = [k for k, _, _ in fm.organization(m)]
    assert sum(map(len, keys)) <= fm.ORG_KEYS and "default" not in keys[1]  # every slot overridden
    for phase in ("update", "summary"):
        p = fm.prompt(m, phase)
        assert len(p) <= fm.PROMPT_LIMIT and p.startswith(f"TASK FORCE PHASE: {phase}\n") and "YOUR JOB" in p
        for q, wf in zip(pools, wfs):
            assert f"- `{q['id']}` slots 1-1 (1 standing, 1 at once): 1: \"Name" in p and f"`{wf}`" in p
        assert all(f"- `{t['id']}` [accepted]" in p for t in m["tasks"])
        assert all(f"slot 1 focus: Focus{i:02d}" in p for i in range(64))  # every active override's focus
        assert "Cite sources" not in p and "focus: III" not in p  # the unused default template's focus is omitted
