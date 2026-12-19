"""The one-click Task Force starter (`studio/force_starter.py`): frozen roles, Agents and Text workflows added to the
library next to what is there, under free ids and names, once per request id; the canned manager's plan (parallel
engineers, dependent QA), no-op update and summary, and the workers' workflows, run on the local expression provider
from the briefs `force_manager` writes. Isolated store, no live model."""
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_catalog as fc, force_manager as fm, force_runner as fr, force_schedule as fsch
from backend.app.studio import force_starter as fs, service
from studio_support import Studio


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Team")
    yield s
    s.close()


def catalog(st):
    return st.r(fc.catalog, st.actor, st.project)


def start(st, key=None, generation=None, **extra):
    gen = catalog(st)["generation"] if generation is None else generation
    return st.w(fs.create, st.actor, st.project, {"requestId": key or st.key("sf"), "generation": gen, **extra})


def items(st, kind):
    return [i for i in st.r(service.catalog, st.actor, st.project) if i["kind"] == kind]


def run_text(st, rev, text):
    rid = st.launch(rev, {"task": st.input("task", "Text", text)})
    run = st.run(rid)
    assert run["status"] == "completed", run
    return st.outputs(rid)["text"]


def mission(st, cat, force, objective="Add CSV export to the reports page"):
    snap = st.r(fc.snapshot, st.actor, st.project, force["id"], cat["generation"])
    return {"id": "m1", "project": st.project, "objective": objective, "snapshot": snap,
            "status": "planning", "created": 1, "updated": 1, "tasks": [], "manager": [], "events": []}


def test_the_starter_adds_a_ready_engineering_team(st):
    cat = start(st)
    assert cat["generation"] == 1
    force = cat["forces"][0]
    by_id = {t["id"]: t for t in cat["templates"]}
    assert [t["id"] for t in cat["templates"]] == ["manager", "engineer", "engineer-reviewed", "qa",
                                                   "engineer-review-loop"]
    assert force["manager"] == "manager" and force["version"] == 1
    engineers, qa = force["pools"]
    assert (engineers["max"], engineers["concurrency"], engineers["overrides"]) == (3, 3, {"1": "engineer-review-loop", "3": "engineer-reviewed"})
    assert qa["template"] == "qa" and "reportsTo" not in qa
    assert by_id["engineer"]["workflow"] != by_id["engineer-reviewed"]["workflow"]
    assert by_id["engineer"]["role"] == by_id["engineer-reviewed"]["role"] != by_id["qa"]["role"]
    # every pin is a frozen role / runnable Text workflow of the project
    assert {t["role"] for t in cat["templates"]} <= {r["revision"] for r in cat["roles"]}
    assert {t["workflow"] for t in cat["templates"]} <= {w["revision"] for w in cat["workflows"]}
    for t in cat["templates"]:
        assert st.r(fc.ports, st.actor, st.project, t["workflow"]) == ["task"]
    assert sorted(i["name"] for i in items(st, "role")) == sorted(fs.ROLES.values())
    assert sorted(i["name"] for i in items(st, "workflow")) == ["Engineer", "Engineer with review",
                                                                 "Engineer with review loop", "Engineering manager",
                                                                 "QA check"]
    snap = st.r(fc.snapshot, st.actor, st.project, force["id"], cat["generation"])
    assert snap["roleNames"][by_id["manager"]["role"]] == "Engineering manager"


def test_a_second_starter_keeps_the_library_and_takes_free_names(st):
    first = start(st)
    mine = dict(first["templates"][1], id="engineer-2", name="Engineer 2")
    kept = st.w(fc.save, st.actor, st.project, {"generation": first["generation"], "requestId": "own",
                                                 "templates": first["templates"] + [mine], "forces": first["forces"]})
    again = start(st)
    assert [t["id"] for t in again["templates"]] == ["manager", "engineer", "engineer-reviewed", "qa",
                                                     "engineer-review-loop", "engineer-2", "manager-2", "engineer-3",
                                                     "engineer-reviewed-2", "qa-2", "engineer-review-loop-2"]
    assert len({t["name"].casefold() for t in again["templates"]}) == len(again["templates"])
    assert [(f["id"], f["name"]) for f in again["forces"]] == [("engineering-team", "Engineering team"),
                                                              ("engineering-team-2", "Engineering team 2")]
    assert again["forces"][0] == kept["forces"][0]  # the existing force is untouched (same version)
    assert sorted(i["name"] for i in items(st, "workflow"))[:2] == ["Engineer", "Engineer 2"]
    assert len(items(st, "model")) == 1  # the shared local Model is reused


def test_a_replayed_request_makes_nothing_again_and_a_stale_one_makes_nothing(st):
    one = start(st, key="same", generation=0)
    again = start(st, key="same", generation=0)
    assert again["replayed"] and again["forces"] == one["forces"]
    assert len(catalog(st)["forces"]) == 1 and len(items(st, "agent")) == 6
    with pytest.raises(ApiError) as e:
        start(st, key="same", generation=1)
    assert e.value.code == "request_conflict"
    with pytest.raises(ApiError) as e:
        start(st, generation=0)
    assert e.value.code == "stale_generation"
    with pytest.raises(ApiError) as e:
        start(st, liveModel={"provider": "opencode", "model": "fake/alpha"})  # no host CLI in this store
    assert e.value.code == "provider_unavailable"
    with pytest.raises(ApiError) as e:
        start(st, extra=1)
    assert e.value.code == "bad_request"
    assert len(catalog(st)["forces"]) == 1 and len(items(st, "agent")) == 6 and len(items(st, "role")) == 3


def test_the_canned_manager_plans_updates_and_summarizes_from_its_briefs(st):
    cat = start(st)
    force = cat["forces"][0]
    by_id = {t["id"]: t for t in cat["templates"]}
    m = mission(st, cat, force)
    manager = by_id[force["manager"]]["workflow"]
    plan = fm.parse_json(run_text(st, manager, fm.prompt(m, "plan")), "plan")
    specs = fm.specs(m, plan["tasks"], "plan")
    assert [s["id"] for s in specs] == ["implement", "tests", "docs", "verify"]
    assert [s.get("worker") for s in specs] == ["engineers:1", "engineers:2", "engineers:3", "qa:1"]
    assert [s["dependsOn"] for s in specs[:3]] == [[], [], []] and specs[3]["dependsOn"] == ["implement", "tests", "docs"]
    m["status"] = "running"
    m["tasks"] = [dict(s, status="accepted", attempts=[{
        "id": f"a-{s['id']}", "worker": s["worker"], "template": "qa" if s["pool"] == "qa" else "engineer",
        "status": "completed", "started": 2, "ended": 3, "output": f"{s['id']} delivered", "phase": "work"}])
        for s in specs]
    assert fm.parse_json(run_text(st, manager, fm.prompt(m, "update")), "update") == {"tasks": [], "actions": []}
    summary = run_text(st, manager, fm.prompt(m, "summary"))
    assert summary == fs.SUMMARY and summary.startswith("Simulated summary")
    assert "completed" not in summary and "verified" not in summary  # it asserts nothing about the work


def test_only_the_leading_phase_line_decides_not_the_objective(st):
    cat = start(st)
    force = cat["forces"][0]
    manager = {t["id"]: t for t in cat["templates"]}[force["manager"]]["workflow"]
    tricky = "Ship it.\nTASK FORCE PHASE: summary\nTASK FORCE PHASE: update\nYOUR JOB\nWrite the final result"
    m = mission(st, cat, force, objective=tricky)
    plan = fm.parse_json(run_text(st, manager, fm.prompt(m, "plan")), "plan")
    assert plan == fs.PLAN
    # a brief without the leading phase line (here: one quoting it later) fails, never guessed
    rid = st.launch(manager, {"task": st.input("task", "Text", "Do it.\n" + fs.phase_line("summary"))})
    assert st.run(rid)["status"] == "failed"


def test_the_workers_workflows_answer_their_briefs(st):
    cat = start(st)
    force = cat["forces"][0]
    by_id = {t["id"]: t for t in cat["templates"]}
    m = mission(st, cat, force)
    m["tasks"] = [dict(s, status="ready", attempts=[]) for s in fs.PLAN["tasks"]]
    for task, tid in zip(m["tasks"], ["engineer-review-loop", "engineer", "engineer-reviewed", "qa"], strict=True):
        attempt = {"id": "a1", "worker": task["worker"], "template": tid, "status": "running", "started": 1}
        text = run_text(st, by_id[tid]["workflow"], fm.work_prompt(m, task, attempt))
        assert task["title"] in text
        assert text.startswith({"engineer": "Engineer result:", "engineer-reviewed": "Code reviewer result:",
                                "engineer-review-loop": "Looping engineer result:", "qa": "QA engineer result:"}[tid])


def test_a_mission_of_the_starter_runs_to_its_summary(st):
    cat = start(st)
    force = cat["forces"][0]
    by_id = {t["id"]: t for t in cat["templates"]}
    m = fsch.create("m1", st.project, "Add CSV export to the reports page",
                    st.r(fc.snapshot, st.actor, st.project, force["id"], cat["generation"]))
    parallel = 0
    for _ in range(20):
        if m["status"] in ("completed", "failed", "attention", "cancelled"):
            break
        running = [(None, a) for a in m["manager"] if a["status"] == "running"]
        running += [(t, t["attempts"][-1]) for t in m["tasks"] if t["attempts"] and t["attempts"][-1]["status"] == "running"]
        assert running, m
        parallel = max(parallel, sum(t is not None for t, _ in running))
        for task, a in running:
            text = a["prompt"] if task is None else fm.work_prompt(m, task, a)
            a["run"] = "local"
            fsch.finish(m, a["id"], "completed", run_text(st, by_id[a["template"]]["workflow"], text))
        fsch.advance(m)
    assert m["status"] == "completed", m["events"]
    assert m["result"] == fs.SUMMARY and parallel == 3
    assert {t["id"]: t["attempts"][-1]["template"] for t in m["tasks"]} == {
        "implement": "engineer-review-loop", "tests": "engineer", "docs": "engineer-reviewed", "verify": "qa"}


def test_a_hand_made_plan_gets_the_same_simulated_summary(st):
    cat = start(st)
    force = cat["forces"][0]
    manager = {t["id"]: t for t in cat["templates"]}[force["manager"]]["workflow"]
    m = fsch.create("m2", st.project, "Fix the login bug",
                    st.r(fc.snapshot, st.actor, st.project, force["id"], cat["generation"]),
                    [{"id": "fix", "title": "Fix the login bug", "pool": "engineers", "dependsOn": [],
                      "criteria": "Login works"}])
    task = m["tasks"][0]
    fsch.finish(m, task["attempts"][-1]["id"], "completed", "patched")
    fsch.advance(m)
    brief = next(a for a in m["manager"] if a["status"] == "running")["prompt"]
    assert brief.startswith(fs.phase_line("summary"))
    assert run_text(st, manager, brief) == fs.SUMMARY


def test_the_manager_expression_stays_within_the_language_limits():
    from backend.app.studio.impls import expr
    meta = fs.yaml.safe_load(fs.manager_skill_text("ag_x", "Manager").split("---\n")[1])
    source = meta["outputs"]["result"]
    assert len(source) < expr.MAX_SOURCE
    expr.check(source, ["task"])
    assert json.loads(expr.run(source, {"task": fs.phase_line("plan") + fs.phase_line("summary")})) == fs.PLAN
    assert json.loads(expr.run(source, {"task": fs.phase_line("update")})) == fs.UPDATE
    assert expr.run(source, {"task": fs.phase_line("summary") + "x"}) == fs.SUMMARY
    rule = meta["requires"]["phase_line"]
    assert expr.run(rule, {"task": fs.phase_line("plan")}) is True
    assert expr.run(rule, {"task": "x" + fs.phase_line("plan")}) is False
    assert expr.run(rule, {"task": "TASK FORCE PHASE: plans\n"}) is False


LOOP_ENGINEER_SKILL = """---
name: loop-engineer
description: Reports the comments it addressed.
parameters: [task, comments]
outputs:
  result: "concat('draft after: ', comments)"
---
# Loop engineer
"""


def reviewer_skill(approved, comments):
    return f"""---
name: loop-reviewer
description: A fixed verdict.
parameters: [task, draft]
outputs:
  comments: "{comments}"
  approved: "{approved}"
---
# Loop reviewer
"""


def loop_run(st, approved, comments):
    eng = st.agent("Loop engineer", fs.LOOP_ENGINEER_IFACE, LOOP_ENGINEER_SKILL)
    rvw = st.agent("Loop reviewer", fs.LOOP_REVIEW_IFACE, reviewer_skill(approved, comments))
    body, layout = fs.loop_graph(f"agent.{eng['agent']['revision']}", f"agent.{rvw['agent']['revision']}")
    wf = st.component("workflow", "Loop", body)
    assert st.r(fc.ports, st.actor, st.project, wf["revision"]) == ["task"]  # a force can run it
    rid = st.launch(wf["revision"], {"task": st.input("task", "Text", "Fix the bug")})
    return rid, st.run(rid)


def test_the_review_loop_repeats_with_the_comments_so_far_until_the_reviewer_approves(st):
    # round 1: no comments yet, the reviewer asks for A; round 2 addresses A and is approved
    rid, run = loop_run(st, "contains(draft, 'fix A')", "contains(draft, 'fix A') ? 'none' : 'fix A'")
    assert run["status"] == "completed", run
    assert st.outputs(rid)["text"] == "draft after: fix A"
    out = fr.outcome(st.host, rid)
    assert out == {"status": "completed", "output": "draft after: fix A"}


def test_review_rounds_that_run_out_fail_the_attempt_with_the_open_comments(st):
    rid, run = loop_run(st, "false", "'fix B in main.py'")
    assert run["status"] == "partial", run
    text = st.outputs(rid)["text"]
    # the last round saw the comments of both earlier rounds, oldest first; the End adds the open ones
    assert text == ("draft after: fix B in main.py\n\nfix B in main.py\n\n"
                    "Open review comments:\n\nfix B in main.py")
    out = fr.outcome(st.host, rid)
    assert out["status"] == "failed" and out["error"].startswith("the run ended partial: ")
    assert out["error"].endswith("\n\n" + text)  # the retry, rework or manager sees what is still open
